import 'dart:convert';
import 'dart:typed_data';
import 'package:file_picker/file_picker.dart';
import 'package:http/http.dart' as http;
import 'api_service.dart' show ApiService;
import 'auth_service.dart';

const List<String> kDisciplines = ['Architectural', 'Structural', 'MEP', 'Civil'];

/// Issue types a revision is uploaded as (API value → label).
const String kIssueGfc = 'GFC';
const String kIssueAdvance = 'ADVANCE';
const Map<String, String> kIssueTypes = {kIssueGfc: 'GFC', kIssueAdvance: 'Advance Copy'};

class DrawingRevision {
  final int id;
  final String rev; // R0, R1, …
  final int revNo;
  final String filename;
  final String fmt; // PDF | DWG
  final int sizeBytes;
  final String? remarks;
  final String? uploadedBy;
  final DateTime? uploadedAt;
  final String previewStatus; // none | pending | ready | failed
  final String issueType; // GFC | ADVANCE
  final bool isCurrent;

  bool get isAdvance => issueType == kIssueAdvance;
  String get issueLabel => kIssueTypes[issueType] ?? issueType;

  const DrawingRevision({
    required this.id,
    required this.rev,
    required this.revNo,
    required this.filename,
    required this.fmt,
    required this.sizeBytes,
    this.remarks,
    this.uploadedBy,
    this.uploadedAt,
    required this.previewStatus,
    required this.issueType,
    required this.isCurrent,
  });

  factory DrawingRevision.fromJson(Map<String, dynamic> j) => DrawingRevision(
        id: j['id'] as int,
        rev: j['rev'] as String,
        revNo: j['rev_no'] as int,
        filename: j['filename'] as String,
        fmt: j['fmt'] as String,
        sizeBytes: j['size_bytes'] as int? ?? 0,
        remarks: j['remarks'] as String?,
        uploadedBy: j['uploaded_by'] as String?,
        // the API sends naive UTC timestamps
        uploadedAt: j['uploaded_at'] == null ? null : DateTime.parse('${j['uploaded_at']}Z').toLocal(),
        previewStatus: j['preview_status'] as String? ?? 'none',
        issueType: j['issue_type'] as String? ?? kIssueGfc,
        isCurrent: j['status'] == 'current',
      );
}

class Drawing {
  final int id;
  final String number;
  final String title;
  final String discipline;
  final List<DrawingRevision> revisions; // newest first
  final String? serverNextRev; // from the server: deleted revision numbers are never reused

  DrawingRevision get current => revisions.first;
  String get nextRev => serverNextRev ?? 'R${current.revNo + 1}';

  const Drawing({
    required this.id,
    required this.number,
    required this.title,
    required this.discipline,
    required this.revisions,
    this.serverNextRev,
  });

  factory Drawing.fromJson(Map<String, dynamic> j) => Drawing(
        id: j['id'] as int,
        number: j['number'] as String,
        title: j['title'] as String,
        discipline: j['discipline'] as String,
        revisions: ((j['revisions'] as List?) ?? [])
            .map((e) => DrawingRevision.fromJson(e as Map<String, dynamic>))
            .toList(),
        serverNextRev: j['next_rev'] as String?,
      );
}

class DrawingApi {
  static String get _base => '${ApiService.baseUrl}/api/drawing-register';
  static Map<String, String> get _auth => AuthService.authHeaders;

  static Never _fail(http.Response res, String fallback) {
    if (res.statusCode == 401) AuthService.handleUnauthorized();
    String detail = '$fallback (${res.statusCode})';
    try {
      final err = jsonDecode(res.body);
      if (err is Map && err['detail'] != null) detail = err['detail'].toString();
    } catch (_) {}
    throw Exception(detail);
  }

  static Drawing _drawing(http.Response res) => Drawing.fromJson(jsonDecode(res.body) as Map<String, dynamic>);

  static Future<List<Drawing>> list(int projectId) async {
    final res = await http
        .get(Uri.parse('$_base/projects/$projectId/drawings'), headers: _auth)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) _fail(res, 'Could not load drawings');
    return (jsonDecode(res.body) as List).map((e) => Drawing.fromJson(e as Map<String, dynamic>)).toList();
  }

  static Future<Drawing> get(int drawingId) async {
    final res = await http.get(Uri.parse('$_base/drawings/$drawingId'), headers: _auth).timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) _fail(res, 'Could not load drawing');
    return _drawing(res);
  }

  static Future<Drawing> _upload(String path, PlatformFile file, Map<String, String> fields) async {
    final bytes = file.bytes;
    if (bytes == null) throw Exception('Could not read ${file.name}');
    final req = http.MultipartRequest('POST', Uri.parse('$_base$path'))
      ..headers.addAll(_auth)
      ..fields.addAll(fields)
      ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: file.name));
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 10)));
    if (res.statusCode != 201) _fail(res, 'Upload failed');
    return _drawing(res);
  }

  static Future<Drawing> createDrawing(int projectId, PlatformFile file,
          {required String number,
          required String title,
          required String discipline,
          required String issueType,
          String remarks = ''}) =>
      _upload('/projects/$projectId/drawings', file, {
        'number': number,
        'title': title,
        'discipline': discipline,
        'issue_type': issueType,
        'remarks': remarks,
      });

  static Future<Drawing> addRevision(int drawingId, PlatformFile file,
          {required String issueType, String remarks = ''}) =>
      _upload('/drawings/$drawingId/revisions', file, {'issue_type': issueType, 'remarks': remarks});

  /// Deletes one revision; returns the drawing without it (the next highest is current).
  static Future<Drawing> deleteRevision(int revisionId) async {
    final res = await http
        .delete(Uri.parse('$_base/revisions/$revisionId'), headers: _auth)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) _fail(res, 'Could not delete the revision');
    return _drawing(res);
  }

  /// Deletes a drawing and all its revisions.
  static Future<void> deleteDrawing(int drawingId) async {
    final res = await http
        .delete(Uri.parse('$_base/drawings/$drawingId'), headers: _auth)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 204) _fail(res, 'Could not delete the drawing');
  }

  /// The project's register report (every live drawing and revision): [format] is 'xlsx' or 'csv'.
  /// Returns the file and the name the server gave it.
  static Future<({Uint8List bytes, String filename})> report(int projectId, String format) async {
    final res = await http
        .get(Uri.parse('$_base/projects/$projectId/report?format=$format'), headers: _auth)
        .timeout(const Duration(minutes: 2));
    if (res.statusCode != 200) _fail(res, 'Could not create the report');
    final match = RegExp(r'filename="([^"]+)"').firstMatch(res.headers['content-disposition'] ?? '');
    return (bytes: res.bodyBytes, filename: match?.group(1) ?? 'Drawing_Register.$format');
  }

  static Future<Uint8List> fileBytes(int revisionId) async {
    final res = await http
        .get(Uri.parse('$_base/revisions/$revisionId/file'), headers: _auth)
        .timeout(const Duration(minutes: 5));
    if (res.statusCode != 200) _fail(res, 'Download failed');
    return res.bodyBytes;
  }

  static Future<Uint8List> previewBytes(int revisionId) async {
    final res = await http
        .get(Uri.parse('$_base/revisions/$revisionId/preview'), headers: _auth)
        .timeout(const Duration(seconds: 60));
    if (res.statusCode != 200) _fail(res, 'Preview not available');
    return res.bodyBytes;
  }
}
