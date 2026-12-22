import 'package:flutter/material.dart';

import '../../services/voice_agent_api.dart';
import 'voice_common.dart';

/// Pick who does a task: someone from the team, or any name typed in. Returns the name (or the
/// email, when two people share that name), '' to clear, or null if cancelled.
Future<String?> pickAssignee(BuildContext context, List<TeamMember> team, {String? current}) {
  return showModalBottomSheet<String>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    backgroundColor: Colors.white,
    builder: (ctx) => _AssigneeSheet(team: team, current: current),
  );
}

class _AssigneeSheet extends StatefulWidget {
  final List<TeamMember> team;
  final String? current;
  const _AssigneeSheet({required this.team, this.current});

  @override
  State<_AssigneeSheet> createState() => _AssigneeSheetState();
}

class _AssigneeSheetState extends State<_AssigneeSheet> {
  final _q = TextEditingController();

  @override
  void initState() {
    super.initState();
    _q.addListener(() => setState(() {}));
  }

  @override
  void dispose() {
    _q.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final q = _q.text.trim().toLowerCase();
    final hits = widget.team
        .where((m) => q.isEmpty || m.name.toLowerCase().contains(q) || (m.email ?? '').toLowerCase().contains(q))
        .toList();
    final exact = widget.team.any((m) => m.name.toLowerCase() == q || (m.email ?? '').toLowerCase() == q);
    // two people with one name (two Rahuls): pick them by email, so the right one gets the task
    final seen = <String, int>{};
    for (final m in widget.team) {
      seen[m.name.toLowerCase()] = (seen[m.name.toLowerCase()] ?? 0) + 1;
    }
    String pickOf(TeamMember m) => (seen[m.name.toLowerCase()] ?? 0) > 1 && m.email != null ? m.email! : m.name;
    return Padding(
      padding: EdgeInsets.only(bottom: MediaQuery.of(context).viewInsets.bottom),
      child: SizedBox(
        height: MediaQuery.of(context).size.height * 0.7,
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
            child: Text('Who should do it?', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: kInk)),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16),
            child: TextField(
              controller: _q,
              autofocus: true,
              textCapitalization: TextCapitalization.words,
              decoration: InputDecoration(
                hintText: 'Search the team, or type any name',
                prefixIcon: const Icon(Icons.search, size: 20),
                isDense: true,
                border: OutlineInputBorder(borderRadius: BorderRadius.circular(10)),
              ),
              onSubmitted: (v) {
                if (v.trim().isNotEmpty) Navigator.pop(context, v.trim());
              },
            ),
          ),
          const SizedBox(height: 8),
          Expanded(
            child: ListView(children: [
              if (q.isNotEmpty && !exact)
                ListTile(
                  leading: const Icon(Icons.person_add_alt, color: kBrand),
                  title: Text('Assign to “${_q.text.trim()}”'),
                  subtitle: const Text('Someone without a login, like a contractor'),
                  onTap: () => Navigator.pop(context, _q.text.trim()),
                ),
              for (final m in hits)
                ListTile(
                  leading: Avatar(m.name, size: 32),
                  title: Text(m.name),
                  subtitle: m.email == null ? null : Text(m.email!, style: const TextStyle(fontSize: 12.5)),
                  trailing: m.name == widget.current ? const Icon(Icons.check, color: kBrand) : null,
                  onTap: () => Navigator.pop(context, pickOf(m)),
                ),
              if (widget.current != null && widget.current != 'Unassigned')
                ListTile(
                  leading: Icon(Icons.person_off_outlined, color: Colors.grey.shade600),
                  title: const Text('Nobody yet'),
                  onTap: () => Navigator.pop(context, ''),
                ),
            ]),
          ),
        ]),
      ),
    );
  }
}

/// Pick a deadline with quick choices (Today, Tomorrow, Friday, …) or a calendar. Returns the
/// date, null if cancelled; [onClear] is offered when a date is already set.
Future<DateTime?> pickDeadline(BuildContext context, {DateTime? current, VoidCallback? onClear}) async {
  final today = DateUtils.dateOnly(DateTime.now());
  DateTime next(int weekday) {
    var d = today.add(const Duration(days: 1));
    while (d.weekday != weekday) {
      d = d.add(const Duration(days: 1));
    }
    return d;
  }

  final choices = <(String, DateTime)>[
    ('Today', today),
    ('Tomorrow', today.add(const Duration(days: 1))),
    ('This Friday', next(DateTime.friday)),
    ('Next Monday', next(DateTime.monday)),
    ('In a week', today.add(const Duration(days: 7))),
    ('End of month', DateTime(today.year, today.month + 1, 0)),
  ];
  final picked = await showModalBottomSheet<Object>(
    context: context,
    showDragHandle: true,
    backgroundColor: Colors.white,
    builder: (ctx) => SafeArea(
      child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        const Padding(
          padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
          child: Text('By when?', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: kInk)),
        ),
        for (final (label, d) in choices)
          ListTile(
            title: Text(label),
            trailing: Text(fmtDeadline(d), style: TextStyle(color: Colors.grey.shade600)),
            onTap: () => Navigator.pop(ctx, d),
          ),
        ListTile(
          leading: const Icon(Icons.calendar_month_outlined, color: kBrand),
          title: const Text('Pick a date…'),
          onTap: () => Navigator.pop(ctx, 'calendar'),
        ),
        if (current != null && onClear != null)
          ListTile(
            leading: Icon(Icons.event_busy_outlined, color: Colors.grey.shade600),
            title: const Text('No deadline'),
            onTap: () => Navigator.pop(ctx, 'clear'),
          ),
        const SizedBox(height: 8),
      ]),
    ),
  );
  if (picked is DateTime) return picked;
  if (picked == 'clear') {
    onClear?.call();
    return null;
  }
  if (picked == 'calendar' && context.mounted) {
    return showDatePicker(
      context: context,
      initialDate: current ?? today,
      firstDate: today.subtract(const Duration(days: 365)),
      lastDate: today.add(const Duration(days: 365 * 3)),
    );
  }
  return null;
}

/// Which board a task should be on: one of [boards] (the boards I'm on), or none (a direct task).
/// Returns the board's id, -1 for no board, or null if closed.
Future<int?> pickBoard(BuildContext context, List<Board> boards, {int? current}) {
  final mine = [for (final b in boards) if (b.isMember) b];
  return showModalBottomSheet<int>(
    context: context,
    showDragHandle: true,
    isScrollControlled: true,
    backgroundColor: Colors.white,
    builder: (ctx) => SafeArea(
      child: ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.of(ctx).size.height * 0.7),
        child: ListView(shrinkWrap: true, children: [
          const Padding(
            padding: EdgeInsets.fromLTRB(20, 0, 20, 8),
            child: Text('Move to board', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: kInk)),
          ),
          ListTile(
            leading: Container(
              width: 32,
              height: 32,
              decoration: BoxDecoration(color: Colors.grey.shade100, borderRadius: BorderRadius.circular(8)),
              child: Icon(Icons.person_outline, size: 19, color: Colors.grey.shade700),
            ),
            title: const Text('No board'),
            subtitle: const Text('A direct task: only the assignee and you see it'),
            trailing: current == null ? const Icon(Icons.check, color: kBrand) : null,
            onTap: () => Navigator.pop(ctx, -1),
          ),
          if (mine.isEmpty)
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 8, 20, 16),
              child: Text('You\'re not on any board yet.', style: TextStyle(color: Colors.grey.shade600)),
            ),
          for (final b in mine)
            ListTile(
              leading: BoardIcon(project: b.kind == 'project', size: 32),
              title: Text(b.name),
              subtitle: Text(b.kind == 'project' ? 'Project board' : 'Team board'),
              trailing: current == b.id ? const Icon(Icons.check, color: kBrand) : null,
              onTap: () => Navigator.pop(ctx, b.id),
            ),
          const SizedBox(height: 8),
        ]),
      ),
    ),
  );
}
