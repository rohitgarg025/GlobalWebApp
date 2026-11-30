import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../services/download_service.dart' show downloadFileOnWeb;
import '../../services/schedule_api.dart';

const Color _kBrand = Color(0xFF0066CC);
const Color _kError = Color(0xFFD32F2F);

const _fieldLabels = {
  'id': 'ID',
  'wbs': 'WBS / Sr. no.',
  'outline_level': 'Outline level',
  'row_type': 'Type',
  'name': 'Name *',
  'duration_days': 'Days',
  'start_date': 'Start',
  'finish_date': 'Finish',
  'predecessors': 'Predecessors',
  'floor': 'Floor',
  'quantity': 'Qty',
  'unit': 'Unit',
};

/// Shows what an Excel file will become, lets the user fix the column mapping, and imports.
/// Returns the new schedule, or null when cancelled.
Future<ScheduleData?> showScheduleImportDialog(
  BuildContext context, {
  required int projectId,
  required Uint8List bytes,
  required String filename,
  required bool hasRows,
  required bool locked,
}) => showDialog<ScheduleData>(
  context: context,
  barrierDismissible: false,
  builder: (_) =>
      _ImportDialog(projectId: projectId, bytes: bytes, filename: filename, hasRows: hasRows, locked: locked),
);

class _ImportDialog extends StatefulWidget {
  final int projectId;
  final Uint8List bytes;
  final String filename;
  final bool hasRows;
  final bool locked;

  const _ImportDialog({
    required this.projectId,
    required this.bytes,
    required this.filename,
    required this.hasRows,
    required this.locked,
  });

  @override
  State<_ImportDialog> createState() => _ImportDialogState();
}

class _ImportDialogState extends State<_ImportDialog> {
  ImportPreview? _preview;
  Map<String, int?> _mapping = {};
  String _mode = 'append';
  bool _busy = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _mode = widget.hasRows ? 'update' : 'append';
    _load();
  }

  Future<void> _load({Map<String, int>? mapping}) async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final p = await ScheduleApi.importPreview(
        widget.projectId,
        widget.bytes,
        widget.filename,
        mapping: mapping,
      );
      if (!mounted) return;
      setState(() {
        _preview = p;
        _mapping = {for (final f in p.fields) f: p.mapping[f]};
      });
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Map<String, int> get _cleanMapping => {
    for (final e in _mapping.entries)
      if (e.value != null) e.key: e.value!,
  };

  Future<void> _import() async {
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final data = await ScheduleApi.importCommit(
        widget.projectId,
        widget.bytes,
        widget.filename,
        mode: _mode,
        mapping: _cleanMapping,
      );
      if (mounted) Navigator.pop(context, data);
    } catch (e) {
      if (mounted) setState(() => _error = e.toString());
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = _preview;
    return AlertDialog(
      titlePadding: const EdgeInsets.fromLTRB(24, 20, 24, 4),
      title: Row(
        children: [
          const Icon(Icons.upload_file, color: _kBrand),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              'Import ${widget.filename}',
              overflow: TextOverflow.ellipsis,
              style: const TextStyle(fontSize: 17),
            ),
          ),
          TextButton.icon(
            onPressed: () async {
              final bytes = await ScheduleApi.importTemplate();
              downloadFileOnWeb(bytes, 'schedule_template.xlsx');
            },
            icon: const Icon(Icons.download, size: 16),
            label: const Text('Template', style: TextStyle(fontSize: 12)),
          ),
        ],
      ),
      content: SizedBox(
        width: 980,
        height: 560,
        child: p == null
            ? Center(
                child: _busy
                    ? const CircularProgressIndicator(color: _kBrand)
                    : Text(_error ?? '', style: const TextStyle(color: _kError)),
              )
            : Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'Sheet "${p.sheet}", headings on row ${p.headerRow}: ${p.totalRows} rows '
                    '(${p.groups} groups). '
                    '${p.errorCount > 0 ? '${p.errorCount} rows have notes below.' : 'No problems found.'}',
                    style: TextStyle(fontSize: 12.5, color: Colors.grey.shade700),
                  ),
                  const SizedBox(height: 10),
                  Text(
                    'Which column holds what',
                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w700, color: Colors.grey.shade700),
                  ),
                  const SizedBox(height: 6),
                  Wrap(spacing: 10, runSpacing: 8, children: [for (final f in p.fields) _mappingBox(p, f)]),
                  const SizedBox(height: 12),
                  Expanded(child: _previewTable(p)),
                  const SizedBox(height: 10),
                  _modePicker(),
                  if (_error != null)
                    Padding(
                      padding: const EdgeInsets.only(top: 8),
                      child: Text(_error!, style: const TextStyle(color: _kError, fontSize: 12.5)),
                    ),
                ],
              ),
      ),
      actions: [
        TextButton(onPressed: _busy ? null : () => Navigator.pop(context), child: const Text('Cancel')),
        ElevatedButton.icon(
          style: ElevatedButton.styleFrom(backgroundColor: _kBrand, foregroundColor: Colors.white),
          onPressed: _busy || p == null || widget.locked || _mapping['name'] == null ? null : _import,
          icon: _busy
              ? const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                )
              : const Icon(Icons.check, size: 18),
          label: Text(
            widget.locked ? 'Baselined: revise the schedule first' : 'Import ${p?.totalRows ?? ''} rows',
          ),
        ),
      ],
    );
  }

  Widget _mappingBox(ImportPreview p, String field) {
    return SizedBox(
      width: 150,
      child: DropdownButtonFormField<int?>(
        initialValue: _mapping[field],
        isExpanded: true,
        isDense: true,
        decoration: InputDecoration(
          labelText: _fieldLabels[field] ?? field,
          labelStyle: const TextStyle(fontSize: 12),
          border: const OutlineInputBorder(),
          contentPadding: const EdgeInsets.symmetric(horizontal: 8, vertical: 8),
        ),
        style: const TextStyle(fontSize: 12, color: Colors.black87),
        items: [
          const DropdownMenuItem<int?>(value: null, child: Text('—')),
          for (var i = 0; i < p.headers.length; i++)
            if (p.headers[i].trim().isNotEmpty)
              DropdownMenuItem<int?>(
                value: i,
                child: Text(p.headers[i], overflow: TextOverflow.ellipsis),
              ),
        ],
        onChanged: _busy
            ? null
            : (v) {
                _mapping[field] = v;
                _load(mapping: _cleanMapping);
              },
      ),
    );
  }

  Widget _previewTable(ImportPreview p) {
    const cols = [
      ('Name', 300.0),
      ('Type', 70.0),
      ('Days', 50.0),
      ('Start', 90.0),
      ('Finish', 90.0),
      ('Pred.', 90.0),
      ('Floor', 90.0),
      ('Qty', 70.0),
      ('Unit', 50.0),
      ('Notes', 300.0),
    ];
    String date(dynamic iso) {
      if (iso == null) return '';
      final d = DateTime.tryParse(iso.toString());
      return d == null
          ? ''
          : '${d.day.toString().padLeft(2, '0')}/${d.month.toString().padLeft(2, '0')}/${d.year}';
    }

    final head = TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: Colors.grey.shade600);
    const cell = TextStyle(fontSize: 12);
    return Container(
      decoration: BoxDecoration(border: Border.all(color: Colors.grey.shade300)),
      child: SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: SizedBox(
          width: cols.fold<double>(0, (w, c) => w + c.$2),
          child: Column(
            children: [
              Container(
                color: Colors.grey.shade50,
                height: 30,
                child: Row(
                  children: [
                    for (final (label, w) in cols)
                      SizedBox(
                        width: w,
                        child: Padding(
                          padding: const EdgeInsets.all(6),
                          child: Text(label, style: head),
                        ),
                      ),
                  ],
                ),
              ),
              Expanded(
                child: ListView.builder(
                  itemCount: p.rows.length,
                  itemExtent: 28,
                  itemBuilder: (_, i) {
                    final r = p.rows[i];
                    final group = r['row_type'] == 'group';
                    final errors = (r['errors'] as List?)?.cast<String>() ?? const [];
                    final values = [
                      r['name'],
                      group ? 'Group' : 'Activity',
                      group ? '' : (r['duration_days']?.toString() ?? ''),
                      group ? '' : date(r['start_date']),
                      group ? '' : date(r['finish_date']),
                      r['predecessors'] ?? '',
                      r['floor'] ?? '',
                      r['quantity']?.toString() ?? '',
                      r['unit'] ?? '',
                      errors.join(' · '),
                    ];
                    return Container(
                      color: group ? const Color(0xFFF3F5F9) : null,
                      child: Row(
                        children: [
                          for (var j = 0; j < cols.length; j++)
                            SizedBox(
                              width: cols[j].$2,
                              child: Padding(
                                padding: EdgeInsets.only(
                                  left: 6 + (j == 0 ? ((r['depth'] as num?)?.toDouble() ?? 0) * 14 : 0),
                                  right: 6,
                                ),
                                child: Text(
                                  '${values[j]}',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: cell.copyWith(
                                    fontWeight: group && j == 0 ? FontWeight.w700 : null,
                                    color: j == 9 ? _kError : null,
                                  ),
                                ),
                              ),
                            ),
                        ],
                      ),
                    );
                  },
                ),
              ),
              if (p.totalRows > p.rows.length)
                Padding(
                  padding: const EdgeInsets.all(6),
                  child: Text(
                    'Showing the first ${p.rows.length} of ${p.totalRows} rows',
                    style: TextStyle(fontSize: 11, color: Colors.grey.shade600),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _modePicker() {
    Widget option(String value, String title, String detail) => Expanded(
      child: InkWell(
        onTap: () => setState(() => _mode = value),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Radio<String>(
              value: value,
              // ignore: deprecated_member_use
              groupValue: _mode,
              // ignore: deprecated_member_use
              onChanged: (v) => setState(() => _mode = v!),
              visualDensity: VisualDensity.compact,
            ),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.only(top: 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(title, style: const TextStyle(fontSize: 13, fontWeight: FontWeight.w600)),
                    Text(detail, style: TextStyle(fontSize: 11.5, color: Colors.grey.shade600)),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        option('append', 'Add below', 'Keep the current schedule and add these rows after it.'),
        if (widget.hasRows)
          option(
            'update',
            'Update by ID',
            'Rows whose ID (e.g. A003) matches are updated; the rest are added. Use with an exported file.',
          ),
        if (widget.hasRows)
          option(
            'replace',
            'Replace all',
            'Delete the current schedule and use this file. Refused if progress is recorded.',
          ),
      ],
    );
  }
}
