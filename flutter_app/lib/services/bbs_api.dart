import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:http/http.dart' as http;

import 'api_service.dart' show ApiService;
import 'auth_service.dart';

typedef Json = Map<String, dynamic>;

Json _map(Object? o) => o == null ? <String, dynamic>{} : Map<String, dynamic>.from(o as Map);
double _d(Object? o) => (o as num?)?.toDouble() ?? 0;

/// Bar Bending Schedule module API (`/api/bbs`): upload DXF drawings for a project, the server
/// reads them and returns the BBS as an Excel workbook.
class BbsApi {
  static String get _base => '${ApiService.baseUrl}/api/bbs';
  static Map<String, String> get _auth => AuthService.authHeaders;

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

  static Future<dynamic> _send(String method, String path, {String fail = 'Request failed'}) async {
    final req = http.Request(method, Uri.parse('$_base$path'))..headers.addAll(_auth);
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(seconds: 60)));
    if (res.statusCode < 200 || res.statusCode >= 300) _fail(res, fail);
    return res.body.isEmpty ? null : jsonDecode(res.body);
  }

  /// Convention presets: [{name, label}].
  static Future<List<Json>> conventions() async =>
      ((await _send('GET', '/conventions', fail: 'Could not load presets')) as List).map(_map).toList();

  static Future<List<BbsJob>> jobs(int projectId) async =>
      ((await _send('GET', '/projects/$projectId/jobs', fail: 'Could not load BBS runs')) as List)
          .map((e) => BbsJob(_map(e)))
          .toList();

  static Future<BbsJob> job(String id) async => BbsJob(_map(await _send('GET', '/jobs/$id')));

  static Future<void> deleteJob(String id) => _send('DELETE', '/jobs/$id', fail: 'Could not delete');

  /// Uploads the DXF files and starts the BBS. [options] follows the server's JobOptions
  /// (title_filter, column_band, elements, conventions_preset, conventions, subtitle, …).
  static Future<BbsJob> start(int projectId, List<PlatformFile> files, Json options) async {
    final req = http.MultipartRequest('POST', Uri.parse('$_base/projects/$projectId/jobs'))..headers.addAll(_auth);
    req.fields['options'] = jsonEncode(options);
    for (final f in files) {
      final bytes = f.bytes;
      if (bytes == null) throw Exception('Could not read ${f.name}');
      req.files.add(http.MultipartFile.fromBytes('files', bytes, filename: f.name));
    }
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 15)));
    if (res.statusCode != 201) _fail(res, 'Upload failed');
    return BbsJob(_map(jsonDecode(res.body)));
  }

  /// The BBS workbook: (bytes, file name).
  static Future<(Uint8List, String)> xlsx(String jobId) => _file('/jobs/$jobId/bbs.xlsx', 'BBS.xlsx');

  /// Every Claude call of the run (images, prompts, answers), to trace any figure.
  static Future<(Uint8List, String)> audit(String jobId) => _file('/jobs/$jobId/audit.zip', 'bbs-audit.zip');

  static Future<(Uint8List, String)> _file(String path, String fallbackName) async {
    final res = await http.get(Uri.parse('$_base$path'), headers: _auth).timeout(const Duration(minutes: 2));
    if (res.statusCode != 200) _fail(res, 'Download failed');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? fallbackName;
    return (res.bodyBytes, name);
  }
}

/// One BBS run of a project.
class BbsJob {
  final Json j;
  BbsJob(this.j);

  String get id => j['id'] as String;
  String get status => (j['status'] as String?) ?? 'queued';
  bool get isBusy => status == 'queued' || status == 'running';
  bool get isDone => status == 'done';
  bool get isFailed => status == 'failed';
  double get progress => _d(j['progress']);
  String get message => (j['message'] as String?) ?? '';
  String? get error => j['error'] as String?;
  List<String> get files => ((j['files'] as List?) ?? const []).map((e) => '$e').toList();
  Json get options => _map(j['options']);
  String get createdBy => (j['created_by'] as String?) ?? '';
  String? get createdAt => j['created_at'] as String?;

  Json get _result => _map(j['result']);
  double get totalMt => _d(_result['grand_total_mt']);
  int get members => (_result['members'] as num?)?.toInt() ?? 0;
  int get reviewItems => (_result['review_items'] as num?)?.toInt() ?? 0;

  /// kg per element ("beam", "slab", "column"), with kg per bar dia.
  Map<String, Map<String, double>> get totalsKg => {
    for (final e in _map(_result['totals_kg']).entries)
      e.key: {for (final d in _map(e.value).entries) d.key: _d(d.value)},
  };
}
