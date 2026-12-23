import 'dart:async';

import 'package:flutter/material.dart';

import '../../services/download_service.dart';
import '../../services/voice_agent_api.dart';
import 'create_ticket_flow.dart';
import 'ticket_detail.dart';
import 'notifications.dart';
import 'ticket_pickers.dart';
import 'voice_common.dart';

/// Below this width the board shows one column at a time, with status tabs and a Create button
/// at the bottom (phones). Above it, the columns sit side by side like Jira's board.
const double _kPhone = 640;
const double _kMinColumn = 270;
const double _kMaxColumn = 420;

const _kRed = Color(0xFFB42318);
const _kColumnBg = Color(0xFFF1F2F4);

/// Tickets in one place, as a Jira-style board (To do / In progress / In review / Done) or a list:
/// one board, My tasks (assigned to me on any board), or Assigned by me. "Create" listens, shows
/// what it understood as tickets to check and edit, and OK puts them on the board.
class TicketsView extends StatefulWidget {
  /// board | mine | reported
  final String scope;
  final Board? board; // when scope is board
  final List<TeamMember> team;
  final List<Board> myBoards; // boards I'm on, to create tickets on
  final bool claude; // Claude reads speech on the server
  final List<String> firstNames;
  final VoidCallback? onManageBoard; // members, requests, settings
  final VoidCallback? onBack; // phones: back to the boards list
  final VoidCallback? onChanged; // tickets changed: counts in the sidebar
  final ValueChanged<TaskNotice>? onNotice; // a notification was picked from the bell

  const TicketsView({
    super.key,
    required this.scope,
    this.board,
    required this.team,
    required this.myBoards,
    required this.claude,
    this.firstNames = const [],
    this.onManageBoard,
    this.onBack,
    this.onChanged,
    this.onNotice,
  });

  @override
  State<TicketsView> createState() => _TicketsViewState();
}

class _TicketsViewState extends State<TicketsView> {
  final _search = TextEditingController();
  Timer? _debounce;

  /// Quick filter (one at a time, like Jira's): all | mine | overdue | blocked.
  String _view = 'all';

  /// People picked from the avatar row (empty = everyone).
  final Set<String> _people = {};

  List<Ticket> _tickets = [];
  Map<String, int> _counts = {};
  bool _loading = true;
  String? _error;
  bool _exporting = false;

  final _pages = PageController();
  int _page = 0; // phone: which column is showing

  /// 'board' (columns) or 'list' (a table), like Jira's Board and List tabs.
  /// Assigned by me opens as a list: it's a follow-up sheet more than a board.
  late String _tab = widget.scope == 'reported' ? 'list' : 'board';

  bool get _onBoard => widget.scope == 'board';

  /// People to pick from when assigning: on a board, its members first.
  List<TeamMember> get _team {
    final b = widget.board;
    if (b == null) return widget.team;
    final on = [for (final m in widget.team) if (m.boards.contains(b.id)) m];
    final off = [for (final m in widget.team) if (!m.boards.contains(b.id)) m];
    return [...on, ...off];
  }

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _debounce?.cancel();
    _search.dispose();
    _pages.dispose();
    super.dispose();
  }

  void _toast(String msg) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  String _msg(Object e) => friendlyError(e);

  // ── Data ──────────────────────────────────────────────────────────────────

  Future<void> _load() async {
    final q = _search.text;
    final view = _view;
    try {
      final (tickets, counts) =
          await VoiceAgentApi.tickets(view: view, q: q, scope: widget.scope, boardId: widget.board?.id);
      if (!mounted || q != _search.text || view != _view) return;
      setState(() {
        _tickets = tickets;
        _counts = counts;
        _error = null;
      });
    } catch (e) {
      if (mounted) setState(() => _error = _msg(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  void _onSearch(String _) {
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 300), _load);
    setState(() {});
  }

  void _setView(String v) {
    setState(() => _view = _view == v ? 'all' : v);
    _load();
  }

  void _clearFilters() {
    _search.clear();
    setState(() {
      _view = 'all';
      _people.clear();
    });
    _load();
  }

  bool get _filtered => _search.text.trim().isNotEmpty || _view != 'all' || _people.isNotEmpty;

  /// The tickets after the avatar filter (search and quick filters are done by the server).
  List<Ticket> get _shown =>
      _people.isEmpty ? _tickets : [for (final t in _tickets) if (_people.contains(t.assignee ?? '')) t];

  /// The people on the board, most tickets first, for the avatar row.
  List<String> get _assignees {
    final n = <String, int>{};
    for (final t in _tickets) {
      if (t.assignee != null) n[t.assignee!] = (n[t.assignee!] ?? 0) + 1;
    }
    return (n.keys.toList()..sort((a, b) => n[b]!.compareTo(n[a]!)));
  }

  Future<void> _create() async {
    final made = await createTicketsByVoice(context,
        team: widget.team,
        claude: widget.claude,
        people: widget.firstNames,
        boards: [for (final b in widget.myBoards) if (b.isMember) b],
        boardId: widget.board?.id);
    if (made == null || made.isEmpty) return;
    widget.onChanged?.call();
    _toast(made.length == 1
        ? '${made.first.key} created.'
        : '${made.length} tickets created: ${made.map((t) => t.key).join(', ')}.');
    if (_page != 0 && _pages.hasClients) _pages.jumpToPage(0); // new tickets land in To do
    _load();
  }

  /// Opens a ticket: over the board on big screens (like Jira's ticket window), full screen on phones.
  Future<void> _open(Ticket t) async {
    final size = MediaQuery.sizeOf(context);
    if (size.width >= 900) {
      await showDialog<bool>(
        context: context,
        builder: (_) => Dialog(
          insetPadding: const EdgeInsets.symmetric(horizontal: 32, vertical: 28),
          clipBehavior: Clip.antiAlias,
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
          child: SizedBox(
            width: size.width - 64 > 1180 ? 1180 : size.width - 64,
            height: size.height - 56,
            child: TicketDetailPage(ticketId: t.id, team: _team, inDialog: true),
          ),
        ),
      );
    } else {
      await Navigator.of(context).push<bool>(
        MaterialPageRoute(builder: (_) => TicketDetailPage(ticketId: t.id, team: _team)),
      );
    }
    _load();
  }

  /// Quick actions from a card's menu or its avatar.
  Future<void> _assign(Ticket t) async {
    final who = await pickAssignee(context, _team, current: t.assignee);
    if (who == null) return;
    await _quickEdit(t, {'assignee': who}, who.isEmpty ? '${t.key} is now unassigned.' : '${t.key} assigned to $who.');
  }

  Future<void> _setDeadline(Ticket t) async {
    final d = await pickDeadline(context,
        current: t.deadline, onClear: () => _quickEdit(t, {'deadline': null}, '${t.key} has no deadline now.'));
    if (d == null) return;
    await _quickEdit(t, {'deadline': isoDate(d)}, '${t.key} is due ${fmtDeadline(d)}.');
  }

  /// Puts a task on one of my boards, or takes it off (a direct task). Subtasks go with it.
  Future<void> _moveToBoard(Ticket t) async {
    final id = await pickBoard(context, widget.myBoards, current: t.boardId);
    if (id == null || id == (t.boardId ?? -1)) return;
    final name = id == -1 ? null : widget.myBoards.firstWhere((b) => b.id == id).name;
    await _quickEdit(t, {'board_id': id == -1 ? null : id},
        name == null ? '${t.key} is now a direct task.' : '${t.key} moved to $name.');
    widget.onChanged?.call();
  }

  Future<void> _quickEdit(Ticket t, Map<String, dynamic> changes, String done) async {
    try {
      await VoiceAgentApi.editTicket(t.id, changes);
      _toast(done);
      _load();
    } catch (e) {
      _toast(_msg(e));
    }
  }

  _CardActions get _actions => _CardActions(
        open: _open,
        move: _move,
        assign: _assign,
        deadline: _setDeadline,
        board: _moveToBoard,
        showBoard: !_onBoard,
      );

  /// Dragged to another column, or moved with the card's menu.
  Future<void> _move(Ticket t, String status) async {
    if (t.status == status) return;
    final before = _tickets;
    setState(() => _tickets = [for (final x in _tickets) x.id == t.id ? _withStatus(x, status) : x]);
    try {
      await VoiceAgentApi.editTicket(t.id, {'status': status});
      if (mounted) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(SnackBar(
            content: Text('${t.key} moved to ${ticketStatusStyle(status).label}.'),
            action: SnackBarAction(label: 'Undo', onPressed: () => _move(_withStatus(t, status), t.status)),
          ));
      }
      _load();
    } catch (e) {
      if (!mounted) return;
      setState(() => _tickets = before);
      _toast(_msg(e));
    }
  }

  static Ticket _withStatus(Ticket t, String status) => Ticket(
        id: t.id,
        key: t.key,
        title: t.title,
        details: t.details,
        assignee: t.assignee,
        assigneeUserId: t.assigneeUserId,
        deadline: t.deadline,
        status: status,
        priority: t.priority,
        progressPct: status == 'done' ? 100 : t.progressPct,
        blockers: t.blockers,
        overdue: status == 'done' ? false : t.overdue,
        parentId: t.parentId,
        parentKey: t.parentKey,
        subtasksDone: t.subtasksDone,
        subtasksTotal: t.subtasksTotal,
        boardId: t.boardId,
        boardName: t.boardName,
        attachmentsCount: t.attachmentsCount,
      );

  Future<void> _exportExcel() async {
    setState(() => _exporting = true);
    try {
      final (bytes, name) = await VoiceAgentApi.exportTickets(scope: widget.scope, boardId: widget.board?.id);
      downloadFileOnWeb(bytes, name, mime: kXlsxMime);
    } catch (e) {
      _toast(_msg(e));
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  // ── Layout ────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final phone = c.maxWidth < _kPhone;
      final empty = !_loading && _error == null && (_counts['all'] ?? 0) == 0 && !_filtered;
      Widget body;
      if (_loading) {
        body = const Center(child: CircularProgressIndicator());
      } else if (_error != null && _tickets.isEmpty) {
        body = _ErrorView(message: _error!, onRetry: _load);
      } else if (empty) {
        body = _onBoard
            ? _StartView(onCreate: _create, phone: phone, boardName: widget.board?.name)
            : _NothingYet(scope: widget.scope, onCreate: _create);
      } else {
        body = _tab == 'list' ? _listView(phone) : (phone ? _phoneBoard() : _wideBoard(c.maxWidth));
      }
      return Scaffold(
        backgroundColor: Colors.white,
        floatingActionButton: phone && !empty
            ? FloatingActionButton.extended(
                onPressed: _create,
                backgroundColor: kBrand,
                foregroundColor: Colors.white,
                icon: const Icon(Icons.mic_rounded),
                label: const Text('Create', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
              )
            : null,
        body: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          phone ? _phoneHeader(empty) : _wideHeader(empty),
          if (widget.scope == 'reported' && !empty && !_loading) _summaryStrip(phone),
          Expanded(child: body),
        ]),
      );
    });
  }

  // ── Headers ───────────────────────────────────────────────────────────────

  Widget _wideHeader(bool empty) {
    return Container(
      padding: const EdgeInsets.fromLTRB(28, 18, 28, 14),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(crossAxisAlignment: CrossAxisAlignment.end, children: [
          Expanded(child: _title(phone: false)),
          if (_onBoard && widget.board != null) ...[_membersButton(phone: false), const SizedBox(width: 10)],
          if (widget.onNotice != null) ...[NotificationBell(onOpen: widget.onNotice!), const SizedBox(width: 6)],
          _excelButton(phone: false),
          const SizedBox(width: 10),
          SizedBox(
            height: 44,
            child: FilledButton.icon(
              onPressed: _create,
              style: FilledButton.styleFrom(
                backgroundColor: kBrand,
                padding: const EdgeInsets.symmetric(horizontal: 20),
                textStyle: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700),
              ),
              icon: const Icon(Icons.mic_rounded, size: 20),
              label: const Text('Create'),
            ),
          ),
        ]),
        if (!empty) ...[
          const SizedBox(height: 8),
          _ViewTabs(tab: _tab, onTab: (v) => setState(() => _tab = v)),
          const SizedBox(height: 14),
          Wrap(spacing: 10, runSpacing: 10, crossAxisAlignment: WrapCrossAlignment.center, children: [
            SizedBox(width: 280, child: _searchField()),
            if (_assignees.isNotEmpty) _avatarFilter(),
            ..._quickFilters(),
            if (_filtered)
              TextButton(onPressed: _clearFilters, child: const Text('Clear filters', style: TextStyle(fontSize: 14))),
          ]),
        ],
      ]),
    );
  }

  Widget _phoneHeader(bool empty) {
    return Container(
      color: Colors.white,
      padding: const EdgeInsets.fromLTRB(16, 12, 8, 8),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          if (widget.onBack != null)
            IconButton(tooltip: 'Boards', icon: const Icon(Icons.arrow_back_rounded), onPressed: widget.onBack),
          Expanded(child: _title(phone: true)),
          if (_onBoard && widget.board != null) _membersButton(phone: true),
          if (widget.onNotice != null) NotificationBell(onOpen: widget.onNotice!),
          if (!empty) _excelButton(phone: true),
        ]),
        if (!empty) ...[
          _ViewTabs(tab: _tab, onTab: (v) => setState(() => _tab = v)),
          const SizedBox(height: 10),
          Padding(padding: const EdgeInsets.only(right: 8), child: _searchField()),
          const SizedBox(height: 10),
          SizedBox(
            height: 40,
            child: ListView(scrollDirection: Axis.horizontal, children: [
              ..._quickFilters().expand((w) => [w, const SizedBox(width: 8)]),
              if (_assignees.isNotEmpty) _avatarFilter(),
              if (_filtered) TextButton(onPressed: _clearFilters, child: const Text('Clear')),
            ]),
          ),
        ],
      ]),
    );
  }

  String get _heading => switch (widget.scope) {
        'mine' => 'My tasks',
        'reported' => 'Assigned by me',
        _ => widget.board?.name ?? 'Board',
      };

  String get _subheading => switch (widget.scope) {
        'mine' => 'Everything assigned to you, on every board, and direct tasks',
        'reported' => 'Tasks you gave others, and where each one stands',
        _ => [
            widget.board?.isProject == true ? 'Project board' : 'Team board',
            if (widget.board?.projectName != null) widget.board!.projectName!,
            widget.board?.isListed == true ? 'Listed' : 'Hidden',
          ].join(' · '),
      };

  Widget _title({required bool phone}) {
    return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
      Row(children: [
        if (_onBoard)
          Padding(
            padding: const EdgeInsets.only(right: 10),
            child: BoardIcon(project: widget.board?.isProject == true, size: phone ? 30 : 36),
          ),
        Flexible(
          child: Text(_heading,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: phone ? 22 : 26, fontWeight: FontWeight.w700, color: kInk)),
        ),
        if (!phone && widget.claude) ...[
          const SizedBox(width: 12),
          const Tooltip(
            message: 'What you say is understood and rephrased by Claude.',
            child: Pill('Claude AI', fg: Color(0xFF1E7B34), bg: Color(0xFFDDF3E2), icon: Icons.auto_awesome),
          ),
        ],
      ]),
      const SizedBox(height: 3),
      Text(_subheading,
          maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 13, color: Colors.grey.shade600)),
    ]);
  }

  /// The board's people: avatars, and a red count of requests to join for managers.
  Widget _membersButton({required bool phone}) {
    final b = widget.board!;
    final names = b.memberNames.take(4).toList();
    final badge = b.isManager && b.pendingRequests > 0
        ? Positioned(
            right: -4,
            top: -6,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
              decoration: BoxDecoration(color: _kRed, borderRadius: BorderRadius.circular(10)),
              child: Text('${b.pendingRequests}',
                  style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: Colors.white)),
            ),
          )
        : null;
    final button = phone
        ? IconButton(tooltip: 'Members', icon: const Icon(Icons.group_outlined), onPressed: widget.onManageBoard)
        : SizedBox(
            height: 44,
            child: OutlinedButton(
              onPressed: widget.onManageBoard,
              style: OutlinedButton.styleFrom(
                side: BorderSide(color: Colors.grey.shade300),
                padding: const EdgeInsets.symmetric(horizontal: 12),
              ),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                SizedBox(
                  width: 22.0 * names.length + 8,
                  height: 30,
                  child: Stack(children: [
                    for (var i = 0; i < names.length; i++)
                      Positioned(
                        left: 22.0 * i,
                        child: Container(
                          decoration: BoxDecoration(shape: BoxShape.circle, border: Border.all(color: Colors.white, width: 2)),
                          child: Avatar(names.elementAt(i), size: 28),
                        ),
                      ),
                  ]),
                ),
                const SizedBox(width: 6),
                Text(b.isManager ? 'Members & settings' : '${b.memberCount} members',
                    style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: kInk)),
              ]),
            ),
          );
    return badge == null ? button : Stack(clipBehavior: Clip.none, children: [button, badge]);
  }

  /// Assigned by me: how the tasks you gave out stand, at a glance. Tapping one filters.
  Widget _summaryStrip(bool phone) {
    Widget box(String label, int n, Color color, {VoidCallback? onTap, bool on = false}) => InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(10),
          child: Container(
            width: phone ? 112 : 150,
            padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
            decoration: BoxDecoration(
              color: on ? color.withValues(alpha: 0.10) : Colors.white,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: on ? color : Colors.grey.shade300),
            ),
            child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                mainAxisAlignment: MainAxisAlignment.center,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text('$n', style: TextStyle(fontSize: 22, height: 1.15, fontWeight: FontWeight.w700, color: color)),
                  const SizedBox(height: 2),
                  Text(label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 13, height: 1.2, color: Colors.grey.shade700)),
                ]),
          ),
        );
    final c = _counts;
    final items = [
      for (final st in kTicketStatuses) box(ticketStatusStyle(st).label, c['status_$st'] ?? 0, ticketStatusStyle(st).fg),
      box('Overdue', c['overdue'] ?? 0, _kRed, onTap: () => _setView('overdue'), on: _view == 'overdue'),
      box('Blocked', c['blocked'] ?? 0, _kRed, onTap: () => _setView('blocked'), on: _view == 'blocked'),
    ];
    // No fixed height: the boxes take the height their number and label need.
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      padding: EdgeInsets.fromLTRB(phone ? 16 : 28, 0, phone ? 16 : 28, 12),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        for (var i = 0; i < items.length; i++) ...[
          if (i > 0) const SizedBox(width: 10),
          items.elementAt(i),
        ],
      ]),
    );
  }

  Widget _excelButton({required bool phone}) {
    final icon = _exporting
        ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
        : const Icon(Icons.download_rounded, size: 20);
    if (phone) {
      return IconButton(
        tooltip: 'Download all tickets (Excel)',
        onPressed: _exporting ? null : _exportExcel,
        icon: icon,
        color: const Color(0xFF1D6F42),
      );
    }
    return SizedBox(
      height: 44,
      child: OutlinedButton.icon(
        onPressed: _exporting ? null : _exportExcel,
        style: OutlinedButton.styleFrom(
          foregroundColor: const Color(0xFF1D6F42),
          side: BorderSide(color: Colors.grey.shade300),
          padding: const EdgeInsets.symmetric(horizontal: 16),
          textStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
        ),
        icon: icon,
        label: const Text('Download Excel'),
      ),
    );
  }

  Widget _searchField() {
    return SizedBox(
      height: 42,
      child: TextField(
        controller: _search,
        onChanged: _onSearch,
        style: const TextStyle(fontSize: 15),
        textAlignVertical: TextAlignVertical.center,
        decoration: InputDecoration(
          hintText: 'Search board',
          prefixIcon: const Icon(Icons.search, size: 20),
          suffixIcon: _search.text.isEmpty
              ? null
              : IconButton(
                  tooltip: 'Clear',
                  icon: const Icon(Icons.close, size: 18),
                  onPressed: () {
                    _search.clear();
                    _onSearch('');
                  },
                ),
          isDense: true,
          filled: true,
          fillColor: Colors.white,
          contentPadding: EdgeInsets.zero,
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(8), borderSide: BorderSide(color: Colors.grey.shade400)),
          enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(8), borderSide: BorderSide(color: Colors.grey.shade400)),
        ),
      ),
    );
  }

  List<Widget> _quickFilters() {
    Widget chip(String id, String label, IconData icon, {bool warn = false}) {
      final on = _view == id;
      final n = _counts[id];
      return FilterChip(
        selected: on,
        showCheckmark: false,
        onSelected: (_) => _setView(id),
        avatar: Icon(icon, size: 18, color: on ? kBrand : (warn && (n ?? 0) > 0 ? _kRed : Colors.grey.shade700)),
        label: Text(n == null || id == 'mine' ? label : '$label  $n'),
        labelStyle: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: on ? kBrand : kInk),
        selectedColor: kBrand.withValues(alpha: 0.10),
        backgroundColor: Colors.white,
        side: BorderSide(color: on ? kBrand.withValues(alpha: 0.5) : Colors.grey.shade300),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
      );
    }

    return [
      if (_onBoard) chip('mine', 'Only my tickets', Icons.person_outline),
      chip('overdue', 'Overdue', Icons.warning_amber_rounded, warn: true),
      chip('blocked', 'Blocked', Icons.block_outlined, warn: true),
    ];
  }

  /// Jira's row of people: tap one or more to see only their tickets.
  Widget _avatarFilter() {
    final people = _assignees.take(6).toList();
    final more = _assignees.length - people.length;
    return Row(mainAxisSize: MainAxisSize.min, children: [
      for (final p in people)
        Padding(
          padding: const EdgeInsets.only(right: 2),
          child: Tooltip(
            message: p,
            child: InkWell(
              customBorder: const CircleBorder(),
              onTap: () => setState(() => _people.contains(p) ? _people.remove(p) : _people.add(p)),
              child: Container(
                padding: const EdgeInsets.all(2),
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  border: Border.all(color: _people.contains(p) ? kBrand : Colors.transparent, width: 2),
                ),
                child: Avatar(p, size: 32),
              ),
            ),
          ),
        ),
      if (more > 0)
        Container(
          width: 32,
          height: 32,
          alignment: Alignment.center,
          decoration: BoxDecoration(color: Colors.grey.shade200, shape: BoxShape.circle),
          child: Text('+$more', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
        ),
    ]);
  }

  // ── Boards ────────────────────────────────────────────────────────────────

  List<Ticket> _inColumn(String status) => [for (final t in _shown) if (t.status == status) t];

  /// Desktop and tablet: the four columns share the width and grow with their cards; the page
  /// scrolls down, and sideways only when the screen is too narrow for four.
  Widget _wideBoard(double width) {
    const pad = 28.0, gap = 14.0;
    final fit = (width - pad * 2 - gap * 3) / 4;
    final col = fit.clamp(_kMinColumn, _kMaxColumn).toDouble();
    final columns = Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
      for (var i = 0; i < kTicketStatuses.length; i++) ...[
        if (i > 0) const SizedBox(width: gap),
        SizedBox(
          width: col,
          child: _BoardColumn(
            status: kTicketStatuses[i],
            tickets: _inColumn(kTicketStatuses[i]),
            actions: _actions,
            onCreate: kTicketStatuses[i] == 'todo' ? _create : null,
            dragByLongPress: false,
          ),
        ),
      ],
    ]);
    return RefreshIndicator(
      onRefresh: _load,
      child: SingleChildScrollView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(pad, 4, pad, 40),
        child: fit >= _kMinColumn
            ? columns
            : SingleChildScrollView(scrollDirection: Axis.horizontal, child: columns),
      ),
    );
  }

  /// Jira's List view: one row per ticket. Status, assignee and deadline change right in the row.
  Widget _listView(bool phone) {
    final rows = _shown;
    if (rows.isEmpty) return const _EmptyColumn(status: 'all', filtered: true);
    final a = _actions;
    if (phone) {
      return RefreshIndicator(
        onRefresh: _load,
        child: ListView.separated(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.only(bottom: 96),
          itemCount: rows.length,
          separatorBuilder: (_, _) => Divider(height: 1, color: Colors.grey.shade200),
          itemBuilder: (_, i) {
            final t = rows[i];
            return InkWell(
              onTap: () => a.open(t),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(16, 12, 8, 12),
                child: Row(children: [
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(t.title, maxLines: 2, overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w500, color: kInk)),
                      const SizedBox(height: 6),
                      Wrap(spacing: 8, runSpacing: 4, crossAxisAlignment: WrapCrossAlignment.center, children: [
                        Text(t.key, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: Colors.grey.shade600)),
                        if (!_onBoard) BoardTag(t.boardName),
                        _StatusButton(ticket: t, onMove: a.move),
                        if (t.deadline != null)
                          Text(fmtDeadline(t.deadline!),
                              style: TextStyle(fontSize: 13, color: t.overdue ? _kRed : Colors.grey.shade700,
                                  fontWeight: t.overdue ? FontWeight.w700 : FontWeight.w400)),
                        if (t.isBlocked) const Icon(Icons.block, size: 16, color: _kRed),
                      ]),
                    ]),
                  ),
                  IconButton(onPressed: () => a.assign(t), icon: Avatar(t.assignee, size: 32), tooltip: t.assignee ?? 'Assign'),
                ]),
              ),
            );
          },
        ),
      );
    }
    final head = TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: Colors.grey.shade600, letterSpacing: 0.3);
    Widget cell(Widget child, {int flex = 0, double? width}) =>
        flex > 0 ? Expanded(flex: flex, child: child) : SizedBox(width: width, child: child);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(28, 4, 28, 40),
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
            decoration: BoxDecoration(border: Border(bottom: BorderSide(color: Colors.grey.shade300, width: 1.5))),
            child: Row(children: [
              cell(Text('KEY', style: head), width: 80),
              cell(Text('TASK', style: head), flex: 5),
              if (!_onBoard) cell(Text('BOARD', style: head), width: 170),
              cell(Text('STATUS', style: head), width: 150),
              cell(Text('ASSIGNEE', style: head), width: 190),
              cell(Text('DEADLINE', style: head), width: 140),
              cell(Text('PRIORITY', style: head), width: 100),
            ]),
          ),
          for (final t in rows)
            InkWell(
              onTap: () => a.open(t),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                decoration: BoxDecoration(border: Border(bottom: BorderSide(color: Colors.grey.shade200))),
                child: Row(children: [
                  cell(Row(children: [
                    Icon(t.isSubtask ? Icons.subdirectory_arrow_right_rounded : Icons.bookmark_border_rounded,
                        size: 16, color: t.isSubtask ? kBrand : const Color(0xFF4C9A2A)),
                    const SizedBox(width: 4),
                    Text(t.key, style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: Colors.grey.shade700)),
                  ]), width: 80),
                  cell(Row(children: [
                    Flexible(
                      child: Text(t.title, maxLines: 1, overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 15, color: kInk)),
                    ),
                    if (t.isBlocked) ...[
                      const SizedBox(width: 8),
                      Tooltip(message: 'Blocked: ${t.blockers}', child: const Icon(Icons.block, size: 16, color: _kRed)),
                    ],
                    if (t.subtasksTotal > 0) ...[
                      const SizedBox(width: 8),
                      Text('${t.subtasksDone}/${t.subtasksTotal}', style: TextStyle(fontSize: 12.5, color: Colors.grey.shade600)),
                    ],
                    if (t.attachmentsCount > 0) ...[
                      const SizedBox(width: 8),
                      Icon(Icons.attach_file_rounded, size: 15, color: Colors.grey.shade600),
                      Text('${t.attachmentsCount}', style: TextStyle(fontSize: 12.5, color: Colors.grey.shade600)),
                    ],
                  ]), flex: 5),
                  if (!_onBoard) cell(Align(alignment: Alignment.centerLeft, child: BoardTag(t.boardName)), width: 170),
                  cell(Align(alignment: Alignment.centerLeft, child: _StatusButton(ticket: t, onMove: a.move)), width: 150),
                  cell(
                    InkWell(
                      onTap: () => a.assign(t),
                      borderRadius: BorderRadius.circular(6),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(vertical: 4),
                        child: Row(children: [
                          Avatar(t.assignee, size: 26),
                          const SizedBox(width: 8),
                          Flexible(
                            child: Text(t.assignee ?? 'Unassigned', maxLines: 1, overflow: TextOverflow.ellipsis,
                                style: TextStyle(fontSize: 14, color: t.assignee == null ? Colors.grey.shade500 : kInk)),
                          ),
                        ]),
                      ),
                    ),
                    width: 190,
                  ),
                  cell(
                    InkWell(
                      onTap: () => a.deadline(t),
                      borderRadius: BorderRadius.circular(6),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(vertical: 6),
                        child: Text(t.deadline == null ? 'Set date' : fmtDeadline(t.deadline!),
                            style: TextStyle(
                              fontSize: 14,
                              color: t.deadline == null ? Colors.grey.shade500 : (t.overdue ? _kRed : kInk),
                              fontWeight: t.overdue ? FontWeight.w700 : FontWeight.w400,
                            )),
                      ),
                    ),
                    width: 140,
                  ),
                  cell(
                    priorityStyle(t.priority) == null
                        ? Text('—', style: TextStyle(color: Colors.grey.shade400))
                        : Row(children: [
                            Icon(priorityStyle(t.priority)!.icon, size: 20, color: priorityStyle(t.priority)!.color),
                            const SizedBox(width: 4),
                            Text(priorityStyle(t.priority)!.label, style: const TextStyle(fontSize: 13.5)),
                          ]),
                    width: 100,
                  ),
                ]),
              ),
            ),
        ],
      ),
    );
  }

  /// Phones: status tabs on top, one column per page (swipe or tap a tab).
  Widget _phoneBoard() {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Container(
        decoration: BoxDecoration(border: Border(bottom: BorderSide(color: Colors.grey.shade200))),
        height: 48,
        child: ListView(
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.symmetric(horizontal: 8),
          children: [
            for (var i = 0; i < kTicketStatuses.length; i++)
              _StatusTab(
                status: kTicketStatuses[i],
                count: _inColumn(kTicketStatuses[i]).length,
                selected: _page == i,
                onTap: () => _pages.animateToPage(i, duration: const Duration(milliseconds: 250), curve: Curves.easeOut),
              ),
          ],
        ),
      ),
      Expanded(
        child: PageView(
          controller: _pages,
          onPageChanged: (i) => setState(() => _page = i),
          children: [
            for (final s in kTicketStatuses)
              RefreshIndicator(
                onRefresh: _load,
                child: ListView(
                  physics: const AlwaysScrollableScrollPhysics(),
                  padding: const EdgeInsets.fromLTRB(12, 12, 12, 96), // room for the Create button
                  children: [
                    if (_inColumn(s).isEmpty)
                      _EmptyColumn(status: s, filtered: _filtered)
                    else
                      for (final t in _inColumn(s))
                        Padding(
                          padding: const EdgeInsets.only(bottom: 10),
                          child: TicketCard(ticket: t, actions: _actions, large: true),
                        ),
                  ],
                ),
              ),
          ],
        ),
      ),
    ]);
  }
}

// ─── Pieces ──────────────────────────────────────────────────────────────────

class _StatusTab extends StatelessWidget {
  final String status;
  final int count;
  final bool selected;
  final VoidCallback onTap;
  const _StatusTab({required this.status, required this.count, required this.selected, required this.onTap});

  @override
  Widget build(BuildContext context) {
    final s = ticketStatusStyle(status);
    return InkWell(
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 14),
        alignment: Alignment.center,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: selected ? kBrand : Colors.transparent, width: 3)),
        ),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Text(s.label,
              style: TextStyle(fontSize: 15, fontWeight: selected ? FontWeight.w700 : FontWeight.w500, color: selected ? kBrand : kInk)),
          const SizedBox(width: 6),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
            decoration: BoxDecoration(color: selected ? kBrand.withValues(alpha: 0.12) : Colors.grey.shade200, borderRadius: BorderRadius.circular(10)),
            child: Text('$count', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: selected ? kBrand : Colors.grey.shade700)),
          ),
        ]),
      ),
    );
  }
}

class _BoardColumn extends StatelessWidget {
  final String status;
  final List<Ticket> tickets;
  final _CardActions actions;
  final VoidCallback? onCreate;
  final bool dragByLongPress;

  const _BoardColumn({
    required this.status,
    required this.tickets,
    required this.actions,
    required this.onCreate,
    required this.dragByLongPress,
  });

  @override
  Widget build(BuildContext context) {
    final style = ticketStatusStyle(status);
    return DragTarget<Ticket>(
      onWillAcceptWithDetails: (d) => d.data.status != status,
      onAcceptWithDetails: (d) => actions.move(d.data, status),
      builder: (context, candidates, _) {
        final hovering = candidates.isNotEmpty;
        return AnimatedContainer(
          duration: const Duration(milliseconds: 120),
          constraints: const BoxConstraints(minHeight: 140), // room to drop on, even when empty
          padding: const EdgeInsets.fromLTRB(8, 0, 8, 8),
          decoration: BoxDecoration(
            color: hovering ? style.bg : _kColumnBg,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: hovering ? style.fg.withValues(alpha: 0.6) : Colors.transparent, width: 2),
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(6, 14, 6, 12),
              child: Row(children: [
                Text(style.label, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: kInk)),
                const SizedBox(width: 8),
                Text('${tickets.length}', style: TextStyle(fontSize: 15, color: Colors.grey.shade600)),
                const Spacer(),
                if (status == 'done' && tickets.isNotEmpty) const Icon(Icons.check_rounded, size: 18, color: Color(0xFF1E7B34)),
              ]),
            ),
            for (final t in tickets)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: _Draggable(ticket: t, longPress: dragByLongPress, actions: actions),
              ),
            if (tickets.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 18),
                child: Text(hovering ? 'Drop here' : 'No tickets',
                    textAlign: TextAlign.center, style: TextStyle(fontSize: 14, color: Colors.grey.shade500)),
              ),
            if (onCreate != null)
              _AddButton(onTap: onCreate!),
          ]),
        );
      },
    );
  }
}

class _AddButton extends StatelessWidget {
  final VoidCallback onTap;
  const _AddButton({required this.onTap});

  @override
  Widget build(BuildContext context) => InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(8),
        child: Container(
          height: 40,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(8),
            border: Border.all(color: Colors.grey.shade300),
          ),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            Icon(Icons.add, size: 20, color: Colors.grey.shade700),
            const SizedBox(width: 6),
            Text('Create', style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: Colors.grey.shade700)),
          ]),
        ),
      );
}

class _Draggable extends StatelessWidget {
  final Ticket ticket;
  final bool longPress;
  final _CardActions actions;
  const _Draggable({required this.ticket, required this.longPress, required this.actions});

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final card = TicketCard(ticket: ticket, actions: actions);
      final feedback = Material(
        color: Colors.transparent,
        child: SizedBox(
          width: c.maxWidth,
          child: Transform.rotate(angle: 0.025, child: TicketCard(ticket: ticket, lifted: true)),
        ),
      );
      final placeholder = Opacity(opacity: 0.3, child: card);
      return longPress
          ? LongPressDraggable<Ticket>(data: ticket, feedback: feedback, childWhenDragging: placeholder, child: card)
          : Draggable<Ticket>(data: ticket, feedback: feedback, childWhenDragging: placeholder, child: card);
    });
  }
}

/// A ticket on the board, like Jira's card: the title, then flags, then the key, priority and
/// assignee; "Subtasks 1/3" when it has any. The ⋯ menu moves it without dragging.
class TicketCard extends StatelessWidget {
  final Ticket ticket;
  final _CardActions? actions; // null on the copy that follows the pointer while dragging
  final bool lifted;
  final bool large; // phones: bigger text and touch targets
  const TicketCard({super.key, required this.ticket, this.actions, this.lifted = false, this.large = false});

  @override
  Widget build(BuildContext context) {
    final t = ticket;
    final a = actions;
    final onTap = a == null ? null : () => a.open(t);
    final p = priorityStyle(t.priority);
    return Material(
      color: Colors.white,
      elevation: lifted ? 8 : 0,
      shadowColor: Colors.black26,
      borderRadius: BorderRadius.circular(10),
      child: InkWell(
        borderRadius: BorderRadius.circular(10),
        onTap: onTap,
        child: Container(
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: t.overdue ? const Color(0xFFFDA29B) : Colors.grey.shade300),
            boxShadow: lifted ? null : [BoxShadow(color: Colors.black.withValues(alpha: 0.05), blurRadius: 3, offset: const Offset(0, 1))],
          ),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Padding(
              padding: EdgeInsets.fromLTRB(16, 14, a == null ? 16 : 4, 14),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      if (a?.showBoard == true)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 6),
                          child: BoardTag(t.boardName),
                        ),
                      if (t.isSubtask)
                        Padding(
                          padding: const EdgeInsets.only(bottom: 4),
                          child: Text('Subtask of ${t.parentKey}', style: TextStyle(fontSize: 12.5, color: Colors.grey.shade600)),
                        ),
                      Text(
                        t.title,
                        maxLines: 3,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: large ? 17 : 15.5,
                          height: 1.35,
                          fontWeight: FontWeight.w500,
                          color: t.isDone ? Colors.grey.shade600 : kInk,
                        ),
                      ),
                    ]),
                  ),
                  if (a != null) _CardMenu(ticket: t, actions: a),
                ]),
                if (t.isBlocked || t.deadline != null) ...[
                  const SizedBox(height: 10),
                  Padding(
                    padding: EdgeInsets.only(right: a == null ? 0 : 12),
                    child: Wrap(spacing: 6, runSpacing: 6, children: [
                      if (t.isBlocked) _Tag('Blocked', icon: Icons.block, fg: _kRed, bg: const Color(0xFFFDE2E2), tip: t.blockers),
                      if (t.deadline != null)
                        _Tag(
                          t.overdue ? 'Overdue · ${fmtDeadline(t.deadline!)}' : fmtDeadline(t.deadline!),
                          icon: t.overdue ? Icons.warning_amber_rounded : Icons.event_outlined,
                          fg: t.overdue ? _kRed : Colors.grey.shade800,
                          bg: t.overdue ? const Color(0xFFFDE2E2) : Colors.grey.shade100,
                        ),
                    ]),
                  ),
                ],
                const SizedBox(height: 12),
                Padding(
                  padding: EdgeInsets.only(right: a == null ? 0 : 12),
                  child: Row(children: [
                    Icon(t.isSubtask ? Icons.subdirectory_arrow_right_rounded : Icons.bookmark_border_rounded,
                        size: 18, color: t.isSubtask ? kBrand : const Color(0xFF4C9A2A)),
                    const SizedBox(width: 4),
                    Text(t.key, style: TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: Colors.grey.shade700)),
                    if (t.attachmentsCount > 0) ...[
                      const SizedBox(width: 10),
                      Tooltip(
                        message: t.attachmentsCount == 1 ? '1 file attached' : '${t.attachmentsCount} files attached',
                        child: Row(mainAxisSize: MainAxisSize.min, children: [
                          Icon(Icons.attach_file_rounded, size: 16, color: Colors.grey.shade600),
                          Text('${t.attachmentsCount}', style: TextStyle(fontSize: 13, color: Colors.grey.shade600)),
                        ]),
                      ),
                    ],
                    const Spacer(),
                    if (t.isDone) ...[
                      const Icon(Icons.check_rounded, size: 20, color: Color(0xFF1E7B34)),
                      const SizedBox(width: 8),
                    ] else if ((t.progressPct ?? 0) > 0) ...[
                      Text('${t.progressPct}%', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: Colors.grey.shade600)),
                      const SizedBox(width: 10),
                    ],
                    if (p != null) ...[
                      Tooltip(message: '${p.label} priority', child: Icon(p.icon, size: 22, color: p.color)),
                      const SizedBox(width: 8),
                    ],
                    Tooltip(
                      message: a == null ? (t.assignee ?? 'Unassigned') : '${t.assignee ?? 'Unassigned'} · tap to change',
                      child: InkWell(
                        customBorder: const CircleBorder(),
                        onTap: a == null ? null : () => a.assign(t),
                        child: t.assignee == null
                            ? Container(
                                width: 30,
                                height: 30,
                                decoration: BoxDecoration(
                                  shape: BoxShape.circle,
                                  border: Border.all(color: Colors.grey.shade400),
                                ),
                                child: Icon(Icons.person_add_alt_1_outlined, size: 16, color: Colors.grey.shade600),
                              )
                            : Avatar(t.assignee, size: 30),
                      ),
                    ),
                  ]),
                ),
              ]),
            ),
            if (t.subtasksTotal > 0)
              Container(
                padding: const EdgeInsets.fromLTRB(16, 10, 16, 10),
                decoration: BoxDecoration(border: Border(top: BorderSide(color: Colors.grey.shade200))),
                child: Row(children: [
                  Icon(Icons.account_tree_outlined, size: 17, color: Colors.grey.shade700),
                  const SizedBox(width: 8),
                  Text('Subtasks', style: TextStyle(fontSize: 14, color: Colors.grey.shade800)),
                  const SizedBox(width: 8),
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                    decoration: BoxDecoration(color: Colors.grey.shade100, borderRadius: BorderRadius.circular(4)),
                    child: Text('${t.subtasksDone}/${t.subtasksTotal}',
                        style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: Colors.grey.shade800)),
                  ),
                  const Spacer(),
                  Icon(Icons.chevron_right, size: 20, color: Colors.grey.shade500),
                ]),
              ),
          ]),
        ),
      ),
    );
  }
}

class _Tag extends StatelessWidget {
  final String text;
  final IconData icon;
  final Color fg;
  final Color bg;
  final String? tip;
  const _Tag(this.text, {required this.icon, required this.fg, required this.bg, this.tip});

  @override
  Widget build(BuildContext context) {
    final tag = Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(6)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(icon, size: 14, color: fg),
        const SizedBox(width: 4),
        Text(text, style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: fg)),
      ]),
    );
    return tip == null ? tag : Tooltip(message: tip!, child: tag);
  }
}

/// What a card can do, from its menu, its avatar or a drag.
class _CardActions {
  final ValueChanged<Ticket> open;
  final void Function(Ticket, String) move;
  final ValueChanged<Ticket> assign;
  final ValueChanged<Ticket> deadline;
  final ValueChanged<Ticket> board; // move to another board, or off boards
  final bool showBoard; // My tasks / Assigned by me: say which board each ticket is on
  const _CardActions(
      {required this.open,
      required this.move,
      required this.assign,
      required this.deadline,
      required this.board,
      this.showBoard = false});
}

/// ⋯ on a card: open it, move it, assign it or set its deadline, without dragging.
class _CardMenu extends StatelessWidget {
  final Ticket ticket;
  final _CardActions actions;
  const _CardMenu({required this.ticket, required this.actions});

  @override
  Widget build(BuildContext context) {
    final t = ticket;
    Widget row(IconData icon, String label, {Color? color}) => Row(children: [
          Icon(icon, size: 20, color: color ?? Colors.grey.shade700),
          const SizedBox(width: 12),
          Text(label, style: const TextStyle(fontSize: 15)),
        ]);
    return PopupMenuButton<String>(
      tooltip: 'Actions',
      icon: Icon(Icons.more_horiz_rounded, color: Colors.grey.shade600),
      padding: EdgeInsets.zero,
      onSelected: (v) {
        switch (v) {
          case 'open':
            actions.open(t);
          case 'assign':
            actions.assign(t);
          case 'deadline':
            actions.deadline(t);
          case 'board':
            actions.board(t);
          default:
            actions.move(t, v);
        }
      },
      itemBuilder: (_) => [
        PopupMenuItem<String>(value: 'open', child: row(Icons.open_in_new_rounded, 'Open')),
        PopupMenuItem<String>(value: 'assign', child: row(Icons.person_outline, 'Assign…')),
        PopupMenuItem<String>(value: 'deadline', child: row(Icons.event_outlined, 'Set deadline…')),
        if (!t.isSubtask) PopupMenuItem<String>(value: 'board', child: row(Icons.view_kanban_outlined, 'Move to board…')),
        const PopupMenuDivider(),
        PopupMenuItem<String>(
          enabled: false,
          height: 32,
          child: Text('Move to', style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: Colors.grey.shade600)),
        ),
        for (final s in kTicketStatuses)
          if (s != t.status)
            PopupMenuItem<String>(
              value: s,
              child: Row(children: [
                Container(width: 10, height: 10, decoration: BoxDecoration(color: ticketStatusStyle(s).fg, shape: BoxShape.circle)),
                const SizedBox(width: 14),
                Text(ticketStatusStyle(s).label, style: const TextStyle(fontSize: 15)),
              ]),
            ),
      ],
    );
  }
}

/// The status as a coloured button with a menu, as in Jira's list.
class _StatusButton extends StatelessWidget {
  final Ticket ticket;
  final void Function(Ticket, String) onMove;
  const _StatusButton({required this.ticket, required this.onMove});

  @override
  Widget build(BuildContext context) {
    final st = ticketStatusStyle(ticket.status);
    return PopupMenuButton<String>(
      tooltip: 'Change status',
      onSelected: (v) => onMove(ticket, v),
      itemBuilder: (_) => [
        for (final s in kTicketStatuses)
          PopupMenuItem<String>(
            value: s,
            enabled: s != ticket.status,
            child: Row(children: [
              Container(width: 10, height: 10, decoration: BoxDecoration(color: ticketStatusStyle(s).fg, shape: BoxShape.circle)),
              const SizedBox(width: 12),
              Text(ticketStatusStyle(s).label, style: const TextStyle(fontSize: 15)),
            ]),
          ),
      ],
      child: Container(
        padding: const EdgeInsets.fromLTRB(10, 4, 4, 4),
        decoration: BoxDecoration(color: st.bg, borderRadius: BorderRadius.circular(6)),
        child: Row(mainAxisSize: MainAxisSize.min, children: [
          Text(st.label.toUpperCase(), style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: st.fg)),
          Icon(Icons.keyboard_arrow_down_rounded, size: 18, color: st.fg),
        ]),
      ),
    );
  }
}

/// Board | List, like the tabs above Jira's board.
class _ViewTabs extends StatelessWidget {
  final String tab;
  final ValueChanged<String> onTab;
  const _ViewTabs({required this.tab, required this.onTab});

  @override
  Widget build(BuildContext context) {
    Widget item(String id, String label, IconData icon) {
      final on = tab == id;
      return InkWell(
        onTap: () => onTab(id),
        child: Container(
          padding: const EdgeInsets.fromLTRB(4, 10, 4, 8),
          margin: const EdgeInsets.only(right: 22),
          decoration: BoxDecoration(border: Border(bottom: BorderSide(color: on ? kBrand : Colors.transparent, width: 2.5))),
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            Icon(icon, size: 19, color: on ? kBrand : Colors.grey.shade700),
            const SizedBox(width: 6),
            Text(label, style: TextStyle(fontSize: 15, fontWeight: on ? FontWeight.w700 : FontWeight.w500, color: on ? kBrand : kInk)),
          ]),
        ),
      );
    }

    return Container(
      decoration: BoxDecoration(border: Border(bottom: BorderSide(color: Colors.grey.shade200))),
      child: Row(children: [
        item('board', 'Board', Icons.view_kanban_outlined),
        item('list', 'List', Icons.format_list_bulleted_rounded),
      ]),
    );
  }
}

class _EmptyColumn extends StatelessWidget {
  final String status;
  final bool filtered;
  const _EmptyColumn({required this.status, required this.filtered});

  @override
  Widget build(BuildContext context) {
    final text = filtered
        ? 'Nothing here matches the filters.'
        : switch (status) {
            'todo' => 'Nothing waiting to start. Tap Create and say what needs doing.',
            'in_progress' => 'Nothing being worked on right now.',
            'in_review' => 'Nothing waiting for review.',
            _ => 'Nothing finished yet.',
          };
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 60, horizontal: 24),
      child: Column(children: [
        Icon(Icons.inbox_outlined, size: 44, color: Colors.grey.shade400),
        const SizedBox(height: 12),
        Text(text, textAlign: TextAlign.center, style: TextStyle(fontSize: 15, height: 1.4, color: Colors.grey.shade600)),
      ]),
    );
  }
}

/// Before the first ticket: what this is and one big button.
class _StartView extends StatelessWidget {
  final VoidCallback onCreate;
  final bool phone;
  final String? boardName;
  const _StartView({required this.onCreate, required this.phone, this.boardName});

  @override
  Widget build(BuildContext context) {
    Widget step(IconData icon, String title, String text) => Padding(
          padding: const EdgeInsets.only(bottom: 16),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(color: kBrand.withValues(alpha: 0.08), borderRadius: BorderRadius.circular(10)),
              child: Icon(icon, size: 20, color: kBrand),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(title, style: const TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700, color: kInk)),
                const SizedBox(height: 2),
                Text(text, style: TextStyle(fontSize: 14, height: 1.4, color: Colors.grey.shade700)),
              ]),
            ),
          ]),
        );
    return SingleChildScrollView(
      padding: EdgeInsets.symmetric(horizontal: phone ? 20 : 32, vertical: phone ? 16 : 40),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 520),
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Center(
              child: Container(
                width: 88,
                height: 88,
                decoration: BoxDecoration(color: kBrand.withValues(alpha: 0.1), shape: BoxShape.circle),
                child: const Icon(Icons.mic_rounded, size: 44, color: kBrand),
              ),
            ),
            const SizedBox(height: 20),
            Text(boardName == null ? 'Speak a task, get a ticket' : '$boardName has no tickets yet',
                textAlign: TextAlign.center, style: TextStyle(fontSize: 24, fontWeight: FontWeight.w700, color: kInk)),
            const SizedBox(height: 8),
            Text('No typing needed on site. Say what needs doing and the board fills itself.',
                textAlign: TextAlign.center, style: TextStyle(fontSize: 15, height: 1.45, color: Colors.grey.shade700)),
            const SizedBox(height: 28),
            SizedBox(
              height: 56,
              child: FilledButton.icon(
                onPressed: onCreate,
                style: FilledButton.styleFrom(
                  backgroundColor: kBrand,
                  shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                  textStyle: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
                ),
                icon: const Icon(Icons.mic_rounded, size: 24),
                label: const Text('Create your first ticket'),
              ),
            ),
            const SizedBox(height: 32),
            step(Icons.record_voice_over_outlined, 'Say it',
                '“Rahul should finish the BBS for the 4th floor beams by Friday.” English or Hinglish both work.'),
            step(Icons.fact_check_outlined, 'Check it',
                'You see the task, who does it and the deadline. Change anything, then press OK.'),
            step(Icons.view_kanban_outlined, 'Track it',
                'Tickets move from To do to Done. The person doing it can post updates by voice too.'),
          ]),
        ),
      ),
    );
  }
}

/// My tasks / Assigned by me, before there's anything in them.
class _NothingYet extends StatelessWidget {
  final String scope;
  final VoidCallback onCreate;
  const _NothingYet({required this.scope, required this.onCreate});

  @override
  Widget build(BuildContext context) {
    final mine = scope == 'mine';
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(28),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 440),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(mine ? Icons.inbox_outlined : Icons.outbox_outlined, size: 56, color: Colors.grey.shade400),
            const SizedBox(height: 14),
            Text(mine ? 'Nothing assigned to you yet' : 'You haven\'t given anyone a task yet',
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: kInk)),
            const SizedBox(height: 8),
            Text(
              mine
                  ? 'Tasks given to you on any board, or directly, show up here.'
                  : 'Press Create and say who should do what. You can follow every task you give out from here.',
              textAlign: TextAlign.center,
              style: TextStyle(fontSize: 15, height: 1.45, color: Colors.grey.shade700),
            ),
            const SizedBox(height: 22),
            SizedBox(
              height: 50,
              child: FilledButton.icon(
                onPressed: onCreate,
                style: FilledButton.styleFrom(backgroundColor: kBrand, textStyle: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
                icon: const Icon(Icons.mic_rounded),
                label: const Text('Create a task'),
              ),
            ),
          ]),
        ),
      ),
    );
  }
}

class _ErrorView extends StatelessWidget {
  final String message;
  final VoidCallback onRetry;
  const _ErrorView({required this.message, required this.onRetry});

  @override
  Widget build(BuildContext context) => Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(Icons.cloud_off_rounded, size: 40, color: Colors.grey.shade500),
            const SizedBox(height: 12),
            Text(message, textAlign: TextAlign.center, style: const TextStyle(fontSize: 15, color: kInk)),
            const SizedBox(height: 12),
            FilledButton(onPressed: onRetry, child: const Text('Try again')),
          ]),
        ),
      );
}
