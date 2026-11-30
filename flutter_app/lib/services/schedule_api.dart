import 'dart:convert';
import 'dart:typed_data';
import 'package:http/http.dart' as http;
import 'api_service.dart' show ApiService;
import 'auth_service.dart';

/// One dependency on another schedule row (MS Project style: A003SS+2).
class PmLink {
  final int id;
  final String? code;
  final String type; // FS | SS | FF | SF
  final int lag;

  const PmLink({required this.id, this.code, this.type = 'FS', this.lag = 0});

  factory PmLink.fromJson(Map<String, dynamic> j) => PmLink(
    id: j['id'] as int,
    code: j['code'] as String?,
    type: (j['type'] as String?) ?? 'FS',
    lag: (j['lag'] as num?)?.toInt() ?? 0,
  );
}

class PmActivity {
  final int id;
  final String name;
  final String code;
  final int durationDays;
  final String startDate;
  final String finishDate;
  final String startMode;
  final List<PmLink> predecessors;
  final double? quantity;
  final String? unit;
  final int sortOrder;
  final String rowType; // activity | group
  final int? parentId;
  final int? floorId;
  final String? floorName;
  // Progress
  final String? actualStart;
  final String? actualFinish;
  final double? percentComplete;
  final double? qtyDone;
  final String? progressRemarks;
  final bool hasProgress;
  // Compared revision (the baseline by default)
  final String? baselineStart;
  final String? baselineFinish;
  final int? varianceDays;

  bool get isGroup => rowType == 'group';

  const PmActivity({
    required this.id,
    required this.name,
    required this.code,
    required this.durationDays,
    required this.startDate,
    required this.finishDate,
    this.startMode = 'manual',
    this.predecessors = const [],
    this.quantity,
    this.unit,
    this.sortOrder = 0,
    this.rowType = 'activity',
    this.parentId,
    this.floorId,
    this.floorName,
    this.actualStart,
    this.actualFinish,
    this.percentComplete,
    this.qtyDone,
    this.progressRemarks,
    this.hasProgress = false,
    this.baselineStart,
    this.baselineFinish,
    this.varianceDays,
  });

  factory PmActivity.fromJson(Map<String, dynamic> j) => PmActivity(
    id: j['id'] as int,
    name: j['name'] as String,
    code: j['code'] as String,
    durationDays: (j['duration_days'] as num).toInt(),
    startDate: j['start_date'] as String,
    finishDate: j['finish_date'] as String,
    startMode: j['start_mode'] as String? ?? 'manual',
    predecessors: ((j['predecessors'] as List?) ?? const [])
        .map((e) => PmLink.fromJson(e as Map<String, dynamic>))
        .toList(),
    quantity: (j['quantity'] as num?)?.toDouble(),
    unit: j['unit'] as String?,
    sortOrder: (j['sort_order'] as num?)?.toInt() ?? 0,
    rowType: j['row_type'] as String? ?? 'activity',
    parentId: j['parent_id'] as int?,
    floorId: j['floor_id'] as int?,
    floorName: j['floor_name'] as String?,
    actualStart: j['actual_start'] as String?,
    actualFinish: j['actual_finish'] as String?,
    percentComplete: (j['percent_complete'] as num?)?.toDouble(),
    qtyDone: (j['qty_done'] as num?)?.toDouble(),
    progressRemarks: j['progress_remarks'] as String?,
    hasProgress: j['has_progress'] as bool? ?? false,
    baselineStart: j['baseline_start'] as String?,
    baselineFinish: j['baseline_finish'] as String?,
    varianceDays: (j['variance_days'] as num?)?.toInt(),
  );
}

class ScheduleRevision {
  final int id;
  final int revNo;
  final String status; // draft | published
  final String? reason;
  final String? createdBy;
  final String? publishedAt;

  const ScheduleRevision({
    required this.id,
    required this.revNo,
    required this.status,
    this.reason,
    this.createdBy,
    this.publishedAt,
  });

  bool get isPublished => status == 'published';

  factory ScheduleRevision.fromJson(Map<String, dynamic> j) => ScheduleRevision(
    id: j['id'] as int,
    revNo: j['rev_no'] as int,
    status: j['status'] as String,
    reason: j['reason'] as String?,
    createdBy: j['created_by'] as String?,
    publishedAt: j['published_at'] as String?,
  );
}

class ScheduleState {
  final bool baselined;
  final bool locked;
  final int? currentRevNo;
  final int? draftRevNo;
  final List<ScheduleRevision> revisions;

  const ScheduleState({
    this.baselined = false,
    this.locked = false,
    this.currentRevNo,
    this.draftRevNo,
    this.revisions = const [],
  });

  factory ScheduleState.fromJson(Map<String, dynamic>? j) => j == null
      ? const ScheduleState()
      : ScheduleState(
          baselined: j['baselined'] as bool? ?? false,
          locked: j['locked'] as bool? ?? false,
          currentRevNo: j['current_rev_no'] as int?,
          draftRevNo: j['draft_rev_no'] as int?,
          revisions: ((j['revisions'] as List?) ?? const [])
              .map((e) => ScheduleRevision.fromJson(e as Map<String, dynamic>))
              .toList(),
        );
}

/// Everything the screen shows for one project.
class ScheduleData {
  final List<PmActivity> activities;
  final ScheduleState state;
  final int? compareRevId;
  final int? compareRevNo;

  /// Client temp ref ("t12") -> new row id, after a bulk save.
  final Map<String, int> idMap;
  final List<String> warnings;

  /// Set when this is a read-only published revision rather than the live plan.
  final ScheduleRevision? viewingRevision;

  const ScheduleData({
    required this.activities,
    required this.state,
    this.compareRevId,
    this.compareRevNo,
    this.idMap = const {},
    this.warnings = const [],
    this.viewingRevision,
  });

  factory ScheduleData.fromJson(Map<String, dynamic> j) {
    final compare = j['compare'] as Map<String, dynamic>?;
    final rev = j['revision'] as Map<String, dynamic>?;
    return ScheduleData(
      activities: ((j['activities'] as List?) ?? const [])
          .map((e) => PmActivity.fromJson(e as Map<String, dynamic>))
          .toList(),
      state: ScheduleState.fromJson(j['state'] as Map<String, dynamic>?),
      compareRevId: compare?['id'] as int?,
      compareRevNo: compare?['rev_no'] as int?,
      idMap: ((j['id_map'] as Map?) ?? const {}).map((k, v) => MapEntry(k.toString(), (v as num).toInt())),
      warnings: ((j['warnings'] as List?) ?? const []).map((e) => e.toString()).toList(),
      viewingRevision: rev == null
          ? null
          : ScheduleRevision(
              id: rev['id'] as int,
              revNo: rev['rev_no'] as int,
              status: 'published',
              reason: rev['reason'] as String?,
              createdBy: rev['created_by'] as String?,
              publishedAt: rev['published_at'] as String?,
            ),
    );
  }
}

/// A problem the server found with one row of a batch.
class RowError {
  final String? ref;
  final String? field;
  final String message;
  const RowError(this.ref, this.field, this.message);
}

class ScheduleApiException implements Exception {
  final String message;
  final List<RowError> rowErrors;
  const ScheduleApiException(this.message, [this.rowErrors = const []]);

  @override
  String toString() => message;
}

/// Parsed Excel file, before anything is saved.
class ImportPreview {
  final String sheet;
  final int headerRow;
  final List<String> headers;
  final Map<String, int> mapping;
  final List<String> fields;
  final int totalRows;
  final int groups;
  final int errorCount;
  final List<Map<String, dynamic>> rows;

  const ImportPreview({
    required this.sheet,
    required this.headerRow,
    required this.headers,
    required this.mapping,
    required this.fields,
    required this.totalRows,
    required this.groups,
    required this.errorCount,
    required this.rows,
  });

  factory ImportPreview.fromJson(Map<String, dynamic> j) => ImportPreview(
    sheet: j['sheet'] as String? ?? '',
    headerRow: j['header_row'] as int? ?? 1,
    headers: ((j['headers'] as List?) ?? const []).map((e) => e.toString()).toList(),
    mapping: ((j['mapping'] as Map?) ?? const {}).map((k, v) => MapEntry(k.toString(), (v as num).toInt())),
    fields: ((j['fields'] as List?) ?? const []).map((e) => e.toString()).toList(),
    totalRows: j['total_rows'] as int? ?? 0,
    groups: j['groups'] as int? ?? 0,
    errorCount: j['error_count'] as int? ?? 0,
    rows: ((j['rows'] as List?) ?? const []).cast<Map<String, dynamic>>(),
  );
}

class ScheduleApi {
  static String get _base => '${ApiService.baseUrl}/api/project-schedule';
  static Map<String, String> get _auth => AuthService.authHeaders;
  static const _json = {'Content-Type': 'application/json'};

  static Never _fail(http.Response res, String fallback) {
    if (res.statusCode == 401) AuthService.handleUnauthorized();
    var message = '$fallback (${res.statusCode})';
    final rowErrors = <RowError>[];
    try {
      final err = jsonDecode(res.body);
      final d = err is Map ? err['detail'] : null;
      if (d is Map && d['errors'] is List) {
        for (final e in d['errors'] as List) {
          if (e is Map) {
            rowErrors.add(
              RowError(e['ref']?.toString(), e['field']?.toString(), (e['message'] ?? '').toString()),
            );
          } else {
            rowErrors.add(RowError(null, null, e.toString()));
          }
        }
        message = rowErrors.map((e) => e.message).take(3).join('\n');
        if (rowErrors.length > 3) message += '\n…and ${rowErrors.length - 3} more';
      } else if (d != null) {
        message = d.toString();
      }
    } catch (_) {}
    throw ScheduleApiException(message, rowErrors);
  }

  static Future<ScheduleData> _send(
    Future<http.Response> request,
    String fallback, {
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final res = await request.timeout(timeout);
    if (res.statusCode != 200) _fail(res, fallback);
    return ScheduleData.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  static Future<ScheduleData> getSchedule(int projectId, {int? compareRevId}) => _send(
    http.get(
      Uri.parse(
        '$_base/projects/$projectId/schedule'
        '${compareRevId == null ? '' : '?compare_rev_id=$compareRevId'}',
      ),
      headers: _auth,
    ),
    'Could not load the schedule',
  );

  static Future<ScheduleData> getRevision(int projectId, int revisionId) => _send(
    http.get(Uri.parse('$_base/projects/$projectId/schedule/revisions/$revisionId'), headers: _auth),
    'Could not load the revision',
  );

  /// Saves many grid edits at once. Each upsert carries a row's full state.
  static Future<ScheduleData> bulkSave(
    int projectId, {
    required List<Map<String, dynamic>> upserts,
    required List<int> deletes,
    required List<String> order,
  }) => _send(
    http.post(
      Uri.parse('$_base/projects/$projectId/schedule/bulk'),
      headers: {..._json, ..._auth},
      body: jsonEncode({'upserts': upserts, 'deletes': deletes, 'order': order}),
    ),
    'Save failed',
  );

  static Future<ScheduleData> saveProgress(
    int projectId, {
    required String asOfDate,
    required List<Map<String, dynamic>> entries,
  }) => _send(
    http.post(
      Uri.parse('$_base/projects/$projectId/progress'),
      headers: {..._json, ..._auth},
      body: jsonEncode({'as_of_date': asOfDate, 'entries': entries}),
    ),
    'Saving progress failed',
  );

  /// freeze_baseline | start_revision | publish | discard
  static Future<ScheduleData> revisionAction(int projectId, String action, {String? reason}) => _send(
    http.post(
      Uri.parse('$_base/projects/$projectId/schedule/revisions'),
      headers: {..._json, ..._auth},
      body: jsonEncode({'action': action, 'reason': reason}),
    ),
    'Could not update the revision',
  );

  static Future<http.Response> _upload(
    String path,
    Uint8List bytes,
    String filename,
    Map<String, String> fields,
  ) async {
    final req = http.MultipartRequest('POST', Uri.parse('$_base$path'))
      ..headers.addAll(_auth)
      ..fields.addAll(fields)
      ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
    return http.Response.fromStream(await req.send().timeout(const Duration(minutes: 2)));
  }

  static Future<ImportPreview> importPreview(
    int projectId,
    Uint8List bytes,
    String filename, {
    Map<String, int>? mapping,
  }) async {
    final res = await _upload('/projects/$projectId/schedule/import/preview', bytes, filename, {
      if (mapping != null) 'mapping': jsonEncode(mapping),
    });
    if (res.statusCode != 200) _fail(res, 'Could not read the file');
    return ImportPreview.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  /// mode: append | replace | update
  static Future<ScheduleData> importCommit(
    int projectId,
    Uint8List bytes,
    String filename, {
    required String mode,
    Map<String, int>? mapping,
  }) async {
    final res = await _upload('/projects/$projectId/schedule/import/commit', bytes, filename, {
      'mode': mode,
      if (mapping != null) 'mapping': jsonEncode(mapping),
    });
    if (res.statusCode != 200) _fail(res, 'Import failed');
    return ScheduleData.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  static Future<Uint8List> _bytes(String path, String fallback) async {
    final res = await http.get(Uri.parse('$_base$path'), headers: _auth).timeout(const Duration(seconds: 30));
    if (res.statusCode != 200) _fail(res, fallback);
    return res.bodyBytes;
  }

  static Future<Uint8List> exportExcel(int projectId) =>
      _bytes('/projects/$projectId/schedule/export', 'Export failed');

  static Future<Uint8List> importTemplate() => _bytes('/schedule/import/template', 'Download failed');
}
