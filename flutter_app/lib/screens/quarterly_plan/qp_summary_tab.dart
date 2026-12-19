import 'package:flutter/material.dart';

import '../../services/download_service.dart' show downloadFileOnWeb;
import '../../services/quarterly_plan_api.dart';
import 'qp_analysis_view.dart';
import 'qp_bands.dart';
import 'qp_sheet_view.dart';
import 'qp_widgets.dart';

enum _View { sheet, analysis }

/// Tab 1: plan vs achieved for any projects, quarters and financial years.
class QpSummaryTab extends StatefulWidget {
  const QpSummaryTab({super.key});

  @override
  State<QpSummaryTab> createState() => _QpSummaryTabState();
}

class _QpSummaryTabState extends State<QpSummaryTab> {
  QpFilters? _filters;
  QpSummary? _data;
  bool _loading = true;
  bool _exporting = false;
  String? _error;

  // selection being edited, and the one the shown data was loaded with
  Set<int> _projects = {}; // empty = all projects
  Set<int> _quarters = {};
  Set<int> _years = {};
  (Set<int>, Set<int>, Set<int>)? _applied;

  _View _view = _View.sheet;
  bool _hideEmpty = true;
  bool _showTotals = true;
  bool _showPercent = true;

  @override
  void initState() {
    super.initState();
    qpBands.addListener(_onBands);
    loadBands();
    _init();
  }

  @override
  void dispose() {
    qpBands.removeListener(_onBands);
    super.dispose();
  }

  void _onBands() {
    if (mounted) setState(() {});
  }

  Future<void> _init() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final f = await QuarterlyPlanApi.filters();
      if (!mounted) return;
      setState(() {
        _filters = f;
        _projects = {};
        _quarters = {f.defaultQuarter};
        _years = {f.defaultFy};
      });
      await _apply();
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = e.toString().replaceFirst('Exception: ', '');
          _loading = false;
        });
      }
    }
  }

  bool get _dirty {
    final a = _applied;
    if (a == null) return true;
    bool same(Set<int> x, Set<int> y) => x.length == y.length && x.containsAll(y);
    return !same(a.$1, _projects) || !same(a.$2, _quarters) || !same(a.$3, _years);
  }

  Future<void> _apply() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    final sel = ({..._projects}, {..._quarters}, {..._years});
    try {
      final d = await QuarterlyPlanApi.summary(
        projectIds: sel.$1.toList(),
        quarters: sel.$2.toList(),
        fyYears: sel.$3.toList(),
      );
      if (mounted) {
        setState(() {
          _data = d;
          _applied = sel;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _export() async {
    final a = _applied;
    if (a == null) return;
    setState(() => _exporting = true);
    try {
      final (bytes, name) = await QuarterlyPlanApi.exportSummary(
          projectIds: a.$1.toList(), quarters: a.$2.toList(), fyYears: a.$3.toList());
      downloadFileOnWeb(bytes, name);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text(e.toString().replaceFirst('Exception: ', ''))));
      }
    } finally {
      if (mounted) setState(() => _exporting = false);
    }
  }

  // ─── filter pickers ─────────────────────────────────────────────────────

  String get _projectsText {
    final f = _filters;
    if (f == null) return '';
    if (_projects.isEmpty || _projects.length == f.projects.length) return 'All projects';
    if (_projects.length == 1) {
      return f.projects.firstWhere((p) => p.id == _projects.first, orElse: () => f.projects.first).name;
    }
    return '${_projects.length} projects';
  }

  String get _quartersText {
    final q = _quarters.toList()..sort();
    if (q.length == 4) return 'All quarters';
    return q.map((e) => 'Q$e').join(', ');
  }

  String get _yearsText {
    final y = _years.toList()..sort((a, b) => b.compareTo(a));
    if (y.length == 1) return fyLabel(y.first);
    return '${y.length} years';
  }

  Future<void> _pickProjects() async {
    final f = _filters!;
    final picked = await showMultiSelectDialog<int>(
      context: context,
      title: 'Projects',
      searchable: f.projects.length > 6,
      emptyMeans: 'All projects',
      options: [for (final p in f.projects) MultiOption(value: p.id, label: p.name, subtitle: p.code)],
      selected: _projects.isEmpty ? f.projects.map((p) => p.id).toSet() : _projects,
    );
    if (picked == null) return;
    setState(() => _projects = picked.length == f.projects.length ? {} : picked);
  }

  Future<void> _pickQuarters() async {
    final picked = await showMultiSelectDialog<int>(
      context: context,
      title: 'Quarters',
      requireOne: true,
      options: [
        for (final q in [1, 2, 3, 4]) MultiOption(value: q, label: 'Q$q', subtitle: kQuarterMonths[q]),
      ],
      selected: _quarters,
    );
    if (picked != null) setState(() => _quarters = picked);
  }

  Future<void> _pickYears() async {
    final f = _filters!;
    final picked = await showMultiSelectDialog<int>(
      context: context,
      title: 'Financial years',
      requireOne: true,
      options: [
        for (final y in f.fyOptions)
          MultiOption(
            value: y.fyYear,
            label: y.label,
            subtitle: 'Apr ${y.fyYear} – Mar ${y.fyYear + 1}',
            disabled: y.disabled,
            disabledReason: 'Future year — not available yet',
          ),
      ],
      selected: _years,
    );
    if (picked != null) setState(() => _years = picked);
  }

  // ─── build ──────────────────────────────────────────────────────────────

  List<QpItem> get _items {
    final d = _data;
    if (d == null) return [];
    if (!_hideEmpty) return d.items;
    return d.items.where((it) => d.totals.plan.containsKey(it.key) || d.totals.achieved.containsKey(it.key)).toList();
  }

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(builder: (context, c) {
      // The page scrolls; the sheet / analysis panel gets nearly a full screen of its own.
      final panelH = (c.maxHeight - 60).clamp(420.0, 2000.0);
      final pad = c.maxWidth < 600 ? 12.0 : 24.0;
      return SingleChildScrollView(
        padding: EdgeInsets.fromLTRB(pad, 16, pad, 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _filterBar(c.maxWidth - 2 * pad),
            const SizedBox(height: 14),
            _body(panelH),
          ],
        ),
      );
    });
  }

  Widget _filterBar(double width) {
    final f = _filters;
    // On phones the fields take the full width (quarter and year side by side).
    final inner = width - 32; // padding 14 + border 1, each side, plus rounding room
    final phone = width < 600;
    final wProject = phone ? inner : 260.0;
    final wHalf = phone ? (inner - 12) / 2 : 170.0;
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: kQpBorder),
      ),
      child: Wrap(
        spacing: 12,
        runSpacing: 12,
        crossAxisAlignment: WrapCrossAlignment.end,
        children: [
          FilterField(
            label: 'PROJECT NAME',
            value: f == null ? '…' : _projectsText,
            icon: Icons.apartment_outlined,
            width: wProject,
            onTap: f == null || f.projects.isEmpty ? null : _pickProjects,
          ),
          FilterField(
            label: 'QUARTER',
            value: f == null ? '…' : _quartersText,
            icon: Icons.date_range_outlined,
            width: wHalf,
            onTap: f == null ? null : _pickQuarters,
          ),
          FilterField(
            label: 'FINANCIAL YEAR',
            value: f == null ? '…' : _yearsText,
            icon: Icons.calendar_today_outlined,
            width: wHalf,
            onTap: f == null ? null : _pickYears,
          ),
          SizedBox(
            height: 40,
            width: phone ? wHalf : null,
            child: FilledButton.icon(
              style: FilledButton.styleFrom(
                backgroundColor: kQpBrand,
                padding: const EdgeInsets.symmetric(horizontal: 18),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              onPressed: f == null || _loading ? null : _apply,
              icon: const Icon(Icons.search, size: 18),
              label: Text(_dirty && _applied != null ? (phone ? 'Apply' : 'Apply changes') : (phone ? 'Show' : 'Show summary')),
            ),
          ),
          SizedBox(
            height: 40,
            width: phone ? wHalf : null,
            child: OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: kQpBrand,
                padding: const EdgeInsets.symmetric(horizontal: 14),
                shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
              ),
              onPressed: _data == null || _data!.projects.isEmpty || _exporting ? null : _export,
              icon: _exporting
                  ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.download_outlined, size: 18),
              label: Text(phone ? 'Excel' : 'Export Excel'),
            ),
          ),
        ],
      ),
    );
  }

  Widget _body(double panelH) {
    if (_loading && _data == null) {
      return const Padding(padding: EdgeInsets.all(48), child: Center(child: CircularProgressIndicator()));
    }
    if (_error != null) {
      return Padding(
        padding: const EdgeInsets.all(48),
        child: Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          const Icon(Icons.error_outline, color: kBad, size: 36),
          const SizedBox(height: 8),
          Text(_error!, style: const TextStyle(color: kBad)),
          const SizedBox(height: 12),
          OutlinedButton(onPressed: _filters == null ? _init : _apply, child: const Text('Try again')),
        ]),
        ),
      );
    }
    final d = _data;
    if (d == null) return const SizedBox();
    return Stack(children: [
      Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          _contextLine(d),
          const SizedBox(height: 12),
          if (d.projects.isEmpty)
            SizedBox(height: 320, child: _empty(d))
          else ...[
            _kpis(d),
            const SizedBox(height: 14),
            _viewBar(),
            const SizedBox(height: 10),
            SizedBox(
              height: panelH,
              child: _view == _View.sheet
                  ? QpSheetView(data: d, items: _items, showTotals: _showTotals, showPercent: _showPercent)
                  : QpAnalysisView(data: d, items: _items),
            ),
          ],
        ],
      ),
      if (_loading)
        const Positioned(top: 0, left: 0, right: 0, child: LinearProgressIndicator(minHeight: 2)),
    ]);
  }

  Widget _contextLine(QpSummary d) {
    return Wrap(
      spacing: 10,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        Text('Showing ${_periodText(d)}',
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700, color: kQpInk)),
        if (d.missingProjects.isNotEmpty)
          Tooltip(
            message: 'No plan for the selected period:\n${d.missingProjects.join('\n')}',
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
              decoration: BoxDecoration(
                color: const Color(0xFFFFF3E0),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFFFFCC80)),
              ),
              child: Row(mainAxisSize: MainAxisSize.min, children: [
                const Icon(Icons.info_outline, size: 14, color: kWarn),
                const SizedBox(width: 4),
                Text(
                  '${d.missingProjects.length} project${d.missingProjects.length == 1 ? '' : 's'} without a plan',
                  style: const TextStyle(fontSize: 12, color: kWarn, fontWeight: FontWeight.w600),
                ),
              ]),
            ),
          ),
        Tooltip(
          message: 'Achievement % compares completed months only. '
              'The running month (${_monthText(d.currentMonth)}) counts once it ends.',
          child: Row(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.help_outline, size: 14, color: kQpMuted),
            const SizedBox(width: 4),
            Text('% on completed months (${_monthText(d.currentMonth)} still running)',
                style: const TextStyle(fontSize: 12, color: kQpMuted)),
          ]),
        ),
        if (_dirty && _applied != null)
          const Text('Filters changed — press Apply changes',
              style: TextStyle(fontSize: 12, color: kQpBrand, fontStyle: FontStyle.italic)),
      ],
    );
  }

  /// "Q3 FY 2026-27", or for many periods "Q1, Q2, Q3, Q4 · FY 2025-26, FY 2026-27".
  String _periodText(QpSummary d) {
    if (d.periodLabels.length <= 2) return d.periodLabels.join(' · ');
    final q = d.quarters.length == 4 ? 'All quarters' : d.quarters.map((e) => 'Q$e').join(', ');
    return '$q · ${d.fyYears.map(fyLabel).join(', ')}';
  }

  static const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

  String _monthText(String ym) {
    final p = ym.split('-');
    if (p.length != 2) return ym;
    return '${_months[int.parse(p[1]) - 1]}-${p[0].substring(2)}';
  }

  Widget _empty(QpSummary d) {
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: kQpBorder),
      ),
      child: Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Icon(Icons.event_note_outlined, size: 48, color: Colors.grey.shade400),
          const SizedBox(height: 12),
          Text('No quarterly plan for ${d.periodLabels.join(', ')}',
              style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kQpInk)),
          const SizedBox(height: 4),
          const Text('Plans are made in the Quantity Planning Sheet tab. Try another quarter or year.',
              style: TextStyle(color: kQpMuted)),
        ]),
      ),
    );
  }

  Widget _kpis(QpSummary d) {
    final reporting = d.projects.length;
    final total = reporting + d.missingProjects.length;
    final overall = averageRatio(d.totals, d.items);
    final levels = qpBands.value.levels;
    final counts = {for (final b in levels) b.key: 0};
    var pairs = 0;
    for (final p in d.projects) {
      for (final it in d.items) {
        if (it.derived) continue;
        final r = p.totals.ratio(it.key);
        if (r == null) continue;
        pairs++;
        counts[bandOf(r, levels).key] = counts[bandOf(r, levels).key]! + 1;
      }
    }
    final projects = KpiCard(
      label: 'Projects with a plan',
      value: '$reporting / $total',
      caption: d.missingProjects.isEmpty ? 'All selected projects' : '${d.missingProjects.length} missing',
      icon: Icons.apartment,
    );
    final average = KpiCard(
      label: 'Average achievement',
      value: overall == null ? '–' : fmtPct(overall),
      caption: 'Mean over work items',
      icon: Icons.speed,
      color: overall == null ? kQpBrand : ratioColor(overall),
    );
    final mix = _BandMix(levels: levels, counts: counts, total: pairs);
    return LayoutBuilder(builder: (context, c) {
      final w = c.maxWidth;
      if (w >= 980) {
        return IntrinsicHeight(
          child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Expanded(flex: 2, child: projects),
            const SizedBox(width: 12),
            Expanded(flex: 2, child: average),
            const SizedBox(width: 12),
            Expanded(flex: 5, child: mix),
          ]),
        );
      }
      return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Expanded(child: projects),
          const SizedBox(width: 12),
          Expanded(child: average),
        ]),
        const SizedBox(height: 12),
        mix,
      ]);
    });
  }

  Widget _viewBar() {
    Widget toggle(String label, bool value, ValueChanged<bool> onChanged) => InkWell(
          onTap: () => onChanged(!value),
          borderRadius: BorderRadius.circular(6),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 2),
            child: Row(mainAxisSize: MainAxisSize.min, children: [
              SizedBox(
                width: 28,
                height: 28,
                child: Checkbox(value: value, onChanged: (v) => onChanged(v ?? false), activeColor: kQpBrand),
              ),
              Text(label, style: const TextStyle(fontSize: 13, color: kQpInk)),
            ]),
          ),
        );
    return Wrap(
      spacing: 16,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        SegmentedButton<_View>(
          showSelectedIcon: false,
          style: SegmentedButton.styleFrom(
            selectedBackgroundColor: kQpBrand.withValues(alpha: 0.12),
            selectedForegroundColor: kQpBrand,
            visualDensity: VisualDensity.compact,
          ),
          segments: const [
            ButtonSegment(value: _View.sheet, icon: Icon(Icons.table_chart_outlined, size: 18), label: Text('Sheet')),
            ButtonSegment(value: _View.analysis, icon: Icon(Icons.insights_outlined, size: 18), label: Text('Analysis')),
          ],
          selected: {_view},
          onSelectionChanged: (s) => setState(() => _view = s.first),
        ),
        toggle('Hide empty work items', _hideEmpty, (v) => setState(() => _hideEmpty = v)),
        if (_view == _View.sheet) ...[
          toggle('Quarter totals', _showTotals, (v) => setState(() => _showTotals = v)),
          toggle('Achievement % on Achieve rows', _showPercent, (v) => setState(() => _showPercent = v)),
        ],
      ],
    );
  }
}

/// How many project work items fall in each colour band, as a stacked bar and counts.
class _BandMix extends StatelessWidget {
  final List<QpBand> levels;
  final Map<String, int> counts;
  final int total;

  const _BandMix({required this.levels, required this.counts, required this.total});

  @override
  Widget build(BuildContext context) {
    // the only colour legend on the page, so it also opens the band editor
    return Tooltip(
      message: canEditBands ? 'Change the colour bands' : 'What the colours mean',
      child: InkWell(
      onTap: () => showBandsEditor(context),
      borderRadius: BorderRadius.circular(10),
      child: Container(
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(10),
          border: Border.all(color: kQpBorder),
        ),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Text('Work items by colour band ($total)',
                  style: const TextStyle(fontSize: 12, color: kQpMuted)),
            ),
            Icon(canEditBands ? Icons.edit_outlined : Icons.info_outline, size: 15, color: kQpBrand),
          ]),
          const SizedBox(height: 8),
          ClipRRect(
            borderRadius: BorderRadius.circular(5),
            child: SizedBox(
              height: 10,
              child: total == 0
                  ? Container(color: const Color(0xFFEEF1F5))
                  : Row(children: [
                      for (final b in levels)
                        if (counts[b.key]! > 0)
                          Expanded(flex: counts[b.key]!, child: Container(color: kBandSolid[b.key])),
                    ]),
            ),
          ),
          const SizedBox(height: 10),
          Wrap(spacing: 14, runSpacing: 8, children: [
            for (final b in levels)
              Tooltip(
                message: '${b.label}: ${bandMeaning(b.key)}',
                child: Row(mainAxisSize: MainAxisSize.min, children: [
                  Container(
                    width: 10,
                    height: 10,
                    decoration: BoxDecoration(color: kBandSolid[b.key], borderRadius: BorderRadius.circular(2)),
                  ),
                  const SizedBox(width: 5),
                  Text(bandRange(b), style: const TextStyle(fontSize: 12, color: kQpMuted)),
                  const SizedBox(width: 5),
                  Text('${counts[b.key]}',
                      style: TextStyle(fontSize: 15, fontWeight: FontWeight.w800, color: kBandText[b.key])),
                ]),
              ),
          ]),
        ]),
      ),
      ),
    );
  }
}
