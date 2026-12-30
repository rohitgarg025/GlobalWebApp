import 'package:flutter_test/flutter_test.dart';
import 'package:global_buildestate_app/services/sub_project_api.dart';

void main() {
  final block = SubProject.fromJson({
    'id': 3, 'project_id': 1, 'project_name': 'Campus', 'name': 'Mess Block',
    'code': 'MB1', 'status': 'archived', 'is_whole_project': false,
  });

  test('sub-project search looks at name, code and project', () {
    for (final q in ['', 'mess', 'mb1', 'campus mess']) {
      expect(subProjectMatches(block, q), isTrue, reason: q);
    }
    expect(subProjectMatches(block, 'campus hostel'), isFalse);
    expect(block.isArchived, isTrue);
  });

  test('an import with nothing to add, update or archive has no changes', () {
    SubProjectImport plan(Map<String, int> counts) =>
        SubProjectImport.fromJson({'counts': counts, 'new_projects': 0, 'projects': []});
    expect(plan({'unchanged': 4, 'skip': 1}).hasChanges, isFalse);
    expect(plan({'unchanged': 4, 'archive': 1}).hasChanges, isTrue);
  });
}
