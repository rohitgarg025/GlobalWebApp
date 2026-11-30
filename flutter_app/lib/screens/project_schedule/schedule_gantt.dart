import 'dart:math' as math;

import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'sheet/parsers.dart';
import 'sheet/sheet_controller.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kDone = Color(0xFF003D7A);
const Color _kGroup = Color(0xFF1A1A2E);
const Color _kBaseline = Color(0xFF9CA3AF);
const Color _kStatus = Color(0xFFD32F2F);

/// Gantt chart drawn beside the grid, one line per grid row.
class ScheduleGantt extends StatefulWidget {
  final SheetController controller;
  final ScrollController vertical;
  final double rowHeight;
  final double headerHeight;

  /// Day the red status line is drawn on (the as-of date, or today).
  final DateTime statusDate;

  const ScheduleGantt({
    super.key,
    required this.controller,
    required this.vertical,
    required this.rowHeight,
    required this.headerHeight,
    required this.statusDate,
  });

  @override
  State<ScheduleGantt> createState() => _ScheduleGanttState();
}

class _ScheduleGanttState extends State<ScheduleGantt> {
  static const _zooms = [2.5, 6.0, 14.0, 28.0]; // px per day: month … day
  int _zoom = 2;
  final _horizontal = ScrollController();
  final _portal = OverlayPortalController();
  SheetRow? _hovered;
  Offset _pointer = Offset.zero;

  SheetController get c => widget.controller;
  double get _pxPerDay => _zooms[_zoom];

  @override
  void initState() {
    super.initState();
    c.addListener(_changed);
  }

  @override
  void dispose() {
    c.removeListener(_changed);
    _horizontal.dispose();
    super.dispose();
  }

  void _changed() {
    if (mounted) setState(() {});
  }

  (DateTime, DateTime)? _range() {
    DateTime? lo, hi;
    void take(DateTime? d) {
      if (d == null) return;
      if (lo == null || d.isBefore(lo!)) lo = d;
      if (hi == null || d.isAfter(hi!)) hi = d;
    }

    for (final r in c.rows) {
      if (r.isGroup) continue;
      take(r.start);
      take(r.finish);
      take(r.bStart);
      take(r.bFinish);
    }
    if (lo == null || hi == null) return null;
    return (lo!.subtract(const Duration(days: 7)), hi!.add(const Duration(days: 21)));
  }

  @override
  Widget build(BuildContext context) {
    final range = _range();
    if (range == null) {
      return Center(
        child: Text(
          'Bars appear here as you enter days and dates',
          style: TextStyle(color: Colors.grey.shade500, fontSize: 13),
        ),
      );
    }
    final (minDate, maxDate) = range;
    final days = maxDate.difference(minDate).inDays + 1;
    final width = days * _pxPerDay;
    final height = c.displayRowCount * widget.rowHeight;

    return Stack(
      children: [
        Scrollbar(
          controller: _horizontal,
          thumbVisibility: true,
          notificationPredicate: (n) => n.depth == 0,
          child: SingleChildScrollView(
            controller: _horizontal,
            scrollDirection: Axis.horizontal,
            child: SizedBox(
              width: width,
              child: Column(
                children: [
                  SizedBox(
                    height: widget.headerHeight,
                    width: width,
                    child: CustomPaint(
                      painter: _HeaderPainter(minDate: minDate, days: days, pxPerDay: _pxPerDay),
                    ),
                  ),
                  Expanded(
                    child: SingleChildScrollView(
                      controller: widget.vertical,
                      child: OverlayPortal(
                        controller: _portal,
                        overlayChildBuilder: _hoverCard,
                        child: MouseRegion(
                          onHover: (e) => _hover(e, minDate),
                          onExit: (_) {
                            _portal.hide();
                            if (_hovered != null) setState(() => _hovered = null);
                          },
                          child: GestureDetector(
                            onTapDown: (d) {
                              final i = d.localPosition.dy ~/ widget.rowHeight;
                              if (c.rowAt(i) != null) c.select(CellPos(i, c.nameColIndex));
                            },
                            child: SizedBox(
                              width: width,
                              height: height,
                              child: CustomPaint(
                                painter: _BodyPainter(
                                  c: c,
                                  minDate: minDate,
                                  days: days,
                                  pxPerDay: _pxPerDay,
                                  rowHeight: widget.rowHeight,
                                  statusDate: widget.statusDate,
                                  version: c.changeCount,
                                  selTop: c.selTop,
                                  selBottom: c.selBottom,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
        Positioned(
          right: 10,
          top: 4,
          child: Material(
            color: Colors.white,
            elevation: 1,
            borderRadius: BorderRadius.circular(6),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                IconButton(
                  tooltip: 'Zoom out',
                  visualDensity: VisualDensity.compact,
                  iconSize: 16,
                  onPressed: _zoom > 0 ? () => setState(() => _zoom--) : null,
                  icon: const Icon(Icons.zoom_out),
                ),
                IconButton(
                  tooltip: 'Zoom in',
                  visualDensity: VisualDensity.compact,
                  iconSize: 16,
                  onPressed: _zoom < _zooms.length - 1 ? () => setState(() => _zoom++) : null,
                  icon: const Icon(Icons.zoom_in),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  void _hover(PointerHoverEvent e, DateTime minDate) {
    final i = e.localPosition.dy ~/ widget.rowHeight;
    final r = c.rowAt(i);
    SheetRow? hit;
    if (r != null && r.start != null && r.finish != null) {
      final x1 = r.start!.difference(minDate).inDays * _pxPerDay;
      final x2 = (r.finish!.difference(minDate).inDays + 1) * _pxPerDay;
      if (e.localPosition.dx >= x1 - 4 && e.localPosition.dx <= x2 + 4) hit = r;
    }
    if (hit == null) {
      if (_hovered != null) {
        _portal.hide();
        setState(() => _hovered = null);
      }
      return;
    }
    setState(() {
      _hovered = hit;
      _pointer = e.position;
    });
    _portal.show();
  }

  Widget _hoverCard(BuildContext ctx) {
    final r = _hovered;
    if (r == null) return const SizedBox.shrink();
    final lines = <(String, String)>[
      if (r.code.isNotEmpty) ('ID', r.code),
      if (!r.isGroup && c.floorName(r).isNotEmpty) ('Floor', c.floorName(r)),
      if (r.start != null) ('Start', fmtDmy(r.start!)),
      if (r.finish != null) ('Finish', fmtDmy(r.finish!)),
      if (r.days != null) ('Duration', r.days == 0 ? 'Milestone' : '${r.days} days'),
      if (r.preds.isNotEmpty) ('Predecessors', c.predText(r)),
      if (r.qty != null) ('Quantity', '${fmtNumber(r.qty)} ${r.unit ?? ''}'.trim()),
      if (r.pct != null)
        (
          'Done',
          '${fmtNumber(r.pct)}%${r.qtyDone != null && !r.isGroup ? ' (${fmtNumber(r.qtyDone)} ${r.unit ?? ''})' : ''}',
        ),
      if (r.actStart != null) ('Actual start', fmtDmy(r.actStart!)),
      if (r.actFinish != null) ('Actual finish', fmtDmy(r.actFinish!)),
      if (r.bFinish != null) ('Baseline', '${fmtDmy(r.bStart!)} – ${fmtDmy(r.bFinish!)}'),
      if (r.variance != null && r.variance != 0)
        ('Variance', r.variance! > 0 ? '${r.variance} days late' : '${-r.variance!} days early'),
    ];
    const cardW = 260.0;
    final screen = MediaQuery.sizeOf(ctx);
    final estH = 46.0 + lines.length * 19;
    var left = _pointer.dx + 14;
    if (left + cardW > screen.width - 8) left = _pointer.dx - cardW - 14;
    var top = _pointer.dy + 14;
    if (top + estH > screen.height - 8) top = _pointer.dy - estH - 8;
    return Positioned(
      left: math.max(8, left),
      top: math.max(8, top),
      child: IgnorePointer(
        child: Material(
          elevation: 6,
          borderRadius: BorderRadius.circular(8),
          color: Colors.white,
          child: Container(
            width: cardW,
            padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(8),
              border: Border(left: BorderSide(color: r.isGroup ? _kGroup : _kBrand, width: 4)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  r.name,
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w700),
                ),
                const SizedBox(height: 6),
                for (final (label, value) in lines)
                  Padding(
                    padding: const EdgeInsets.only(top: 3),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        SizedBox(
                          width: 92,
                          child: Text(label, style: TextStyle(fontSize: 11, color: Colors.grey.shade600)),
                        ),
                        Expanded(
                          child: Text(
                            value,
                            style: const TextStyle(fontSize: 11, fontWeight: FontWeight.w500),
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

const _months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

class _HeaderPainter extends CustomPainter {
  final DateTime minDate;
  final int days;
  final double pxPerDay;

  const _HeaderPainter({required this.minDate, required this.days, required this.pxPerDay});

  @override
  void paint(Canvas canvas, Size size) {
    canvas.drawRect(Offset.zero & size, Paint()..color = Colors.grey.shade50);
    final line = Paint()
      ..color = Colors.grey.shade300
      ..strokeWidth = 1;
    final light = Paint()
      ..color = Colors.grey.shade200
      ..strokeWidth = 1;
    final mid = size.height / 2;
    const monthStyle = TextStyle(fontSize: 11, color: Color(0xFF6B7280), fontWeight: FontWeight.w600);
    const dayStyle = TextStyle(fontSize: 9.5, color: Color(0xFF9CA3AF));

    var cursor = DateTime(minDate.year, minDate.month, 1);
    final end = minDate.add(Duration(days: days));
    while (cursor.isBefore(end)) {
      final x = cursor.difference(minDate).inDays * pxPerDay;
      canvas.drawLine(Offset(x, 0), Offset(x, size.height), line);
      final label = pxPerDay < 4 ? _months[cursor.month - 1] : '${_months[cursor.month - 1]} ${cursor.year}';
      final tp = TextPainter(
        text: TextSpan(text: label, style: monthStyle),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(canvas, Offset(math.max(x, 0) + 4, (mid - tp.height) / 2));
      cursor = DateTime(cursor.year, cursor.month + 1, 1);
    }
    // Lower band: days when zoomed in, week starts otherwise.
    for (var i = 0; i < days; i++) {
      final d = minDate.add(Duration(days: i));
      final x = i * pxPerDay;
      final show = pxPerDay >= 14 || (pxPerDay >= 6 && d.weekday == DateTime.monday);
      if (!show) continue;
      canvas.drawLine(Offset(x, mid), Offset(x, size.height), light);
      final tp = TextPainter(
        text: TextSpan(text: '${d.day}', style: dayStyle),
        textDirection: TextDirection.ltr,
      )..layout();
      tp.paint(canvas, Offset(x + 2, mid + (mid - tp.height) / 2));
    }
    canvas.drawLine(Offset(0, mid), Offset(size.width, mid), light);
    canvas.drawLine(Offset(0, size.height - 0.5), Offset(size.width, size.height - 0.5), line);
  }

  @override
  bool shouldRepaint(_HeaderPainter old) =>
      old.minDate != minDate || old.days != days || old.pxPerDay != pxPerDay;
}

class _BodyPainter extends CustomPainter {
  final SheetController c;
  final DateTime minDate;
  final int days;
  final double pxPerDay;
  final double rowHeight;
  final DateTime statusDate;
  final int version;
  final int selTop;
  final int selBottom;

  const _BodyPainter({
    required this.c,
    required this.minDate,
    required this.days,
    required this.pxPerDay,
    required this.rowHeight,
    required this.statusDate,
    required this.version,
    required this.selTop,
    required this.selBottom,
  });

  double _x(DateTime d) => d.difference(minDate).inDays * pxPerDay;

  @override
  void paint(Canvas canvas, Size size) {
    final rows = c.visible;
    final lines = Paint()
      ..color = Colors.grey.shade100
      ..strokeWidth = 1;
    final monthLine = Paint()
      ..color = Colors.grey.shade200
      ..strokeWidth = 1;
    final select = Paint()..color = const Color(0x140066CC);
    final weekend = Paint()..color = const Color(0xFFF7F8FA);

    if (pxPerDay >= 6) {
      for (var i = 0; i < days; i++) {
        final d = minDate.add(Duration(days: i));
        if (d.weekday == DateTime.sunday) {
          canvas.drawRect(Rect.fromLTWH(i * pxPerDay, 0, pxPerDay, size.height), weekend);
        }
      }
    }
    final count = (size.height / rowHeight).ceil();
    for (var i = 0; i < count; i++) {
      final y = i * rowHeight;
      if (i >= selTop && i <= selBottom && i < rows.length) {
        canvas.drawRect(Rect.fromLTWH(0, y, size.width, rowHeight), select);
      }
      canvas.drawLine(Offset(0, y + rowHeight), Offset(size.width, y + rowHeight), lines);
    }
    var cursor = DateTime(minDate.year, minDate.month, 1);
    final end = minDate.add(Duration(days: days));
    while (cursor.isBefore(end)) {
      final x = _x(cursor);
      canvas.drawLine(Offset(x, 0), Offset(x, size.height), monthLine);
      cursor = DateTime(cursor.year, cursor.month + 1, 1);
    }

    final rowOf = <int, int>{for (var i = 0; i < rows.length; i++) rows[i].uid: i};
    _drawLinks(canvas, rows, rowOf);

    final barPaint = Paint()..color = _kBrand;
    final donePaint = Paint()..color = _kDone;
    final groupPaint = Paint()..color = _kGroup;
    final basePaint = Paint()..color = _kBaseline;
    for (var i = 0; i < rows.length; i++) {
      final r = rows[i];
      final y = i * rowHeight;
      if (r.bStart != null && r.bFinish != null && !r.isGroup) {
        final bx1 = _x(r.bStart!), bx2 = _x(r.bFinish!) + pxPerDay;
        canvas.drawRect(Rect.fromLTWH(bx1, y + rowHeight - 8, math.max(bx2 - bx1, 2), 4), basePaint);
      }
      if (r.start == null || r.finish == null) continue;
      if (r.isGroup && !c.hasChildren(r)) continue;
      final x1 = _x(r.start!);
      final x2 = _x(r.finish!) + pxPerDay;
      if (r.isGroup) {
        final top = y + rowHeight / 2 - 4;
        canvas.drawRect(Rect.fromLTWH(x1, top, x2 - x1, 5), groupPaint);
        for (final ex in [x1, x2]) {
          final dir = ex == x1 ? 1.0 : -1.0;
          canvas.drawPath(
            Path()
              ..moveTo(ex, top)
              ..lineTo(ex + dir * 5, top)
              ..lineTo(ex, top + 10)
              ..close(),
            groupPaint,
          );
        }
        if ((r.pct ?? 0) > 0) _label(canvas, '${fmtNumber(r.pct)}%', x2 + 4, y, Colors.grey.shade700);
        continue;
      }
      if (r.days == 0) {
        final cx = x1, cy = y + rowHeight / 2 - 2;
        canvas.drawPath(
          Path()
            ..moveTo(cx, cy - 6)
            ..lineTo(cx + 6, cy)
            ..lineTo(cx, cy + 6)
            ..lineTo(cx - 6, cy)
            ..close(),
          groupPaint,
        );
        _label(canvas, r.name, cx + 9, y, Colors.grey.shade800);
        continue;
      }
      final barH = rowHeight - 14;
      final top = y + 4;
      final rect = RRect.fromRectAndRadius(Rect.fromLTWH(x1, top, x2 - x1, barH), const Radius.circular(3));
      canvas.drawRRect(rect, barPaint);
      final pct = (r.pct ?? 0).clamp(0, 100) / 100;
      if (pct > 0) {
        canvas.save();
        canvas.clipRRect(rect);
        canvas.drawRect(Rect.fromLTWH(x1, top, (x2 - x1) * pct, barH), donePaint);
        canvas.restore();
      }
      final room = x2 - x1 - 8;
      final tp = TextPainter(
        text: TextSpan(
          text: r.name,
          style: const TextStyle(fontSize: 10, color: Colors.white, fontWeight: FontWeight.w600),
        ),
        textDirection: TextDirection.ltr,
        maxLines: 1,
        ellipsis: '…',
      );
      if (room >= 24) {
        tp.layout(maxWidth: room);
        tp.paint(canvas, Offset(x1 + 4, top + (barH - tp.height) / 2));
      } else {
        _label(canvas, r.name, x2 + 4, y, Colors.grey.shade700);
      }
    }

    // Status line: progress is measured to here.
    final sx = _x(statusDate) + pxPerDay / 2;
    final status = Paint()
      ..color = _kStatus.withValues(alpha: 0.8)
      ..strokeWidth = 1.5;
    for (var y = 0.0; y < size.height; y += 8) {
      canvas.drawLine(Offset(sx, y), Offset(sx, y + 4), status);
    }
  }

  void _label(Canvas canvas, String text, double x, double y, Color color) {
    final tp = TextPainter(
      text: TextSpan(
        text: text,
        style: TextStyle(fontSize: 10, color: color),
      ),
      textDirection: TextDirection.ltr,
      maxLines: 1,
      ellipsis: '…',
    )..layout(maxWidth: 220);
    tp.paint(canvas, Offset(x, y + (rowHeight - 4 - tp.height) / 2));
  }

  void _drawLinks(Canvas canvas, List<SheetRow> rows, Map<int, int> rowOf) {
    final paint = Paint()
      ..color = const Color(0xFF6B7280).withValues(alpha: 0.7)
      ..strokeWidth = 1
      ..style = PaintingStyle.stroke;
    final head = Paint()..color = const Color(0xFF6B7280).withValues(alpha: 0.8);
    for (var i = 0; i < rows.length; i++) {
      final succ = rows[i];
      if (succ.start == null || succ.finish == null) continue;
      for (final l in succ.preds) {
        final j = rowOf[l.targetUid];
        if (j == null) continue;
        final pred = rows[j];
        if (pred.start == null || pred.finish == null) continue;
        final fromFinish = l.type == 'FS' || l.type == 'FF';
        final toFinish = l.type == 'FF' || l.type == 'SF';
        final fx = fromFinish ? _x(pred.finish!) + pxPerDay : _x(pred.start!);
        final tx = toFinish ? _x(succ.finish!) + pxPerDay : _x(succ.start!);
        final fy = j * rowHeight + (rowHeight - 6) / 2;
        final ty = i * rowHeight + (rowHeight - 6) / 2;
        // Out of the predecessor's end, along the gap between rows, into the successor.
        final sx = fx + (fromFinish ? 5 : -5);
        final ex = toFinish ? tx + 6 : tx - 6;
        final gapY = ty > fy ? i * rowHeight - 1 : (i + 1) * rowHeight - 1;
        final path = Path()
          ..moveTo(fx, fy)
          ..lineTo(sx, fy)
          ..lineTo(sx, gapY)
          ..lineTo(ex, gapY)
          ..lineTo(ex, ty)
          ..lineTo(tx, ty);
        canvas.drawPath(path, paint);
        final dir = toFinish ? -1.0 : 1.0; // arrow points into the bar
        canvas.drawPath(
          Path()
            ..moveTo(tx, ty)
            ..lineTo(tx - dir * 5, ty - 3.5)
            ..lineTo(tx - dir * 5, ty + 3.5)
            ..close(),
          head,
        );
      }
    }
  }

  @override
  bool shouldRepaint(_BodyPainter old) => true;
}
