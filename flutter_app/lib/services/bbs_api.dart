import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:http/http.dart' as http;

import 'api_service.dart' show ApiService;
import 'auth_service.dart';

typedef Json = Map<String, dynamic>;

Json _map(Object? o) => o == null ? <String, dynamic>{} : Map<String, dynamic>.from(o as Map);
List<Json> _list(Object? o) => ((o as List?) ?? const []).map(_map).toList();
double _d(Object? o) => (o as num?)?.toDouble() ?? 0;

/// Bar Bending Schedule module API (`/api/bbs`). Raw JSON maps are wrapped in small
/// read-only views; editing sends plain maps back.
class BbsApi {
  static String get _base => '${ApiService.baseUrl}/api/bbs';
  static Map<String, String> get _auth => AuthService.authHeaders;
  static Map<String, String> get _json => {'Content-Type': 'application/json', ..._auth};

  static Never _fail(http.Response res, String fallback) {
    if (res.statusCode == 401) AuthService.handleUnauthorized();
    String detail = '$fallback (${res.statusCode})';
    try {
      final err = jsonDecode(res.body);
      if (err is Map && err['detail'] != null) {
        final d = err['detail'];
        detail = d is List ? d.map((e) => e is Map ? (e['msg'] ?? e).toString() : '$e').join('; ') : '$d';
      }
    } catch (_) {}
    throw Exception(detail);
  }

  static Future<dynamic> _send(String method, String path, {Object? body, String fail = 'Request failed'}) async {
    final uri = Uri.parse('$_base$path');
    final req = http.Request(method, uri)..headers.addAll(body == null ? _auth : _json);
    if (body != null) req.body = jsonEncode(body);
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(seconds: 60)));
    if (res.statusCode < 200 || res.statusCode >= 300) _fail(res, fail);
    return res.body.isEmpty ? null : jsonDecode(res.body);
  }

  // reference data
  static Future<BbsCatalog> catalog() async => BbsCatalog(_map(await _send('GET', '/catalog')));

  // drawings
  static Future<List<BbsDrawing>> drawings(int projectId) async => _list(
    await _send('GET', '/projects/$projectId/drawings', fail: 'Could not load drawings'),
  ).map(BbsDrawing.new).toList();

  /// `method`: "cluster" (by drawing detail) or "standard"; null = the server's default.
  static Future<List<BbsDrawing>> upload(
    int projectId,
    List<PlatformFile> files,
    String? floor, {
    String? method,
  }) async {
    final req = http.MultipartRequest('POST', Uri.parse('$_base/projects/$projectId/drawings'))..headers.addAll(_auth);
    if (floor != null && floor.trim().isNotEmpty) req.fields['floor_level'] = floor.trim();
    if (method != null) req.fields['method'] = method;
    for (final f in files) {
      final bytes = f.bytes;
      if (bytes == null) throw Exception('Could not read ${f.name}');
      req.files.add(http.MultipartFile.fromBytes('files', bytes, filename: f.name));
    }
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 10)));
    if (res.statusCode != 201) _fail(res, 'Upload failed');
    return _list(jsonDecode(res.body)).map(BbsDrawing.new).toList();
  }

  /// DWG files in the project's Drawing Register.
  static Future<List<Json>> registerDrawings(int projectId) async =>
      _list(await _send('GET', '/projects/$projectId/register-drawings', fail: 'Could not load the register'));

  static Future<List<BbsDrawing>> fromRegister(
    int projectId,
    List<int> revisionIds,
    String? floor, {
    String? method,
  }) async => _list(
    await _send(
      'POST',
      '/projects/$projectId/drawings/from-register',
      body: {'revision_ids': revisionIds, 'floor_level': floor, 'method': ?method},
      fail: 'Could not read the register drawings',
    ),
  ).map(BbsDrawing.new).toList();

  static Future<BbsDrawing> retry(int drawingId) async =>
      BbsDrawing(_map(await _send('POST', '/drawings/$drawingId/retry', fail: 'Retry failed')));

  // members
  static Future<BbsMember> member(int id) async => BbsMember(_map(await _send('GET', '/members/$id')));

  static Future<BbsMember> correctFact(int factId, Json value, String reason, String? note) async => BbsMember(
    _map(
      await _send(
        'PATCH',
        '/member-facts/$factId',
        body: {'value': value, 'reason_code': reason, 'note': note},
        fail: 'Could not save',
      ),
    ),
  );

  static Future<BbsMember> resolveConflict(int memberId, int factId, String reason, String? note) async => BbsMember(
    _map(
      await _send(
        'POST',
        '/members/$memberId/resolve-conflict',
        body: {'fact_id': factId, 'reason_code': reason, 'note': note},
        fail: 'Could not resolve',
      ),
    ),
  );

  // settings
  // runs
  // ── a drawing's BBS ──
  static Future<Json> drawingResult(int drawingId) async => _map(await _send('GET', '/drawings/$drawingId/result'));

  static Future<Json> issueDrawing(int drawingId) async =>
      _map(await _send('POST', '/drawings/$drawingId/issue', fail: 'Could not issue the BBS'));

  static Future<(Uint8List, String)> drawingXlsx(int drawingId) => _xlsx('/drawings/$drawingId/bbs-xlsx');

  static Future<(Uint8List, String)> _xlsx(String path) async {
    final res = await http.post(Uri.parse('$_base$path'), headers: _auth).timeout(const Duration(seconds: 120));
    if (res.statusCode != 200) _fail(res, 'Could not make the BBS');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'BBS.xlsx';
    return (res.bodyBytes, name);
  }

  // ── the whole project: all its drawings in one BBS ──
  static Future<Json> projectResult(int projectId) async => _map(await _send('GET', '/projects/$projectId/result'));

  static Future<Json> issueProject(int projectId) async =>
      _map(await _send('POST', '/projects/$projectId/issue', fail: 'Could not issue the BBS'));

  static Future<(Uint8List, String)> projectXlsx(int projectId) => _xlsx('/projects/$projectId/bbs-xlsx');

  // ── answers ──
  static Future<void> confirm(int memberId, Json body) async =>
      _send('POST', '/members/$memberId/confirm', body: body, fail: 'Could not save');

  static Future<void> choose(int memberId, Json body) async =>
      _send('POST', '/members/$memberId/choose', body: body, fail: 'Could not save');

  static Future<Uint8List> exportXlsx(int runId) async {
    final res = await http
        .get(Uri.parse('$_base/runs/$runId/export?format=xlsx'), headers: _auth)
        .timeout(const Duration(seconds: 60));
    if (res.statusCode != 200) _fail(res, 'Export failed');
    return res.bodyBytes;
  }
}

// ─── views over the JSON ─────────────────────────────────────────────────

class BbsCatalog {
  final Json j;
  BbsCatalog(this.j);
  List<Json> get memberTypes => _list(j['member_types']);
  List<Json> get shapes => _list(j['shapes']);
  List<String> get sheetTypes => ((j['sheet_types'] as List?) ?? []).cast<String>();
  List<Json> get reasonCodes => _list(j['reason_codes']);
  Map<String, Json> get exposureCovers => {for (final e in _map(j['exposure_covers']).entries) e.key: _map(e.value)};
  Json typeInfo(String t) => memberTypes.firstWhere((m) => m['type'] == t, orElse: () => {});
}

class BbsDrawing {
  final Json j;
  BbsDrawing(this.j);
  int get id => j['id'] as int;
  String get filename => j['filename'] as String;
  String get status => j['status'] as String;
  String? get error => j['error'] as String?;
  bool get reused => j['reused'] == true;
  int get membersFound => (j['members_found'] as int?) ?? 0;
  int get sizeBytes => (j['size_bytes'] as int?) ?? 0;
  String? get converter => j['converter'] as String?;
  String? get dwgVersion => j['dwg_version'] as String?;
  String? get uploadedBy => j['uploaded_by'] as String?;
  String? get createdAt => j['created_at'] as String?;
  List<Json> get warnings => _list(j['warnings']).where((w) => w['code'] != 'floor').toList();
  String? get floor => _list(j['warnings']).where((w) => w['code'] == 'floor').firstOrNull?['floor_level'] as String?;
  Json get task => _map(j['task']);
  int get progress => (task['progress_pct'] as int?) ?? 0;
  bool get working => !(status == 'done' || status == 'failed');
  bool get fromRegister => j['drawing_revision_id'] != null;
  String get readMethod => (j['read_method'] as String?) ?? 'standard';
  int get claudeCalls => (_map(j['claude'])['calls'] as int?) ?? 0;
  double get claudeCost => _d(_map(j['claude'])['cost_usd']);
  // the draft BBS made automatically when the drawing was read
  Json get bbs => _map(j['bbs']);
  int? get bbsRunId => bbs['run_id'] as int?;
  int get bbsMembers => (bbs['members'] as int?) ?? 0;
  int get bbsBars => (bbs['bars'] as int?) ?? 0;
  double get bbsWeightKg => _d(bbs['weight_kg']);
  int get bbsAssumedRows => (bbs['assumed_rows'] as int?) ?? 0;
  int get bbsFlaggedRows => (bbs['flagged_rows'] as int?) ?? 0;
  String get bbsStatus => (bbs['status'] as String?) ?? '';
}

class BbsMember {
  final Json j;
  BbsMember(this.j);
  int get id => j['id'] as int;
  String get type => j['member_type'] as String;
  String get code => j['member_code'] as String;
  String get floor => (j['floor_level'] as String?) ?? '';
  int get count => (j['count'] as int?) ?? 1;
  String get status => j['status'] as String;
  String get source => j['source'] as String;
  List<Json> get missing => _list(j['missing']);
  List<Json> get facts => _list(j['facts']);
  Json? get spec => j['spec'] == null ? null : _map(j['spec']);
}
