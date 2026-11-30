/// The schedule as a spreadsheet: rows in outline order, a selection, typing, paste,
/// undo, and working out what changed since the last save.
///
/// Rows live only here until saved. Saving compares each row's "signature" (the values a
/// user can type) with the one last seen from the server, so any change, undo or paste is
/// saved without each edit having to remember to mark itself dirty.
library;

import 'dart:math' as math;

import 'package:flutter/foundation.dart';

import '../../../services/schedule_api.dart';
import 'parsers.dart';

enum SheetMode { plan, progress }

enum Col {
  id,
  type,
  name,
  days,
  start,
  finish,
  preds,
  floor,
  qty,
  unit,
  pct,
  qtyDone,
  actStart,
  actFinish,
  remarks,
  bStart,
  bFinish,
  variance,
}

class ColSpec {
  final Col col;
  final String label;
  final double width;
  final bool numeric;
  final String? hint;
  const ColSpec(this.col, this.label, this.width, {this.numeric = false, this.hint});
}

const _specs = <Col, ColSpec>{
  Col.id: ColSpec(Col.id, 'ID', 58, hint: 'Activity ID, given when the row is saved'),
  Col.type: ColSpec(Col.type, 'TYPE', 78, hint: 'Type a (Activity) or g (Group)'),
  Col.name: ColSpec(Col.name, 'NAME', 280),
  Col.days: ColSpec(Col.days, 'DAYS', 56, numeric: true, hint: '10, 10d, 2w; 0 = milestone'),
  Col.start: ColSpec(Col.start, 'START', 96, hint: 'dd/mm/yyyy or 5 Mar'),
  Col.finish: ColSpec(Col.finish, 'FINISH', 96, hint: 'Typing a finish sets the days'),
  Col.preds: ColSpec(Col.preds, 'PREDECESSORS', 128, hint: 'Row number or ID: 5, A003, A003SS+2, A007FF-1'),
  Col.floor: ColSpec(Col.floor, 'FLOOR', 110),
  Col.qty: ColSpec(Col.qty, 'QTY', 76, numeric: true),
  Col.unit: ColSpec(Col.unit, 'UNIT', 58),
  Col.pct: ColSpec(Col.pct, '% DONE', 70, numeric: true, hint: 'Type % complete'),
  Col.qtyDone: ColSpec(
    Col.qtyDone,
    'QTY DONE',
    84,
    numeric: true,
    hint: 'Type the quantity done so far; % is worked out',
  ),
  Col.actStart: ColSpec(Col.actStart, 'ACT. START', 96),
  Col.actFinish: ColSpec(Col.actFinish, 'ACT. FINISH', 96),
  Col.remarks: ColSpec(Col.remarks, 'REMARKS', 200),
  Col.bStart: ColSpec(Col.bStart, 'BASE START', 96),
  Col.bFinish: ColSpec(Col.bFinish, 'BASE FINISH', 96),
  Col.variance: ColSpec(
    Col.variance,
    'VAR (d)',
    64,
    numeric: true,
    hint: 'Finish slip against the compared revision; + is late',
  ),
};

ColSpec specOf(Col c) => _specs[c]!;

/// A dependency held by row identity, so it survives inserting and moving rows.
class Link {
  final int targetUid;
  final String type;
  final int lag;
  const Link(this.targetUid, [this.type = 'FS', this.lag = 0]);

  @override
  bool operator ==(Object other) =>
      other is Link && other.targetUid == targetUid && other.type == type && other.lag == lag;

  @override
  int get hashCode => Object.hash(targetUid, type, lag);
}

class SheetRow {
  final int uid;
  int? id;
  String code;
  String rowType;
  String name;
  int depth;
  int? floorId;
  String? floorText; // typed floor that matches no floor of the project
  int? days;
  DateTime? start;
  DateTime? finish;
  List<Link> preds;
  double? qty;
  String? unit;
  // Progress
  double? pct;
  double? qtyDone;
  String progressBy; // pct | qty: which one the user typed
  DateTime? actStart;
  DateTime? actFinish;
  String? remarks;
  bool hasProgress;
  // Compared revision
  DateTime? bStart;
  DateTime? bFinish;
  int? variance;
  // Problems the server reported on the last save
  String? serverError;
  Col? serverErrorCol;

  SheetRow({
    required this.uid,
    this.id,
    this.code = '',
    this.rowType = 'activity',
    this.name = '',
    this.depth = 0,
    this.floorId,
    this.floorText,
    this.days,
    this.start,
    this.finish,
    List<Link>? preds,
    this.qty,
    this.unit,
    this.pct,
    this.qtyDone,
    this.progressBy = 'pct',
    this.actStart,
    this.actFinish,
    this.remarks,
    this.hasProgress = false,
    this.bStart,
    this.bFinish,
    this.variance,
    this.serverError,
    this.serverErrorCol,
  }) : preds = preds ?? [];

  bool get isGroup => rowType == 'group';
  bool get isNew => id == null;

  /// Server ref: the id, or a temp id the server maps back after saving.
  String get ref => id != null ? '$id' : 't$uid';

  bool get isBlank =>
      name.trim().isEmpty &&
      days == null &&
      start == null &&
      preds.isEmpty &&
      qty == null &&
      (unit ?? '').isEmpty &&
      floorId == null &&
      floorText == null;

  SheetRow copy() => SheetRow(
    uid: uid,
    id: id,
    code: code,
    rowType: rowType,
    name: name,
    depth: depth,
    floorId: floorId,
    floorText: floorText,
    days: days,
    start: start,
    finish: finish,
    preds: List.of(preds),
    qty: qty,
    unit: unit,
    pct: pct,
    qtyDone: qtyDone,
    progressBy: progressBy,
    actStart: actStart,
    actFinish: actFinish,
    remarks: remarks,
    hasProgress: hasProgress,
    bStart: bStart,
    bFinish: bFinish,
    variance: variance,
    serverError: serverError,
    serverErrorCol: serverErrorCol,
  );
}

/// A cell position in the visible grid: row index among visible rows, column index.
class CellPos {
  final int row;
  final int col;
  const CellPos(this.row, this.col);

  @override
  bool operator ==(Object other) => other is CellPos && other.row == row && other.col == col;

  @override
  int get hashCode => Object.hash(row, col);
}

class _Snapshot {
  final List<SheetRow> rows;
  final Set<int> collapsed;
  final CellPos anchor;
  final CellPos focus;
  _Snapshot(this.rows, this.collapsed, this.anchor, this.focus);
}

/// Result of a paste or fill: how many cells changed and the first problem met.
class PasteResult {
  final int changed;
  final int skipped;
  final String? firstError;
  const PasteResult(this.changed, this.skipped, this.firstError);
}

class PlanPayload {
  final List<Map<String, dynamic>> upserts;
  final List<int> deletes;
  final List<String> order;
  final Map<int, String> sentSigs; // uid -> signature sent
  const PlanPayload(this.upserts, this.deletes, this.order, this.sentSigs);
  bool get isEmpty => upserts.isEmpty && deletes.isEmpty;
}

class ProgressPayload {
  final List<Map<String, dynamic>> entries;
  final Map<int, String> sentSigs;
  const ProgressPayload(this.entries, this.sentSigs);
}

class SheetController extends ChangeNotifier {
  SheetController({this.blankRows = 40});

  final int blankRows;
  final List<SheetRow> rows = [];
  final Set<int> collapsed = {};
  List<({int id, String name})> floors = [];
  SheetMode mode = SheetMode.plan;

  /// Progress is entered "as of" this date.
  DateTime asOf = _today();

  static DateTime _today() {
    final n = DateTime.now();
    return DateTime(n.year, n.month, n.day);
  }

  /// The plan is baselined and not being revised: only progress can change.
  bool planLocked = false;

  /// Viewing an old published revision: nothing can change.
  bool readOnly = false;
  bool hasCompare = false;

  CellPos anchor = const CellPos(0, 2);
  CellPos focus = const CellPos(0, 2);
  bool editing = false;

  /// Text the editor opens with (typed first character, or the cell's value for F2).
  String editText = '';

  /// True when editing started by typing: arrow keys then commit and move, as in Excel.
  bool editByTyping = false;

  /// Bumped each time an editor opens, so a closing editor can't take keys meant for the next.
  int editSession = 0;

  int _nextUid = 1;
  final List<_Snapshot> _undo = [];
  final List<_Snapshot> _redo = [];

  // What the server has, to work out changes.
  final Map<int, String> _savedSig = {};
  final Map<int, String> _savedProgressSig = {};
  final Map<int, SheetRow> _savedProgress = {};
  final Set<int> _serverIds = {};
  List<String> _savedOrder = [];
  final Map<int, int> _uidToId = {};
  final Map<int, String> _uidToCode = {};

  /// Bumped on every change a save could care about.
  int changeCount = 0;

  List<SheetRow>? _visibleCache;

  // ─── Columns and rows ─────────────────────────────────────────────────────

  List<ColSpec> get columns {
    final cols = mode == SheetMode.plan
        ? [
            Col.id,
            Col.type,
            Col.name,
            Col.days,
            Col.start,
            Col.finish,
            Col.preds,
            Col.floor,
            Col.qty,
            Col.unit,
          ]
        : [
            Col.id,
            Col.name,
            Col.floor,
            Col.start,
            Col.finish,
            Col.qty,
            Col.unit,
            Col.pct,
            Col.qtyDone,
            Col.actStart,
            Col.actFinish,
            Col.remarks,
          ];
    if (hasCompare) cols.addAll([Col.bStart, Col.bFinish, Col.variance]);
    return cols.map(specOf).toList();
  }

  int get nameColIndex => columns.indexWhere((c) => c.col == Col.name);

  List<SheetRow> get visible => _visibleCache ??= _computeVisible();

  List<SheetRow> _computeVisible() {
    final out = <SheetRow>[];
    int? hideBelow;
    for (final r in rows) {
      if (hideBelow != null) {
        if (r.depth > hideBelow) continue;
        hideBelow = null;
      }
      out.add(r);
      if (r.isGroup && collapsed.contains(r.uid)) hideBelow = r.depth;
    }
    return out;
  }

  /// Rows shown plus the empty rows below them, as in Excel.
  int get displayRowCount => visible.length + blankRows;

  SheetRow? rowAt(int visibleIndex) =>
      visibleIndex >= 0 && visibleIndex < visible.length ? visible[visibleIndex] : null;

  /// 1-based number in the full outline (what row-number predecessors refer to).
  int rowNumber(SheetRow r) => rows.indexOf(r) + 1;

  int _indexOfUid(int uid) => rows.indexWhere((r) => r.uid == uid);

  SheetRow? byUid(int uid) {
    final i = _indexOfUid(uid);
    return i < 0 ? null : rows[i];
  }

  /// The group a row sits in: the nearest row above it that is one level up.
  SheetRow? parentOf(SheetRow r) {
    final i = rows.indexOf(r);
    for (var k = i - 1; k >= 0; k--) {
      if (rows[k].depth < r.depth) return rows[k].depth == r.depth - 1 ? rows[k] : null;
    }
    return null;
  }

  Map<int, SheetRow?> _parents() {
    final out = <int, SheetRow?>{};
    final stack = <SheetRow>[];
    for (final r in rows) {
      while (stack.isNotEmpty && stack.last.depth >= r.depth) {
        stack.removeLast();
      }
      out[r.uid] = stack.isNotEmpty && stack.last.depth == r.depth - 1 ? stack.last : null;
      stack.add(r);
    }
    return out;
  }

  bool hasChildren(SheetRow r) {
    final i = rows.indexOf(r);
    return i >= 0 && i + 1 < rows.length && rows[i + 1].depth > r.depth;
  }

  /// [start, end] of the row and everything indented under it, in the full list.
  (int, int) _blockOf(int index) {
    var end = index;
    while (end + 1 < rows.length && rows[end + 1].depth > rows[index].depth) {
      end++;
    }
    return (index, end);
  }

  void _structureChanged() => _visibleCache = null;

  // ─── Loading and merging server data ──────────────────────────────────────

  void setFloors(List<({int id, String name})> list) {
    floors = list;
    notifyListeners();
  }

  /// Replace everything with what the server sent (project switch, reload, revision view).
  void load(ScheduleData data, {bool readOnly = false}) {
    rows.clear();
    collapsed.clear();
    _undo.clear();
    _redo.clear();
    _savedSig.clear();
    _savedProgressSig.clear();
    _savedProgress.clear();
    _serverIds.clear();
    _uidToId.clear();
    _uidToCode.clear();
    this.readOnly = readOnly;
    planLocked = data.state.locked;
    hasCompare = data.compareRevNo != null && !readOnly;
    editing = false;

    final ordered = _treeOrder(data.activities);
    final uidOfId = <int, int>{};
    for (final (a, depth) in ordered) {
      final r = SheetRow(uid: _nextUid++, depth: depth);
      uidOfId[a.id] = r.uid;
      rows.add(r);
    }
    for (var i = 0; i < ordered.length; i++) {
      _applyServer(rows[i], ordered[i].$1, uidOfId);
    }
    _afterSync();
    anchor = focus = CellPos(0, math.max(nameColIndex, 0));
    _structureChanged();
    changeCount++;
    notifyListeners();
  }

  /// Depth-first order: parents before children, siblings by sort order.
  static List<(PmActivity, int)> _treeOrder(List<PmActivity> acts) {
    final ids = {for (final a in acts) a.id};
    final children = <int?, List<PmActivity>>{};
    for (final a in acts) {
      children.putIfAbsent(ids.contains(a.parentId) ? a.parentId : null, () => []).add(a);
    }
    for (final list in children.values) {
      list.sort(
        (a, b) => a.sortOrder != b.sortOrder ? a.sortOrder.compareTo(b.sortOrder) : a.id.compareTo(b.id),
      );
    }
    final out = <(PmActivity, int)>[];
    final seen = <int>{};
    void walk(int? parent, int depth) {
      for (final a in children[parent] ?? const <PmActivity>[]) {
        if (!seen.add(a.id)) continue;
        out.add((a, depth));
        walk(a.id, depth + 1);
      }
    }

    walk(null, 0);
    return out;
  }

  void _applyServer(SheetRow r, PmActivity a, Map<int, int> uidOfId) {
    r
      ..id = a.id
      ..code = a.code
      ..rowType = a.rowType
      ..name = a.name
      ..floorId = a.floorId
      ..floorText = null
      ..days = a.durationDays
      ..start = fromIso(a.startDate)
      ..finish = fromIso(a.finishDate)
      ..preds = [
        for (final p in a.predecessors)
          if (uidOfId[p.id] != null) Link(uidOfId[p.id]!, p.type, p.lag),
      ]
      ..qty = a.quantity
      ..unit = a.unit
      ..pct = a.percentComplete
      ..qtyDone = a.qtyDone
      ..actStart = fromIso(a.actualStart)
      ..actFinish = fromIso(a.actualFinish)
      ..remarks = a.progressRemarks
      ..hasProgress = a.hasProgress
      ..bStart = fromIso(a.baselineStart)
      ..bFinish = fromIso(a.baselineFinish)
      ..variance = a.varianceDays
      ..serverError = null
      ..serverErrorCol = null;
    _uidToId[r.uid] = a.id;
    _uidToCode[r.uid] = a.code;
  }

  void _afterSync() {
    final parents = _parents();
    _serverIds
      ..clear()
      ..addAll(rows.where((r) => r.id != null).map((r) => r.id!));
    for (final r in rows) {
      if (r.id == null) continue;
      _savedSig[r.uid] = _sig(r, parents[r.uid]);
      _savedProgressSig[r.uid] = _progressSig(r);
      _savedProgress[r.uid] = r.copy();
    }
    _savedOrder = rows.where((r) => r.id != null).map((r) => r.ref).toList();
  }

  /// Fold a save's response back in. Rows edited while the save was in flight keep
  /// their local values (and stay unsaved); everything else takes the server's values.
  /// The outline (order and indent) is always the local one.
  void merge(
    ScheduleData data, {
    Map<int, String> sentSigs = const {},
    Map<int, String> sentProgressSigs = const {},
    List<String>? sentOrder,
  }) {
    final parents = _parents();
    final byId = {for (final a in data.activities) a.id: a};
    final idMap = data.idMap;
    for (final r in rows) {
      final newId = idMap['t${r.uid}'];
      if (r.id == null && newId != null) r.id = newId;
    }
    // Rows another session added are not pulled in here; Reload shows them.
    final uidOfId = {
      for (final r in rows)
        if (r.id != null) r.id!: r.uid,
    };

    for (final r in rows) {
      final a = r.id == null ? null : byId[r.id];
      if (a == null) continue;
      final sigNow = _sig(r, parents[r.uid]);
      final progNow = _progressSig(r);
      final planSettled = sentSigs.containsKey(r.uid)
          ? sentSigs[r.uid] == sigNow
          : _savedSig[r.uid] == sigNow;
      final progSettled = sentProgressSigs.containsKey(r.uid)
          ? sentProgressSigs[r.uid] == progNow
          : _savedProgressSig[r.uid] == progNow;
      final local = r.copy();
      _applyServer(r, a, uidOfId);
      r.depth = local.depth;
      final server = r.copy();
      if (!planSettled) {
        r
          ..rowType = local.rowType
          ..name = local.name
          ..floorId = local.floorId
          ..floorText = local.floorText
          ..days = local.days
          ..preds = local.preds
          ..qty = local.qty
          ..unit = local.unit;
        if (local.preds.isEmpty) r.start = local.start;
      }
      if (!progSettled) {
        r
          ..pct = local.pct
          ..qtyDone = local.qtyDone
          ..progressBy = local.progressBy
          ..actStart = local.actStart
          ..actFinish = local.actFinish
          ..remarks = local.remarks;
      }
      // What the server holds now: unchanged for a dirty row that was not sent.
      if (planSettled || sentSigs.containsKey(r.uid) || !_savedSig.containsKey(r.uid)) {
        _savedSig[r.uid] = _sig(server, parents[r.uid]);
      }
      if (progSettled || sentProgressSigs.containsKey(r.uid) || !_savedProgressSig.containsKey(r.uid)) {
        _savedProgressSig[r.uid] = _progressSig(server);
        _savedProgress[r.uid] = server;
      }
    }
    planLocked = data.state.locked;
    hasCompare = data.compareRevNo != null && !readOnly;
    _serverIds
      ..clear()
      ..addAll(byId.keys);
    if (sentOrder != null) {
      final refOfTemp = {for (final e in idMap.entries) e.key: '${e.value}'};
      _savedOrder = [
        for (final ref in sentOrder)
          if (_serverIds.contains(int.tryParse(refOfTemp[ref] ?? ref))) refOfTemp[ref] ?? ref,
      ];
    }
    for (final r in rows) {
      if (r.id != null) {
        _uidToId[r.uid] = r.id!;
        _uidToCode[r.uid] = r.code;
      }
    }
    _structureChanged();
    notifyListeners();
  }

  /// Show what the server rejected next to the rows it was about.
  void applyServerErrors(List<RowError> errors) {
    for (final e in errors) {
      final ref = e.ref;
      if (ref == null) continue;
      final r = rows.where((r) => r.ref == ref).firstOrNull;
      if (r == null) continue;
      r.serverError = e.message;
      r.serverErrorCol = switch (e.field) {
        'row_type' => Col.type,
        'duration_days' => Col.days,
        'start_date' => Col.start,
        'floor_id' => Col.floor,
        'predecessors' => Col.preds,
        'percent_complete' => Col.pct,
        'qty_done' => Col.qtyDone,
        'actual_start' => Col.actStart,
        'actual_finish' => Col.actFinish,
        _ => Col.name,
      };
    }
    notifyListeners();
  }

  // ─── Change detection ─────────────────────────────────────────────────────

  String _linkText(Link l) => '${l.targetUid}${l.type}${l.lag}';

  /// The values a user can change in plan mode.
  String _sig(SheetRow r, SheetRow? parent) => [
    r.rowType,
    r.name.trim(),
    parent?.uid ?? '',
    if (!r.isGroup) ...[
      r.floorId ?? '',
      r.days ?? '',
      r.preds.isEmpty ? (r.start == null ? '' : isoOf(r.start!)) : '',
      r.preds.map(_linkText).join(','),
      r.qty ?? '',
      (r.unit ?? '').toUpperCase(),
    ],
  ].join('|');

  String _progressSig(SheetRow r) => [
    r.pct?.toStringAsFixed(2) ?? '',
    r.actStart == null ? '' : isoOf(r.actStart!),
    r.actFinish == null ? '' : isoOf(r.actFinish!),
    (r.remarks ?? '').trim(),
  ].join('|');

  /// Problems found here that stop a row being saved, by column.
  Map<Col, String> _localProblems(SheetRow r, Map<int, SheetRow?> parents) {
    final out = <Col, String>{};
    if (r.isBlank) return out;
    if (r.name.trim().isEmpty) out[Col.name] = 'Name is required';
    if (r.floorText != null) out[Col.floor] = 'No floor "${r.floorText}" in this project';
    final parent = parents[r.uid];
    if (parent != null && parent.name.trim().isEmpty) {
      out[Col.name] ??= 'Name the group above this row first';
    }
    if (!r.isGroup && hasChildren(r)) {
      out[Col.type] = 'Rows are indented under this row, so it must be a Group';
    }
    for (final l in r.preds) {
      final t = byUid(l.targetUid);
      if (t == null) {
        out[Col.preds] = 'A predecessor row was deleted';
      } else if (t.name.trim().isEmpty) {
        out[Col.preds] = 'Predecessor row ${rowNumber(t)} has no name';
      } else if (t.isGroup) {
        out[Col.preds] = '${t.code.isEmpty ? 'Row ${rowNumber(t)}' : t.code} is a group';
      }
    }
    return out;
  }

  /// Everything wrong with a row: local problems and what the server said last time.
  Map<Col, String> rowProblems(SheetRow r, {Map<int, SheetRow?>? parents}) {
    final out = _localProblems(r, parents ?? _parents());
    if (r.serverError != null) out[r.serverErrorCol ?? Col.name] ??= r.serverError!;
    return out;
  }

  int get problemCount {
    final parents = _parents();
    return rows.where((r) => rowProblems(r, parents: parents).isNotEmpty).length;
  }

  bool get hasPlanChanges => !buildPlanPayload().isEmpty || _orderChanged();
  bool get hasProgressChanges => buildProgressPayload().entries.isNotEmpty;

  bool _orderChanged() {
    final now = rows.where((r) => r.id != null).map((r) => r.ref).toList();
    return !listEquals(now, _savedOrder);
  }

  PlanPayload buildPlanPayload() {
    final parents = _parents();
    final sendable = <int>{};
    for (final r in rows) {
      if (r.isBlank || _localProblems(r, parents).isNotEmpty) continue;
      final parent = parents[r.uid];
      if (parent != null && parent.id == null && !sendable.contains(parent.uid)) continue;
      if (r.preds.any((l) {
        final t = byUid(l.targetUid);
        return t == null || (t.id == null && !sendable.contains(t.uid));
      })) {
        continue;
      }
      sendable.add(r.uid);
    }

    final upserts = <Map<String, dynamic>>[];
    final sent = <int, String>{};
    for (final r in rows) {
      if (!sendable.contains(r.uid)) continue;
      final parent = parents[r.uid];
      final sig = _sig(r, parent);
      if (r.id != null && _savedSig[r.uid] == sig) continue;
      sent[r.uid] = sig;
      upserts.add({
        'ref': r.ref,
        'row_type': r.rowType,
        'name': r.name.trim(),
        'parent_ref': parent?.ref,
        if (!r.isGroup) ...{
          'floor_id': r.floorId,
          'duration_days': r.days,
          'start_date': r.preds.isEmpty && r.start != null ? isoOf(r.start!) : null,
          'quantity': r.qty,
          'unit': (r.unit ?? '').trim().isEmpty ? null : r.unit!.trim().toUpperCase(),
        },
        'predecessors': r.isGroup
            ? <Map<String, dynamic>>[]
            : [
                for (final l in r.preds) {'ref': byUid(l.targetUid)!.ref, 'type': l.type, 'lag': l.lag},
              ],
      });
    }
    final liveIds = {
      for (final r in rows)
        if (r.id != null) r.id!,
    };
    final deletes = _serverIds.where((id) => !liveIds.contains(id)).toList();
    final order = [
      for (final r in rows)
        if (r.id != null || sendable.contains(r.uid)) r.ref,
    ];
    return PlanPayload(upserts, deletes, order, sent);
  }

  ProgressPayload buildProgressPayload() {
    final entries = <Map<String, dynamic>>[];
    final sent = <int, String>{};
    for (final r in rows) {
      if (r.id == null || r.isGroup) continue;
      final sig = _progressSig(r);
      if (_savedProgressSig[r.uid] == sig) continue;
      final was = _savedProgress[r.uid];
      sent[r.uid] = sig;
      final e = <String, dynamic>{'activity_id': r.id};
      if (was?.pct != r.pct || was?.qtyDone != r.qtyDone) {
        if (r.progressBy == 'qty' && r.qtyDone != null && (r.qty ?? 0) > 0) {
          e['qty_done'] = r.qtyDone;
        } else {
          e['percent_complete'] = r.pct ?? 0;
        }
      }
      if (was?.actStart != r.actStart) {
        e['actual_start'] = r.actStart == null ? null : isoOf(r.actStart!);
      }
      if (was?.actFinish != r.actFinish) {
        e['actual_finish'] = r.actFinish == null ? null : isoOf(r.actFinish!);
      }
      if ((was?.remarks ?? '') != (r.remarks ?? '')) e['remarks'] = r.remarks ?? '';
      entries.add(e);
    }
    return ProgressPayload(entries, sent);
  }

  // ─── Display ──────────────────────────────────────────────────────────────

  String _dateText(DateTime? d) => d == null ? '' : fmtDmy(d);

  String predText(SheetRow r) => r.preds
      .map((l) {
        final t = byUid(l.targetUid);
        final ref = t == null ? '?' : (t.code.isNotEmpty ? t.code : '${rowNumber(t)}');
        return formatLink(ref, l.type, l.lag);
      })
      .join(', ');

  String floorName(SheetRow r) {
    if (r.floorText != null) return r.floorText!;
    if (r.floorId == null) return '';
    return floors.where((f) => f.id == r.floorId).firstOrNull?.name ?? '';
  }

  String cellText(SheetRow? r, Col c) {
    if (r == null) return '';
    final g = r.isGroup;
    return switch (c) {
      Col.id => r.code,
      Col.type => g ? 'Group' : 'Activity',
      Col.name => r.name,
      Col.days => (g && !hasChildren(r)) || r.days == null ? '' : '${r.days}',
      Col.start => g && !hasChildren(r) ? '' : _dateText(r.start),
      Col.finish => g && !hasChildren(r) ? '' : _dateText(r.finish),
      Col.preds => g ? '' : predText(r),
      Col.floor => g ? '' : floorName(r),
      Col.qty => g ? '' : fmtNumber(r.qty),
      Col.unit => g ? '' : (r.unit ?? ''),
      Col.pct => r.pct == null ? '' : '${fmtNumber(r.pct)}%',
      Col.qtyDone => g ? '' : fmtNumber(r.qtyDone),
      Col.actStart => _dateText(r.actStart),
      Col.actFinish => _dateText(r.actFinish),
      Col.remarks => g ? '' : (r.remarks ?? ''),
      Col.bStart => _dateText(r.bStart),
      Col.bFinish => _dateText(r.bFinish),
      Col.variance => r.variance == null ? '' : (r.variance! > 0 ? '+${r.variance}' : '${r.variance}'),
    };
  }

  /// Text the editor starts with on F2 / double-click.
  String editValue(SheetRow? r, Col c) {
    if (r == null) return '';
    if (c == Col.pct) return r.pct == null ? '' : fmtNumber(r.pct);
    return cellText(r, c);
  }

  /// Why a cell can't be typed in, or null when it can.
  String? lockReason(SheetRow? r, Col c) {
    if (readOnly) return 'You are viewing an old revision. Go back to the current schedule to edit.';
    const calculated = {Col.id, Col.bStart, Col.bFinish, Col.variance};
    if (calculated.contains(c)) return 'This column is worked out by the system.';
    const progressCols = {Col.pct, Col.qtyDone, Col.actStart, Col.actFinish, Col.remarks};
    if (mode == SheetMode.progress) {
      if (!progressCols.contains(c)) return 'Switch to Plan to change the plan.';
      if (r == null) return 'Progress is entered against saved activities.';
      if (r.isGroup) return 'Group progress is rolled up from its activities.';
      if (r.id == null) return 'Save this row in Plan first.';
      if (c == Col.qtyDone && (r.qty ?? 0) <= 0) {
        return 'Set a planned Qty in Plan to enter quantity done, or type % done.';
      }
      return null;
    }
    if (planLocked) {
      return "The schedule is baselined. Click 'Revise schedule' to change the plan.";
    }
    if (r != null && r.isGroup) {
      const groupCols = {Col.type, Col.name};
      if (!groupCols.contains(c)) return 'Group dates roll up from the rows inside it.';
    }
    if (r != null && c == Col.start && r.preds.isNotEmpty) {
      return 'Start is set by the predecessors. Clear them to type a start date.';
    }
    return null;
  }

  // ─── Setting values ───────────────────────────────────────────────────────

  /// Put typed or pasted [text] into a cell. Throws [CellFormatException] if it doesn't fit.
  void _setCell(SheetRow r, Col c, String text) {
    final t = text.trim();
    r.serverError = null;
    r.serverErrorCol = null;
    switch (c) {
      case Col.type:
        final type = parseRowTypeText(t) ?? 'activity';
        if (type == r.rowType) return;
        if (type == 'activity' && hasChildren(r)) {
          throw const CellFormatException('Rows are indented under this group; outdent them first.');
        }
        if (type == 'group' && r.hasProgress) {
          throw const CellFormatException('Progress is recorded on this activity; it cannot become a group.');
        }
        r.rowType = type;
        if (type == 'group') {
          r
            ..preds = []
            ..floorId = null
            ..floorText = null
            ..qty = null
            ..unit = null;
          for (final o in rows) {
            o.preds.removeWhere((l) => l.targetUid == r.uid);
          }
        }
      case Col.name:
        r.name = t;
      case Col.days:
        final d = parseDurationText(t);
        r.days = d;
        _estimateFinish(r);
      case Col.start:
        r.start = parseDateText(t);
        _estimateFinish(r);
      case Col.finish:
        final f = parseDateText(t);
        if (f == null) return;
        final s = r.start ?? f.subtract(Duration(days: math.max((r.days ?? 1) - 1, 0)));
        final days = f.difference(s).inDays + 1;
        if (days < 1) throw const CellFormatException('Finish is before the start.');
        r
          ..start = s
          ..days = days
          ..finish = f;
      case Col.preds:
        r.preds = _resolvePreds(r, parsePredecessorText(t));
      case Col.floor:
        if (t.isEmpty) {
          r
            ..floorId = null
            ..floorText = null;
          return;
        }
        final match = matchFloor(t);
        r
          ..floorId = match?.id
          ..floorText = match == null ? t : null;
      case Col.qty:
        final q = parseNumberText(t);
        if (q != null && q < 0) throw const CellFormatException('Qty cannot be negative.');
        r.qty = q;
      case Col.unit:
        r.unit = t.isEmpty ? null : t.toUpperCase();
      case Col.pct:
        final p = parsePercentText(t);
        r
          ..pct = p
          ..progressBy = 'pct'
          ..qtyDone = p == null || (r.qty ?? 0) <= 0 ? null : r.qty! * p / 100;
        _inferActuals(r);
      case Col.qtyDone:
        final q = parseNumberText(t);
        if ((r.qty ?? 0) <= 0) {
          throw const CellFormatException('Set a planned Qty first, or type % done.');
        }
        if (q != null && q < 0) throw const CellFormatException('Qty done cannot be negative.');
        r
          ..qtyDone = q
          ..progressBy = 'qty'
          ..pct = q == null ? null : math.min(100, q / r.qty! * 100);
        _inferActuals(r);
      case Col.actStart:
        r.actStart = parseDateText(t);
      case Col.actFinish:
        final f = parseDateText(t);
        if (f != null && r.actStart != null && f.isBefore(r.actStart!)) {
          throw const CellFormatException('Actual finish is before actual start.');
        }
        r.actFinish = f;
        if (f != null) {
          r
            ..pct = 100
            ..qtyDone = (r.qty ?? 0) > 0 ? r.qty : r.qtyDone
            ..progressBy = 'pct';
        }
      case Col.remarks:
        r.remarks = t.isEmpty ? null : t;
      case Col.id:
      case Col.bStart:
      case Col.bFinish:
      case Col.variance:
        break;
    }
  }

  void _estimateFinish(SheetRow r) {
    if (r.start != null) {
      r.finish = r.start!.add(Duration(days: math.max((r.days ?? 1) - 1, 0)));
    }
  }

  /// Same as the server: some progress means it started; 100% means it finished.
  void _inferActuals(SheetRow r) {
    final p = r.pct ?? 0;
    if (p > 0 && r.actStart == null && r.start != null) {
      r.actStart = r.start!.isBefore(asOf) ? r.start : asOf;
    }
    if (p >= 100 && r.actFinish == null) r.actFinish = asOf;
    if (p < 100) r.actFinish = null;
    if (p == 0) r.actStart = null;
  }

  List<Link> _resolvePreds(SheetRow r, List<PredSpec> specs) {
    final out = <Link>[];
    for (final s in specs) {
      SheetRow? t;
      if (s.isRowNumber) {
        final n = int.parse(s.ref);
        if (n < 1 || n > rows.length) {
          throw CellFormatException('There is no row ${s.ref}.');
        }
        t = rows[n - 1];
      } else {
        t = rows.where((x) => x.code.toUpperCase() == s.ref).firstOrNull;
        if (t == null) throw CellFormatException('No activity with ID ${s.ref}.');
      }
      if (identical(t, r)) throw const CellFormatException('A row cannot depend on itself.');
      if (t.isGroup) {
        throw CellFormatException('${s.ref} is a group. Link to the activities in it instead.');
      }
      if (_reaches(t.uid, r.uid)) {
        throw CellFormatException('${s.ref} already depends on this row; that would be a loop.');
      }
      final link = Link(t.uid, s.type, s.lag);
      if (!out.any((l) => l.targetUid == t!.uid)) out.add(link);
    }
    return out;
  }

  /// True if [fromUid] depends (directly or not) on [targetUid].
  bool _reaches(int fromUid, int targetUid) {
    final seen = <int>{};
    final stack = [fromUid];
    while (stack.isNotEmpty) {
      final u = stack.removeLast();
      if (u == targetUid) return true;
      if (!seen.add(u)) continue;
      final row = byUid(u);
      if (row != null) stack.addAll(row.preds.map((l) => l.targetUid));
    }
    return false;
  }

  ({int id, String name})? matchFloor(String text) {
    final t = text.trim().toLowerCase();
    if (t.isEmpty) return null;
    final exact = floors.where((f) => f.name.toLowerCase() == t);
    if (exact.isNotEmpty) return exact.first;
    final prefix = floors.where((f) => f.name.toLowerCase().startsWith(t)).toList();
    if (prefix.length == 1) return prefix.first;
    final contains = floors.where((f) => f.name.toLowerCase().contains(t)).toList();
    if (contains.length == 1) return contains.first;
    return null;
  }

  /// Suggestions for the typable lists (Type, Floor).
  List<String> suggestions(Col c, String typed) {
    final t = typed.trim().toLowerCase();
    final all = switch (c) {
      Col.type => const ['Activity', 'Group'],
      Col.floor => floors.map((f) => f.name).toList(),
      _ => const <String>[],
    };
    if (t.isEmpty) return all;
    final starts = all.where((s) => s.toLowerCase().startsWith(t));
    final has = all.where((s) => !s.toLowerCase().startsWith(t) && s.toLowerCase().contains(t));
    return [...starts, ...has];
  }

  // ─── Undo ─────────────────────────────────────────────────────────────────

  void _checkpoint() {
    _undo.add(_Snapshot([for (final r in rows) r.copy()], Set.of(collapsed), anchor, focus));
    if (_undo.length > 200) _undo.removeAt(0);
    _redo.clear();
  }

  bool get canUndo => _undo.isNotEmpty && !readOnly;
  bool get canRedo => _redo.isNotEmpty && !readOnly;

  void undo() => _swap(_undo, _redo);
  void redo() => _swap(_redo, _undo);

  void _swap(List<_Snapshot> from, List<_Snapshot> to) {
    if (from.isEmpty || readOnly) return;
    to.add(_Snapshot([for (final r in rows) r.copy()], Set.of(collapsed), anchor, focus));
    final s = from.removeLast();
    rows
      ..clear()
      ..addAll(s.rows.map((r) => r.copy()));
    for (final r in rows) {
      // A row saved after the snapshot was taken keeps its server id.
      if (r.id == null && _uidToId[r.uid] != null && _serverIds.contains(_uidToId[r.uid])) {
        r
          ..id = _uidToId[r.uid]
          ..code = _uidToCode[r.uid] ?? '';
      }
      // A row whose delete was already saved comes back as a new row.
      if (r.id != null && !_serverIds.contains(r.id)) {
        r
          ..id = null
          ..code = ''
          ..hasProgress = false;
        _savedSig.remove(r.uid);
      }
    }
    collapsed
      ..clear()
      ..addAll(s.collapsed);
    anchor = s.anchor;
    focus = s.focus;
    editing = false;
    _changed(structure: true);
  }

  void _changed({bool structure = false}) {
    if (structure) _structureChanged();
    changeCount++;
    notifyListeners();
  }

  // ─── Selection ────────────────────────────────────────────────────────────

  int get selTop => math.min(anchor.row, focus.row);
  int get selBottom => math.max(anchor.row, focus.row);
  int get selLeft => math.min(anchor.col, focus.col);
  int get selRight => math.max(anchor.col, focus.col);

  bool isSelected(int row, int col) => row >= selTop && row <= selBottom && col >= selLeft && col <= selRight;

  bool get isMultiCell => anchor != focus;

  CellPos _clamp(CellPos p) =>
      CellPos(p.row.clamp(0, displayRowCount - 1), p.col.clamp(0, columns.length - 1));

  void select(CellPos p, {bool extend = false}) {
    editing = false;
    focus = _clamp(p);
    if (!extend) anchor = focus;
    notifyListeners();
  }

  void selectRows(int fromRow, int toRow) {
    editing = false;
    anchor = _clamp(CellPos(fromRow, 0));
    focus = _clamp(CellPos(toRow, columns.length - 1));
    notifyListeners();
  }

  void move(int dRow, int dCol, {bool extend = false}) =>
      select(CellPos(focus.row + dRow, focus.col + dCol), extend: extend);

  void selectAll() {
    anchor = const CellPos(0, 0);
    focus = _clamp(CellPos(math.max(visible.length - 1, 0), columns.length - 1));
    notifyListeners();
  }

  /// Rows wholly or partly in the selection that exist.
  List<SheetRow> get selectedRows => [
    for (var i = selTop; i <= math.min(selBottom, visible.length - 1); i++) visible[i],
  ];

  // ─── Editing ──────────────────────────────────────────────────────────────

  /// Start editing the active cell. Returns the reason when it can't be edited.
  String? beginEdit({String? initial}) {
    final col = columns[focus.col].col;
    final reason = lockReason(rowAt(focus.row), col);
    if (reason != null) return reason;
    anchor = focus;
    editing = true;
    editSession++;
    editByTyping = initial != null;
    editText = initial ?? editValue(rowAt(focus.row), col);
    notifyListeners();
    return null;
  }

  void cancelEdit() {
    if (!editing) return;
    editing = false;
    notifyListeners();
  }

  /// Commit the editor's text to the active cell. Returns an error message or null.
  String? commitEdit(String text) {
    if (!editing) return null;
    final col = columns[focus.col].col;
    final before = rowAt(focus.row);
    if (before != null && editValue(before, col) == text) {
      editing = false;
      notifyListeners();
      return null;
    }
    _checkpoint();
    final r = before ?? _newRowAt(focus.row);
    try {
      _setCell(r, col, text);
    } on CellFormatException catch (e) {
      _undo.removeLast();
      if (before == null) {
        rows.remove(r);
        _structureChanged();
      }
      return e.message;
    }
    editing = false;
    _changed(structure: before == null || col == Col.type);
    focus = anchor = CellPos(visible.indexOf(r), focus.col);
    return null;
  }

  /// A new row for a blank line of the grid: appended after the last row.
  SheetRow _newRowAt(int visibleRow) {
    final last = rows.isEmpty ? null : rows.last;
    var depth = 0;
    if (last != null) {
      final lastOpenGroup = last.isGroup && !collapsed.contains(last.uid);
      depth = lastOpenGroup ? last.depth + 1 : last.depth;
    }
    final r = SheetRow(uid: _nextUid++, depth: depth);
    rows.add(r);
    _structureChanged();
    return r;
  }

  // ─── Clipboard and bulk edits ─────────────────────────────────────────────

  String copySelection() {
    final out = <List<String>>[];
    for (var i = selTop; i <= selBottom; i++) {
      final r = rowAt(i);
      out.add([for (var c = selLeft; c <= selRight; c++) cellText(r, columns[c].col)]);
    }
    // Trailing all-blank rows (the empty area below the schedule) are left out.
    while (out.length > 1 && out.last.every((s) => s.isEmpty)) {
      out.removeLast();
    }
    return toTsv(out);
  }

  /// Paste Excel cells at the selection. One value pasted over a range fills the range.
  PasteResult paste(String text) {
    if (readOnly) return const PasteResult(0, 0, 'This revision is read-only.');
    var grid = parseTsv(text);
    if (grid.isEmpty) return const PasteResult(0, 0, null);
    var top = selTop, left = selLeft;
    var height = grid.length, width = grid.map((r) => r.length).reduce(math.max);
    if (height == 1 && width == 1 && isMultiCell) {
      height = selBottom - selTop + 1;
      width = selRight - selLeft + 1;
      grid = List.generate(height, (_) => List.filled(width, grid[0][0]));
    }
    _checkpoint();
    var changed = 0, skipped = 0;
    String? firstError;
    var structure = false;
    for (var i = 0; i < height; i++) {
      final line = grid[i];
      if (line.every((s) => s.trim().isEmpty) && rowAt(top + i) == null) continue;
      SheetRow? r = rowAt(top + i);
      for (var j = 0; j < line.length && left + j < columns.length; j++) {
        final col = columns[left + j].col;
        final value = line[j];
        if (lockReason(r, col) != null) {
          if (value.trim().isNotEmpty) skipped++;
          continue;
        }
        if (r == null) {
          if (value.trim().isEmpty) continue;
          r = _newRowAt(top + i);
          structure = true;
        }
        if (cellText(r, col) == value.trim()) continue;
        try {
          _setCell(r, col, value);
          changed++;
          if (col == Col.type) structure = true;
        } on CellFormatException catch (e) {
          skipped++;
          firstError ??= 'Row ${rowNumber(r)}, ${columns[left + j].label}: ${e.message}';
        }
      }
    }
    if (changed == 0) {
      _undo.removeLast();
    } else {
      anchor = CellPos(top, left);
      focus = _clamp(CellPos(top + height - 1, left + width - 1));
      _changed(structure: structure);
    }
    return PasteResult(changed, skipped, firstError);
  }

  /// Delete key: empty the selected cells (not the rows).
  PasteResult clearSelection() {
    if (readOnly) return const PasteResult(0, 0, null);
    _checkpoint();
    var changed = 0, skipped = 0;
    String? firstError;
    for (final r in selectedRows) {
      for (var c = selLeft; c <= selRight; c++) {
        final col = columns[c].col;
        if (cellText(r, col).isEmpty) continue;
        if (lockReason(r, col) != null || col == Col.type) {
          skipped++;
          continue;
        }
        try {
          _setCell(r, col, '');
          changed++;
        } on CellFormatException catch (e) {
          firstError ??= e.message;
        }
      }
    }
    if (changed == 0) {
      _undo.removeLast();
    } else {
      _changed();
    }
    return PasteResult(changed, skipped, firstError);
  }

  /// Ctrl+D: copy the top row of the selection down through the rest of it
  /// (with one row selected, copy the row above into it, as in Excel).
  PasteResult fillDown() {
    final left = selLeft, right = selRight;
    var top = selTop;
    final bottom = selBottom;
    if (top == bottom) {
      if (top == 0) return const PasteResult(0, 0, null);
      top -= 1;
    }
    final source = rowAt(top);
    if (source == null) return const PasteResult(0, 0, null);
    final values = [for (var c = left; c <= right; c++) editValue(source, columns[c].col)];
    final keepAnchor = anchor, keepFocus = focus;
    anchor = CellPos(top + 1, left);
    focus = CellPos(bottom, right);
    final res = paste(toTsv(List.generate(bottom - top, (_) => values)));
    anchor = keepAnchor;
    focus = keepFocus;
    notifyListeners();
    return res;
  }

  // ─── Rows ─────────────────────────────────────────────────────────────────

  String? _planEditBlocked() {
    if (readOnly) return 'This revision is read-only.';
    if (mode == SheetMode.progress) return 'Switch to Plan to change rows.';
    if (planLocked) return "The schedule is baselined. Click 'Revise schedule' to change the plan.";
    return null;
  }

  /// Insert [count] empty rows above the active row, at its level.
  String? insertRows({int? count}) {
    final blocked = _planEditBlocked();
    if (blocked != null) return blocked;
    final n = count ?? (selBottom - selTop + 1);
    final at = rowAt(selTop);
    _checkpoint();
    final index = at == null ? rows.length : rows.indexOf(at);
    final depth = at?.depth ?? (rows.isEmpty ? 0 : rows.last.depth);
    for (var i = 0; i < n; i++) {
      rows.insert(index, SheetRow(uid: _nextUid++, depth: depth));
    }
    _changed(structure: true);
    return null;
  }

  /// Delete the selected rows (a group goes with everything inside it).
  String? deleteRows() {
    final blocked = _planEditBlocked();
    if (blocked != null) return blocked;
    final picked = selectedRows;
    if (picked.isEmpty) return null;
    final remove = <int>{};
    for (final r in picked) {
      final (s, e) = _blockOf(rows.indexOf(r));
      for (var i = s; i <= e; i++) {
        remove.add(rows[i].uid);
      }
    }
    final withProgress = rows.where((r) => remove.contains(r.uid) && r.hasProgress).toList();
    if (withProgress.isNotEmpty) {
      return 'Progress is recorded on ${withProgress.first.code} ${withProgress.first.name}; '
          'it cannot be deleted.';
    }
    _checkpoint();
    rows.removeWhere((r) => remove.contains(r.uid));
    for (final r in rows) {
      r.preds.removeWhere((l) => remove.contains(l.targetUid));
    }
    collapsed.removeAll(remove);
    editing = false;
    _changed(structure: true);
    select(CellPos(math.min(selTop, math.max(visible.length - 1, 0)), focus.col));
    return null;
  }

  /// Number of rows (with what is inside groups) a delete of the selection removes.
  int get deleteCount {
    final remove = <int>{};
    for (final r in selectedRows) {
      final (s, e) = _blockOf(rows.indexOf(r));
      for (var i = s; i <= e; i++) {
        remove.add(rows[i].uid);
      }
    }
    return remove.length;
  }

  /// The selection's top-level blocks (a selected row inside a selected group is skipped).
  List<(int, int)> _selectedBlocks() {
    final out = <(int, int)>[];
    for (final r in selectedRows) {
      final i = rows.indexOf(r);
      if (out.isNotEmpty && i <= out.last.$2) continue;
      out.add(_blockOf(i));
    }
    return out;
  }

  /// Indent: the rows go inside the row above (which becomes a group, as in MS Project).
  String? indent() {
    final blocked = _planEditBlocked();
    if (blocked != null) return blocked;
    final blocks = _selectedBlocks();
    if (blocks.isEmpty) return null;
    final first = blocks.first.$1;
    if (first == 0) return 'The first row cannot be indented.';
    final prev = rows[first - 1];
    final r = rows[first];
    if (r.depth > prev.depth) return 'This row is already inside the row above.';
    // The new parent is the row above at the current depth.
    SheetRow? parent;
    for (var k = first - 1; k >= 0; k--) {
      if (rows[k].depth == r.depth) {
        parent = rows[k];
        break;
      }
      if (rows[k].depth < r.depth) break;
    }
    if (parent == null) return 'Nothing above to indent under.';
    if (!parent.isGroup && parent.hasProgress) {
      return 'Progress is recorded on ${parent.code}; it cannot become a group.';
    }
    _checkpoint();
    if (!parent.isGroup) {
      _setCell(parent, Col.type, 'group');
    }
    collapsed.remove(parent.uid);
    final level = r.depth;
    for (final (s, e) in blocks) {
      if (rows[s].depth != level) continue; // only rows at the same level move together
      for (var i = s; i <= e; i++) {
        rows[i].depth++;
      }
    }
    _changed(structure: true);
    return null;
  }

  /// Outdent: the rows move out of their group, below the rest of it.
  String? outdent() {
    final blocked = _planEditBlocked();
    if (blocked != null) return blocked;
    final blocks = _selectedBlocks();
    if (blocks.isEmpty || rows[blocks.first.$1].depth == 0) return null;
    _checkpoint();
    final focusUid = rowAt(focus.row)?.uid;
    for (final (s0, e0) in blocks.reversed) {
      final s = s0, e = e0;
      final depth = rows[s].depth;
      if (depth == 0) continue;
      final block = rows.sublist(s, e + 1);
      // The end of the group the block is in.
      var groupEnd = e;
      while (groupEnd + 1 < rows.length && rows[groupEnd + 1].depth >= depth) {
        groupEnd++;
      }
      rows.removeRange(s, e + 1);
      final insertAt = groupEnd - block.length + 1;
      for (final b in block) {
        b.depth--;
      }
      rows.insertAll(insertAt, block);
    }
    _changed(structure: true);
    if (focusUid != null) {
      final i = visible.indexWhere((r) => r.uid == focusUid);
      if (i >= 0) select(CellPos(i, focus.col));
    }
    return null;
  }

  /// Move the selected rows above / below their neighbour within the same group.
  String? moveRows(int direction) {
    final blocked = _planEditBlocked();
    if (blocked != null) return blocked;
    final blocks = _selectedBlocks();
    if (blocks.isEmpty) return null;
    final s = blocks.first.$1, e = blocks.last.$2;
    final depth = rows[s].depth;
    if (blocks.any((b) => rows[b.$1].depth != depth)) return 'Select rows at the same level to move them.';
    final focusUid = rowAt(focus.row)?.uid, anchorUid = rowAt(anchor.row)?.uid;
    if (direction < 0) {
      if (s == 0) return null;
      var k = s - 1;
      while (k > 0 && rows[k].depth > depth) {
        k--;
      }
      if (rows[k].depth != depth) return null; // top of its group
      _checkpoint();
      final block = rows.sublist(s, e + 1);
      rows.removeRange(s, e + 1);
      rows.insertAll(k, block);
    } else {
      if (e + 1 >= rows.length || rows[e + 1].depth != depth) return null;
      final (_, nextEnd) = _blockOf(e + 1);
      _checkpoint();
      final block = rows.sublist(s, e + 1);
      rows.removeRange(s, e + 1);
      rows.insertAll(nextEnd - block.length + 1, block);
    }
    _changed(structure: true);
    final fi = visible.indexWhere((r) => r.uid == focusUid);
    final ai = visible.indexWhere((r) => r.uid == anchorUid);
    if (fi >= 0 && ai >= 0) {
      anchor = CellPos(ai, anchor.col);
      focus = CellPos(fi, focus.col);
    }
    notifyListeners();
    return null;
  }

  void toggleCollapse(SheetRow r) {
    if (!collapsed.remove(r.uid)) collapsed.add(r.uid);
    editing = false;
    _structureChanged();
    notifyListeners();
  }

  void setAllCollapsed(bool collapse) {
    collapsed.clear();
    if (collapse) {
      collapsed.addAll(rows.where((r) => r.isGroup && hasChildren(r)).map((r) => r.uid));
    }
    _structureChanged();
    anchor = focus = _clamp(CellPos(0, focus.col));
    notifyListeners();
  }

  void setMode(SheetMode m) {
    if (mode == m) return;
    final colKey = columns[focus.col].col;
    mode = m;
    editing = false;
    final idx = columns.indexWhere((c) => c.col == colKey);
    final col = idx >= 0 ? idx : nameColIndex;
    anchor = focus = CellPos(focus.row, col);
    notifyListeners();
  }
}
