import 'dart:async';

import 'package:flutter/material.dart';

import '../../services/speech_dictation.dart';
import '../../services/voice_agent_api.dart';
import 'ticket_files.dart';
import 'ticket_pickers.dart';
import 'voice_common.dart';
import 'voice_composer.dart';

/// One ticket, laid out like Jira's: title, status, description, subtasks, linked work items and
/// activity on the left; assignee, deadline, priority, progress and the blocked flag on the right
/// (stacked on phones). Updates can be spoken or typed in the bar at the bottom.
class TicketDetailPage extends StatefulWidget {
  final int ticketId;
  final List<TeamMember> team;
  final bool inDialog; // shown over the board (big screens): a close button instead of back
  const TicketDetailPage({super.key, required this.ticketId, required this.team, this.inDialog = false});

  @override
  State<TicketDetailPage> createState() => _TicketDetailPageState();
}

class _TicketDetailPageState extends State<TicketDetailPage> {
  Ticket? _t;
  String? _error;
  bool _saving = false;
  final _scroll = ScrollController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  String _msg(Object e) => friendlyError(e);

  void _toast(String msg) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  Future<void> _load() async {
    try {
      final t = await VoiceAgentApi.ticket(widget.ticketId);
      if (mounted) setState(() => _t = t);
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    }
  }

  /// Runs a call that returns the fresh ticket, with the saving bar shown.
  Future<bool> _do(Future<Ticket> Function() call) async {
    setState(() => _saving = true);
    try {
      final t = await call();
      if (mounted) setState(() => _t = t);
      return true;
    } catch (e) {
      _toast(_msg(e));
      return false;
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<bool> _edit(Map<String, dynamic> changes) => _do(() => VoiceAgentApi.editTicket(widget.ticketId, changes));

  /// A spoken or typed update. Errors go back to the input bar, which shows them.
  Future<void> _post(String text, bool spoken) async {
    final t = await VoiceAgentApi.postUpdate(widget.ticketId, text, spoken: spoken);
    if (!mounted) return;
    setState(() => _t = t);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (_scroll.hasClients) {
        _scroll.animateTo(_scroll.position.maxScrollExtent, duration: const Duration(milliseconds: 250), curve: Curves.easeOut);
      }
    });
  }

  Future<void> _openOther(int id) async {
    await Navigator.of(context).push(MaterialPageRoute(builder: (_) => TicketDetailPage(ticketId: id, team: widget.team)));
    _load(); // a subtask's status shows here
  }

  Future<void> _delete() async {
    final t = _t;
    if (t == null) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Delete ${t.key}?'),
        content: Text(t.subtasks.isEmpty
            ? 'The ticket and its history will be deleted. This can\'t be undone.'
            : 'The ticket, its ${t.subtasks.length} subtask${t.subtasks.length == 1 ? '' : 's'} and their history will be deleted. This can\'t be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: const Color(0xFFB42318)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await VoiceAgentApi.deleteTicket(widget.ticketId);
      if (mounted) Navigator.pop(context, true);
    } catch (e) {
      _toast(_msg(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = _t;
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.white,
        foregroundColor: kInk,
        elevation: 0,
        titleSpacing: widget.inDialog ? 20 : 0,
        automaticallyImplyLeading: !widget.inDialog,
        title: t == null
            ? const Text('Ticket')
            : Row(mainAxisSize: MainAxisSize.min, children: [
                Padding(padding: const EdgeInsets.only(right: 10), child: BoardTag(t.boardName)),
                if (t.parent != null) ...[
                  InkWell(
                    onTap: () => _openOther(t.parent!.id),
                    child: Text(t.parent!.key, style: const TextStyle(fontSize: 14, color: kBrand, fontWeight: FontWeight.w600)),
                  ),
                  Text('  /  ', style: TextStyle(color: Colors.grey.shade500)),
                ],
                Icon(t.isSubtask ? Icons.subdirectory_arrow_right_rounded : Icons.bookmark_border_rounded,
                    size: 18, color: t.isSubtask ? kBrand : const Color(0xFF4C9A2A)),
                const SizedBox(width: 4),
                Text(t.key, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700)),
              ]),
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(1),
          child: _saving ? const LinearProgressIndicator(minHeight: 1) : Container(height: 1, color: Colors.grey.shade200),
        ),
        actions: [
          if (t != null && t.canDelete)
            PopupMenuButton<String>(
              tooltip: 'More',
              onSelected: (v) {
                if (v == 'delete') _delete();
              },
              itemBuilder: (_) => const [
                PopupMenuItem(
                  value: 'delete',
                  child: Row(children: [
                    Icon(Icons.delete_outline, size: 18, color: Color(0xFFB42318)),
                    SizedBox(width: 10),
                    Text('Delete ticket'),
                  ]),
                ),
              ],
            ),
          if (widget.inDialog) ...[
            IconButton(tooltip: 'Close', icon: const Icon(Icons.close_rounded), onPressed: () => Navigator.pop(context)),
            const SizedBox(width: 8),
          ],
        ],
      ),
      body: _error != null
          ? Center(child: Text(_error!, style: const TextStyle(color: Colors.redAccent)))
          : t == null
              ? const Center(child: CircularProgressIndicator())
              : LayoutBuilder(builder: (context, c) => _body(t, wide: c.maxWidth >= 900, pad: c.maxWidth < 600 ? 14 : 28)),
    );
  }

  Widget _body(Ticket t, {required bool wide, required double pad}) {
    final main = <Widget>[
      _TitleEditor(title: t.title, busy: _saving, onSave: (v) => _edit({'title': v})),
      const SizedBox(height: 12),
      Wrap(spacing: 10, runSpacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
        _StatusMenu(status: t.status, busy: _saving, onChange: (s) => _edit({'status': s})),
        if (t.isBlocked) const Pill('Blocked', fg: Color(0xFFB42318), bg: Color(0xFFFDE2E2), icon: Icons.block),
        if (t.overdue) const Pill('Overdue', fg: Color(0xFFB42318), bg: Color(0xFFFDE2E2), icon: Icons.warning_amber_rounded),
      ]),
      if (!wide) ...[const SizedBox(height: 18), _details(t)],
      const SizedBox(height: 22),
      _DescriptionEditor(text: t.details, busy: _saving, onSave: (v) => _edit({'details': v})),
      if (t.sourceQuote != null && t.sourceQuote!.isNotEmpty) ...[
        const SizedBox(height: 8),
        Text('From the voice update: “${t.sourceQuote}”',
            style: TextStyle(fontSize: 12, fontStyle: FontStyle.italic, color: Colors.grey.shade600)),
      ],
      const SizedBox(height: 26),
      TicketAttachments(
        ticket: t,
        busy: _saving,
        onAdd: (files) async {
          if (await _do(() => VoiceAgentApi.attachFiles(t.id, files))) {
            _toast(files.length == 1 ? 'File attached.' : '${files.length} files attached.');
          }
        },
        onRemove: (f) => _do(() => VoiceAgentApi.removeFile(t.id, f.id)),
        onError: _toast,
      ),
      if (!t.isSubtask) ...[
        const SizedBox(height: 26),
        _Subtasks(
          ticket: t,
          busy: _saving,
          team: widget.team,
          onOpen: _openOther,
          onToggle: (s) async {
            await VoiceAgentApi.editTicket(s.id, {'status': s.isDone ? 'todo' : 'done'}).catchError((Object e) {
              _toast(_msg(e));
              return s;
            });
            _load();
          },
          onAdd: (fields) => _do(() async {
            await VoiceAgentApi.createTicket({...fields, 'parent_id': t.id});
            return VoiceAgentApi.ticket(t.id);
          }),
        ),
      ],
      const SizedBox(height: 26),
      _Links(
        ticket: t,
        busy: _saving,
        onOpen: _openOther,
        onAdd: (ref, kind) => _do(() => VoiceAgentApi.addLink(t.id, ref, kind)),
        onRemove: (l) => _do(() => VoiceAgentApi.removeLink(t.id, l.id)),
      ),
      const SizedBox(height: 26),
      const _SectionTitle('Activity'),
      const SizedBox(height: 10),
      for (final u in t.updates) _Entry(u),
    ];

    return Column(children: [
      Expanded(
        child: SingleChildScrollView(
          controller: _scroll,
          padding: EdgeInsets.fromLTRB(pad, 18, pad, 18),
          child: Center(
            child: ConstrainedBox(
              constraints: BoxConstraints(maxWidth: wide ? 1180 : 760),
              child: wide
                  ? Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Expanded(child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: main)),
                      const SizedBox(width: 32),
                      SizedBox(width: 340, child: _details(t)),
                    ])
                  : Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: main),
            ),
          ),
        ),
      ),
      Container(
        decoration: BoxDecoration(color: kPageBg, border: Border(top: BorderSide(color: Colors.grey.shade200))),
        padding: EdgeInsets.fromLTRB(pad, 10, pad, 12),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 760),
            child: VoiceComposer(
              busy: _saving,
              hint: 'Add an update, e.g. “70% done, waiting on steel”',
              onSendText: (text) => _post(text, false),
              onSendVoice: (Dictation d) => _post(d.text, true),
            ),
          ),
        ),
      ),
    ]);
  }

  Widget _details(Ticket t) {
    return Container(
      decoration: BoxDecoration(borderRadius: BorderRadius.circular(10), border: Border.all(color: Colors.grey.shade300)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(14, 12, 14, 6),
          child: Text('Details', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: Colors.grey.shade800)),
        ),
        _FieldRow(
          label: 'Board',
          value: t.boardName ?? 'No board (direct task)',
          valueColor: t.boardName == null ? Colors.grey.shade600 : null,
          note: t.isSubtask ? 'Same as its parent task' : null,
          onTap: t.canMove ? () => _pickBoard(t) : null,
        ),
        _FieldRow(
          label: 'Assignee',
          value: t.assignee ?? 'Unassigned',
          leading: Avatar(t.assignee, size: 22),
          onTap: () async {
            final who = await pickAssignee(context, widget.team, current: t.assignee);
            if (who != null) await _edit({'assignee': who});
          },
        ),
        _FieldRow(
          label: 'Deadline',
          value: t.deadline == null ? 'None' : fmtDeadline(t.deadline!),
          valueColor: t.overdue ? const Color(0xFFB42318) : null,
          note: t.deadlineSaid == null ? null : '“${t.deadlineSaid}”',
          onTap: () async {
            final d = await pickDeadline(context, current: t.deadline, onClear: () => _edit({'deadline': null}));
            if (d != null) await _edit({'deadline': isoDate(d)});
          },
        ),
        _FieldRow(
          label: 'Priority',
          value: priorityStyle(t.priority)?.label ?? 'None',
          leading: priorityStyle(t.priority) == null
              ? null
              : Icon(priorityStyle(t.priority)!.icon, size: 18, color: priorityStyle(t.priority)!.color),
          onTap: () => _pickPriority(t),
        ),
        _FieldRow(label: 'Progress', value: t.progressPct == null ? 'None' : '${t.progressPct}%', onTap: () => _pickProgress(t)),
        _FieldRow(
          label: 'Blocked by',
          value: t.blockers ?? 'Not blocked',
          valueColor: t.blockers == null ? Colors.grey.shade600 : const Color(0xFFB42318),
          onTap: () => _editBlocker(t),
        ),
        _FieldRow(label: 'Reporter', value: t.reporter ?? '—', leading: Avatar(t.reporter, size: 22)),
        _FieldRow(label: 'Created', value: fmtWhen(t.createdAt)),
        _FieldRow(label: 'Updated', value: fmtWhen(t.updatedAt), last: true),
      ]),
    );
  }

  Future<void> _pickBoard(Ticket t) async {
    List<Board> boards;
    try {
      boards = await VoiceAgentApi.boards();
    } catch (e) {
      _toast(_msg(e));
      return;
    }
    if (!mounted) return;
    final id = await pickBoard(context, boards, current: t.boardId);
    if (id == null || id == (t.boardId ?? -1)) return;
    await _edit({'board_id': id == -1 ? null : id});
  }

  Future<void> _pickProgress(Ticket t) async {
    final v = await showModalBottomSheet<int>(
      context: context,
      showDragHandle: true,
      backgroundColor: Colors.white,
      builder: (ctx) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
          child: Wrap(spacing: 8, runSpacing: 8, alignment: WrapAlignment.center, children: [
            for (final p in [0, 10, 25, 50, 75, 90, 100])
              ChoiceChip(label: Text('$p%'), selected: t.progressPct == p, onSelected: (_) => Navigator.pop(ctx, p)),
          ]),
        ),
      ),
    );
    if (v != null) await _edit({'progress_pct': v, if (v == 100) 'status': 'done'});
  }

  Future<void> _pickPriority(Ticket t) async {
    final v = await showModalBottomSheet<String>(
      context: context,
      showDragHandle: true,
      backgroundColor: Colors.white,
      builder: (ctx) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          for (final id in const ['critical', 'high', 'medium', 'low', ''])
            ListTile(
              leading: Icon(priorityStyle(id)?.icon ?? Icons.remove, color: priorityStyle(id)?.color ?? Colors.grey),
              title: Text(priorityStyle(id)?.label ?? 'None'),
              trailing: (t.priority ?? '') == id ? const Icon(Icons.check, color: kBrand) : null,
              onTap: () => Navigator.pop(ctx, id),
            ),
        ]),
      ),
    );
    if (v != null) await _edit({'priority': v.isEmpty ? null : v});
  }

  Future<void> _editBlocker(Ticket t) async {
    final ctrl = TextEditingController(text: t.blockers ?? '');
    final v = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('What is blocking it?'),
        content: SizedBox(
          width: 420,
          child: TextField(
            controller: ctrl,
            autofocus: true,
            decoration: const InputDecoration(hintText: 'e.g. Waiting for revised drawings', border: OutlineInputBorder()),
          ),
        ),
        actions: [
          if (t.blockers != null) TextButton(onPressed: () => Navigator.pop(ctx, ''), child: const Text('Not blocked')),
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctrl.text.trim()), child: const Text('Save')),
        ],
      ),
    );
    if (v != null) await _edit({'blockers': v.isEmpty ? null : v});
  }
}

// ─── Title, status, description ───────────────────────────────────────────────

class _TitleEditor extends StatefulWidget {
  final String title;
  final bool busy;
  final Future<bool> Function(String) onSave;
  const _TitleEditor({required this.title, required this.busy, required this.onSave});

  @override
  State<_TitleEditor> createState() => _TitleEditorState();
}

class _TitleEditorState extends State<_TitleEditor> {
  bool _editing = false;
  late final _ctrl = TextEditingController(text: widget.title);

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    final v = _ctrl.text.trim();
    if (v.isEmpty || v == widget.title) {
      setState(() => _editing = false);
      return;
    }
    if (await widget.onSave(v) && mounted) setState(() => _editing = false);
  }

  @override
  Widget build(BuildContext context) {
    const style = TextStyle(fontSize: 22, fontWeight: FontWeight.w700, color: kInk, height: 1.3);
    if (!_editing) {
      return InkWell(
        borderRadius: BorderRadius.circular(6),
        onTap: () => setState(() {
          _ctrl.text = widget.title;
          _editing = true;
        }),
        child: Padding(padding: const EdgeInsets.symmetric(vertical: 4), child: Text(widget.title, style: style)),
      );
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
      TextField(
        controller: _ctrl,
        autofocus: true,
        maxLines: null,
        style: style,
        onSubmitted: (_) => _save(),
        decoration: const InputDecoration(isDense: true, border: OutlineInputBorder()),
      ),
      const SizedBox(height: 6),
      Row(mainAxisSize: MainAxisSize.min, children: [
        TextButton(onPressed: () => setState(() => _editing = false), child: const Text('Cancel')),
        FilledButton(onPressed: widget.busy ? null : _save, child: const Text('Save')),
      ]),
    ]);
  }
}

/// Jira's status button: "In progress ▾", coloured by the status.
class _StatusMenu extends StatelessWidget {
  final String status;
  final bool busy;
  final ValueChanged<String> onChange;
  const _StatusMenu({required this.status, required this.busy, required this.onChange});

  @override
  Widget build(BuildContext context) {
    final s = ticketStatusStyle(status);
    return PopupMenuButton<String>(
      enabled: !busy,
      tooltip: 'Change status',
      onSelected: (v) {
        if (v != status) onChange(v);
      },
      itemBuilder: (_) => [
        for (final id in kTicketStatuses)
          PopupMenuItem(
            value: id,
            child: Row(children: [
              Pill(ticketStatusStyle(id).label.toUpperCase(), fg: ticketStatusStyle(id).fg, bg: ticketStatusStyle(id).bg),
              const Spacer(),
              if (id == status) const Icon(Icons.check, size: 18, color: kBrand),
            ]),
          ),
      ],
      child: Container(
        padding: const EdgeInsets.fromLTRB(12, 7, 8, 7),
        decoration: BoxDecoration(color: s.bg, borderRadius: BorderRadius.circular(6)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Text(s.label, style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w700, color: s.fg)),
          const SizedBox(width: 2),
          Icon(Icons.keyboard_arrow_down_rounded, size: 20, color: s.fg),
        ]),
      ),
    );
  }
}

class _DescriptionEditor extends StatefulWidget {
  final String? text;
  final bool busy;
  final Future<bool> Function(String) onSave;
  const _DescriptionEditor({required this.text, required this.busy, required this.onSave});

  @override
  State<_DescriptionEditor> createState() => _DescriptionEditorState();
}

class _DescriptionEditorState extends State<_DescriptionEditor> {
  bool _editing = false;
  late final _ctrl = TextEditingController(text: widget.text ?? '');

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (await widget.onSave(_ctrl.text.trim()) && mounted) setState(() => _editing = false);
  }

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      const _SectionTitle('Description'),
      const SizedBox(height: 8),
      if (_editing) ...[
        TextField(
          controller: _ctrl,
          autofocus: true,
          minLines: 4,
          maxLines: 14,
          style: const TextStyle(fontSize: 14, height: 1.5),
          decoration: const InputDecoration(hintText: 'What needs doing, where, what to watch out for…', border: OutlineInputBorder()),
        ),
        const SizedBox(height: 8),
        Row(children: [
          FilledButton(onPressed: widget.busy ? null : _save, child: const Text('Save')),
          const SizedBox(width: 8),
          TextButton(onPressed: () => setState(() => _editing = false), child: const Text('Cancel')),
        ]),
      ] else
        InkWell(
          borderRadius: BorderRadius.circular(6),
          onTap: () => setState(() {
            _ctrl.text = widget.text ?? '';
            _editing = true;
          }),
          child: Container(
            width: double.infinity,
            padding: const EdgeInsets.all(10),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(6),
              border: Border.all(color: widget.text == null ? Colors.grey.shade300 : Colors.transparent),
            ),
            child: Text(
              widget.text ?? 'Add a description…',
              style: TextStyle(fontSize: 14, height: 1.5, color: widget.text == null ? Colors.grey.shade500 : kInk),
            ),
          ),
        ),
    ]);
  }
}

class _SectionTitle extends StatelessWidget {
  final String text;
  final Widget? trailing;
  const _SectionTitle(this.text, {this.trailing});

  @override
  Widget build(BuildContext context) => Row(children: [
        Text(text, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kInk)),
        const Spacer(),
        if (trailing != null) trailing!,
      ]);
}

// ─── Subtasks ─────────────────────────────────────────────────────────────────

class _Subtasks extends StatefulWidget {
  final Ticket ticket;
  final bool busy;
  final List<TeamMember> team;
  final ValueChanged<int> onOpen;
  final Future<void> Function(Ticket) onToggle;
  final Future<bool> Function(Map<String, dynamic> fields) onAdd;

  const _Subtasks({
    required this.ticket,
    required this.busy,
    required this.team,
    required this.onOpen,
    required this.onToggle,
    required this.onAdd,
  });

  @override
  State<_Subtasks> createState() => _SubtasksState();
}

class _SubtasksState extends State<_Subtasks> {
  bool _adding = false;
  final _ctrl = TextEditingController();
  String? _assignee;

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  Future<void> _add() async {
    final title = _ctrl.text.trim();
    if (title.isEmpty) return;
    final ok = await widget.onAdd({'title': title, if (_assignee != null && _assignee!.isNotEmpty) 'assignee': _assignee});
    if (ok && mounted) {
      setState(() {
        _ctrl.clear();
        _assignee = null;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final subs = widget.ticket.subtasks;
    final done = subs.where((s) => s.isDone).length;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _SectionTitle(
        'Subtasks',
        trailing: IconButton(
          tooltip: 'Add subtask',
          icon: const Icon(Icons.add, size: 20),
          onPressed: widget.busy ? null : () => setState(() => _adding = true),
        ),
      ),
      if (subs.isNotEmpty) ...[
        Row(children: [
          Expanded(
            child: ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: done / subs.length,
                minHeight: 6,
                backgroundColor: Colors.grey.shade200,
                color: const Color(0xFF1E7B34),
              ),
            ),
          ),
          const SizedBox(width: 10),
          Text('$done of ${subs.length} done', style: TextStyle(fontSize: 12, color: Colors.grey.shade700)),
        ]),
        const SizedBox(height: 8),
        Container(
          decoration: BoxDecoration(borderRadius: BorderRadius.circular(8), border: Border.all(color: Colors.grey.shade300)),
          child: Column(children: [
            for (var i = 0; i < subs.length; i++)
              _ItemRow(
                ticket: subs[i],
                last: i == subs.length - 1,
                leading: Checkbox(
                  value: subs[i].isDone,
                  visualDensity: VisualDensity.compact,
                  onChanged: widget.busy ? null : (_) => widget.onToggle(subs[i]),
                ),
                onTap: () => widget.onOpen(subs[i].id),
              ),
          ]),
        ),
      ] else if (!_adding)
        Padding(
          padding: const EdgeInsets.only(top: 2),
          child: Text('Break this into smaller steps with the + button.', style: TextStyle(fontSize: 13, color: Colors.grey.shade500)),
        ),
      if (_adding)
        Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Row(children: [
            Expanded(
              child: TextField(
                controller: _ctrl,
                autofocus: true,
                onSubmitted: (_) => _add(),
                decoration: const InputDecoration(isDense: true, hintText: 'What needs to be done?', border: OutlineInputBorder()),
              ),
            ),
            const SizedBox(width: 6),
            Tooltip(
              message: _assignee == null || _assignee!.isEmpty ? 'Assign' : _assignee!,
              child: IconButton(
                icon: _assignee == null || _assignee!.isEmpty ? const Icon(Icons.person_add_alt_outlined) : Avatar(_assignee, size: 26),
                onPressed: () async {
                  final who = await pickAssignee(context, widget.team, current: _assignee);
                  if (who != null) setState(() => _assignee = who);
                },
              ),
            ),
            FilledButton(onPressed: widget.busy ? null : _add, child: const Text('Add')),
            IconButton(tooltip: 'Done adding', icon: const Icon(Icons.close), onPressed: () => setState(() => _adding = false)),
          ]),
        ),
    ]);
  }
}

/// A subtask or linked work item: key, title, status, assignee.
class _ItemRow extends StatelessWidget {
  final Ticket ticket;
  final Widget? leading;
  final Widget? trailing;
  final bool last;
  final VoidCallback onTap;
  const _ItemRow({required this.ticket, this.leading, this.trailing, this.last = false, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final t = ticket;
    return InkWell(
      onTap: onTap,
      child: Container(
        padding: EdgeInsets.fromLTRB(leading == null ? 12 : 2, 6, 6, 6),
        decoration: BoxDecoration(border: last ? null : Border(bottom: BorderSide(color: Colors.grey.shade200))),
        child: Row(children: [
          if (leading != null) leading!,
          Text(t.key, style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: Colors.grey.shade600)),
          const SizedBox(width: 8),
          Expanded(
            child: Text(t.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 13.5,
                  color: t.isDone ? Colors.grey.shade600 : kInk,
                  decoration: t.isDone ? TextDecoration.lineThrough : null,
                )),
          ),
          const SizedBox(width: 8),
          if (priorityStyle(t.priority) != null) ...[
            Icon(priorityStyle(t.priority)!.icon, size: 16, color: priorityStyle(t.priority)!.color),
            const SizedBox(width: 6),
          ],
          Tooltip(message: t.assignee ?? 'Unassigned', child: Avatar(t.assignee, size: 22)),
          const SizedBox(width: 8),
          TicketStatusPill(t.status),
          if (trailing != null) trailing!,
        ]),
      ),
    );
  }
}

// ─── Linked work items ────────────────────────────────────────────────────────

class _Links extends StatelessWidget {
  final Ticket ticket;
  final bool busy;
  final ValueChanged<int> onOpen;
  final Future<bool> Function(String ref, String kind) onAdd;
  final Future<bool> Function(TicketLinkItem) onRemove;

  const _Links({required this.ticket, required this.busy, required this.onOpen, required this.onAdd, required this.onRemove});

  @override
  Widget build(BuildContext context) {
    final groups = <String, List<TicketLinkItem>>{};
    for (final l in ticket.links) {
      groups.putIfAbsent(l.kind, () => []).add(l);
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      _SectionTitle(
        'Linked work items',
        trailing: IconButton(
          tooltip: 'Link work item',
          icon: const Icon(Icons.add_link_rounded, size: 20),
          onPressed: busy
              ? null
              : () async {
                  final pick = await showDialog<(String, String)>(
                    context: context,
                    builder: (_) => _LinkDialog(selfId: ticket.id),
                  );
                  if (pick != null) await onAdd(pick.$1, pick.$2);
                },
        ),
      ),
      if (ticket.links.isEmpty)
        Text('Link tickets that block this one, depend on it or relate to it.',
            style: TextStyle(fontSize: 13, color: Colors.grey.shade500)),
      for (final kind in kLinkKinds)
        if (groups[kind] != null) ...[
          const SizedBox(height: 6),
          Text(kind, style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: Colors.grey.shade700)),
          const SizedBox(height: 4),
          Container(
            decoration: BoxDecoration(borderRadius: BorderRadius.circular(8), border: Border.all(color: Colors.grey.shade300)),
            child: Column(children: [
              for (var i = 0; i < groups[kind]!.length; i++)
                _ItemRow(
                  ticket: groups[kind]![i].ticket,
                  last: i == groups[kind]!.length - 1,
                  onTap: () => onOpen(groups[kind]![i].ticket.id),
                  trailing: IconButton(
                    tooltip: 'Remove link',
                    visualDensity: VisualDensity.compact,
                    icon: Icon(Icons.link_off_rounded, size: 18, color: Colors.grey.shade600),
                    onPressed: busy ? null : () => onRemove(groups[kind]![i]),
                  ),
                ),
            ]),
          ),
        ],
    ]);
  }
}

/// Pick a link type and another ticket (search by words or T-number). Returns (ref, kind).
class _LinkDialog extends StatefulWidget {
  final int selfId;
  const _LinkDialog({required this.selfId});

  @override
  State<_LinkDialog> createState() => _LinkDialogState();
}

class _LinkDialogState extends State<_LinkDialog> {
  String _kind = 'relates to';
  final _q = TextEditingController();
  Timer? _debounce;
  List<Ticket> _found = [];
  bool _searching = false;

  @override
  void dispose() {
    _debounce?.cancel();
    _q.dispose();
    super.dispose();
  }

  void _onChanged(String v) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 300), () async {
      if (v.trim().isEmpty) {
        setState(() => _found = []);
        return;
      }
      setState(() => _searching = true);
      try {
        final (list, _) = await VoiceAgentApi.tickets(view: 'all', q: v);
        if (mounted && v == _q.text) setState(() => _found = [for (final t in list) if (t.id != widget.selfId) t]);
      } catch (_) {
        // keep the last results
      } finally {
        if (mounted) setState(() => _searching = false);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: const Text('Link work item'),
      content: SizedBox(
        width: 460,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          DropdownButtonFormField<String>(
            initialValue: _kind,
            decoration: const InputDecoration(labelText: 'This ticket', border: OutlineInputBorder(), isDense: true),
            items: [for (final k in kLinkKinds) DropdownMenuItem(value: k, child: Text(k))],
            onChanged: (v) => setState(() => _kind = v ?? _kind),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _q,
            autofocus: true,
            onChanged: _onChanged,
            decoration: InputDecoration(
              hintText: 'Search tickets or type T-12',
              prefixIcon: const Icon(Icons.search, size: 20),
              suffixIcon: _searching
                  ? const Padding(padding: EdgeInsets.all(12), child: SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)))
                  : null,
              border: const OutlineInputBorder(),
              isDense: true,
            ),
          ),
          const SizedBox(height: 8),
          ConstrainedBox(
            constraints: const BoxConstraints(maxHeight: 260),
            child: ListView(shrinkWrap: true, children: [
              for (final t in _found)
                ListTile(
                  dense: true,
                  leading: Text(t.key, style: const TextStyle(fontWeight: FontWeight.w700)),
                  title: Text(t.title, maxLines: 1, overflow: TextOverflow.ellipsis),
                  trailing: TicketStatusPill(t.status),
                  onTap: () => Navigator.pop(context, (t.key, _kind)),
                ),
              if (_found.isEmpty && _q.text.trim().isNotEmpty && !_searching)
                Padding(
                  padding: const EdgeInsets.all(8),
                  child: Text('No tickets match.', style: TextStyle(color: Colors.grey.shade600)),
                ),
            ]),
          ),
        ]),
      ),
      actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel'))],
    );
  }
}

// ─── Details panel and activity ───────────────────────────────────────────────

class _FieldRow extends StatelessWidget {
  final String label;
  final String value;
  final Color? valueColor;
  final String? note;
  final Widget? leading;
  final VoidCallback? onTap;
  final bool last;

  const _FieldRow({
    required this.label,
    required this.value,
    this.valueColor,
    this.note,
    this.leading,
    this.onTap,
    this.last = false,
  });

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: last ? const BorderRadius.vertical(bottom: Radius.circular(10)) : null,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        child: Row(children: [
          SizedBox(width: 96, child: Text(label, style: TextStyle(fontSize: 13, color: Colors.grey.shade600))),
          if (leading != null) ...[leading!, const SizedBox(width: 8)],
          Expanded(
            child: Text(value,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w500, color: valueColor ?? kInk)),
          ),
          if (note != null) ...[
            const SizedBox(width: 6),
            Flexible(
              child: Text(note!, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 11.5, color: Colors.grey.shade500)),
            ),
          ],
          if (onTap != null) Icon(Icons.edit_outlined, size: 14, color: Colors.grey.shade400),
        ]),
      ),
    );
  }
}

/// One history entry: who, when, what they said, and what changed.
class _Entry extends StatelessWidget {
  final TicketEntry u;
  const _Entry(this.u);

  static const _fieldNames = {
    'status': 'Status',
    'progress_pct': 'Progress',
    'blockers': 'Blocked by',
    'deadline': 'Deadline',
    'assignee_name': 'Assignee',
    'priority': 'Priority',
    'board': 'Board',
    'title': 'Title',
    'details': 'Description',
  };

  String _show(String field, Object? v) {
    if (v == null || v == '') return field == 'board' ? 'no board' : 'none';
    if (field == 'status') return ticketStatusStyle('$v').label;
    if (field == 'progress_pct') return '$v%';
    if (field == 'priority') return priorityStyle('$v')?.label ?? '$v';
    if (field == 'deadline') {
      final d = DateTime.tryParse('$v');
      return d == null ? '$v' : fmtDeadline(d);
    }
    final s = '$v';
    return s.length > 60 ? '${s.substring(0, 57)}…' : s;
  }

  @override
  Widget build(BuildContext context) {
    final system = u.via == 'system';
    return Padding(
      padding: const EdgeInsets.only(bottom: 16),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        system
            ? Container(
                width: 28,
                height: 28,
                alignment: Alignment.center,
                decoration: BoxDecoration(color: Colors.grey.shade100, shape: BoxShape.circle),
                child: Icon(Icons.history_rounded, size: 15, color: Colors.grey.shade600),
              )
            : Avatar(u.author, size: 28),
        const SizedBox(width: 10),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 6, children: [
              Text(u.author ?? 'Someone', style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700, color: kInk)),
              if (u.via == 'voice')
                Tooltip(message: 'Spoken', child: Icon(Icons.graphic_eq_rounded, size: 14, color: Colors.grey.shade500)),
              Text(fmtWhen(u.createdAt), style: TextStyle(fontSize: 11.5, color: Colors.grey.shade500)),
            ]),
            if (u.text != null) ...[
              const SizedBox(height: 4),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                decoration: BoxDecoration(color: kPageBg, borderRadius: BorderRadius.circular(8)),
                child: Text(u.text!, style: const TextStyle(fontSize: 13.5, height: 1.4, color: kInk)),
              ),
            ],
            if (u.summary != null) ...[
              const SizedBox(height: 4),
              Text(u.summary!,
                  style: TextStyle(fontSize: 12.5, height: 1.4, color: Colors.grey.shade700, fontStyle: system ? null : FontStyle.italic)),
            ],
            if (u.changes.isNotEmpty) ...[
              const SizedBox(height: 6),
              Wrap(spacing: 6, runSpacing: 4, children: [
                for (final c in u.changes)
                  Pill(
                    '${_fieldNames[c['field']] ?? c['field']}: ${_show('${c['field']}', c['from'])} → ${_show('${c['field']}', c['to'])}',
                    fg: Colors.grey.shade800,
                    bg: Colors.grey.shade100,
                  ),
              ]),
            ],
          ]),
        ),
      ]),
    );
  }
}
