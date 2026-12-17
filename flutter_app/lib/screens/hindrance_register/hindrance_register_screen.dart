import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../services/auth_service.dart';
import '../../services/hindrance_api.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kError = Color(0xFFD32F2F);
const Color _kInk = Color(0xFF1A1A2E);

const List<String> _kTypes = ['weather', 'drawing', 'material', 'labour', 'client', 'other'];

/// At this width and wider the register is a table; below it, a list of cards (phones).
const double _kTableBreakpoint = 900;

/// Below this width the add/edit form opens full screen instead of as a dialog.
const double _kFullScreenFormBreakpoint = 600;

const String _kPrefsFilters = 'hindrance_register.filters.v1';
const String _kPrefsLastProject = 'hindrance_register.last_project.v1';

const int _kPageSize = 200;

String _cap(String s) => s.isEmpty ? s : '${s[0].toUpperCase()}${s.substring(1)}';

String _fmtDate(String? iso) {
  if (iso == null) return '—';
  final d = DateTime.tryParse(iso);
  if (d == null) return iso;
  return '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';
}

String _errText(Object e) => e.toString().replaceFirst('Exception: ', '');

/// Projects on which the user may add hindrances (editor or higher).
List<ProjectAccess> _editableProjects() =>
    AuthService.instance.projects.where((p) => p.role != 'viewer').toList();

class HindranceRegisterScreen extends StatefulWidget {
  const HindranceRegisterScreen({super.key});

  @override
  State<HindranceRegisterScreen> createState() => _HindranceRegisterScreenState();
}

class _HindranceRegisterScreenState extends State<HindranceRegisterScreen> {
  // Filters. An empty project set means every project the user can see.
  Set<int> _projectIds = {};
  String _status = 'all';
  Set<String> _types = {};
  final _search = TextEditingController();
  Timer? _searchDebounce;

  List<Hindrance> _items = [];
  int _total = 0;
  int _openCount = 0;
  int _closedCount = 0;
  int _page = 1;
  bool _loading = true;
  bool _loadingMore = false;
  String? _error;
  int _requestSeq = 0;

  List<ProjectAccess> get _projects => AuthService.instance.projects;

  @override
  void initState() {
    super.initState();
    _restoreFiltersThenLoad();
  }

  @override
  void dispose() {
    _searchDebounce?.cancel();
    _search.dispose();
    super.dispose();
  }

  // ─── filters, remembered per browser ──────────────────────────────────────

  Future<void> _restoreFiltersThenLoad() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_kPrefsFilters);
      if (raw != null) {
        final j = jsonDecode(raw) as Map<String, dynamic>;
        final visible = _projects.map((p) => p.id).toSet();
        _projectIds = ((j['projects'] as List?) ?? const [])
            .whereType<int>()
            .where(visible.contains)
            .toSet();
        final s = j['status'] as String?;
        if (s == 'open' || s == 'closed' || s == 'all') _status = s!;
        _types = ((j['types'] as List?) ?? const [])
            .whereType<String>()
            .where(_kTypes.contains)
            .toSet();
      }
    } catch (_) {
      // Missing or unreadable preferences: start from "all projects".
    }
    if (mounted) _load();
  }

  Future<void> _saveFilters() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
        _kPrefsFilters,
        jsonEncode({
          'projects': _projectIds.toList(),
          'status': _status,
          'types': _types.toList(),
        }),
      );
    } catch (_) {}
  }

  bool get _hasFilters =>
      _projectIds.isNotEmpty || _status != 'all' || _types.isNotEmpty || _search.text.isNotEmpty;

  void _applyFilters(VoidCallback change) {
    setState(change);
    _saveFilters();
    _load();
  }

  void _resetFilters() {
    _search.clear();
    _applyFilters(() {
      _projectIds = {};
      _status = 'all';
      _types = {};
    });
  }

  void _onSearchChanged(String _) {
    _searchDebounce?.cancel();
    _searchDebounce = Timer(const Duration(milliseconds: 350), _load);
    setState(() {});
  }

  // ─── data ───────────────────────────────────────────────────────────────────

  Future<void> _load() async {
    final seq = ++_requestSeq;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final page = await HindranceApi.listAll(
        projectIds: _projectIds,
        status: _status,
        types: _types,
        query: _search.text,
        page: 1,
        pageSize: _kPageSize,
      );
      if (!mounted || seq != _requestSeq) return;
      setState(() {
        _items = page.items;
        _total = page.total;
        _openCount = page.openCount;
        _closedCount = page.closedCount;
        _page = 1;
      });
    } catch (e) {
      if (mounted && seq == _requestSeq) setState(() => _error = _errText(e));
    } finally {
      if (mounted && seq == _requestSeq) setState(() => _loading = false);
    }
  }

  Future<void> _loadMore() async {
    if (_loadingMore) return;
    final seq = _requestSeq;
    setState(() => _loadingMore = true);
    try {
      final page = await HindranceApi.listAll(
        projectIds: _projectIds,
        status: _status,
        types: _types,
        query: _search.text,
        page: _page + 1,
        pageSize: _kPageSize,
      );
      if (!mounted || seq != _requestSeq) return;
      setState(() {
        _items = [..._items, ...page.items];
        _total = page.total;
        _page += 1;
      });
    } catch (e) {
      _snack(_errText(e));
    } finally {
      if (mounted) setState(() => _loadingMore = false);
    }
  }

  void _snack(String message, {bool error = true}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(content: Text(message), backgroundColor: error ? _kError : null),
    );
  }

  // ─── actions ────────────────────────────────────────────────────────────────

  Future<void> _openForm(Hindrance? existing) async {
    final fullScreen = MediaQuery.of(context).size.width < _kFullScreenFormBreakpoint;
    int? initialProject = existing?.projectId;
    if (existing == null) initialProject = await _defaultProjectForNew();
    if (!mounted) return;
    final form = _HindranceForm(
      existing: existing,
      initialProjectId: initialProject,
      fullScreen: fullScreen,
    );
    final saved = await showDialog<bool>(
      context: context,
      barrierDismissible: !fullScreen,
      builder: (_) => fullScreen
          ? Dialog.fullscreen(child: form)
          : Dialog(
              insetPadding: const EdgeInsets.all(24),
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 560, maxHeight: 720),
                child: form,
              ),
            ),
    );
    if (saved == true) _load();
  }

  /// The filter's single project, else the last project used, if the user may add to it.
  Future<int?> _defaultProjectForNew() async {
    final editable = _editableProjects().map((p) => p.id).toSet();
    if (editable.length == 1) return editable.first;
    if (_projectIds.length == 1 && editable.contains(_projectIds.first)) return _projectIds.first;
    try {
      final prefs = await SharedPreferences.getInstance();
      final last = prefs.getInt(_kPrefsLastProject);
      if (last != null && editable.contains(last)) return last;
    } catch (_) {}
    return null;
  }

  Future<void> _toggleStatus(Hindrance h) async {
    final newStatus = h.status == 'open' ? 'closed' : 'open';
    try {
      await HindranceApi.updateHindrance(h.id, status: newStatus);
      _load();
    } catch (e) {
      _snack(_errText(e));
    }
  }

  Future<void> _delete(Hindrance h) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete hindrance?'),
        content: Text('Delete "${h.description}"${h.projectName != null ? ' on ${h.projectName}' : ''}? '
            'This cannot be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: _kError, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await HindranceApi.deleteHindrance(h.id);
      _load();
    } catch (e) {
      _snack(_errText(e));
    }
  }

  void _onAction(Hindrance h, String action) {
    switch (action) {
      case 'edit':
        _openForm(h);
      case 'toggle':
        _toggleStatus(h);
      case 'delete':
        _delete(h);
    }
  }

  // ─── layout ─────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final canAdd = _editableProjects().isNotEmpty;
    return LayoutBuilder(builder: (context, c) {
      final wide = c.maxWidth >= _kTableBreakpoint;
      return Stack(
        children: [
          Column(
            children: [
              _buildHeader(wide: wide, canAdd: canAdd),
              Expanded(child: _buildBody(wide: wide)),
            ],
          ),
          if (!wide && canAdd)
            Positioned(
              right: 16,
              bottom: 16,
              child: SafeArea(
                child: FloatingActionButton.extended(
                  heroTag: 'add-hindrance',
                  backgroundColor: _kBrand,
                  foregroundColor: Colors.white,
                  onPressed: () => _openForm(null),
                  icon: const Icon(Icons.add),
                  label: const Text('Add'),
                ),
              ),
            ),
        ],
      );
    });
  }

  Widget _buildHeader({required bool wide, required bool canAdd}) {
    final pad = wide ? const EdgeInsets.fromLTRB(24, 20, 24, 12) : const EdgeInsets.fromLTRB(12, 12, 12, 8);
    return Container(
      color: Colors.white,
      padding: pad,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (wide)
            Padding(
              padding: const EdgeInsets.only(bottom: 14),
              child: Row(
                children: [
                  Container(
                    padding: const EdgeInsets.all(8),
                    decoration: BoxDecoration(
                      color: _kBrand.withValues(alpha: 0.1),
                      borderRadius: BorderRadius.circular(8),
                    ),
                    child: const Icon(Icons.report_problem, color: _kBrand, size: 22),
                  ),
                  const SizedBox(width: 12),
                  const Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('Hindrance Register',
                            style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: _kInk)),
                        Text('Hindrances across all your projects',
                            style: TextStyle(fontSize: 12, color: Colors.grey)),
                      ],
                    ),
                  ),
                  if (canAdd)
                    ElevatedButton.icon(
                      style: ElevatedButton.styleFrom(
                        backgroundColor: _kBrand,
                        foregroundColor: Colors.white,
                        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
                      ),
                      onPressed: () => _openForm(null),
                      icon: const Icon(Icons.add, size: 18),
                      label: const Text('Add Hindrance', style: TextStyle(fontSize: 13)),
                    ),
                ],
              ),
            ),
          _buildFilters(wide: wide),
        ],
      ),
    );
  }

  Widget _buildFilters({required bool wide}) {
    final chips = <Widget>[
      _FilterButton(
        icon: Icons.apartment_outlined,
        label: _projectIds.isEmpty
            ? 'All projects (${_projects.length})'
            : _projectIds.length == 1
                ? _projects.firstWhere((p) => p.id == _projectIds.first,
                    orElse: () => ProjectAccess(id: 0, name: '1 project', role: '')).name
                : '${_projectIds.length} projects',
        active: _projectIds.isNotEmpty,
        onTap: _pickProjects,
      ),
      _FilterButton(
        icon: Icons.category_outlined,
        label: _types.isEmpty
            ? 'All types'
            : _types.length == 1
                ? _cap(_types.first)
                : '${_types.length} types',
        active: _types.isNotEmpty,
        onTap: _pickTypes,
      ),
      _StatusFilter(
        value: _status,
        openCount: _openCount,
        closedCount: _closedCount,
        onChanged: (v) => _applyFilters(() => _status = v),
      ),
      if (_hasFilters)
        TextButton(
          onPressed: _resetFilters,
          child: const Text('Reset to all'),
        ),
    ];

    final search = SizedBox(
      width: wide ? 280 : double.infinity,
      height: 44,
      child: TextField(
        controller: _search,
        onChanged: _onSearchChanged,
        textInputAction: TextInputAction.search,
        style: const TextStyle(fontSize: 14),
        decoration: InputDecoration(
          hintText: 'Search description, project, raised by',
          hintStyle: TextStyle(fontSize: 13, color: Colors.grey.shade500),
          prefixIcon: const Icon(Icons.search, size: 20),
          suffixIcon: _search.text.isEmpty
              ? null
              : IconButton(
                  tooltip: 'Clear search',
                  icon: const Icon(Icons.close, size: 18),
                  onPressed: () {
                    _search.clear();
                    _load();
                    setState(() {});
                  },
                ),
          isDense: true,
          contentPadding: EdgeInsets.zero,
          filled: true,
          fillColor: const Color(0xFFF5F7FA),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(8), borderSide: BorderSide.none),
        ),
      ),
    );

    if (wide) {
      return Row(
        children: [
          Expanded(child: Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: chips)),
          const SizedBox(width: 12),
          search,
        ],
      );
    }
    return Column(
      children: [
        search,
        const SizedBox(height: 8),
        SizedBox(
          height: 40,
          child: ListView.separated(
            scrollDirection: Axis.horizontal,
            itemCount: chips.length,
            separatorBuilder: (_, _) => const SizedBox(width: 8),
            itemBuilder: (_, i) => Center(child: chips[i]),
          ),
        ),
      ],
    );
  }

  Future<void> _pickProjects() async {
    final picked = await _showMultiPicker<int>(
      title: 'Projects',
      allLabel: 'All projects',
      options: [for (final p in _projects) MapEntry(p.id, p.name)],
      selected: _projectIds,
    );
    if (picked != null) _applyFilters(() => _projectIds = picked);
  }

  Future<void> _pickTypes() async {
    final picked = await _showMultiPicker<String>(
      title: 'Types',
      allLabel: 'All types',
      options: [for (final t in _kTypes) MapEntry(t, _cap(t))],
      selected: _types,
    );
    if (picked != null) _applyFilters(() => _types = picked);
  }

  /// A checklist in a bottom sheet on phones and a dialog on wider screens.
  /// Returns the chosen set (empty = all), or null if dismissed.
  Future<Set<T>?> _showMultiPicker<T>({
    required String title,
    required String allLabel,
    required List<MapEntry<T, String>> options,
    required Set<T> selected,
  }) {
    final narrow = MediaQuery.of(context).size.width < _kFullScreenFormBreakpoint;
    Widget body(BuildContext ctx) => _MultiPicker<T>(
          title: title,
          allLabel: allLabel,
          options: options,
          initial: selected,
          onDone: (v) => Navigator.pop(ctx, v),
        );
    if (narrow) {
      return showModalBottomSheet<Set<T>>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(16))),
        builder: (ctx) => ConstrainedBox(
          constraints: BoxConstraints(maxHeight: MediaQuery.of(ctx).size.height * 0.8),
          child: body(ctx),
        ),
      );
    }
    return showDialog<Set<T>>(
      context: context,
      builder: (ctx) => Dialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
        child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 420, maxHeight: 560), child: body(ctx)),
      ),
    );
  }

  Widget _buildBody({required bool wide}) {
    if (_loading && _items.isEmpty) {
      return const Center(child: CircularProgressIndicator(color: _kBrand));
    }
    if (_error != null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(_error!, textAlign: TextAlign.center, style: const TextStyle(color: _kError)),
              const SizedBox(height: 12),
              ElevatedButton(onPressed: _load, child: const Text('Retry')),
            ],
          ),
        ),
      );
    }
    if (_projects.isEmpty) {
      return const _EmptyState(
        icon: Icons.apartment_outlined,
        title: 'You are not on any project yet',
        subtitle: 'Ask a project admin to add you to a project.',
      );
    }
    if (_items.isEmpty) {
      return _EmptyState(
        icon: Icons.check_circle_outline,
        title: _hasFilters ? 'No hindrances match these filters' : 'No hindrances recorded',
        subtitle: _hasFilters
            ? 'Change the filters or reset to see all hindrances.'
            : (_editableProjects().isEmpty
                ? 'Nothing has been raised on your projects yet.'
                : 'Use "Add" to log the first one.'),
      );
    }

    final hasMore = _items.length < _total;
    final footer = Padding(
      padding: const EdgeInsets.fromLTRB(16, 8, 16, 96),
      child: Center(
        child: hasMore
            ? OutlinedButton(
                onPressed: _loadingMore ? null : _loadMore,
                child: Text(_loadingMore ? 'Loading…' : 'Show more (${_items.length} of $_total)'),
              )
            : Text('$_total hindrance${_total == 1 ? '' : 's'}',
                style: TextStyle(fontSize: 12, color: Colors.grey.shade500)),
      ),
    );

    final list = wide
        ? _HindranceTable(items: _items, onAction: _onAction, footer: footer)
        : ListView.builder(
            padding: const EdgeInsets.fromLTRB(12, 12, 12, 0),
            itemCount: _items.length + 1,
            itemBuilder: (_, i) => i == _items.length
                ? footer
                : _HindranceCard(hindrance: _items[i], onAction: (a) => _onAction(_items[i], a)),
          );

    return RefreshIndicator(
      color: _kBrand,
      onRefresh: _load,
      child: Stack(
        children: [
          list,
          if (_loading) const LinearProgressIndicator(minHeight: 2, color: _kBrand),
        ],
      ),
    );
  }
}

// ─── Wide layout: table ───────────────────────────────────────────────────────

class _HindranceTable extends StatelessWidget {
  final List<Hindrance> items;
  final void Function(Hindrance, String) onAction;
  final Widget footer;

  const _HindranceTable({required this.items, required this.onAction, required this.footer});

  static const _flex = [3, 2, 2, 6, 3, 1, 2];
  static const _labels = ['Project', 'Raised', 'Type', 'Description', 'Activity', 'Delay', 'Status'];

  @override
  Widget build(BuildContext context) {
    final headStyle = TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Colors.grey.shade600);
    return ListView.builder(
      padding: const EdgeInsets.fromLTRB(24, 12, 24, 0),
      itemCount: items.length + 2,
      itemBuilder: (context, i) {
        if (i == 0) {
          return Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: const BoxDecoration(
              border: Border(bottom: BorderSide(color: Color(0xFFE3E8EE))),
            ),
            child: Row(children: [
              for (var c = 0; c < _labels.length; c++)
                Expanded(flex: _flex[c], child: Text(_labels[c], style: headStyle)),
              const SizedBox(width: 40),
            ]),
          );
        }
        if (i == items.length + 1) return footer;
        final h = items[i - 1];
        final cell = const TextStyle(fontSize: 13, color: Colors.black87);
        return Material(
          color: Colors.white,
          child: InkWell(
            onTap: h.canEdit ? () => onAction(h, 'edit') : () => _showDetails(context, h),
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              decoration: const BoxDecoration(
                border: Border(bottom: BorderSide(color: Color(0xFFEEF1F4))),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Expanded(
                    flex: _flex[0],
                    child: Text(h.projectName ?? '—', style: cell.copyWith(fontWeight: FontWeight.w600),
                        overflow: TextOverflow.ellipsis, maxLines: 2),
                  ),
                  Expanded(flex: _flex[1], child: Text(_fmtDate(h.raisedOn), style: cell)),
                  Expanded(
                    flex: _flex[2],
                    child: Align(alignment: Alignment.centerLeft, child: _TypeChip(type: h.type)),
                  ),
                  Expanded(
                    flex: _flex[3],
                    child: Padding(
                      padding: const EdgeInsets.only(right: 12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(h.description, style: cell, maxLines: 3, overflow: TextOverflow.ellipsis),
                          if (h.remarks != null && h.remarks!.isNotEmpty)
                            Text(h.remarks!,
                                style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis),
                        ],
                      ),
                    ),
                  ),
                  Expanded(
                    flex: _flex[4],
                    child: Text(h.activityName ?? '—', style: cell, maxLines: 2, overflow: TextOverflow.ellipsis),
                  ),
                  Expanded(
                    flex: _flex[5],
                    child: Text(h.delayDays != null ? '${h.delayDays} d' : '—', style: cell),
                  ),
                  Expanded(
                    flex: _flex[6],
                    child: Align(alignment: Alignment.centerLeft, child: _StatusChip(status: h.status)),
                  ),
                  SizedBox(
                    width: 40,
                    child: h.canEdit
                        ? _ActionsMenu(hindrance: h, onSelected: (a) => onAction(h, a))
                        : Tooltip(
                            message: 'View only: your role on this project is ${h.myRole}',
                            child: Icon(Icons.visibility_outlined, size: 16, color: Colors.grey.shade400),
                          ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}

void _showDetails(BuildContext context, Hindrance h) {
  showDialog(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(h.description, style: const TextStyle(fontSize: 16)),
      content: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (final e in _detailPairs(h)) Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: _Detail(e.key, e.value),
          ),
          const SizedBox(height: 6),
          Text('View only: your role on this project is ${h.myRole}.',
              style: TextStyle(fontSize: 12, color: Colors.grey.shade600)),
        ],
      ),
      actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
    ),
  );
}

List<MapEntry<String, String>> _detailPairs(Hindrance h) => [
      if (h.projectName != null) MapEntry('Project', h.projectName!),
      MapEntry('Type', _cap(h.type)),
      MapEntry('Status', _cap(h.status)),
      if (h.raisedOn != null) MapEntry('Raised', _fmtDate(h.raisedOn)),
      if (h.startDate != null) MapEntry('From', _fmtDate(h.startDate)),
      if (h.endDate != null) MapEntry('To', _fmtDate(h.endDate)),
      if (h.delayDays != null) MapEntry('Delay', '${h.delayDays} day(s)'),
      if (h.activityName != null) MapEntry('Activity', h.activityName!),
      if (h.raisedBy != null) MapEntry('By', h.raisedBy!),
      if (h.remarks != null && h.remarks!.isNotEmpty) MapEntry('Remarks', h.remarks!),
    ];

// ─── Narrow layout: cards ─────────────────────────────────────────────────────

class _HindranceCard extends StatelessWidget {
  final Hindrance hindrance;
  final ValueChanged<String> onAction;

  const _HindranceCard({required this.hindrance, required this.onAction});

  @override
  Widget build(BuildContext context) {
    final h = hindrance;
    final isOpen = h.status == 'open';
    final meta = <String>[
      if (h.raisedOn != null) 'Raised ${_fmtDate(h.raisedOn)}',
      if (h.raisedBy != null) 'by ${h.raisedBy}',
    ].join(' ');
    return Container(
      margin: const EdgeInsets.only(bottom: 10),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: isOpen ? Colors.orange.shade200 : Colors.grey.shade200),
      ),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: h.canEdit ? () => onAction('edit') : () => _showDetails(context, h),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(14, 10, 4, 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: Text(h.projectName ?? '',
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Colors.grey.shade700)),
                  ),
                  _StatusChip(status: h.status),
                  if (h.canEdit)
                    _ActionsMenu(hindrance: h, onSelected: onAction)
                  else
                    const SizedBox(width: 10),
                ],
              ),
              const SizedBox(height: 4),
              Padding(
                padding: const EdgeInsets.only(right: 10),
                child: Text(h.description,
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: _kInk, height: 1.3)),
              ),
              const SizedBox(height: 8),
              Padding(
                padding: const EdgeInsets.only(right: 10),
                child: Wrap(
                  spacing: 10,
                  runSpacing: 6,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    _TypeChip(type: h.type),
                    if (h.delayDays != null)
                      Text('${h.delayDays} day${h.delayDays == 1 ? '' : 's'} delay',
                          style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: Colors.black87)),
                    if (h.activityName != null)
                      Text(h.activityName!, style: TextStyle(fontSize: 12, color: Colors.grey.shade700)),
                  ],
                ),
              ),
              if (meta.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text(meta, style: TextStyle(fontSize: 12, color: Colors.grey.shade500)),
              ],
              if (h.remarks != null && h.remarks!.isNotEmpty) ...[
                const SizedBox(height: 4),
                Padding(
                  padding: const EdgeInsets.only(right: 10),
                  child: Text('Remarks: ${h.remarks}', style: TextStyle(fontSize: 12, color: Colors.grey.shade600)),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class _ActionsMenu extends StatelessWidget {
  final Hindrance hindrance;
  final ValueChanged<String> onSelected;

  const _ActionsMenu({required this.hindrance, required this.onSelected});

  @override
  Widget build(BuildContext context) {
    final isOpen = hindrance.status == 'open';
    return PopupMenuButton<String>(
      tooltip: 'Actions',
      icon: Icon(Icons.more_vert, size: 20, color: Colors.grey.shade600),
      onSelected: onSelected,
      itemBuilder: (_) => [
        const PopupMenuItem(
          value: 'edit',
          child: Row(children: [Icon(Icons.edit_outlined, size: 18), SizedBox(width: 10), Text('Edit')]),
        ),
        PopupMenuItem(
          value: 'toggle',
          child: Row(children: [
            Icon(isOpen ? Icons.check_circle_outline : Icons.radio_button_unchecked, size: 18),
            const SizedBox(width: 10),
            Text(isOpen ? 'Mark closed' : 'Reopen'),
          ]),
        ),
        const PopupMenuItem(
          value: 'delete',
          child: Row(children: [
            Icon(Icons.delete_outline, size: 18, color: _kError),
            SizedBox(width: 10),
            Text('Delete', style: TextStyle(color: _kError)),
          ]),
        ),
      ],
    );
  }
}

// ─── Filters ──────────────────────────────────────────────────────────────────

class _FilterButton extends StatelessWidget {
  final IconData icon;
  final String label;
  final bool active;
  final VoidCallback onTap;

  const _FilterButton({required this.icon, required this.label, required this.active, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final color = active ? _kBrand : Colors.grey.shade800;
    return OutlinedButton.icon(
      onPressed: onTap,
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(0, 40),
        padding: const EdgeInsets.symmetric(horizontal: 12),
        foregroundColor: color,
        backgroundColor: active ? _kBrand.withValues(alpha: 0.08) : Colors.white,
        side: BorderSide(color: active ? _kBrand : Colors.grey.shade300),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
      ),
      icon: Icon(icon, size: 16),
      label: Row(mainAxisSize: MainAxisSize.min, children: [
        ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 180),
          child: Text(label, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 13)),
        ),
        const Icon(Icons.arrow_drop_down, size: 18),
      ]),
    );
  }
}

class _StatusFilter extends StatelessWidget {
  final String value;
  final int openCount;
  final int closedCount;
  final ValueChanged<String> onChanged;

  const _StatusFilter({
    required this.value,
    required this.openCount,
    required this.closedCount,
    required this.onChanged,
  });

  @override
  Widget build(BuildContext context) {
    return SegmentedButton<String>(
      showSelectedIcon: false,
      segments: [
        ButtonSegment(value: 'all', label: Text('All ${openCount + closedCount}')),
        ButtonSegment(value: 'open', label: Text('Open $openCount')),
        ButtonSegment(value: 'closed', label: Text('Closed $closedCount')),
      ],
      selected: {value},
      onSelectionChanged: (s) => onChanged(s.first),
      style: ButtonStyle(
        textStyle: WidgetStateProperty.all(const TextStyle(fontSize: 13)),
        visualDensity: VisualDensity.compact,
        minimumSize: WidgetStateProperty.all(const Size(0, 40)),
      ),
    );
  }
}

class _MultiPicker<T> extends StatefulWidget {
  final String title;
  final String allLabel;
  final List<MapEntry<T, String>> options;
  final Set<T> initial;
  final ValueChanged<Set<T>> onDone;

  const _MultiPicker({
    required this.title,
    required this.allLabel,
    required this.options,
    required this.initial,
    required this.onDone,
  });

  @override
  State<_MultiPicker<T>> createState() => _MultiPickerState<T>();
}

class _MultiPickerState<T> extends State<_MultiPicker<T>> {
  late Set<T> _sel = {...widget.initial};

  @override
  Widget build(BuildContext context) {
    final all = _sel.isEmpty;
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(20, 16, 12, 4),
          child: Row(children: [
            Expanded(
              child: Text(widget.title, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700)),
            ),
            TextButton(onPressed: () => widget.onDone(_sel), child: const Text('Done')),
          ]),
        ),
        CheckboxListTile(
          value: all,
          activeColor: _kBrand,
          title: Text(widget.allLabel, style: const TextStyle(fontWeight: FontWeight.w600)),
          onChanged: (_) => setState(() => _sel = {}),
        ),
        const Divider(height: 1),
        Flexible(
          child: ListView(
            shrinkWrap: true,
            children: [
              for (final o in widget.options)
                CheckboxListTile(
                  value: _sel.contains(o.key),
                  activeColor: _kBrand,
                  title: Text(o.value),
                  onChanged: (v) => setState(() {
                    if (v == true) {
                      _sel.add(o.key);
                    } else {
                      _sel.remove(o.key);
                    }
                    // Every option ticked is the same as "all".
                    if (_sel.length == widget.options.length) _sel = {};
                  }),
                ),
            ],
          ),
        ),
        const SizedBox(height: 8),
      ],
    );
  }
}

// ─── Add / edit form ──────────────────────────────────────────────────────────

class _HindranceForm extends StatefulWidget {
  final Hindrance? existing;
  final int? initialProjectId;
  final bool fullScreen;

  const _HindranceForm({this.existing, this.initialProjectId, required this.fullScreen});

  @override
  State<_HindranceForm> createState() => _HindranceFormState();
}

class _HindranceFormState extends State<_HindranceForm> {
  final _formKey = GlobalKey<FormState>();
  late final TextEditingController _description;
  late final TextEditingController _remarks;
  late final TextEditingController _delayDays;
  late String _type;
  late String _status;
  int? _projectId;
  int? _activityId;
  DateTime? _raisedOn;
  DateTime? _startDate;
  DateTime? _endDate;
  List<ActivityOption> _activities = [];
  bool _loadingActivities = false;
  bool _saving = false;
  String? _error;

  bool get _isNew => widget.existing == null;

  @override
  void initState() {
    super.initState();
    final e = widget.existing;
    _description = TextEditingController(text: e?.description ?? '');
    _remarks = TextEditingController(text: e?.remarks ?? '');
    _delayDays = TextEditingController(text: e?.delayDays?.toString() ?? '');
    _type = e?.type ?? _kTypes.first;
    _status = e?.status ?? 'open';
    _projectId = e?.projectId ?? widget.initialProjectId;
    _activityId = e?.activityId;
    _raisedOn = e?.raisedOn != null ? DateTime.tryParse(e!.raisedOn!) : (_isNew ? DateTime.now() : null);
    _startDate = e?.startDate != null ? DateTime.tryParse(e!.startDate!) : null;
    _endDate = e?.endDate != null ? DateTime.tryParse(e!.endDate!) : null;
    if (_projectId != null) _loadActivities(_projectId!);
  }

  @override
  void dispose() {
    _description.dispose();
    _remarks.dispose();
    _delayDays.dispose();
    super.dispose();
  }

  Future<void> _loadActivities(int projectId) async {
    setState(() => _loadingActivities = true);
    try {
      final list = await HindranceApi.activityOptions(projectId);
      if (!mounted || projectId != _projectId) return;
      setState(() {
        _activities = list;
        if (_activityId != null && !list.any((a) => a.id == _activityId)) _activityId = null;
      });
    } catch (_) {
      if (mounted) setState(() => _activities = []);
    } finally {
      if (mounted) setState(() => _loadingActivities = false);
    }
  }

  String? _iso(DateTime? d) => d == null
      ? null
      : '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

  Future<void> _pick(String which) async {
    final current = switch (which) { 'raised' => _raisedOn, 'start' => _startDate, _ => _endDate };
    final d = await showDatePicker(
      context: context,
      initialDate: current ?? DateTime.now(),
      firstDate: DateTime(2000),
      lastDate: DateTime(2100),
      builder: (ctx, child) => Theme(
        data: Theme.of(ctx).copyWith(colorScheme: const ColorScheme.light(primary: _kBrand)),
        child: child!,
      ),
    );
    if (d == null) return;
    setState(() {
      switch (which) {
        case 'raised':
          _raisedOn = d;
        case 'start':
          _startDate = d;
        default:
          _endDate = d;
      }
    });
  }

  Future<void> _submit() async {
    if (!_formKey.currentState!.validate()) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    final delay = int.tryParse(_delayDays.text.trim());
    try {
      if (_isNew) {
        await HindranceApi.createHindrance(
          projectId: _projectId!,
          raisedOn: _iso(_raisedOn),
          type: _type,
          description: _description.text.trim(),
          activityId: _activityId,
          startDate: _iso(_startDate),
          endDate: _iso(_endDate),
          delayDays: delay,
          status: _status,
          remarks: _remarks.text.trim().isEmpty ? null : _remarks.text.trim(),
        );
        try {
          final prefs = await SharedPreferences.getInstance();
          await prefs.setInt(_kPrefsLastProject, _projectId!);
        } catch (_) {}
      } else {
        await HindranceApi.updateHindrance(
          widget.existing!.id,
          raisedOn: _iso(_raisedOn),
          type: _type,
          description: _description.text.trim(),
          activityId: _activityId,
          clearActivity: _activityId == null && widget.existing!.activityId != null,
          startDate: _iso(_startDate),
          endDate: _iso(_endDate),
          delayDays: delay,
          status: _status,
          remarks: _remarks.text.trim(),
        );
      }
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) setState(() => _error = _errText(e));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  InputDecoration _dec(String label) =>
      InputDecoration(labelText: label, border: const OutlineInputBorder(), isDense: true);

  @override
  Widget build(BuildContext context) {
    final title = _isNew ? 'Add Hindrance' : 'Edit Hindrance';
    final saveButton = ElevatedButton(
      style: ElevatedButton.styleFrom(
        backgroundColor: _kBrand,
        foregroundColor: Colors.white,
        minimumSize: const Size(88, 44),
      ),
      onPressed: _saving ? null : _submit,
      child: _saving
          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
          : Text(_isNew ? 'Add' : 'Save'),
    );

    return Material(
      color: Colors.white,
      borderRadius: widget.fullScreen ? null : BorderRadius.circular(12),
      clipBehavior: Clip.antiAlias,
      child: SafeArea(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 8, 16, 8),
              child: Row(children: [
                IconButton(
                  tooltip: 'Close',
                  icon: const Icon(Icons.close),
                  onPressed: _saving ? null : () => Navigator.pop(context, false),
                ),
                const SizedBox(width: 4),
                Expanded(
                  child: Text(title, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: _kInk)),
                ),
                if (widget.fullScreen) saveButton,
              ]),
            ),
            const Divider(height: 1),
            Flexible(
              child: Form(
                key: _formKey,
                child: LayoutBuilder(builder: (context, c) {
                  final twoCol = c.maxWidth >= 460;
                  Widget pair(Widget a, Widget b) => twoCol
                      ? Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Expanded(child: a),
                          const SizedBox(width: 12),
                          Expanded(child: b),
                        ])
                      : Column(children: [a, const SizedBox(height: 14), b]);
                  return SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(20, 16, 20, 20),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (_error != null) _ErrorBox(message: _error!),
                        _buildProjectField(),
                        const SizedBox(height: 14),
                        pair(
                          DropdownButtonFormField<String>(
                            value: _type,
                            decoration: _dec('Type *'),
                            items: _kTypes.map((t) => DropdownMenuItem(value: t, child: Text(_cap(t)))).toList(),
                            onChanged: (v) => setState(() => _type = v!),
                          ),
                          DropdownButtonFormField<String>(
                            value: _status,
                            decoration: _dec('Status'),
                            items: const [
                              DropdownMenuItem(value: 'open', child: Text('Open')),
                              DropdownMenuItem(value: 'closed', child: Text('Closed')),
                            ],
                            onChanged: (v) => setState(() => _status = v!),
                          ),
                        ),
                        const SizedBox(height: 14),
                        TextFormField(
                          controller: _description,
                          minLines: 2,
                          maxLines: 5,
                          textCapitalization: TextCapitalization.sentences,
                          decoration: _dec('What is blocking work? *'),
                          validator: (v) => (v == null || v.trim().isEmpty) ? 'Required' : null,
                        ),
                        const SizedBox(height: 14),
                        _DateField(label: 'Raised on', date: _raisedOn, onTap: () => _pick('raised')),
                        const SizedBox(height: 14),
                        pair(
                          _DateField(label: 'From date', date: _startDate, onTap: () => _pick('start')),
                          _DateField(label: 'To date', date: _endDate, onTap: () => _pick('end')),
                        ),
                        const SizedBox(height: 14),
                        pair(
                          DropdownButtonFormField<int?>(
                            value: _activityId,
                            isExpanded: true,
                            decoration: _dec(_loadingActivities ? 'Loading activities…' : 'Linked activity (optional)'),
                            items: [
                              const DropdownMenuItem<int?>(value: null, child: Text('None')),
                              ..._activities.map((a) => DropdownMenuItem<int?>(
                                  value: a.id, child: Text(a.name, overflow: TextOverflow.ellipsis))),
                            ],
                            onChanged: _projectId == null ? null : (v) => setState(() => _activityId = v),
                          ),
                          TextFormField(
                            controller: _delayDays,
                            keyboardType: TextInputType.number,
                            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                            decoration: _dec('Delay (days)').copyWith(
                                helperText: 'Leave blank to count from the dates'),
                          ),
                        ),
                        const SizedBox(height: 14),
                        TextFormField(
                          controller: _remarks,
                          minLines: 2,
                          maxLines: 4,
                          textCapitalization: TextCapitalization.sentences,
                          decoration: _dec('Remarks (optional)'),
                        ),
                      ],
                    ),
                  );
                }),
              ),
            ),
            if (!widget.fullScreen) ...[
              const Divider(height: 1),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
                child: Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                  TextButton(
                    onPressed: _saving ? null : () => Navigator.pop(context, false),
                    child: const Text('Cancel'),
                  ),
                  const SizedBox(width: 8),
                  saveButton,
                ]),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildProjectField() {
    if (!_isNew) {
      return InputDecorator(
        decoration: _dec('Project'),
        child: Text(widget.existing!.projectName ?? 'Project ${widget.existing!.projectId}'),
      );
    }
    final projects = _editableProjects();
    return DropdownButtonFormField<int>(
      value: projects.any((p) => p.id == _projectId) ? _projectId : null,
      isExpanded: true,
      decoration: _dec('Project *'),
      hint: const Text('Choose a project'),
      items: projects
          .map((p) => DropdownMenuItem(value: p.id, child: Text(p.name, overflow: TextOverflow.ellipsis)))
          .toList(),
      validator: (v) => v == null ? 'Choose a project' : null,
      onChanged: (v) {
        if (v == null || v == _projectId) return;
        setState(() {
          _projectId = v;
          _activityId = null;
          _activities = [];
        });
        _loadActivities(v);
      },
    );
  }
}

// ─── Small widgets ────────────────────────────────────────────────────────────

class _Detail extends StatelessWidget {
  final String label;
  final String value;

  const _Detail(this.label, this.value);

  @override
  Widget build(BuildContext context) {
    return RichText(
      text: TextSpan(children: [
        TextSpan(
            text: '$label: ',
            style: TextStyle(fontSize: 12, color: Colors.grey.shade600, fontWeight: FontWeight.w600)),
        TextSpan(text: value, style: const TextStyle(fontSize: 13, color: Colors.black87)),
      ]),
    );
  }
}

class _DateField extends StatelessWidget {
  final String label;
  final DateTime? date;
  final VoidCallback onTap;

  const _DateField({required this.label, required this.date, required this.onTap});

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      child: InputDecorator(
        decoration: InputDecoration(
          labelText: label,
          border: const OutlineInputBorder(),
          isDense: true,
          suffixIcon: const Icon(Icons.calendar_today_outlined, size: 16),
        ),
        child: Text(
          date != null
              ? '${date!.day.toString().padLeft(2, '0')}/${date!.month.toString().padLeft(2, '0')}/${date!.year}'
              : '—',
          style: TextStyle(fontSize: 14, color: date != null ? Colors.black87 : Colors.grey.shade400),
        ),
      ),
    );
  }
}

class _TypeChip extends StatelessWidget {
  final String type;
  const _TypeChip({required this.type});

  static const _colors = {
    'weather': Color(0xFF1565C0),
    'drawing': Color(0xFF6A1B9A),
    'material': Color(0xFF2E7D32),
    'labour': Color(0xFFF57F17),
    'client': Color(0xFFBF360C),
    'other': Color(0xFF37474F),
  };

  @override
  Widget build(BuildContext context) {
    final color = _colors[type.toLowerCase()] ?? const Color(0xFF37474F);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: color.withValues(alpha: 0.3)),
      ),
      child: Text(_cap(type), style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: color)),
    );
  }
}

class _StatusChip extends StatelessWidget {
  final String status;
  const _StatusChip({required this.status});

  @override
  Widget build(BuildContext context) {
    final isOpen = status == 'open';
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: isOpen ? Colors.orange.shade100 : const Color(0xFF2E7D32).withValues(alpha: 0.1),
        borderRadius: BorderRadius.circular(12),
      ),
      child: Text(
        isOpen ? 'Open' : 'Closed',
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w600,
          color: isOpen ? Colors.orange.shade800 : const Color(0xFF2E7D32),
        ),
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
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(icon, size: 48, color: Colors.grey.shade300),
            const SizedBox(height: 12),
            Text(title, textAlign: TextAlign.center, style: TextStyle(fontSize: 15, color: Colors.grey.shade700)),
            const SizedBox(height: 4),
            Text(subtitle, textAlign: TextAlign.center, style: TextStyle(fontSize: 13, color: Colors.grey.shade500)),
          ],
        ),
      ),
    );
  }
}

class _ErrorBox extends StatelessWidget {
  final String message;
  const _ErrorBox({required this.message});

  @override
  Widget build(BuildContext context) {
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: _kError.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Text(message, style: const TextStyle(color: _kError, fontSize: 13)),
    );
  }
}
