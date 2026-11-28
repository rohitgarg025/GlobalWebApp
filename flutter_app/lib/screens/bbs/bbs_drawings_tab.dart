import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/bbs_api.dart';
import 'bbs_common.dart';
import 'bbs_file_drop.dart';
import 'bbs_result_panel.dart';

/// Add DWG files (upload, drag and drop, or pick from the Drawing Register), follow each one's
/// processing, and check the sheets found. More files can be added while others are processing.
class BbsDrawingsTab extends StatefulWidget {
  final int projectId;
  final BbsCatalog catalog;
  final VoidCallback onChanged; // a drawing finished: members may have changed
  final void Function(int runId) onOpenRun;
  const BbsDrawingsTab({
    super.key,
    required this.projectId,
    required this.catalog,
    required this.onChanged,
    required this.onOpenRun,
  });

  @override
  State<BbsDrawingsTab> createState() => _BbsDrawingsTabState();
}

class _BbsDrawingsTabState extends State<BbsDrawingsTab> {
  List<BbsDrawing> _drawings = [];
  bool _loading = true;
  final List<String> _sending = []; // file names being uploaded right now
  bool _dragOver = false;
  late final WindowFileDrop _drop = WindowFileDrop(
    onHover: (over) {
      if (mounted && over != _dragOver) setState(() => _dragOver = over);
    },
    onFiles: _send,
  );
  String? _error;
  Timer? _poll;
  final _floor = TextEditingController();
  int? _openId;
  final Set<int> _details = {};
  int _version = 0; // tells the BBS panel to reload when a drawing finishes

  // engineers see sheet types, the per-drawing BBS and how each drawing was read
  bool get _expert => AuthService.instance.isAdmin || AuthService.instance.modules.contains('bbs_approve');
  List<Json> _sheets = [];

  @override
  void initState() {
    super.initState();
    _drop.attach();
    _load();
  }

  @override
  void dispose() {
    _poll?.cancel();
    _drop.detach();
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
        if (finished) _version++;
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
    if (r != null && r.files.isNotEmpty) await _send(r.files);
  }

  /// Uploads run side by side: picking or dropping more files never waits for earlier ones.
  Future<void> _send(List<PlatformFile> files) async {
    final ok = files.where((f) => RegExp(r'\.(dwg|dxf)$', caseSensitive: false).hasMatch(f.name)).toList();
    final skipped = files.length - ok.length;
    if (skipped > 0 && mounted) {
      setState(() => _error = 'Only .dwg and .dxf drawings can be read ($skipped file(s) skipped).');
    }
    if (ok.isEmpty) return;
    final names = ok.map((f) => f.name).toList();
    setState(() => _sending.addAll(names));
    try {
      final up = await BbsApi.upload(widget.projectId, ok, _floor.text);
      _reportReused(up);
      await _load();
      widget.onChanged();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => names.forEach(_sending.remove));
    }
  }

  void _reportReused(List<BbsDrawing> up) {
    final reused = up.where((d) => d.reused).map((d) => d.filename).toList();
    if (mounted && reused.isNotEmpty) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Already read, so not processed again: ${reused.join(', ')}')));
    }
  }

  Future<void> _fromRegister() async {
    List<Json> items;
    try {
      items = await BbsApi.registerDrawings(widget.projectId);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
      return;
    }
    if (!mounted) return;
    final ids = await showDialog<List<int>>(
      context: context,
      builder: (_) => _RegisterPicker(items: items),
    );
    if (ids == null || ids.isEmpty) return;
    const label = 'Drawing Register';
    setState(() => _sending.add(label));
    try {
      final up = await BbsApi.fromRegister(widget.projectId, ids, _floor.text);
      _reportReused(up);
      await _load();
      widget.onChanged();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _sending.remove(label));
    }
  }

  Future<void> _applyNotes(BbsDrawing d) async {
    try {
      await BbsApi.applyNotes(d.id);
      await _load();
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('General notes applied to the BBS settings')));
      }
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  // technical notes (what Claude assumed, how the drawing was split) sit behind "Details"
  static bool _info(Json w) => const {'claude', 'read', 'audit', 'proxy', 'waiting', 'engine'}.contains(w['code']);

  static String _plainStatus(String s) {
    if (s.startsWith('reading part')) return 'Reading ${s.substring(8)}';
    return const {
          'queued': 'Waiting to start',
          'converting': 'Opening the drawing',
          'reading': 'Opening the drawing',
          'classifying': 'Finding the details',
          'reading with Claude': 'Reading',
          'linking': 'Putting members together',
          'calculating BBS': 'Calculating the BBS',
        }[s] ??
        titleCase(s);
  }

  Widget _bbsLine(BbsDrawing d) {
    final t = d.bbsWeightKg / 1000;
    final parts = [
      '${d.bbsMembers} member${d.bbsMembers == 1 ? '' : 's'}',
      '${d.bbsBars} bar rows',
      '${t.toStringAsFixed(t < 10 ? 2 : 1)} t steel',
    ];
    final check = d.bbsAssumedRows > 0
        ? '${d.bbsAssumedRows} row${d.bbsAssumedRows == 1 ? '' : 's'} use estimated values — check them before approving'
        : d.bbsFlaggedRows > 0
        ? '${d.bbsFlaggedRows} flagged row${d.bbsFlaggedRows == 1 ? '' : 's'} to check'
        : 'nothing flagged';
    final label = d.bbsStatus == 'draft' ? 'Draft BBS' : 'BBS (${d.bbsStatus})';
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
      decoration: BoxDecoration(
        color: kBbsAccent.withValues(alpha: 0.06),
        border: Border.all(color: kBbsLine),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 12,
        runSpacing: 4,
        children: [
          Text('$label · ${parts.join(' · ')}', style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 14)),
          Text(check, style: TextStyle(color: d.bbsAssumedRows > 0 ? kBbsAccent : kBbsMuted, fontSize: 13)),
          FilledButton.tonal(onPressed: () => widget.onOpenRun(d.bbsRunId!), child: const Text('Open BBS')),
        ],
      ),
    );
  }

  Future<void> _retry(BbsDrawing d) async {
    if (d.status == 'done') {
      final ok = await showDialog<bool>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('Read this drawing again?'),
          content: const Text(
            'Claude reads the whole drawing again (this is charged; the cost is shown afterwards). '
            'What this drawing said before is replaced; your own corrections to members are kept.',
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Read again')),
          ],
        ),
      );
      if (ok != true) return;
    }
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
        _step(
          '1',
          'Add drawings',
          "Upload the project's structural drawings (DWG or DXF), several at a time, or pick them from the "
              'Drawing Register. Add more at any time.',
          Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _dropZone(),
              Wrap(
                spacing: 12,
                runSpacing: 8,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  FilledButton.icon(
                    onPressed: _pick,
                    icon: const Icon(Icons.upload_file),
                    label: const Text('Upload drawings'),
                  ),
                  OutlinedButton.icon(
                    onPressed: _fromRegister,
                    icon: const Icon(Icons.folder_open),
                    label: const Text('From Drawing Register'),
                  ),
                  SizedBox(
                    width: 190,
                    child: TextField(
                      controller: _floor,
                      decoration: const InputDecoration(
                        labelText: 'Floor (optional)',
                        hintText: 'read from the drawing',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                ],
              ),
              for (final name in _sending)
                Padding(
                  padding: const EdgeInsets.only(top: 10),
                  child: Row(
                    children: [
                      const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Text('Sending $name…', style: const TextStyle(color: kBbsMuted)),
                      ),
                    ],
                  ),
                ),
            ],
          ),
        ),
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        const SizedBox(height: 16),
        _step(
          '2',
          'Reading',
          'Each drawing is read and every member on it is calculated.',
          _loading
              ? const Padding(
                  padding: EdgeInsets.all(16),
                  child: Center(child: CircularProgressIndicator()),
                )
              : _drawings.isEmpty
              ? const Text('No drawings yet.', style: TextStyle(color: kBbsMuted))
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [for (final d in _drawings) _drawingRow(d)],
                ),
        ),
        const SizedBox(height: 16),
        BbsResultPanel(
          projectId: widget.projectId,
          catalog: widget.catalog,
          version: _version,
          hasDrawings: _drawings.isNotEmpty,
          onUpload: _pick,
          onOpenRun: widget.onOpenRun,
        ),
      ],
    );
  }

  Widget _step(String n, String title, String subtitle, Widget child) => Container(
    padding: const EdgeInsets.all(20),
    decoration: BoxDecoration(
      color: Colors.white,
      border: Border.all(color: kBbsLine),
      borderRadius: BorderRadius.circular(10),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            StepBadge(n),
            const SizedBox(width: 10),
            Text(
              title,
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kBbsInk),
            ),
          ],
        ),
        const SizedBox(height: 4),
        Text(subtitle, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
        const SizedBox(height: 14),
        child,
      ],
    ),
  );

  Widget _dropZone() => InkWell(
    onTap: _pick,
    borderRadius: BorderRadius.circular(8),
    child: Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.symmetric(vertical: 18, horizontal: 16),
      decoration: BoxDecoration(
        color: _dragOver ? kBbsFlagBg : kBbsHead,
        border: Border.all(color: _dragOver ? kBbsAccent : kBbsLine, width: 2),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.file_download_outlined, color: _dragOver ? kBbsAccent : kBbsMuted),
          const SizedBox(width: 10),
          Flexible(
            child: Text(
              _dragOver ? 'Drop to upload' : 'Drop DWG files here, or click to choose — several at a time',
              style: TextStyle(color: _dragOver ? kBbsAccent : kBbsMuted),
            ),
          ),
        ],
      ),
    ),
  );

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
                        if (d.status == 'done')
                          d.bbsRunId != null || d.membersFound > 0
                              ? '${d.membersFound} member${d.membersFound == 1 ? '' : 's'} found'
                                    '${d.bbsWeightKg > 0 ? ' · ${(d.bbsWeightKg / 1000).toStringAsFixed(2)} t in the BBS' : ''}'
                              : 'No members found',
                        if (d.floor != null) 'Floor ${d.floor}',
                        if (d.fromRegister) 'from Drawing Register',
                        if (_expert && d.dwgVersion != null) d.dwgVersion == 'DXF' ? 'DXF' : 'AutoCAD ${d.dwgVersion}',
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
                      Text(_plainStatus(d.status), style: const TextStyle(fontSize: 13, color: kBbsMuted)),
                      const SizedBox(height: 4),
                      LinearProgressIndicator(value: d.progress / 100, color: kBbsAccent, backgroundColor: kBbsLine),
                    ],
                  ),
                )
              else
                d.status == 'done'
                    ? const Icon(Icons.check_circle, color: Color(0xFF2E7D32), size: 20)
                    : const Icon(Icons.error_outline, color: kBbsError, size: 20),
              const SizedBox(width: 8),
              if (d.status == 'failed') TextButton(onPressed: () => _retry(d), child: const Text('Try again')),
              if (d.status == 'done') TextButton(onPressed: () => _retry(d), child: const Text('Read again')),
              if (d.status == 'done' && _expert)
                TextButton(onPressed: () => _toggle(d), child: Text(open ? 'Hide sheets' : 'Sheets')),
            ],
          ),
          if (d.error != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(d.error!, style: const TextStyle(color: kBbsError, fontSize: 13)),
            ),
          if (d.claudeCalls > 0 && (_expert || _details.contains(d.id)))
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                'Read by Claude · ${d.claudeCalls} sheet call(s) · USD ${d.claudeCost.toStringAsFixed(2)}',
                style: const TextStyle(color: kBbsMuted, fontSize: 13),
              ),
            ),
          if (d.bbsRunId != null && _expert) _bbsLine(d),
          if (d.warnings.any(_info))
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: () => setState(() => _details.contains(d.id) ? _details.remove(d.id) : _details.add(d.id)),
                child: Text(_details.contains(d.id) ? 'Hide details' : 'Details'),
              ),
            ),
          for (final w in d.warnings.where((w) => !_info(w) || _details.contains(d.id)))
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Wrap(
                crossAxisAlignment: WrapCrossAlignment.center,
                spacing: 8,
                children: [
                  Text(
                    '${_info(w) ? 'ℹ' : '⚠'} ${w['message']}',
                    style: TextStyle(color: _info(w) ? kBbsMuted : kBbsAccent, fontSize: 13),
                  ),
                  if (w['code'] == 'notes' && AuthService.instance.isAdmin)
                    TextButton(onPressed: () => _applyNotes(d), child: const Text('Apply to project settings')),
                ],
              ),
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

/// Pick DWG revisions from the project's Drawing Register.
class _RegisterPicker extends StatefulWidget {
  final List<Json> items;
  const _RegisterPicker({required this.items});

  @override
  State<_RegisterPicker> createState() => _RegisterPickerState();
}

class _RegisterPickerState extends State<_RegisterPicker> {
  final Set<int> _chosen = {};
  bool _old = false; // show superseded revisions

  @override
  Widget build(BuildContext context) {
    final shown = widget.items.where((x) => _old || x['current'] == true).toList();
    return AlertDialog(
      title: const Text('Pick from the Drawing Register'),
      content: SizedBox(
        width: 620,
        child: widget.items.isEmpty
            ? const Text(
                'This project has no DWG files in the Drawing Register yet.',
                style: TextStyle(color: kBbsMuted),
              )
            : Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Checkbox(value: _old, onChanged: (v) => setState(() => _old = v ?? false)),
                      const Text('Show superseded revisions'),
                    ],
                  ),
                  Flexible(
                    child: ListView(
                      shrinkWrap: true,
                      children: [
                        for (final x in shown)
                          CheckboxListTile(
                            dense: true,
                            value: x['imported'] == true || _chosen.contains(x['revision_id']),
                            onChanged: x['imported'] == true
                                ? null
                                : (v) => setState(
                                    () => v == true
                                        ? _chosen.add(x['revision_id'] as int)
                                        : _chosen.remove(x['revision_id'] as int),
                                  ),
                            title: Text('${x['number']} ${x['rev']} — ${x['title']}'),
                            subtitle: Text(
                              [
                                '${x['filename']}',
                                if (x['current'] != true) 'superseded',
                                if (x['imported'] == true) 'already read',
                              ].join(' · '),
                            ),
                          ),
                      ],
                    ),
                  ),
                ],
              ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
          onPressed: _chosen.isEmpty ? null : () => Navigator.pop(context, _chosen.toList()),
          child: Text('Read ${_chosen.length} drawing(s)'),
        ),
      ],
    );
  }
}
