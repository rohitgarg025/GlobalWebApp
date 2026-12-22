import 'package:flutter/material.dart';

import '../../services/quarterly_plan_api.dart';
import 'qp_bands.dart';
import 'qp_widgets.dart';

/// Average achieved / planned over the items with a plan (derived items left out so bricks
/// are not counted twice). Null when nothing was planned.
double? averageRatio(QpTotals t, List<QpItem> items) {
  final rs = [
    for (final it in items)
      if (!it.derived && t.ratio(it.key) != null) t.ratio(it.key)!.clamp(0.0, 1.5),
  ];
  if (rs.isEmpty) return null;
  return rs.reduce((a, b) => a + b) / rs.length;
}

/// Charts for head-office analysis: plan vs achieved by work item, and a project × item heatmap.
class QpAnalysisView extends StatelessWidget {
  final QpSummary data;
  final List<QpItem> items;

  const QpAnalysisView({super.key, required this.data, required this.items});

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _card(
            title: 'Achievement heatmap — project × work item',
            subtitle: 'Achieved ÷ planned over completed months of the selected quarters. Hover a cell for the quantities.',
            child: _Heatmap(data: data, items: items),
          ),
          const SizedBox(height: 16),
          _card(
            title: 'Plan vs achieved by work item',
            subtitle: data.projects.length > 1
                ? 'All ${data.projects.length} projects combined, completed months, lowest achievement first. Bar end = plan.'
                : 'Completed months, lowest achievement first. Bar end = plan.',
            child: _ItemBars(totals: data.totals, items: items),
          ),
          const SizedBox(height: 16),
        ],
      ),
    );
  }

  Widget _card({required String title, required String subtitle, required Widget child}) {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: kQpBorder),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title, style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kQpInk)),
          const SizedBox(height: 2),
          Text(subtitle, style: const TextStyle(fontSize: 12, color: kQpMuted)),
          const SizedBox(height: 14),
          child,
        ],
      ),
    );
  }
}

class _ItemBars extends StatelessWidget {
  final QpTotals totals;
  final List<QpItem> items;

  const _ItemBars({required this.totals, required this.items});

  @override
  Widget build(BuildContext context) {
    final rows = [for (final it in items) if (totals.ratio(it.key) != null) it]
      ..sort((a, b) => totals.ratio(a.key)!.compareTo(totals.ratio(b.key)!));
    if (rows.isEmpty) {
      return const Text('No completed month in this selection yet.', style: TextStyle(color: kQpMuted));
    }
    return LayoutBuilder(builder: (context, c) {
      if (c.maxWidth < 560) {
        return Column(children: [
          for (final it in rows)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 6),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Expanded(
                    child: Text('${it.label}  ${it.unit}',
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: kQpInk)),
                  ),
                  RatioPill(totals.ratio(it.key)!, fontSize: 12),
                ]),
                const SizedBox(height: 4),
                _Bar(ratio: totals.ratio(it.key)!),
                const SizedBox(height: 2),
                Text('${fmtQty(totals.dueAchieved[it.key] ?? 0)} / ${fmtQty(totals.duePlan[it.key])}',
                    style: const TextStyle(fontSize: 11.5, color: kQpMuted)),
              ]),
            ),
        ]);
      }
      return Column(children: [
      for (final it in rows)
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 5),
          child: Row(children: [
            SizedBox(
              width: 210,
              child: Text.rich(
                TextSpan(children: [
                  TextSpan(text: it.label, style: const TextStyle(fontWeight: FontWeight.w600, color: kQpInk)),
                  TextSpan(text: '  ${it.unit}', style: const TextStyle(fontSize: 11, color: kQpMuted)),
                ]),
                style: const TextStyle(fontSize: 13),
                overflow: TextOverflow.ellipsis,
              ),
            ),
            Expanded(child: _Bar(ratio: totals.ratio(it.key)!)),
            SizedBox(
              width: 190,
              child: Text(
                '${fmtQty(totals.dueAchieved[it.key] ?? 0)} / ${fmtQty(totals.duePlan[it.key])}',
                textAlign: TextAlign.right,
                style: const TextStyle(fontSize: 12.5, color: kQpMuted),
              ),
            ),
            const SizedBox(width: 10),
            SizedBox(width: 66, child: Align(alignment: Alignment.centerRight, child: RatioPill(totals.ratio(it.key)!, fontSize: 12))),
          ]),
        ),
      ]);
    });
  }
}

class _Bar extends StatelessWidget {
  final double ratio;

  const _Bar({required this.ratio});

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      final w = c.maxWidth;
      return Stack(children: [
        Container(height: 14, width: w, decoration: BoxDecoration(color: const Color(0xFFEEF1F5), borderRadius: BorderRadius.circular(7))),
        Container(
          height: 14,
          width: w * ratio.clamp(0.0, 1.0),
          decoration: BoxDecoration(color: kBandSolid[bandOf(ratio).key], borderRadius: BorderRadius.circular(7)),
        ),
        // the 100% plan mark
        Positioned(left: w - 2, top: 0, bottom: 0, child: Container(width: 2, color: const Color(0xFF9AA3AF))),
      ]);
    });
  }
}

class _Heatmap extends StatelessWidget {
  final QpSummary data;
  final List<QpItem> items;

  const _Heatmap({required this.data, required this.items});

  static const double _wNameWide = 200;
  static const double _wCell = 84;
  static const double _h = 34;

  @override
  Widget build(BuildContext context) {
    final cols = [for (final it in items) if (data.totals.duePlan[it.key] != null) it];
    if (cols.isEmpty) {
      return const Text('No completed month in this selection yet.', style: TextStyle(color: kQpMuted));
    }
    final wName = MediaQuery.sizeOf(context).width < 600 ? 120.0 : _wNameWide;
    final ranked = [...data.projects]
      ..sort((a, b) => (averageRatio(a.totals, items) ?? 9).compareTo(averageRatio(b.totals, items) ?? 9));

    Widget head(String t, double w, {TextAlign align = TextAlign.center}) => Container(
          width: w,
          height: 48,
          padding: const EdgeInsets.symmetric(horizontal: 4),
          alignment: align == TextAlign.left ? Alignment.centerLeft : Alignment.center,
          child: Text(t,
              textAlign: align,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: kQpMuted, height: 1.1)),
        );

    Widget cell(QpTotals t, QpItem it) {
      final r = t.ratio(it.key);
      return Tooltip(
        message: r == null
            ? '${it.label}: not planned'
            : '${it.label}\nAchieved ${fmtQty(t.dueAchieved[it.key] ?? 0)} of ${fmtQty(t.duePlan[it.key])} ${it.unit} planned to date'
                '\nWhole period plan: ${fmtQty(t.plan[it.key])}',
        child: Container(
          width: _wCell - 4,
          height: _h - 4,
          margin: const EdgeInsets.all(2),
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: r == null ? const Color(0xFFF6F7F9) : ratioFill(r),
            borderRadius: BorderRadius.circular(5),
          ),
          padding: const EdgeInsets.symmetric(horizontal: 3),
          child: FittedBox(
            fit: BoxFit.scaleDown,
            child: Text(r == null ? '–' : fmtPct(r),
                style: TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                    color: r == null ? const Color(0xFFB0B6BE) : ratioColor(r))),
          ),
        ),
      );
    }

    Widget avgCell(QpTotals t) {
      final r = averageRatio(t, items);
      return Container(
        width: _wCell,
        height: _h,
        alignment: Alignment.center,
        child: r == null ? const Text('–') : RatioPill(r, fontSize: 13),
      );
    }

    return _HScroll(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            head('Project', wName, align: TextAlign.left),
            head('Average', _wCell),
            for (final it in cols) head('${it.label}\n${it.unit}', _wCell),
          ]),
          const Divider(height: 1),
          for (final p in ranked)
            Row(children: [
              SizedBox(
                width: wName,
                child: Text(p.name,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: kQpInk)),
              ),
              avgCell(p.totals),
              for (final it in cols) cell(p.totals, it),
            ]),
          if (data.projects.length > 1) ...[
            const Divider(height: 1),
            Row(children: [
              SizedBox(
                width: wName,
                child: const Text('All projects', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w800, color: kQpInk)),
              ),
              avgCell(data.totals),
              for (final it in cols) cell(data.totals, it),
            ]),
          ],
        ]),
    );
  }
}

/// A horizontal scroller with an always-visible scrollbar. It owns its controller: without
/// one the scrollbar takes the page's vertical PrimaryScrollController and throws.
class _HScroll extends StatefulWidget {
  final Widget child;

  const _HScroll({required this.child});

  @override
  State<_HScroll> createState() => _HScrollState();
}

class _HScrollState extends State<_HScroll> {
  final _ctrl = ScrollController();

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => Scrollbar(
        controller: _ctrl,
        thumbVisibility: true,
        child: SingleChildScrollView(
          controller: _ctrl,
          scrollDirection: Axis.horizontal,
          padding: const EdgeInsets.only(bottom: 12),
          child: widget.child,
        ),
      );
}
