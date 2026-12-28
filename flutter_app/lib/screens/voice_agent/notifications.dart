import 'dart:async';

import 'package:flutter/material.dart';

import '../../services/voice_agent_api.dart';
import 'voice_common.dart';

/// How often the bell and the dashboard card check for new notifications.
const _kPoll = Duration(seconds: 60);

/// The bell: a badge with the unread count, checked every minute. Tapping it opens the list.
/// [onOpen] is called with the notification the user picked (to open its board or task).
class NotificationBell extends StatefulWidget {
  final ValueChanged<TaskNotice> onOpen;
  final Color? color;
  const NotificationBell({super.key, required this.onOpen, this.color});

  @override
  State<NotificationBell> createState() => _NotificationBellState();
}

class _NotificationBellState extends State<NotificationBell> {
  int _unread = 0;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _check();
    _timer = Timer.periodic(_kPoll, (_) => _check());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _check() async {
    try {
      final n = await VoiceAgentApi.unreadNotifications();
      if (mounted && n != _unread) setState(() => _unread = n);
    } catch (_) {
      // keep the last count; the bell isn't worth an error message
    }
  }

  Future<void> _open() async {
    final picked = await showTaskNotices(context);
    await _check();
    if (picked != null) widget.onOpen(picked);
  }

  @override
  Widget build(BuildContext context) => IconButton(
        tooltip: _unread == 0 ? 'Updates' : '$_unread new update${_unread == 1 ? '' : 's'}',
        onPressed: _open,
        icon: Badge(
          isLabelVisible: _unread > 0,
          label: Text(_unread > 99 ? '99+' : '$_unread'),
          child: Icon(_unread > 0 ? Icons.notifications_active_outlined : Icons.notifications_none_rounded,
              color: widget.color ?? Colors.grey.shade700),
        ),
      );
}

/// The list of notifications, newest first. Opening one marks it read and returns it; "Mark all
/// read" clears the badge. Returns null if closed without picking one.
Future<TaskNotice?> showTaskNotices(BuildContext context) {
  final wide = MediaQuery.sizeOf(context).width >= 700;
  const body = _NoticeList();
  if (wide) {
    return showDialog<TaskNotice>(
      context: context,
      builder: (_) => Dialog(
        alignment: Alignment.topRight,
        insetPadding: const EdgeInsets.fromLTRB(24, 64, 24, 24),
        backgroundColor: Colors.white,
        surfaceTintColor: Colors.white,
        child: const SizedBox(width: 440, height: 560, child: body),
      ),
    );
  }
  return showModalBottomSheet<TaskNotice>(
    context: context,
    isScrollControlled: true,
    showDragHandle: true,
    backgroundColor: Colors.white,
    builder: (ctx) => SizedBox(height: MediaQuery.sizeOf(ctx).height * 0.8, child: body),
  );
}

class _NoticeList extends StatefulWidget {
  const _NoticeList();

  @override
  State<_NoticeList> createState() => _NoticeListState();
}

class _NoticeListState extends State<_NoticeList> {
  List<TaskNotice>? _items;
  int _unread = 0;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final (items, unread) = await VoiceAgentApi.notifications(limit: 50);
      if (mounted) {
        setState(() {
          _items = items;
          _unread = unread;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = friendlyError(e));
    }
  }

  Future<void> _readAll() async {
    try {
      await VoiceAgentApi.readNotifications();
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = friendlyError(e));
    }
  }

  Future<void> _pick(TaskNotice n) async {
    if (!n.read) {
      try {
        await VoiceAgentApi.readNotifications([n.id]);
      } catch (_) {}
    }
    if (mounted) Navigator.pop(context, n);
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Padding(
        padding: const EdgeInsets.fromLTRB(20, 14, 10, 8),
        child: Row(children: [
          const Text('Updates', style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700, color: kInk)),
          if (_unread > 0) ...[
            const SizedBox(width: 8),
            Text('$_unread new', style: const TextStyle(fontSize: 13, color: kBrand, fontWeight: FontWeight.w600)),
          ],
          const Spacer(),
          if (_unread > 0) TextButton(onPressed: _readAll, child: const Text('Mark all read')),
        ]),
      ),
      const Divider(height: 1),
      Expanded(
        child: _error != null
            ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_error!, textAlign: TextAlign.center)))
            : items == null
                ? const Center(child: CircularProgressIndicator())
                : items.isEmpty
                    ? Center(
                        child: Padding(
                          padding: const EdgeInsets.all(24),
                          child: Text(
                            'Nothing yet. You\'ll see here when you\'re added to a board, given a task, '
                            'or someone updates a task of yours.',
                            textAlign: TextAlign.center,
                            style: TextStyle(color: Colors.grey.shade600),
                          ),
                        ),
                      )
                    : RefreshIndicator(
                        onRefresh: _load,
                        child: ListView.separated(
                          itemCount: items.length,
                          separatorBuilder: (_, _) => Divider(height: 1, color: Colors.grey.shade200),
                          itemBuilder: (_, i) => _NoticeTile(items[i], onTap: () => _pick(items[i])),
                        ),
                      ),
      ),
    ]);
  }
}

class _NoticeTile extends StatelessWidget {
  final TaskNotice n;
  final VoidCallback onTap;
  const _NoticeTile(this.n, {required this.onTap});

  static (IconData, Color) _look(String kind) => switch (kind) {
        'board_added' || 'board_role' => (Icons.group_add_outlined, kBrand),
        'board_removed' => (Icons.group_remove_outlined, Colors.grey.shade700),
        'board_request' => (Icons.how_to_reg_outlined, const Color(0xFF9A5B00)),
        'request_answered' => (Icons.mark_email_read_outlined, const Color(0xFF1E7B34)),
        'task_assigned' => (Icons.assignment_ind_outlined, const Color(0xFF6941C6)),
        _ => (Icons.update_rounded, Colors.grey.shade700),
      };

  @override
  Widget build(BuildContext context) {
    final (icon, color) = _look(n.kind);
    return Material(
      color: n.read ? Colors.white : kBrand.withValues(alpha: 0.05),
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 12),
          child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Container(
              width: 34,
              height: 34,
              decoration: BoxDecoration(color: color.withValues(alpha: 0.1), shape: BoxShape.circle),
              child: Icon(icon, size: 18, color: color),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(n.title,
                    style: TextStyle(fontSize: 13.5, color: kInk, fontWeight: n.read ? FontWeight.w500 : FontWeight.w700)),
                if (n.body != null && n.body!.isNotEmpty) ...[
                  const SizedBox(height: 3),
                  Text(n.body!, maxLines: 3, overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 12.5, color: Colors.grey.shade700, height: 1.35)),
                ],
                if (n.createdAt != null) ...[
                  const SizedBox(height: 4),
                  Text(fmtWhen(n.createdAt!), style: TextStyle(fontSize: 11.5, color: Colors.grey.shade500)),
                ],
              ]),
            ),
            if (!n.read)
              Container(
                margin: const EdgeInsets.only(left: 8, top: 6),
                width: 8,
                height: 8,
                decoration: const BoxDecoration(color: kBrand, shape: BoxShape.circle),
              ),
          ]),
        ),
      ),
    );
  }
}

/// The dashboard card: "3 new updates in Task Management", with the latest one. Shows nothing
/// when there's nothing new, or for people without the module.
class TaskUpdatesCard extends StatefulWidget {
  final VoidCallback onOpen;
  const TaskUpdatesCard({super.key, required this.onOpen});

  @override
  State<TaskUpdatesCard> createState() => _TaskUpdatesCardState();
}

class _TaskUpdatesCardState extends State<TaskUpdatesCard> {
  int _unread = 0;
  TaskNotice? _latest;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _check();
    _timer = Timer.periodic(_kPoll, (_) => _check());
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Future<void> _check() async {
    try {
      final (items, unread) = await VoiceAgentApi.notifications(limit: 5);
      if (mounted) {
        setState(() {
          _unread = unread;
          _latest = items.where((n) => !n.read).firstOrNull;
        });
      }
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    if (_unread == 0) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: 16),
      child: Material(
        color: Colors.white,
        borderRadius: BorderRadius.circular(12),
        child: InkWell(
          borderRadius: BorderRadius.circular(12),
          onTap: widget.onOpen,
          child: Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: kBrand.withValues(alpha: 0.3)),
            ),
            child: Row(children: [
              Badge(
                label: Text('$_unread'),
                child: Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(color: kBrand.withValues(alpha: 0.1), borderRadius: BorderRadius.circular(10)),
                  child: const Icon(Icons.notifications_active_outlined, color: kBrand),
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('$_unread new update${_unread == 1 ? '' : 's'} in Task Management',
                      style: const TextStyle(fontWeight: FontWeight.w700, color: kInk)),
                  if (_latest != null) ...[
                    const SizedBox(height: 3),
                    Text(_latest!.title,
                        maxLines: 1, overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 13, color: Colors.grey.shade700)),
                  ],
                ]),
              ),
              const SizedBox(width: 8),
              const Text('Open', style: TextStyle(color: kBrand, fontWeight: FontWeight.w600)),
              const Icon(Icons.chevron_right, color: kBrand),
            ]),
          ),
        ),
      ),
    );
  }
}
