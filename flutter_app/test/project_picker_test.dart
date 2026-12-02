import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:global_buildestate_app/services/project_api.dart' show Project;
import 'package:global_buildestate_app/widgets/project_picker.dart';

const _projects = [
  Project(id: 1, name: 'Nagpur Metro Depot', code: 'NMD-01', location: 'Nagpur', status: 'active'),
  Project(id: 2, name: 'JWC Commercial', code: 'JWC', location: 'Pune', clientName: 'Jain Wire', status: 'active'),
  Project(id: 3, name: 'Tower A', code: 'TWA', location: 'Mumbai', status: 'active'),
];

void main() {
  test('matches name, code, location and client, ignoring case; every word must match', () {
    List<int> ids(String q) => filterProjects(_projects, q).map((p) => p.id).toList();
    expect(ids(''), [1, 2, 3]);
    expect(ids('nag'), [1]);
    expect(ids('jwc'), [2]);
    expect(ids('MUMBAI'), [3]);
    expect(ids('jain'), [2]);
    expect(ids('metro depot'), [1]);
    expect(ids('metro pune'), isEmpty);
  });

  testWidgets('typing filters the list and Enter picks the first match', (tester) async {
    Project? picked;
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: ProjectPicker(projects: _projects, selected: null, onChanged: (p) => picked = p),
      ),
    ));
    await tester.tap(find.text('Select project'));
    await tester.pumpAndSettle();
    expect(find.text('Tower A'), findsOneWidget);

    await tester.enterText(find.byKey(const ValueKey('project-search')), 'pune');
    await tester.pump();
    expect(find.text('JWC Commercial'), findsOneWidget);
    expect(find.text('Tower A'), findsNothing);

    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(picked?.id, 2);
  });

  testWidgets('arrow keys move the highlight; no match shows a message', (tester) async {
    Project? picked;
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: ProjectPicker(projects: _projects, selected: null, onChanged: (p) => picked = p),
      ),
    ));
    await tester.tap(find.text('Select project'));
    await tester.pumpAndSettle();

    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await tester.testTextInput.receiveAction(TextInputAction.done);
    await tester.pumpAndSettle();
    expect(picked?.id, 3);

    await tester.tap(find.text('Select project'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byKey(const ValueKey('project-search')), 'zzz');
    await tester.pump();
    expect(find.text('No projects match “zzz”'), findsOneWidget);
  });

  testWidgets('with no projects the picker says so and does not open', (tester) async {
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(body: ProjectPicker(projects: const [], selected: null, onChanged: (_) {})),
    ));
    expect(find.text('No projects'), findsOneWidget);
    await tester.tap(find.text('No projects'));
    await tester.pumpAndSettle();
    expect(find.byType(ProjectSearchDialog), findsNothing);
  });
}
