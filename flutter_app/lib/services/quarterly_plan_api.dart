import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

import 'api_service.dart' show ApiService;
import 'auth_service.dart';

/// Quarters follow the Indian financial year (Apr–Mar). A financial year is named by the year
/// it starts in: fyYear 2026 is FY 2026-27, whose Q3 is Oct–Dec 2026.
String fyLabel(int fyYear) => 'FY $fyYear-${((fyYear + 1) % 100).toString().padLeft(2, '0')}';

const Map<int, String> kQuarterMonths = {
  1: 'Apr–Jun',
  2: 'Jul–Sep',
  3: 'Oct–Dec',
  4: 'Jan–Mar',
};

class QpItem {
  final String key;
  final String label;
  final String unit;
  final bool derived;

  const QpItem({required this.key, required this.label, required this.unit, this.derived = false});

  factory QpItem.fromJson(Map<String, dynamic> j) => QpItem(
        key: j['key'] as String,
        label: j['label'] as String,
        unit: j['unit'] as String? ?? '',
        derived: j['derived'] as bool? ?? false,
      );
}

class QpProjectOption {
  final int id;
  final String name;
  final String? code;

  const QpProjectOption({required this.id, required this.name, this.code});

  factory QpProjectOption.fromJson(Map<String, dynamic> j) =>
      QpProjectOption(id: j['id'] as int, name: j['name'] as String, code: j['code'] as String?);
}

class QpFyOption {
  final int fyYear;
  final String label;
  final bool disabled;

  const QpFyOption({required this.fyYear, required this.label, required this.disabled});

  factory QpFyOption.fromJson(Map<String, dynamic> j) => QpFyOption(
        fyYear: j['fy_year'] as int,
        label: j['label'] as String,
        disabled: j['disabled'] as bool? ?? false,
      );
}

class QpFilters {
  final List<QpProjectOption> projects;
  final List<QpFyOption> fyOptions;
  final int defaultFy;
  final int defaultQuarter;
  final bool hasData;

  const QpFilters({
    required this.projects,
    required this.fyOptions,
    required this.defaultFy,
    required this.defaultQuarter,
    required this.hasData,
  });

  factory QpFilters.fromJson(Map<String, dynamic> j) {
    final def = j['default'] as Map<String, dynamic>;
    return QpFilters(
      projects: (j['projects'] as List).map((e) => QpProjectOption.fromJson(e as Map<String, dynamic>)).toList(),
      fyOptions: (j['fy_options'] as List).map((e) => QpFyOption.fromJson(e as Map<String, dynamic>)).toList(),
      defaultFy: def['fy_year'] as int,
      defaultQuarter: def['quarter'] as int,
      hasData: j['latest'] != null,
    );
  }
}

Map<String, double> _numMap(dynamic j) =>
    (j as Map<String, dynamic>? ?? {}).map((k, v) => MapEntry(k, (v as num).toDouble()));

/// Plan and achieved quantities by item key: over all months, and over closed (ended)
/// months only — achievement is measured on closed months so a running month doesn't count.
class QpTotals {
  final Map<String, double> plan;
  final Map<String, double> achieved;
  final Map<String, double> duePlan;
  final Map<String, double> dueAchieved;

  const QpTotals({
    required this.plan,
    required this.achieved,
    required this.duePlan,
    required this.dueAchieved,
  });

  factory QpTotals.fromJson(Map<String, dynamic> j) => QpTotals(
        plan: _numMap(j['plan']),
        achieved: _numMap(j['achieved']),
        duePlan: _numMap(j['due_plan']),
        dueAchieved: _numMap(j['due_achieved']),
      );

  /// Achieved as a fraction of plan over closed months, or null when nothing was due.
  double? ratio(String key) {
    final p = duePlan[key];
    if (p == null || p == 0) return null;
    return (dueAchieved[key] ?? 0) / p;
  }
}

class QpMonth {
  final String month; // YYYY-MM
  final String label; // Oct-26
  final Map<String, double> plan;
  final Map<String, double> achieved;
  final String? planRemarks;
  final String? achieveRemarks;

  const QpMonth({
    required this.month,
    required this.label,
    required this.plan,
    required this.achieved,
    this.planRemarks,
    this.achieveRemarks,
  });

  factory QpMonth.fromJson(Map<String, dynamic> j) => QpMonth(
        month: j['month'] as String,
        label: j['label'] as String,
        plan: _numMap(j['plan']),
        achieved: _numMap(j['achieved']),
        planRemarks: j['plan_remarks'] as String?,
        achieveRemarks: j['achieve_remarks'] as String?,
      );
}

class QpPlanSummary {
  final int fyYear;
  final int quarter;
  final String label;
  final List<QpMonth> months;
  final QpTotals totals;

  const QpPlanSummary({
    required this.fyYear,
    required this.quarter,
    required this.label,
    required this.months,
    required this.totals,
  });

  factory QpPlanSummary.fromJson(Map<String, dynamic> j) => QpPlanSummary(
        fyYear: j['fy_year'] as int,
        quarter: j['quarter'] as int,
        label: j['label'] as String,
        months: (j['months'] as List).map((e) => QpMonth.fromJson(e as Map<String, dynamic>)).toList(),
        totals: QpTotals.fromJson(j['totals'] as Map<String, dynamic>),
      );
}

class QpProjectSummary {
  final int projectId;
  final String name;
  final List<QpPlanSummary> plans;
  final QpTotals totals;

  const QpProjectSummary({
    required this.projectId,
    required this.name,
    required this.plans,
    required this.totals,
  });

  factory QpProjectSummary.fromJson(Map<String, dynamic> j) => QpProjectSummary(
        projectId: j['project_id'] as int,
        name: j['name'] as String,
        plans: (j['plans'] as List).map((e) => QpPlanSummary.fromJson(e as Map<String, dynamic>)).toList(),
        totals: QpTotals.fromJson(j['totals'] as Map<String, dynamic>),
      );
}

class QpSummary {
  final List<QpItem> items;
  final List<int> quarters;
  final List<int> fyYears;
  final List<String> periodLabels;
  final List<QpProjectSummary> projects;
  final QpTotals totals;
  final List<String> missingProjects;
  final String currentMonth; // YYYY-MM, still running

  const QpSummary({
    required this.items,
    required this.quarters,
    required this.fyYears,
    required this.periodLabels,
    required this.projects,
    required this.totals,
    required this.missingProjects,
    required this.currentMonth,
  });

  factory QpSummary.fromJson(Map<String, dynamic> j) {
    final sel = j['selection'] as Map<String, dynamic>;
    return QpSummary(
      items: (j['items'] as List).map((e) => QpItem.fromJson(e as Map<String, dynamic>)).toList(),
      quarters: (sel['quarters'] as List).cast<int>(),
      fyYears: (sel['fy_years'] as List).cast<int>(),
      periodLabels: (sel['periods'] as List).map((e) => (e as Map)['label'] as String).toList(),
      projects: (j['projects'] as List).map((e) => QpProjectSummary.fromJson(e as Map<String, dynamic>)).toList(),
      totals: QpTotals.fromJson(j['totals'] as Map<String, dynamic>),
      missingProjects: (j['missing_projects'] as List).map((e) => (e as Map)['name'] as String).toList(),
      currentMonth: j['current_month'] as String? ?? '',
    );
  }
}

class QuarterlyPlanApi {
  static String get _base => '${ApiService.baseUrl}/api/quarterly-plan';
  static Map<String, String> get _auth => AuthService.authHeaders;

  static Never _fail(http.Response res, String what) {
    if (res.statusCode == 401) AuthService.handleUnauthorized();
    String detail = '$what (${res.statusCode})';
    try {
      final err = jsonDecode(res.body);
      if (err is Map && err['detail'] != null) detail = err['detail'].toString();
    } catch (_) {}
    throw Exception(detail);
  }

  static Uri _uri(String path, {List<int>? projectIds, List<int>? quarters, List<int>? fyYears}) {
    final qp = <String, dynamic>{
      if (projectIds != null && projectIds.isNotEmpty) 'project_ids': projectIds.map((e) => '$e').toList(),
      if (quarters != null && quarters.isNotEmpty) 'quarters': quarters.map((e) => '$e').toList(),
      if (fyYears != null && fyYears.isNotEmpty) 'fy_years': fyYears.map((e) => '$e').toList(),
    };
    return Uri.parse('$_base$path').replace(queryParameters: qp.isEmpty ? null : qp);
  }

  static Future<QpFilters> filters() async {
    final res = await http.get(_uri('/filters'), headers: _auth).timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) _fail(res, 'Could not load filters');
    return QpFilters.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  /// An empty [projectIds] means all of the user's projects.
  static Future<QpSummary> summary({List<int>? projectIds, List<int>? quarters, List<int>? fyYears}) async {
    final res = await http
        .get(_uri('/summary', projectIds: projectIds, quarters: quarters, fyYears: fyYears), headers: _auth)
        .timeout(const Duration(seconds: 30));
    if (res.statusCode != 200) _fail(res, 'Could not load summary');
    return QpSummary.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  static Future<(Uint8List, String)> exportSummary(
      {List<int>? projectIds, List<int>? quarters, List<int>? fyYears}) async {
    final res = await http
        .get(_uri('/summary/export', projectIds: projectIds, quarters: quarters, fyYears: fyYears), headers: _auth)
        .timeout(const Duration(minutes: 2));
    if (res.statusCode != 200) _fail(res, 'Export failed');
    final cd = res.headers['content-disposition'] ?? '';
    final name = RegExp(r'filename="([^"]+)"').firstMatch(cd)?.group(1) ?? 'Quarterly_Plan_Summary.xlsx';
    return (res.bodyBytes, name);
  }
}

// ─── Create PQS (Planned Quantity Sheet) ────────────────────────────────────────────────

class PqsItemOption {
  final String key;
  final String label;
  final String unit;

  const PqsItemOption({required this.key, required this.label, required this.unit});

  factory PqsItemOption.fromJson(Map<String, dynamic> j) =>
      PqsItemOption(key: j['key'] as String, label: j['label'] as String, unit: j['unit'] as String? ?? '');
}

class PqsOptions {
  final List<QpProjectOption> projects;
  final List<QpFyOption> fyOptions;
  final int defaultFy;
  final int defaultQuarter;

  const PqsOptions(
      {required this.projects, required this.fyOptions, required this.defaultFy, required this.defaultQuarter});

  factory PqsOptions.fromJson(Map<String, dynamic> j) {
    final def = j['default'] as Map<String, dynamic>;
    return PqsOptions(
      projects: (j['projects'] as List).map((e) => QpProjectOption.fromJson(e as Map<String, dynamic>)).toList(),
      fyOptions: (j['fy_options'] as List).map((e) => QpFyOption.fromJson(e as Map<String, dynamic>)).toList(),
      defaultFy: def['fy_year'] as int,
      defaultQuarter: def['quarter'] as int,
    );
  }
}

double? _numOrNull(dynamic v) => v == null ? null : (v as num).toDouble();

List<double?> _three(dynamic v) {
  final l = (v as List? ?? []).map(_numOrNull).toList();
  while (l.length < 3) {
    l.add(null);
  }
  return l.sublist(0, 3);
}

DateTime? _dateOrNull(dynamic v) => v == null ? null : DateTime.tryParse(v as String);

String? _isoDate(DateTime? d) => d == null
    ? null
    : '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

int _uidSeq = 0;

/// A low-level row (typed by the project team). Mutable: the sheet editor changes it in place.
class PqsRow {
  final int uid = ++_uidSeq; // stable widget key, also for rows not saved yet
  int? id;
  String description;
  List<double?> plan;
  List<double?> achieved;
  DateTime? startDate;
  DateTime? finishDate;
  String remarks;

  PqsRow({
    this.id,
    this.description = '',
    List<double?>? plan,
    List<double?>? achieved,
    this.startDate,
    this.finishDate,
    this.remarks = '',
  })  : plan = plan ?? [null, null, null],
        achieved = achieved ?? [null, null, null];

  factory PqsRow.fromJson(Map<String, dynamic> j) => PqsRow(
        id: j['id'] as int?,
        description: j['description'] as String? ?? '',
        plan: _three(j['plan']),
        achieved: _three(j['achieved']),
        startDate: _dateOrNull(j['start_date']),
        finishDate: _dateOrNull(j['finish_date']),
        remarks: j['remarks'] as String? ?? '',
      );

  bool get isEmpty =>
      description.trim().isEmpty &&
      plan.every((v) => v == null) &&
      achieved.every((v) => v == null) &&
      startDate == null &&
      finishDate == null &&
      remarks.trim().isEmpty;

  Map<String, dynamic> toJson() => {
        if (id != null) 'id': id,
        'description': description.trim(),
        'plan': plan,
        'achieved': achieved,
        'start_date': _isoDate(startDate),
        'finish_date': _isoDate(finishDate),
        'remarks': remarks.trim(),
      };
}

/// A high-level work item (set by head office) with its low-level rows.
class PqsBlock {
  final int uid = ++_uidSeq;
  int? id;
  String? itemKey;
  final List<PqsRow> rows;

  PqsBlock({this.id, this.itemKey, List<PqsRow>? rows}) : rows = rows ?? [];

  factory PqsBlock.fromJson(Map<String, dynamic> j) => PqsBlock(
        id: j['id'] as int?,
        itemKey: j['item_key'] as String?,
        rows: (j['rows'] as List).map((e) => PqsRow.fromJson(e as Map<String, dynamic>)).toList(),
      );

  Map<String, dynamic> toJson() => {
        if (id != null) 'id': id,
        'item_key': itemKey,
        'rows': rows.map((r) => r.toJson()).toList(),
      };
}

class PqsMonth {
  final String month; // YYYY-MM
  final String name; // October
  final int year;

  const PqsMonth({required this.month, required this.name, required this.year});

  factory PqsMonth.fromJson(Map<String, dynamic> j) =>
      PqsMonth(month: j['month'] as String, name: j['name'] as String, year: j['year'] as int);
}

class PqsSheet {
  final int projectId;
  final String projectName;
  final int fyYear;
  final int quarter;
  final String title; // Planned Quantity Sheet for Oct. Nov. & Dec.- 2026
  final List<PqsMonth> months;
  double? totalArea;
  final List<PqsBlock> blocks;
  final List<PqsItemOption> items;
  final bool editHigh; // head office: add / remove / choose work items (until the planned deadline)
  final bool editLow; // project team: anything in the rows is still open
  final bool editPlan; // project team: rows, descriptions, planned quantities (until the planned deadline)
  final List<bool> editAchieved; // project team, per month: from the month's 1st through its deadline
  final bool editExtras; // project team: schedule dates and remarks (until the last achieved deadline)
  final bool setDeadlines; // head office / admin
  final bool exists; // the quarter already has planning data
  final String? version;
  final String? updatedBy;
  final DateTime? updatedAt;
  final DateTime sheetDate; // issue date: when the sheet was first saved; today until then
  final DateTime quarterStart;
  final List<DateTime> monthStarts;
  // Deadlines in force. A deadline head office hasn't set (…Set false) is the default.
  DateTime planDeadline;
  bool planDeadlineSet;
  final List<DateTime> achievedDeadlines;
  final List<bool> achievedDeadlineSet;
  final DateTime defaultPlanDeadline; // last day of the previous quarter
  final List<DateTime> defaultAchievedDeadlines; // 7th of the next month
  final bool planLocked; // the planned deadline has passed

  PqsSheet({
    required this.projectId,
    required this.projectName,
    required this.fyYear,
    required this.quarter,
    required this.title,
    required this.months,
    required this.totalArea,
    required this.blocks,
    required this.items,
    required this.editHigh,
    required this.editLow,
    required this.editPlan,
    required this.editAchieved,
    required this.editExtras,
    required this.setDeadlines,
    required this.exists,
    this.version,
    this.updatedBy,
    this.updatedAt,
    required this.sheetDate,
    required this.quarterStart,
    required this.monthStarts,
    required this.planDeadline,
    required this.planDeadlineSet,
    required this.achievedDeadlines,
    required this.achievedDeadlineSet,
    required this.defaultPlanDeadline,
    required this.defaultAchievedDeadlines,
    this.planLocked = false,
  });

  factory PqsSheet.fromJson(Map<String, dynamic> j) {
    final p = j['period'] as Map<String, dynamic>;
    final perms = j['permissions'] as Map<String, dynamic>;
    final updated = j['updated_at'] as String?;
    final dl = j['deadlines'] as Map<String, dynamic>;
    final dlSet = j['deadline_set'] as Map<String, dynamic>;
    final dflt = j['default_deadlines'] as Map<String, dynamic>;
    List<DateTime> dates(dynamic l) => [for (final d in l as List) DateTime.parse(d as String)];
    return PqsSheet(
      projectId: (j['project'] as Map)['id'] as int,
      projectName: (j['project'] as Map)['name'] as String,
      fyYear: p['fy_year'] as int,
      quarter: p['quarter'] as int,
      title: p['title'] as String,
      months: (p['months'] as List).map((e) => PqsMonth.fromJson(e as Map<String, dynamic>)).toList(),
      totalArea: _numOrNull(j['total_area']),
      blocks: (j['blocks'] as List).map((e) => PqsBlock.fromJson(e as Map<String, dynamic>)).toList(),
      items: (j['items'] as List).map((e) => PqsItemOption.fromJson(e as Map<String, dynamic>)).toList(),
      editHigh: perms['edit_high'] as bool? ?? false,
      editLow: perms['edit_low'] as bool? ?? false,
      editPlan: perms['edit_plan'] as bool? ?? false,
      editAchieved: [for (final v in perms['edit_achieved'] as List) v as bool],
      editExtras: perms['edit_extras'] as bool? ?? false,
      setDeadlines: perms['set_deadlines'] as bool? ?? false,
      exists: j['exists'] as bool? ?? false,
      version: j['version'] as String?,
      updatedBy: j['updated_by'] as String?,
      // stored in UTC without a zone
      updatedAt: updated == null ? null : DateTime.tryParse('${updated}Z')?.toLocal(),
      sheetDate: DateTime.tryParse(j['sheet_date'] as String? ?? '') ?? DateTime.now(),
      quarterStart: DateTime.parse(j['quarter_start'] as String),
      monthStarts: dates(j['month_starts']),
      planDeadline: DateTime.parse(dl['plan'] as String),
      planDeadlineSet: dlSet['plan'] as bool,
      achievedDeadlines: dates(dl['achieved']),
      achievedDeadlineSet: [for (final v in dlSet['achieved'] as List) v as bool],
      defaultPlanDeadline: DateTime.parse(dflt['plan'] as String),
      defaultAchievedDeadlines: dates(dflt['achieved']),
      planLocked: j['plan_locked'] as bool? ?? false,
    );
  }

  Map<String, dynamic> toJson() => {
        'version': version,
        'total_area': totalArea,
        // a deadline left at its default goes back as null, so it follows the default
        if (setDeadlines)
          'deadlines': {
            'plan': planDeadlineSet ? _isoDate(planDeadline) : null,
            'achieved': [for (var i = 0; i < 3; i++) achievedDeadlineSet[i] ? _isoDate(achievedDeadlines[i]) : null],
          },
        'blocks': blocks.map((b) => b.toJson()).toList(),
      };
}

class PqsApi {
  static String get _base => '${ApiService.baseUrl}/api/quarterly-plan/pqs';

  static Uri _sheetUri(int projectId, int fyYear, int quarter) => Uri.parse(_base).replace(
      queryParameters: {'project_id': '$projectId', 'fy_year': '$fyYear', 'quarter': '$quarter'});

  static Future<PqsOptions> options() async {
    final res = await http.get(Uri.parse('$_base/options'), headers: AuthService.authHeaders)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) QuarterlyPlanApi._fail(res, 'Could not load projects');
    return PqsOptions.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  static Future<PqsSheet> get(int projectId, int fyYear, int quarter) async {
    final res = await http.get(_sheetUri(projectId, fyYear, quarter), headers: AuthService.authHeaders)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) QuarterlyPlanApi._fail(res, 'Could not load the sheet');
    return PqsSheet.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  /// Throws [PqsConflict] when someone else saved the sheet after it was loaded.
  static Future<PqsSheet> save(PqsSheet sheet) async {
    final res = await http
        .put(
          _sheetUri(sheet.projectId, sheet.fyYear, sheet.quarter),
          headers: {'Content-Type': 'application/json', ...AuthService.authHeaders},
          body: jsonEncode(sheet.toJson()),
        )
        .timeout(const Duration(seconds: 30));
    if (res.statusCode == 409) {
      String msg = 'This sheet was changed by someone else. Reload to see the latest.';
      try {
        msg = (jsonDecode(res.body) as Map)['detail'].toString();
      } catch (_) {}
      throw PqsConflict(msg);
    }
    if (res.statusCode != 200) QuarterlyPlanApi._fail(res, 'Could not save the sheet');
    return PqsSheet.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

}

class PqsConflict implements Exception {
  final String message;
  const PqsConflict(this.message);

  @override
  String toString() => message;
}

/// One achievement colour band: whole percentages from [min] to [max] (null = open-ended).
class QpBand {
  final String key; // blue | green | yellow | orange | red
  final String label;
  final double? min; // percent; null = open
  final double? max;
  final bool minIncl; // >= (true) or > (false)
  final bool maxIncl; // <= (true, only Green's 100%) or < (false)
  final bool editable;

  const QpBand({
    required this.key,
    required this.label,
    this.min,
    this.max,
    this.minIncl = true,
    this.maxIncl = false,
    this.editable = false,
  });

  factory QpBand.fromJson(Map<String, dynamic> j) => QpBand(
        key: j['key'] as String,
        label: j['label'] as String,
        min: (j['min'] as num?)?.toDouble(),
        max: (j['max'] as num?)?.toDouble(),
        minIncl: j['min_incl'] as bool? ?? true,
        maxIncl: j['max_incl'] as bool? ?? false,
        editable: j['editable'] as bool? ?? false,
      );

  bool contains(double pct) =>
      (min == null || (minIncl ? pct >= min! : pct > min!)) && (max == null || (maxIncl ? pct <= max! : pct < max!));
}

/// The company-wide bands, top (Blue) to bottom (Red).
class QpBandSet {
  final List<QpBand> levels;
  final bool isDefault;
  final String? updatedBy;
  final String? updatedAt;

  const QpBandSet({required this.levels, this.isDefault = true, this.updatedBy, this.updatedAt});

  factory QpBandSet.fromJson(Map<String, dynamic> j) => QpBandSet(
        levels: (j['levels'] as List).map((e) => QpBand.fromJson(e as Map<String, dynamic>)).toList(),
        isDefault: j['is_default'] as bool? ?? false,
        updatedBy: j['updated_by'] as String?,
        updatedAt: j['updated_at'] as String?,
      );

  /// Lower limits of the editable bands (Green, then Yellow, then Orange).
  List<double> get editableMins => [for (final b in levels) if (b.editable) b.min!];
}

class QpBandsApi {
  static const _keys = ['green', 'yellow', 'orange'];

  static Future<QpBandSet> getBands() async {
    final res = await http
        .get(Uri.parse('${ApiService.baseUrl}/api/quarterly-plan/bands'), headers: AuthService.authHeaders)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) QuarterlyPlanApi._fail(res, 'Could not load colour bands');
    return QpBandSet.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  /// [mins] are the lower limits of Green, Yellow, Orange (1 to 3 values, up to 2 decimals).
  static Future<QpBandSet> saveBands(List<double> mins) async {
    final res = await http
        .put(
          Uri.parse('${ApiService.baseUrl}/api/quarterly-plan/bands'),
          headers: {'Content-Type': 'application/json', ...AuthService.authHeaders},
          body: jsonEncode({for (var i = 0; i < mins.length; i++) _keys[i]: mins[i]}),
        )
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) QuarterlyPlanApi._fail(res, 'Could not save colour bands');
    return QpBandSet.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }

  static Future<QpBandSet> resetBands() async {
    final res = await http
        .delete(Uri.parse('${ApiService.baseUrl}/api/quarterly-plan/bands'), headers: AuthService.authHeaders)
        .timeout(const Duration(seconds: 20));
    if (res.statusCode != 200) QuarterlyPlanApi._fail(res, 'Could not reset colour bands');
    return QpBandSet.fromJson(jsonDecode(res.body) as Map<String, dynamic>);
  }
}
