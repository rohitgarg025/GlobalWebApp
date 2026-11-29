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

  static Future<List<BbsDrawing>> upload(int projectId, List<PlatformFile> files, String? floor) async {
    final req = http.MultipartRequest('POST', Uri.parse('$_base/projects/$projectId/drawings'))..headers.addAll(_auth);
    if (floor != null && floor.trim().isNotEmpty) req.fields['floor_level'] = floor.trim();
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

  static Future<List<BbsDrawing>> fromRegister(int projectId, List<int> revisionIds, String? floor) async => _list(
    await _send(
      'POST',
      '/projects/$projectId/drawings/from-register',
      body: {'revision_ids': revisionIds, 'floor_level': floor},
      fail: 'Could not read the register drawings',
    ),
  ).map(BbsDrawing.new).toList();

  static Future<Json> applyNotes(int drawingId) async =>
      _map(await _send('POST', '/drawings/$drawingId/apply-notes', fail: 'Could not apply the notes'));

  static Future<BbsDrawing> retry(int drawingId) async =>
      BbsDrawing(_map(await _send('POST', '/drawings/$drawingId/retry', fail: 'Retry failed')));

  static Future<List<Json>> sheets(int drawingId) async => _list(await _send('GET', '/drawings/$drawingId/sheets'));

  static Future<Json> correctSheet(int sheetId, String type, String reason, String? note) async => _map(
    await _send(
      'PATCH',
      '/sheets/$sheetId',
      body: {'sheet_type': type, 'reason_code': reason, 'note': note},
      fail: 'Could not save',
    ),
  );

  // members
  static Future<BbsAvailability> availability(int projectId) async =>
      BbsAvailability(_map(await _send('GET', '/projects/$projectId/availability')));

  static Future<List<BbsMember>> members(int projectId) async => _list(
    await _send('GET', '/projects/$projectId/members', fail: 'Could not load members'),
  ).map(BbsMember.new).toList();

  static Future<BbsMember> member(int id) async => BbsMember(_map(await _send('GET', '/members/$id')));

  static Future<BbsMember> saveMember(int projectId, Json spec, {int? id}) async => BbsMember(
    _map(
      id == null
          ? await _send('POST', '/projects/$projectId/members', body: spec, fail: 'Could not add member')
          : await _send('PUT', '/members/$id', body: spec, fail: 'Could not save member'),
    ),
  );

  static Future<void> deleteMember(int id) => _send('DELETE', '/members/$id', fail: 'Could not delete');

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
  static Future<Json> settings(int projectId) async => _map(await _send('GET', '/projects/$projectId/settings'));

  static Future<Json> saveSettings(int projectId, Json settings, int? consultantId) async => _map(
    await _send(
      'PUT',
      '/projects/$projectId/settings',
      body: {'settings': settings, 'consultant_id': consultantId},
      fail: 'Could not save settings',
    ),
  );

  static Future<List<Json>> consultants() async => _list(await _send('GET', '/consultants'));

  static Future<Json> addConsultant(String name) async =>
      _map(await _send('POST', '/consultants', body: {'name': name}, fail: 'Could not add consultant'));

  // runs
  static Future<List<BbsRunSummary>> runs(int projectId) async =>
      _list(await _send('GET', '/projects/$projectId/runs')).map(BbsRunSummary.new).toList();

  static Future<BbsRun> createRun(int projectId, List<int> memberIds, String? title) async => BbsRun(
    _map(
      await _send(
        'POST',
        '/projects/$projectId/runs',
        body: {'member_ids': memberIds, 'title': title},
        fail: 'Could not generate the BBS',
      ),
    ),
  );

  static Future<BbsRun> run(int id) async => BbsRun(_map(await _send('GET', '/runs/$id', fail: 'Could not load')));

  static Future<void> deleteRun(int id) => _send('DELETE', '/runs/$id', fail: 'Could not delete');

  static Future<BbsRun> editBar(int barId, Json changes, String reason, String? note) async => BbsRun(
    _map(
      await _send(
        'PATCH',
        '/bars/$barId',
        body: {'changes': changes, 'reason_code': reason, 'note': note},
        fail: 'Could not save',
      ),
    ),
  );

  static Future<BbsRun> resolveFlag(int barId, String code, String reason, String? note) async => BbsRun(
    _map(
      await _send(
        'POST',
        '/bars/$barId/resolve-flag',
        body: {'code': code, 'reason_code': reason, 'note': note},
        fail: 'Could not resolve',
      ),
    ),
  );

  static Future<BbsRun> approve(int runId) async =>
      BbsRun(_map(await _send('POST', '/runs/$runId/approve', fail: 'Could not approve')));

  static Future<BbsRun> revise(int runId) async =>
      BbsRun(_map(await _send('POST', '/runs/$runId/revise', fail: 'Could not start a revision')));

  // ── a drawing's BBS ──
  static Future<Json> drawingResult(int drawingId) async => _map(await _send('GET', '/drawings/$drawingId/result'));

  static Future<Json> issueDrawing(int drawingId) async =>
      _map(await _send('POST', '/drawings/$drawingId/issue', fail: 'Could not issue the BBS'));

  static Future<(Uint8List, String)> drawingXlsx(int drawingId) async {
    final res = await http
        .post(Uri.parse('$_base/drawings/$drawingId/bbs-xlsx'), headers: _auth)
        .timeout(const Duration(seconds: 120));
    if (res.statusCode != 200) _fail(res, 'Could not make the BBS');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'BBS.xlsx';
    return (res.bodyBytes, name);
  }

  // ── the simple screen ──
  static Future<Json> overview(int projectId) async => _map(await _send('GET', '/projects/$projectId/overview'));

  static Future<void> confirm(int memberId, Json body) async =>
      _send('POST', '/members/$memberId/confirm', body: body, fail: 'Could not save');

  static Future<void> choose(int memberId, Json body) async =>
      _send('POST', '/members/$memberId/choose', body: body, fail: 'Could not save');

  static Future<Json> issue(int projectId) async =>
      _map(await _send('POST', '/projects/$projectId/issue', fail: 'Could not issue the BBS'));

  /// Drawings in, BBS out: one draft workbook of every complete member from all the project's drawings.
  static Future<(Uint8List, String)> projectXlsx(int projectId) async {
    final res = await http
        .post(Uri.parse('$_base/projects/$projectId/bbs-xlsx'), headers: _auth)
        .timeout(const Duration(seconds: 120));
    if (res.statusCode != 200) _fail(res, 'Could not make the BBS');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'BBS.xlsx';
    return (res.bodyBytes, name);
  }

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

class BbsAvailability {
  final Json j;
  BbsAvailability(this.j);
  List<Json> get rows => _list(j['rows']);
}

class BbsRunSummary {
  final Json j;
  BbsRunSummary(this.j);
  int get id => j['id'] as int;
  String get title => (j['title'] as String?) ?? 'BBS ${j['id']}';
  String get status => j['status'] as String;
  int get revision => j['revision'] as int;
  int get memberCount => (j['member_count'] as int?) ?? 0;
  double get totalKg => _d(j['total_kg']);
  String? get createdBy => j['created_by'] as String?;
  String? get createdAt => j['created_at'] as String?;
  String? get approvedBy => j['approved_by'] as String?;
  String? get approvedAt => j['approved_at'] as String?;
  String get engineVersion => (j['engine_version'] as String?) ?? '';
}

class BbsRun extends BbsRunSummary {
  BbsRun(super.j);
  List<BbsBar> get bars => _list(j['bars']).map(BbsBar.new).toList();
  Json get totals => _map(j['totals']);
  int get openFlags => (j['open_flags'] as int?) ?? 0;
  List<BbsRunSummary> get revisions => _list(j['revisions']).map(BbsRunSummary.new).toList();
}

class BbsBar {
  final Json j;
  BbsBar(this.j);
  int get id => j['id'] as int;
  String get mark => j['bar_mark'] as String;
  String get member => '${j['floor_level'] ?? ''} ${j['member_code']}'.trim();
  String get description => (j['description'] as String?) ?? '';
  String get shapeKey => j['shape_key'] as String;
  String get shapeCode => j['shape_code'] as String;
  Json get params => _map(j['params']);
  String? get sketch => j['sketch_svg'] as String?;
  int get dia => j['dia_mm'] as int;
  int get nosPerMember => j['nos_per_member'] as int;
  int get members => j['members'] as int;
  int get nos => j['nos'] as int;
  int get laps => (j['laps'] as int?) ?? 0;
  double get cutLength => _d(j['cut_length_mm']);
  double get totalLength => _d(j['total_length_m']);
  double get weight => _d(j['weight_kg']);
  double get confidence => _d(j['confidence']);
  bool get overridden => j['overridden'] == true;
  List<Json> get flags => _list(j['flags']);
  List<Json> get openFlags => flags.where((f) => f['severity'] != 'info' && f['resolved'] == null).toList();
  List<Json> get trace => _list(j['trace']);
}
