import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../services/quarterly_plan_api.dart';
import 'qp_widgets.dart';

/// Tab 2: Quantity Planning Sheet (PQS) for one project and FY quarter.
///
/// Each block is a green high-level row (a work item head office picks from the list), the
/// low-level rows the project team types under it, and a Total row that only sums.
class QpPqsTab extends StatefulWidget {
  const QpPqsTab({super.key});

  @override
  State<QpPqsTab> createState() => _QpPqsTabState();
}

// sheet colours, after the Excel PQS
const _cTitle = Color(0xFF95B3D7);
const _cHead = Color(0xFFDCE6F1);
const _cHigh = Color(0xFFA9D08E);
const _cTotal = Color(0xFFFCE4D6);
const _cLine = Color(0xFFB0B7C3);
const _cReadOnly = Color(0xFFF7F8FA);
const _cDeadline = Color(0xFFFFF4E0); // the Deadline row

// column widths
const double _wSno = 48, _wDesc = 320, _wUnit = 64;
const double _wMonth = 100, _wTot = 110, _wDate = 124, _wRem = 240, _wAct = 44;
const double _rowH = 38, _headH = 28, _dlH = 34;
const double _tableW =
    _wSno + _wDesc + _wUnit + 3 * _wMonth + _wTot + 3 * _wMonth + _wTot + 2 * _wDate + _wRem + _wAct;

class _QpPqsTabState extends State<QpPqsTab> {
  PqsOptions? _options;
  int? _projectId;
  int _fy = 0;
  int _quarter = 1;

  PqsSheet? _sheet;
  String _saved = ''; // the sheet as loaded / saved, to know about unsaved changes
  bool _loadingOptions = true;
  bool _loadingSheet = false;
  bool _saving = false;
  String? _error;

  final _hScroll = ScrollController();

  @override
  void initState() {
    super.initState();
    _loadOptions();
  }

  @override
  void dispose() {
    _hScroll.dispose();
    super.dispose();
  }

  String _msg(Object e) => e.toString().replaceFirst('Exception: ', '');

  Future<void> _loadOptions() async {
    setState(() {
      _loadingOptions = true;
      _error = null;
    });
    try {
      final o = await PqsApi.options();
      if (!mounted) return;
      setState(() {
        _options = o;
        _fy = o.defaultFy;
        _quarter = o.defaultQuarter;
        if (o.projects.length == 1) _projectId = o.projects.first.id;
      });
      if (_projectId != null) await _loadSheet();
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _loadingOptions = false);
    }
  }

  Future<void> _loadSheet() async {
    final pid = _projectId;
    if (pid == null) return;
    setState(() {
      _loadingSheet = true;
      _error = null;
    });
    try {
      final s = await PqsApi.get(pid, _fy, _quarter);
      if (!mounted) return;
      setState(() {
        _sheet = s;
        _saved = jsonEncode(s.toJson());
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _sheet = null;
          _error = _msg(e);
        });
      }
    } finally {
      if (mounted) setState(() => _loadingSheet = false);
    }
  }

  bool get _dirty => _sheet != null && jsonEncode(_sheet!.toJson()) != _saved;
  bool get _canEdit =>
      _sheet != null && (_sheet!.editHigh || _sheet!.editLow || _sheet!.setDeadlines);

  Future<bool> _confirm(String title, String body, {String ok = 'Discard'}) async {
    final r = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
        content: Text(body),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: kQpBrand),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(ok),
          ),
        ],
      ),
    );
    return r ?? false;
  }

  Future<bool> _leaveOk() async {
    if (!_dirty) return true;
    return _confirm('Discard unsaved changes?', 'Your changes to this sheet are not saved yet.');
  }

  // ─── pickers ────────────────────────────────────────────────────────────

  Future<void> _pickProject() async {
    final o = _options!;
    final id = await _pickOne<int>(
      title: 'Project',
      searchable: o.projects.length > 6,
      options: [for (final p in o.projects) (p.id, p.name, p.code)],
      selected: _projectId,
    );
    if (id == null || id == _projectId || !await _leaveOk()) return;
    setState(() => _projectId = id);
    await _loadSheet();
  }

  Future<void> _pickQuarter() async {
    final q = await _pickOne<int>(
      title: 'Quarter',
      options: [for (final q in [1, 2, 3, 4]) (q, 'Q$q', kQuarterMonths[q])],
      selected: _quarter,
    );
    if (q == null || q == _quarter || !await _leaveOk()) return;
    setState(() => _quarter = q);
    await _loadSheet();
  }

  Future<void> _pickFy() async {
    final y = await _pickOne<int>(
      title: 'Financial year',
      options: [for (final f in _options!.fyOptions) (f.fyYear, f.label, 'Apr ${f.fyYear} – Mar ${f.fyYear + 1}')],
      selected: _fy,
    );
    if (y == null || y == _fy || !await _leaveOk()) return;
    setState(() => _fy = y);
    await _loadSheet();
  }

  Future<T?> _pickOne<T>({
    required String title,
    required List<(T, String, String?)> options,
    T? selected,
    bool searchable = false,
  }) {
    return showDialog<T>(
      context: context,
      builder: (ctx) {
        var query = '';
        return StatefulBuilder(builder: (ctx, setLocal) {
          final words = query.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty);
          final shown = options.where((o) => words.every('${o.$2} ${o.$3 ?? ''}'.toLowerCase().contains)).toList();
          return AlertDialog(
            titlePadding: const EdgeInsets.fromLTRB(20, 18, 20, 4),
            contentPadding: const EdgeInsets.fromLTRB(8, 8, 8, 8),
            title: Text(title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
            content: SizedBox(
              width: 380,
              child: Column(mainAxisSize: MainAxisSize.min, children: [
                if (searchable)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
                    child: TextField(
                      autofocus: true,
                      decoration: InputDecoration(
                        isDense: true,
                        prefixIcon: const Icon(Icons.search, size: 18),
                        hintText: 'Search',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
                      ),
                      onChanged: (v) => setLocal(() => query = v),
                    ),
                  ),
                Flexible(
                  child: ListView(shrinkWrap: true, children: [
                    for (final o in shown)
                      ListTile(
                        dense: true,
                        selected: o.$1 == selected,
                        selectedColor: kQpBrand,
                        title: Text(o.$2),
                        subtitle: o.$3 == null ? null : Text(o.$3!),
                        trailing: o.$1 == selected ? const Icon(Icons.check, size: 18) : null,
                        onTap: () => Navigator.pop(ctx, o.$1),
                      ),
                    if (shown.isEmpty)
                      const Padding(
                        padding: EdgeInsets.all(16),
                        child: Text('No match', style: TextStyle(color: kQpMuted)),
                      ),
                  ]),
                ),
              ]),
            ),
          );
        });
      },
    );
  }

  // ─── editing ────────────────────────────────────────────────────────────

  void _changed() => setState(() {});

  void _addBlock() {
    setState(() => _sheet!.blocks.add(PqsBlock()));
  }

  Future<void> _removeBlock(PqsBlock b) async {
    final s = _sheet!;
    final filled = b.rows.where((r) => !r.isEmpty).length;
    if (filled > 0 || b.id != null) {
      final ok = await _confirm(
        'Remove ${_itemLabel(b)}?',
        filled > 0
            ? 'Its $filled row${filled == 1 ? '' : 's'} entered by the project team will be removed too, '
                'once you save.'
            : 'It will be removed from the sheet once you save.',
        ok: 'Remove',
      );
      if (!ok) return;
    }
    setState(() => s.blocks.remove(b));
  }

  void _addRow(PqsBlock b) => setState(() => b.rows.add(PqsRow()));

  Future<void> _removeRow(PqsBlock b, PqsRow r) async {
    if (!r.isEmpty) {
      final ok = await _confirm(
        'Remove row ${_rowNo(b.rows.indexOf(r))}?',
        r.description.trim().isEmpty ? 'The row has values in it.' : '"${r.description.trim()}" will be removed once you save.',
        ok: 'Remove',
      );
      if (!ok) return;
    }
    setState(() => b.rows.remove(r));
  }

  String? _validate() {
    final s = _sheet!;
    for (var i = 0; i < s.blocks.length; i++) {
      final b = s.blocks[i];
      if (b.itemKey == null) return 'Work item ${i + 1}: choose a work description from the list.';
      if (!s.editLow) continue;
      for (var j = 0; j < b.rows.length; j++) {
        final r = b.rows[j];
        final where = '${_itemLabel(b)}, row ${_rowNo(j)}';
        if (r.description.trim().isEmpty) return '$where: type a work description or remove the row.';
        if (r.startDate != null && r.finishDate != null && r.finishDate!.isBefore(r.startDate!)) {
          return '$where: finish date is before the start date.';
        }
      }
    }
    return null;
  }

  Future<void> _save() async {
    final problem = _validate();
    if (problem != null) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(problem)));
      return;
    }
    setState(() => _saving = true);
    try {
      final s = await PqsApi.save(_sheet!);
      if (!mounted) return;
      setState(() {
        _sheet = s;
        _saved = jsonEncode(s.toJson());
      });
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text('Sheet saved. The Summary Sheet now shows these totals.'),
        duration: Duration(seconds: 3),
      ));
    } on PqsConflict catch (e) {
      if (!mounted) return;
      final reload = await _confirm('Sheet changed', e.message, ok: 'Reload (lose my changes)');
      if (reload) await _loadSheet();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(_msg(e))));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _discard() async {
    if (await _leaveOk()) await _loadSheet();
  }

  String _itemLabel(PqsBlock b) {
    for (final it in _sheet!.items) {
      if (it.key == b.itemKey) return it.label;
    }
    return 'New work item';
  }

  String _unit(PqsBlock b) {
    for (final it in _sheet!.items) {
      if (it.key == b.itemKey) return it.unit;
    }
    return '';
  }

  static String _rowNo(int i) => i < 26 ? String.fromCharCode(97 + i) : '${i + 1}';

  static String _date(DateTime d) =>
      '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';

  // ─── build ──────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final pad = c.maxWidth < 600 ? 12.0 : 24.0;
      final s = _sheet;
      // Scrolling the rows up first slides the filter bar away, leaving the sheet's own
      // header pinned at the top; scrolling back, the rows reach their top before the
      // filter bar comes back (NestedScrollView's default coordination).
      return Padding(
        padding: EdgeInsets.symmetric(horizontal: pad),
        child: NestedScrollView(
          headerSliverBuilder: (context, _) => [
            SliverToBoxAdapter(
              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                const SizedBox(height: 16),
                _filterBar(c.maxWidth - 2 * pad),
                const SizedBox(height: 12),
                if (s != null && s.exists && _error == null) _existingNotice(s),
                if (s != null && s.planLocked && _error == null) _lockNotice(s),
              ]),
            ),
          ],
          body: Padding(padding: const EdgeInsets.only(bottom: 12), child: _body()),
        ),
      );
    });
  }

  String get _projectText {
    final o = _options;
    if (o == null) return '…';
    if (o.projects.isEmpty) return 'No projects shared with you';
    for (final p in o.projects) {
      if (p.id == _projectId) return p.name;
    }
    return 'Select a project';
  }

  Widget _filterBar(double width) {
    final o = _options;
    final phone = width < 600;
    final inner = width - 32;
    final wProject = phone ? inner : 280.0;
    final wHalf = phone ? (inner - 12) / 2 : 160.0;
    final s = _sheet;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: kQpBorder),
      ),
      child: Wrap(
        spacing: 12,
        runSpacing: 12,
        crossAxisAlignment: WrapCrossAlignment.end,
        children: [
          FilterField(
            label: 'PROJECT',
            value: _projectText,
            icon: Icons.apartment_outlined,
            width: wProject,
            onTap: o == null || o.projects.isEmpty || _saving ? null : _pickProject,
          ),
          FilterField(
            label: 'QUARTER',
            value: o == null ? '…' : 'Q$_quarter · ${kQuarterMonths[_quarter]}',
            icon: Icons.date_range_outlined,
            width: wHalf,
            onTap: o == null || _saving ? null : _pickQuarter,
          ),
          FilterField(
            label: 'FINANCIAL YEAR',
            value: o == null ? '…' : fyLabel(_fy),
            icon: Icons.calendar_today_outlined,
            width: wHalf,
            onTap: o == null || _saving ? null : _pickFy,
          ),
          if (s != null && _canEdit) ...[
            SizedBox(
              height: 40,
              child: FilledButton.icon(
                style: FilledButton.styleFrom(
                  backgroundColor: kQpBrand,
                  padding: const EdgeInsets.symmetric(horizontal: 18),
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                ),
                onPressed: !_dirty || _saving ? null : _save,
                icon: _saving
                    ? const SizedBox(
                        width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                    : const Icon(Icons.save_outlined, size: 18),
                label: const Text('Save sheet'),
              ),
            ),
            if (_dirty)
              SizedBox(
                height: 40,
                child: OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: kQpMuted,
                    shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                  ),
                  onPressed: _saving ? null : _discard,
                  child: const Text('Discard changes'),
                ),
              ),
          ],
          if (s != null) _statusLine(s),
        ],
      ),
    );
  }

  Widget _statusLine(PqsSheet s) {
    final role = s.setDeadlines && s.editLow
        ? 'Admin: you set the work items, the rows under them and the deadlines'
        : s.setDeadlines
            ? 'Head office: you set the work items (green rows) and the deadlines; '
                'the project manager fills the rows under them'
            : s.editLow
                ? (s.editPlan
                    ? 'Project manager: you add and change the rows under each work item until the planned deadline'
                    : 'Project manager: you fill achieved quantities within each month\'s deadline')
                : 'View only';
    final saved = s.updatedAt == null
        ? 'Not saved yet'
        : 'Last saved ${_date(s.updatedAt!)} ${s.updatedAt!.hour.toString().padLeft(2, '0')}:'
            '${s.updatedAt!.minute.toString().padLeft(2, '0')}${s.updatedBy == null ? '' : ' by ${s.updatedBy}'}';
    // at least the buttons' height; grows when the role line wraps on a narrow screen
    return ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 40),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        mainAxisAlignment: MainAxisAlignment.center,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(_dirty ? 'Unsaved changes' : saved,
              style: TextStyle(
                  fontSize: 12,
                  color: _dirty ? kWarn : kQpMuted,
                  fontWeight: _dirty ? FontWeight.w600 : FontWeight.normal)),
          Text(role, style: const TextStyle(fontSize: 12, color: kQpMuted)),
        ],
      ),
    );
  }

  Widget _body() {
    if (_loadingOptions || (_loadingSheet && _sheet == null)) {
      return const Center(child: CircularProgressIndicator());
    }
    // The space under the filter bar can be very short on a small window, so the
    // messages below scroll rather than overflow.
    if (_error != null) {
      return Center(
        child: SingleChildScrollView(
        padding: const EdgeInsets.all(12),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Icon(Icons.error_outline, color: kBad, size: 36),
          const SizedBox(height: 8),
          Text(_error!, style: const TextStyle(color: kBad), textAlign: TextAlign.center),
          const SizedBox(height: 12),
          OutlinedButton(onPressed: _options == null ? _loadOptions : _loadSheet, child: const Text('Try again')),
        ]),
        ),
      );
    }
    final s = _sheet;
    if (s == null || _projectId == null) {
      return _panel(Center(
        child: SingleChildScrollView(
        padding: const EdgeInsets.all(12),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Icon(Icons.apartment_outlined, size: 48, color: Colors.grey.shade400),
          const SizedBox(height: 12),
          const Text('Select a project',
              style: TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kQpInk)),
          const SizedBox(height: 4),
          const Text('Its Quantity Planning Sheet for the chosen quarter opens here.',
              textAlign: TextAlign.center, style: TextStyle(color: kQpMuted)),
        ]),
        ),
      ));
    }
    return Stack(children: [
      Positioned.fill(child: _panel(_table(s))),
      if (_loadingSheet || _saving)
        const Positioned(top: 0, left: 0, right: 0, child: LinearProgressIndicator(minHeight: 2)),
    ]);
  }

  Widget _existingNotice(PqsSheet s) {
    final what = s.editHigh && s.editLow
        ? 'Change it below and save.'
        : s.editHigh
            ? 'Change the work items below and save.'
            : s.editLow
                ? (s.editPlan
                    ? 'Change the rows below and save.'
                    : 'Fill achieved quantities within their deadlines below and save.')
                : s.setDeadlines
                    ? 'You can change the deadlines.'
                    : 'You can view it.';
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: kQpBrand.withValues(alpha: 0.06),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: kQpBrand.withValues(alpha: 0.25)),
      ),
      child: Row(children: [
        const Icon(Icons.info_outline, size: 16, color: kQpBrand),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            'Planning data for ${fyLabel(s.fyYear)} Q${s.quarter} already exists for ${s.projectName}. $what',
            style: const TextStyle(fontSize: 13, color: kQpInk),
          ),
        ),
      ]),
    );
  }

  Widget _lockNotice(PqsSheet s) {
    final admin = s.setDeadlines && s.editLow;
    final rest = admin
        ? 'As an admin you can still change everything.'
        : s.editLow
            ? 'Rows and planned quantities can no longer change; '
                'fill achieved quantities within each month\'s deadline.'
            : 'Work items, rows and planned quantities can no longer change.'
                '${s.setDeadlines ? ' You can still move the deadlines.' : ''}';
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: kWarn.withValues(alpha: 0.07),
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: kWarn.withValues(alpha: 0.35)),
      ),
      child: Row(children: [
        const Icon(Icons.lock_outline, size: 16, color: kWarn),
        const SizedBox(width: 8),
        Expanded(
          child: Text('The planned-quantity deadline (${_date(s.planDeadline)}) has passed. $rest',
              style: const TextStyle(fontSize: 13, color: kQpInk)),
        ),
      ]),
    );
  }

  Widget _panel(Widget child) => Container(
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: kQpBorder),
        ),
        clipBehavior: Clip.antiAlias,
        child: child,
      );

  // ─── the sheet ──────────────────────────────────────────────────────────

  Widget _table(PqsSheet s) {
    final rows = <Widget>[];
    for (var i = 0; i < s.blocks.length; i++) {
      final b = s.blocks[i];
      rows.add(_highRow(s, b, i));
      for (var j = 0; j < b.rows.length; j++) {
        rows.add(_lowRow(s, b, b.rows[j], j));
      }
      if (s.editPlan && b.itemKey != null) rows.add(_rowButtons(b));
      rows.add(_totalRow(b));
    }
    if (s.blocks.isEmpty) rows.add(_noBlocks(s));
    if (s.editHigh) rows.add(_blockButtons(s));

    return Scrollbar(
      controller: _hScroll,
      thumbVisibility: true,
      child: SingleChildScrollView(
        controller: _hScroll,
        scrollDirection: Axis.horizontal,
        child: SizedBox(
          width: _tableW,
          child: LayoutBuilder(builder: (context, c) {
            // The sheet header and column headings stay put above the rows when there is
            // room for them and a few rows; on a short window they scroll with the rows
            // instead, so nothing gets cut off.
            const fixedH = 32 + 64 + 3 * _headH + _dlH;
            if (c.maxHeight < fixedH + 3 * _rowH) {
              return Scrollbar(
                child: ListView(
                  primary: true,
                  padding: const EdgeInsets.only(bottom: 24),
                  children: [_sheetHeader(s), _columnHeader(s), ...rows],
                ),
              );
            }
            return Column(children: [
              _sheetHeader(s),
              _columnHeader(s),
              Expanded(
                // no controller: the rows scroll with the page's NestedScrollView
                child: Scrollbar(
                  child: ListView(
                    primary: true,
                    padding: const EdgeInsets.only(bottom: 24),
                    children: rows,
                  ),
                ),
              ),
            ]);
          }),
        ),
      ),
    );
  }

  Widget _cell(double w, Widget? child,
      {Color? color, Alignment align = Alignment.centerLeft, double h = _rowH, EdgeInsets? padding}) {
    return Container(
      width: w,
      height: h,
      alignment: align,
      padding: padding ?? const EdgeInsets.symmetric(horizontal: 6),
      decoration: BoxDecoration(
        color: color,
        border: const Border(right: BorderSide(color: _cLine, width: 0.6), bottom: BorderSide(color: _cLine, width: 0.6)),
      ),
      child: child,
    );
  }

  static const _bold = TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: kQpInk);
  static const _plain = TextStyle(fontSize: 13, color: kQpInk);

  Widget _sheetHeader(PqsSheet s) {
    const labelW = _wSno + _wDesc + _wUnit;
    const dateW = _wRem + _wAct + _wDate;
    return Column(children: [
      _cell(_tableW, Text(s.title, style: _bold.copyWith(fontSize: 15)), color: _cTitle, h: 32),
      Row(children: [
        _cell(labelW, const Text('Project Name', style: _bold), color: _cHead, h: 64),
        _cell(_tableW - labelW - dateW, Text(s.projectName, style: _bold), color: _cHead, h: 64),
        _cell(dateW, Text('Issue Date :- ${_date(s.sheetDate)}', style: _bold.copyWith(fontSize: 14)),
            color: _cHead, h: 64, align: Alignment.center),
      ]),
    ]);
  }

  Widget _columnHeader(PqsSheet s) {
    Widget tall(double w, String t) =>
        _cell(w, Text(t, style: _bold.copyWith(fontSize: 12), textAlign: TextAlign.center, maxLines: 3),
            color: _cHead, h: _headH * 3, align: Alignment.center);
    Widget small(double w, String t, {double h = _headH}) =>
        _cell(w, Text(t, style: _bold.copyWith(fontSize: 12), textAlign: TextAlign.center, maxLines: 2),
            color: _cHead, h: h, align: Alignment.center);
    final year = s.months.first.year.toString();
    Widget monthGroup(String title) => Column(children: [
          small(3 * _wMonth, title),
          small(3 * _wMonth, year),
          Row(children: [for (final m in s.months) small(_wMonth, m.name)]),
        ]);
    return Column(children: [
      Row(children: [
      tall(_wSno, 'S.No'),
      tall(_wDesc, 'Work Description'),
      tall(_wUnit, 'Unit'),
      monthGroup('Quantity Planned'),
      tall(_wTot, 'Total Planned'),
      monthGroup('Quantity Achieved'),
      tall(_wTot, 'Total Achieved'),
      Column(children: [
        small(2 * _wDate, 'Schedule Dates', h: _headH * 2),
        Row(children: [small(_wDate, 'Start'), small(_wDate, 'Finish')]),
      ]),
      tall(_wRem, 'Remarks'),
      tall(_wAct, ''),
      ]),
      _deadlineRow(s),
    ]);
  }

  /// One row under the headings: the planned deadline across the planned months, and one
  /// deadline per achieved month. Head office and admin change them; empty = the default.
  Widget _deadlineRow(PqsSheet s) {
    final today = DateUtils.dateOnly(DateTime.now());
    Widget box(double w, Widget? child, {Alignment align = Alignment.center}) =>
        _cell(w, child, color: _cDeadline, h: _dlH, align: align, padding: const EdgeInsets.symmetric(horizontal: 4));

    Widget deadline(double w, DateTime value, bool isSet, DateTime fallback, DateTime pickFrom, String what,
        ValueChanged<DateTime?> onChanged) {
      final passed = today.isAfter(value);
      final tip = '$what through ${_date(value)}${isSet ? '' : ' (default)'}'
          '${passed ? ' — closed' : ''}'
          '${s.setDeadlines && isSet ? '\nClear it to go back to the default, ${_date(fallback)}.' : ''}';
      final color = passed ? kBad : kQpInk;
      return box(
        w,
        Tooltip(
          message: tip,
          child: s.setDeadlines
              ? _DateField(
                  value: value,
                  enabled: true,
                  format: _date,
                  initial: pickFrom,
                  compact: true,
                  bold: isSet,
                  clearable: isSet,
                  color: color,
                  onChanged: onChanged,
                )
              : Row(mainAxisAlignment: MainAxisAlignment.center, children: [
                  if (passed) const Icon(Icons.lock_outline, size: 13, color: kBad),
                  if (passed) const SizedBox(width: 3),
                  Text(_date(value),
                      style: TextStyle(fontSize: 12.5, fontWeight: isSet ? FontWeight.w700 : FontWeight.w500, color: color)),
                ]),
        ),
      );
    }

    final lastAch = s.achievedDeadlines.reduce((a, b) => a.isAfter(b) ? a : b);
    return Row(children: [
      box(_wSno + _wDesc + _wUnit,
          const Text('Deadline', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: kQpInk)),
          align: Alignment.centerRight),
      deadline(3 * _wMonth, s.planDeadline, s.planDeadlineSet, s.defaultPlanDeadline, s.quarterStart,
          'Project team can change rows and planned quantities', (d) {
        s.planDeadline = d ?? s.defaultPlanDeadline;
        s.planDeadlineSet = d != null;
        _changed();
      }),
      box(_wTot, null),
      for (var m = 0; m < 3; m++)
        deadline(_wMonth, s.achievedDeadlines[m], s.achievedDeadlineSet[m], s.defaultAchievedDeadlines[m],
            s.defaultAchievedDeadlines[m],
            '${s.months[m].name} achieved: open from ${_date(s.monthStarts[m])}', (d) {
          if (d != null && d.isBefore(s.monthStarts[m])) {
            ScaffoldMessenger.of(context).showSnackBar(SnackBar(
                content: Text('The ${s.months[m].name} deadline can\'t be before ${_date(s.monthStarts[m])}, '
                    'when that month starts.')));
            return;
          }
          s.achievedDeadlines[m] = d ?? s.defaultAchievedDeadlines[m];
          s.achievedDeadlineSet[m] = d != null;
          _changed();
        }),
      box(_wTot, null),
      box(2 * _wDate + _wRem + _wAct,
          Text('Dates & remarks open through ${_date(lastAch)}',
              style: TextStyle(fontSize: 12, color: today.isAfter(lastAch) ? kBad : kQpMuted)),
          align: Alignment.centerLeft),
    ]);
  }

  Widget _highRow(PqsSheet s, PqsBlock b, int i) {
    final used = {for (final o in s.blocks) if (o != b && o.itemKey != null) o.itemKey};
    final desc = s.editHigh
        ? DropdownButtonHideUnderline(
            child: DropdownButton<String>(
              value: b.itemKey,
              isExpanded: true,
              isDense: true,
              hint: const Text('Choose a work description', style: TextStyle(fontSize: 13, color: kBad)),
              style: _bold,
              items: [
                for (final it in s.items)
                  DropdownMenuItem(
                    value: it.key,
                    enabled: !used.contains(it.key),
                    child: used.contains(it.key)
                        ? Row(children: [
                            Flexible(
                              child: Text(it.label,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(fontSize: 13, color: Color(0xFFB0B7C3))),
                            ),
                            const SizedBox(width: 8),
                            const Text('already in the sheet',
                                style: TextStyle(fontSize: 11, color: Color(0xFFB0B7C3), fontStyle: FontStyle.italic)),
                          ])
                        : Text(it.label, overflow: TextOverflow.ellipsis),
                  ),
              ],
              onChanged: (v) {
                b.itemKey = v;
                _changed();
              },
            ),
          )
        : Text(_itemLabel(b), style: _bold, overflow: TextOverflow.ellipsis);
    const rest = 3 * _wMonth + _wTot + 3 * _wMonth + _wTot + 2 * _wDate + _wRem;
    return Row(children: [
      _cell(_wSno, Text('${i + 1}', style: _bold), color: _cHigh, align: Alignment.center),
      _cell(_wDesc, desc, color: _cHigh),
      _cell(_wUnit, Text(_unit(b), style: _plain), color: _cHigh, align: Alignment.center),
      _cell(rest, null, color: _cHigh),
      _cell(
        _wAct,
        s.editHigh
            ? IconButton(
                tooltip: 'Remove this work item',
                iconSize: 18,
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.delete_outline, color: kBad),
                onPressed: () => _removeBlock(b),
              )
            : null,
        color: _cHigh,
        align: Alignment.center,
        padding: EdgeInsets.zero,
      ),
    ]);
  }

  Widget _lowRow(PqsSheet s, PqsBlock b, PqsRow r, int j) {
    final edit = s.editLow;
    final plan = s.editPlan;
    final extras = s.editExtras; // schedule dates and remarks
    final bg = edit ? Colors.white : _cReadOnly;
    final planBg = plan ? Colors.white : _cReadOnly;
    String k(String f) => '${r.uid}-$f';

    Widget numCell(double w, double? v, ValueChanged<double?> set, String f, {bool on = true}) => _cell(
          w,
          edit && on
              ? _NumField(key: ValueKey(k(f)), value: v, onChanged: (x) {
                  set(x);
                  _changed();
                })
              : Text(fmtQty(v), style: _plain),
          color: edit && on ? Colors.white : _cReadOnly,
          align: Alignment.centerRight,
        );

    Widget dateCell(DateTime? v, ValueChanged<DateTime?> set) => _cell(
          _wDate,
          _DateField(
            value: v,
            enabled: extras,
            format: _date,
            initial: DateTime.parse('${s.months.first.month}-01'),
            onChanged: (d) {
              set(d);
              _changed();
            },
          ),
          color: extras ? Colors.white : _cReadOnly,
          padding: const EdgeInsets.symmetric(horizontal: 4),
        );

    final totPlan = _sum(r.plan) ?? 0;
    final totAch = _sum(r.achieved) ?? 0;
    return Row(children: [
      _cell(_wSno, Text(_rowNo(j), style: _plain), color: bg, align: Alignment.center),
      _cell(
        _wDesc,
        plan
            ? _TextCell(
                key: ValueKey(k('desc')),
                value: r.description,
                hint: 'Type the work description',
                onChanged: (v) {
                  r.description = v;
                  _changed();
                },
              )
            : Text(r.description, style: _plain, overflow: TextOverflow.ellipsis),
        color: planBg,
      ),
      _cell(_wUnit, Text(_unit(b), style: _plain), color: bg, align: Alignment.center),
      for (var m = 0; m < 3; m++) numCell(_wMonth, r.plan[m], (v) => r.plan[m] = v, 'p$m', on: plan),
      _cell(_wTot, Text(fmtQty(totPlan), style: _bold), color: _cReadOnly, align: Alignment.centerRight),
      for (var m = 0; m < 3; m++)
        numCell(_wMonth, r.achieved[m], (v) => r.achieved[m] = v, 'a$m', on: s.editAchieved[m]),
      _cell(_wTot, Text(fmtQty(totAch), style: _bold), color: _cReadOnly, align: Alignment.centerRight),
      dateCell(r.startDate, (d) => r.startDate = d),
      dateCell(r.finishDate, (d) => r.finishDate = d),
      _cell(
        _wRem,
        extras
            ? _TextCell(
                key: ValueKey(k('rem')),
                value: r.remarks,
                onChanged: (v) {
                  r.remarks = v;
                  _changed();
                },
              )
            : Tooltip(message: r.remarks, child: Text(r.remarks, style: _plain, overflow: TextOverflow.ellipsis)),
        color: bg,
      ),
      _cell(
        _wAct,
        plan
            ? IconButton(
                tooltip: 'Delete row ${_rowNo(j)}',
                iconSize: 18,
                visualDensity: VisualDensity.compact,
                icon: const Icon(Icons.close, color: kQpMuted),
                onPressed: () => _removeRow(b, r),
              )
            : null,
        color: bg,
        align: Alignment.center,
        padding: EdgeInsets.zero,
      ),
    ]);
  }

  /// The + / − buttons under a work item's rows (project team).
  Widget _rowButtons(PqsBlock b) {
    return Container(
      width: _tableW,
      height: 34,
      padding: const EdgeInsets.only(left: _wSno),
      decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: _cLine, width: 0.6))),
      child: Row(children: [
        _SmallButton(icon: Icons.add, label: 'Add row', onPressed: () => _addRow(b)),
        const SizedBox(width: 6),
        _SmallButton(
          icon: Icons.remove,
          label: 'Remove last row',
          onPressed: b.rows.isEmpty ? null : () => _removeRow(b, b.rows.last),
        ),
      ]),
    );
  }

  /// The + / − buttons under the last work item (head office).
  Widget _blockButtons(PqsSheet s) {
    final full = s.blocks.length >= s.items.length;
    return Container(
      width: _tableW,
      height: 44,
      padding: const EdgeInsets.only(left: 8),
      child: Row(children: [
        _SmallButton(
          icon: Icons.add,
          label: 'Add work item',
          strong: true,
          onPressed: full ? null : _addBlock,
        ),
        const SizedBox(width: 6),
        _SmallButton(
          icon: Icons.remove,
          label: 'Remove last work item',
          onPressed: s.blocks.isEmpty ? null : () => _removeBlock(s.blocks.last),
        ),
      ]),
    );
  }

  Widget _noBlocks(PqsSheet s) {
    return Container(
      width: _tableW,
      padding: const EdgeInsets.all(24),
      alignment: Alignment.centerLeft,
      child: Text(
        s.editHigh
            ? 'No work items yet. Press "Add work item" and choose a work description; '
                'the project team then adds the rows under it.'
            : 'Head office hasn\'t added the work items for ${fyLabel(s.fyYear)} Q${s.quarter} yet. '
                'Once they do, you can add the rows under each one here.',
        style: const TextStyle(color: kQpMuted),
      ),
    );
  }

  static double? _sum(Iterable<double?> vs) {
    double? t;
    for (final v in vs) {
      if (v != null) t = (t ?? 0) + v;
    }
    return t;
  }

  Widget _totalRow(PqsBlock b) {
    double? col(double? Function(PqsRow) f) => _sum(b.rows.map(f));
    Widget n(double w, double? v, {bool always = false}) => _cell(
          w,
          Text(always ? fmtQty(v ?? 0) : fmtQty(v), style: _bold),
          color: _cTotal,
          align: Alignment.centerRight,
        );
    return Row(children: [
      _cell(_wSno, null, color: _cTotal),
      _cell(_wDesc, const Text('Total', style: _bold), color: _cTotal),
      _cell(_wUnit, null, color: _cTotal),
      for (var m = 0; m < 3; m++) n(_wMonth, col((r) => r.plan[m])),
      n(_wTot, col((r) => _sum(r.plan)), always: true),
      for (var m = 0; m < 3; m++) n(_wMonth, col((r) => r.achieved[m])),
      n(_wTot, col((r) => _sum(r.achieved)), always: true),
      _cell(2 * _wDate + _wRem + _wAct, null, color: _cTotal),
    ]);
  }
}

// ─── cells ────────────────────────────────────────────────────────────────

const _inputDecoration = InputDecoration(
  isDense: true,
  border: InputBorder.none,
  contentPadding: EdgeInsets.symmetric(vertical: 8),
);

class _NumField extends StatefulWidget {
  final double? value;
  final ValueChanged<double?> onChanged;

  const _NumField({super.key, required this.value, required this.onChanged});

  @override
  State<_NumField> createState() => _NumFieldState();
}

class _NumFieldState extends State<_NumField> {
  late final _c = TextEditingController(text: _text(widget.value));

  static String _text(double? v) {
    if (v == null) return '';
    var s = v.toStringAsFixed(3);
    s = s.replaceFirst(RegExp(r'\.?0+$'), '');
    return s;
  }

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return TextField(
      controller: _c,
      textAlign: TextAlign.right,
      keyboardType: const TextInputType.numberWithOptions(decimal: true),
      inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'^\d*\.?\d{0,3}'))],
      style: TextStyle(fontSize: 13, color: kQpInk, fontWeight: FontWeight.normal),
      decoration: _inputDecoration.copyWith(hintText: '–', hintStyle: const TextStyle(color: Color(0xFFC4C9D2))),
      onChanged: (t) => widget.onChanged(t.isEmpty ? null : double.tryParse(t)),
    );
  }
}

class _TextCell extends StatefulWidget {
  final String value;
  final String? hint;
  final ValueChanged<String> onChanged;

  const _TextCell({super.key, required this.value, required this.onChanged, this.hint});

  @override
  State<_TextCell> createState() => _TextCellState();
}

class _TextCellState extends State<_TextCell> {
  late final _c = TextEditingController(text: widget.value);

  @override
  void dispose() {
    _c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return TextField(
      controller: _c,
      style: const TextStyle(fontSize: 13, color: kQpInk),
      decoration: _inputDecoration.copyWith(
        hintText: widget.hint,
        hintStyle: const TextStyle(fontSize: 13, color: Color(0xFFB0B7C3)),
      ),
      onChanged: widget.onChanged,
    );
  }
}

class _DateField extends StatelessWidget {
  final DateTime? value;
  final bool enabled;
  final String Function(DateTime) format;
  final DateTime initial; // where the picker opens when no date is set
  final ValueChanged<DateTime?> onChanged;
  final bool bold;
  final bool compact; // no calendar icon, for narrow cells
  final bool clearable;
  final Color? color;

  const _DateField({
    required this.value,
    required this.enabled,
    required this.format,
    required this.initial,
    required this.onChanged,
    this.bold = false,
    this.compact = false,
    this.clearable = true,
    this.color,
  });

  Future<void> _pick(BuildContext context) async {
    final first = initial;
    final d = await showDatePicker(
      context: context,
      initialDate: value ?? first,
      firstDate: DateTime(first.year - 5),
      lastDate: DateTime(first.year + 10),
    );
    if (d != null) onChanged(d);
  }

  @override
  Widget build(BuildContext context) {
    final text = Text(value == null ? (enabled ? 'Set date' : '') : format(value!),
        style: TextStyle(
            fontSize: compact ? 12.5 : 13,
            fontWeight: bold && value != null ? FontWeight.w700 : FontWeight.normal,
            color: value == null ? const Color(0xFFB0B7C3) : (color ?? kQpInk)));
    if (!enabled) return text;
    return Row(children: [
      Expanded(
        child: InkWell(
          onTap: () => _pick(context),
          borderRadius: BorderRadius.circular(4),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 2),
            child: Row(mainAxisAlignment: compact ? MainAxisAlignment.center : MainAxisAlignment.start, children: [
              if (!compact) const Icon(Icons.event, size: 15, color: kQpMuted),
              if (!compact) const SizedBox(width: 4),
              Flexible(child: text),
            ]),
          ),
        ),
      ),
      if (value != null && clearable)
        InkWell(
          onTap: () => onChanged(null),
          child: const Tooltip(message: 'Clear date', child: Icon(Icons.close, size: 14, color: kQpMuted)),
        ),
    ]);
  }
}

class _SmallButton extends StatelessWidget {
  final IconData icon;
  final String label;
  final VoidCallback? onPressed;
  final bool strong;

  const _SmallButton({required this.icon, required this.label, required this.onPressed, this.strong = false});

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      height: 28,
      child: OutlinedButton.icon(
        style: OutlinedButton.styleFrom(
          foregroundColor: kQpBrand,
          backgroundColor: strong ? kQpBrand.withValues(alpha: 0.06) : null,
          side: BorderSide(color: onPressed == null ? kQpBorder : kQpBrand.withValues(alpha: 0.5)),
          padding: const EdgeInsets.symmetric(horizontal: 10),
          textStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(6)),
        ),
        onPressed: onPressed,
        icon: Icon(icon, size: 16),
        label: Text(label),
      ),
    );
  }
}
