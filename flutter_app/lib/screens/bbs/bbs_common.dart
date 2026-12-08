import 'package:flutter/material.dart';

const Color kBbsAccent = Color(0xFFB4450E);
const Color kBbsInk = Color(0xFF171A1C);
const Color kBbsMuted = Color(0xFF5B6168);
const Color kBbsLine = Color(0xFFDDE0DA);
const Color kBbsHead = Color(0xFFFAFAF8);
const Color kBbsFlagBg = Color(0xFFFFF4EC);
const Color kBbsError = Color(0xFFA21C1C);

String bbsErr(Object e) => e.toString().replaceFirst('Exception: ', '');

String fmtNum(num v, {int dp = 0}) {
  final s = v.toStringAsFixed(dp);
  final parts = s.split('.');
  final whole = parts[0].replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[1]},');
  return parts.length > 1 ? '$whole.${parts[1]}' : whole;
}

String fmtDateTime(String? iso) {
  final d = iso == null ? null : DateTime.tryParse(iso.endsWith('Z') ? iso : '${iso}Z')?.toLocal();
  if (d == null) return '—';
  const m = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  String two(int v) => v.toString().padLeft(2, '0');
  return '${d.day} ${m[d.month - 1]} ${d.year}, ${two(d.hour)}:${two(d.minute)}';
}

const Map<String, String> kStatusLabel = {
  'queued': 'Queued',
  'running': 'Reading',
  'done': 'Done',
  'failed': 'Failed',
};

class StatusChip extends StatelessWidget {
  final String status;
  const StatusChip(this.status, {super.key});

  @override
  Widget build(BuildContext context) {
    final (Color bg, Color fg, Color? border) = switch (status) {
      'done' => (kBbsInk, Colors.white, null),
      'queued' || 'running' => (kBbsFlagBg, kBbsAccent, null),
      'failed' => (const Color(0xFFFBE7E3), kBbsError, null),
      _ => (Colors.transparent, kBbsMuted, kBbsLine),
    };
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 3),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(3),
        border: border == null ? null : Border.all(color: border),
      ),
      child: Text(
        kStatusLabel[status] ?? status,
        style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500, color: fg),
      ),
    );
  }
}

class ErrorBanner extends StatelessWidget {
  final String message;
  final VoidCallback? onClose;
  const ErrorBanner(this.message, {super.key, this.onClose});

  @override
  Widget build(BuildContext context) => Container(
    margin: const EdgeInsets.only(bottom: 12),
    padding: const EdgeInsets.fromLTRB(14, 10, 6, 10),
    decoration: BoxDecoration(color: const Color(0xFFFBE7E3), borderRadius: BorderRadius.circular(4)),
    child: Row(
      children: [
        const Icon(Icons.error_outline, color: kBbsError, size: 20),
        const SizedBox(width: 10),
        Expanded(
          child: Text(message, style: const TextStyle(color: kBbsError)),
        ),
        if (onClose != null) IconButton(icon: const Icon(Icons.close, size: 18), onPressed: onClose),
      ],
    ),
  );
}

/// Section heading used on the BBS screen.
class SectionTitle extends StatelessWidget {
  final String title;
  final String? subtitle;
  const SectionTitle(this.title, {super.key, this.subtitle});

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title, style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kBbsInk)),
        if (subtitle != null)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text(subtitle!, style: const TextStyle(color: kBbsMuted, fontSize: 13.5)),
          ),
      ],
    ),
  );
}
