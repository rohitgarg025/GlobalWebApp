import 'dart:convert';

import 'package:file_picker/file_picker.dart';
import 'package:http/http.dart' as http;

import 'api_service.dart' show ApiService;
import 'auth_service.dart';
import 'project_api.dart' show errorDetail;

/// A block, building or phase of a project.
class SubProject {
  final int id;
  final int projectId;
  final String projectName;
  final String name;

  /// The ERP's sub-project code.
  final String? code;
  final String status;

  /// Carries the project's own name: the project has a single building, or no block distinction.
  final bool isWholeProject;

  const SubProject({
    required this.id,
    required this.projectId,
    required this.projectName,
    required this.name,
    this.code,
    required this.status,
    this.isWholeProject = false,
  });

  bool get isArchived => status == 'archived';

  factory SubProject.fromJson(Map<String, dynamic> j) => SubProject(
        id: j['id'] as int,
        projectId: j['project_id'] as int,
        projectName: j['project_name'] as String,
        name: j['name'] as String,
        code: j['code'] as String?,
        status: j['status'] as String? ?? 'active',
        isWholeProject: j['is_whole_project'] as bool? ?? false,
      );
}

/// True when every word of [query] appears in the sub-project's name, code or project.
bool subProjectMatches(SubProject s, String query) {
  final hay = '${s.name} ${s.code ?? ''} ${s.projectName}'.toLowerCase();
  return query.toLowerCase().split(RegExp(r'\s+')).every(hay.contains);
}

class SubProjectImportRow {
  final String name;
  final String? code;

  /// create | update | archive | unchanged | skip | conflict
  final String action;
  final String? note;

  const SubProjectImportRow({required this.name, this.code, required this.action, this.note});

  factory SubProjectImportRow.fromJson(Map<String, dynamic> j) => SubProjectImportRow(
        name: j['name'] as String,
        code: j['code'] as String?,
        action: j['action'] as String,
        note: j['note'] as String?,
      );
}

class SubProjectImportProject {
  /// The project's name in the ERP file.
  final String name;

  /// The app project it goes to; null when it is to be created or left out.
  final String? projectName;

  /// name | code | user; null when the app has no such project.
  final String? matchedBy;

  /// new | skip, when it goes to no app project.
  final String? choice;
  final List<SubProjectImportRow> rows;

  const SubProjectImportProject(
      {required this.name, this.projectName, this.matchedBy, this.choice, required this.rows});

  factory SubProjectImportProject.fromJson(Map<String, dynamic> j) => SubProjectImportProject(
        name: j['name'] as String,
        projectName: j['project_name'] as String?,
        matchedBy: j['matched_by'] as String?,
        choice: j['choice'] as String?,
        rows: (j['rows'] as List)
            .map((e) => SubProjectImportRow.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

class SubProjectImport {
  final Map<String, int> counts;
  final int newProjects;
  final List<SubProjectImportProject> projects;

  const SubProjectImport({required this.counts, required this.newProjects, required this.projects});

  int count(String action) => counts[action] ?? 0;
  bool get hasChanges => count('create') + count('update') + count('archive') > 0;

  factory SubProjectImport.fromJson(Map<String, dynamic> j) => SubProjectImport(
        counts: Map<String, int>.from(j['counts'] as Map),
        newProjects: j['new_projects'] as int,
        projects: (j['projects'] as List)
            .map((e) => SubProjectImportProject.fromJson(e as Map<String, dynamic>))
            .toList(),
      );
}

class SubProjectApi {
  static String get _base => '${ApiService.baseUrl}/api';
  static Map<String, String> get _json => {'Content-Type': 'application/json', ...AuthService.authHeaders};

  static dynamic _read(http.Response res, String failure) {
    if (res.statusCode == 401) AuthService.handleUnauthorized();
    if (res.statusCode < 200 || res.statusCode > 299) {
      throw Exception(errorDetail(res, '$failure (${res.statusCode})'));
    }
    return res.body.isEmpty ? null : jsonDecode(res.body);
  }

  static const _timeout = Duration(seconds: 15);

  /// Sub-projects of every project the user may open.
  static Future<List<SubProject>> list({bool includeArchived = false}) async {
    final res = await http
        .get(Uri.parse('$_base/sub-projects?include_archived=$includeArchived'),
            headers: AuthService.authHeaders)
        .timeout(_timeout);
    return (_read(res, 'Could not load sub-projects') as List)
        .map((e) => SubProject.fromJson(e as Map<String, dynamic>))
        .toList();
  }

  static Future<void> create(int projectId, String name, String? code) async {
    final res = await http
        .post(Uri.parse('$_base/projects/$projectId/sub-projects'),
            headers: _json, body: jsonEncode({'name': name, 'code': code}))
        .timeout(_timeout);
    _read(res, 'Could not add the sub-project');
  }

  /// Changes only the fields given: name, code (null clears it), status.
  static Future<void> update(int id, Map<String, dynamic> changes) async {
    final res = await http
        .patch(Uri.parse('$_base/sub-projects/$id'), headers: _json, body: jsonEncode(changes))
        .timeout(_timeout);
    _read(res, 'Could not save the sub-project');
  }

  static Future<void> delete(int id) async {
    final res = await http
        .delete(Uri.parse('$_base/sub-projects/$id'), headers: AuthService.authHeaders)
        .timeout(_timeout);
    _read(res, 'Could not delete the sub-project');
  }

  /// Reads the ERP's Sub Project Master. [mapping] says what to do with a project of the file:
  /// an app project's id, 'new' or 'skip'. Nothing is saved unless [commit].
  static Future<SubProjectImport> import(PlatformFile file, Map<String, Object> mapping,
      {bool commit = false}) async {
    final bytes = file.bytes;
    if (bytes == null) throw Exception('Could not read ${file.name}');
    final req = http.MultipartRequest(
        'POST', Uri.parse('$_base/sub-projects/import/${commit ? 'commit' : 'preview'}'))
      ..headers.addAll(AuthService.authHeaders)
      ..fields['mapping'] = jsonEncode(mapping)
      ..files.add(http.MultipartFile.fromBytes('file', bytes, filename: file.name));
    final res = await http.Response.fromStream(await req.send().timeout(const Duration(minutes: 1)));
    return SubProjectImport.fromJson(_read(res, 'Import failed') as Map<String, dynamic>);
  }
}
