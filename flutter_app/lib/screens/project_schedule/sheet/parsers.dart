/// Text <-> value conversions for the schedule sheet. Pure Dart, so they are unit tested.
library;

const _months = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];

String fmtDmy(DateTime d) =>
    '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';

String isoOf(DateTime d) =>
    '${d.year}-${d.month.toString().padLeft(2, '0')}-${d.day.toString().padLeft(2, '0')}';

DateTime? fromIso(String? iso) {
  if (iso == null || iso.isEmpty) return null;
  final d = DateTime.tryParse(iso);
  return d == null ? null : DateTime(d.year, d.month, d.day);
}

DateTime? _ymd(int y, int m, int d) {
  if (y < 100) y += 2000;
  if (m < 1 || m > 12 || d < 1 || d > 31) return null;
  final dt = DateTime(y, m, d);
  return dt.month == m && dt.day == d ? dt : null;
}

/// Thrown when typed or pasted text does not fit the column.
class CellFormatException implements Exception {
  final String message;
  const CellFormatException(this.message);
  @override
  String toString() => message;
}

/// Dates the way people type them in India / the UK (day first), plus what Excel pastes.
///
/// 05/03/2026, 5-3-26, 5.3.2026, 2026-03-05, 5 Mar, 5 Mar 26, Mar 5 2026,
/// "Thu 05/03/26" (MS Project), and Excel serial numbers such as 46086.
DateTime? parseDateText(String text, {DateTime? today}) {
  var s = text.trim();
  if (s.isEmpty) return null;
  final now = today ?? DateTime.now();
  final bad = CellFormatException('"$text" is not a date. Type it like 05/03/2026 or 5 Mar.');
  s = s.replaceFirst(RegExp(r'^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+', caseSensitive: false), '');
  s = s.replaceFirst(RegExp(r'\s+\d{1,2}:\d{2}(:\d{2})?\s*(am|pm)?$', caseSensitive: false), '');

  var m = RegExp(r'^(\d{4})-(\d{1,2})-(\d{1,2})').firstMatch(s);
  if (m != null) return _ymd(int.parse(m[1]!), int.parse(m[2]!), int.parse(m[3]!)) ?? (throw bad);

  m = RegExp(r'^(\d{1,2})[/\-. ](\d{1,2})(?:[/\-. ](\d{2}|\d{4}))?$').firstMatch(s);
  if (m != null) {
    return _ymd(m[3] == null ? now.year : int.parse(m[3]!), int.parse(m[2]!), int.parse(m[1]!)) ??
        (throw bad);
  }

  m = RegExp(
    r'^(\d{1,2})(?:st|nd|rd|th)?[\s\-]*([a-z]{3})[a-z]*\.?[\s\-,]*(\d{2}|\d{4})?$',
    caseSensitive: false,
  ).firstMatch(s);
  if (m != null && _months.contains(m[2]!.toLowerCase())) {
    return _ymd(
          m[3] == null ? now.year : int.parse(m[3]!),
          _months.indexOf(m[2]!.toLowerCase()) + 1,
          int.parse(m[1]!),
        ) ??
        (throw bad);
  }

  m = RegExp(
    r'^([a-z]{3})[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s*(\d{2}|\d{4})?$',
    caseSensitive: false,
  ).firstMatch(s);
  if (m != null && _months.contains(m[1]!.toLowerCase())) {
    return _ymd(
          m[3] == null ? now.year : int.parse(m[3]!),
          _months.indexOf(m[1]!.toLowerCase()) + 1,
          int.parse(m[2]!),
        ) ??
        (throw bad);
  }

  final serial = int.tryParse(s);
  if (serial != null && serial > 20000 && serial < 80000) {
    return DateTime(1899, 12, 30).add(Duration(days: serial));
  }
  throw bad;
}

/// 10, 10d, 10 days, 2w, 2 wks, 1 month (=30), "0" for a milestone.
int? parseDurationText(String text) {
  final s = text.trim().toLowerCase();
  if (s.isEmpty) return null;
  final m = RegExp(
    r'^(\d+(?:\.\d+)?)\s*(e?d|e?days?|e?w|e?wks?|e?weeks?|e?mo|e?mons?|e?months?)?\??$',
  ).firstMatch(s);
  if (m == null) throw CellFormatException('"$text" is not a number of days.');
  var n = double.parse(m[1]!);
  final unit = (m[2] ?? 'd').replaceFirst('e', '');
  if (unit.startsWith('w')) n *= 7;
  if (unit.startsWith('mo')) n *= 30;
  return n.round();
}

/// Numbers as Excel pastes them: 1,250.50 or 1250.5 or (blank).
double? parseNumberText(String text) {
  final s = text.trim().replaceAll(',', '');
  if (s.isEmpty) return null;
  final v = double.tryParse(s);
  if (v == null) throw CellFormatException('"$text" is not a number.');
  return v;
}

String fmtNumber(double? v) {
  if (v == null) return '';
  if (v == v.roundToDouble()) return v.toInt().toString();
  final s = v.toStringAsFixed(2);
  return s.replaceFirst(RegExp(r'0+$'), '').replaceFirst(RegExp(r'\.$'), '');
}

/// Percent typed as 40, 40%, or 0.4 pasted from a % formatted Excel cell.
double? parsePercentText(String text) {
  final s = text.trim();
  if (s.isEmpty) return null;
  final hasSign = s.endsWith('%');
  var v = parseNumberText(hasSign ? s.substring(0, s.length - 1) : s)!;
  if (!hasSign && v > 0 && v < 1 && s.contains('.')) v *= 100;
  if (v < 0 || v > 100) throw CellFormatException('% complete must be between 0 and 100.');
  return v;
}

/// A dependency as typed: a row number or an activity code, a link type and a lag.
class PredSpec {
  final String ref; // "5" (row number) or "A003" (code)
  final String type;
  final int lag;
  const PredSpec(this.ref, [this.type = 'FS', this.lag = 0]);

  bool get isRowNumber => RegExp(r'^\d+$').hasMatch(ref);

  @override
  bool operator ==(Object other) =>
      other is PredSpec && other.ref == ref && other.type == type && other.lag == lag;

  @override
  int get hashCode => Object.hash(ref, type, lag);

  @override
  String toString() => formatLink(ref, type, lag);
}

final _predRe = RegExp(
  r'^\s*([A-Za-z]*\d+)\s*(FS|SS|FF|SF)?\s*(?:([+-])\s*(\d+)\s*(e?d|e?days?|e?w|e?wks?|e?weeks?)?)?\s*$',
  caseSensitive: false,
);

/// "5, A003SS+2, 7FF-1 day" -> specs. Commas or semicolons separate links.
List<PredSpec> parsePredecessorText(String text) {
  final out = <PredSpec>[];
  for (final part in text.split(RegExp(r'[,;]'))) {
    if (part.trim().isEmpty) continue;
    final m = _predRe.firstMatch(part);
    if (m == null) {
      throw CellFormatException(
        '"${part.trim()}" is not a predecessor. Use a row number or ID, e.g. 5, A003, A003SS+2.',
      );
    }
    var lag = 0;
    if (m[4] != null) {
      lag = int.parse(m[4]!);
      if ((m[5] ?? '').toLowerCase().replaceFirst('e', '').startsWith('w')) lag *= 7;
      if (m[3] == '-') lag = -lag;
    }
    out.add(PredSpec(m[1]!.toUpperCase(), (m[2] ?? 'FS').toUpperCase(), lag));
  }
  return out;
}

/// MS Project style text: A003, A003SS, A003FS+2, A003FF-1.
String formatLink(String ref, String type, int lag) {
  var s = ref;
  if (type != 'FS' || lag != 0) s += type;
  if (lag > 0) s += '+$lag';
  if (lag < 0) s += '$lag';
  return s;
}

/// Activity / Group from what the user typed: "g", "grp", "Summary", "a", "task"…
String? parseRowTypeText(String text) {
  final s = text.trim().toLowerCase();
  if (s.isEmpty) return null;
  if ('group'.startsWith(s) || s == 'grp' || 'summary'.startsWith(s) || s == 'heading') {
    return 'group';
  }
  if ('activity'.startsWith(s) || 'task'.startsWith(s) || s == 'act' || 'milestone'.startsWith(s)) {
    return 'activity';
  }
  throw CellFormatException('Type is Activity or Group (type a or g).');
}

/// Excel / Google Sheets clipboard text -> rows of cells.
///
/// Handles quoted cells with tabs, newlines and doubled quotes, and drops the
/// trailing newline Excel adds after the last row.
List<List<String>> parseTsv(String text) {
  final rows = <List<String>>[];
  var row = <String>[];
  final cell = StringBuffer();
  var i = 0;
  var inQuotes = false;
  var cellStart = true;
  while (i < text.length) {
    final c = text[i];
    if (inQuotes) {
      if (c == '"') {
        if (i + 1 < text.length && text[i + 1] == '"') {
          cell.write('"');
          i += 2;
          continue;
        }
        inQuotes = false;
      } else {
        cell.write(c);
      }
      i++;
      continue;
    }
    if (c == '"' && cellStart) {
      inQuotes = true;
      cellStart = false;
      i++;
      continue;
    }
    if (c == '\t') {
      row.add(cell.toString());
      cell.clear();
      cellStart = true;
    } else if (c == '\n' || c == '\r') {
      row.add(cell.toString());
      cell.clear();
      rows.add(row);
      row = <String>[];
      cellStart = true;
      if (c == '\r' && i + 1 < text.length && text[i + 1] == '\n') i++;
    } else {
      cell.write(c);
      cellStart = false;
    }
    i++;
  }
  if (cell.isNotEmpty || row.isNotEmpty) {
    row.add(cell.toString());
    rows.add(row);
  }
  return rows;
}

String toTsv(List<List<String>> rows) => rows
    .map(
      (r) => r
          .map((c) {
            if (c.contains('\t') || c.contains('\n') || c.contains('"')) {
              return '"${c.replaceAll('"', '""')}"';
            }
            return c;
          })
          .join('\t'),
    )
    .join('\n');
