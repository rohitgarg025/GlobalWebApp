import 'package:flutter/material.dart';
import 'package:flutter_svg/flutter_svg.dart';

import '../../services/bbs_api.dart';

const Color kBbsAccent = Color(0xFFB4450E);
const Color kBbsInk = Color(0xFF171A1C);
const Color kBbsMuted = Color(0xFF5B6168);
const Color kBbsLine = Color(0xFFDDE0DA);
const Color kBbsHead = Color(0xFFFAFAF8);
const Color kBbsFlagBg = Color(0xFFFFF4EC);
const Color kBbsError = Color(0xFFA21C1C);

String bbsErr(Object e) => e.toString().replaceFirst('Exception: ', '');

String fmtKg(double kg) => kg >= 1000 ? '${(kg / 1000).toStringAsFixed(3)} MT' : '${kg.toStringAsFixed(2)} kg';

String fmtNum(num v, {int dp = 0}) {
  final s = v.toStringAsFixed(dp);
  final parts = s.split('.');
  final whole = parts[0].replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[1]},');
  return parts.length > 1 ? '$whole.${parts[1]}' : whole;
}

String fmtDate(String? iso) {
  final d = iso == null ? null : DateTime.tryParse(iso);
  if (d == null) return '—';
  const m = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  return '${d.day} ${m[d.month - 1]} ${d.year}';
}

String titleCase(String s) =>
    s.isEmpty ? s : s.replaceAll('_', ' ').replaceFirstMapped(RegExp(r'^.'), (m) => m[0]!.toUpperCase());

const Map<String, String> kStatusLabel = {
  'ready': 'Ready',
  'partial': 'Partial',
  'not_detectable': 'Not detectable',
  'conflict': 'Conflict',
  'draft': 'Draft',
  'approved': 'Approved',
  'superseded': 'Superseded',
  'done': 'Done',
  'failed': 'Failed',
};

class StatusChip extends StatelessWidget {
  final String status;
  const StatusChip(this.status, {super.key});

  @override
  Widget build(BuildContext context) {
    final (Color bg, Color fg, Color? border) = switch (status) {
      'ready' || 'approved' || 'done' => (kBbsInk, Colors.white, null),
      'partial' || 'draft' => (kBbsFlagBg, kBbsAccent, null),
      'conflict' || 'failed' => (const Color(0xFFFBE7E3), kBbsError, null),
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
        kStatusLabel[status] ?? titleCase(status),
        style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w500, color: fg),
      ),
    );
  }
}

class ShapeSketch extends StatelessWidget {
  final String? svg;
  final double width;
  const ShapeSketch(this.svg, {super.key, this.width = 72});

  @override
  Widget build(BuildContext context) {
    final s = svg;
    if (s == null) return SizedBox(width: width);
    return SizedBox(
      width: width,
      height: width / 2,
      child: SvgPicture.string(s, colorFilter: const ColorFilter.mode(kBbsInk, BlendMode.srcIn)),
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

/// Asks why a value is being changed. Returns (reason code, note) or null if cancelled.
Future<(String, String?)?> askReason(
  BuildContext context,
  BbsCatalog catalog, {
  required String title,
  String? message,
  String confirm = 'Save',
}) {
  String? code;
  final note = TextEditingController();
  return showDialog<(String, String?)>(
    context: context,
    builder: (ctx) => StatefulBuilder(
      builder: (ctx, set) => AlertDialog(
        title: Text(title),
        content: SizedBox(
          width: 420,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (message != null) Padding(padding: const EdgeInsets.only(bottom: 12), child: Text(message)),
              DropdownButtonFormField<String>(
                initialValue: code,
                decoration: const InputDecoration(labelText: 'Reason', border: OutlineInputBorder()),
                items: [
                  for (final r in catalog.reasonCodes)
                    DropdownMenuItem(value: r['code'] as String, child: Text(r['label'] as String)),
                ],
                onChanged: (v) => set(() => code = v),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: note,
                maxLines: 2,
                decoration: InputDecoration(
                  labelText: code == 'other' ? 'Note (required)' : 'Note (optional)',
                  border: const OutlineInputBorder(),
                ),
              ),
            ],
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(
            onPressed: code == null || (code == 'other' && note.text.trim().isEmpty)
                ? null
                : () => Navigator.pop(ctx, (code!, note.text.trim().isEmpty ? null : note.text.trim())),
            child: Text(confirm),
          ),
        ],
      ),
    ),
  );
}

/// Section heading used on every BBS tab.
class SectionTitle extends StatelessWidget {
  final String title;
  final String? subtitle;
  final List<Widget> actions;
  const SectionTitle(this.title, {super.key, this.subtitle, this.actions = const []});

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: Wrap(
      alignment: WrapAlignment.spaceBetween,
      crossAxisAlignment: WrapCrossAlignment.center,
      spacing: 12,
      runSpacing: 8,
      children: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              title,
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kBbsInk),
            ),
            if (subtitle != null)
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Text(subtitle!, style: const TextStyle(color: kBbsMuted, fontSize: 13.5)),
              ),
          ],
        ),
        Wrap(spacing: 8, runSpacing: 8, children: actions),
      ],
    ),
  );
}
