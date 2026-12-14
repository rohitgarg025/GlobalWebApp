import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/project_api.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kError = Color(0xFFD32F2F);

/// Who may open a project, and with which role. Project admins manage editors and viewers;
/// owners (and global admins) also manage admins and owners. The server enforces the same rules.
class ProjectMembersDialog extends StatefulWidget {
  final Project project;

  const ProjectMembersDialog({super.key, required this.project});

  @override
  State<ProjectMembersDialog> createState() => _ProjectMembersDialogState();
}

class _ProjectMembersDialogState extends State<ProjectMembersDialog> {
  final _email = TextEditingController();
  List<ProjectMember> _members = [];
  String _newRole = 'viewer';
  bool _loading = true;
  bool _busy = false;
  String? _error;

  bool get _isOwner => AuthService.instance.isAdmin || widget.project.myRole == 'owner';

  /// Roles this user may give or take away.
  List<String> get _grantable => _isOwner ? projectRoles : const ['viewer', 'editor'];

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _email.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final m = await ProjectApi.listMembers(widget.project.id);
      if (mounted) setState(() => _members = m);
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  String _msg(Object e) => e.toString().replaceFirst('Exception: ', '');

  Future<void> _run(Future<void> Function() action) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await action();
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _add() async {
    final email = _email.text.trim();
    if (email.isEmpty) return;
    await _run(() async {
      await ProjectApi.addMember(widget.project.id, email, _newRole);
      _email.clear();
    });
  }

  Future<void> _remove(ProjectMember m) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Remove member?'),
        content: Text('${m.name ?? m.email} will lose access to ${widget.project.name}.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: _kError),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove', style: TextStyle(color: Colors.white)),
          ),
        ],
      ),
    );
    if (ok == true) await _run(() => ProjectApi.removeMember(widget.project.id, m.userId));
  }

  @override
  Widget build(BuildContext context) {
    final me = AuthService.instance.user?.id;
    return Dialog(
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 620, maxHeight: 640),
        child: Padding(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Text('Members — ${widget.project.name}',
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
              const SizedBox(height: 4),
              const Text('Members see this project in every module their role allows.',
                  style: TextStyle(fontSize: 12, color: Colors.grey)),
              const SizedBox(height: 16),
              _addRow(),
              if (_error != null) ...[
                const SizedBox(height: 8),
                Text(_error!, style: const TextStyle(color: _kError, fontSize: 13)),
              ],
              const SizedBox(height: 12),
              const Divider(height: 1),
              Flexible(
                child: _loading
                    ? const Padding(
                        padding: EdgeInsets.all(24),
                        child: Center(child: CircularProgressIndicator(color: _kBrand)),
                      )
                    : _members.isEmpty
                        ? const Padding(
                            padding: EdgeInsets.all(24),
                            child: Text('No members yet.',
                                textAlign: TextAlign.center, style: TextStyle(color: Colors.grey)),
                          )
                        : ListView(
                            shrinkWrap: true,
                            children: _members.map((m) => _row(m, isMe: m.userId == me)).toList(),
                          ),
              ),
              const SizedBox(height: 12),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton(onPressed: () => Navigator.pop(context), child: const Text('Close')),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _addRow() {
    return Row(
      children: [
        Expanded(
          child: TextField(
            controller: _email,
            enabled: !_busy,
            onSubmitted: (_) => _add(),
            decoration: const InputDecoration(
              labelText: 'Email',
              helperText: 'They must have signed in to the app once.',
              isDense: true,
              border: OutlineInputBorder(),
            ),
          ),
        ),
        const SizedBox(width: 8),
        _roleMenu(_newRole, _grantable, _busy ? null : (r) => setState(() => _newRole = r)),
        const SizedBox(width: 8),
        ElevatedButton.icon(
          style: ElevatedButton.styleFrom(backgroundColor: _kBrand, foregroundColor: Colors.white),
          onPressed: _busy ? null : _add,
          icon: const Icon(Icons.person_add_alt, size: 18),
          label: const Text('Add'),
        ),
      ],
    );
  }

  Widget _row(ProjectMember m, {required bool isMe}) {
    // a member whose current role this user can't manage is shown read-only
    final editable = !isMe && _grantable.contains(m.role);
    return ListTile(
      contentPadding: EdgeInsets.zero,
      leading: CircleAvatar(
        backgroundColor: _kBrand.withValues(alpha: 0.1),
        backgroundImage: m.picture != null ? NetworkImage(m.picture!) : null,
        child: m.picture == null
            ? Text((m.name ?? m.email).substring(0, 1).toUpperCase(),
                style: const TextStyle(color: _kBrand))
            : null,
      ),
      title: Text(m.name ?? m.email, overflow: TextOverflow.ellipsis),
      subtitle: Text('${m.email}${isMe ? ' (you)' : ''}', overflow: TextOverflow.ellipsis),
      trailing: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          editable
              ? _roleMenu(
                  m.role,
                  _grantable,
                  _busy
                      ? null
                      : (r) {
                          if (r != m.role) {
                            _run(() async {
                              await ProjectApi.updateMember(widget.project.id, m.userId, r);
                            });
                          }
                        },
                )
              : Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 12),
                  child: Text(_label(m.role), style: const TextStyle(fontWeight: FontWeight.w600)),
                ),
          IconButton(
            tooltip: editable ? 'Remove' : null,
            icon: const Icon(Icons.person_remove_outlined, size: 20),
            color: _kError,
            onPressed: editable && !_busy ? () => _remove(m) : null,
          ),
        ],
      ),
    );
  }

  static String _label(String role) => role[0].toUpperCase() + role.substring(1);

  Widget _roleMenu(String value, List<String> roles, ValueChanged<String>? onChanged) {
    return DropdownButton<String>(
      value: value,
      underline: const SizedBox.shrink(),
      onChanged: onChanged == null ? null : (r) => r == null ? null : onChanged(r),
      items: roles
          .map((r) => DropdownMenuItem(
                value: r,
                child: Tooltip(message: projectRoleHelp[r] ?? '', child: Text(_label(r))),
              ))
          .toList(),
    );
  }
}
