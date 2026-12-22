import 'package:flutter/material.dart';

import '../../services/quarterly_plan_api.dart';
import 'qp_widgets.dart';

const double _rowH = 32;
const double _headH = 58;
const double _unitH = 24;

const Color _headFill = Color(0xFF8EA9DB);
const Color _unitFill = Color(0xFF8EA9DB);
const Color _unitText = Color(0xFFFFF59D);
const Color _typeFill = Color(0xFFE3E8F7);
const Color _projectFill = Color(0xFFE8ECF8);
const Color _planFill = Color(0xFFFFF4D6);
const Color _achFill = Color(0xFFF1F8EC);
const Color _totalFill = Color(0xFFE3EAF6);
const Color _line = Color(0xFFB8C2D3);
// month cell colours, first to third month of the quarter (as in the PQS sheet)
const List<Color> _monthFill = [Color(0xFFC6E0B4), Color(0xFFF8CBAD), Color(0xFFFFE699)];

enum _Kind { plan, achieve, qPlan, qAchieve, qPct }

class _Row {
  final _Kind kind;
  final String type;
  final String month;
  final Color monthFill;
  final Map<String, double> values;
  final Map<String, double> planRef; // for % on achieve rows
  final String? remarks;

  const _Row({
    required this.kind,
    required this.type,
    required this.month,
    required this.monthFill,
    required this.values,
    this.planRef = const {},
    this.remarks,
  });
}

/// The Summary Sheet laid out like the PQS Excel sheet: project / type / month frozen on the
/// left, one column per work item, header and units frozen on top.
class QpSheetView extends StatefulWidget {
  final QpSummary data;
  final List<QpItem> items;
  final bool showTotals;
  final bool showPercent;

  const QpSheetView({
    super.key,
    required this.data,
    required this.items,
    required this.showTotals,
    required this.showPercent,
  });

  @override
  State<QpSheetView> createState() => _QpSheetViewState();
}

class _QpSheetViewState extends State<QpSheetView> {
  final _headScroll = ScrollController();
  final _bodyH = ScrollController();
  final _bodyV = ScrollController();
  bool _syncing = false;

  @override
  void initState() {
    super.initState();
    _bodyH.addListener(() => _sync(_bodyH, _headScroll));
    _headScroll.addListener(() => _sync(_headScroll, _bodyH));
  }

  void _sync(ScrollController from, ScrollController to) {
    if (_syncing || !to.hasClients) return;
    _syncing = true;
    to.jumpTo(from.offset.clamp(0, to.position.maxScrollExtent));
    _syncing = false;
  }

  @override
  void dispose() {
    _headScroll.dispose();
    _bodyH.dispose();
    _bodyV.dispose();
    super.dispose();
  }

  // Column widths: narrower on phones so the frozen columns leave room for the figures.
  bool _compact = false;
  // On phones the Sr / Project columns go away; the project name heads its block instead.
  double get _wSr => _compact ? 0 : 40;
  double get _wProject => _compact ? 0 : 160;
  double get _wType => _compact ? 64 : 96;
  double get _wMonth => _compact ? 66 : 84;
  static const double _blockHeadH = 40;

  String _typeText(_Row r) {
    if (!_compact) return r.type;
    return switch (r.kind) {
      _Kind.plan => 'Plan',
      _Kind.achieve => 'Achieve',
      _Kind.qPlan => 'Plan tot.',
      _Kind.qAchieve => 'Ach. tot.',
      _Kind.qPct => 'Ach. %',
    };
  }
  double get _wItem => _compact ? 92 : 108;
  double get _wRemarks => _compact ? 180 : 240;
  double get _leftW => _wSr + _wProject + _wType + _wMonth;

  double get _rightW => widget.items.length * _wItem + _wRemarks;

  List<_Row> _rowsOf(QpProjectSummary p) {
    final rows = <_Row>[];
    for (final plan in p.plans) {
      for (var i = 0; i < plan.months.length; i++) {
        final m = plan.months[i];
        final fill = _monthFill[i % 3];
        rows.add(_Row(kind: _Kind.plan, type: 'Plan', month: m.label, monthFill: fill, values: m.plan, remarks: m.planRemarks));
        rows.add(_Row(
            kind: _Kind.achieve,
            type: 'Achieve',
            month: m.label,
            monthFill: fill,
            values: m.achieved,
            planRef: m.plan,
            remarks: m.achieveRemarks));
      }
      if (widget.showTotals) {
        final q = 'Q${plan.quarter} ${fyLabel(plan.fyYear).substring(3)}';
        rows.add(_Row(kind: _Kind.qPlan, type: 'Plan total', month: q, monthFill: _totalFill, values: plan.totals.plan));
        rows.add(_Row(
            kind: _Kind.qAchieve, type: 'Achieve total', month: q, monthFill: _totalFill, values: plan.totals.achieved));
        final pct = <String, double>{
          for (final it in widget.items)
            if (plan.totals.ratio(it.key) != null) it.key: plan.totals.ratio(it.key)!,
        };
        // % compares completed months only: label it with the last one counted
        final closed = plan.months.where((m) => m.month.compareTo(widget.data.currentMonth) < 0).toList();
        final upTo = closed.isEmpty
            ? 'not due yet'
            : (closed.length == plan.months.length ? q : 'to ${closed.last.label}');
        rows.add(_Row(kind: _Kind.qPct, type: 'Achieved %', month: upTo, monthFill: _totalFill, values: pct));
      }
    }
    return rows;
  }

  @override
  Widget build(BuildContext context) {
    _compact = MediaQuery.sizeOf(context).width < 600;
    final blocks = [for (final p in widget.data.projects) (p, _rowsOf(p))];
    return Container(
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border.all(color: _line),
        borderRadius: BorderRadius.circular(6),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        children: [
          // frozen header
          Row(
            children: [
              _leftHeader(),
              Expanded(
                child: SingleChildScrollView(
                  controller: _headScroll,
                  scrollDirection: Axis.horizontal,
                  physics: const ClampingScrollPhysics(),
                  child: _rightHeader(),
                ),
              ),
            ],
          ),
          Expanded(
            child: Scrollbar(
              controller: _bodyV,
              thumbVisibility: true,
              child: SingleChildScrollView(
                controller: _bodyV,
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    SizedBox(
                      width: _leftW,
                      child: Column(children: [
                        for (var i = 0; i < blocks.length; i++) _leftBlock(i + 1, blocks[i].$1, blocks[i].$2),
                      ]),
                    ),
                    Expanded(
                      child: Scrollbar(
                        controller: _bodyH,
                        thumbVisibility: true,
                        notificationPredicate: (n) => n.depth == 0,
                        child: SingleChildScrollView(
                          controller: _bodyH,
                          scrollDirection: Axis.horizontal,
                          physics: const ClampingScrollPhysics(),
                          child: SizedBox(
                            width: _rightW,
                            child: Column(children: [
                              for (final b in blocks) ...[
                                if (_compact)
                                  Container(
                                    height: _blockHeadH,
                                    decoration: const BoxDecoration(
                                        color: _projectFill, border: Border(bottom: BorderSide(color: _line))),
                                  ),
                                for (var r = 0; r < b.$2.length; r++) _rightRow(b.$2[r], last: r == b.$2.length - 1),
                              ],
                              const SizedBox(height: 14), // room for the scrollbar
                            ]),
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  // ─── header ─────────────────────────────────────────────────────────────

  Widget _hCell(String text, double w, {double h = _headH, Color fill = _headFill, Color fg = kQpInk, double size = 12}) {
    return Container(
      width: w,
      height: h,
      padding: const EdgeInsets.symmetric(horizontal: 6),
      alignment: Alignment.centerLeft,
      decoration: BoxDecoration(
        color: fill,
        border: const Border(right: BorderSide(color: _line), bottom: BorderSide(color: _line)),
      ),
      child: Text(text,
          maxLines: 3,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: size, fontWeight: FontWeight.w700, color: fg, height: 1.15)),
    );
  }

  Widget _leftHeader() => SizedBox(
        width: _leftW,
        child: _compact
            ? Column(children: [
                Row(children: [_hCell('Type', _wType), _hCell('Month', _wMonth)]),
                Row(children: [
                  _hCell('UNIT', _wType, h: _unitH, fill: _unitFill, fg: _unitText, size: 11),
                  _hCell('', _wMonth, h: _unitH, fill: _unitFill),
                ]),
              ])
            : Column(children: [
          Row(children: [
            _hCell('Sr. No.', _wSr),
            _hCell('Project Name', _wProject),
            _hCell('Type', _wType),
            _hCell('Month', _wMonth),
          ]),
          Row(children: [
            _hCell('', _wSr, h: _unitH, fill: _unitFill),
            _hCell('UNIT', _wProject, h: _unitH, fill: _unitFill, fg: _unitText, size: 11),
            _hCell('', _wType, h: _unitH, fill: _unitFill),
            _hCell('', _wMonth, h: _unitH, fill: _unitFill),
          ]),
        ]),
      );

  Widget _rightHeader() => SizedBox(
        width: _rightW,
        child: Column(children: [
          Row(children: [
            for (final it in widget.items) _hCell(it.label, _wItem),
            _hCell('REMARKS', _wRemarks),
          ]),
          Row(children: [
            for (final it in widget.items) _hCell(it.unit, _wItem, h: _unitH, fill: _unitFill, fg: _unitText, size: 11),
            _hCell('', _wRemarks, h: _unitH, fill: _unitFill),
          ]),
        ]),
      );

  // ─── body ───────────────────────────────────────────────────────────────

  bool _isTotal(_Kind k) => k == _Kind.qPlan || k == _Kind.qAchieve || k == _Kind.qPct;

  Color _rowFill(_Kind k) => switch (k) {
        _Kind.plan => _planFill,
        _Kind.achieve => _achFill,
        _ => _totalFill,
      };

  Widget _typeMonthColumn(List<_Row> rows) => Column(children: [
        for (var i = 0; i < rows.length; i++)
          Row(children: [
            _leftCell(_typeText(rows[i]), _wType, _isTotal(rows[i].kind) ? _totalFill : _typeFill,
                bold: true, last: i == rows.length - 1),
            _leftCell(rows[i].month, _wMonth, rows[i].monthFill,
                bold: _isTotal(rows[i].kind), last: i == rows.length - 1),
          ]),
      ]);

  Widget _leftBlock(int sr, QpProjectSummary p, List<_Row> rows) {
    if (_compact) {
      return Column(children: [
        Tooltip(
          message: p.name,
          child: Container(
            width: _leftW,
            height: _blockHeadH,
            padding: const EdgeInsets.symmetric(horizontal: 6),
            alignment: Alignment.centerLeft,
            decoration: const BoxDecoration(
                color: _projectFill, border: Border(right: BorderSide(color: _line), bottom: BorderSide(color: _line))),
            child: Text('$sr. ${p.name}',
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 12, color: kQpInk, height: 1.15)),
          ),
        ),
        _typeMonthColumn(rows),
      ]);
    }
    final h = rows.length * _rowH;
    const blockBorder = Border(right: BorderSide(color: _line), bottom: BorderSide(color: Color(0xFF7F8CA3), width: 1.2));
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: _wSr,
          height: h,
          alignment: Alignment.topCenter,
          padding: const EdgeInsets.only(top: 8),
          decoration: const BoxDecoration(color: _projectFill, border: blockBorder),
          child: Text('$sr', style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13)),
        ),
        Container(
          width: _wProject,
          height: h,
          alignment: Alignment.topCenter,
          padding: const EdgeInsets.fromLTRB(8, 8, 8, 0),
          decoration: const BoxDecoration(color: _projectFill, border: blockBorder),
          child: Text(p.name,
              textAlign: TextAlign.center,
              style: const TextStyle(fontWeight: FontWeight.w700, fontSize: 13, color: kQpInk)),
        ),
        _typeMonthColumn(rows),
      ],
    );
  }

  Widget _leftCell(String text, double w, Color fill, {bool bold = false, bool last = false}) {
    return Container(
      width: w,
      height: _rowH,
      padding: const EdgeInsets.symmetric(horizontal: 6),
      alignment: Alignment.centerLeft,
      decoration: BoxDecoration(
        color: fill,
        border: Border(
          right: const BorderSide(color: _line),
          bottom: last ? const BorderSide(color: Color(0xFF7F8CA3), width: 1.2) : const BorderSide(color: _line),
        ),
      ),
      child: Text(text,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 12.5, fontWeight: bold ? FontWeight.w700 : FontWeight.w500, color: kQpInk)),
    );
  }

  Widget _rightRow(_Row row, {required bool last}) {
    final fill = _rowFill(row.kind);
    final bottom = last ? const BorderSide(color: Color(0xFF7F8CA3), width: 1.2) : const BorderSide(color: _line);
    final bold = _isTotal(row.kind);
    return Row(children: [
      for (final it in widget.items)
        Container(
          width: _wItem,
          height: _rowH,
          padding: const EdgeInsets.symmetric(horizontal: 6),
          decoration: BoxDecoration(
            color: row.kind == _Kind.qPct && row.values[it.key] != null ? ratioFill(row.values[it.key]!) : fill,
            border: Border(right: const BorderSide(color: _line), bottom: bottom),
          ),
          child: _valueCell(row, it, bold),
        ),
      Container(
        width: _wRemarks,
        height: _rowH,
        padding: const EdgeInsets.symmetric(horizontal: 6),
        alignment: Alignment.centerLeft,
        decoration: BoxDecoration(color: fill, border: Border(right: const BorderSide(color: _line), bottom: bottom)),
        child: row.remarks == null
            ? null
            : Tooltip(
                message: row.remarks!,
                child: Text(row.remarks!,
                    overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12, color: kQpMuted)),
              ),
      ),
    ]);
  }

  Widget _valueCell(_Row row, QpItem it, bool bold) {
    final v = row.values[it.key];
    if (row.kind == _Kind.qPct) {
      return Align(
        alignment: Alignment.centerRight,
        child: v == null
            ? null
            : FittedBox(
                fit: BoxFit.scaleDown,
                child: Text(fmtPct(v),
                    style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700, color: ratioColor(v))),
              ),
      );
    }
    final text = Text(fmtQty(v),
        style: TextStyle(fontSize: 12.5, fontWeight: bold ? FontWeight.w700 : FontWeight.w500, color: kQpInk));
    final isAch = row.kind == _Kind.achieve || row.kind == _Kind.qAchieve;
    final plan = row.planRef[it.key];
    if (!isAch || !widget.showPercent || v == null || plan == null || plan == 0) {
      return Align(alignment: Alignment.centerRight, child: text);
    }
    // the % pill and the quantity share a narrow cell: the quantity keeps its size and the
    // pill shrinks only when the two don't fit side by side
    return Row(
      children: [
        Expanded(child: Align(alignment: Alignment.centerLeft, child: RatioPill(v / plan, fontSize: 9.5))),
        const SizedBox(width: 3),
        text,
      ],
    );
  }
}
