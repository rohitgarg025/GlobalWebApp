import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/bbs_api.dart';
import 'bbs_common.dart';

/// Upload DWG files, follow each one's processing, and check the sheets found.
class BbsDrawingsTab extends StatefulWidget {
  final int projectId;
  final BbsCatalog catalog;
  final VoidCallback onChanged; // a drawing finished: members may have changed
  const BbsDrawingsTab({super.key, required this.projectId, required this.catalog, required this.onChanged});

  @override
  State<BbsDrawingsTab> createState() => _BbsDrawingsTabState();
}

class _BbsDrawingsTabState extends State<BbsDrawingsTab> {
  List<BbsDrawing> _drawings = [];
  bool _loading = true;
  bool _uploading = false;
  String? _error;
  Timer? _poll;
  final _floor = TextEditingController();
  int? _openId;
  List<Json> _sheets = [];

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _poll?.cancel();
    _floor.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final list = await BbsApi.drawings(widget.projectId);
      if (!mounted) return;
      final wasWorking = _drawings.where((d) => d.working).map((d) => d.id).toSet();
      final finished = list.any((d) => wasWorking.contains(d.id) && !d.working);
      setState(() {
        _drawings = list;
        _loading = false;
      });
      if (finished) widget.onChanged();
      _schedulePoll();
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = bbsErr(e);
          _loading = false;
        });
      }
    }
  }

  /// Poll every 2 s while any drawing is still being processed.
  void _schedulePoll() {
    _poll?.cancel();
    if (_drawings.any((d) => d.working)) {
      _poll = Timer(const Duration(seconds: 2), _load);
    }
  }

  Future<void> _pick() async {
    final r = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['dwg', 'dxf'],
      allowMultiple: true,
      withData: true,
    );
    if (r == null || r.files.isEmpty) return;
    setState(() {
      _uploading = true;
      _error = null;
    });
    try {
      final up = await BbsApi.upload(widget.projectId, r.files, _floor.text);
      final reused = up.where((d) => d.reused).map((d) => d.filename).toList();
      if (mounted && reused.isNotEmpty) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('Already uploaded, so not processed again: ${reused.join(', ')}')));
      }
      await _load();
      widget.onChanged();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _uploading = false);
    }
  }

  Future<void> _retry(BbsDrawing d) async {
    try {
      await BbsApi.retry(d.id);
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _toggle(BbsDrawing d) async {
    if (_openId == d.id) {
      setState(() => _openId = null);
      return;
    }
    try {
      final s = await BbsApi.sheets(d.id);
      if (mounted) {
        setState(() {
          _openId = d.id;
          _sheets = s;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _setSheetType(Json sheet, String type) async {
    final reason = await askReason(
      context,
      widget.catalog,
      title: 'Change sheet type',
      message: '${sheet['title']}: ${titleCase(type)}',
    );
    if (reason == null) return;
    try {
      final updated = await BbsApi.correctSheet(sheet['id'] as int, type, reason.$1, reason.$2);
      if (mounted) {
        setState(() => _sheets = [for (final s in _sheets) s['id'] == updated['id'] ? updated : s]);
      }
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        SectionTitle(
          'Drawings',
          subtitle:
              'Upload the structural DWG files for this project. Beam elevations are read today; '
              'schedules, columns, footings and slabs come next.',
          actions: [
            SizedBox(
              width: 150,
              child: TextField(
                controller: _floor,
                decoration: const InputDecoration(
                  labelText: 'Floor (e.g. FF)',
                  isDense: true,
                  border: OutlineInputBorder(),
                ),
              ),
            ),
            FilledButton.icon(
              onPressed: _uploading ? null : _pick,
              icon: _uploading
                  ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.upload_file),
              label: Text(_uploading ? 'Uploading…' : 'Upload DWG'),
            ),
          ],
        ),
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        if (_loading)
          const Padding(
            padding: EdgeInsets.all(32),
            child: Center(child: CircularProgressIndicator()),
          )
        else if (_drawings.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 32),
            child: Text(
              'No drawings yet. You can also add members by hand on the Members tab.',
              style: TextStyle(color: kBbsMuted),
            ),
          )
        else
          for (final d in _drawings) _drawingRow(d),
      ],
    );
  }

  Widget _drawingRow(BbsDrawing d) {
    final open = _openId == d.id;
    return Container(
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: kBbsLine)),
      ),
      padding: const EdgeInsets.symmetric(vertical: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      d.filename,
                      style: const TextStyle(fontWeight: FontWeight.w600, color: kBbsInk),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      [
                        if (d.floor != null) 'Floor ${d.floor}',
                        if (d.dwgVersion != null) d.dwgVersion == 'DXF' ? 'DXF' : 'AutoCAD ${d.dwgVersion}',
                        if (d.converter != null && d.converter != 'none') d.converter!,
                        if (d.status == 'done') '${d.membersFound} member(s) found',
                        '${d.uploadedBy ?? ''} ${fmtDate(d.createdAt)}'.trim(),
                      ].join(' · '),
                      style: const TextStyle(color: kBbsMuted, fontSize: 13),
                    ),
                  ],
                ),
              ),
              if (d.working)
                SizedBox(
                  width: 180,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Text(titleCase(d.status), style: const TextStyle(fontSize: 13, color: kBbsMuted)),
                      const SizedBox(height: 4),
                      LinearProgressIndicator(value: d.progress / 100, color: kBbsAccent, backgroundColor: kBbsLine),
                    ],
                  ),
                )
              else
                StatusChip(d.status),
              const SizedBox(width: 8),
              if (d.status == 'failed') TextButton(onPressed: () => _retry(d), child: const Text('Retry')),
              if (d.status == 'done')
                TextButton(onPressed: () => _toggle(d), child: Text(open ? 'Hide sheets' : 'Sheets')),
            ],
          ),
          if (d.error != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(d.error!, style: const TextStyle(color: kBbsError, fontSize: 13)),
            ),
          for (final w in d.warnings)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('⚠ ${w['message']}', style: const TextStyle(color: kBbsAccent, fontSize: 13)),
            ),
          if (open) _sheetTable(),
        ],
      ),
    );
  }

  Widget _sheetTable() {
    if (_sheets.isEmpty) {
      return const Padding(padding: EdgeInsets.only(top: 8), child: Text('No sheets found.'));
    }
    return Padding(
      padding: const EdgeInsets.only(top: 8, left: 12),
      child: Column(
        children: [
          for (final s in _sheets)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: Row(
                children: [
                  Expanded(child: Text('${s['title']}')),
                  Text(
                    '${(((s['confidence'] as num?) ?? 0) * 100).round()}%${s['corrected'] == true ? ' · corrected' : ''}',
                    style: const TextStyle(color: kBbsMuted, fontSize: 13),
                  ),
                  const SizedBox(width: 12),
                  SizedBox(
                    width: 230,
                    child: DropdownButton<String>(
                      value: s['sheet_type'] as String,
                      isExpanded: true,
                      items: [
                        for (final t in widget.catalog.sheetTypes)
                          DropdownMenuItem(value: t, child: Text(titleCase(t))),
                      ],
                      onChanged: (t) {
                        if (t != null && t != s['sheet_type']) _setSheetType(s, t);
                      },
                    ),
                  ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}
