import 'package:flutter_test/flutter_test.dart';
import 'package:global_buildestate_app/screens/project_schedule/sheet/parsers.dart';
import 'package:global_buildestate_app/screens/project_schedule/sheet/sheet_controller.dart';
import 'package:global_buildestate_app/services/schedule_api.dart';

PmActivity act(
  int id,
  String code,
  String name, {
  String type = 'activity',
  int? parent,
  int days = 1,
  String start = '2026-01-01',
  String? finish,
  List<PmLink> preds = const [],
  int sort = 0,
  double? qty,
  bool hasProgress = false,
}) => PmActivity(
  id: id,
  code: code,
  name: name,
  rowType: type,
  parentId: parent,
  durationDays: days,
  startDate: start,
  finishDate: finish ?? start,
  predecessors: preds,
  sortOrder: sort,
  quantity: qty,
  hasProgress: hasProgress,
);

SheetController loaded(List<PmActivity> acts) {
  final c = SheetController(blankRows: 5);
  c.load(ScheduleData(activities: acts, state: const ScheduleState()));
  c.setFloors([(id: 7, name: 'Ground Floor'), (id: 8, name: 'First Floor')]);
  return c;
}

int col(SheetController c, Col k) => c.columns.indexWhere((s) => s.col == k);

void main() {
  group('parsers', () {
    test('dates people type and paste', () {
      final today = DateTime(2026, 6, 1);
      expect(parseDateText('05/03/2026'), DateTime(2026, 3, 5));
      expect(parseDateText('5-3-26'), DateTime(2026, 3, 5));
      expect(parseDateText('5 Mar', today: today), DateTime(2026, 3, 5));
      expect(parseDateText('Mar 5, 2027'), DateTime(2027, 3, 5));
      expect(parseDateText('Thu 05/03/26'), DateTime(2026, 3, 5));
      expect(parseDateText('2026-03-05'), DateTime(2026, 3, 5));
      expect(parseDateText('46086'), DateTime(2026, 3, 5));
      expect(parseDateText(''), isNull);
      expect(() => parseDateText('31/02/2026'), throwsA(isA<CellFormatException>()));
      expect(() => parseDateText('soon'), throwsA(isA<CellFormatException>()));
    });

    test('durations, numbers, percent', () {
      expect(parseDurationText('10'), 10);
      expect(parseDurationText('10 days'), 10);
      expect(parseDurationText('2w'), 14);
      expect(parseDurationText('0'), 0);
      expect(() => parseDurationText('ten'), throwsA(isA<CellFormatException>()));
      expect(parseNumberText('1,250.5'), 1250.5);
      expect(parsePercentText('40%'), 40);
      expect(parsePercentText('0.4'), 40);
      expect(() => parsePercentText('140'), throwsA(isA<CellFormatException>()));
    });

    test('predecessors in MS Project style', () {
      expect(parsePredecessorText('5, A003SS+2; a7ff-1 day'), const [
        PredSpec('5'),
        PredSpec('A003', 'SS', 2),
        PredSpec('A7', 'FF', -1),
      ]);
      expect(parsePredecessorText('3fs+1w'), const [PredSpec('3', 'FS', 7)]);
      expect(() => parsePredecessorText('after slab'), throwsA(isA<CellFormatException>()));
      expect(formatLink('A003', 'FS', 0), 'A003');
      expect(formatLink('A003', 'FS', 2), 'A003FS+2');
      expect(formatLink('A003', 'SS', -1), 'A003SS-1');
    });

    test('row type is typable', () {
      expect(parseRowTypeText('g'), 'group');
      expect(parseRowTypeText('Summary'), 'group');
      expect(parseRowTypeText('a'), 'activity');
      expect(parseRowTypeText('Task'), 'activity');
      expect(() => parseRowTypeText('x'), throwsA(isA<CellFormatException>()));
    });

    test('Excel clipboard text', () {
      expect(parseTsv('a\tb\r\nc\td\r\n'), [
        ['a', 'b'],
        ['c', 'd'],
      ]);
      expect(parseTsv('"x\ty"\t"say ""hi"""\n'), [
        ['x\ty', 'say "hi"'],
      ]);
      expect(
        parseTsv(
          toTsv([
            ['a"b', 'c\nd'],
          ]),
        ),
        [
          ['a"b', 'c\nd'],
        ],
      );
    });
  });

  group('sheet controller', () {
    test('loads the tree in outline order', () {
      final c = loaded([
        act(3, 'A002', 'Plaster', parent: 1, sort: 1),
        act(1, 'G001', 'Finishes', type: 'group', sort: 0),
        act(2, 'A001', 'Brickwork', parent: 1, sort: 0),
        act(
          4,
          'A003',
          'Paint',
          preds: const [PmLink(id: 3, code: 'A002', type: 'SS', lag: 2)],
          sort: 2,
        ),
      ]);
      expect(c.rows.map((r) => r.name), ['Finishes', 'Brickwork', 'Plaster', 'Paint']);
      expect(c.rows.map((r) => r.depth), [0, 1, 1, 0]);
      expect(c.predText(c.rows[3]), 'A002SS+2');
      expect(c.hasPlanChanges, isFalse);
    });

    test('typing in the blank area adds rows and they are saved with temp refs', () {
      final c = loaded([act(1, 'A001', 'Excavation', days: 5)]);
      c.select(CellPos(1, col(c, Col.name)));
      expect(c.beginEdit(initial: 'P'), isNull);
      expect(c.commitEdit('PCC'), isNull);
      c.select(CellPos(1, col(c, Col.preds)));
      c.beginEdit(initial: '1');
      expect(c.commitEdit('1'), isNull); // row number 1 = Excavation
      expect(c.predText(c.rows[1]), 'A001');
      final p = c.buildPlanPayload();
      expect(p.upserts, hasLength(1));
      expect(p.upserts.single['ref'], startsWith('t'));
      expect(p.upserts.single['predecessors'], [
        {'ref': '1', 'type': 'FS', 'lag': 0},
      ]);
      expect(p.order, ['1', p.upserts.single['ref']]);
    });

    test('paste from Excel fills rows and reports bad cells', () {
      final c = loaded([]);
      c.select(CellPos(0, col(c, Col.name)));
      final res = c.paste('Excavation\t10\t01/04/2026\nPCC\t4\tnot a date\nFooting\t2w\t\n');
      expect(res.changed, 7);
      expect(res.skipped, 1);
      expect(res.firstError, contains('Row 2'));
      expect(c.rows.map((r) => r.name), ['Excavation', 'PCC', 'Footing']);
      expect(c.rows[0].finish, DateTime(2026, 4, 10));
      expect(c.rows[2].days, 14);
    });

    test('one copied value pasted over a range fills it', () {
      final c = loaded([act(1, 'A001', 'A'), act(2, 'A002', 'B', sort: 1), act(3, 'A003', 'C', sort: 2)]);
      c.select(CellPos(0, col(c, Col.unit)));
      c.select(CellPos(2, col(c, Col.unit)), extend: true);
      c.paste('cum');
      expect(c.rows.map((r) => r.unit), ['CUM', 'CUM', 'CUM']);
      expect(c.copySelection(), 'CUM\nCUM\nCUM');
    });

    test('undo and redo', () {
      final c = loaded([act(1, 'A001', 'Excavation')]);
      c.select(CellPos(0, col(c, Col.name)));
      c.beginEdit();
      c.commitEdit('Bulk excavation');
      expect(c.hasPlanChanges, isTrue);
      c.undo();
      expect(c.rows.single.name, 'Excavation');
      expect(c.hasPlanChanges, isFalse);
      c.redo();
      expect(c.rows.single.name, 'Bulk excavation');
    });

    test('fill down copies the row above', () {
      final c = loaded([act(1, 'A001', 'A', days: 4), act(2, 'A002', 'B', sort: 1)]);
      c.select(CellPos(1, col(c, Col.days)));
      c.fillDown();
      expect(c.rows[1].days, 4);
    });

    test('indent makes the row above a group; outdent moves out below the group', () {
      final c = loaded([
        act(1, 'A001', 'Block A', sort: 0),
        act(2, 'A002', 'Columns', sort: 1),
        act(3, 'A003', 'Slab', sort: 2),
      ]);
      c.select(CellPos(1, 2));
      c.select(CellPos(2, 2), extend: true);
      expect(c.indent(), isNull);
      expect(c.rows[0].isGroup, isTrue);
      expect(c.rows.map((r) => r.depth), [0, 1, 1]);
      final p = c.buildPlanPayload();
      expect(p.upserts.firstWhere((u) => u['name'] == 'Block A')['row_type'], 'group');
      expect(p.upserts.firstWhere((u) => u['name'] == 'Slab')['parent_ref'], '1');

      c.select(CellPos(1, 2)); // Columns
      expect(c.outdent(), isNull);
      expect(c.rows.map((r) => r.name), ['Block A', 'Slab', 'Columns']);
      expect(c.rows.map((r) => r.depth), [0, 1, 0]);
    });

    test('a row with progress cannot become a group', () {
      final c = loaded([act(1, 'A001', 'A', hasProgress: true), act(2, 'A002', 'B', sort: 1)]);
      c.select(CellPos(1, 2));
      expect(c.indent(), contains('Progress'));
      expect(c.rows[0].isGroup, isFalse);
    });

    test('delete rows takes a group with its contents and drops links to them', () {
      final c = loaded([
        act(1, 'G001', 'G', type: 'group'),
        act(2, 'A001', 'A', parent: 1),
        act(3, 'A002', 'B', preds: const [PmLink(id: 2)], sort: 1),
      ]);
      c.select(CellPos(0, 2));
      expect(c.deleteCount, 2);
      c.deleteRows();
      expect(c.rows.map((r) => r.name), ['B']);
      expect(c.rows.single.preds, isEmpty);
      final p = c.buildPlanPayload();
      expect(p.deletes.toSet(), {1, 2});
    });

    test('move rows within their group', () {
      final c = loaded([act(1, 'A001', 'A'), act(2, 'A002', 'B', sort: 1), act(3, 'A003', 'C', sort: 2)]);
      c.select(CellPos(2, 2));
      c.moveRows(-1);
      expect(c.rows.map((r) => r.name), ['A', 'C', 'B']);
      expect(c.focus.row, 1);
      expect(c.buildPlanPayload().order, ['1', '3', '2']);
      expect(c.hasPlanChanges, isTrue);
    });

    test('collapsed groups hide their rows', () {
      final c = loaded([
        act(1, 'G001', 'G', type: 'group'),
        act(2, 'A001', 'A', parent: 1),
        act(3, 'A002', 'B', sort: 1),
      ]);
      c.toggleCollapse(c.rows[0]);
      expect(c.visible.map((r) => r.name), ['G', 'B']);
      expect(c.rowNumber(c.visible[1]), 3);
    });

    test('predecessors: unknown, groups and loops are refused', () {
      final c = loaded([
        act(1, 'G001', 'G', type: 'group'),
        act(2, 'A001', 'A', parent: 1),
        act(3, 'A002', 'B', parent: 1, preds: const [PmLink(id: 2)], sort: 1),
      ]);
      c.select(CellPos(1, col(c, Col.preds)));
      c.beginEdit();
      expect(c.commitEdit('A009'), contains('No activity'));
      c.beginEdit();
      expect(c.commitEdit('G001'), contains('group'));
      c.beginEdit();
      expect(c.commitEdit('A002'), contains('loop'));
    });

    test('typable floor matches names; unknown floors block the save', () {
      final c = loaded([act(1, 'A001', 'A')]);
      c.select(CellPos(0, col(c, Col.floor)));
      c.beginEdit();
      c.commitEdit('first');
      expect(c.rows.single.floorId, 8);
      c.beginEdit();
      c.commitEdit('Terrace');
      expect(c.rowProblems(c.rows.single)[Col.floor], contains('Terrace'));
      expect(c.buildPlanPayload().upserts, isEmpty);
      expect(c.suggestions(Col.floor, 'fl'), ['Ground Floor', 'First Floor']);
    });

    test('baselined plan is locked but progress can be entered', () {
      final c = SheetController(blankRows: 2);
      c.load(
        ScheduleData(
          activities: [act(1, 'A001', 'A', qty: 200, start: '2026-01-01', days: 10)],
          state: const ScheduleState(baselined: true, locked: true),
        ),
      );
      c.select(CellPos(0, col(c, Col.name)));
      expect(c.beginEdit(), contains('baselined'));
      c.setMode(SheetMode.progress);
      c.asOf = DateTime(2026, 1, 5);
      c.select(CellPos(0, col(c, Col.qtyDone)));
      expect(c.beginEdit(), isNull);
      expect(c.commitEdit('50'), isNull);
      expect(c.rows.single.pct, 25);
      expect(c.rows.single.actStart, DateTime(2026, 1, 1));
      final p = c.buildProgressPayload();
      expect(p.entries.single['qty_done'], 50);
      expect(p.entries.single['actual_start'], '2026-01-01');
    });

    test('merge maps new rows to their ids and keeps edits made during the save', () {
      final c = loaded([act(1, 'A001', 'A')]);
      c.select(CellPos(1, col(c, Col.name)));
      c.beginEdit(initial: 'B');
      c.commitEdit('B');
      final payload = c.buildPlanPayload();
      final temp = payload.upserts.single['ref'] as String;
      // The user keeps typing while the save is on its way.
      c.select(CellPos(0, col(c, Col.name)));
      c.beginEdit();
      c.commitEdit('A renamed');
      c.merge(
        ScheduleData(
          activities: [
            act(1, 'A001', 'A'),
            act(9, 'A002', 'B', sort: 1, start: '2026-02-01'),
          ],
          state: const ScheduleState(),
          idMap: {temp: 9},
        ),
        sentSigs: payload.sentSigs,
        sentOrder: payload.order,
      );
      expect(c.rows[1].id, 9);
      expect(c.rows[1].code, 'A002');
      expect(c.rows[1].start, DateTime(2026, 2, 1));
      expect(c.rows[0].name, 'A renamed');
      final next = c.buildPlanPayload();
      expect(next.upserts.map((u) => u['name']), ['A renamed']);
    });
  });
}
