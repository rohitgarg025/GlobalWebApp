import 'package:flutter_test/flutter_test.dart';
import 'package:global_buildestate_app/services/auth_service.dart';
import 'package:global_buildestate_app/services/project_api.dart';

void main() {
  test('login user carries their projects and roles', () {
    final u = AuthUser.fromJson({
      'id': 7,
      'email': 'site@example.com',
      'role': 'guest',
      'modules': ['hindrance_register'],
      'projects': [
        {'id': 1, 'name': 'Tower A', 'role': 'admin'},
        {'id': 2, 'name': 'Mall B', 'role': 'viewer'},
      ],
    });
    expect(u.projects.map((p) => '${p.id}:${p.role}'), ['1:admin', '2:viewer']);
  });

  test('a user from an older server (no projects field) has none', () {
    final u = AuthUser.fromJson({'id': 1, 'email': 'a@example.com', 'role': 'guest', 'modules': []});
    expect(u.projects, isEmpty);
  });

  test('project role decides what the UI offers', () {
    Project p(String? role) => Project.fromJson({'id': 1, 'name': 'P', 'status': 'active', 'my_role': role});
    expect([p('viewer').canEdit, p('viewer').canManage], [false, false]);
    expect([p('editor').canEdit, p('editor').canManage], [true, false]);
    expect([p('admin').canEdit, p('admin').canManage], [true, true]);
    expect([p('owner').canEdit, p('owner').canManage], [true, true]);
    expect(p(null).canEdit, false);
  });
}
