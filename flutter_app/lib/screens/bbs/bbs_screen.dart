import 'dart:async';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/bbs_api.dart';
import '../../services/download_service.dart' show downloadFileOnWeb;
import '../../services/project_api.dart';
import 'bbs_common.dart';
import 'bbs_file_drop.dart';

/// Bar Bending Schedule: pick the project, drop in the structural drawings (DWG or DXF), say which floor,
/// and download the BBS as Excel. Claude reads the drawings; the cut lengths, laps and weights are
/// worked out in code. Anything uncertain is listed on the workbook's "Review Items" sheet.
class BbsScreen extends StatefulWidget {
  const BbsScreen({super.key});

  @override
  State<BbsScreen> createState() => _BbsScreenState();
}

class _BbsScreenState extends State<BbsScreen> {
  List<Project> _projects = [];
  Project? _project;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final projects = await ProjectApi.listProjects();
      if (!mounted) return;
      setState(() {
        _projects = projects;
        if (_projects.length == 1) _project = _projects.first;
      });
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final project = _project;
    return Container(
      color: Colors.white,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 20, 24, 0),
            child: Wrap(
              spacing: 16,
              runSpacing: 12,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                const Text(
                  'Bar Bending Schedule',
                  style: TextStyle(fontSize: 22, fontWeight: FontWeight.w700, color: kBbsInk),
                ),
                SizedBox(
                  width: 320,
                  child: DropdownButtonFormField<int>(
                    initialValue: project?.id,
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: 'Project',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                    items: [
                      for (final p in _projects)
                        DropdownMenuItem(value: p.id, child: Text(p.code == null ? p.name : '${p.name} (${p.code})')),
                    ],
                    onChanged: (id) => setState(() => _project = _projects.firstWhere((p) => p.id == id)),
                  ),
                ),
              ],
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 12, 24, 0),
              child: ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
            ),
          const SizedBox(height: 8),
          Expanded(
            child: project == null
                ? const Center(
                    child: Text('Choose a project to start.', style: TextStyle(color: kBbsMuted, fontSize: 15)),
                  )
                : BbsRunPanel(key: ValueKey('p${project.id}'), project: project),
          ),
        ],
      ),
    );
  }
}

/// Upload DWG / DXF files, a few options, run, and the project's earlier runs with their downloads.
class BbsRunPanel extends StatefulWidget {
  final Project project;
  const BbsRunPanel({super.key, required this.project});

  @override
  State<BbsRunPanel> createState() => _BbsRunPanelState();
}

class _BbsRunPanelState extends State<BbsRunPanel> {
  final List<PlatformFile> _files = [];
  bool _dragOver = false;
  late final WindowFileDrop _drop = WindowFileDrop(
    onHover: (over) {
      if (mounted && over != _dragOver) setState(() => _dragOver = over);
    },
    onFiles: _addFiles,
  );

  final _titleFilter = TextEditingController();
  final _columnBand = TextEditingController();
  final _subtitle = TextEditingController();
  final _floorHeight = TextEditingController(text: '3200');
  static const _elementChips = [
    ('beams', 'Beams'),
    ('slab', 'Slab'),
    ('columns', 'Columns'),
    ('raft', 'Raft'),
    ('pedestals', 'Pedestals'),
    ('footings', 'Footings'),
    ('others', 'Other members'),
  ];
  final Set<String> _elements = {for (final (k, _) in _elementChips) k};
  String _preset = 'gbpl_site';
  List<Json> _presets = const [
    {'name': 'gbpl_site', 'label': 'Site practice (GBPL)'},
    {'name': 'is_code_default', 'label': 'IS code defaults'},
  ];

  List<BbsJob> _jobs = [];
  bool _loading = true;
  bool _starting = false;
  String? _error;
  Timer? _poll;

  @override
  void initState() {
    super.initState();
    _drop.attach();
    _load();
    BbsApi.conventions().then((p) {
      if (mounted && p.isNotEmpty) setState(() => _presets = p);
    }).catchError((_) {});
  }

  @override
  void dispose() {
    _poll?.cancel();
    _drop.detach();
    for (final c in [_titleFilter, _columnBand, _subtitle, _floorHeight]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final jobs = await BbsApi.jobs(widget.project.id);
      if (!mounted) return;
      setState(() {
        _jobs = jobs;
        _loading = false;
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

  void _schedulePoll() {
    _poll?.cancel();
    if (_jobs.any((j) => j.isBusy)) _poll = Timer(const Duration(seconds: 2), _load);
  }

  void _addFiles(List<PlatformFile> files) {
    final dxf = files.where((f) {
      final n = f.name.toLowerCase();
      return n.endsWith('.dxf') || n.endsWith('.dwg');
    }).toList();
    final skipped = files.length - dxf.length;
    setState(() {
      for (final f in dxf) {
        _files.removeWhere((x) => x.name == f.name);
        _files.add(f);
      }
      _error = skipped > 0 ? 'Only .dxf and .dwg drawings can be read.' : null;
    });
  }

  Future<void> _pick() async {
    final r = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['dxf', 'dwg'],
      allowMultiple: true,
      withData: true,
    );
    if (r != null) _addFiles(r.files);
  }

  Future<void> _start() async {
    if (_files.isEmpty || _elements.isEmpty) return;
    final height = double.tryParse(_floorHeight.text.trim());
    final options = <String, dynamic>{
      'elements': [for (final (e, _) in _elementChips) if (_elements.contains(e)) e],
      'conventions_preset': _preset,
      if (height != null && height > 0) 'conventions': {'floor_height_mm': height},
      if (_titleFilter.text.trim().isNotEmpty) 'title_filter': RegExp.escape(_titleFilter.text.trim()),
      if (_columnBand.text.trim().isNotEmpty) 'column_band': _columnBand.text.trim(),
      if (_subtitle.text.trim().isNotEmpty) 'subtitle': _subtitle.text.trim().toUpperCase(),
    };
    setState(() {
      _starting = true;
      _error = null;
    });
    try {
      final job = await BbsApi.start(widget.project.id, _files, options);
      if (!mounted) return;
      setState(() {
        _files.clear();
        _jobs = [job, ..._jobs.where((j) => j.id != job.id)];
      });
      _schedulePoll();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  Future<void> _download(Future<(Uint8List, String)> Function() load, String mime) async {
    try {
      final (bytes, name) = await load();
      downloadFileOnWeb(bytes, name, mime: mime);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _delete(BbsJob job) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete this BBS?'),
        content: const Text('The uploaded drawings and the Excel file of this run are removed.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Delete')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await BbsApi.deleteJob(job.id);
      if (mounted) setState(() => _jobs.removeWhere((j) => j.id == job.id));
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final archived = widget.project.status != 'active';
    return ListView(
      padding: const EdgeInsets.fromLTRB(24, 8, 24, 32),
      children: [
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        if (!archived) ...[
          const SectionTitle(
            'New BBS',
            subtitle: 'Add the drawings (DWG or DXF): beam details, slab reinforcement, framing plan and the column '
                'schedule for a floor, or the raft / footing plans and details for the foundation. '
                'Several files can go in one run.',
          ),
          _dropZone(),
          if (_files.isNotEmpty) _fileList(),
          const SizedBox(height: 16),
          _optionsForm(),
          const SizedBox(height: 16),
          Row(
            children: [
              FilledButton.icon(
                onPressed: _files.isEmpty || _elements.isEmpty || _starting ? null : _start,
                icon: _starting
                    ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                    : const Icon(Icons.play_arrow),
                label: Text(_starting ? 'Uploading…' : 'Generate BBS'),
              ),
              const SizedBox(width: 12),
              const Flexible(
                child: Text(
                  'Large drawings take several minutes. You can leave this page; the run carries on.',
                  style: TextStyle(color: kBbsMuted, fontSize: 13),
                ),
              ),
            ],
          ),
          const SizedBox(height: 32),
        ] else
          const Padding(
            padding: EdgeInsets.only(bottom: 16),
            child: Text('This project is archived: earlier BBS runs can be downloaded, new ones cannot be made.',
                style: TextStyle(color: kBbsMuted)),
          ),
        const SectionTitle('BBS runs'),
        if (_loading)
          const Padding(padding: EdgeInsets.all(24), child: Center(child: CircularProgressIndicator()))
        else if (_jobs.isEmpty)
          const Text('No BBS made for this project yet.', style: TextStyle(color: kBbsMuted))
        else
          for (final j in _jobs) _jobCard(j),
      ],
    );
  }

  Widget _dropZone() => InkWell(
    onTap: _pick,
    borderRadius: BorderRadius.circular(8),
    child: Container(
      padding: const EdgeInsets.symmetric(vertical: 22, horizontal: 16),
      decoration: BoxDecoration(
        color: _dragOver ? kBbsFlagBg : kBbsHead,
        border: Border.all(color: _dragOver ? kBbsAccent : kBbsLine, width: 2),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          Icon(Icons.upload_file, color: _dragOver ? kBbsAccent : kBbsMuted),
          const SizedBox(width: 10),
          Flexible(
            child: Text(
              _dragOver ? 'Drop the drawings here' : 'Drop DWG or DXF files here, or click to choose',
              style: TextStyle(color: _dragOver ? kBbsAccent : kBbsMuted, fontSize: 15),
            ),
          ),
        ],
      ),
    ),
  );

  Widget _fileList() => Padding(
    padding: const EdgeInsets.only(top: 10),
    child: Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        for (final f in _files)
          InputChip(
            avatar: const Icon(Icons.description_outlined, size: 18),
            label: Text('${f.name}  (${fmtNum(f.size / (1024 * 1024), dp: 1)} MB)'),
            onDeleted: () => setState(() => _files.remove(f)),
          ),
      ],
    ),
  );

  Widget _field(TextEditingController c, String label, String hint, {double width = 300, bool number = false}) =>
      SizedBox(
        width: width,
        child: TextField(
          controller: c,
          keyboardType: number ? TextInputType.number : TextInputType.text,
          decoration: InputDecoration(
            labelText: label,
            hintText: hint,
            border: const OutlineInputBorder(),
            isDense: true,
          ),
        ),
      );

  Widget _optionsForm() => Wrap(
    spacing: 16,
    runSpacing: 16,
    crossAxisAlignment: WrapCrossAlignment.center,
    children: [
      _field(_titleFilter, 'Floor (as in the sheet titles)', 'e.g. SEVENTH FLOOR; empty for foundations'),
      _field(_columnBand, 'Column storey', 'e.g. 6th floor (band 5TH TO 7TH FLOOR)', width: 320),
      _field(_floorHeight, 'Floor height (mm)', '3200', width: 150, number: true),
      SizedBox(
        width: 230,
        child: DropdownButtonFormField<String>(
          initialValue: _preset,
          isExpanded: true,
          decoration: const InputDecoration(labelText: 'Laps & ties', border: OutlineInputBorder(), isDense: true),
          items: [
            for (final p in _presets)
              DropdownMenuItem(value: p['name'] as String, child: Text((p['label'] ?? p['name']) as String)),
          ],
          onChanged: (v) => setState(() => _preset = v ?? _preset),
        ),
      ),
      _field(_subtitle, 'Heading on the sheets (optional)', 'e.g. 6TH FLOOR ROOF BEAMS & SLAB', width: 340),
      Wrap(
        spacing: 8,
        children: [
          for (final (key, label) in _elementChips)
            FilterChip(
              label: Text(label),
              selected: _elements.contains(key),
              onSelected: (on) => setState(() => on ? _elements.add(key) : _elements.remove(key)),
            ),
        ],
      ),
    ],
  );

  Widget _jobCard(BbsJob j) {
    final opts = j.options;
    final what = [
      if ((opts['title_filter'] as String?)?.isNotEmpty ?? false) (opts['title_filter'] as String).replaceAll('\\', ''),
      ...((opts['elements'] as List?) ?? const []).map((e) => '$e'),
    ].join(' · ');
    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(border: Border.all(color: kBbsLine), borderRadius: BorderRadius.circular(6)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              StatusChip(j.status),
              const SizedBox(width: 12),
              Expanded(
                child: Text(
                  j.files.join(', '),
                  style: const TextStyle(fontWeight: FontWeight.w600, color: kBbsInk),
                  overflow: TextOverflow.ellipsis,
                ),
              ),
              if (!j.isBusy)
                IconButton(
                  tooltip: 'Delete',
                  icon: const Icon(Icons.delete_outline, size: 20),
                  onPressed: () => _delete(j),
                ),
            ],
          ),
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              [what, '${fmtDateTime(j.createdAt)} · ${j.createdBy}'].where((t) => t.isNotEmpty).join('  ·  '),
              style: const TextStyle(color: kBbsMuted, fontSize: 13),
            ),
          ),
          if (j.isBusy) ...[
            const SizedBox(height: 12),
            LinearProgressIndicator(value: j.status == 'queued' ? null : j.progress, color: kBbsAccent),
            const SizedBox(height: 6),
            Text(j.message, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
          ],
          if (j.isFailed)
            Padding(
              padding: const EdgeInsets.only(top: 10),
              child: Text(j.error ?? 'Failed', style: const TextStyle(color: kBbsError)),
            ),
          if (j.isDone) ...[const SizedBox(height: 12), _result(j)],
        ],
      ),
    );
  }

  Widget _result(BbsJob j) {
    final totals = j.totalsKg;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Wrap(
          spacing: 28,
          runSpacing: 8,
          children: [
            _stat('Total steel', '${j.totalMt.toStringAsFixed(3)} MT'),
            for (final e in totals.entries) _stat(_label(e.key), '${fmtNum(e.value['total'] ?? 0, dp: 1)} kg'),
            _stat('Members', '${j.members}'),
          ],
        ),
        if (j.reviewItems > 0)
          Padding(
            padding: const EdgeInsets.only(top: 10),
            child: Row(
              children: [
                const Icon(Icons.flag_outlined, size: 18, color: kBbsAccent),
                const SizedBox(width: 6),
                Flexible(
                  child: Text(
                    '${j.reviewItems} ${j.reviewItems == 1 ? 'item' : 'items'} to check on the "Review Items" sheet before issuing.',
                    style: const TextStyle(color: kBbsAccent),
                  ),
                ),
              ],
            ),
          ),
        const SizedBox(height: 12),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.icon(
              onPressed: () => _download(() => BbsApi.xlsx(j.id), kXlsx),
              icon: const Icon(Icons.download),
              label: const Text('Download Excel'),
            ),
            TextButton.icon(
              onPressed: () => _download(() => BbsApi.audit(j.id), 'application/zip'),
              icon: const Icon(Icons.inventory_2_outlined, size: 18),
              label: const Text('Reading log (zip)'),
            ),
          ],
        ),
      ],
    );
  }

  static const kXlsx = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

  String _label(String element) =>
      const {
        'beam': 'Beams',
        'slab': 'Slab',
        'column': 'Columns',
        'raft': 'Raft',
        'pedestal': 'Pedestals',
        'footing': 'Footings',
        'wall': 'Pits & walls',
        'other': 'Other members',
      }[element] ??
      element;

  Widget _stat(String label, String value) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(label, style: const TextStyle(color: kBbsMuted, fontSize: 12.5)),
      Text(value, style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w600, color: kBbsInk)),
    ],
  );
}
