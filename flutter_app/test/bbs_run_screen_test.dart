import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:global_buildestate_app/screens/bbs/bbs_run_screen.dart';
import 'package:global_buildestate_app/services/bbs_api.dart';

Map<String, dynamic> _bar(
  int id,
  String mark,
  String member,
  double kg, {
  List<Map<String, dynamic>> flags = const [],
}) => {
  'id': id,
  'bar_mark': mark,
  'member_code': member,
  'floor_level': 'GF',
  'member_type': 'beam',
  'description': 'Top continuous',
  'shape_key': 'straight',
  'shape_code': '00',
  'params': {'A': 4410},
  'sketch_svg': null,
  'dia_mm': 12,
  'nos_per_member': 2,
  'members': 1,
  'nos': 2,
  'laps': 0,
  'cut_length_mm': 4410,
  'total_length_m': 8.82,
  'weight_kg': kg,
  'confidence': 1.0,
  'flags': flags,
  'trace': [],
  'overridden': false,
};

BbsRun _run({String status = 'draft', bool flagged = true}) => BbsRun({
  'id': 7,
  'title': 'GF beams',
  'status': status,
  'revision': 1,
  'engine_version': '1.0.0',
  'member_count': 2,
  'total_kg': 30.0,
  'approved_by': status == 'approved' ? 'Engineer E' : null,
  'approved_at': status == 'approved' ? '2026-11-28T10:00:00' : null,
  'totals': {
    'total_kg': 30.0,
    'by_dia': [
      {'dia_mm': 12, 'length_m': 26.46, 'weight_kg': 30.0},
    ],
  },
  'open_flags': flagged ? 1 : 0,
  'revisions': [],
  'bars': [
    _bar(1, 'B1-1', 'B1', 10.0),
    _bar(
      2,
      'B2-1',
      'B2',
      20.0,
      flags: [
        if (flagged) {'code': 'bars_fit', 'message': 'Bars may not fit in one layer', 'severity': 'review'},
      ],
    ),
  ],
});

final _catalog = BbsCatalog({
  'member_types': [],
  'shapes': [],
  'sheet_types': [],
  'reason_codes': [
    {'code': 'misread', 'label': 'Drawing was read wrongly'},
  ],
});

Future<void> _pump(WidgetTester tester, BbsRun run) async {
  tester.view.physicalSize = const Size(1600, 1200);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: BbsRunScreen(runId: run.id, catalog: _catalog, loader: (_) async => run),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('review grid groups bars by member with totals and puts flags first', (tester) async {
    await _pump(tester, _run());
    expect(find.text('GF B1'), findsOneWidget);
    expect(find.text('GF B2 total'), findsOneWidget);
    expect(find.text('20.00'), findsWidgets);
    expect(find.text('Resolve 1 flag(s) before approval'), findsOneWidget);
    expect(find.textContaining('Bars may not fit'), findsOneWidget);
    expect(find.text('Accept as drawn'), findsOneWidget);
    // a user without approval rights can't approve, and drafts can't be exported
    expect(find.text('Approve'), findsNothing);
    expect(find.text('Excel'), findsNothing);
  });

  testWidgets('approved run is locked: no edit buttons, export and new revision offered', (tester) async {
    await _pump(tester, _run(status: 'approved', flagged: false));
    expect(find.byTooltip('Edit'), findsNothing);
    expect(find.text('Excel'), findsOneWidget);
    expect(find.text('New revision'), findsOneWidget);
    expect(find.textContaining('Approved by Engineer E'), findsOneWidget);
  });
}
