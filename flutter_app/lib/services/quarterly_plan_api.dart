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

/// One achievement colour band: whole percentages from [min] to [max] (null = open-ended).
class QpBand {
  final String key; // blue | green | yellow | orange | red
  final String label;
  final int? min;
  final int? max;
  final bool editable;

  const QpBand({required this.key, required this.label, this.min, this.max, this.editable = false});

  factory QpBand.fromJson(Map<String, dynamic> j) => QpBand(
        key: j['key'] as String,
        label: j['label'] as String,
        min: j['min'] as int?,
        max: j['max'] as int?,
        editable: j['editable'] as bool? ?? false,
      );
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
  List<int> get editableMins => [for (final b in levels) if (b.editable) b.min!];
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

  /// [mins] are the lower limits of Green, Yellow, Orange (1 to 3 values).
  static Future<QpBandSet> saveBands(List<int> mins) async {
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
