import 'package:flutter/material.dart';

const Color kBrand = Color(0xFF0066CC);
const Color kInk = Color(0xFF1A1A2E);
const Color kPageBg = Color(0xFFF5F7FA);
const Color kRecordRed = Color(0xFFD92D20);

const List<String> _kMonths = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const List<String> _kDays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

/// "Fri, 11 Dec" (adds the year when it isn't this year).
String fmtDeadline(DateTime d) {
  final base = '${_kDays[d.weekday - 1]}, ${d.day} ${_kMonths[d.month - 1]}';
  return d.year == DateTime.now().year ? base : '$base ${d.year}';
}

String fmtDuration(Duration d) {
  final m = d.inMinutes;
  final s = d.inSeconds % 60;
  return '$m:${s.toString().padLeft(2, '0')}';
}

/// Colours and label for a task status.
({Color fg, Color bg, String label}) statusStyle(String status) {
  switch (status) {
    case 'done':
      return (fg: const Color(0xFF1E7B34), bg: const Color(0xFFDDF3E2), label: 'Done');
    case 'in progress':
      return (fg: const Color(0xFF9A5B00), bg: const Color(0xFFFFF1D6), label: 'In progress');
    case 'blocked':
      return (fg: const Color(0xFFB42318), bg: const Color(0xFFFDE2E2), label: 'Blocked');
    case 'not started':
      return (fg: kBrand, bg: kBrand.withValues(alpha: 0.08), label: 'Not started');
    default:
      return (fg: Colors.grey.shade700, bg: Colors.grey.shade100, label: 'Unknown');
  }
}

/// Small rounded label, the same shape as the pills in Version History.
class Pill extends StatelessWidget {
  final String text;
  final Color fg;
  final Color bg;
  final IconData? icon;
  const Pill(this.text, {super.key, required this.fg, required this.bg, this.icon});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(4)),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        if (icon != null) ...[Icon(icon, size: 12, color: fg), const SizedBox(width: 4)],
        Flexible(
          child: Text(text,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              softWrap: false,
              style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: fg)),
        ),
      ]),
    );
  }
}

class StatusPill extends StatelessWidget {
  final String status;
  const StatusPill(this.status, {super.key});

  @override
  Widget build(BuildContext context) {
    final s = statusStyle(status);
    return Pill(s.label, fg: s.fg, bg: s.bg);
  }
}

// ─── Tickets ─────────────────────────────────────────────────────────────────

const kTicketStatuses = ['todo', 'in_progress', 'in_review', 'done'];

/// Colours and label for a ticket status: the board's columns, in order.
({Color fg, Color bg, String label}) ticketStatusStyle(String status) {
  switch (status) {
    case 'in_progress':
      return (fg: kBrand, bg: kBrand.withValues(alpha: 0.10), label: 'In progress');
    case 'in_review':
      return (fg: const Color(0xFF6941C6), bg: const Color(0xFFF0EBFC), label: 'In review');
    case 'done':
      return (fg: const Color(0xFF1E7B34), bg: const Color(0xFFDDF3E2), label: 'Done');
    default:
      return (fg: Colors.grey.shade800, bg: Colors.grey.shade200, label: 'To do');
  }
}

/// Priority as Jira shows it: an icon in the priority's colour.
({IconData icon, Color color, String label})? priorityStyle(String? p) => switch (p) {
      'critical' => (icon: Icons.keyboard_double_arrow_up_rounded, color: const Color(0xFFB42318), label: 'Urgent'),
      'high' => (icon: Icons.keyboard_arrow_up_rounded, color: const Color(0xFFE5600B), label: 'High'),
      'medium' => (icon: Icons.drag_handle_rounded, color: const Color(0xFFE5A00B), label: 'Medium'),
      'low' => (icon: Icons.keyboard_arrow_down_rounded, color: kBrand, label: 'Low'),
      _ => null,
    };

class TicketStatusPill extends StatelessWidget {
  final String status;
  const TicketStatusPill(this.status, {super.key});

  @override
  Widget build(BuildContext context) {
    final s = ticketStatusStyle(status);
    return Pill(s.label, fg: s.fg, bg: s.bg);
  }
}

/// 2026-12-18 as the API wants it.
String isoDate(DateTime d) =>
    '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

/// "just now", "5 min ago", "3 h ago", "Yesterday", "11 Dec".
String fmtWhen(DateTime? t) {
  if (t == null) return '';
  final diff = DateTime.now().difference(t);
  if (diff.inMinutes < 1) return 'just now';
  if (diff.inMinutes < 60) return '${diff.inMinutes} min ago';
  if (diff.inHours < 24) return '${diff.inHours} h ago';
  if (diff.inDays == 1) return 'Yesterday';
  return '${t.day} ${_kMonths[t.month - 1]}';
}

/// First letter(s) for a small avatar.
String initials(String? name) {
  final parts = (name ?? '').trim().split(RegExp(r'\s+')).where((p) => p.isNotEmpty).toList();
  if (parts.isEmpty) return '?';
  return (parts.first[0] + (parts.length > 1 ? parts.last[0] : '')).toUpperCase();
}

class Avatar extends StatelessWidget {
  final String? name;
  final double size;
  const Avatar(this.name, {super.key, this.size = 22});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: size,
      height: size,
      alignment: Alignment.center,
      decoration: BoxDecoration(color: kBrand.withValues(alpha: 0.12), shape: BoxShape.circle),
      child: Text(initials(name),
          style: TextStyle(fontSize: size * 0.42, fontWeight: FontWeight.w700, color: kBrand)),
    );
  }
}

/// A board's icon: people for a team board, a building for a project board.
class BoardIcon extends StatelessWidget {
  final bool project;
  final double size;
  const BoardIcon({super.key, required this.project, this.size = 36});

  @override
  Widget build(BuildContext context) {
    final color = project ? const Color(0xFF6941C6) : kBrand;
    return Container(
      width: size,
      height: size,
      decoration: BoxDecoration(color: color.withValues(alpha: 0.12), borderRadius: BorderRadius.circular(size * 0.25)),
      child: Icon(project ? Icons.apartment_rounded : Icons.groups_rounded, size: size * 0.58, color: color),
    );
  }
}

/// Which board a ticket is on ("Direct task" when on none), for My tasks and Assigned by me.
class BoardTag extends StatelessWidget {
  final String? board;
  const BoardTag(this.board, {super.key});

  @override
  Widget build(BuildContext context) {
    final direct = board == null;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
      decoration: BoxDecoration(
        color: direct ? Colors.grey.shade100 : kBrand.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(5),
      ),
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        Icon(direct ? Icons.person_pin_outlined : Icons.view_kanban_outlined, size: 13, color: direct ? Colors.grey.shade700 : kBrand),
        const SizedBox(width: 4),
        Flexible(
          child: Text(direct ? 'Direct task' : board!,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: direct ? Colors.grey.shade700 : kBrand)),
        ),
      ]),
    );
  }
}
