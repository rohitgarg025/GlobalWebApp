import 'package:flutter/material.dart';

import '../../services/voice_agent_api.dart';
import '../../services/voice_ai.dart';
import 'boards_page.dart';
import 'notifications.dart';
import 'ticket_detail.dart';
import 'tickets_view.dart';
import 'voice_common.dart';

const double _kSidebar = 900; // at least this wide: a sidebar like Jira's; below: tabs at the bottom
const _kRed = Color(0xFFB42318);

/// Task Management (internally the voice agent): tasks spoken into tickets, on boards for teams
/// and projects.
///  - My tasks: everything assigned to me, on any board, and direct tasks.
///  - Assigned by me: every task I gave out, and where it stands.
///  - Boards: boards I'm on, and listed ones I can ask to join. A board is like a WhatsApp group
///    for work: its manager adds people, and only members see its tasks.
class VoiceAgentScreen extends StatefulWidget {
  const VoiceAgentScreen({super.key});

  @override
  State<VoiceAgentScreen> createState() => _VoiceAgentScreenState();
}

class _VoiceAgentScreenState extends State<VoiceAgentScreen> {
  /// mine | reported | boards | board
  String _page = 'mine';
  Board? _board;

  List<Board> _boards = const [];
  bool _boardsLoading = true;
  List<TeamMember> _team = const [];
  bool _canCreate = false; // managers and above create boards
  int _noticesSeen = 0; // bumped after the updates list closes, to refresh the tab's badge

  /// Who reads speech on the server: 'claude', or 'rules' (then on-device AI where possible).
  String? _reader;
  List<String> _firstNames = const [];
  final VoiceAI _ai = VoiceAI.instance;

  @override
  void initState() {
    super.initState();
    _loadBoards();
    VoiceAgentApi.canCreateBoards().then((v) {
      if (mounted) setState(() => _canCreate = v);
    }).catchError((_) {});
    VoiceAgentApi.team().then((t) {
      if (mounted) setState(() => _team = t);
    }).catchError((_) {});
    _ai.addListener(_onAi);
    VoiceAgentApi.reader().then((r) => r, onError: (_) => 'rules').then((r) {
      if (!mounted) return;
      setState(() => _reader = r);
      if (r != 'claude') {
        _ai.init();
        VoiceAgentApi.people().then((p) => _firstNames = p).catchError((_) => const <String>[]);
      }
    });
  }

  @override
  void dispose() {
    _ai.removeListener(_onAi);
    super.dispose();
  }

  void _onAi() {
    if (mounted) setState(() {});
  }

  Future<void> _loadBoards() async {
    try {
      final b = await VoiceAgentApi.boards();
      if (!mounted) return;
      setState(() {
        _boards = b;
        // keep the open board's details (members, requests) up to date
        final open = _board;
        if (open != null) _board = b.where((x) => x.id == open.id).firstOrNull ?? open;
      });
    } catch (_) {
      // the page shows what it has
    } finally {
      if (mounted) setState(() => _boardsLoading = false);
    }
  }

  void _go(String page, {Board? board}) => setState(() {
        _page = page;
        _board = board;
      });

  Future<void> _openBoard(Board b) async {
    _go('board', board: b);
    // fresh members and requests for the header
    try {
      final full = await VoiceAgentApi.board(b.id);
      if (mounted && _board?.id == b.id) setState(() => _board = full);
    } catch (_) {}
  }

  Future<void> _manage() async {
    final b = _board;
    if (b == null) return;
    final r = await showBoardMembers(context, boardId: b.id, team: _team);
    if (!mounted) return;
    if (r == 'left' || r == 'deleted') {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(r == 'left' ? 'You left ${b.name}.' : '${b.name} deleted.')));
      _go('boards');
      _loadBoards();
    } else if (r == 'changed') {
      _loadBoards();
      _openBoard(b);
      VoiceAgentApi.team().then((t) {
        if (mounted) setState(() => _team = t);
      }).catchError((_) {});
    }
  }

  Future<void> _created(Board b) async {
    await _loadBoards();
    VoiceAgentApi.team().then((t) {
      if (mounted) setState(() => _team = t);
    }).catchError((_) {});
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('${b.name} created. You\'re its manager.')));
      _openBoard(b);
    }
  }

  List<Board> get _myBoards => [for (final b in _boards) if (b.isMember) b];

  /// A notification was picked: open its task, else its board, else the boards list.
  Future<void> _openNotice(TaskNotice n) async {
    await _loadBoards(); // being added to a board changes the list
    if (!mounted) return;
    final tid = n.ticketId;
    if (tid != null) {
      final wide = MediaQuery.sizeOf(context).width >= _kSidebar;
      if (wide) {
        await showDialog<bool>(
          context: context,
          builder: (_) => Dialog(
            insetPadding: const EdgeInsets.all(32),
            clipBehavior: Clip.antiAlias,
            child: SizedBox(width: 1000, child: TicketDetailPage(ticketId: tid, team: _team, inDialog: true)),
          ),
        );
      } else {
        await Navigator.of(context).push(MaterialPageRoute(builder: (_) => TicketDetailPage(ticketId: tid, team: _team)));
      }
      return;
    }
    final b = _boards.where((x) => x.id == n.boardId && x.isMember).firstOrNull;
    if (b != null && n.kind != 'board_removed') {
      _openBoard(b);
    } else {
      _go('boards');
    }
  }

  // ── Layout ────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final wide = c.maxWidth >= _kSidebar;
      final content = Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (_reader == 'rules' && (_ai.needsSetup || _ai.isLoading)) _aiBanner(),
        Expanded(child: _content(wide)),
      ]);
      if (wide) {
        return Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          SizedBox(width: 256, child: _sidebar()),
          Container(width: 1, color: Colors.grey.shade200),
          Expanded(child: content),
        ]);
      }
      final tab = switch (_page) { 'reported' => 2, 'boards' || 'board' => 1, _ => 0 };
      final pending = _myBoards.fold<int>(0, (n, b) => n + (b.isManager ? b.pendingRequests : 0));
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Expanded(child: content),
        NavigationBar(
          height: 66,
          backgroundColor: Colors.white,
          indicatorColor: kBrand.withValues(alpha: 0.12),
          selectedIndex: tab,
          onDestinationSelected: (i) async {
            if (i == 3) {
              final n = await showTaskNotices(context);
              if (mounted) setState(() => _noticesSeen++);
              if (n != null) _openNotice(n);
              return;
            }
            _go(const ['mine', 'boards', 'reported'].elementAt(i));
          },
          destinations: [
            const NavigationDestination(icon: Icon(Icons.inbox_outlined), selectedIcon: Icon(Icons.inbox_rounded), label: 'My tasks'),
            NavigationDestination(
              icon: Badge(isLabelVisible: pending > 0, label: Text('$pending'), child: const Icon(Icons.view_kanban_outlined)),
              selectedIcon: const Icon(Icons.view_kanban_rounded),
              label: 'Boards',
            ),
            const NavigationDestination(icon: Icon(Icons.outbox_outlined), selectedIcon: Icon(Icons.outbox_rounded), label: 'Assigned by me'),
            NavigationDestination(
              icon: _UnreadBadge(key: ValueKey(_noticesSeen)),
              label: 'Updates',
            ),
          ],
        ),
      ]);
    });
  }

  Widget _content(bool wide) {
    final claude = _reader == 'claude';
    switch (_page) {
      case 'boards':
        return BoardsPage(
          boards: _boards,
          team: _team,
          loading: _boardsLoading,
          canCreate: _canCreate,
          onOpen: _openBoard,
          onChanged: _loadBoards,
          onCreated: _created,
        );
      case 'board':
        final b = _board!;
        return TicketsView(
          key: ValueKey('board-${b.id}'),
          scope: 'board',
          board: b,
          team: _team,
          myBoards: _myBoards,
          claude: claude,
          firstNames: _firstNames,
          onManageBoard: _manage,
          onBack: wide ? null : () => _go('boards'),
          onChanged: _loadBoards,
        );
      default:
        return TicketsView(
          key: ValueKey(_page),
          scope: _page == 'reported' ? 'reported' : 'mine',
          team: _team,
          myBoards: _myBoards,
          claude: claude,
          firstNames: _firstNames,
          onChanged: _loadBoards,
        );
    }
  }

  Widget _sidebar() {
    Widget item(String label, IconData icon, bool on, VoidCallback onTap, {Widget? trailing}) => Padding(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 1),
          child: Material(
            color: on ? kBrand.withValues(alpha: 0.10) : Colors.transparent,
            borderRadius: BorderRadius.circular(8),
            child: InkWell(
              borderRadius: BorderRadius.circular(8),
              onTap: onTap,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                child: Row(children: [
                  Icon(icon, size: 20, color: on ? kBrand : Colors.grey.shade700),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Text(label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 15, fontWeight: on ? FontWeight.w700 : FontWeight.w500, color: on ? kBrand : kInk)),
                  ),
                  ?trailing,
                ]),
              ),
            ),
          ),
        );

    return Container(
      color: const Color(0xFFFAFBFC),
      child: ListView(padding: const EdgeInsets.symmetric(vertical: 16), children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(22, 0, 16, 14),
          child: Row(children: [
            Container(
              padding: const EdgeInsets.all(7),
              decoration: BoxDecoration(color: kBrand.withValues(alpha: 0.1), borderRadius: BorderRadius.circular(8)),
              child: const Icon(Icons.mic_rounded, color: kBrand, size: 20),
            ),
            const SizedBox(width: 10),
            const Expanded(
              child: Text('Task Management',
                  overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: kInk)),
            ),
            NotificationBell(onOpen: _openNotice),
          ]),
        ),
        item('My tasks', Icons.inbox_outlined, _page == 'mine', () => _go('mine')),
        item('Assigned by me', Icons.outbox_outlined, _page == 'reported', () => _go('reported')),
        item('All boards', Icons.dashboard_outlined, _page == 'boards', () => _go('boards')),
        Padding(
          padding: const EdgeInsets.fromLTRB(22, 22, 12, 6),
          child: Row(children: [
            Expanded(
              child: Text('YOUR BOARDS',
                  style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w700, letterSpacing: 0.8, color: Colors.grey.shade600)),
            ),
            if (_canCreate)
              IconButton(
                tooltip: 'New board',
                visualDensity: VisualDensity.compact,
                icon: Icon(Icons.add_rounded, size: 20, color: Colors.grey.shade700),
                onPressed: () async {
                  final b = await showCreateBoard(context, team: _team);
                  if (b != null) _created(b);
                },
              ),
          ]),
        ),
        if (_boardsLoading)
          const Padding(padding: EdgeInsets.all(16), child: Center(child: CircularProgressIndicator(strokeWidth: 2)))
        else if (_myBoards.isEmpty)
          Padding(
            padding: const EdgeInsets.fromLTRB(22, 4, 16, 8),
            child: Text(
                _canCreate
                    ? 'You\'re not on any board yet. Make one with +, or ask to join one in All boards.'
                    : 'You\'re not on any board yet. Your manager can add you, or ask to join one in All boards.',
                style: TextStyle(fontSize: 13, height: 1.4, color: Colors.grey.shade600)),
          )
        else
          for (final b in _myBoards)
            item(
              b.name,
              b.isProject ? Icons.apartment_rounded : Icons.groups_rounded,
              _page == 'board' && _board?.id == b.id,
              () => _openBoard(b),
              trailing: b.isManager && b.pendingRequests > 0
                  ? Tooltip(
                      message: '${b.pendingRequests} waiting to join',
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                        decoration: BoxDecoration(color: _kRed, borderRadius: BorderRadius.circular(10)),
                        child: Text('${b.pendingRequests}',
                            style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: Colors.white)),
                      ),
                    )
                  : (b.overdue > 0
                      ? Tooltip(
                          message: '${b.overdue} overdue',
                          child: Text('${b.overdue}', style: const TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: _kRed)),
                        )
                      : null),
            ),
      ]),
    );
  }

  Widget _aiBanner() {
    final loading = _ai.isLoading;
    return Container(
      color: kBrand.withValues(alpha: 0.06),
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 10),
      child: Row(children: [
        const Icon(Icons.auto_awesome, size: 18, color: kBrand),
        const SizedBox(width: 10),
        Expanded(
          child: Text(
            loading
                ? (_ai.message.isEmpty ? 'Setting up AI…' : _ai.message)
                : 'Turn on AI so what you say is written as clear tasks. A model is downloaded into your browser once.',
            style: const TextStyle(fontSize: 13.5, color: kInk),
          ),
        ),
        if (loading)
          SizedBox(width: 120, child: LinearProgressIndicator(value: _ai.progress > 0 ? _ai.progress : null, minHeight: 4))
        else
          TextButton(onPressed: _ai.setup, child: const Text('Set up')),
      ]),
    );
  }
}

/// The Updates tab's icon on phones: the bell with the unread count (checked when shown, and
/// again whenever the list closes, via its key).
class _UnreadBadge extends StatefulWidget {
  const _UnreadBadge({super.key});

  @override
  State<_UnreadBadge> createState() => _UnreadBadgeState();
}

class _UnreadBadgeState extends State<_UnreadBadge> {
  int _unread = 0;

  @override
  void initState() {
    super.initState();
    VoiceAgentApi.unreadNotifications().then((n) {
      if (mounted) setState(() => _unread = n);
    }).catchError((_) {});
  }

  @override
  Widget build(BuildContext context) => Badge(
        isLabelVisible: _unread > 0,
        label: Text(_unread > 99 ? '99+' : '$_unread'),
        child: const Icon(Icons.notifications_none_rounded),
      );
}
