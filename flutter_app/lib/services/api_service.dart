import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/foundation.dart' show kIsWeb, kReleaseMode;
import 'package:http/http.dart' as http;
import 'package:file_picker/file_picker.dart';

import '../models/report_type.dart';
import '../models/output_file.dart';
import '../models/mpr_record.dart';
import 'auth_service.dart';

/// One problem with an uploaded file. [slot] is 1-based; 0 means it is not
/// tied to one file (the month, or files from different projects).
class ReportInputError {
  final int slot;
  final String code;
  final String message;

  const ReportInputError({required this.slot, required this.code, required this.message});

  factory ReportInputError.fromJson(Map<String, dynamic> json) => ReportInputError(
        slot: json['slot'] as int? ?? 0,
        code: json['code'] as String? ?? '',
        message: json['message'] as String? ?? '',
      );
}

/// The backend checked the files and refused them (422 with a list of errors).
class ReportValidationException implements Exception {
  final String message;
  final List<ReportInputError> errors;

  const ReportValidationException(this.message, this.errors);

  @override
  String toString() => message;
}

/// The Project Name read from one MPR input file, and the app project of that name.
class MprProjectCheck {
  final String? fileType;
  final List<String> projectNames;
  final int? projectId; // app project with the same name, if any
  final String? projectName;

  const MprProjectCheck({
    this.fileType,
    this.projectNames = const [],
    this.projectId,
    this.projectName,
  });

  factory MprProjectCheck.fromJson(Map<String, dynamic> json) {
    final project = json['project'] as Map<String, dynamic>?;
    return MprProjectCheck(
      fileType: json['file_type'] as String?,
      projectNames: List<String>.from(json['project_names'] as List? ?? const []),
      projectId: project?['id'] as int?,
      projectName: project?['name'] as String?,
    );
  }
}

class ApiService {
  static const String baseUrl = String.fromEnvironment(
    'API_URL',
    defaultValue: kReleaseMode ? '' : 'http://127.0.0.1:8765',
  );

  /// Fail fast instead of silently calling localhost from a release build.
  /// Web release builds may use an empty API_URL for same-origin /api calls.
  static void validateApiConfiguration() {
    if (!kReleaseMode) return;
    if (baseUrl.contains('localhost') || baseUrl.contains('127.0.0.1')) {
      throw StateError('API_URL must not point to localhost in release builds.');
    }
    if (baseUrl.isEmpty && !kIsWeb) {
      throw StateError('API_URL is required for non-web release builds.');
    }
  }

  /// Auth headers for every API call; signs the user out on a 401.
  static Map<String, String> get _auth => AuthService.authHeaders;

  static void _check401(http.Response response) {
    if (response.statusCode == 401) AuthService.handleUnauthorized();
  }

  Future<bool> checkHealth() async {
    try {
      final response = await http
          .get(Uri.parse('$baseUrl/api/health'))
          .timeout(const Duration(seconds: 5));
      return response.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  Future<List<ReportType>> fetchReportTypes() async {
    final response = await http
        .get(Uri.parse('$baseUrl/api/report-types'), headers: _auth)
        .timeout(const Duration(seconds: 10));

    _check401(response);
    if (response.statusCode != 200) {
      throw Exception('Failed to fetch report types: ${response.statusCode}');
    }

    final data = jsonDecode(response.body) as Map<String, dynamic>;
    final list = data['report_types'] as List;
    return list.map((e) => ReportType.fromJson(e as Map<String, dynamic>)).toList();
  }

  Future<GenerateReportResult> generateReport({
    required String reportTypeId,
    required List<PlatformFile> files,
    String? reportMonth, // YYYY-MM, for report types that require a month
    bool monthConfirmed = false,
    int? projectId, // the app project, for report types that require one
    String? projectName, // or the Project Name from the files, as the user confirmed it
    void Function(int sent, int total)? onProgress,
  }) async {
    final uri = Uri.parse('$baseUrl/api/reports/generate');
    final request = http.MultipartRequest('POST', uri);
    request.headers.addAll(_auth);

    request.fields['report_type_id'] = reportTypeId;
    if (reportMonth != null) {
      request.fields['report_month'] = reportMonth;
      request.fields['month_confirmed'] = monthConfirmed.toString();
    }
    if (projectId != null) request.fields['project_id'] = projectId.toString();
    if (projectName != null) request.fields['project_name'] = projectName;

    for (final file in files) {
      final bytes = file.bytes;
      if (bytes == null) throw Exception('Could not read file: ${file.name}');
      request.files.add(http.MultipartFile.fromBytes(
        'files',
        bytes,
        filename: file.name,
      ));
    }

    final streamedResponse = await request.send().timeout(const Duration(minutes: 5));
    final response = await http.Response.fromStream(streamedResponse);

    _check401(response);
    if (response.statusCode != 200) {
      String detail = 'Report generation failed.';
      try {
        final err = jsonDecode(response.body) as Map<String, dynamic>;
        final d = err['detail'];
        if (d is Map<String, dynamic> && d['errors'] is List) {
          throw ReportValidationException(
            d['message']?.toString() ?? 'The files can\'t be used for this report.',
            (d['errors'] as List)
                .map((e) => ReportInputError.fromJson(e as Map<String, dynamic>))
                .toList(),
          );
        }
        detail = d?.toString() ?? detail;
      } on ReportValidationException {
        rethrow;
      } catch (_) {}
      throw Exception(detail);
    }

    return GenerateReportResult.fromJson(
      jsonDecode(response.body) as Map<String, dynamic>,
    );
  }

  /// Every MPR the app has kept for an app project, or for a project name from the
  /// ERP files, newest month first.
  Future<List<MprRecord>> listMprs({int? projectId, String? projectName}) async {
    final query = projectId != null
        ? {'project_id': projectId.toString()}
        : {'project_name': projectName ?? ''};
    final response = await http
        .get(Uri.parse('$baseUrl/api/reports/mpr').replace(queryParameters: query), headers: _auth)
        .timeout(const Duration(seconds: 20));
    _check401(response);
    if (response.statusCode != 200) {
      throw Exception('Could not load earlier MPRs (${response.statusCode})');
    }
    final body = jsonDecode(response.body) as Map<String, dynamic>;
    return (body['reports'] as List)
        .map((e) => MprRecord.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  /// Reads the Project Name from one input file (the Resource Reconciliation).
  Future<MprProjectCheck> readMprProjectName(PlatformFile file) async {
    final bytes = file.bytes;
    if (bytes == null) throw Exception('Could not read file: ${file.name}');
    final request = http.MultipartRequest('POST', Uri.parse('$baseUrl/api/reports/mpr/project-name'))
      ..headers.addAll(_auth)
      ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: file.name));
    final response = await http.Response.fromStream(
        await request.send().timeout(const Duration(minutes: 1)));
    _check401(response);
    if (response.statusCode != 200) {
      throw Exception('Could not read the project name (${response.statusCode})');
    }
    return MprProjectCheck.fromJson(jsonDecode(response.body) as Map<String, dynamic>);
  }

  Future<Uint8List> downloadMpr(int reportId) async {
    final response = await http
        .get(Uri.parse('$baseUrl/api/reports/mpr/$reportId/download'), headers: _auth)
        .timeout(const Duration(minutes: 2));
    _check401(response);
    if (response.statusCode != 200) {
      throw Exception('Download failed: ${response.statusCode}');
    }
    return response.bodyBytes;
  }

  Future<Uint8List> downloadFile(String fileId) async {
    final response = await http
        .get(Uri.parse('$baseUrl/api/reports/download/$fileId'), headers: _auth)
        .timeout(const Duration(minutes: 2));

    _check401(response);
    if (response.statusCode != 200) {
      throw Exception('Download failed: ${response.statusCode}');
    }
    return response.bodyBytes;
  }

  Future<void> cleanupSession(String jobId) async {
    try {
      await http
          .delete(Uri.parse('$baseUrl/api/reports/session/$jobId'), headers: _auth)
          .timeout(const Duration(seconds: 5));
    } catch (_) {
      // Best-effort cleanup
    }
  }
}
