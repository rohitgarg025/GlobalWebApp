import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:http/http.dart' as http;

import 'api_service.dart' show ApiService;
import 'auth_service.dart';

typedef Json = Map<String, dynamic>;

Json _map(Object? o) => o == null ? <String, dynamic>{} : Map<String, dynamic>.from(o as Map);
double _d(Object? o) => (o as num?)?.toDouble() ?? 0;

/// Contract Management module API (`/api/contracts`, module id `contract_extractor`): upload a contract, work order or purchase order (any
/// project); Claude or the private AI reads it and returns its key fields, with quotes, as an Excel file.
class ContractApi {
  static String get _base => '${ApiService.baseUrl}/api/contracts';
  static Map<String, String> get _auth => AuthService.authHeaders;

  /// File types the server reads.
  static const extensions = ['pdf', 'docx', 'jpg', 'jpeg', 'png', 'heic', 'heif'];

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

  /// Which engines are set up on this server: {claude: {available, where, model}, rag: {available, where}}.
  static Future<Json> engines() async => _map(await _send('GET', '/engines', fail: 'Could not check the AI engines'));

  /// The signed-in user's recent runs.
  static Future<List<ContractJob>> jobs() async =>
      ((await _send('GET', '/jobs', fail: 'Could not load runs')) as List)
          .map((e) => ContractJob(_map(e)))
          .toList();

  static Future<ContractJob> job(String id) async => ContractJob(_map(await _send('GET', '/jobs/$id')));

  /// Marks a run as `tender` or `potential_project` (null clears it).
  static Future<ContractJob> setCategory(String id, String? category) async {
    final res = await http
        .patch(Uri.parse('$_base/jobs/$id'),
            headers: {..._auth, 'Content-Type': 'application/json'}, body: jsonEncode({'category': category}))
        .timeout(const Duration(seconds: 30));
    if (res.statusCode != 200) _fail(res, 'Could not save the type');
    return ContractJob(_map(jsonDecode(res.body)));
  }

  static Future<void> deleteJob(String id) => _send('DELETE', '/jobs/$id', fail: 'Could not delete');

  /// Uploads the document and starts reading it. [engine] is `claude` or `rag`.
  static Future<ContractJob> start(PlatformFile file, String engine) async {
    final bytes = file.bytes;
    if (bytes == null) throw Exception('Could not read ${file.name}');
    final req = http.MultipartRequest('POST', Uri.parse('$_base/jobs'))
      ..headers.addAll(_auth)
      ..fields['engine'] = engine
      ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: file.name));
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 10)));
    if (res.statusCode != 201) _fail(res, 'Upload failed');
    return ContractJob(_map(jsonDecode(res.body)));
  }

  /// The run's Excel file: (bytes, file name).
  static Future<(Uint8List, String)> excel(String jobId) async {
    final res = await http
        .get(Uri.parse('$_base/jobs/$jobId/excel'), headers: _auth)
        .timeout(const Duration(minutes: 2));
    if (res.statusCode != 200) _fail(res, 'Download failed');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'Contract - extracted fields.xlsx';
    return (res.bodyBytes, name);
  }
}

/// One extraction run.
class ContractJob {
  final Json j;
  ContractJob(this.j);

  String get id => j['id'] as String;
  String get engine => (j['engine'] as String?) ?? 'claude';
  String get fileName => (j['file_name'] as String?) ?? '';
  String get status => (j['status'] as String?) ?? 'queued';
  bool get isBusy => status == 'queued' || status == 'running';
  bool get isDone => status == 'done';
  bool get isFailed => status == 'failed';
  double get progress => _d(j['progress']);
  String get message => (j['message'] as String?) ?? '';
  String? get error => j['error'] as String?;
  String get createdAt => (j['created_at'] as String?) ?? '';

  /// `tender`, `potential_project`, or null when not marked yet.
  String? get category => j['category'] as String?;

  Json get _summary => _map(j['summary']);
  int get verified => (_summary['verified'] as num?)?.toInt() ?? 0;
  int get toCheck => (_summary['check'] as num?)?.toInt() ?? 0;
  int get notFound => (_summary['not_found'] as num?)?.toInt() ?? 0;
  double get seconds => _d(_summary['seconds']);
}
