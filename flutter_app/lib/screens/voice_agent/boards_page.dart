import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/voice_agent_api.dart';
import 'voice_common.dart';

const _kRed = Color(0xFFB42318);

String _msg(Object e) => e.toString().replaceFirst('Exception: ', '');

void _toast(BuildContext context, String m) => ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));

/// All boards: the ones you're on, and listed ones you can ask to join. Tap one you're on to open
/// it; on a listed board you're not on, you see its name and who runs it, and can request access.
class BoardsPage extends StatefulWidget {
  final List<Board> boards;
  final List<TeamMember> team;
  final bool loading;
  final bool canCreate; // managers and above
  final ValueChanged<Board> onOpen;
  final VoidCallback onChanged; // reload the boards
  final ValueChanged<Board> onCreated;

  const BoardsPage({
    super.key,
    required this.boards,
    required this.team,
    required this.loading,
    this.canCreate = false,
    required this.onOpen,
    required this.onChanged,
    required this.onCreated,
  });

  @override
  State<BoardsPage> createState() => _BoardsPageState();
}

class _BoardsPageState extends State<BoardsPage> {
  String _filter = 'all'; // all | mine | team | project
  final _search = TextEditingController();

  @override
  void dispose() {
    _search.dispose();
    super.dispose();
  }

  List<Board> get _shown {
    final q = _search.text.trim().toLowerCase();
    return [
      for (final b in widget.boards)
        if ((_filter == 'all' ||
                (_filter == 'mine' && b.isMember) ||
                (_filter == 'team' && !b.isProject) ||
                (_filter == 'project' && b.isProject)) &&
            (q.isEmpty || b.name.toLowerCase().contains(q) || (b.description ?? '').toLowerCase().contains(q)))
          b,
    ];
  }

  Future<void> _create() async {
    final b = await showCreateBoard(context, team: widget.team);
    if (b != null) widget.onCreated(b);
  }

  Future<void> _request(Board b) async {
    final note = await showDialog<String>(context: context, builder: (_) => _RequestDialog(board: b));
    if (note == null || !mounted) return;
    try {
      await VoiceAgentApi.requestAccess(b.id, note: note.isEmpty ? null : note);
      final who = b.managers.isEmpty ? 'The manager' : b.managers.first;
      if (mounted) _toast(context, 'Request sent. $who will see it.');
      widget.onChanged();
    } catch (e) {
      if (mounted) _toast(context, _msg(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final phone = c.maxWidth < 640;
      final pad = phone ? 16.0 : 28.0;
      final shown = _shown;
      return Container(
        color: Colors.white,
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Padding(
            padding: EdgeInsets.fromLTRB(pad, 18, pad, 6),
            child: Row(children: [
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('Boards', style: TextStyle(fontSize: phone ? 22 : 26, fontWeight: FontWeight.w700, color: kInk)),
                  const SizedBox(height: 3),
                  Text('A board per team or project. Only its members see its tasks.',
                      style: TextStyle(fontSize: 13, color: Colors.grey.shade600)),
                ]),
              ),
              if (widget.canCreate)
                SizedBox(
                height: 44,
                child: FilledButton.icon(
                  onPressed: _create,
                  style: FilledButton.styleFrom(
                    backgroundColor: kBrand,
                    textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
                  ),
                  icon: const Icon(Icons.add_rounded),
                  label: Text(phone ? 'New' : 'New board'),
                ),
              ),
            ]),
          ),
          Padding(
            padding: EdgeInsets.fromLTRB(pad, 10, pad, 6),
            child: Wrap(spacing: 8, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
              SizedBox(
                width: phone ? double.infinity : 260,
                height: 42,
                child: TextField(
                  controller: _search,
                  onChanged: (_) => setState(() {}),
                  style: const TextStyle(fontSize: 15),
                  textAlignVertical: TextAlignVertical.center,
                  decoration: InputDecoration(
                    hintText: 'Search boards',
                    prefixIcon: const Icon(Icons.search, size: 20),
                    isDense: true,
                    contentPadding: EdgeInsets.zero,
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
                  ),
                ),
              ),
              for (final (id, label) in const [('all', 'All'), ('mine', 'My boards'), ('team', 'Teams'), ('project', 'Projects')])
                ChoiceChip(
                  label: Text(label),
                  selected: _filter == id,
                  onSelected: (_) => setState(() => _filter = id),
                  showCheckmark: false,
                  labelStyle: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: _filter == id ? kBrand : kInk),
                  selectedColor: kBrand.withValues(alpha: 0.1),
                  backgroundColor: Colors.white,
                  side: BorderSide(color: _filter == id ? kBrand.withValues(alpha: 0.5) : Colors.grey.shade300),
                ),
            ]),
          ),
          Expanded(
            child: widget.loading
                ? const Center(child: CircularProgressIndicator())
                : widget.boards.isEmpty
                    ? _NoBoards(onCreate: widget.canCreate ? _create : null)
                    : shown.isEmpty
                        ? Center(child: Text('No boards match.', style: TextStyle(fontSize: 15, color: Colors.grey.shade600)))
                        : RefreshIndicator(
                            onRefresh: () async => widget.onChanged(),
                            child: GridView.builder(
                              physics: const AlwaysScrollableScrollPhysics(),
                              padding: EdgeInsets.fromLTRB(pad, 10, pad, 32),
                              gridDelegate: const SliverGridDelegateWithMaxCrossAxisExtent(
                                maxCrossAxisExtent: 420,
                                mainAxisExtent: 196,
                                crossAxisSpacing: 14,
                                mainAxisSpacing: 14,
                              ),
                              itemCount: shown.length,
                              itemBuilder: (_, i) {
                                final b = shown.elementAt(i);
                                return _BoardCard(board: b, onOpen: () => widget.onOpen(b), onRequest: () => _request(b));
                              },
                            ),
                          ),
          ),
        ]),
      );
    });
  }
}

class _BoardCard extends StatelessWidget {
  final Board board;
  final VoidCallback onOpen;
  final VoidCallback onRequest;
  const _BoardCard({required this.board, required this.onOpen, required this.onRequest});

  @override
  Widget build(BuildContext context) {
    final b = board;
    final names = b.memberNames.take(5).toList();
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        borderRadius: BorderRadius.circular(12),
        onTap: b.isMember ? onOpen : null,
        child: Container(
          padding: const EdgeInsets.all(16),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: Colors.grey.shade300),
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              BoardIcon(project: b.isProject, size: 40),
              const SizedBox(width: 12),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(b.name,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 16.5, fontWeight: FontWeight.w700, color: kInk)),
                  const SizedBox(height: 2),
                  Row(children: [
                    Icon(b.isListed ? Icons.public_rounded : Icons.lock_outline_rounded, size: 14, color: Colors.grey.shade600),
                    const SizedBox(width: 4),
                    Flexible(
                      child: Text(
                        [b.isProject ? 'Project' : 'Team', if (b.projectName != null) b.projectName!, b.isListed ? 'Listed' : 'Hidden']
                            .join(' · '),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 12.5, color: Colors.grey.shade600),
                      ),
                    ),
                  ]),
                ]),
              ),
              if (b.isManager)
                const Pill('Manager', fg: kBrand, bg: Color(0x1A0066CC))
              else if (b.isMember)
                Pill('Member', fg: Colors.grey.shade800, bg: Colors.grey.shade100),
            ]),
            const SizedBox(height: 10),
            Text(
              b.description ?? (b.isMember ? 'No description.' : 'Run by ${b.managers.isEmpty ? "its manager" : b.managers.join(", ")}.'),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 13.5, height: 1.4, color: Colors.grey.shade700),
            ),
            const Spacer(),
            Row(children: [
              SizedBox(
                width: names.isEmpty ? 0 : 20.0 * names.length + 8,
                height: 28,
                child: Stack(children: [
                  for (var i = 0; i < names.length; i++)
                    Positioned(
                      left: 20.0 * i,
                      child: Container(
                        decoration: BoxDecoration(shape: BoxShape.circle, border: Border.all(color: Colors.white, width: 2)),
                        child: Avatar(names.elementAt(i), size: 26),
                      ),
                    ),
                ]),
              ),
              Text('${b.memberCount} ${b.memberCount == 1 ? 'member' : 'members'}',
                  style: TextStyle(fontSize: 13, color: Colors.grey.shade700)),
              const Spacer(),
              if (b.isMember) ...[
                if (b.isManager && b.pendingRequests > 0) ...[
                  Pill('${b.pendingRequests} to approve', fg: _kRed, bg: const Color(0xFFFDE2E2), icon: Icons.person_add_alt_1),
                  const SizedBox(width: 6),
                ],
                if (b.overdue > 0) ...[
                  Pill('${b.overdue} overdue', fg: _kRed, bg: const Color(0xFFFDE2E2)),
                  const SizedBox(width: 6),
                ],
                Text('${b.open} open', style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: kInk)),
              ] else if (b.requested)
                Pill('Requested', fg: Colors.grey.shade800, bg: Colors.grey.shade200, icon: Icons.schedule_rounded)
              else
                SizedBox(
                  height: 36,
                  child: OutlinedButton.icon(
                    onPressed: onRequest,
                    icon: const Icon(Icons.lock_open_rounded, size: 16),
                    label: const Text('Request access'),
                  ),
                ),
            ]),
          ]),
        ),
      ),
    );
  }
}

class _NoBoards extends StatelessWidget {
  final VoidCallback? onCreate; // null: only managers create boards
  const _NoBoards({required this.onCreate});

  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 440),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              Icon(Icons.view_kanban_outlined, size: 56, color: Colors.grey.shade400),
              const SizedBox(height: 14),
              const Text('No boards yet',
                  textAlign: TextAlign.center, style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: kInk)),
              const SizedBox(height: 8),
              Text(
                  onCreate == null
                      ? 'Boards are made by managers. When your manager adds you to one, it shows up here.'
                      : 'Make one for a team (Sales, Marketing, Site A) or a project, and add the people on it.',
                  textAlign: TextAlign.center, style: TextStyle(fontSize: 15, height: 1.45, color: Colors.grey.shade700)),
              const SizedBox(height: 22),
              if (onCreate != null)
                SizedBox(
                height: 50,
                child: FilledButton.icon(
                  onPressed: onCreate,
                  style: FilledButton.styleFrom(backgroundColor: kBrand),
                  icon: const Icon(Icons.add_rounded),
                  label: const Text('Create a board', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                ),
              ),
            ]),
          ),
        ),
      );
}

class _RequestDialog extends StatefulWidget {
  final Board board;
  const _RequestDialog({required this.board});

  @override
  State<_RequestDialog> createState() => _RequestDialogState();
}

class _RequestDialogState extends State<_RequestDialog> {
  final _note = TextEditingController();

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final b = widget.board;
    final who = b.managers.isEmpty ? "The board's manager" : b.managers.join(', ');
    return AlertDialog(
      title: Text('Ask to join ${b.name}'),
      content: SizedBox(
        width: 420,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text('$who will get your request. '
              'Once approved, you\'ll see the board\'s tasks.',
              style: TextStyle(fontSize: 14, height: 1.4, color: Colors.grey.shade700)),
          const SizedBox(height: 14),
          TextField(
            controller: _note,
            maxLines: 3,
            decoration: const InputDecoration(
              labelText: 'Note (optional)',
              hintText: 'e.g. I\'m handling the vendor side of this project',
              border: OutlineInputBorder(),
            ),
          ),
        ]),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(context, _note.text.trim()), child: const Text('Send request')),
      ],
    );
  }
}

// ─── New board ────────────────────────────────────────────────────────────────

/// Name, team or project (linked to a Global OS project), hidden or listed, and the first members.
Future<Board?> showCreateBoard(BuildContext context, {required List<TeamMember> team}) =>
    showDialog<Board>(context: context, barrierDismissible: false, builder: (_) => _CreateBoardDialog(team: team));

class _CreateBoardDialog extends StatefulWidget {
  final List<TeamMember> team;
  const _CreateBoardDialog({required this.team});

  @override
  State<_CreateBoardDialog> createState() => _CreateBoardDialogState();
}

class _CreateBoardDialogState extends State<_CreateBoardDialog> {
  final _name = TextEditingController();
  final _desc = TextEditingController();
  String _kind = 'team';
  String _visibility = 'hidden';
  int? _projectId;
  List<CompanyProject> _projects = const [];
  final List<TeamMember> _members = [];
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    VoiceAgentApi.projects().then((p) {
      if (mounted) setState(() => _projects = p);
    }).catchError((_) {});
  }

  @override
  void dispose() {
    _name.dispose();
    _desc.dispose();
    super.dispose();
  }

  Future<void> _addPeople() async {
    final me = AuthService.instance.user?.id;
    final picked = await pickPeople(context, [
      for (final m in widget.team)
        if (m.id != me && !_members.any((x) => x.id == m.id)) m,
    ]);
    if (picked.isNotEmpty) setState(() => _members.addAll(picked));
  }

  Future<void> _save() async {
    if (_name.text.trim().isEmpty) {
      setState(() => _error = 'Give the board a name.');
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final b = await VoiceAgentApi.createBoard({
        'name': _name.text.trim(),
        'kind': _kind,
        'description': _desc.text.trim(),
        'visibility': _visibility,
        'project_id': _kind == 'project' ? _projectId : null,
        'member_ids': [for (final m in _members) m.id],
      });
      if (mounted) Navigator.pop(context, b);
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < 600;
    Widget label(String t) => Padding(
          padding: const EdgeInsets.only(top: 16, bottom: 6),
          child: Text(t, style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, letterSpacing: 0.6, color: Colors.grey.shade600)),
        );
    Widget choice(String value, String group, String title, String sub, IconData icon, ValueChanged<String> on) {
      final sel = value == group;
      return Expanded(
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: () => on(value),
          child: Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(10),
              color: sel ? kBrand.withValues(alpha: 0.06) : null,
              border: Border.all(color: sel ? kBrand : Colors.grey.shade300, width: sel ? 2 : 1),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Icon(icon, size: 20, color: sel ? kBrand : Colors.grey.shade700),
                const SizedBox(width: 8),
                Flexible(child: Text(title, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kInk))),
              ]),
              const SizedBox(height: 4),
              Text(sub, style: TextStyle(fontSize: 12.5, height: 1.35, color: Colors.grey.shade700)),
            ]),
          ),
        ),
      );
    }

    return AlertDialog(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.white,
      insetPadding: EdgeInsets.symmetric(horizontal: narrow ? 10 : 40, vertical: 24),
      title: const Text('New board', style: TextStyle(fontWeight: FontWeight.w700)),
      content: SizedBox(
        width: 560,
        child: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
            label('NAME'),
            TextField(
              controller: _name,
              autofocus: true,
              style: const TextStyle(fontSize: 15),
              decoration: const InputDecoration(hintText: 'e.g. Sales, Marketing, Tower B site', border: OutlineInputBorder()),
            ),
            label('TYPE'),
            Row(children: [
              choice('team', _kind, 'Team', 'Ongoing work of a team or department', Icons.groups_rounded,
                  (v) => setState(() => _kind = v)),
              const SizedBox(width: 10),
              choice('project', _kind, 'Project', 'Work for one project, with its own people', Icons.apartment_rounded,
                  (v) => setState(() => _kind = v)),
            ]),
            if (_kind == 'project') ...[
              label('LINKED PROJECT (OPTIONAL)'),
              DropdownButtonFormField<int>(
                initialValue: _projectId ?? -1,
                isExpanded: true,
                decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true),
                items: [
                  const DropdownMenuItem(value: -1, child: Text('None')),
                  for (final p in _projects) DropdownMenuItem(value: p.id, child: Text(p.name, overflow: TextOverflow.ellipsis)),
                ],
                onChanged: (v) => setState(() => _projectId = v == null || v < 0 ? null : v),
              ),
            ],
            label('DESCRIPTION (OPTIONAL)'),
            TextField(
              controller: _desc,
              maxLines: 2,
              decoration: const InputDecoration(hintText: 'What this board is for', border: OutlineInputBorder()),
            ),
            label('WHO CAN FIND IT'),
            Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              choice('hidden', _visibility, 'Hidden', 'Only people you add know it exists', Icons.lock_outline_rounded,
                  (v) => setState(() => _visibility = v)),
              const SizedBox(width: 10),
              choice('listed', _visibility, 'Listed', 'Everyone sees its name and can ask to join. Tasks stay private.',
                  Icons.public_rounded, (v) => setState(() => _visibility = v)),
            ]),
            label('MEMBERS'),
            Wrap(spacing: 6, runSpacing: 6, children: [
              const Chip(avatar: Icon(Icons.star_rounded, size: 16), label: Text('You (manager)')),
              for (final m in _members)
                InputChip(
                  avatar: Avatar(m.name, size: 22),
                  label: Text(m.name),
                  onDeleted: () => setState(() => _members.remove(m)),
                ),
              ActionChip(avatar: const Icon(Icons.person_add_alt_1, size: 18), label: const Text('Add people'), onPressed: _addPeople),
            ]),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Text(_error!, style: const TextStyle(color: _kRed)),
            ],
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: _saving ? null : () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
          onPressed: _saving ? null : _save,
          style: FilledButton.styleFrom(backgroundColor: kBrand),
          child: _saving
              ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : const Text('Create board'),
        ),
      ],
    );
  }
}

/// Pick one or more people with a Global OS login. Returns those ticked.
Future<List<TeamMember>> pickPeople(BuildContext context, List<TeamMember> choices, {String title = 'Add people'}) async =>
    await showDialog<List<TeamMember>>(context: context, builder: (_) => _PeopleDialog(choices: choices, title: title)) ??
    const [];

class _PeopleDialog extends StatefulWidget {
  final List<TeamMember> choices;
  final String title;
  const _PeopleDialog({required this.choices, required this.title});

  @override
  State<_PeopleDialog> createState() => _PeopleDialogState();
}

class _PeopleDialogState extends State<_PeopleDialog> {
  final _q = TextEditingController();
  final Set<int> _picked = {};

  @override
  void dispose() {
    _q.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final q = _q.text.trim().toLowerCase();
    final list = [
      for (final m in widget.choices)
        if (q.isEmpty || m.name.toLowerCase().contains(q) || (m.email ?? '').toLowerCase().contains(q)) m,
    ];
    return AlertDialog(
      title: Text(widget.title),
      content: SizedBox(
        width: 420,
        height: 420,
        child: Column(children: [
          TextField(
            controller: _q,
            autofocus: true,
            onChanged: (_) => setState(() {}),
            decoration: const InputDecoration(
              hintText: 'Search people',
              prefixIcon: Icon(Icons.search),
              border: OutlineInputBorder(),
              isDense: true,
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: list.isEmpty
                ? Center(child: Text('Nobody to add.', style: TextStyle(color: Colors.grey.shade600)))
                : ListView(children: [
                    for (final m in list)
                      CheckboxListTile(
                        value: _picked.contains(m.id),
                        onChanged: (v) => setState(() => v == true ? _picked.add(m.id) : _picked.remove(m.id)),
                        secondary: Avatar(m.name, size: 32),
                        title: Text(m.name),
                        subtitle: m.email == null ? null : Text(m.email!, style: const TextStyle(fontSize: 12)),
                        controlAffinity: ListTileControlAffinity.trailing,
                      ),
                  ]),
          ),
        ]),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
          onPressed: _picked.isEmpty
              ? null
              : () => Navigator.pop(context, [for (final m in widget.choices) if (_picked.contains(m.id)) m]),
          child: Text(_picked.isEmpty ? 'Add' : 'Add ${_picked.length}'),
        ),
      ],
    );
  }
}

// ─── Members & settings ───────────────────────────────────────────────────────

/// Who is on the board, requests to join, and (for managers) the board's settings.
/// Returns 'left' or 'deleted' when the board is gone for this user, else whether anything changed.
Future<String?> showBoardMembers(BuildContext context, {required int boardId, required List<TeamMember> team}) {
  final phone = MediaQuery.sizeOf(context).width < 640;
  final sheet = _MembersSheet(boardId: boardId, team: team);
  if (phone) {
    return Navigator.of(context).push<String>(MaterialPageRoute(fullscreenDialog: true, builder: (_) => sheet));
  }
  return showDialog<String>(
    context: context,
    builder: (_) => Dialog(
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: SizedBox(width: 640, height: MediaQuery.sizeOf(context).height - 80, child: sheet),
    ),
  );
}

class _MembersSheet extends StatefulWidget {
  final int boardId;
  final List<TeamMember> team;
  const _MembersSheet({required this.boardId, required this.team});

  @override
  State<_MembersSheet> createState() => _MembersSheetState();
}

class _MembersSheetState extends State<_MembersSheet> {
  Board? _b;
  String? _error;
  bool _busy = false;
  bool _changed = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final b = await VoiceAgentApi.board(widget.boardId);
      if (mounted) setState(() => _b = b);
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    }
  }

  Future<void> _do(Future<Board> Function() call, [String? done]) async {
    setState(() => _busy = true);
    try {
      final b = await call();
      if (!mounted) return;
      setState(() {
        _b = b;
        _changed = true;
      });
      if (done != null) _toast(context, done);
    } catch (e) {
      if (mounted) _toast(context, _msg(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _close([String? result]) => Navigator.pop(context, result ?? (_changed ? 'changed' : null));

  Future<void> _add() async {
    final b = _b!;
    final on = {for (final m in b.members) m.userId};
    final picked = await pickPeople(context, [for (final m in widget.team) if (!on.contains(m.id)) m],
        title: 'Add people to ${b.name}');
    for (final m in picked) {
      await _do(() => VoiceAgentApi.addMember(b.id, m.id));
    }
    if (picked.isNotEmpty && mounted) {
      _toast(context, picked.length == 1 ? '${picked.first.name} added.' : '${picked.length} people added.');
    }
  }

  Future<void> _leave() async {
    final b = _b!;
    final ok = await _confirm('Leave ${b.name}?', 'You\'ll stop seeing its tasks, except ones assigned to you.', 'Leave');
    if (ok != true) return;
    try {
      await VoiceAgentApi.removeMember(b.id, AuthService.instance.user!.id);
      if (mounted) _close('left');
    } catch (e) {
      if (mounted) _toast(context, _msg(e));
    }
  }

  Future<void> _delete() async {
    final b = _b!;
    final ok = await _confirm('Delete ${b.name}?',
        'The board and its member list are deleted. Its tasks are kept as direct tasks of the people they\'re assigned to. This can\'t be undone.',
        'Delete board');
    if (ok != true) return;
    try {
      await VoiceAgentApi.deleteBoard(b.id);
      if (mounted) _close('deleted');
    } catch (e) {
      if (mounted) _toast(context, _msg(e));
    }
  }

  Future<bool?> _confirm(String title, String text, String action) => showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text(title),
          content: Text(text),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(
              style: FilledButton.styleFrom(backgroundColor: _kRed),
              onPressed: () => Navigator.pop(ctx, true),
              child: Text(action),
            ),
          ],
        ),
      );

  Future<void> _rename() async {
    final b = _b!;
    final name = TextEditingController(text: b.name);
    final desc = TextEditingController(text: b.description ?? '');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Edit board'),
        content: SizedBox(
          width: 420,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: name, decoration: const InputDecoration(labelText: 'Name', border: OutlineInputBorder())),
            const SizedBox(height: 12),
            TextField(
              controller: desc,
              maxLines: 3,
              decoration: const InputDecoration(labelText: 'Description', border: OutlineInputBorder()),
            ),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok == true) {
      await _do(() => VoiceAgentApi.updateBoard(b.id, {'name': name.text.trim(), 'description': desc.text.trim()}));
    }
  }

  @override
  Widget build(BuildContext context) {
    final b = _b;
    final me = AuthService.instance.user?.id;
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.white,
        foregroundColor: kInk,
        elevation: 0,
        automaticallyImplyLeading: false,
        title: Text(b == null ? 'Board' : b.name, style: const TextStyle(fontWeight: FontWeight.w700)),
        actions: [IconButton(tooltip: 'Close', icon: const Icon(Icons.close_rounded), onPressed: _close)],
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(1),
          child: _busy ? const LinearProgressIndicator(minHeight: 1) : Container(height: 1, color: Colors.grey.shade200),
        ),
      ),
      body: _error != null
          ? Center(child: Text(_error!, style: const TextStyle(color: _kRed)))
          : b == null
              ? const Center(child: CircularProgressIndicator())
              : ListView(padding: const EdgeInsets.fromLTRB(20, 16, 20, 32), children: [
                  if (b.isManager) ...[
                    _section('Requests to join${b.requests.isEmpty ? '' : ' (${b.requests.length})'}'),
                    if (b.requests.isEmpty)
                      _quiet(b.isListed
                          ? 'No one is waiting. People who find this board in the list can ask to join.'
                          : 'This board is hidden, so only people you add can see it.')
                    else
                      for (final r in b.requests)
                        Container(
                          margin: const EdgeInsets.only(bottom: 8),
                          padding: const EdgeInsets.all(12),
                          decoration: BoxDecoration(
                            color: const Color(0xFFFFF8EB),
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: const Color(0xFFF5D9A8)),
                          ),
                          child: Row(children: [
                            Avatar(r.name, size: 36),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                Text(r.name, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kInk)),
                                if (r.note != null)
                                  Text('“${r.note}”', style: TextStyle(fontSize: 13, color: Colors.grey.shade700)),
                                Text('Asked ${fmtWhen(r.createdAt)}', style: TextStyle(fontSize: 12, color: Colors.grey.shade600)),
                              ]),
                            ),
                            TextButton(
                              onPressed: _busy ? null : () => _do(() => VoiceAgentApi.decideRequest(b.id, r.id, false), 'Declined.'),
                              child: const Text('Decline'),
                            ),
                            const SizedBox(width: 4),
                            FilledButton(
                              onPressed: _busy
                                  ? null
                                  : () => _do(() => VoiceAgentApi.decideRequest(b.id, r.id, true), '${r.name} can now see the board.'),
                              child: const Text('Approve'),
                            ),
                          ]),
                        ),
                    const SizedBox(height: 12),
                  ],
                  Row(children: [
                    Expanded(child: _section('Members (${b.members.length})')),
                    if (b.isManager)
                      TextButton.icon(
                        onPressed: _busy ? null : _add,
                        icon: const Icon(Icons.person_add_alt_1),
                        label: const Text('Add people'),
                      ),
                  ]),
                  _quiet('Members see every task on this board. Managers can add people and change settings.'),
                  const SizedBox(height: 6),
                  for (final m in b.members)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: Avatar(m.name, size: 36),
                      title: Text(m.userId == me ? '${m.name} (you)' : m.name,
                          style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
                      subtitle: m.email == null ? null : Text(m.email!, style: const TextStyle(fontSize: 12.5)),
                      trailing: b.isManager
                          ? PopupMenuButton<String>(
                              enabled: !_busy,
                              tooltip: 'Change',
                              onSelected: (v) {
                                if (v == 'remove') {
                                  _do(() async {
                                    await VoiceAgentApi.removeMember(b.id, m.userId);
                                    return VoiceAgentApi.board(b.id);
                                  }, '${m.name} removed.');
                                } else {
                                  _do(() => VoiceAgentApi.setRole(b.id, m.userId, v));
                                }
                              },
                              itemBuilder: (_) => [
                                PopupMenuItem(value: 'manager', enabled: m.role != 'manager', child: const Text('Make manager')),
                                PopupMenuItem(value: 'member', enabled: m.role != 'member', child: const Text('Make member')),
                                if (m.userId != me) const PopupMenuItem(value: 'remove', child: Text('Remove from board')),
                              ],
                              child: _roleTag(m.role, menu: true),
                            )
                          : _roleTag(m.role),
                    ),
                  if (b.isManager) ...[
                    const SizedBox(height: 18),
                    _section('Settings'),
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.edit_outlined),
                      title: const Text('Name and description'),
                      subtitle: Text(b.description ?? b.name, maxLines: 1, overflow: TextOverflow.ellipsis),
                      onTap: _busy ? null : _rename,
                    ),
                    SwitchListTile(
                      contentPadding: EdgeInsets.zero,
                      secondary: Icon(b.isListed ? Icons.public_rounded : Icons.lock_outline_rounded),
                      title: const Text('Listed on the boards list'),
                      subtitle: Text(b.isListed
                          ? 'Everyone sees the name and can ask to join. Tasks stay private.'
                          : 'Hidden: only members know this board exists.'),
                      value: b.isListed,
                      onChanged: _busy
                          ? null
                          : (v) => _do(() => VoiceAgentApi.updateBoard(b.id, {'visibility': v ? 'listed' : 'hidden'})),
                    ),
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.delete_outline, color: _kRed),
                      title: const Text('Delete board', style: TextStyle(color: _kRed)),
                      subtitle: const Text('Its tasks stay with the people they\'re assigned to.'),
                      onTap: _busy ? null : _delete,
                    ),
                  ],
                  const SizedBox(height: 12),
                  if (b.myRole != null && !(b.isManager && b.managers.length <= 1))
                    OutlinedButton.icon(
                      onPressed: _busy ? null : _leave,
                      style: OutlinedButton.styleFrom(foregroundColor: _kRed),
                      icon: const Icon(Icons.logout_rounded),
                      label: const Text('Leave board'),
                    ),
                ]),
    );
  }

  Widget _section(String t) => Padding(
        padding: const EdgeInsets.only(bottom: 6),
        child: Text(t, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: kInk)),
      );

  Widget _quiet(String t) => Text(t, style: TextStyle(fontSize: 13.5, height: 1.4, color: Colors.grey.shade600));

  Widget _roleTag(String role, {bool menu = false}) => Container(
        padding: const EdgeInsets.fromLTRB(10, 5, 6, 5),
        decoration: BoxDecoration(
          color: role == 'manager' ? kBrand.withValues(alpha: 0.1) : Colors.grey.shade100,
          borderRadius: BorderRadius.circular(6),
        ),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Text(role == 'manager' ? 'Manager' : 'Member',
              style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: role == 'manager' ? kBrand : kInk)),
          if (menu) Icon(Icons.arrow_drop_down, size: 18, color: role == 'manager' ? kBrand : kInk) else const SizedBox(width: 4),
        ]),
      );
}
