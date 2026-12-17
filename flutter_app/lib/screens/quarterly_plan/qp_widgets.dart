import 'package:flutter/material.dart';

import 'qp_bands.dart';
import '../../services/quarterly_plan_api.dart' show QpBand, QpBandSet;

const Color kQpBrand = Color(0xFF0066CC);
const Color kQpInk = Color(0xFF1A1A2E);
const Color kQpMuted = Color(0xFF6B7280);
const Color kQpBorder = Color(0xFFE2E6EC);

const Color kGood = Color(0xFF2E7D32);
const Color kWarn = Color(0xFFB26A00);
const Color kBad = Color(0xFFC62828);

/// Text colour of the band an achievement ratio falls in (see qp_bands.dart).
Color ratioColor(double r) => kBandText[bandOf(r).key]!;

/// Fill colour of the band an achievement ratio falls in.
Color ratioFill(double r) => kBandFill[bandOf(r).key]!;

String fmtPct(double r) => '${pctOf(r)}%';

/// 6133 -> "6,133"; 13.25 -> "13.25"; 2.5 -> "2.5".
String fmtQty(double? v) {
  if (v == null) return '';
  final neg = v < 0;
  var s = v.abs().toStringAsFixed(2);
  if (s.contains('.')) s = s.replaceFirst(RegExp(r'\.?0+$'), '');
  final parts = s.split('.');
  final whole = parts[0].replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[1]},');
  return '${neg ? '-' : ''}$whole${parts.length > 1 ? '.${parts[1]}' : ''}';
}

/// A choice in a [showMultiSelectDialog].
class MultiOption<T> {
  final T value;
  final String label;
  final String? subtitle;
  final bool disabled;
  final String? disabledReason;

  const MultiOption({
    required this.value,
    required this.label,
    this.subtitle,
    this.disabled = false,
    this.disabledReason,
  });
}

/// Opens a checkbox list; returns the new selection, or null when cancelled.
Future<Set<T>?> showMultiSelectDialog<T>({
  required BuildContext context,
  required String title,
  required List<MultiOption<T>> options,
  required Set<T> selected,
  bool searchable = false,
  bool requireOne = false,
  String? emptyMeans,
}) {
  return showDialog<Set<T>>(
    context: context,
    builder: (_) => _MultiSelectDialog<T>(
      title: title,
      options: options,
      selected: selected,
      searchable: searchable,
      requireOne: requireOne,
      emptyMeans: emptyMeans,
    ),
  );
}

class _MultiSelectDialog<T> extends StatefulWidget {
  final String title;
  final List<MultiOption<T>> options;
  final Set<T> selected;
  final bool searchable;
  final bool requireOne;
  final String? emptyMeans;

  const _MultiSelectDialog({
    required this.title,
    required this.options,
    required this.selected,
    required this.searchable,
    required this.requireOne,
    this.emptyMeans,
  });

  @override
  State<_MultiSelectDialog<T>> createState() => _MultiSelectDialogState<T>();
}

class _MultiSelectDialogState<T> extends State<_MultiSelectDialog<T>> {
  late final Set<T> _sel = {...widget.selected};
  String _query = '';

  List<MultiOption<T>> get _visible {
    final words = _query.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty);
    if (words.isEmpty) return widget.options;
    return widget.options
        .where((o) => words.every('${o.label} ${o.subtitle ?? ''}'.toLowerCase().contains))
        .toList();
  }

  @override
  Widget build(BuildContext context) {
    final enabled = widget.options.where((o) => !o.disabled).map((o) => o.value).toSet();
    final canSubmit = !widget.requireOne || _sel.isNotEmpty;
    return AlertDialog(
      titlePadding: const EdgeInsets.fromLTRB(20, 18, 20, 4),
      contentPadding: const EdgeInsets.fromLTRB(8, 8, 8, 0),
      title: Text(widget.title, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
      content: SizedBox(
        width: 380,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            if (widget.searchable)
              Padding(
                padding: const EdgeInsets.fromLTRB(12, 0, 12, 8),
                child: TextField(
                  autofocus: true,
                  decoration: InputDecoration(
                    isDense: true,
                    prefixIcon: const Icon(Icons.search, size: 18),
                    hintText: 'Search',
                    border: OutlineInputBorder(borderRadius: BorderRadius.circular(8)),
                  ),
                  onChanged: (v) => setState(() => _query = v),
                ),
              ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 12),
              child: Row(
                children: [
                  TextButton(
                    onPressed: () => setState(() => _sel
                      ..clear()
                      ..addAll(enabled)),
                    child: const Text('Select all'),
                  ),
                  TextButton(onPressed: () => setState(_sel.clear), child: const Text('Clear')),
                  const Spacer(),
                  Text(
                    _sel.isEmpty && widget.emptyMeans != null ? widget.emptyMeans! : '${_sel.length} selected',
                    style: const TextStyle(fontSize: 12, color: kQpMuted),
                  ),
                ],
              ),
            ),
            const Divider(height: 1),
            Flexible(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 380),
                child: ListView(
                  shrinkWrap: true,
                  children: [
                    for (final o in _visible)
                      Tooltip(
                        message: o.disabled ? (o.disabledReason ?? '') : '',
                        child: CheckboxListTile(
                          dense: true,
                          controlAffinity: ListTileControlAffinity.leading,
                          value: _sel.contains(o.value),
                          onChanged: o.disabled
                              ? null
                              : (v) => setState(() => v == true ? _sel.add(o.value) : _sel.remove(o.value)),
                          title: Text(o.label,
                              style: TextStyle(fontSize: 14, color: o.disabled ? Colors.grey : kQpInk)),
                          subtitle: o.subtitle == null && !o.disabled
                              ? null
                              : Text(o.disabled ? (o.disabledReason ?? '') : o.subtitle!,
                                  style: const TextStyle(fontSize: 12)),
                        ),
                      ),
                    if (_visible.isEmpty)
                      const Padding(
                        padding: EdgeInsets.all(24),
                        child: Center(child: Text('No matches', style: TextStyle(color: kQpMuted))),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
          style: FilledButton.styleFrom(backgroundColor: kQpBrand),
          onPressed: canSubmit ? () => Navigator.pop(context, _sel) : null,
          child: const Text('Done'),
        ),
      ],
    );
  }
}

/// A filter field that shows its current value and opens a picker when tapped.
class FilterField extends StatelessWidget {
  final String label;
  final String value;
  final IconData icon;
  final VoidCallback? onTap;
  final double width;

  const FilterField({
    super.key,
    required this.label,
    required this.value,
    required this.icon,
    required this.onTap,
    this.width = 220,
  });

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: width,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(label,
              style: const TextStyle(
                  fontSize: 11, fontWeight: FontWeight.w600, color: kQpMuted, letterSpacing: 0.4)),
          const SizedBox(height: 4),
          InkWell(
            onTap: onTap,
            borderRadius: BorderRadius.circular(8),
            child: Container(
              height: 40,
              padding: const EdgeInsets.symmetric(horizontal: 10),
              decoration: BoxDecoration(
                color: Colors.white,
                border: Border.all(color: const Color(0xFFCFD5DD)),
                borderRadius: BorderRadius.circular(8),
              ),
              child: Row(
                children: [
                  Icon(icon, size: 17, color: kQpMuted),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(value,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: kQpInk)),
                  ),
                  const Icon(Icons.arrow_drop_down, color: kQpMuted),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// A headline figure for the KPI strip.
class KpiCard extends StatelessWidget {
  final String label;
  final String value;
  final String? caption;
  final IconData icon;
  final Color color;

  const KpiCard({
    super.key,
    required this.label,
    required this.value,
    required this.icon,
    this.caption,
    this.color = kQpBrand,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      constraints: const BoxConstraints(minWidth: 180),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: kQpBorder),
      ),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.all(8),
            decoration: BoxDecoration(color: color.withValues(alpha: 0.1), borderRadius: BorderRadius.circular(8)),
            child: Icon(icon, color: color, size: 20),
          ),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(label, style: const TextStyle(fontSize: 12, color: kQpMuted)),
                const SizedBox(height: 2),
                Text(value, style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700, color: color)),
                if (caption != null)
                  Text(caption!,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 11, color: kQpMuted)),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

/// A small coloured "87%" pill.
class RatioPill extends StatelessWidget {
  final double ratio;
  final double fontSize;

  const RatioPill(this.ratio, {super.key, this.fontSize = 10.5});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
      decoration: BoxDecoration(color: ratioFill(ratio), borderRadius: BorderRadius.circular(4)),
      child: Text(fmtPct(ratio),
          style: TextStyle(fontSize: fontSize, fontWeight: FontWeight.w700, color: ratioColor(ratio))),
    );
  }
}

/// Legend of the achievement colour bands. Tapping it shows the bands; people with the
/// permission can change them there.
class RatioLegend extends StatelessWidget {
  const RatioLegend({super.key});

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<QpBandSet>(
      valueListenable: qpBands,
      builder: (context, bands, _) {
        Widget item(QpBand b) => Row(mainAxisSize: MainAxisSize.min, children: [
              Container(
                  width: 12,
                  height: 12,
                  decoration: BoxDecoration(
                      color: kBandFill[b.key],
                      border: Border.all(color: kBandText[b.key]!),
                      borderRadius: BorderRadius.circular(3))),
              const SizedBox(width: 5),
              Text(bandRange(b), style: const TextStyle(fontSize: 12, color: kQpMuted)),
            ]);
        return Tooltip(
          message: canEditBands ? 'Change the colour bands' : 'What the colours mean',
          child: InkWell(
            onTap: () => showBandsEditor(context),
            borderRadius: BorderRadius.circular(6),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 3),
              child: Wrap(
                spacing: 12,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  for (final b in bands.levels) item(b),
                  Icon(canEditBands ? Icons.edit_outlined : Icons.info_outline, size: 15, color: kQpBrand),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}
