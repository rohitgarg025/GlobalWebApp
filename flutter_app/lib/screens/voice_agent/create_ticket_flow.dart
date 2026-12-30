import 'dart:async';

import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/speech_dictation.dart';
import '../../services/voice_agent_api.dart';
import '../../services/voice_ai.dart';
import 'ticket_files.dart';
import 'ticket_pickers.dart';
import 'voice_common.dart';
import 'voice_composer.dart';

/// Create: two ways in.
/// * Speak: listen → read what was said → a dialog listing each task (TASK, DESCRIPTION, ASSIGNEE,
///   DEADLINE, PRIORITY) to check and edit → OK makes the tickets.
/// * Type ("Type instead", or a browser without speech): the same fields open empty and the user
///   fills them in; Create makes the tickets straight away, with no AI.
/// Returns the tickets made, or null if cancelled.
///
/// [claude] is true when Claude reads the tasks on the server; otherwise the on-device model
/// ([VoiceAI]) is used where it's ready, and the server's rules otherwise.
///
/// [boards] are the boards the user is on; the tickets go on [boardId] (changeable in the dialog),
/// or are direct tasks when it's null.
Future<List<Ticket>?> createTicketsByVoice(
  BuildContext context, {
  required List<TeamMember> team,
  required bool claude,
  List<String> people = const [],
  List<Board> boards = const [],
  int? boardId,
}) async {
  final spoken = SpeechDictation.isSupported
      ? await showDialog<_Spoken>(
          context: context,
          barrierDismissible: false,
          builder: (_) => const _ListenDialog(),
        )
      : const _Spoken.form();
  if (spoken == null || !context.mounted) return null;
  if (spoken.form) {
    return showDialog<List<Ticket>>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _TypedDialog(team: team, boards: boards, boardId: boardId),
    );
  }
  return showDialog<List<Ticket>>(
    context: context,
    barrierDismissible: false,
    builder: (_) => _ReviewDialog(
        spoken: spoken, team: team, claude: claude, people: people, boards: boards, boardId: boardId),
  );
}

class _Spoken {
  final String text;
  final Dictation? dictation; // null when typed (an answer typed in the review dialog)
  final bool form; // "Type instead": open the empty ticket form, no AI
  const _Spoken(this.text, this.dictation) : form = false;
  const _Spoken.form()
      : text = '',
        dictation = null,
        form = true;
}

// ─── 1. Listening ─────────────────────────────────────────────────────────────

class _ListenDialog extends StatefulWidget {
  const _ListenDialog();

  @override
  State<_ListenDialog> createState() => _ListenDialogState();
}

class _ListenDialogState extends State<_ListenDialog> with SingleTickerProviderStateMixin {
  final _speech = SpeechDictation();
  late final AnimationController _pulse =
      AnimationController(vsync: this, duration: const Duration(milliseconds: 1100))..repeat(reverse: true);
  Timer? _tick;
  bool _stopping = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _listen());
  }

  @override
  void dispose() {
    _tick?.cancel();
    if (_speech.isListening) _speech.cancel();
    _pulse.dispose();
    super.dispose();
  }

  void _listen() {
    setState(() => _error = null);
    try {
      _speech.start(
        onChange: () {
          if (mounted) setState(() {});
        },
        onError: (m) {
          if (mounted) setState(() => _error = m);
        },
      );
      _tick = Timer.periodic(const Duration(seconds: 1), (_) {
        if (mounted) setState(() {});
      });
    } catch (e) {
      setState(() => _error = '${friendlyError(e)} You can type the task instead.');
    }
  }

  Future<void> _done() async {
    setState(() => _stopping = true);
    _tick?.cancel();
    final d = await _speech.stop();
    if (!mounted) return;
    if (d.text.trim().isEmpty) {
      setState(() {
        _stopping = false;
        _error = 'I didn\'t catch anything. Tap the mic and try again, or type it.';
      });
      return;
    }
    Navigator.pop(context, _Spoken(d.text, d));
  }

  /// "Type instead": stop listening and open the empty ticket form.
  void _switchToTyping() {
    _tick?.cancel();
    if (_speech.isListening) _speech.cancel();
    Navigator.pop(context, const _Spoken.form());
  }

  @override
  Widget build(BuildContext context) {
    final listening = _speech.isListening;
    final heard = _speech.finalText;
    final interim = _speech.interimText;
    final narrow = MediaQuery.sizeOf(context).width < 600;
    return AlertDialog(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.white,
      insetPadding: EdgeInsets.symmetric(horizontal: narrow ? 10 : 40, vertical: 24),
      titlePadding: const EdgeInsets.fromLTRB(24, 20, 24, 0),
      title: const Text('Create tickets', style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kInk)),
      content: SizedBox(
        width: 520,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text(
            'Say what needs doing, who does it and by when. For example: '
            '“Rahul should finish the BBS for the 4th floor beams by Friday.”',
            style: TextStyle(fontSize: 13, height: 1.45, color: Colors.grey.shade700),
          ),
          const SizedBox(height: 18),
          ...[
            Center(
              child: GestureDetector(
                onTap: listening || _stopping ? null : _listen,
                child: AnimatedBuilder(
                  animation: _pulse,
                  builder: (_, child) => Container(
                    width: 84,
                    height: 84,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: listening ? kRecordRed : kBrand,
                      boxShadow: [
                        if (listening)
                          BoxShadow(
                            color: kRecordRed.withValues(alpha: 0.35),
                            blurRadius: 8 + 18 * _pulse.value,
                            spreadRadius: 2 + 8 * _pulse.value,
                          ),
                      ],
                    ),
                    child: child,
                  ),
                  child: Icon(listening ? Icons.graphic_eq_rounded : Icons.mic_rounded, color: Colors.white, size: 38),
                ),
              ),
            ),
            const SizedBox(height: 10),
            Text(
              _stopping
                  ? 'Finishing…'
                  : listening
                      ? 'Listening… ${fmtDuration(_speech.elapsed)}'
                      : 'Tap the mic to start',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: listening ? kRecordRed : Colors.grey.shade700),
            ),
            const SizedBox(height: 14),
            Container(
              constraints: const BoxConstraints(minHeight: 80, maxHeight: 220),
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(color: kPageBg, borderRadius: BorderRadius.circular(10)),
              child: SingleChildScrollView(
                reverse: true,
                child: Text.rich(
                  TextSpan(children: [
                    TextSpan(text: heard, style: const TextStyle(color: kInk)),
                    if (interim.isNotEmpty) TextSpan(text: ' $interim', style: TextStyle(color: Colors.grey.shade500)),
                    if (heard.isEmpty && interim.isEmpty)
                      TextSpan(text: 'Your words appear here as you speak.', style: TextStyle(color: Colors.grey.shade500)),
                  ]),
                  style: const TextStyle(fontSize: 14, height: 1.45),
                ),
              ),
            ),
          ],
          if (_error != null) ...[
            const SizedBox(height: 10),
            Text(_error!, style: const TextStyle(fontSize: 12.5, color: Color(0xFFB42318))),
          ],
        ]),
      ),
      actions: [
        TextButton(onPressed: _stopping ? null : () => Navigator.pop(context), child: const Text('Cancel')),
        TextButton.icon(
          onPressed: _stopping ? null : _switchToTyping,
          icon: const Icon(Icons.keyboard_outlined, size: 18),
          label: const Text('Type instead'),
        ),
        FilledButton.icon(
          style: FilledButton.styleFrom(backgroundColor: kBrand),
          onPressed: _stopping || (heard.isEmpty && interim.isEmpty) ? null : _done,
          icon: const Icon(Icons.check_rounded, size: 18),
          label: const Text('Done'),
        ),
      ],
    );
  }
}

// ─── Typed: the ticket form, filled in by hand ────────────────────────────────

/// One task in the typed form. Only the task itself is required.
class _TypedTask {
  final title = TextEditingController();
  final details = TextEditingController();
  String? assignee; // a name, or an email when names repeat (as the picker gives it)
  DateTime? deadline;
  String? priority;
  List<PickedFile> files = const [];
  bool missingTitle = false;

  void dispose() {
    title.dispose();
    details.dispose();
  }
}

/// "Type instead": the same fields as the review dialog (BOARD, TASK, DESCRIPTION, ASSIGNEE,
/// DEADLINE, PRIORITY, ATTACHMENTS), empty. Create saves each task as a ticket right away, with
/// no AI, then attaches its files. Returns the tickets made.
class _TypedDialog extends StatefulWidget {
  final List<TeamMember> team;
  final List<Board> boards;
  final int? boardId;
  const _TypedDialog({required this.team, required this.boards, required this.boardId});

  @override
  State<_TypedDialog> createState() => _TypedDialogState();
}

class _TypedDialogState extends State<_TypedDialog> {
  final List<_TypedTask> _tasks = [_TypedTask()];
  final List<Ticket> _made = [];
  late int? _boardId = widget.boardId;
  bool _saving = false;
  String? _error;

  @override
  void dispose() {
    for (final t in _tasks) {
      t.dispose();
    }
    super.dispose();
  }

  /// Takes task [i] out of the form; its text boxes are disposed once they've left the screen.
  void _drop(int i) {
    final t = _tasks.removeAt(i);
    WidgetsBinding.instance.addPostFrameCallback((_) => t.dispose());
  }

  Future<void> _create() async {
    var ok = true;
    for (final t in _tasks) {
      t.missingTitle = t.title.text.trim().isEmpty;
      if (t.missingTitle) ok = false;
    }
    setState(() => _error = ok ? null : 'Add what needs doing in each TASK box.');
    if (!ok) return;
    setState(() => _saving = true);
    var failedFiles = 0;
    // tickets are made one by one; one already made leaves the form, so a retry never repeats it
    while (_tasks.isNotEmpty) {
      final t = _tasks.first;
      try {
        final ticket = await VoiceAgentApi.createTicket({
          'title': t.title.text.trim(),
          'details': t.details.text.trim().isEmpty ? null : t.details.text.trim(),
          'assignee': t.assignee,
          'deadline': t.deadline == null ? null : isoDate(t.deadline!),
          'priority': t.priority,
          'board_id': _boardId,
        });
        _made.add(ticket);
        if (t.files.isNotEmpty) {
          try {
            await VoiceAgentApi.attachFiles(ticket.id, t.files);
          } catch (_) {
            failedFiles += t.files.length;
          }
        }
        setState(() => _drop(0));
      } catch (e) {
        if (!mounted) return;
        setState(() {
          _saving = false;
          _error = _made.isEmpty
              ? friendlyError(e)
              : '${_made.length} made. The rest weren\'t: ${friendlyError(e)}';
        });
        return;
      }
    }
    if (!mounted) return;
    if (failedFiles > 0) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
        content: Text('Tickets made, but $failedFiles file${failedFiles == 1 ? '' : 's'} didn\'t attach. '
            'Open the ticket to attach ${failedFiles == 1 ? 'it' : 'them'} again.'),
      ));
    }
    Navigator.pop(context, _made);
  }

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < 600;
    final n = _tasks.length;
    return AlertDialog(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.white,
      insetPadding: EdgeInsets.symmetric(horizontal: narrow ? 10 : 40, vertical: 24),
      titlePadding: const EdgeInsets.fromLTRB(24, 20, 24, 0),
      contentPadding: const EdgeInsets.fromLTRB(24, 12, 24, 4),
      title: Text(n > 1 ? 'New tickets' : 'New ticket',
          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kInk)),
      content: SizedBox(
        width: 620,
        child: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
            Text('Fill in the task. Only TASK is needed; add the rest if you know it.',
                style: TextStyle(fontSize: 13, color: Colors.grey.shade700)),
            const SizedBox(height: 12),
            _BoardField(
              boards: widget.boards,
              value: _boardId,
              busy: _saving,
              onChanged: (v) => setState(() => _boardId = v),
            ),
            const SizedBox(height: 12),
            for (var i = 0; i < n; i++) _form(i),
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton.icon(
                onPressed: _saving ? null : () => setState(() => _tasks.add(_TypedTask())),
                icon: const Icon(Icons.add, size: 18),
                label: const Text('Add another task'),
              ),
            ),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(top: 4, bottom: 4),
                child: Text(_error!, style: const TextStyle(fontSize: 12.5, color: Color(0xFFB42318))),
              ),
          ]),
        ),
      ),
      actions: [
        TextButton(
          onPressed: _saving ? null : () => Navigator.pop(context, _made.isEmpty ? null : _made),
          child: const Text('Cancel'),
        ),
        FilledButton(
          style: FilledButton.styleFrom(backgroundColor: kBrand),
          onPressed: _saving ? null : _create,
          child: _saving
              ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
              : Text(n > 1 ? 'Create $n' : 'Create'),
        ),
      ],
    );
  }

  Widget _form(int i) {
    final t = _tasks[i];
    final n = _tasks.length;
    return Container(
      key: ObjectKey(t),
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: Colors.grey.shade300),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (n > 1)
          Row(children: [
            Text('TICKET ${i + 1}',
                style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: 0.8, color: Colors.grey.shade500)),
            const Spacer(),
            TextButton(
              onPressed: _saving ? null : () => setState(() => _drop(i)),
              style: TextButton.styleFrom(visualDensity: VisualDensity.compact, textStyle: const TextStyle(fontSize: 12)),
              child: const Text('Remove'),
            ),
          ]),
        _Labeled('TASK', TextField(
          controller: t.title,
          enabled: !_saving,
          autofocus: i == 0,
          maxLines: null,
          onChanged: (_) {
            if (t.missingTitle) setState(() => t.missingTitle = false);
          },
          style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: kInk),
          decoration: _DraftForm._box(hint: 'What needs doing? e.g. Send revised GFC drawings to the client')
              .copyWith(errorText: t.missingTitle ? 'Add the task' : null),
        )),
        _Labeled('DESCRIPTION', TextField(
          controller: t.details,
          enabled: !_saving,
          minLines: 1,
          maxLines: 5,
          style: const TextStyle(fontSize: 13.5, color: kInk),
          decoration: _DraftForm._box(hint: 'Add details (optional)'),
        )),
        LayoutBuilder(builder: (context, c) {
          final assignee = _Labeled('ASSIGNEE', _PickField(
            text: t.assignee ?? 'Who? (optional)',
            icon: Icons.person_outline,
            onTap: _saving
                ? null
                : () async {
                    final who = await pickAssignee(context, widget.team, current: t.assignee);
                    if (who != null) setState(() => t.assignee = who.trim().isEmpty ? null : who);
                  },
          ));
          final deadline = _Labeled('DEADLINE', _PickField(
            text: t.deadline == null ? 'By when? (optional)' : fmtDeadline(t.deadline!),
            icon: Icons.event_outlined,
            onTap: _saving
                ? null
                : () async {
                    final d = await pickDeadline(context,
                        current: t.deadline, onClear: () => setState(() => t.deadline = null));
                    if (d != null) setState(() => t.deadline = d);
                  },
          ));
          final priority = _Labeled('PRIORITY', _PriorityField(
            value: t.priority,
            onChanged: _saving ? null : (p) => setState(() => t.priority = (p == null || p.isEmpty) ? null : p),
          ));
          if (c.maxWidth < 480) return Column(children: [assignee, deadline, priority]);
          return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Expanded(flex: 4, child: assignee),
            const SizedBox(width: 10),
            Expanded(flex: 4, child: deadline),
            const SizedBox(width: 10),
            Expanded(flex: 3, child: priority),
          ]);
        }),
        _Labeled('ATTACHMENTS', PendingFiles(
          files: t.files,
          busy: _saving,
          onAdd: () async {
            final picked = await pickTicketFiles(context);
            if (picked != null) setState(() => t.files = [...t.files, ...picked]);
          },
          onRemove: (k) => setState(() => t.files = [...t.files]..removeAt(k)),
        )),
      ]),
    );
  }
}

// ─── 2. Reading, then the review dialog ───────────────────────────────────────

class _ReviewDialog extends StatefulWidget {
  final _Spoken spoken;
  final List<TeamMember> team;
  final bool claude;
  final List<String> people;
  final List<Board> boards;
  final int? boardId;
  const _ReviewDialog({
    required this.spoken,
    required this.team,
    required this.claude,
    required this.people,
    required this.boards,
    required this.boardId,
  });

  @override
  State<_ReviewDialog> createState() => _ReviewDialogState();
}

class _ReviewDialogState extends State<_ReviewDialog> {
  VoiceTurn? _turn;
  String? _error;
  bool _saving = false;
  Timer? _poll;
  late int? _boardId = widget.boardId;
  // whether the update being read was spoken or typed, for the waiting message
  late bool _spokeLast = widget.spoken.dictation != null;

  /// People to assign: the chosen board's members first.
  List<TeamMember> get _team {
    final b = _boardId;
    if (b == null) return widget.team;
    return [
      for (final m in widget.team) if (m.boards.contains(b)) m,
      for (final m in widget.team) if (!m.boards.contains(b)) m,
    ];
  }

  // what the user typed into TASK / DESCRIPTION, by task index
  final Map<int, TextEditingController> _titles = {};
  final Map<int, TextEditingController> _details = {};
  // files to attach to each task's ticket once it's made, by task index
  final Map<int, List<PickedFile>> _files = {};

  @override
  void initState() {
    super.initState();
    _read();
  }

  @override
  void dispose() {
    _poll?.cancel();
    for (final c in [..._titles.values, ..._details.values]) {
      c.dispose();
    }
    super.dispose();
  }

  String _msg(Object e) => friendlyError(e);

  Future<void> _read() async {
    setState(() => _error = null);
    try {
      Map<String, dynamic>? extraction;
      final ai = VoiceAI.instance;
      if (!widget.claude && ai.isReady) {
        final user = AuthService.instance.user;
        extraction = await ai.extract(widget.spoken.text,
            speaker: user?.name ?? user?.email ?? 'the speaker', people: widget.people);
      }
      final (_, turn) = await VoiceAgentApi.send(
        text: widget.spoken.dictation == null ? widget.spoken.text : null,
        dictation: widget.spoken.dictation,
        extraction: extraction,
      );
      if (!mounted) return;
      _setTurn(turn);
      if (turn.isBusy) _poll = Timer.periodic(const Duration(milliseconds: 1200), (_) => _pollOnce());
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    }
  }

  Future<void> _pollOnce() async {
    final t = _turn;
    if (t == null) return;
    try {
      final fresh = await VoiceAgentApi.turn(t.id);
      if (!mounted) return;
      if (!fresh.isBusy) _poll?.cancel();
      _setTurn(fresh);
    } catch (_) {
      // retried on the next tick
    }
  }

  Future<void> _retry() async {
    final t = _turn;
    if (t == null) return _read();
    try {
      final fresh = await VoiceAgentApi.retry(t.id);
      if (!mounted) return;
      _setTurn(fresh);
      _poll?.cancel();
      _poll = Timer.periodic(const Duration(milliseconds: 1200), (_) => _pollOnce());
    } catch (e) {
      setState(() => _error = _msg(e));
    }
  }

  void _setTurn(VoiceTurn t) {
    final tasks = t.result?.tasks ?? const <VoiceTask>[];
    for (var i = 0; i < tasks.length; i++) {
      _titles.putIfAbsent(i, () => TextEditingController(text: tasks[i].task));
      _details.putIfAbsent(i, () => TextEditingController(text: tasks[i].details ?? ''));
    }
    setState(() => _turn = t);
  }

  List<VoiceTask> get _tasks => _turn?.result?.tasks ?? const [];

  Future<void> _edit(int i, Map<String, dynamic> changes) async {
    final t = _turn;
    if (t == null) return;
    setState(() => _saving = true);
    try {
      _setTurn(await VoiceAgentApi.editDraft(t.id, i, changes));
    } catch (e) {
      _toast(_msg(e));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  /// "Rahul, by Friday" for whatever is still missing. Errors are shown by the input bar.
  Future<void> _answer(String text, bool spoken) async {
    final t = _turn;
    if (t == null) return;
    setState(() {
      _saving = true;
      _spokeLast = spoken;
    });
    try {
      _setTurn(await VoiceAgentApi.answer(t.id, text, spoken: spoken));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  void _toast(String m) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));
  }

  Future<void> _ok() async {
    final t = _turn;
    if (t == null) return;
    final tasks = _tasks;
    for (var i = 0; i < tasks.length; i++) {
      if (tasks[i].skip || tasks[i].isTicket) continue;
      if ((_titles[i]?.text.trim() ?? '').isEmpty) {
        _toast('Task ${i + 1} needs a name.');
        return;
      }
    }
    setState(() => _saving = true);
    try {
      // the typed wording first, then the tickets
      for (var i = 0; i < tasks.length; i++) {
        final task = tasks[i];
        if (task.skip || task.isTicket) continue;
        final title = _titles[i]!.text.trim();
        final details = _details[i]!.text.trim();
        final changes = <String, dynamic>{
          if (title != task.task) 'title': title,
          if (details != (task.details ?? '')) 'details': details,
        };
        if (changes.isNotEmpty) await VoiceAgentApi.editDraft(t.id, i, changes);
      }
      final (_, made) = await VoiceAgentApi.createTickets(t.id, boardId: _boardId);
      // the tickets come back in task order, leaving out removed ones and ones made earlier
      final order = [for (var i = 0; i < tasks.length; i++) if (!tasks[i].skip && !tasks[i].isTicket) i];
      var failedFiles = 0;
      for (var k = 0; k < made.length && k < order.length; k++) {
        final files = _files[order[k]] ?? const [];
        if (files.isEmpty) continue;
        try {
          await VoiceAgentApi.attachFiles(made[k].id, files);
        } catch (_) {
          failedFiles += files.length;
        }
      }
      if (failedFiles > 0) {
        _toast('Tickets made, but $failedFiles file${failedFiles == 1 ? '' : 's'} didn\'t attach. '
            'Open the ticket to attach ${failedFiles == 1 ? 'it' : 'them'} again.');
      }
      if (mounted) Navigator.pop(context, made);
    } catch (e) {
      _toast(_msg(e));
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = _turn;
    final reading = _error == null && (t == null || t.isBusy);
    final failed = _error != null || (t?.isFailed ?? false);
    final tasks = _tasks;
    final active = [for (final x in tasks) if (!x.skip && !x.isTicket) x];
    final missing = [
      for (var i = 0; i < tasks.length; i++)
        if (tasks[i].questions.isNotEmpty) (i + 1, tasks[i]),
    ];
    final narrow = MediaQuery.sizeOf(context).width < 600;

    Widget body;
    if (reading) {
      body = Padding(
        padding: const EdgeInsets.symmetric(vertical: 28),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const CircularProgressIndicator(),
          const SizedBox(height: 16),
          Text(_spokeLast ? 'Reading what you said…' : 'Understanding your task…',
              style: const TextStyle(fontWeight: FontWeight.w600, color: kInk)),
          const SizedBox(height: 10),
          Text('“${widget.spoken.text}”',
              textAlign: TextAlign.center,
              maxLines: 4,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 12.5, fontStyle: FontStyle.italic, color: Colors.grey.shade600)),
        ]),
      );
    } else if (failed) {
      body = Padding(
        padding: const EdgeInsets.symmetric(vertical: 12),
        child: Text(_error ?? t?.error ?? 'Something went wrong while reading that.',
            style: const TextStyle(color: Color(0xFFB42318))),
      );
    } else if (tasks.isEmpty) {
      body = Padding(
        padding: const EdgeInsets.symmetric(vertical: 12),
        child: Text('I couldn\'t find a task in that. Close this and try again, saying what needs doing.',
            style: TextStyle(color: Colors.grey.shade700)),
      );
    } else {
      body = Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
        Text(
          tasks.length == 1
              ? 'Here\'s the ticket I got from that. Check it, change anything, then press OK.'
              : 'Here are the ${tasks.length} tickets I got from that. Check them, change anything, then press OK.',
          style: TextStyle(fontSize: 13, color: Colors.grey.shade700),
        ),
        if (t!.result?.notice != null) ...[
          const SizedBox(height: 6),
          Text(t.result!.notice!, style: const TextStyle(fontSize: 12, color: Color(0xFF9A5B00))),
        ],
        const SizedBox(height: 12),
        _BoardField(
          boards: widget.boards,
          value: _boardId,
          busy: _saving,
          onChanged: (v) => setState(() => _boardId = v),
        ),
        const SizedBox(height: 12),
        for (var i = 0; i < tasks.length; i++)
          _DraftForm(
            number: i + 1,
            total: tasks.length,
            task: tasks[i],
            title: _titles[i]!,
            details: _details[i]!,
            busy: _saving,
            onPickAssignee: () async {
              final who = await pickAssignee(context, _team, current: tasks[i].assignee);
              if (who != null) _edit(i, {'assignee': who});
            },
            onPickDeadline: () async {
              final d = await pickDeadline(context, current: tasks[i].deadline, onClear: () => _edit(i, {'deadline': null}));
              if (d != null) _edit(i, {'deadline': isoDate(d)});
            },
            onPriority: (p) => _edit(i, {'priority': p}),
            onSkip: () => _edit(i, {'skip': !tasks[i].skip}),
            files: _files[i] ?? const [],
            onAddFiles: () async {
              final picked = await pickTicketFiles(context);
              if (picked != null) setState(() => _files[i] = [...?_files[i], ...picked]);
            },
            onRemoveFile: (k) => setState(() => _files[i] = [...?_files[i]]..removeAt(k)),
          ),
        if (missing.isNotEmpty)
          Container(
            margin: const EdgeInsets.only(top: 4),
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: const Color(0xFFFFF8EB),
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: const Color(0xFFF5D9A8)),
            ),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              for (final (n, x) in missing)
                Padding(
                  padding: const EdgeInsets.only(bottom: 4),
                  child: Text(
                    '${missing.length > 1 || tasks.length > 1 ? 'Ticket $n: ' : ''}'
                    '${x.needsOwner && x.needsDeadline ? 'Who should do it, and by when?' : x.needsOwner ? 'Who should do it?' : 'By when?'}',
                    style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: kInk),
                  ),
                ),
              const SizedBox(height: 6),
              VoiceComposer(
                busy: _saving,
                hint: 'Say or type it, e.g. “Rahul, by Friday”',
                onSendText: (text) => _answer(text, false),
                onSendVoice: (Dictation d) => _answer(d.text, true),
              ),
              const SizedBox(height: 4),
              Text('Or tap ASSIGNEE or DEADLINE above.', style: TextStyle(fontSize: 11.5, color: Colors.grey.shade600)),
            ]),
          ),
      ]);
    }

    final canOk = !reading && !failed && active.isNotEmpty && missing.isEmpty && !_saving;
    return AlertDialog(
      backgroundColor: Colors.white,
      surfaceTintColor: Colors.white,
      insetPadding: EdgeInsets.symmetric(horizontal: narrow ? 10 : 40, vertical: 24),
      titlePadding: const EdgeInsets.fromLTRB(24, 20, 24, 0),
      contentPadding: const EdgeInsets.fromLTRB(24, 12, 24, 4),
      title: Text(reading ? 'Create tickets' : (active.length > 1 ? 'Check ${active.length} tickets' : 'Check the ticket'),
          style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kInk)),
      content: SizedBox(width: 620, child: SingleChildScrollView(child: body)),
      actions: [
        TextButton(onPressed: _saving ? null : () => Navigator.pop(context), child: const Text('Cancel')),
        if (failed)
          FilledButton(onPressed: _retry, child: const Text('Try again'))
        else
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: kBrand),
            onPressed: canOk ? _ok : null,
            child: _saving && !reading
                ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                : Text(active.length > 1 ? 'OK, create ${active.length}' : 'OK'),
          ),
      ],
    );
  }
}

/// One task in the review dialog: TASK, DESCRIPTION, ASSIGNEE, DEADLINE, PRIORITY.
class _DraftForm extends StatelessWidget {
  final int number;
  final int total;
  final VoiceTask task;
  final TextEditingController title;
  final TextEditingController details;
  final bool busy;
  final VoidCallback onPickAssignee;
  final VoidCallback onPickDeadline;
  final ValueChanged<String?> onPriority;
  final VoidCallback onSkip;
  final List<PickedFile> files;
  final VoidCallback onAddFiles;
  final ValueChanged<int> onRemoveFile;

  const _DraftForm({
    required this.number,
    required this.total,
    required this.task,
    required this.title,
    required this.details,
    required this.busy,
    required this.onPickAssignee,
    required this.onPickDeadline,
    required this.onPriority,
    required this.onSkip,
    required this.files,
    required this.onAddFiles,
    required this.onRemoveFile,
  });

  @override
  Widget build(BuildContext context) {
    final t = task;
    final off = t.skip;
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.fromLTRB(14, 10, 14, 12),
      decoration: BoxDecoration(
        color: off ? Colors.grey.shade50 : Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: Colors.grey.shade300),
      ),
      child: Opacity(
        opacity: off ? 0.5 : 1,
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            if (total > 1)
              Text('TICKET $number',
                  style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: 0.8, color: Colors.grey.shade500)),
            if (t.needsReview.isNotEmpty && !off) ...[
              const SizedBox(width: 8),
              Tooltip(
                message: 'Check: ${t.needsReview.join(', ')}',
                child: const Icon(Icons.flag_rounded, size: 15, color: Color(0xFFE5A00B)),
              ),
            ],
            const Spacer(),
            if (total > 1)
              TextButton(
                onPressed: busy ? null : onSkip,
                style: TextButton.styleFrom(visualDensity: VisualDensity.compact, textStyle: const TextStyle(fontSize: 12)),
                child: Text(off ? 'Add back' : 'Remove'),
              ),
          ]),
          if (off)
            Text(t.task, style: const TextStyle(decoration: TextDecoration.lineThrough))
          else ...[
            _Labeled('TASK', TextField(
              controller: title,
              enabled: !busy,
              maxLines: null,
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: kInk),
              decoration: _box(),
            )),
            _Labeled('DESCRIPTION', TextField(
              controller: details,
              enabled: !busy,
              minLines: 1,
              maxLines: 5,
              style: const TextStyle(fontSize: 13.5, color: kInk),
              decoration: _box(hint: 'Add details (optional)'),
            )),
            LayoutBuilder(builder: (context, c) {
              final assignee = _Labeled('ASSIGNEE', _PickField(
                text: t.isUnassigned ? 'Who? (needed)' : t.assignee,
                icon: Icons.person_outline,
                missing: t.needsOwner,
                onTap: busy ? null : onPickAssignee,
              ));
              final deadline = _Labeled('DEADLINE', _PickField(
                text: t.deadline == null
                    ? 'By when? (needed)'
                    : '${fmtDeadline(t.deadline!)}${t.deadlineSaid != null ? '  ·  “${t.deadlineSaid}”' : ''}',
                icon: Icons.event_outlined,
                missing: t.needsDeadline,
                onTap: busy ? null : onPickDeadline,
              ));
              final priority = _Labeled('PRIORITY', _PriorityField(value: t.priority, onChanged: busy ? null : onPriority));
              if (c.maxWidth < 480) return Column(children: [assignee, deadline, priority]);
              return Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Expanded(flex: 4, child: assignee),
                const SizedBox(width: 10),
                Expanded(flex: 4, child: deadline),
                const SizedBox(width: 10),
                Expanded(flex: 3, child: priority),
              ]);
            }),
            _Labeled('ATTACHMENTS', PendingFiles(files: files, busy: busy, onAdd: onAddFiles, onRemove: onRemoveFile)),
          ],
        ]),
      ),
    );
  }

  static InputDecoration _box({String? hint}) => InputDecoration(
        isDense: true,
        hintText: hint,
        contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
      );
}

/// BOARD: where the tickets go. "No board" makes them direct tasks, seen only by the people they're
/// given to and by you, like a message to a contact rather than to a group.
class _BoardField extends StatelessWidget {
  final List<Board> boards;
  final int? value;
  final bool busy;
  final ValueChanged<int?> onChanged;
  const _BoardField({required this.boards, required this.value, required this.busy, required this.onChanged});

  @override
  Widget build(BuildContext context) {
    final ids = {for (final b in boards) b.id};
    return _Labeled(
      'BOARD',
      DropdownButtonFormField<int>(
        key: ValueKey(value),
        initialValue: value != null && ids.contains(value) ? value : -1,
        isExpanded: true,
        decoration: InputDecoration(
          isDense: true,
          contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
        ),
        items: [
          const DropdownMenuItem(
            value: -1,
            child: Row(children: [
              Icon(Icons.person_pin_outlined, size: 18, color: Colors.grey),
              SizedBox(width: 8),
              Flexible(child: Text('No board: a direct task', overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 14))),
            ]),
          ),
          for (final b in boards)
            DropdownMenuItem(
              value: b.id,
              child: Row(children: [
                BoardIcon(project: b.isProject, size: 20),
                const SizedBox(width: 8),
                Flexible(child: Text(b.name, overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 14))),
              ]),
            ),
        ],
        onChanged: busy ? null : (v) => onChanged(v == null || v < 0 ? null : v),
      ),
    );
  }
}

class _Labeled extends StatelessWidget {
  final String label;
  final Widget child;
  const _Labeled(this.label, this.child);

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Text('$label:', style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, letterSpacing: 0.6, color: Colors.grey.shade600)),
          const SizedBox(height: 4),
          child,
        ]),
      );
}

class _PickField extends StatelessWidget {
  final String text;
  final IconData icon;
  final bool missing;
  final VoidCallback? onTap;
  const _PickField({required this.text, required this.icon, this.missing = false, this.onTap});

  @override
  Widget build(BuildContext context) {
    const red = Color(0xFFB42318);
    return InkWell(
      borderRadius: BorderRadius.circular(8),
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
        decoration: BoxDecoration(
          color: missing ? const Color(0xFFFDF1F0) : null,
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: missing ? red.withValues(alpha: 0.6) : Colors.grey.shade400),
        ),
        child: Row(children: [
          Icon(icon, size: 16, color: missing ? red : Colors.grey.shade600),
          const SizedBox(width: 6),
          Expanded(
            child: Text(text,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 13.5, fontWeight: missing ? FontWeight.w600 : FontWeight.w500, color: missing ? red : kInk)),
          ),
          Icon(Icons.arrow_drop_down, size: 18, color: Colors.grey.shade600),
        ]),
      ),
    );
  }
}

class _PriorityField extends StatelessWidget {
  final String? value;
  final ValueChanged<String?>? onChanged;
  const _PriorityField({required this.value, required this.onChanged});

  @override
  Widget build(BuildContext context) {
    return DropdownButtonFormField<String>(
      key: ValueKey(value),
      initialValue: value ?? '',
      isExpanded: true,
      decoration: InputDecoration(
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
      ),
      items: [
        for (final p in const ['critical', 'high', 'medium', 'low', ''])
          DropdownMenuItem(
            value: p,
            child: Row(children: [
              Icon(priorityStyle(p)?.icon ?? Icons.remove, size: 16, color: priorityStyle(p)?.color ?? Colors.grey),
              const SizedBox(width: 6),
              Text(priorityStyle(p)?.label ?? 'None', style: const TextStyle(fontSize: 13.5)),
            ]),
          ),
      ],
      onChanged: onChanged == null ? null : (v) => onChanged!(v == null || v.isEmpty ? null : v),
    );
  }
}
