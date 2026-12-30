import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/project_api.dart';
import '../../services/sub_project_api.dart';
import '../../widgets/project_picker.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kError = Color(0xFFD32F2F);

const _actionLabel = {
  'create': 'Add',
  'update': 'Update',
  'archive': 'Archive',
  'unchanged': 'No change',
  'skip': 'Left out',
  'conflict': 'Problem',
};
const _actionColor = {
  'create': Color(0xFF2E7D32),
  'update': _kBrand,
  'archive': Color(0xFF8A5A00),
  'conflict': _kError,
};

/// Uploads the ERP's Sub Project Master, shows what it would change, then imports it.
/// Pops the [SubProjectImport] once it is saved.
class SubProjectImportDialog extends StatefulWidget {
  /// App projects a project of the file can be linked to.
  final List<Project> projects;

  const SubProjectImportDialog({super.key, required this.projects});

  @override
  State<SubProjectImportDialog> createState() => _SubProjectImportDialogState();
}

class _SubProjectImportDialogState extends State<SubProjectImportDialog> {
  PlatformFile? _file;
  final Map<String, Object> _mapping = {};
  SubProjectImport? _plan;
  bool _busy = false;
  String? _error;

  Future<void> _pick() async {
    final res = await FilePicker.platform
        .pickFiles(type: FileType.custom, allowedExtensions: const ['xlsx'], withData: true);
    final f = res?.files.single;
    if (f == null) return;
    _file = f;
    _mapping.clear();
    _plan = null;
    await _send();
  }

  Future<void> _send({bool commit = false}) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final r = await SubProjectApi.import(_file!, _mapping, commit: commit);
      if (!mounted) return;
      if (commit) return Navigator.pop(context, r);
      setState(() => _plan = r);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _choose(SubProjectImportProject p, String choice) async {
    Object value = choice;
    if (choice == 'link') {
      final picked = await showDialog<Project>(
          context: context, builder: (_) => ProjectSearchDialog(projects: widget.projects));
      if (picked == null) return;
      value = picked.id;
    }
    _mapping[p.name] = value;
    await _send();
  }

  @override
  Widget build(BuildContext context) {
    final plan = _plan;
    return Dialog(
      insetPadding: const EdgeInsets.all(16),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 760, maxHeight: 720),
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text('Import sub-projects from the ERP',
                  style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
              const SizedBox(height: 4),
              const Text('Upload the Sub Project Master Excel. Nothing is saved until you press Import.',
                  style: TextStyle(fontSize: 12, color: Colors.grey)),
              const SizedBox(height: 16),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: _busy ? null : _pick,
                  icon: const Icon(Icons.upload_file, size: 18),
                  label: Text(_file?.name ?? 'Choose Excel file', overflow: TextOverflow.ellipsis),
                ),
              ),
              if (_busy) const Padding(padding: EdgeInsets.only(top: 12), child: LinearProgressIndicator()),
              if (_error != null) ...[
                const SizedBox(height: 12),
                Text(_error!, style: const TextStyle(color: _kError, fontSize: 13)),
              ],
              if (plan != null) ...[
                const SizedBox(height: 12),
                Text(_summary(plan), style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                const SizedBox(height: 8),
                const Divider(height: 1),
                Flexible(
                  child: ListView.builder(
                    itemCount: plan.projects.length,
                    itemBuilder: (_, i) => _projectCard(plan.projects[i]),
                  ),
                ),
                const Divider(height: 1),
              ],
              const SizedBox(height: 12),
              Row(
                mainAxisAlignment: MainAxisAlignment.end,
                children: [
                  TextButton(onPressed: _busy ? null : () => Navigator.pop(context), child: const Text('Cancel')),
                  const SizedBox(width: 8),
                  ElevatedButton(
                    style: ElevatedButton.styleFrom(backgroundColor: _kBrand, foregroundColor: Colors.white),
                    onPressed: _busy || _error != null || plan == null || !plan.hasChanges
                        ? null
                        : () => _send(commit: true),
                    child: const Text('Import'),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  String _summary(SubProjectImport p) => [
        if (p.newProjects > 0) '${p.newProjects} new project${p.newProjects == 1 ? '' : 's'}',
        '${p.count('create')} sub-projects to add',
        for (final (action, text) in const [
          ('update', 'to update'),
          ('archive', 'to archive'),
          ('unchanged', 'unchanged'),
          ('skip', 'left out'),
          ('conflict', 'with a problem (not imported)'),
        ])
          if (p.count(action) > 0) '${p.count(action)} $text',
      ].join(' · ');

  Widget _projectCard(SubProjectImportProject p) {
    final matched = p.matchedBy == 'name' || p.matchedBy == 'code';
    final linked = p.projectName != null && p.projectName != p.name;
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 10),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Wrap(
            spacing: 12,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(p.name, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700)),
              if (matched)
                Text(linked ? 'In the app as ${p.projectName}' : 'Already in the app',
                    style: TextStyle(fontSize: 12, color: Colors.grey.shade600))
              else
                DropdownButton<String>(
                  value: p.choice ?? 'linked',
                  isDense: true,
                  underline: const SizedBox.shrink(),
                  style: const TextStyle(fontSize: 12, color: _kBrand),
                  onChanged: _busy ? null : (c) => c == null || c == 'linked' ? null : _choose(p, c),
                  items: [
                    if (p.choice == null)
                      DropdownMenuItem(value: 'linked', child: Text('Link to ${p.projectName}')),
                    const DropdownMenuItem(value: 'new', child: Text('Create this project')),
                    const DropdownMenuItem(value: 'link', child: Text('Link to an existing project…')),
                    const DropdownMenuItem(value: 'skip', child: Text('Leave out')),
                  ],
                ),
            ],
          ),
          for (final r in p.rows)
            Padding(
              padding: const EdgeInsets.only(left: 12, top: 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  SizedBox(
                    width: 72,
                    child: Text(_actionLabel[r.action] ?? r.action,
                        style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: _actionColor[r.action] ?? Colors.grey.shade600)),
                  ),
                  Expanded(
                    child: Text.rich(
                      TextSpan(text: r.name, children: [
                        if (r.code != null) TextSpan(text: '  ${r.code}', style: TextStyle(color: Colors.grey.shade600)),
                        if (r.note != null)
                          TextSpan(
                              text: '  ${r.note}',
                              style: TextStyle(color: r.action == 'conflict' ? _kError : Colors.grey.shade600)),
                      ]),
                      style: const TextStyle(fontSize: 12),
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
