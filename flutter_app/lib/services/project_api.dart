import 'dart:convert';
import 'package:http/http.dart' as http;
import 'api_service.dart' show ApiService;
import 'auth_service.dart';

class Project {
  final int id;
  final String name;
  final String? code;
  final String? location;
  final String? clientName;
  final String status;
  final String? createdAt;
  final String? createdBy;

  /// The signed-in user's role on this project: owner | admin | editor | viewer.
  final String? myRole;

  const Project({
    required this.id,
    required this.name,
    this.code,
    this.location,
    this.clientName,
    required this.status,
    this.createdAt,
    this.createdBy,
    this.myRole,
  });

  /// May add, change and remove data in this project.
  bool get canEdit => myRole == 'editor' || canManage;

  /// May manage this project's members and floors.
  bool get canManage => myRole == 'admin' || myRole == 'owner';

  factory Project.fromJson(Map<String, dynamic> j) => Project(
        id: j['id'] as int,
        name: j['name'] as String,
        code: j['code'] as String?,
        location: j['location'] as String?,
        clientName: j['client_name'] as String?,
        status: j['status'] as String? ?? 'active',
        createdAt: j['created_at'] as String?,
        createdBy: j['created_by'] as String?,
        myRole: j['my_role'] as String?,
      );
}

/// Project roles, lowest to highest.
const projectRoles = ['viewer', 'editor', 'admin', 'owner'];

const projectRoleHelp = {
  'viewer': 'Can view the project',
  'editor': 'Can add, edit and delete project data',
  'admin': 'Editor, plus manages floors and editors / viewers',
  'owner': 'Admin, plus manages admins and owners',
};

class ProjectMember {
  final int userId;
  final String email;
  final String? name;
  final String? picture;
  final String role;

  const ProjectMember({
    required this.userId,
    required this.email,
    this.name,
    this.picture,
    required this.role,
  });

  factory ProjectMember.fromJson(Map<String, dynamic> j) => ProjectMember(
        userId: j['user_id'] as int,
        email: j['email'] as String,
        name: j['name'] as String?,
        picture: j['picture'] as String?,
        role: j['role'] as String,
      );
}

/// The server's error message: `detail` is a string, or {code, message} for access errors.
String errorDetail(http.Response res, String fallback) {
  try {
    final err = jsonDecode(res.body);
    final detail = err is Map ? err['detail'] : null;
    if (detail is Map && detail['message'] != null) return detail['message'].toString();
    if (detail != null) return detail.toString();
  } catch (_) {}
  return fallback;
}

class ProjectApi {
  static String get _base => '${ApiService.baseUrl}/api';
  static Map<String, String> get _auth => AuthService.authHeaders;

  static void _check401(http.Response res) {
    if (res.statusCode == 401) AuthService.handleUnauthorized();
  }

  static Future<T> _get<T>(String path, T Function(dynamic) parse) async {
    final res = await http
        .get(Uri.parse('$_base$path'), headers: _auth)
        .timeout(const Duration(seconds: 15));
    _check401(res);
    if (res.statusCode != 200) throw Exception(errorDetail(res, 'GET $path failed (${res.statusCode})'));
    return parse(jsonDecode(res.body));
  }

  static Future<T> _post<T>(
    String path,
    Map<String, dynamic> body,
    T Function(dynamic) parse, {
    int successCode = 200,
  }) async {
    final res = await http
        .post(
          Uri.parse('$_base$path'),
          headers: {'Content-Type': 'application/json', ..._auth},
          body: jsonEncode(body),
        )
        .timeout(const Duration(seconds: 15));
    _check401(res);
    if (res.statusCode != successCode && res.statusCode != 200 && res.statusCode != 201) {
      throw Exception(errorDetail(res, 'Request failed (${res.statusCode})'));
    }
    return parse(jsonDecode(res.body));
  }

  static Future<T> _patch<T>(
    String path,
    Map<String, dynamic> body,
    T Function(dynamic) parse, {
    bool put = false,
  }) async {
    final uri = Uri.parse('$_base$path');
    final headers = {'Content-Type': 'application/json', ..._auth};
    final res = await (put
            ? http.put(uri, headers: headers, body: jsonEncode(body))
            : http.patch(uri, headers: headers, body: jsonEncode(body)))
        .timeout(const Duration(seconds: 15));
    _check401(res);
    if (res.statusCode != 200) {
      throw Exception(errorDetail(res, 'Request failed (${res.statusCode})'));
    }
    return parse(jsonDecode(res.body));
  }

  static Future<void> _delete(String path) async {
    final res = await http
        .delete(Uri.parse('$_base$path'), headers: _auth)
        .timeout(const Duration(seconds: 10));
    _check401(res);
    if (res.statusCode != 204 && res.statusCode != 200) {
      throw Exception(errorDetail(res, 'Delete failed (${res.statusCode})'));
    }
  }

  static Future<List<Project>> listProjects({bool includeArchived = false}) => _get(
        '/projects${includeArchived ? '?include_archived=true' : ''}',
        (j) => (j as List).map((e) => Project.fromJson(e as Map<String, dynamic>)).toList(),
      );

  static Future<Project> createProject({
    required String name,
    String? code,
    String? location,
    String? clientName,
  }) =>
      _post(
        '/projects',
        {
          'name': name,
          if (code != null && code.isNotEmpty) 'code': code,
          if (location != null && location.isNotEmpty) 'location': location,
          if (clientName != null && clientName.isNotEmpty) 'client_name': clientName,
        },
        (j) => Project.fromJson(j as Map<String, dynamic>),
        successCode: 201,
      );

  static Future<Project> updateProject(
    int id, {
    String? name,
    String? code,
    String? location,
    String? clientName,
    String? status,
  }) =>
      _patch(
        '/projects/$id',
        {
          if (name != null) 'name': name,
          if (code != null) 'code': code,
          if (location != null) 'location': location,
          if (clientName != null) 'client_name': clientName,
          if (status != null) 'status': status,
        },
        (j) => Project.fromJson(j as Map<String, dynamic>),
      );

  static Future<Project> archiveProject(int id) =>
      _post('/projects/$id/archive', {}, (j) => Project.fromJson(j as Map<String, dynamic>));

  static Future<void> deleteProject(int id) => _delete('/projects/$id');

  // ── Members ───────────────────────────────────────────────────────────────

  static Future<List<ProjectMember>> listMembers(int projectId) => _get(
        '/projects/$projectId/members',
        (j) => (j as List).map((e) => ProjectMember.fromJson(e as Map<String, dynamic>)).toList(),
      );

  /// Adds a user who has signed in at least once.
  static Future<ProjectMember> addMember(int projectId, String email, String role) => _post(
        '/projects/$projectId/members',
        {'email': email, 'role': role},
        (j) => ProjectMember.fromJson(j as Map<String, dynamic>),
        successCode: 201,
      );

  static Future<ProjectMember> updateMember(int projectId, int userId, String role) => _patch(
        '/projects/$projectId/members/$userId',
        {'role': role},
        (j) => ProjectMember.fromJson(j as Map<String, dynamic>),
        put: true,
      );

  static Future<void> removeMember(int projectId, int userId) =>
      _delete('/projects/$projectId/members/$userId');

  // ── Floors ────────────────────────────────────────────────────────────────

  static Future<List<ProjectFloor>> listFloors(int projectId) => _get(
        '/projects/$projectId/floors',
        (j) => (j as List)
            .map((e) => ProjectFloor.fromJson(e as Map<String, dynamic>))
            .toList(),
      );

  static Future<ProjectFloor> createFloor(int projectId, String name,
          {double? floorHeightM, double? builtUpAreaSqm}) =>
      _post(
        '/projects/$projectId/floors',
        {
          'name': name,
          'floor_height_m': ?floorHeightM,
          'built_up_area_sqm': ?builtUpAreaSqm,
        },
        (j) => ProjectFloor.fromJson(j as Map<String, dynamic>),
        successCode: 201,
      );

  /// Updates name, height and area together; a null height or area clears it.
  static Future<ProjectFloor> updateFloor(int floorId,
          {required String name, double? floorHeightM, double? builtUpAreaSqm}) =>
      _patch(
        '/projects/floors/$floorId',
        {
          'name': name,
          'floor_height_m': floorHeightM,
          'built_up_area_sqm': builtUpAreaSqm,
        },
        (j) => ProjectFloor.fromJson(j as Map<String, dynamic>),
      );

  static Future<void> deleteFloor(int floorId) => _delete('/projects/floors/$floorId');

  static Future<List<ProjectFloor>> reorderFloors(
          int projectId, List<int> floorIds) =>
      _patch(
        '/projects/$projectId/floors/reorder',
        {'floor_ids': floorIds},
        (j) => (j as List)
            .map((e) => ProjectFloor.fromJson(e as Map<String, dynamic>))
            .toList(),
        put: true,
      );
}

class ProjectFloor {
  final int id;
  final int projectId;
  final String name;
  final int displayOrder;

  /// Floor-to-floor height in metres.
  final double? floorHeightM;

  /// Built-up area in square metres.
  final double? builtUpAreaSqm;

  const ProjectFloor(
      {required this.id,
      required this.projectId,
      required this.name,
      required this.displayOrder,
      this.floorHeightM,
      this.builtUpAreaSqm});

  factory ProjectFloor.fromJson(Map<String, dynamic> j) => ProjectFloor(
        id: j['id'] as int,
        projectId: j['project_id'] as int,
        name: j['name'] as String,
        displayOrder: j['display_order'] as int? ?? 0,
        floorHeightM: (j['floor_height_m'] as num?)?.toDouble(),
        builtUpAreaSqm: (j['built_up_area_sqm'] as num?)?.toDouble(),
      );
}
