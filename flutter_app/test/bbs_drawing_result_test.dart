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
  'filename': 'PTSG-4-2.dwg',
  'specs': [
    {'item': 'Concrete grade', 'value': 'M35', 'source': 'drawing', 'basis': "this drawing's general notes"},
    {'item': 'Clear cover, beams', 'value': '25 mm', 'source': 'default', 'basis': 'IS 456 Table 16'},
    {'item': 'Unit weight', 'value': 'd² / 162 kg per m', 'source': 'standard', 'basis': 'IS 1786'},
  ],
  'members': [
    {
      'id': 5,
      'member_code': 'B701A',
      'member_type': 'beam',
      'status': 'ready',
      'weight_kg': 412.5,
      'bars': 7,
      'count': 1,
    },
    {'id': 9, 'member_code': 'C26', 'member_type': 'column', 'status': 'partial', 'weight_kg': null, 'bars': 0},
  ],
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
          child: BbsDrawingResult(
            drawingId: 3,
            projectId: 1,
            catalog: _catalog,
            version: 0,
            onUpload: onUpload ?? () {},
            loader: (_) async => ov,
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets("a drawing's BBS: totals, specs with their source, assumptions, missing, members", (tester) async {
    var uploads = 0;
    await _pump(tester, _overview(), onUpload: () => uploads++);
    expect(find.text('18.6 t'), findsOneWidget);
    expect(find.text('Download BBS (Excel)'), findsOneWidget);
    expect(find.textContaining('16 mm'), findsOneWidget);
    // specs: read from the drawing vs assumed; standard practice folded away
    expect(find.textContaining('read from the drawing'), findsOneWidget);
    expect(find.textContaining('assumed'), findsWidgets);
    expect(find.textContaining('d² / 162'), findsNothing);
    // assumptions made: confirm or change; drawings disagree: pick one
    expect(find.text('Assumptions made (2)'), findsOneWidget);
    expect(find.text('B701A: clear span taken as 5770 mm'), findsOneWidget);
    expect(find.text('Looks right'), findsOneWidget);
    expect(find.text('Change'), findsOneWidget);
    expect(find.text('800 mm (Details.dwg)'), findsOneWidget);
    // details missing: upload the drawing that has them
    expect(find.text('Details missing'), findsOneWidget);
    expect(find.textContaining('Usually on the column schedule'), findsOneWidget);
    await tester.tap(find.text('Upload drawing'));
    expect(uploads, 1);
    // members found
    expect(find.text('Members (2)'), findsOneWidget);
    expect(find.textContaining('412.5 kg'), findsOneWidget);
    // a user without approval rights doesn't see the issue button
    expect(find.text('Approve and issue'), findsNothing);
  });

  testWidgets('nothing assumed or missing: no lists', (tester) async {
    await _pump(tester, _overview(toCheck: 0, withItems: false));
    expect(find.textContaining('Assumptions made'), findsNothing);
    expect(find.text('Details missing'), findsNothing);
    expect(find.text('Download BBS (Excel)'), findsOneWidget);
  });
}
