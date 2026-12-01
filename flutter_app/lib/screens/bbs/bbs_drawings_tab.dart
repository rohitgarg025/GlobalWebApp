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
  const BbsDrawingsTab({super.key, required this.projectId, required this.catalog});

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
  final Set<int> _open = {}; // drawings whose BBS is shown
  final Set<int> _details = {}; // drawings whose reading notes are shown
  final Map<int, int> _versions = {}; // bumped when a drawing is read again, so its BBS reloads
  bool _first = true;
  bool _projectOpen = true;
  String? _method; // admins can choose how new drawings are read (A/B testing); null = server default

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
      final finished = list.where((d) => wasWorking.contains(d.id) && !d.working).map((d) => d.id).toList();
      setState(() {
        _drawings = list;
        _loading = false;
        for (final id in finished) {
          _versions[id] = (_versions[id] ?? 0) + 1;
          _open.add(id); // a drawing that just finished shows its BBS straight away
        }
        if (_first) {
          final latest = list.where((d) => d.status == 'done').firstOrNull;
          if (latest != null) _open.add(latest.id);
          _first = false;
        }
      });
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
      final up = await BbsApi.upload(widget.projectId, ok, _floor.text, method: _method);
      _reportReused(up);
      await _load();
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
      final up = await BbsApi.fromRegister(widget.projectId, ids, _floor.text, method: _method);
      _reportReused(up);
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _sending.remove(label));
    }
  }

  // technical notes (what Claude assumed, how the drawing was split) sit behind "Details"
  static bool _info(Json w) =>
      const {'claude', 'read', 'audit', 'proxy', 'waiting', 'engine', 'notes'}.contains(w['code']);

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
                  if (AuthService.instance.isAdmin)
                    SizedBox(
                      width: 230,
                      child: DropdownButtonFormField<String?>(
                        initialValue: _method,
                        isDense: true,
                        decoration: const InputDecoration(
                          labelText: 'Reading method (admin)',
                          isDense: true,
                          border: OutlineInputBorder(),
                        ),
                        items: const [
                          DropdownMenuItem(value: null, child: Text('Default')),
                          DropdownMenuItem(value: 'cluster', child: Text('New — by drawing detail')),
                          DropdownMenuItem(value: 'standard', child: Text('Standard')),
                        ],
                        onChanged: (v) => setState(() => _method = v),
                      ),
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
          'Drawings and their BBS',
          'Each drawing is read on its own: its BBS, the specs read from it, the assumptions made and the details '
              'missing appear under it.',
          _loading
              ? const Padding(
                  padding: EdgeInsets.all(16),
                  child: Center(child: CircularProgressIndicator()),
                )
              : _drawings.isEmpty
              ? const Text('No drawings yet.', style: TextStyle(color: kBbsMuted))
              : Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (_drawings.where((d) => d.status == 'done').length >= 2) _projectCard(),
                    for (final d in _drawings) _drawingRow(d),
                  ],
                ),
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

  /// One BBS for all the project's drawings: a beam's span from the framing plan and its bars from
  /// the detail sheet are one member; each member is calculated with its own drawing's specs.
  Widget _projectCard() {
    final done = _drawings.where((d) => d.status == 'done').length;
    final version = _versions.values.fold<int>(0, (a, b) => a + b);
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: Colors.white,
        border: Border.all(color: kBbsAccent),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'All $done drawings together — one BBS',
                      style: const TextStyle(fontWeight: FontWeight.w700, color: kBbsInk, fontSize: 15),
                    ),
                    const Text(
                      'Members detailed across several drawings are combined (e.g. span from the framing plan, bars '
                      'from the beam details).',
                      style: TextStyle(color: kBbsMuted, fontSize: 13),
                    ),
                  ],
                ),
              ),
              FilledButton.tonal(
                onPressed: () => setState(() => _projectOpen = !_projectOpen),
                child: Text(_projectOpen ? 'Hide' : 'Show BBS'),
              ),
            ],
          ),
          if (_projectOpen) ...[
            const SizedBox(height: 12),
            BbsDrawingResult(
              drawingId: widget.projectId,
              projectId: widget.projectId,
              catalog: widget.catalog,
              version: version,
              onUpload: _pick,
              loader: BbsApi.projectResult,
              download: BbsApi.projectXlsx,
              issue: BbsApi.issueProject,
              wholeProject: true,
            ),
          ],
        ],
      ),
    );
  }

  Widget _drawingRow(BbsDrawing d) {
    final open = _open.contains(d.id);
    final t = d.bbsWeightKg / 1000;
    final visible = d.warnings.where((w) => !_info(w) || _details.contains(d.id)).toList();
    return Container(
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: kBbsLine)),
      ),
      padding: const EdgeInsets.symmetric(vertical: 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      d.filename,
                      style: const TextStyle(fontWeight: FontWeight.w600, color: kBbsInk, fontSize: 15),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      [
                        if (d.status == 'done')
                          d.membersFound > 0
                              ? '${d.membersFound} member${d.membersFound == 1 ? '' : 's'} found'
                                    '${t > 0 ? ' · ${t.toStringAsFixed(t < 10 ? 2 : 1)} t steel in the BBS' : ''}'
                              : 'No members found',
                        if (d.floor != null) 'Floor ${d.floor}',
                        if (d.fromRegister) 'from Drawing Register',
                        '${d.uploadedBy ?? ''} ${fmtDate(d.createdAt)}'.trim(),
                      ].join(' · '),
                      style: const TextStyle(color: kBbsMuted, fontSize: 13),
                    ),
                  ],
                ),
              ),
              if (d.working)
                SizedBox(
                  width: 200,
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Text(_plainStatus(d.status), style: const TextStyle(fontSize: 13, color: kBbsMuted)),
                      const SizedBox(height: 4),
                      LinearProgressIndicator(value: d.progress / 100, color: kBbsAccent, backgroundColor: kBbsLine),
                    ],
                  ),
                )
              else ...[
                if (d.status == 'done')
                  FilledButton.tonal(
                    onPressed: () => setState(() => open ? _open.remove(d.id) : _open.add(d.id)),
                    child: Text(open ? 'Hide BBS' : 'Show BBS'),
                  )
                else
                  const Icon(Icons.error_outline, color: kBbsError, size: 20),
                const SizedBox(width: 8),
                if (d.status == 'failed') TextButton(onPressed: () => _retry(d), child: const Text('Try again')),
                if (d.status == 'done') TextButton(onPressed: () => _retry(d), child: const Text('Read again')),
              ],
            ],
          ),
          if (d.error != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(d.error!, style: const TextStyle(color: kBbsError, fontSize: 13)),
            ),
          if (open && d.status == 'done')
            Container(
              margin: const EdgeInsets.only(top: 12),
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: kBbsHead,
                border: Border.all(color: kBbsLine),
                borderRadius: BorderRadius.circular(8),
              ),
              child: BbsDrawingResult(
                drawingId: d.id,
                projectId: widget.projectId,
                catalog: widget.catalog,
                version: _versions[d.id] ?? 0,
                onUpload: _pick,
              ),
            ),
          if (d.warnings.any(_info) || d.claudeCalls > 0)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: () => setState(() => _details.contains(d.id) ? _details.remove(d.id) : _details.add(d.id)),
                child: Text(_details.contains(d.id) ? 'Hide reading notes' : 'How it was read'),
              ),
            ),
          if (d.claudeCalls > 0 && _details.contains(d.id))
            Text(
              '${d.readMethod == 'cluster' ? 'Read by drawing detail' : 'Read (standard method)'} · '
              '${d.claudeCalls} Claude call(s) · USD ${d.claudeCost.toStringAsFixed(2)}',
              style: const TextStyle(color: kBbsMuted, fontSize: 13),
            ),
          for (final w in visible)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '${_info(w) ? 'ℹ' : '⚠'} ${w['message']}',
                style: TextStyle(color: _info(w) ? kBbsMuted : kBbsAccent, fontSize: 13),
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
