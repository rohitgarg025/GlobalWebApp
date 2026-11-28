import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:global_buildestate_app/screens/bbs/bbs_result_panel.dart';
import 'package:global_buildestate_app/services/bbs_api.dart';

final _catalog = BbsCatalog({'member_types': [], 'roles': {}, 'shapes': [], 'sheet_types': [], 'reason_codes': {}});

Map<String, dynamic> _overview({int toCheck = 3, bool withItems = true}) => {
  'project_id': 1,
  'totals': {
    'weight_kg': 18640.5,
    'by_dia': {'8': 2100.0, '16': 9540.5, '25': 7000.0},
    'by_type': {'beam': 12640.5, 'slab': 6000.0},
    'members_ready': 42,
    'members_total': 54,
  },
  'to_check': toCheck,
  'issued': null,
  'drawings_busy': 0,
  'attention': withItems
      ? [
          {
            'id': 'a',
            'kind': 'estimate',
            'member_id': 5,
            'member_code': 'B701A',
            'text': 'B701A: clear span taken as 5770 mm',
            'detail': 'grid 3-4 6000 less 2 x 115',
            'action': {'kind': 'geometry', 'key': 'clear_span', 'value': 5770},
            'can_change': true,
          },
          {
            'id': 'b',
            'kind': 'conflict',
            'member_id': 6,
            'member_code': 'B705A',
            'text': 'B705A: drawings give different depth',
            'detail': '',
            'options': [
              {
                'label': '600 mm (GA.dwg)',
                'choice': {'kind': 'geometry', 'key': 'depth', 'value': 600},
              },
              {
                'label': '800 mm (Details.dwg)',
                'choice': {'kind': 'geometry', 'key': 'depth', 'value': 800},
              },
            ],
          },
          {
            'id': 'c',
            'kind': 'missing',
            'member_type': 'column',
            'member_codes': ['C26', 'C27'],
            'text': '2 columns not in the BBS yet: column size and bars',
            'detail': 'C26, C27',
            'where': 'Usually on the column schedule',
            'action': {'kind': 'upload'},
          },
        ]
      : [],
};

Future<void> _pump(WidgetTester tester, Map<String, dynamic> ov, {VoidCallback? onUpload}) async {
  tester.view.physicalSize = const Size(1400, 1600);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: Scaffold(
        body: SingleChildScrollView(
          child: BbsResultPanel(
            projectId: 1,
            catalog: _catalog,
            version: 0,
            hasDrawings: true,
            onUpload: onUpload ?? () {},
            onOpenRun: (_) {},
            loader: (_) async => ov,
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('shows the BBS totals, the download and a plain needs-attention list', (tester) async {
    var uploads = 0;
    await _pump(tester, _overview(), onUpload: () => uploads++);
    expect(find.text('Your BBS'), findsOneWidget);
    expect(find.text('18.6 t'), findsOneWidget);
    expect(find.text('42'), findsOneWidget);
    expect(find.text('Download BBS (Excel)'), findsOneWidget);
    expect(find.textContaining('16 mm'), findsOneWidget);
    expect(find.textContaining('Beams'), findsOneWidget);
    expect(find.text('Needs attention (3)'), findsOneWidget);
    // an estimate: confirm or change; a conflict: pick a drawing; missing: upload
    expect(find.text('B701A: clear span taken as 5770 mm'), findsOneWidget);
    expect(find.text('grid 3-4 6000 less 2 x 115'), findsOneWidget);
    expect(find.text('Looks right'), findsOneWidget);
    expect(find.text('Change'), findsOneWidget);
    expect(find.text('800 mm (Details.dwg)'), findsOneWidget);
    expect(find.textContaining('Usually on the column schedule'), findsOneWidget);
    await tester.tap(find.text('Upload drawing'));
    expect(uploads, 1);
    // a user without approval rights doesn't see the issue button
    expect(find.text('Approve and issue'), findsNothing);
  });

  testWidgets('nothing to check: no attention list', (tester) async {
    await _pump(tester, _overview(toCheck: 0, withItems: false));
    expect(find.textContaining('Needs attention'), findsNothing);
    expect(find.text('Download BBS (Excel)'), findsOneWidget);
  });
}
