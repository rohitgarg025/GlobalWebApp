import 'dart:async';
import 'dart:math' as math;

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/download_service.dart' show downloadFileOnWeb;
import '../../services/project_api.dart';
import '../../services/schedule_api.dart';
import 'schedule_gantt.dart';
import 'schedule_import_dialog.dart';
import 'sheet/parsers.dart';
import 'sheet/sheet_controller.dart';
import 'sheet/sheet_grid.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kError = Color(0xFFD32F2F);
const Color _kAmber = Color(0xFFB45309);
const double _kRowH = 30.0;
const double _kHeaderH = 36.0;
const double _kSplitterW = 6.0;

enum _SaveState { idle, saving, saved, failed }

class ProjectScheduleScreen extends StatefulWidget {
  const ProjectScheduleScreen({super.key});

  @override
  State<ProjectScheduleScreen> createState() => _ProjectScheduleScreenState();
}

class _ProjectScheduleScreenState extends State<ProjectScheduleScreen> {
  final _sheet = SheetController();
  final _gridKey = GlobalKey<SheetGridState>();

  List<Project> _projects = [];
  Project? _project;
  ScheduleState _state = const ScheduleState();
  int? _compareRevId;
  int? _compareRevNo;
  ScheduleRevision? _viewing; // a read-only published revision
  bool _loading = false;
  String? _loadError;

  _SaveState _save = _SaveState.idle;
  String? _saveError;
  Timer? _debounce;
  bool _saveRunning = false;
  bool _saveAgain = false;
  int _seenChange = 0;

  bool _busy = false; // import / export / revision actions
  bool _showMobileChart = false;
  double _gridWidth = 760;

  final _gridVert = ScrollController();
  final _ganttVert = ScrollController();
  bool _syncing = false;

  @override
  void initState() {
    super.initState();
    _gridVert.addListener(() => _sync(_gridVert, _ganttVert));
    _ganttVert.addListener(() => _sync(_ganttVert, _gridVert));
    _sheet.addListener(_onSheetChanged);
    _loadProjects();
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _sheet.removeListener(_onSheetChanged);
    _sheet.dispose();
    _gridVert.dispose();
    _ganttVert.dispose();
    super.dispose();
  }

  void _sync(ScrollController from, ScrollController to) {
    if (_syncing || !to.hasClients || !from.hasClients) return;
    _syncing = true;
    to.jumpTo(from.offset.clamp(0.0, to.position.maxScrollExtent));
    _syncing = false;
  }

  // ─── Loading ──────────────────────────────────────────────────────────────

  Future<void> _loadProjects() async {
    try {
      final projects = await ProjectApi.listProjects();
      if (mounted) setState(() => _projects = projects);
    } catch (_) {}
  }

  Future<void> _selectProject(Project p) async {
    if (!await _flushBeforeLeaving()) return;
    setState(() {
      _project = p;
      _viewing = null;
      _compareRevId = null;
      _save = _SaveState.idle;
      _saveError = null;
    });
    await _reload();
  }

  Future<void> _reload() async {
    final p = _project;
    if (p == null) return;
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final results = await Future.wait([
        ScheduleApi.getSchedule(p.id, compareRevId: _compareRevId),
        ProjectApi.listFloors(p.id),
      ]);
      if (!mounted) return;
      final data = results[0] as ScheduleData;
      final floors = results[1] as List<ProjectFloor>;
      _sheet.setFloors([for (final f in floors) (id: f.id, name: f.name)]);
      _applyLoaded(data);
    } catch (e) {
      if (mounted) setState(() => _loadError = e.toString());
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _applyLoaded(ScheduleData data, {bool readOnly = false}) {
    _sheet.load(data, readOnly: readOnly || _archived);
    _seenChange = _sheet.changeCount;
    setState(() {
      _state = data.state;
      _compareRevId = data.compareRevId;
      _compareRevNo = data.compareRevNo;
      _viewing = data.viewingRevision;
      _save = _SaveState.idle;
      _saveError = null;
    });
    if (_gridVert.hasClients) _gridVert.jumpTo(0);
    // Ready to type straight away, as in a spreadsheet.
    WidgetsBinding.instance.addPostFrameCallback((_) => _gridKey.currentState?.focusGrid());
  }

  bool get _archived => _project?.status == 'archived';

  // ─── Saving ───────────────────────────────────────────────────────────────

  void _onSheetChanged() {
    if (_sheet.changeCount == _seenChange) {
      return;
    }
    _seenChange = _sheet.changeCount;
    if (_sheet.readOnly) return;
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 800), _saveNow);
    if (_save != _SaveState.saving) setState(() => _save = _SaveState.idle);
  }

  Future<void> _saveNow() async {
    _debounce?.cancel();
    final p = _project;
    if (p == null || _sheet.readOnly) return;
    if (_saveRunning) {
      _saveAgain = true;
      return;
    }
    final plan = _sheet.buildPlanPayload();
    final progress = _sheet.buildProgressPayload();
    final planChanged = _sheet.hasPlanChanges;
    if (!planChanged && progress.entries.isEmpty) {
      setState(() => _save = _sheet.problemCount > 0 ? _SaveState.failed : _SaveState.saved);
      return;
    }
    _saveRunning = true;
    setState(() {
      _save = _SaveState.saving;
      _saveError = null;
    });
    try {
      if (planChanged) {
        final data = await ScheduleApi.bulkSave(
          p.id,
          upserts: plan.upserts,
          deletes: plan.deletes,
          order: plan.order,
        );
        _sheet.merge(data, sentSigs: plan.sentSigs, sentOrder: plan.order);
        _state = data.state;
        if (data.warnings.isNotEmpty) _toast(data.warnings.join(' '));
      }
      if (progress.entries.isNotEmpty) {
        final data = await ScheduleApi.saveProgress(
          p.id,
          asOfDate: isoOf(_sheet.asOf),
          entries: progress.entries,
        );
        _sheet.merge(data, sentProgressSigs: progress.sentSigs);
        _state = data.state;
      }
      if (_compareRevId != null && _compareRevNo != 0) {
        // Saves return the baseline comparison; refresh the chosen revision's.
        final data = await ScheduleApi.getSchedule(p.id, compareRevId: _compareRevId);
        _sheet.merge(data);
      }
      if (!mounted) return;
      setState(() => _save = _sheet.problemCount > 0 ? _SaveState.failed : _SaveState.saved);
    } on ScheduleApiException catch (e) {
      _sheet.applyServerErrors(e.rowErrors);
      if (mounted) {
        setState(() {
          _save = _SaveState.failed;
          _saveError = e.message;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _save = _SaveState.failed;
          _saveError = 'Not saved: $e';
        });
      }
    } finally {
      _saveRunning = false;
      if (_saveAgain) {
        _saveAgain = false;
        _saveNow();
      }
    }
  }

  /// Save what is pending before switching away. False if the user chose to stay.
  Future<bool> _flushBeforeLeaving() async {
    if (_project == null || _sheet.readOnly) return true;
    if (_sheet.hasPlanChanges || _sheet.hasProgressChanges) await _saveNow();
    if (!_sheet.hasPlanChanges && !_sheet.hasProgressChanges) return true;
    if (!mounted) return false;
    final leave = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Some changes are not saved'),
        content: Text(
          _saveError ?? 'Some rows have problems (marked red), so they were not saved. Leave anyway?',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Stay')),
          TextButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Leave without saving')),
        ],
      ),
    );
    return leave == true;
  }

  void _toast(String message, {bool error = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          content: Text(message),
          backgroundColor: error ? _kError : const Color(0xFF323232),
          behavior: SnackBarBehavior.floating,
          width: 560,
          duration: Duration(seconds: error ? 5 : 3),
        ),
      );
  }

  // ─── Actions ──────────────────────────────────────────────────────────────

  Future<void> _export() async {
    final p = _project;
    if (p == null) return;
    await _saveNow();
    setState(() => _busy = true);
    try {
      final bytes = await ScheduleApi.exportExcel(p.id);
      final safe = p.name.replaceAll(RegExp(r'[^A-Za-z0-9]+'), '_');
      downloadFileOnWeb(bytes, 'schedule_$safe.xlsx');
    } catch (e) {
      _toast('Export failed: $e', error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _import() async {
    final p = _project;
    if (p == null) return;
    await _saveNow();
    final res = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: const ['xlsx', 'xlsm'],
      withData: true,
    );
    final file = res?.files.single;
    if (file?.bytes == null || !mounted) return;
    final data = await showScheduleImportDialog(
      context,
      projectId: p.id,
      bytes: file!.bytes!,
      filename: file.name,
      hasRows: _sheet.rows.isNotEmpty,
      locked: _state.locked,
    );
    if (data == null || !mounted) return;
    _applyLoaded(data);
    _toast('Imported. Ctrl+Z does not undo an import; use Replace or delete rows to change it.');
  }

  Future<void> _revision(String action) async {
    final p = _project;
    if (p == null) return;
    String? reason;
    if (action == 'freeze_baseline') {
      final ok = await _confirm(
        'Freeze the baseline?',
        'This saves the current plan as Rev 0. After that the plan is locked: progress can be '
            'entered any time, and plan changes are made by revising the schedule, with a reason. '
            'Bars are compared against the baseline.',
        'Freeze baseline',
      );
      if (ok != true) return;
    } else if (action == 'publish') {
      reason = await _askReason();
      if (reason == null) return;
    } else if (action == 'discard') {
      final ok = await _confirm(
        'Discard this revision?',
        'The plan goes back to Rev ${_state.currentRevNo}. Progress recorded meanwhile is kept.',
        'Discard changes',
        danger: true,
      );
      if (ok != true) return;
    }
    await _saveNow();
    setState(() => _busy = true);
    try {
      final data = await ScheduleApi.revisionAction(p.id, action, reason: reason);
      _applyLoaded(data);
      _toast(switch (action) {
        'freeze_baseline' => 'Baseline frozen as Rev 0.',
        'start_revision' => 'Revising: the plan can be edited. Publish when done.',
        'publish' => 'Published Rev ${data.state.currentRevNo}.',
        _ => 'Changes discarded.',
      });
    } catch (e) {
      _toast(e.toString(), error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<bool?> _confirm(String title, String body, String action, {bool danger = false}) => showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: SizedBox(width: 440, child: Text(body, style: const TextStyle(fontSize: 14))),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
        ElevatedButton(
          style: ElevatedButton.styleFrom(
            backgroundColor: danger ? _kError : _kBrand,
            foregroundColor: Colors.white,
          ),
          onPressed: () => Navigator.pop(ctx, true),
          child: Text(action),
        ),
      ],
    ),
  );

  Future<String?> _askReason() {
    final text = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          title: Text('Publish Rev ${_state.draftRevNo}'),
          content: SizedBox(
            width: 460,
            child: TextField(
              controller: text,
              autofocus: true,
              maxLines: 3,
              onChanged: (_) => setLocal(() {}),
              decoration: const InputDecoration(
                labelText: 'Reason for this revision *',
                hintText: 'e.g. Client added a basement level; slab cycle changed to 10 days',
                border: OutlineInputBorder(),
              ),
            ),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
            ElevatedButton(
              style: ElevatedButton.styleFrom(backgroundColor: _kBrand, foregroundColor: Colors.white),
              onPressed: text.text.trim().isEmpty ? null : () => Navigator.pop(ctx, text.text.trim()),
              child: const Text('Publish'),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _viewRevision(ScheduleRevision rev) async {
    final p = _project;
    if (p == null) return;
    if (!await _flushBeforeLeaving()) return;
    setState(() => _busy = true);
    try {
      final data = await ScheduleApi.getRevision(p.id, rev.id);
      _applyLoaded(data, readOnly: true);
    } catch (e) {
      _toast(e.toString(), error: true);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _compareTo(int revId) async {
    if (!await _flushBeforeLeaving()) return;
    _compareRevId = revId;
    await _reload();
  }

  Future<void> _pickAsOf() async {
    final picked = await showDatePicker(
      context: context,
      initialDate: _sheet.asOf,
      firstDate: DateTime(2000),
      lastDate: DateTime.now().add(const Duration(days: 1)),
      helpText: 'Progress as of',
    );
    if (picked == null) return;
    await _saveNow();
    setState(() => _sheet.asOf = picked);
  }

  void _showShortcuts() {
    const rows = [
      ('Move', 'Arrow keys, Tab, Enter, Page Up/Down, Home/End'),
      ('Select', 'Shift + arrows, drag, Shift+click, row numbers, Ctrl+A'),
      ('Edit', 'Just type; F2 or double-click edits the value; Esc cancels'),
      ('Copy / paste', 'Ctrl+C, Ctrl+X, Ctrl+V (to and from Excel)'),
      ('Fill down', 'Ctrl+D'),
      ('Clear cells', 'Delete'),
      ('Undo / redo', 'Ctrl+Z, Ctrl+Y'),
      ('Insert / delete rows', 'Ctrl+Shift+= (or Insert), Ctrl+-'),
      ('Indent / outdent', 'Alt+Shift+→ / Alt+Shift+←'),
      ('Move rows', 'Alt+Shift+↑ / Alt+Shift+↓'),
      ('Pick a date', 'Alt+↓ while editing a date'),
      ('Save now', 'Ctrl+S (changes also save by themselves)'),
      ('Type', 'a = Activity, g = Group'),
      ('Predecessors', 'Row number or ID, with type and lag: 5, A003, A003SS+2, A007FF-1'),
      ('Days', '10, 10d, 2w; 0 makes a milestone'),
    ];
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Working in the schedule'),
        content: SizedBox(
          width: 560,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              for (final (k, v) in rows)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      SizedBox(
                        width: 150,
                        child: Text(k, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                      ),
                      Expanded(child: Text(v, style: const TextStyle(fontSize: 13))),
                    ],
                  ),
                ),
            ],
          ),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
      ),
    );
  }

  // ─── Build ────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        _header(),
        if (_project != null && !_loading && _loadError == null) ...[_toolbar(), ?_banner()],
        Expanded(child: _body()),
      ],
    );
  }

  Widget _header() {
    final width = MediaQuery.sizeOf(context).width;
    final compact = width < 1180;
    final narrow = width < 720;
    final title = Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
            color: _kBrand.withValues(alpha: 0.1),
            borderRadius: BorderRadius.circular(8),
          ),
          child: const Icon(Icons.timeline, color: _kBrand, size: 22),
        ),
        const SizedBox(width: 12),
        const Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Project Schedule',
              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: Color(0xFF1A1A2E)),
            ),
            Text(
              'Type it like Excel, track it like MS Project',
              style: TextStyle(fontSize: 12, color: Colors.grey),
            ),
          ],
        ),
      ],
    );
    final picker = _ProjectDropdown(
      projects: _projects,
      selected: _project,
      onChanged: (p) {
        if (p != null && p.id != _project?.id) _selectProject(p);
      },
    );
    final actions = <Widget>[
      if (_project != null) ...[
        _headerButton(
          compact: compact,
          icon: Icons.upload_file,
          label: 'Import Excel',
          tooltip: 'Import a schedule from Excel or an MS Project Excel export',
          onPressed: _busy || _sheet.readOnly ? null : _import,
        ),
        const SizedBox(width: 8),
        _headerButton(
          compact: compact,
          icon: Icons.download_outlined,
          label: 'Export Excel',
          tooltip: 'Export the schedule and Gantt to Excel',
          onPressed: _busy || _sheet.rows.isEmpty ? null : _export,
        ),
        const SizedBox(width: 4),
        IconButton(
          tooltip: 'Keyboard shortcuts',
          onPressed: _showShortcuts,
          icon: Icon(Icons.keyboard_outlined, color: Colors.grey.shade700),
        ),
      ],
    ];
    if (narrow) {
      // Phones: the title on its own line, the project picker and buttons below it.
      return Container(
        color: Colors.white,
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 6),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            title,
            const SizedBox(height: 6),
            Row(
              children: [
                Expanded(child: picker),
                ...actions,
              ],
            ),
          ],
        ),
      );
    }
    return Container(
      color: Colors.white,
      padding: const EdgeInsets.fromLTRB(24, 16, 24, 10),
      child: Row(
        children: [
          title,
          const SizedBox(width: 24),
          Flexible(child: picker),
          const Spacer(),
          ...actions,
        ],
      ),
    );
  }

  Widget _headerButton({
    required bool compact,
    required IconData icon,
    required String label,
    required String tooltip,
    required VoidCallback? onPressed,
  }) {
    if (compact) {
      return IconButton.outlined(
        tooltip: tooltip,
        color: _kBrand,
        onPressed: onPressed,
        icon: Icon(icon, size: 18),
      );
    }
    return Tooltip(
      message: tooltip,
      child: OutlinedButton.icon(
        style: OutlinedButton.styleFrom(
          foregroundColor: _kBrand,
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
        ),
        onPressed: onPressed,
        icon: Icon(icon, size: 18),
        label: Text(label, style: const TextStyle(fontSize: 13)),
      ),
    );
  }

  Widget _toolbar() {
    final grid = _gridKey.currentState;
    final readOnly = _sheet.readOnly;
    final planEditable = !readOnly && !_sheet.planLocked && _sheet.mode == SheetMode.plan;
    Widget tool(IconData icon, String tip, VoidCallback? onTap) => IconButton(
      tooltip: tip,
      visualDensity: VisualDensity.compact,
      iconSize: 18,
      onPressed: onTap,
      icon: Icon(icon),
    );
    final divider = Container(
      width: 1,
      height: 22,
      color: Colors.grey.shade300,
      margin: const EdgeInsets.symmetric(horizontal: 6),
    );

    return Container(
      color: Colors.white,
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(20, 0, 20, 8),
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: Row(
          children: [
            SegmentedButton<SheetMode>(
              segments: const [
                ButtonSegment(
                  value: SheetMode.plan,
                  label: Text('Plan'),
                  icon: Icon(Icons.edit_calendar, size: 16),
                ),
                ButtonSegment(
                  value: SheetMode.progress,
                  label: Text('Progress'),
                  icon: Icon(Icons.trending_up, size: 16),
                ),
              ],
              selected: {_sheet.mode},
              showSelectedIcon: false,
              style: const ButtonStyle(visualDensity: VisualDensity.compact),
              onSelectionChanged: readOnly
                  ? null
                  : (s) async {
                      await _saveNow();
                      setState(() => _sheet.setMode(s.first));
                      grid?.focusGrid();
                    },
            ),
            if (_sheet.mode == SheetMode.progress) ...[
              const SizedBox(width: 8),
              Tooltip(
                message: 'Progress you type is recorded as of this date',
                child: OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    visualDensity: VisualDensity.compact,
                    foregroundColor: const Color(0xFF2E7D32),
                  ),
                  onPressed: _pickAsOf,
                  icon: const Icon(Icons.event, size: 16),
                  label: Text('As of ${fmtDmy(_sheet.asOf)}', style: const TextStyle(fontSize: 12.5)),
                ),
              ),
            ],
            divider,
            tool(
              Icons.undo,
              'Undo (Ctrl+Z)',
              _sheet.canUndo
                  ? () => grid?.run(() {
                      _sheet.undo();
                      return null;
                    })
                  : null,
            ),
            tool(
              Icons.redo,
              'Redo (Ctrl+Y)',
              _sheet.canRedo
                  ? () => grid?.run(() {
                      _sheet.redo();
                      return null;
                    })
                  : null,
            ),
            divider,
            tool(
              Icons.playlist_add,
              'Insert row above (Ctrl+Shift+=)',
              planEditable ? () => grid?.run(_sheet.insertRows) : null,
            ),
            tool(
              Icons.playlist_remove,
              'Delete rows (Ctrl+-)',
              planEditable ? () => grid?.deleteRows() : null,
            ),
            tool(
              Icons.format_indent_decrease,
              'Outdent (Alt+Shift+←)',
              planEditable ? () => grid?.run(_sheet.outdent) : null,
            ),
            tool(
              Icons.format_indent_increase,
              'Indent: put inside the row above (Alt+Shift+→)',
              planEditable ? () => grid?.run(_sheet.indent) : null,
            ),
            tool(
              Icons.arrow_upward,
              'Move up (Alt+Shift+↑)',
              planEditable ? () => grid?.run(() => _sheet.moveRows(-1)) : null,
            ),
            tool(
              Icons.arrow_downward,
              'Move down (Alt+Shift+↓)',
              planEditable ? () => grid?.run(() => _sheet.moveRows(1)) : null,
            ),
            divider,
            tool(Icons.unfold_less, 'Collapse all groups', () => _sheet.setAllCollapsed(true)),
            tool(Icons.unfold_more, 'Expand all groups', () => _sheet.setAllCollapsed(false)),
            divider,
            _saveStatus(),
            const SizedBox(width: 16),
            ..._revisionControls(),
          ],
        ),
      ),
    );
  }

  Widget _saveStatus() {
    if (_sheet.readOnly) {
      return Text('Read-only', style: TextStyle(fontSize: 12, color: Colors.grey.shade600));
    }
    final problems = _sheet.problemCount;
    final (icon, color, text) = switch (_save) {
      _SaveState.saving => (Icons.sync, Colors.grey.shade600, 'Saving…'),
      _SaveState.failed => (
        Icons.error_outline,
        _kError,
        _saveError != null
            ? 'Not saved'
            : '$problems row${problems == 1 ? '' : 's'} need${problems == 1 ? 's' : ''} fixing',
      ),
      _SaveState.saved => (Icons.cloud_done_outlined, const Color(0xFF2E7D32), 'All changes saved'),
      _SaveState.idle => (Icons.edit_note, Colors.grey.shade600, 'Changes save automatically'),
    };
    return Tooltip(
      message:
          _saveError ??
          (problems > 0 ? 'Rows with a red cell are not saved yet. Hover the cell to see why.' : ''),
      child: InkWell(
        onTap: _save == _SaveState.failed ? _saveNow : null,
        child: Row(
          children: [
            Icon(icon, size: 16, color: color),
            const SizedBox(width: 4),
            Text(text, style: TextStyle(fontSize: 12, color: color)),
            if (_save == _SaveState.failed && _saveError != null) ...[
              const SizedBox(width: 6),
              Text(
                'Retry',
                style: TextStyle(fontSize: 12, color: _kBrand, decoration: TextDecoration.underline),
              ),
            ],
          ],
        ),
      ),
    );
  }

  List<Widget> _revisionControls() {
    final published = _state.revisions.where((r) => r.isPublished).toList();
    final out = <Widget>[];
    if (_sheet.readOnly && _viewing != null) return out;
    if (!_state.baselined) {
      out.add(
        Tooltip(
          message: 'Save the current plan as Rev 0 and measure progress against it',
          child: OutlinedButton.icon(
            style: OutlinedButton.styleFrom(visualDensity: VisualDensity.compact, foregroundColor: _kBrand),
            onPressed: _busy || _sheet.rows.isEmpty ? null : () => _revision('freeze_baseline'),
            icon: const Icon(Icons.flag_outlined, size: 16),
            label: const Text('Freeze baseline', style: TextStyle(fontSize: 12.5)),
          ),
        ),
      );
      return out;
    }
    out.add(
      Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: _kBrand.withValues(alpha: 0.08),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Text(
          'Rev ${_state.currentRevNo}',
          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: _kBrand),
        ),
      ),
    );
    out.add(const SizedBox(width: 8));
    if (_state.draftRevNo == null) {
      out.add(
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(visualDensity: VisualDensity.compact, foregroundColor: _kAmber),
          onPressed: _busy ? null : () => _revision('start_revision'),
          icon: const Icon(Icons.edit_note, size: 16),
          label: const Text('Revise schedule', style: TextStyle(fontSize: 12.5)),
        ),
      );
    }
    out.add(const SizedBox(width: 8));
    out.add(
      PopupMenuButton<String>(
        tooltip: 'Compare with / view revisions',
        onSelected: (v) {
          final id = int.parse(v.substring(2));
          final rev = published.firstWhere((r) => r.id == id);
          if (v.startsWith('c:')) {
            _compareTo(id);
          } else {
            _viewRevision(rev);
          }
        },
        itemBuilder: (_) => [
          const PopupMenuItem(
            enabled: false,
            height: 28,
            child: Text('Compare bars with', style: TextStyle(fontSize: 11)),
          ),
          for (final r in published)
            CheckedPopupMenuItem(
              value: 'c:${r.id}',
              checked: r.id == _compareRevId,
              child: Text(
                'Rev ${r.revNo}${r.revNo == 0 ? ' (baseline)' : ''}',
                style: const TextStyle(fontSize: 13),
              ),
            ),
          const PopupMenuDivider(),
          const PopupMenuItem(
            enabled: false,
            height: 28,
            child: Text('Open (read-only)', style: TextStyle(fontSize: 11)),
          ),
          for (final r in published.reversed)
            PopupMenuItem(
              value: 'v:${r.id}',
              child: SizedBox(
                width: 300,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      'Rev ${r.revNo} · ${_fmtStamp(r.publishedAt)} · ${r.createdBy ?? ''}',
                      style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
                    ),
                    if ((r.reason ?? '').isNotEmpty)
                      Text(
                        r.reason!,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 11.5, color: Colors.grey.shade600),
                      ),
                  ],
                ),
              ),
            ),
        ],
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 4),
          child: Row(
            children: [
              Icon(Icons.history, size: 18, color: Colors.grey.shade700),
              const SizedBox(width: 4),
              Text(
                _compareRevNo == null ? 'Revisions' : 'vs Rev $_compareRevNo',
                style: TextStyle(fontSize: 12.5, color: Colors.grey.shade800),
              ),
              Icon(Icons.arrow_drop_down, size: 18, color: Colors.grey.shade700),
            ],
          ),
        ),
      ),
    );
    return out;
  }

  String _fmtStamp(String? iso) {
    final d = iso == null ? null : DateTime.tryParse(iso);
    return d == null ? '' : fmtDmy(d.toLocal());
  }

  Widget? _banner() {
    if (_viewing != null) {
      final v = _viewing!;
      return _bannerBox(
        color: const Color(0xFFE8F1FB),
        icon: Icons.visibility_outlined,
        iconColor: _kBrand,
        text:
            'Viewing Rev ${v.revNo} as published ${_fmtStamp(v.publishedAt)}'
            '${v.createdBy != null ? ' by ${v.createdBy}' : ''}'
            '${(v.reason ?? '').isNotEmpty ? ': ${v.reason}' : ''}. Read-only.',
        actions: [
          TextButton(
            onPressed: () {
              _compareRevId = null;
              _reload();
            },
            child: const Text('Back to current schedule'),
          ),
        ],
      );
    }
    if (_state.draftRevNo != null) {
      return _bannerBox(
        color: const Color(0xFFFFF7E6),
        icon: Icons.edit_note,
        iconColor: _kAmber,
        text:
            'Revising: Rev ${_state.draftRevNo} (draft). Plan changes save as you go but are not '
            'final until you publish them with a reason.',
        actions: [
          TextButton(
            onPressed: _busy ? null : () => _revision('discard'),
            child: const Text('Discard changes', style: TextStyle(color: _kError)),
          ),
          const SizedBox(width: 6),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: _kAmber, foregroundColor: Colors.white),
            onPressed: _busy ? null : () => _revision('publish'),
            child: Text('Publish Rev ${_state.draftRevNo}'),
          ),
        ],
      );
    }
    if (_state.locked && _sheet.mode == SheetMode.plan) {
      return _bannerBox(
        color: const Color(0xFFF5F6F8),
        icon: Icons.lock_outline,
        iconColor: Colors.grey.shade600,
        text:
            'Baselined at Rev ${_state.currentRevNo}: the plan is locked. Switch to Progress to '
            'update % or quantity done, or revise the schedule to change the plan.',
        actions: [
          TextButton(
            onPressed: () => setState(() => _sheet.setMode(SheetMode.progress)),
            child: const Text('Enter progress'),
          ),
        ],
      );
    }
    if (_sheet.mode == SheetMode.progress) {
      return _bannerBox(
        color: const Color(0xFFEFF7F0),
        icon: Icons.trending_up,
        iconColor: const Color(0xFF2E7D32),
        text:
            'Type % done or quantity done for each activity (the other is worked out from the '
            'planned Qty). You can paste a column straight from a site report.',
        actions: const [],
      );
    }
    return null;
  }

  Widget _bannerBox({
    required Color color,
    required IconData icon,
    required Color iconColor,
    required String text,
    required List<Widget> actions,
  }) {
    return Container(
      color: color,
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 6),
      child: Row(
        children: [
          Icon(icon, size: 18, color: iconColor),
          const SizedBox(width: 10),
          Expanded(child: Text(text, style: const TextStyle(fontSize: 12.5))),
          ...actions,
        ],
      ),
    );
  }

  Widget _body() {
    if (_project == null) {
      return _EmptyState(
        icon: Icons.timeline_outlined,
        title: 'No project selected',
        subtitle: _projects.isEmpty
            ? 'No projects yet. Ask an administrator to create a project.'
            : 'Select a project above to open its schedule.',
      );
    }
    if (_loading) return const Center(child: CircularProgressIndicator(color: _kBrand));
    if (_loadError != null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_loadError!, style: const TextStyle(color: _kError)),
            const SizedBox(height: 12),
            ElevatedButton(onPressed: _reload, child: const Text('Retry')),
          ],
        ),
      );
    }
    return LayoutBuilder(builder: (ctx, box) => box.maxWidth < 720 ? _mobile() : _desktop(box.maxWidth));
  }

  Widget _grid() => Container(
    color: Colors.white,
    child: SheetGrid(
      key: _gridKey,
      controller: _sheet,
      vertical: _gridVert,
      rowHeight: _kRowH,
      headerHeight: _kHeaderH,
      onMessage: (m, {error = false}) => _toast(m, error: error),
      onSaveNow: _saveNow,
    ),
  );

  Widget _gantt() => Container(
    color: Colors.white,
    child: ScheduleGantt(
      controller: _sheet,
      vertical: _ganttVert,
      rowHeight: _kRowH,
      headerHeight: _kHeaderH,
      statusDate: _sheet.mode == SheetMode.progress ? _sheet.asOf : DateTime.now(),
    ),
  );

  Widget _desktop(double maxWidth) {
    final full = kGutterW + _sheet.columns.fold<double>(0, (w, c) => w + c.width) + 12;
    final maxGrid = math.max(480.0, maxWidth - 220);
    final gridW = _gridWidth.clamp(480.0, math.max(480.0, math.min(maxGrid, full))).toDouble();
    return Row(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SizedBox(width: gridW, child: _grid()),
        MouseRegion(
          cursor: SystemMouseCursors.resizeColumn,
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onHorizontalDragUpdate: (d) =>
                setState(() => _gridWidth = (gridW + d.delta.dx).clamp(480.0, maxGrid)),
            onDoubleTap: () => setState(() => _gridWidth = full),
            child: Tooltip(
              message: 'Drag to resize · double-click to show all columns',
              waitDuration: const Duration(milliseconds: 800),
              child: Container(
                width: _kSplitterW,
                color: Colors.grey.shade200,
                child: Center(child: Container(width: 2, height: 32, color: Colors.grey.shade400)),
              ),
            ),
          ),
        ),
        Expanded(child: _gantt()),
      ],
    );
  }

  Widget _mobile() {
    return Column(
      children: [
        Container(
          color: Colors.white,
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
          child: SegmentedButton<bool>(
            segments: const [
              ButtonSegment(value: false, label: Text('Table'), icon: Icon(Icons.table_rows_outlined)),
              ButtonSegment(value: true, label: Text('Gantt'), icon: Icon(Icons.bar_chart_outlined)),
            ],
            selected: {_showMobileChart},
            onSelectionChanged: (s) => setState(() => _showMobileChart = s.first),
          ),
        ),
        Expanded(child: _showMobileChart ? _gantt() : _grid()),
      ],
    );
  }
}

// ─── Helpers ──────────────────────────────────────────────────────────────────

class _ProjectDropdown extends StatelessWidget {
  final List<Project> projects;
  final Project? selected;
  final ValueChanged<Project?> onChanged;

  const _ProjectDropdown({required this.projects, required this.selected, required this.onChanged});

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minWidth: 200, maxWidth: 260),
      child: DropdownButton<int?>(
        value: selected?.id,
        hint: Text(
          projects.isEmpty ? 'No projects' : 'Select project',
          style: TextStyle(fontSize: 13, color: Colors.grey.shade500),
        ),
        underline: const SizedBox(),
        isExpanded: true,
        items: projects
            .map(
              (p) => DropdownMenuItem<int?>(
                value: p.id,
                child: Text(p.name, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13)),
              ),
            )
            .toList(),
        onChanged: (id) {
          if (id == null) return;
          onChanged(projects.firstWhere((p) => p.id == id));
        },
      ),
    );
  }
}

class _EmptyState extends StatelessWidget {
  final IconData icon;
  final String title;
  final String subtitle;

  const _EmptyState({required this.icon, required this.title, required this.subtitle});

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Icon(icon, size: 48, color: Colors.grey.shade300),
          const SizedBox(height: 12),
          Text(title, style: TextStyle(fontSize: 15, color: Colors.grey.shade600)),
          const SizedBox(height: 4),
          Text(
            subtitle,
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 12, color: Colors.grey.shade400),
          ),
        ],
      ),
    );
  }
}
