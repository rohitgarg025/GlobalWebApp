/// A Monthly Progress Report the app has kept (Report Transformer → MPR → earlier MPRs).
class MprRecord {
  final int id;
  final String reportMonth; // YYYY-MM
  final String monthLabel; // e.g. November 2026
  final String fileName;
  final String? createdBy;
  final String? createdAt; // ISO date-time
  final List<String> warnings;

  const MprRecord({
    required this.id,
    required this.reportMonth,
    required this.monthLabel,
    required this.fileName,
    this.createdBy,
    this.createdAt,
    this.warnings = const [],
  });

  factory MprRecord.fromJson(Map<String, dynamic> json) => MprRecord(
        id: json['id'] as int,
        reportMonth: json['report_month'] as String,
        monthLabel: json['month_label'] as String? ?? json['report_month'] as String,
        fileName: json['file_name'] as String,
        createdBy: json['created_by'] as String?,
        createdAt: json['created_at'] as String?,
        warnings: List<String>.from(json['warnings'] as List? ?? const []),
      );

  /// "06-Dec-2026 15:43" from [createdAt], or '' when unknown.
  String get createdLabel {
    final t = createdAt == null ? null : DateTime.tryParse(createdAt!);
    if (t == null) return '';
    const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    String two(int n) => n.toString().padLeft(2, '0');
    return '${two(t.day)}-${months[t.month - 1]}-${t.year} ${two(t.hour)}:${two(t.minute)}';
  }
}
