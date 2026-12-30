import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/project_api.dart';
import '../../services/sub_project_api.dart';
import '../../widgets/project_picker.dart';
import 'sub_project_import_dialog.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kError = Color(0xFFD32F2F);
const Color _kGreen = Color(0xFF2E7D32);

String _msg(Object e) => e.toString().replaceFirst('Exception: ', '');

/// The sub-project master: every block, building or phase of the projects the user manages.
class SubProjectsTab extends StatefulWidget {
  /// The projects the user manages.
  final List<Project> projects;
  final bool includeArchived;

  /// Show only this project's sub-projects.
  final Project? project;
  final ValueChanged<Project?> onProjectChanged;

  /// An import may have added projects.
  final VoidCallback onImported;

  const SubProjectsTab({
    super.key,
    required this.projects,
    required this.includeArchived,
    required this.project,
    required this.onProjectChanged,
    required this.onImported,
  });

  @override
  State<SubProjectsTab> createState() => _SubProjectsTabState();
}

class _SubProjectsTabState extends State<SubProjectsTab> {
  List<SubProject> _all = [];
  String _query = '';
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final rows = await SubProjectApi.list(includeArchived: widget.includeArchived);
      if (mounted) {
        setState(() {
          _all = rows;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  List<SubProject> get _shown {
    final ids = widget.project != null ? {widget.project!.id} : widget.projects.map((p) => p.id).toSet();
    return _all.where((s) => ids.contains(s.projectId) && subProjectMatches(s, _query.trim())).toList();
  }

  void _snack(String text, {bool error = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(SnackBar(content: Text(text), backgroundColor: error ? _kError : null));
  }

  Future<void> _run(Future<void> Function() action) async {
    try {
      await action();
      await _load();
    } catch (e) {
      _snack(_msg(e), error: true);
    }
  }

  Future<void> _edit(SubProject? existing) async {
    final saved = await showDialog<bool>(
      context: context,
      builder: (_) => _SubProjectDialog(existing: existing, projects: widget.projects, project: widget.project),
    );
    if (saved == true) _load();
  }

  Future<void> _delete(SubProject s) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete sub-project?'),
        content: Text('Delete "${s.name}" from ${s.projectName}? This cannot be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: _kError),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete', style: TextStyle(color: Colors.white)),
          ),
        ],
      ),
    );
    if (ok == true) await _run(() => SubProjectApi.delete(s.id));
  }

  Future<void> _import() async {
    final done = await showDialog<SubProjectImport>(
      context: context,
      barrierDismissible: false,
      builder: (_) => SubProjectImportDialog(projects: widget.projects),
    );
    if (done == null) return;
    _snack('Imported: ${done.count('create')} added, ${done.count('update')} updated, '
        '${done.count('archive')} archived.');
    widget.onImported();
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, box) {
      final narrow = box.maxWidth < 700;
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: EdgeInsets.fromLTRB(narrow ? 16 : 24, 16, narrow ? 16 : 24, 0),
            child: _toolbar(narrow),
          ),
          Expanded(child: _body(narrow)),
        ],
      );
    });
  }

  Widget _toolbar(bool narrow) {
    return Wrap(
      spacing: 12,
      runSpacing: 10,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        SizedBox(
          width: narrow ? double.infinity : 280,
          child: TextField(
            onChanged: (q) => setState(() => _query = q),
            style: const TextStyle(fontSize: 14),
            decoration: const InputDecoration(
              hintText: 'Search name, code or project',
              prefixIcon: Icon(Icons.search, size: 18),
              isDense: true,
              filled: true,
              fillColor: Colors.white,
              border: OutlineInputBorder(),
            ),
          ),
        ),
        Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Flexible(
              child: ProjectPicker(
                  projects: widget.projects,
                  selected: widget.project,
                  onChanged: widget.onProjectChanged),
            ),
            if (widget.project != null)
              IconButton(
                tooltip: 'Show all projects',
                icon: const Icon(Icons.close, size: 18),
                onPressed: () => widget.onProjectChanged(null),
              ),
          ],
        ),
        if (AuthService.instance.isAdmin)
          OutlinedButton.icon(
            onPressed: _import,
            icon: const Icon(Icons.upload_file, size: 18),
            label: const Text('Import from ERP', style: TextStyle(fontSize: 13)),
          ),
        ElevatedButton.icon(
          style: ElevatedButton.styleFrom(backgroundColor: _kBrand, foregroundColor: Colors.white),
          onPressed: widget.projects.isEmpty ? null : () => _edit(null),
          icon: const Icon(Icons.add, size: 18),
          label: const Text('New Sub-project', style: TextStyle(fontSize: 13)),
        ),
      ],
    );
  }

  Widget _body(bool narrow) {
    if (_loading) return const Center(child: CircularProgressIndicator(color: _kBrand));
    if (_error != null) {
      return Center(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(_error!, style: const TextStyle(color: _kError)),
            const SizedBox(height: 12),
            ElevatedButton(onPressed: _load, child: const Text('Retry')),
          ],
        ),
      );
    }
    final rows = _shown;
    if (rows.isEmpty) {
      return Center(child: Text('No sub-projects found', style: TextStyle(color: Colors.grey.shade600)));
    }
    return Padding(
      padding: EdgeInsets.all(narrow ? 16 : 24),
      child: Container(
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: Colors.grey.shade200),
        ),
        clipBehavior: Clip.hardEdge,
        child: Column(
          children: [
            if (!narrow) _header(),
            Expanded(
              child: ListView.separated(
                itemCount: rows.length,
                separatorBuilder: (_, _) => Divider(height: 1, color: Colors.grey.shade100),
                itemBuilder: (_, i) => narrow ? _narrowRow(rows[i]) : _wideRow(rows[i]),
              ),
            ),
            Divider(height: 1, color: Colors.grey.shade200),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
              child: Align(
                alignment: Alignment.centerLeft,
                child: Text(
                    '${rows.length} sub-project${rows.length == 1 ? '' : 's'} in '
                    '${rows.map((s) => s.projectId).toSet().length} project(s)',
                    style: TextStyle(fontSize: 12, color: Colors.grey.shade600)),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _columns(List<Widget> cells) => Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
        child: Row(
          children: [
            Expanded(flex: 5, child: cells[0]),
            const SizedBox(width: 12),
            Expanded(flex: 5, child: cells[1]),
            const SizedBox(width: 12),
            Expanded(flex: 2, child: cells[2]),
            const SizedBox(width: 12),
            SizedBox(width: 80, child: Align(alignment: Alignment.centerLeft, child: cells[3])),
            SizedBox(width: 120, child: cells[4]),
          ],
        ),
      );

  Widget _header() {
    const style = TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: Colors.grey, letterSpacing: 0.5);
    return Container(
      decoration: BoxDecoration(
        color: Colors.grey.shade50,
        border: Border(bottom: BorderSide(color: Colors.grey.shade200)),
      ),
      child: _columns([
        for (final t in ['Project', 'Sub-project', 'Code', 'Status', 'Actions']) Text(t, style: style),
      ]),
    );
  }

  Widget _name(SubProject s) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(s.name,
              style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                  color: s.isArchived ? Colors.grey : Colors.black87)),
          if (s.isWholeProject)
            Text('Same name as project', style: TextStyle(fontSize: 11, color: Colors.grey.shade600)),
        ],
      );

  Widget _wideRow(SubProject s) {
    final style = TextStyle(fontSize: 13, color: s.isArchived ? Colors.grey : Colors.black54);
    return ColoredBox(
      color: s.isArchived ? Colors.grey.shade50 : Colors.white,
      child: _columns([
        Text(s.projectName, style: style),
        _name(s),
        Text(s.code ?? '—', style: style),
        _status(s),
        _actions(s),
      ]),
    );
  }

  Widget _narrowRow(SubProject s) => Container(
        color: s.isArchived ? Colors.grey.shade50 : Colors.white,
        padding: const EdgeInsets.fromLTRB(16, 10, 4, 10),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  _name(s),
                  const SizedBox(height: 2),
                  Text([if (!s.isWholeProject) s.projectName, s.code ?? 'No code', if (s.isArchived) 'Archived'].join(' · '),
                      style: TextStyle(fontSize: 12, color: Colors.grey.shade600)),
                ],
              ),
            ),
            _actions(s),
          ],
        ),
      );

  Widget _status(SubProject s) => Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
        decoration: BoxDecoration(
          color: s.isArchived ? Colors.grey.shade100 : _kGreen.withValues(alpha: 0.1),
          borderRadius: BorderRadius.circular(12),
        ),
        child: Text(s.isArchived ? 'Archived' : 'Active',
            style: TextStyle(
                fontSize: 11, fontWeight: FontWeight.w600, color: s.isArchived ? Colors.grey.shade600 : _kGreen)),
      );

  Widget _actions(SubProject s) {
    Widget btn(IconData icon, String tip, VoidCallback onTap, [Color? color]) => IconButton(
          tooltip: tip,
          icon: Icon(icon, size: 17, color: color ?? const Color(0xFF555555)),
          visualDensity: VisualDensity.compact,
          padding: EdgeInsets.zero,
          constraints: const BoxConstraints.tightFor(width: 36, height: 36),
          onPressed: onTap,
        );
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        btn(Icons.edit_outlined, 'Edit', () => _edit(s)),
        btn(s.isArchived ? Icons.unarchive_outlined : Icons.archive_outlined, s.isArchived ? 'Unarchive' : 'Archive',
            () => _run(() => SubProjectApi.update(s.id, {'status': s.isArchived ? 'active' : 'archived'}))),
        btn(Icons.delete_outline, 'Delete', () => _delete(s), _kError),
      ],
    );
  }
}

// ─── Create / edit dialog ────────────────────────────────────────────────────

class _SubProjectDialog extends StatefulWidget {
  final SubProject? existing;
  final List<Project> projects;
  final Project? project;

  const _SubProjectDialog({this.existing, required this.projects, this.project});

  @override
  State<_SubProjectDialog> createState() => _SubProjectDialogState();
}

class _SubProjectDialogState extends State<_SubProjectDialog> {
  late final _name = TextEditingController(text: widget.existing?.name ?? '');
  late final _code = TextEditingController(text: widget.existing?.code ?? '');
  late Project? _project = widget.project;
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    _name.dispose();
    _code.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final name = _name.text.trim();
    final code = _code.text.trim().isEmpty ? null : _code.text.trim();
    final existing = widget.existing;
    if (existing == null && _project == null) return setState(() => _error = 'Select a project.');
    if (name.isEmpty) return setState(() => _error = 'Sub-project name is required.');
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      if (existing == null) {
        await SubProjectApi.create(_project!.id, name, code);
      } else {
        await SubProjectApi.update(existing.id, {'name': name, 'code': code});
      }
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      if (mounted) {
        setState(() {
          _saving = false;
          _error = _msg(e);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final existing = widget.existing;
    return AlertDialog(
      title: Text(existing == null ? 'New Sub-project' : 'Edit Sub-project'),
      content: SizedBox(
        width: 400,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Text(_error!, style: const TextStyle(color: _kError, fontSize: 13)),
              ),
            if (existing == null)
              ProjectPicker(
                  projects: widget.projects, selected: _project, onChanged: (p) => setState(() => _project = p))
            else
              Text('Project: ${existing.projectName}', style: const TextStyle(fontSize: 13)),
            const SizedBox(height: 16),
            TextField(
              controller: _name,
              decoration: const InputDecoration(
                  labelText: 'Sub-project name *',
                  hintText: 'e.g. Hostel Block',
                  border: OutlineInputBorder(),
                  isDense: true),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _code,
              onSubmitted: (_) => _save(),
              decoration: const InputDecoration(
                  labelText: 'Sub-project code',
                  helperText: 'As in the ERP. Unique across the company.',
                  border: OutlineInputBorder(),
                  isDense: true),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: _saving ? null : () => Navigator.pop(context), child: const Text('Cancel')),
        ElevatedButton(
          style: ElevatedButton.styleFrom(backgroundColor: _kBrand, foregroundColor: Colors.white),
          onPressed: _saving ? null : _save,
          child: Text(existing == null ? 'Create' : 'Save'),
        ),
      ],
    );
  }
}
