import 'dart:math' as math;

import 'package:flutter/gestures.dart' show kSecondaryMouseButton;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'clipboard_bridge.dart';
import 'parsers.dart';
import 'sheet_controller.dart';

const Color kSheetBrand = Color(0xFF0066CC);
const Color kSheetGroupBg = Color(0xFFF3F5F9);
const Color kSheetError = Color(0xFFD32F2F);
const double kGutterW = 44;

/// Spreadsheet view of the schedule: Excel-style selection, typing, paste and shortcuts.
class SheetGrid extends StatefulWidget {
  final SheetController controller;
  final ScrollController vertical;
  final double rowHeight;
  final double headerHeight;

  /// Short messages for the user (cells that couldn't take a value, etc).
  final void Function(String message, {bool error}) onMessage;
  final VoidCallback onSaveNow;

  const SheetGrid({
    super.key,
    required this.controller,
    required this.vertical,
    required this.rowHeight,
    required this.headerHeight,
    required this.onMessage,
    required this.onSaveNow,
  });

  @override
  State<SheetGrid> createState() => SheetGridState();
}

class SheetGridState extends State<SheetGrid> {
  final _focus = FocusNode(debugLabel: 'schedule-grid');
  final _horizontal = ScrollController();
  final _frozenVert = ScrollController();
  bool _syncing = false;
  // A new key per edit: a reused GlobalKey would carry one cell's editor state into the next.
  var _editorKey = GlobalKey<_CellEditorState>();
  int _editorKeySession = -1;
  bool _dragging = false;
  bool _rowDrag = false;
  CellPos? _lastFocus;
  void Function()? _unlisten;

  SheetController get c => widget.controller;

  @override
  void initState() {
    super.initState();
    c.addListener(_onChange);
    widget.vertical.addListener(_syncFrozen);
    _frozenVert.addListener(_syncMain);
    _unlisten = listenClipboard(onPaste: _onBrowserPaste, onCopy: _onBrowserCopy);
    // Take the keyboard from whatever opened the schedule (e.g. the project picker).
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _focus.requestFocus();
    });
  }

  @override
  void didUpdateWidget(SheetGrid oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller.removeListener(_onChange);
      widget.controller.addListener(_onChange);
    }
  }

  @override
  void dispose() {
    c.removeListener(_onChange);
    widget.vertical.removeListener(_syncFrozen);
    _frozenVert.dispose();
    _unlisten?.call();
    _focus.dispose();
    _horizontal.dispose();
    super.dispose();
  }

  void focusGrid() => _focus.requestFocus();

  void _syncFrozen() => _follow(widget.vertical, _frozenVert);
  void _syncMain() => _follow(_frozenVert, widget.vertical);

  void _follow(ScrollController from, ScrollController to) {
    if (_syncing || !from.hasClients || !to.hasClients) return;
    _syncing = true;
    to.jumpTo(from.offset.clamp(0.0, to.position.maxScrollExtent));
    _syncing = false;
  }

  void _onChange() {
    if (!mounted) return;
    setState(() {});
    if (_lastFocus != c.focus) {
      _lastFocus = c.focus;
      WidgetsBinding.instance.addPostFrameCallback((_) => _ensureVisible());
    }
  }

  void _ensureVisible() {
    if (!mounted) return;
    final v = widget.vertical;
    if (v.hasClients) {
      final top = c.focus.row * widget.rowHeight;
      final view = v.position.viewportDimension;
      if (top < v.offset) {
        v.jumpTo(top);
      } else if (top + widget.rowHeight > v.offset + view) {
        v.jumpTo(math.min(top + widget.rowHeight - view, v.position.maxScrollExtent));
      }
    }
    final frozen = _frozenCount;
    if (_horizontal.hasClients && c.focus.col >= frozen) {
      final cols = c.columns;
      var left = 0.0;
      for (var i = frozen; i < c.focus.col && i < cols.length; i++) {
        left += cols[i].width;
      }
      final w = cols[c.focus.col.clamp(0, cols.length - 1)].width;
      final view = _horizontal.position.viewportDimension;
      if (left < _horizontal.offset) {
        _horizontal.jumpTo(left);
      } else if (left + w > _horizontal.offset + view) {
        _horizontal.jumpTo(math.min(left + w - view, _horizontal.position.maxScrollExtent));
      }
    }
  }

  /// Columns up to and including Name stay put when the rest scroll sideways, unless the
  /// grid is too narrow for that (a phone), when only the row numbers stay.
  int get _frozenCount => _freezeNames ? c.nameColIndex + 1 : 0;
  bool _freezeNames = true;

  // ─── Clipboard ──────────────────────────────────────────────────────────

  bool get _gridActive => _focus.hasFocus && !c.editing;

  bool _onBrowserPaste(String text) {
    if (!_gridActive) return false;
    _paste(text);
    return true;
  }

  String? _onBrowserCopy({required bool cut}) {
    if (!_gridActive) return null;
    final text = c.copySelection();
    if (cut) _clear();
    return text;
  }

  void _paste(String text) {
    final res = c.paste(text);
    _report(res, verb: 'Pasted');
  }

  void _clear() => _report(c.clearSelection(), verb: 'Cleared', quietSuccess: true);

  void _report(PasteResult res, {required String verb, bool quietSuccess = false}) {
    if (res.firstError != null) {
      widget.onMessage(
        '${res.changed > 0 ? '$verb ${res.changed} cell${res.changed == 1 ? '' : 's'}. ' : ''}'
        '${res.firstError}${res.skipped > 1 ? ' (${res.skipped} cells skipped)' : ''}',
        error: true,
      );
    } else if (res.skipped > 0) {
      widget.onMessage(
        '$verb ${res.changed} cell${res.changed == 1 ? '' : 's'}; ${res.skipped} skipped '
        'because those columns are worked out or locked.',
      );
    } else if (!quietSuccess && res.changed > 20) {
      widget.onMessage('$verb ${res.changed} cells. Ctrl+Z undoes it.');
    }
  }

  Future<void> copy({bool cut = false}) async {
    final text = c.copySelection();
    await Clipboard.setData(ClipboardData(text: text));
    if (cut) _clear();
  }

  Future<void> pasteFromClipboard() async {
    final data = await Clipboard.getData(Clipboard.kTextPlain);
    if (data?.text != null) _paste(data!.text!);
  }

  // ─── Commands (also used by the toolbar and context menu) ───────────────

  void run(String? Function() action) {
    if (c.editing && !_commitEditor()) return;
    final msg = action();
    if (msg != null) widget.onMessage(msg, error: true);
    _focus.requestFocus();
  }

  void deleteRows() {
    if (c.editing && !_commitEditor()) return;
    final n = c.deleteCount;
    final msg = c.deleteRows();
    if (msg != null) {
      widget.onMessage(msg, error: true);
    } else if (n > 0) {
      widget.onMessage('Deleted $n row${n == 1 ? '' : 's'}. Ctrl+Z brings ${n == 1 ? 'it' : 'them'} back.');
    }
    _focus.requestFocus();
  }

  void startEdit({String? initial}) {
    final reason = c.beginEdit(initial: initial);
    if (reason != null) widget.onMessage(reason);
  }

  /// Commit the open editor. False when its text was refused (the editor stays open).
  bool _commitEditor() {
    final ed = _editorKey.currentState;
    if (!c.editing || ed == null) return true;
    final err = c.commitEdit(ed.text);
    if (err != null) {
      widget.onMessage(err, error: true);
      return false;
    }
    return true;
  }

  void _commitAndMove(String text, int dRow, int dCol) {
    final err = c.commitEdit(text);
    if (err != null) {
      widget.onMessage(err, error: true);
      return;
    }
    c.move(dRow, dCol);
    _focus.requestFocus();
  }

  void _cancelEdit() {
    c.cancelEdit();
    _focus.requestFocus();
  }

  // ─── Keyboard ───────────────────────────────────────────────────────────

  int get _pageRows {
    final v = widget.vertical;
    return v.hasClients ? math.max(1, (v.position.viewportDimension / widget.rowHeight).floor() - 1) : 20;
  }

  int get _lastDataRow => math.max(c.visible.length - 1, 0);

  /// Keys typed faster than an editor opens, replayed in order once it can take them.
  final List<KeyEvent> _pending = [];
  bool _drainScheduled = false;

  KeyEvent _snapshotKey(KeyEvent e) => KeyDownEvent(
    physicalKey: e.physicalKey,
    logicalKey: e.logicalKey,
    character: e.character,
    timeStamp: e.timeStamp,
  );

  KeyEventResult _onKey(FocusNode node, KeyEvent event) {
    final ed = _editorKey.currentState;
    final editorReady = ed != null && ed.session == c.editSession && ed.hasFocus;
    if (c.editing || _pending.isNotEmpty) {
      // A focused editor's own keys bubble up through here: leave them alone.
      if (editorReady && _pending.isEmpty) return KeyEventResult.ignored;
      // Otherwise hold the key, so Tab or Enter can't move the focus to a toolbar button.
      if (event is KeyDownEvent || event is KeyRepeatEvent) {
        _pending.add(_snapshotKey(event));
        _scheduleDrain();
      }
      return KeyEventResult.handled;
    }
    return _gridKey(event);
  }

  void _scheduleDrain() {
    if (_drainScheduled) return;
    _drainScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _drainScheduled = false;
      drainPending();
    });
  }

  /// Feed held keys to the open editor, or to the grid once nothing is being edited.
  void drainPending() {
    if (!mounted) return;
    while (_pending.isNotEmpty) {
      if (c.editing) {
        final ed = _editorKey.currentState;
        if (ed == null || ed.session != c.editSession) {
          _scheduleDrain(); // its editor is not built yet
          return;
        }
        ed.applyKey(_pending.removeAt(0));
      } else {
        _gridKey(_pending.removeAt(0));
      }
    }
    if (c.editing) {
      _editorKey.currentState?.focusEditor();
    } else {
      _focus.requestFocus();
    }
  }

  KeyEventResult _gridKey(KeyEvent event) {
    if (event is! KeyDownEvent && event is! KeyRepeatEvent) return KeyEventResult.ignored;
    final kb = HardwareKeyboard.instance;
    final ctrl = kb.isControlPressed || kb.isMetaPressed;
    final shift = kb.isShiftPressed;
    final alt = kb.isAltPressed;
    final key = event.logicalKey;

    if (alt && shift) {
      if (key == LogicalKeyboardKey.arrowRight) return _do(() => run(c.indent));
      if (key == LogicalKeyboardKey.arrowLeft) return _do(() => run(c.outdent));
      if (key == LogicalKeyboardKey.arrowUp) return _do(() => run(() => c.moveRows(-1)));
      if (key == LogicalKeyboardKey.arrowDown) return _do(() => run(() => c.moveRows(1)));
    }
    if (ctrl) {
      if (key == LogicalKeyboardKey.keyC || key == LogicalKeyboardKey.keyX) {
        // On the web the browser's copy/cut event fills the clipboard (see clipboard_bridge).
        if (clipboardEventsAvailable) return KeyEventResult.ignored;
        return _do(() => copy(cut: key == LogicalKeyboardKey.keyX));
      }
      if (key == LogicalKeyboardKey.keyV) {
        if (clipboardEventsAvailable) return KeyEventResult.ignored;
        return _do(pasteFromClipboard);
      }
      if (key == LogicalKeyboardKey.keyZ) return _do(shift ? c.redo : c.undo);
      if (key == LogicalKeyboardKey.keyY) return _do(c.redo);
      if (key == LogicalKeyboardKey.keyD)
        return _do(() => _report(c.fillDown(), verb: 'Filled', quietSuccess: true));
      if (key == LogicalKeyboardKey.keyA) return _do(c.selectAll);
      if (key == LogicalKeyboardKey.keyS) return _do(widget.onSaveNow);
      if (key == LogicalKeyboardKey.minus || key == LogicalKeyboardKey.numpadSubtract) {
        return _do(deleteRows);
      }
      if (key == LogicalKeyboardKey.equal ||
          key == LogicalKeyboardKey.add ||
          key == LogicalKeyboardKey.numpadAdd) {
        return _do(() => run(c.insertRows));
      }
      if (key == LogicalKeyboardKey.arrowUp)
        return _do(() => c.select(CellPos(0, c.focus.col), extend: shift));
      if (key == LogicalKeyboardKey.arrowDown) {
        return _do(() => c.select(CellPos(_lastDataRow, c.focus.col), extend: shift));
      }
      if (key == LogicalKeyboardKey.arrowLeft)
        return _do(() => c.select(CellPos(c.focus.row, 0), extend: shift));
      if (key == LogicalKeyboardKey.arrowRight) {
        return _do(() => c.select(CellPos(c.focus.row, c.columns.length - 1), extend: shift));
      }
      if (key == LogicalKeyboardKey.home) return _do(() => c.select(const CellPos(0, 0), extend: shift));
      if (key == LogicalKeyboardKey.end) {
        return _do(() => c.select(CellPos(_lastDataRow, c.columns.length - 1), extend: shift));
      }
      return KeyEventResult.ignored;
    }
    if (key == LogicalKeyboardKey.arrowUp) return _do(() => c.move(-1, 0, extend: shift));
    if (key == LogicalKeyboardKey.arrowDown) return _do(() => c.move(1, 0, extend: shift));
    if (key == LogicalKeyboardKey.arrowLeft) return _do(() => c.move(0, -1, extend: shift));
    if (key == LogicalKeyboardKey.arrowRight) return _do(() => c.move(0, 1, extend: shift));
    if (key == LogicalKeyboardKey.tab) return _do(() => c.move(0, shift ? -1 : 1));
    if (key == LogicalKeyboardKey.enter || key == LogicalKeyboardKey.numpadEnter) {
      return _do(() => c.move(shift ? -1 : 1, 0));
    }
    if (key == LogicalKeyboardKey.pageDown) return _do(() => c.move(_pageRows, 0, extend: shift));
    if (key == LogicalKeyboardKey.pageUp) return _do(() => c.move(-_pageRows, 0, extend: shift));
    if (key == LogicalKeyboardKey.home) return _do(() => c.select(CellPos(c.focus.row, 0), extend: shift));
    if (key == LogicalKeyboardKey.end) {
      return _do(() => c.select(CellPos(c.focus.row, c.columns.length - 1), extend: shift));
    }
    if (key == LogicalKeyboardKey.f2) return _do(() => startEdit());
    if (key == LogicalKeyboardKey.delete || key == LogicalKeyboardKey.backspace) return _do(_clear);
    if (key == LogicalKeyboardKey.escape) return _do(() => c.select(c.focus));
    if (key == LogicalKeyboardKey.insert) return _do(() => run(c.insertRows));
    if (key == LogicalKeyboardKey.space && shift) {
      return _do(() => c.selectRows(c.anchor.row, c.focus.row));
    }
    if (alt && key == LogicalKeyboardKey.arrowDown) return _do(() => startEdit());

    final ch = event.character;
    if (!alt && ch != null && ch.isNotEmpty && ch.codeUnitAt(0) >= 32 && ch.codeUnitAt(0) != 127) {
      return _do(() => startEdit(initial: ch));
    }
    return KeyEventResult.ignored;
  }

  KeyEventResult _do(void Function() f) {
    f();
    return KeyEventResult.handled;
  }

  // ─── Mouse ──────────────────────────────────────────────────────────────

  void _pointerDownCell(PointerDownEvent e, int row, int col) {
    final pos = CellPos(row, col);
    if (e.buttons == kSecondaryMouseButton) {
      if (!c.isSelected(row, col)) {
        if (c.editing && !_commitEditor()) return;
        c.select(pos);
      }
      _focus.requestFocus();
      _showMenu(e.position);
      return;
    }
    if (c.editing) {
      if (c.focus == pos) return; // clicking inside the cell being edited
      if (!_commitEditor()) return;
    }
    final shift = HardwareKeyboard.instance.isShiftPressed;
    c.select(pos, extend: shift);
    _dragging = true;
    _rowDrag = false;
    _focus.requestFocus();
  }

  void _pointerDownGutter(PointerDownEvent e, int row) {
    if (c.editing && !_commitEditor()) return;
    if (e.buttons == kSecondaryMouseButton) {
      if (!(row >= c.selTop && row <= c.selBottom)) c.selectRows(row, row);
      _focus.requestFocus();
      _showMenu(e.position);
      return;
    }
    final shift = HardwareKeyboard.instance.isShiftPressed;
    c.selectRows(shift ? c.anchor.row : row, row);
    _dragging = true;
    _rowDrag = true;
    _focus.requestFocus();
  }

  void _enterCell(int row, int col) {
    if (!_dragging) return;
    if (_rowDrag) {
      c.selectRows(c.anchor.row, row);
    } else {
      c.select(CellPos(row, col), extend: true);
    }
  }

  Future<void> _showMenu(Offset at) async {
    final planEditable = c.mode == SheetMode.plan && !c.planLocked && !c.readOnly;
    final rows = c.selectedRows;
    final allGroups = rows.isNotEmpty && rows.every((r) => r.isGroup);
    PopupMenuItem<String> item(
      String value,
      String label,
      IconData icon, {
      String? shortcut,
      bool enabled = true,
    }) => PopupMenuItem(
      value: value,
      enabled: enabled,
      height: 34,
      child: Row(
        children: [
          Icon(icon, size: 16, color: enabled ? Colors.grey.shade700 : Colors.grey.shade400),
          const SizedBox(width: 10),
          Expanded(child: Text(label, style: const TextStyle(fontSize: 13))),
          if (shortcut != null) Text(shortcut, style: TextStyle(fontSize: 11, color: Colors.grey.shade500)),
        ],
      ),
    );
    final pick = await showMenu<String>(
      context: context,
      position: RelativeRect.fromLTRB(at.dx, at.dy, at.dx + 1, at.dy + 1),
      items: [
        item('cut', 'Cut', Icons.content_cut, shortcut: 'Ctrl+X', enabled: !c.readOnly),
        item('copy', 'Copy', Icons.content_copy, shortcut: 'Ctrl+C'),
        item('paste', 'Paste', Icons.content_paste, shortcut: 'Ctrl+V', enabled: !c.readOnly),
        item('fill', 'Fill down', Icons.south, shortcut: 'Ctrl+D', enabled: !c.readOnly),
        const PopupMenuDivider(),
        item('insert', 'Insert row above', Icons.add, shortcut: 'Ctrl+Shift+=', enabled: planEditable),
        item(
          'delete',
          'Delete row${rows.length > 1 ? 's' : ''}',
          Icons.delete_outline,
          shortcut: 'Ctrl+-',
          enabled: planEditable && rows.isNotEmpty,
        ),
        item(
          'indent',
          'Indent (put inside row above)',
          Icons.format_indent_increase,
          shortcut: 'Alt+Shift+→',
          enabled: planEditable && rows.isNotEmpty,
        ),
        item(
          'outdent',
          'Outdent',
          Icons.format_indent_decrease,
          shortcut: 'Alt+Shift+←',
          enabled: planEditable && rows.isNotEmpty,
        ),
        item(
          'up',
          'Move up',
          Icons.arrow_upward,
          shortcut: 'Alt+Shift+↑',
          enabled: planEditable && rows.isNotEmpty,
        ),
        item(
          'down',
          'Move down',
          Icons.arrow_downward,
          shortcut: 'Alt+Shift+↓',
          enabled: planEditable && rows.isNotEmpty,
        ),
        item(
          'type',
          allGroups ? 'Make activity' : 'Make group',
          Icons.folder_outlined,
          enabled: planEditable && rows.isNotEmpty,
        ),
        const PopupMenuDivider(),
        item('collapse', 'Collapse all groups', Icons.unfold_less),
        item('expand', 'Expand all groups', Icons.unfold_more),
      ],
    );
    if (!mounted || pick == null) return;
    switch (pick) {
      case 'cut':
        await copy(cut: true);
      case 'copy':
        await copy();
      case 'paste':
        await pasteFromClipboard();
      case 'fill':
        _report(c.fillDown(), verb: 'Filled', quietSuccess: true);
      case 'insert':
        run(c.insertRows);
      case 'delete':
        deleteRows();
      case 'indent':
        run(c.indent);
      case 'outdent':
        run(c.outdent);
      case 'up':
        run(() => c.moveRows(-1));
      case 'down':
        run(() => c.moveRows(1));
      case 'type':
        final typeCol = c.columns.indexWhere((s) => s.col == Col.type);
        final keepA = c.anchor, keepF = c.focus;
        c.anchor = CellPos(c.selTop, typeCol);
        c.focus = CellPos(math.min(c.selBottom, c.visible.length - 1), typeCol);
        _paste(allGroups ? 'Activity' : 'Group');
        c.anchor = keepA;
        c.focus = keepF;
      case 'collapse':
        c.setAllCollapsed(true);
      case 'expand':
        c.setAllCollapsed(false);
    }
    _focus.requestFocus();
  }

  // ─── Build ──────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) => LayoutBuilder(builder: (context, box) => _build(box.maxWidth));

  Widget _build(double maxWidth) {
    final cols = c.columns;
    final namesW = kGutterW + cols.take(c.nameColIndex + 1).fold<double>(0, (w, s) => w + s.width);
    _freezeNames = maxWidth >= namesW + 160;
    final frozen = _frozenCount;
    final frozenW = kGutterW + cols.take(frozen).fold<double>(0, (w, s) => w + s.width);
    final restW = cols.skip(frozen).fold<double>(0, (w, s) => w + s.width);
    final problems = <int, Map<Col, String>>{};
    for (final r in c.visible) {
      final p = c.rowProblems(r);
      if (p.isNotEmpty) problems[r.uid] = p;
    }

    return Listener(
      onPointerUp: (_) => _dragging = false,
      onPointerCancel: (_) => _dragging = false,
      child: Focus(
        focusNode: _focus,
        onKeyEvent: _onKey,
        autofocus: true,
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(
              width: frozenW,
              decoration: BoxDecoration(
                border: Border(right: BorderSide(color: Colors.grey.shade400)),
              ),
              child: Column(
                children: [
                  _header(cols, 0, frozen, gutter: true),
                  Expanded(
                    child: ScrollConfiguration(
                      // One scrollbar is enough: the scrolling part shows it.
                      behavior: ScrollConfiguration.of(context).copyWith(scrollbars: false),
                      child: ListView.builder(
                        controller: _frozenVert,
                        itemExtent: widget.rowHeight,
                        itemCount: c.displayRowCount,
                        itemBuilder: (ctx, i) => _row(i, cols, problems, 0, frozen, gutter: true),
                      ),
                    ),
                  ),
                ],
              ),
            ),
            Expanded(
              child: Scrollbar(
                controller: _horizontal,
                thumbVisibility: true,
                notificationPredicate: (n) => n.depth == 0,
                child: SingleChildScrollView(
                  controller: _horizontal,
                  scrollDirection: Axis.horizontal,
                  child: SizedBox(
                    width: restW,
                    child: Column(
                      children: [
                        _header(cols, frozen, cols.length),
                        Expanded(
                          child: ListView.builder(
                            controller: widget.vertical,
                            itemExtent: widget.rowHeight,
                            itemCount: c.displayRowCount,
                            itemBuilder: (ctx, i) => _row(i, cols, problems, frozen, cols.length),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _header(List<ColSpec> cols, int from, int to, {bool gutter = false}) {
    final style = TextStyle(
      fontSize: 11,
      fontWeight: FontWeight.w700,
      color: Colors.grey.shade600,
      letterSpacing: 0.4,
    );
    return Container(
      height: widget.headerHeight,
      decoration: BoxDecoration(
        color: Colors.grey.shade50,
        border: Border(bottom: BorderSide(color: Colors.grey.shade300)),
      ),
      child: Row(
        children: [
          if (gutter)
            GestureDetector(
              onTap: () {
                c.selectAll();
                _focus.requestFocus();
              },
              child: Container(
                width: kGutterW,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  border: Border(right: BorderSide(color: Colors.grey.shade300)),
                ),
                child: Icon(Icons.select_all, size: 14, color: Colors.grey.shade400),
              ),
            ),
          for (var i = from; i < to; i++)
            Tooltip(
              message: cols[i].hint ?? '',
              waitDuration: const Duration(milliseconds: 600),
              child: Container(
                width: cols[i].width,
                padding: const EdgeInsets.symmetric(horizontal: 6),
                alignment: cols[i].numeric ? Alignment.centerRight : Alignment.centerLeft,
                decoration: BoxDecoration(
                  color: i >= c.selLeft && i <= c.selRight ? kSheetBrand.withValues(alpha: 0.08) : null,
                  border: Border(right: BorderSide(color: Colors.grey.shade200)),
                ),
                child: Text(cols[i].label, maxLines: 1, overflow: TextOverflow.clip, style: style),
              ),
            ),
        ],
      ),
    );
  }

  Widget _row(
    int i,
    List<ColSpec> cols,
    Map<int, Map<Col, String>> problems,
    int from,
    int to, {
    bool gutter = false,
  }) {
    final r = c.rowAt(i);
    final rowSelected = i >= c.selTop && i <= c.selBottom;
    final rowProblems = r == null ? const <Col, String>{} : (problems[r.uid] ?? const {});
    return Row(
      children: [
        if (gutter)
          Listener(
            onPointerDown: (e) => _pointerDownGutter(e, i),
            child: MouseRegion(
              onEnter: (_) => _enterCell(i, c.focus.col),
              child: Container(
                width: kGutterW,
                alignment: Alignment.centerRight,
                padding: const EdgeInsets.only(right: 6),
                decoration: BoxDecoration(
                  color: rowSelected ? kSheetBrand.withValues(alpha: 0.10) : Colors.grey.shade50,
                  border: Border(
                    right: BorderSide(color: Colors.grey.shade300),
                    bottom: BorderSide(color: Colors.grey.shade200),
                  ),
                ),
                child: Text(
                  r == null ? '' : '${c.rowNumber(r)}',
                  style: TextStyle(
                    fontSize: 11,
                    color: rowProblems.isNotEmpty ? kSheetError : Colors.grey.shade500,
                    fontWeight: rowSelected ? FontWeight.w700 : FontWeight.w400,
                  ),
                ),
              ),
            ),
          ),
        for (var j = from; j < to; j++) _cell(i, j, r, cols[j], rowProblems[cols[j].col]),
      ],
    );
  }

  Widget _cell(int row, int col, SheetRow? r, ColSpec spec, String? problem) {
    final active = c.focus.row == row && c.focus.col == col;
    final selected = c.isSelected(row, col);
    final editingHere = active && c.editing;
    final group = r?.isGroup ?? false;
    final locked = r != null && c.lockReason(r, spec.col) != null;

    Color bg = group ? kSheetGroupBg : Colors.white;
    if (spec.col == Col.id || (locked && c.mode == SheetMode.progress && !group)) {
      bg = const Color(0xFFFAFAFB);
    }
    if (selected && !active) bg = Color.alphaBlend(kSheetBrand.withValues(alpha: 0.12), bg);

    Widget content;
    if (editingHere) {
      if (_editorKeySession != c.editSession) {
        _editorKey = GlobalKey<_CellEditorState>();
        _editorKeySession = c.editSession;
      }
      content = _CellEditor(
        key: _editorKey,
        controller: c,
        session: c.editSession,
        col: spec.col,
        initial: c.editText,
        byTyping: c.editByTyping,
        onCommit: _commitAndMove,
        onCancel: _cancelEdit,
      );
    } else {
      content = _cellContent(r, spec, locked);
    }

    Widget cell = Container(
      width: spec.width,
      height: widget.rowHeight,
      decoration: BoxDecoration(
        color: bg,
        border: Border(
          right: BorderSide(color: Colors.grey.shade200),
          bottom: BorderSide(color: Colors.grey.shade200),
        ),
      ),
      foregroundDecoration: active
          ? BoxDecoration(border: Border.all(color: kSheetBrand, width: 2))
          : problem != null
          ? BoxDecoration(border: Border.all(color: kSheetError.withValues(alpha: 0.7)))
          : null,
      child: content,
    );
    if (problem != null && !editingHere) {
      cell = Tooltip(message: problem, waitDuration: const Duration(milliseconds: 250), child: cell);
    }
    return Listener(
      onPointerDown: (e) => _pointerDownCell(e, row, col),
      child: MouseRegion(
        onEnter: (_) => _enterCell(row, col),
        cursor: SystemMouseCursors.cell,
        child: GestureDetector(onDoubleTap: () => startEdit(), child: cell),
      ),
    );
  }

  Widget _cellContent(SheetRow? r, ColSpec spec, bool locked) {
    if (r == null) return const SizedBox.shrink();
    final g = r.isGroup;
    final text = c.cellText(r, spec.col);
    var color = const Color(0xFF1F2937);
    if (spec.col == Col.id || (locked && c.mode == SheetMode.progress)) color = Colors.grey.shade600;
    if (g && spec.col != Col.name && spec.col != Col.type) color = Colors.grey.shade700;
    if (spec.col == Col.start && r.preds.isNotEmpty && !g) color = Colors.grey.shade700;
    if (spec.col == Col.variance && r.variance != null) {
      color = r.variance! > 0 ? kSheetError : (r.variance! < 0 ? const Color(0xFF2E7D32) : color);
    }
    final style = TextStyle(
      fontSize: 12.5,
      color: color,
      fontWeight: g && (spec.col == Col.name || spec.col == Col.days) ? FontWeight.w700 : FontWeight.w400,
      fontStyle: spec.col == Col.start && r.preds.isNotEmpty && !g ? FontStyle.italic : FontStyle.normal,
    );

    if (spec.col == Col.name) {
      final kids = c.hasChildren(r);
      final collapsed = c.collapsed.contains(r.uid);
      return Padding(
        padding: EdgeInsets.only(left: 4.0 + r.depth * 16),
        child: Row(
          children: [
            if (g && kids)
              InkWell(
                onTap: () => c.toggleCollapse(r),
                child: Icon(
                  collapsed ? Icons.chevron_right : Icons.expand_more,
                  size: 16,
                  color: Colors.grey.shade700,
                ),
              )
            else
              SizedBox(
                width: 16,
                child: !g && r.days == 0
                    ? Icon(Icons.diamond_outlined, size: 11, color: Colors.grey.shade600)
                    : null,
              ),
            const SizedBox(width: 2),
            Expanded(
              child: Text(text, maxLines: 1, overflow: TextOverflow.ellipsis, style: style),
            ),
          ],
        ),
      );
    }
    if (spec.col == Col.type) {
      return Padding(
        padding: const EdgeInsets.symmetric(horizontal: 6),
        child: Row(
          children: [
            Icon(
              g ? Icons.folder_outlined : Icons.task_alt,
              size: 13,
              color: g ? const Color(0xFF1A1A2E) : kSheetBrand,
            ),
            const SizedBox(width: 4),
            Text(text, style: style.copyWith(fontSize: 12)),
          ],
        ),
      );
    }
    if (spec.col == Col.pct && r.pct != null) {
      return Stack(
        children: [
          Positioned(
            left: 0,
            top: 0,
            bottom: 0,
            width: spec.width * (r.pct!.clamp(0, 100) / 100),
            child: Container(color: const Color(0xFF2E7D32).withValues(alpha: 0.14)),
          ),
          Container(
            alignment: Alignment.centerRight,
            padding: const EdgeInsets.symmetric(horizontal: 6),
            child: Text(text, style: style),
          ),
        ],
      );
    }
    return Container(
      alignment: spec.numeric ? Alignment.centerRight : Alignment.centerLeft,
      padding: const EdgeInsets.symmetric(horizontal: 6),
      child: Text(text, maxLines: 1, overflow: TextOverflow.ellipsis, style: style),
    );
  }
}

// ─── In-cell editor ───────────────────────────────────────────────────────────

const _dateCols = {Col.start, Col.finish, Col.actStart, Col.actFinish};
const _listCols = {Col.type, Col.floor};

class _CellEditor extends StatefulWidget {
  final SheetController controller;
  final int session;
  final Col col;
  final String initial;
  final bool byTyping;
  final void Function(String text, int dRow, int dCol) onCommit;
  final VoidCallback onCancel;

  const _CellEditor({
    super.key,
    required this.controller,
    required this.session,
    required this.col,
    required this.initial,
    required this.byTyping,
    required this.onCommit,
    required this.onCancel,
  });

  @override
  State<_CellEditor> createState() => _CellEditorState();
}

class _CellEditorState extends State<_CellEditor> {
  late final TextEditingController _text = TextEditingController(text: widget.initial)
    ..selection = TextSelection.collapsed(offset: widget.initial.length);
  final _focus = FocusNode(debugLabel: 'cell-editor');
  final _link = LayerLink();
  final _portal = OverlayPortalController();
  List<String> _options = [];
  int _highlight = -1;
  bool _done = false;

  /// On the web the browser's input can attach after the first typed letter was put in
  /// the editor and overwrite it; the first real change puts that letter back.
  late bool _guardFirstChar = widget.byTyping && widget.initial.isNotEmpty;

  String get text => _highlight >= 0 && _highlight < _options.length ? _options[_highlight] : _text.text;

  @override
  void initState() {
    super.initState();
    _text.addListener(_restoreFirstChar);
    _text.addListener(_refreshOptions);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _focus.requestFocus();
      _refreshOptions();
      context.findAncestorStateOfType<SheetGridState>()?.drainPending();
    });
  }

  @override
  void dispose() {
    _text.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _restoreFirstChar() {
    if (!_guardFirstChar) return;
    final t = _text.text;
    if (t == widget.initial) return;
    _guardFirstChar = false;
    if (t.isNotEmpty && !t.startsWith(widget.initial)) {
      final fixed = widget.initial + t;
      _text.value = TextEditingValue(
        text: fixed,
        selection: TextSelection.collapsed(offset: fixed.length),
      );
    }
  }

  void _refreshOptions() {
    if (!_listCols.contains(widget.col)) return;
    final typed = _text.text;
    final opts = widget.controller.suggestions(widget.col, typed);
    setState(() {
      _options = opts;
      // Typing narrows the list and picks the best match; an untouched cell picks nothing.
      _highlight = typed.trim().isEmpty || opts.isEmpty ? -1 : 0;
      if (typed == widget.initial && !widget.byTyping) _highlight = opts.indexOf(typed);
    });
    if (_options.isNotEmpty) {
      _portal.show();
    } else {
      _portal.hide();
    }
  }

  void _commit(int dRow, int dCol) {
    if (_done) return;
    _done = true;
    widget.onCommit(text, dRow, dCol);
    _done = false;
  }

  Future<void> _pickDate() async {
    final current = (() {
      try {
        return parseDateText(_text.text);
      } catch (_) {
        return null;
      }
    })();
    final picked = await showDatePicker(
      context: context,
      initialDate: current ?? DateTime.now(),
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
    );
    if (picked != null && mounted) {
      _text.text = fmtDmy(picked);
      _commit(0, 0);
    } else {
      _focus.requestFocus();
    }
  }

  KeyEventResult _onKey(FocusNode node, KeyEvent e) {
    if (e is! KeyDownEvent && e is! KeyRepeatEvent) return KeyEventResult.ignored;
    final shift = HardwareKeyboard.instance.isShiftPressed;
    final alt = HardwareKeyboard.instance.isAltPressed;
    final k = e.logicalKey;
    final listOpen = _options.isNotEmpty;
    if (k == LogicalKeyboardKey.escape) {
      widget.onCancel();
      return KeyEventResult.handled;
    }
    if (k == LogicalKeyboardKey.enter || k == LogicalKeyboardKey.numpadEnter) {
      _commit(shift ? -1 : 1, 0);
      return KeyEventResult.handled;
    }
    if (k == LogicalKeyboardKey.tab) {
      _commit(0, shift ? -1 : 1);
      return KeyEventResult.handled;
    }
    if (alt && k == LogicalKeyboardKey.arrowDown && _dateCols.contains(widget.col)) {
      _pickDate();
      return KeyEventResult.handled;
    }
    if (listOpen && (k == LogicalKeyboardKey.arrowDown || k == LogicalKeyboardKey.arrowUp)) {
      setState(() {
        final n = _options.length;
        _highlight = k == LogicalKeyboardKey.arrowDown
            ? (_highlight + 1) % n
            : (_highlight <= 0 ? n - 1 : _highlight - 1);
      });
      return KeyEventResult.handled;
    }
    if (widget.byTyping) {
      // Excel "enter mode": arrows finish the cell and move.
      if (k == LogicalKeyboardKey.arrowDown) return _move(1, 0);
      if (k == LogicalKeyboardKey.arrowUp) return _move(-1, 0);
      if (k == LogicalKeyboardKey.arrowLeft) return _move(0, -1);
      if (k == LogicalKeyboardKey.arrowRight) return _move(0, 1);
    }
    return KeyEventResult.ignored;
  }

  int get session => widget.session;
  bool get hasFocus => _focus.hasFocus;
  void focusEditor() => _focus.requestFocus();

  /// A key typed while this editor was opening: act on it as if it had been typed here.
  void applyKey(KeyEvent e) {
    if (_onKey(_focus, e) == KeyEventResult.handled) return;
    final ch = e.character;
    if (ch != null && ch.isNotEmpty && ch.codeUnitAt(0) >= 32) {
      final t = _text.text + ch;
      _text.value = TextEditingValue(
        text: t,
        selection: TextSelection.collapsed(offset: t.length),
      );
    }
  }

  KeyEventResult _move(int dr, int dc) {
    _commit(dr, dc);
    return KeyEventResult.handled;
  }

  @override
  Widget build(BuildContext context) {
    final isDate = _dateCols.contains(widget.col);
    final numeric = specOf(widget.col).numeric;
    return CompositedTransformTarget(
      link: _link,
      child: OverlayPortal(
        controller: _portal,
        overlayChildBuilder: (_) => CompositedTransformFollower(
          link: _link,
          showWhenUnlinked: false,
          targetAnchor: Alignment.bottomLeft,
          child: Align(
            alignment: Alignment.topLeft,
            child: _OptionsList(
              options: _options,
              highlight: _highlight,
              onPick: (i) {
                setState(() => _highlight = i);
                _commit(0, 0);
              },
            ),
          ),
        ),
        child: Focus(
          onKeyEvent: _onKey,
          child: Container(
            color: Colors.white,
            padding: const EdgeInsets.only(left: 6),
            child: Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _text,
                    focusNode: _focus,
                    textAlign: numeric ? TextAlign.right : TextAlign.left,
                    style: const TextStyle(fontSize: 12.5),
                    decoration: const InputDecoration(
                      isDense: true,
                      border: InputBorder.none,
                      contentPadding: EdgeInsets.symmetric(vertical: 8),
                    ),
                    onSubmitted: (_) => _commit(1, 0),
                  ),
                ),
                if (isDate)
                  InkWell(
                    onTap: _pickDate,
                    child: const Padding(
                      padding: EdgeInsets.symmetric(horizontal: 4),
                      child: Icon(Icons.calendar_today, size: 13, color: kSheetBrand),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _OptionsList extends StatelessWidget {
  final List<String> options;
  final int highlight;
  final ValueChanged<int> onPick;

  const _OptionsList({required this.options, required this.highlight, required this.onPick});

  @override
  Widget build(BuildContext context) {
    return Material(
      elevation: 6,
      borderRadius: BorderRadius.circular(6),
      color: Colors.white,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minWidth: 160, maxWidth: 260, maxHeight: 220),
        child: ListView.builder(
          padding: const EdgeInsets.symmetric(vertical: 4),
          shrinkWrap: true,
          itemCount: options.length,
          itemBuilder: (ctx, i) => InkWell(
            onTap: () => onPick(i),
            child: Container(
              color: i == highlight ? kSheetBrand.withValues(alpha: 0.1) : null,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
              child: Text(options[i], style: const TextStyle(fontSize: 12.5)),
            ),
          ),
        ),
      ),
    );
  }
}
