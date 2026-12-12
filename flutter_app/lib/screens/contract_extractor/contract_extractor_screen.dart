import 'dart:async';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../services/contract_api.dart';
import '../../services/download_service.dart' show downloadFileOnWeb;
import '../bbs/bbs_common.dart' show fmtDateTime, fmtNum;
import '../bbs/bbs_file_drop.dart';

// Same look as the other modules (Drawing Register): grey page, white header bar, white cards.
const Color _kAccent = Color(0xFF0066CC);
const Color _kInk = Color(0xFF171A1C);
const Color _kMuted = Color(0xFF5B6168);
const Color _kLine = Color(0xFFDDE0DA);
const Color _kRowLine = Color(0xFFECEEEA);
const Color _kChipTrack = Color(0xFFF0F1EE);
const Color _kHeadBg = Color(0xFFFAFAF8);
const Color _kPage = Color(0xFFF3F4F1);
const Color _kDropBg = Color(0xFFF5F8FC);
const Color _kError = Color(0xFFA21C1C);

/// Below this width the runs show as cards and the page uses phone spacing.
const double _kPhone = 700;

const Map<String, String> _kCategoryName = {'tender': 'Tender', 'potential_project': 'Potential project'};

String _err(Object e) => e.toString().replaceFirst('Exception: ', '');

class _Pill extends StatelessWidget {
  final String text;
  final Color bg;
  final Color fg;
  const _Pill(this.text, this.bg, this.fg);

  @override
  Widget build(BuildContext context) => Container(
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
    decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(20)),
    child: Text(text, style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w600, color: fg)),
  );
}

Widget _statusPill(String status) => switch (status) {
  'done' => const _Pill('Done', Color(0xFFE8F5E9), Color(0xFF1B6B2F)),
  'failed' => const _Pill('Failed', Color(0xFFFBE7E3), _kError),
  'running' => const _Pill('Reading', Color(0xFFE6F0FA), _kAccent),
  _ => const _Pill('Queued', Color(0xFFE6F0FA), _kAccent),
};

/// Contract Management: upload a contract, work order or purchase order of any project (PDF, Word or a phone
/// photo) and get an Excel file of its key terms, each with the quote and page it was taken from. When a run
/// finishes the Excel downloads by itself and the user marks the document as a tender or a potential project.
/// Runs are listed in a sortable table (cards on a phone) that can show one type at a time.
class ContractExtractorScreen extends StatefulWidget {
  const ContractExtractorScreen({super.key});

  @override
  State<ContractExtractorScreen> createState() => _ContractExtractorScreenState();
}

class _ContractExtractorScreenState extends State<ContractExtractorScreen> {
  PlatformFile? _file;
  bool _dragOver = false;
  late final WindowFileDrop _drop = WindowFileDrop(
    onHover: (over) {
      if (mounted && over != _dragOver) setState(() => _dragOver = over);
    },
    onFiles: (files) => _setFile(files.first),
  );

  /// Claude when the server has it, otherwise the private AI. No switch on screen.
  String _engine = 'claude';
  bool _engineReady = true;

  List<ContractJob> _jobs = [];
  final Set<String> _autoDownload = {}; // runs started here: their Excel downloads when they finish
  final List<ContractJob> _toAsk = []; // finished runs waiting for "tender or potential project?"
  bool _asking = false;
  bool _loading = true;
  bool _starting = false;
  String? _error;
  Timer? _poll;

  String? _show; // null = all, or 'tender' / 'potential_project'
  int _sortColumn = 3; // 0 document, 1 type, 2 status, 3 date
  bool _sortAscending = false;

  @override
  void initState() {
    super.initState();
    _drop.attach();
    _load();
    ContractApi.engines().then((e) {
      if (!mounted) return;
      bool ok(String k) => e[k] is Map && (e[k] as Map)['available'] == true;
      setState(() {
        _engine = ok('claude') ? 'claude' : 'rag';
        _engineReady = ok('claude') || ok('rag');
      });
    }).catchError((_) {});
  }

  @override
  void dispose() {
    _poll?.cancel();
    _drop.detach();
    super.dispose();
  }

  // ── data ──────────────────────────────────────────────────────────────────

  Future<void> _load() async {
    try {
      final jobs = await ContractApi.jobs();
      if (!mounted) return;
      setState(() {
        _jobs = jobs;
        _loading = false;
      });
      for (final j in jobs.where((j) => !j.isBusy && _autoDownload.contains(j.id))) {
        _autoDownload.remove(j.id);
        if (j.isDone) {
          _download(j);
          if (j.category == null) _toAsk.add(j);
        }
      }
      _askNext();
      _schedulePoll();
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = _err(e);
          _loading = false;
        });
      }
    }
  }

  void _schedulePoll() {
    _poll?.cancel();
    if (_jobs.any((j) => j.isBusy)) _poll = Timer(const Duration(seconds: 2), _load);
  }

  void _setFile(PlatformFile f) {
    final ext = f.name.contains('.') ? f.name.split('.').last.toLowerCase() : '';
    setState(() {
      if (ContractApi.extensions.contains(ext)) {
        _file = f;
        _error = null;
      } else {
        _error = '${f.name}: use a PDF, a Word file (.docx) or a photo (JPG, PNG, HEIC).';
      }
    });
  }

  Future<void> _pick() async {
    final r = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ContractApi.extensions,
      withData: true,
    );
    if (r != null && r.files.isNotEmpty) _setFile(r.files.first);
  }

  Future<void> _start() async {
    final file = _file;
    if (file == null) return;
    setState(() {
      _starting = true;
      _error = null;
    });
    try {
      final job = await ContractApi.start(file, _engine);
      if (!mounted) return;
      _autoDownload.add(job.id);
      setState(() {
        _file = null;
        _jobs = [job, ..._jobs.where((j) => j.id != job.id)];
      });
      _schedulePoll();
    } catch (e) {
      if (mounted) setState(() => _error = _err(e));
    } finally {
      if (mounted) setState(() => _starting = false);
    }
  }

  Future<void> _download(ContractJob j) async {
    try {
      final (bytes, name) = await ContractApi.excel(j.id);
      downloadFileOnWeb(bytes, name);
    } catch (e) {
      if (mounted) setState(() => _error = _err(e));
    }
  }

  Future<void> _delete(ContractJob job) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Delete this run?'),
        content: Text('${job.fileName}\n\nThe uploaded document and its Excel file are removed.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: _kError),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Delete'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ContractApi.deleteJob(job.id);
      if (mounted) setState(() => _jobs.removeWhere((j) => j.id == job.id));
    } catch (e) {
      if (mounted) setState(() => _error = _err(e));
    }
  }

  /// One dialog at a time: is this finished document a tender or a potential project?
  Future<void> _askNext() async {
    if (_asking || _toAsk.isEmpty || !mounted) return;
    _asking = true;
    final job = _toAsk.removeAt(0);
    final choice = await showDialog<String>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        title: const Text('Is this a tender or a potential project?'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(job.fileName, style: const TextStyle(fontWeight: FontWeight.w600, color: _kInk)),
            const SizedBox(height: 8),
            const Text('The Excel file has been downloaded. You can change this later in Your runs.',
                style: TextStyle(color: _kMuted, fontSize: 13)),
          ],
        ),
        actionsOverflowButtonSpacing: 8,
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Decide later')),
          OutlinedButton(
            onPressed: () => Navigator.pop(ctx, 'potential_project'),
            child: const Text('Potential project'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(backgroundColor: _kAccent),
            onPressed: () => Navigator.pop(ctx, 'tender'),
            child: const Text('Tender'),
          ),
        ],
      ),
    );
    if (choice != null) await _setCategory(job, choice);
    _asking = false;
    _askNext();
  }

  Future<void> _setCategory(ContractJob job, String? category) async {
    try {
      final updated = await ContractApi.setCategory(job.id, category);
      if (!mounted) return;
      setState(() => _jobs = [for (final j in _jobs) j.id == job.id ? updated : j]);
    } catch (e) {
      if (mounted) setState(() => _error = _err(e));
    }
  }

  /// The runs shown: filtered by type, then sorted by the chosen column.
  List<ContractJob> get _visible {
    final rows = _jobs.where((j) => _show == null || j.category == _show).toList();
    int cmp(ContractJob a, ContractJob b) => switch (_sortColumn) {
      0 => a.fileName.toLowerCase().compareTo(b.fileName.toLowerCase()),
      1 => (_kCategoryName[a.category] ?? '~').compareTo(_kCategoryName[b.category] ?? '~'),
      2 => a.status.compareTo(b.status),
      _ => a.createdAt.compareTo(b.createdAt),
    };
    rows.sort((a, b) => _sortAscending ? cmp(a, b) : cmp(b, a));
    return rows;
  }

  void _sortBy(int column) => setState(() {
    if (_sortColumn == column) {
      _sortAscending = !_sortAscending;
    } else {
      _sortColumn = column;
      _sortAscending = column != 3; // dates newest first, text A→Z
    }
  });

  // ── layout ────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    return Container(
      color: _kPage,
      child: LayoutBuilder(builder: (context, c) {
        final phone = c.maxWidth < _kPhone;
        final pad = phone ? 16.0 : 24.0;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _header(pad),
            Expanded(
              child: SingleChildScrollView(
                padding: EdgeInsets.fromLTRB(pad, phone ? 16 : 20, pad, 48 + MediaQuery.paddingOf(context).bottom),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    if (_error != null) ...[_errorBanner(), const SizedBox(height: 16)],
                    _uploadCard(phone),
                    SizedBox(height: phone ? 20 : 24),
                    _runsCard(phone),
                  ],
                ),
              ),
            ),
          ],
        );
      }),
    );
  }

  Widget _header(double pad) => Container(
    color: Colors.white,
    padding: EdgeInsets.fromLTRB(pad, 16, pad, 16),
    child: Row(
      children: [
        Container(
          padding: const EdgeInsets.all(8),
          decoration: BoxDecoration(
            color: _kAccent.withValues(alpha: 0.1),
            borderRadius: BorderRadius.circular(8),
          ),
          child: const Icon(Icons.fact_check, color: _kAccent, size: 22),
        ),
        const SizedBox(width: 12),
        const Flexible(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Contract Management',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: _kInk)),
              Text('Contracts, work orders and purchase orders as Excel',
                  overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: _kMuted)),
            ],
          ),
        ),
      ],
    ),
  );

  Widget _errorBanner() => Container(
    padding: const EdgeInsets.fromLTRB(14, 10, 4, 10),
    decoration: BoxDecoration(
      color: const Color(0xFFFBE7E3),
      borderRadius: BorderRadius.circular(12),
      border: Border.all(color: const Color(0xFFF2C4BC)),
    ),
    child: Row(
      children: [
        const Icon(Icons.error_outline, color: _kError, size: 20),
        const SizedBox(width: 10),
        Expanded(child: Text(_error!, style: const TextStyle(color: _kError))),
        IconButton(
          tooltip: 'Close',
          icon: const Icon(Icons.close, size: 18, color: _kError),
          onPressed: () => setState(() => _error = null),
        ),
      ],
    ),
  );

  // ── upload ────────────────────────────────────────────────────────────────

  Widget _uploadCard(bool phone) {
    final f = _file;
    final canStart = f != null && !_starting && _engineReady;
    final button = FilledButton.icon(
      style: FilledButton.styleFrom(
        backgroundColor: _kAccent,
        minimumSize: Size(phone ? double.infinity : 180, 48),
        padding: const EdgeInsets.symmetric(horizontal: 22),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
      ),
      onPressed: canStart ? _start : null,
      icon: _starting
          ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
          : const Icon(Icons.table_view, size: 20),
      label: Text(_starting ? 'Uploading…' : 'Make Excel',
          style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600)),
    );
    const note = Text('Takes 1–5 minutes. The Excel downloads by itself when it is ready.',
        style: TextStyle(color: _kMuted, fontSize: 13));

    return _Card(
      padding: EdgeInsets.all(phone ? 16 : 20),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const Text(
            'Upload a contract, work order or purchase order of any project: PDF (typed or scanned), Word, '
            'or a photo from your phone.',
            style: TextStyle(fontSize: 14, color: _kInk, height: 1.4),
          ),
          const SizedBox(height: 16),
          _dropZone(f, phone),
          if (!_engineReady) ...[
            const SizedBox(height: 12),
            const Text('Contract reading is not set up on this server yet.', style: TextStyle(color: _kError)),
          ],
          const SizedBox(height: 16),
          if (phone) ...[button, const SizedBox(height: 10), note]
          else
            Row(children: [button, const SizedBox(width: 16), const Flexible(child: note)]),
        ],
      ),
    );
  }

  Widget _dropZone(PlatformFile? f, bool phone) {
    final active = _dragOver || f != null;
    return Material(
      color: _dragOver ? const Color(0xFFE6F0FA) : _kDropBg,
      borderRadius: BorderRadius.circular(12),
      child: InkWell(
        onTap: _pick,
        borderRadius: BorderRadius.circular(12),
        child: Container(
          constraints: BoxConstraints(minHeight: phone ? 170 : 210),
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: active ? _kAccent : const Color(0xFFC9D3E0), width: active ? 2 : 1.5),
          ),
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(color: _kAccent.withValues(alpha: 0.1), shape: BoxShape.circle),
                child: Icon(f == null ? Icons.upload_file : Icons.description, color: _kAccent, size: 32),
              ),
              const SizedBox(height: 14),
              if (f == null) ...[
                Text(
                  _dragOver ? 'Drop the document here' : (phone ? 'Tap to choose a document or photo' : 'Drop a document here'),
                  textAlign: TextAlign.center,
                  style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: _kInk),
                ),
                if (!phone && !_dragOver) ...[
                  const SizedBox(height: 4),
                  const Text('or click to choose', style: TextStyle(fontSize: 14, color: _kAccent)),
                ],
                const SizedBox(height: 8),
                const Text('PDF · Word (.docx) · JPG · PNG · HEIC · up to 150 MB',
                    textAlign: TextAlign.center, style: TextStyle(fontSize: 12.5, color: _kMuted)),
              ] else ...[
                Text(f.name,
                    textAlign: TextAlign.center,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600, color: _kInk)),
                const SizedBox(height: 4),
                Text('${fmtNum(f.size / (1024 * 1024), dp: 1)} MB', style: const TextStyle(color: _kMuted)),
                const SizedBox(height: 8),
                Wrap(
                  spacing: 8,
                  alignment: WrapAlignment.center,
                  children: [
                    TextButton.icon(
                      onPressed: _pick,
                      icon: const Icon(Icons.swap_horiz, size: 18),
                      label: const Text('Change'),
                    ),
                    TextButton.icon(
                      onPressed: () => setState(() => _file = null),
                      icon: const Icon(Icons.close, size: 18),
                      label: const Text('Remove'),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  // ── runs ──────────────────────────────────────────────────────────────────

  Widget _runsCard(bool phone) {
    int count(String? c) => _jobs.where((j) => c == null || j.category == c).length;
    final filter = _Segmented(
      options: {
        'all': 'All (${count(null)})',
        'tender': 'Tenders (${count('tender')})',
        // phone: three equal segments, so a shorter label
        'potential_project': '${phone ? 'Projects' : 'Potential projects'} (${count('potential_project')})',
      },
      value: _show ?? 'all',
      expand: phone,
      onChanged: (v) => setState(() => _show = v == 'all' ? null : v),
    );
    final rows = _visible;

    Widget body;
    if (_loading) {
      body = const Padding(
        padding: EdgeInsets.all(40),
        child: Center(child: CircularProgressIndicator(color: _kAccent)),
      );
    } else if (_jobs.isEmpty) {
      body = const _Empty(title: 'No documents read yet', subtitle: 'Upload one above to make your first Excel.');
    } else if (rows.isEmpty) {
      body = const _Empty(title: 'No runs of this type yet', subtitle: 'Choose All to see every run.');
    } else if (phone) {
      body = Column(children: [for (final j in rows) _runTile(j)]);
    } else {
      body = _table(rows);
    }

    return _Card(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: EdgeInsets.fromLTRB(phone ? 16 : 20, 16, phone ? 16 : 20, 16),
            child: phone
                ? Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Row(
                        children: [
                          const Expanded(
                            child: Text('Your runs',
                                style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: _kInk)),
                          ),
                          _sortMenu(),
                        ],
                      ),
                      const SizedBox(height: 12),
                      filter,
                    ],
                  )
                : Row(
                    children: [
                      const Text('Your runs', style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: _kInk)),
                      const Spacer(),
                      filter,
                    ],
                  ),
          ),
          const Divider(height: 1, color: _kRowLine),
          body,
        ],
      ),
    );
  }

  /// Phone: the table headers are not there to tap, so sorting is a menu.
  Widget _sortMenu() {
    const options = [(3, false, 'Newest first'), (3, true, 'Oldest first'), (0, true, 'Name A–Z'), (1, true, 'Type'), (2, true, 'Status')];
    return PopupMenuButton<int>(
      tooltip: 'Sort',
      onSelected: (i) => setState(() {
        _sortColumn = options[i].$1;
        _sortAscending = options[i].$2;
      }),
      itemBuilder: (_) => [
        for (final (i, o) in options.indexed)
          CheckedPopupMenuItem(
            value: i,
            checked: _sortColumn == o.$1 && _sortAscending == o.$2,
            child: Text(o.$3),
          ),
      ],
      child: const SizedBox(
        height: 44,
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.sort, size: 20, color: _kAccent),
            SizedBox(width: 6),
            Text('Sort', style: TextStyle(color: _kAccent, fontWeight: FontWeight.w600)),
          ],
        ),
      ),
    );
  }

  // Desktop table: fills the card's width; the document name takes the spare room.
  static const List<double?> _colWidth = [null, 190, 120, 170, 260, 112];
  static const double _kTableMin = 260 + 190 + 120 + 170 + 260 + 112;

  Widget _cell(int i, Widget child) {
    final padded = Padding(padding: const EdgeInsets.symmetric(horizontal: 12), child: child);
    final w = _colWidth[i];
    return w == null ? Expanded(child: padded) : SizedBox(width: w, child: padded);
  }

  Widget _table(List<ContractJob> rows) {
    Widget head(int i, String label, {int? sort}) {
      final on = sort != null && _sortColumn == sort;
      final text = Text(label,
          maxLines: 1,
          style: TextStyle(
              fontSize: 12, fontWeight: FontWeight.w600, color: on ? _kInk : _kMuted, letterSpacing: 0.6));
      return _cell(
        i,
        sort == null
            ? text
            : InkWell(
                onTap: () => _sortBy(sort),
                borderRadius: BorderRadius.circular(6),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Row(
                    children: [
                      Flexible(child: text),
                      const SizedBox(width: 4),
                      Icon(on ? (_sortAscending ? Icons.arrow_upward : Icons.arrow_downward) : Icons.unfold_more,
                          size: 14, color: on ? _kInk : _kMuted),
                    ],
                  ),
                ),
              ),
      );
    }

    return LayoutBuilder(builder: (context, c) {
      final width = c.maxWidth < _kTableMin ? _kTableMin : c.maxWidth;
      return SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        child: SizedBox(
          width: width,
          child: Column(
            children: [
              Container(
                color: _kHeadBg,
                padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 8),
                child: Row(children: [
                  head(0, 'DOCUMENT', sort: 0),
                  head(1, 'TYPE', sort: 1),
                  head(2, 'STATUS', sort: 2),
                  head(3, 'DATE', sort: 3),
                  head(4, 'RESULT'),
                  _cell(5, const Text('ACTIONS',
                      textAlign: TextAlign.right,
                      style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: _kMuted, letterSpacing: 0.6))),
                ]),
              ),
              for (final j in rows)
                Container(
                  padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 8),
                  decoration: const BoxDecoration(border: Border(top: BorderSide(color: _kRowLine))),
                  child: Row(children: [
                    _cell(0, Row(children: [
                      const Icon(Icons.description_outlined, size: 20, color: _kMuted),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Tooltip(
                          message: j.fileName,
                          child: Text(j.fileName,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: _kInk)),
                        ),
                      ),
                    ])),
                    _cell(1, Align(alignment: Alignment.centerLeft, child: _typeSelect(j))),
                    _cell(2, Align(alignment: Alignment.centerLeft, child: _statusCell(j))),
                    _cell(3, Text(fmtDateTime(j.createdAt), style: const TextStyle(fontSize: 13, color: _kInk))),
                    _cell(4, _resultText(j)),
                    _cell(5, Row(mainAxisAlignment: MainAxisAlignment.end, children: _actions(j))),
                  ]),
                ),
            ],
          ),
        ),
      );
    });
  }

  // Phone: one card per run, big touch targets.
  Widget _runTile(ContractJob j) => Container(
    padding: const EdgeInsets.fromLTRB(16, 14, 8, 12),
    decoration: const BoxDecoration(border: Border(bottom: BorderSide(color: _kRowLine))),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Text(j.fileName,
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w600, color: _kInk)),
              ),
            ),
            const SizedBox(width: 8),
            _statusCell(j),
            const SizedBox(width: 8),
          ],
        ),
        const SizedBox(height: 4),
        Text(fmtDateTime(j.createdAt), style: const TextStyle(fontSize: 13, color: _kMuted)),
        const SizedBox(height: 6),
        _resultText(j, lines: 2),
        const SizedBox(height: 6),
        Row(
          children: [
            _typeSelect(j),
            const Spacer(),
            ..._actions(j),
          ],
        ),
      ],
    ),
  );

  Widget _statusCell(ContractJob j) {
    if (!j.isBusy) {
      return j.isFailed ? Tooltip(message: j.error ?? 'Failed', child: _statusPill(j.status)) : _statusPill(j.status);
    }
    return SizedBox(
      width: 96,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          _statusPill(j.status),
          const SizedBox(height: 6),
          LinearProgressIndicator(
            value: j.status == 'queued' ? null : j.progress,
            color: _kAccent,
            backgroundColor: const Color(0xFFE6F0FA),
          ),
        ],
      ),
    );
  }

  Widget _resultText(ContractJob j, {int lines = 1}) => Text(
    j.isDone
        ? '${j.verified} verified · ${j.toCheck} to check · ${j.notFound} not found'
        : j.isFailed
            ? (j.error ?? 'Failed')
            : (j.message.isEmpty ? 'Waiting…' : j.message),
    maxLines: lines,
    overflow: TextOverflow.ellipsis,
    style: TextStyle(color: j.isFailed ? _kError : _kMuted, fontSize: 13),
  );

  /// Type of a run: tap to choose or change (Tender / Potential project).
  Widget _typeSelect(ContractJob j) {
    final name = _kCategoryName[j.category];
    final (bg, fg) = switch (j.category) {
      'tender' => (const Color(0xFFE6F0FA), _kAccent),
      'potential_project' => (const Color(0xFFF1E9FB), const Color(0xFF6B3FA0)),
      _ => (_kChipTrack, _kMuted),
    };
    return PopupMenuButton<String>(
      tooltip: 'Tender or potential project',
      onSelected: (c) => _setCategory(j, c),
      itemBuilder: (_) => [
        for (final e in _kCategoryName.entries)
          CheckedPopupMenuItem(value: e.key, checked: j.category == e.key, child: Text(e.value)),
      ],
      child: Container(
        constraints: const BoxConstraints(minHeight: 36),
        padding: const EdgeInsets.fromLTRB(12, 6, 8, 6),
        decoration: BoxDecoration(color: bg, borderRadius: BorderRadius.circular(18)),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(name ?? 'Set type', style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: fg)),
            Icon(Icons.arrow_drop_down, size: 20, color: fg),
          ],
        ),
      ),
    );
  }

  List<Widget> _actions(ContractJob j) => [
    if (j.isDone)
      IconButton(
        tooltip: 'Download Excel',
        icon: const Icon(Icons.download, color: _kAccent),
        constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
        onPressed: () => _download(j),
      ),
    if (!j.isBusy)
      IconButton(
        tooltip: 'Delete',
        icon: const Icon(Icons.delete_outline, color: _kMuted),
        constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
        onPressed: () => _delete(j),
      ),
  ];
}

// ── small widgets in the same style as the other modules ───────────────────────

class _Card extends StatelessWidget {
  final Widget child;
  final EdgeInsetsGeometry? padding;
  const _Card({required this.child, this.padding});

  @override
  Widget build(BuildContext context) => Container(
    padding: padding,
    clipBehavior: Clip.antiAlias,
    decoration: BoxDecoration(
      color: Colors.white,
      border: Border.all(color: _kLine),
      borderRadius: BorderRadius.circular(12),
    ),
    child: child,
  );
}

class _Segmented extends StatelessWidget {
  final Map<String, String> options; // value → label
  final String value;
  final ValueChanged<String> onChanged;
  final bool expand;

  const _Segmented({required this.options, required this.value, required this.onChanged, this.expand = false});

  @override
  Widget build(BuildContext context) {
    Widget seg(String key, String label) {
      final on = key == value;
      return Semantics(
        selected: on,
        button: true,
        child: InkWell(
          onTap: () => onChanged(key),
          borderRadius: BorderRadius.circular(6),
          child: Container(
            height: 40,
            constraints: const BoxConstraints(minWidth: 56),
            padding: const EdgeInsets.symmetric(horizontal: 10),
            alignment: Alignment.center,
            decoration: BoxDecoration(
              color: on ? Colors.white : Colors.transparent,
              borderRadius: BorderRadius.circular(6),
              boxShadow: on ? const [BoxShadow(color: Color(0x1F000000), blurRadius: 2, offset: Offset(0, 1))] : null,
            ),
            child: Text(label,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600, color: on ? _kInk : const Color(0xFF4A5057))),
          ),
        ),
      );
    }

    final entries = options.entries.toList();
    return Container(
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(color: _kChipTrack, borderRadius: BorderRadius.circular(8)),
      child: Row(
        mainAxisSize: expand ? MainAxisSize.max : MainAxisSize.min,
        children: [
          for (var i = 0; i < entries.length; i++) ...[
            if (i > 0) const SizedBox(width: 4),
            expand ? Expanded(child: seg(entries[i].key, entries[i].value)) : seg(entries[i].key, entries[i].value),
          ],
        ],
      ),
    );
  }
}

class _Empty extends StatelessWidget {
  final String title;
  final String subtitle;
  const _Empty({required this.title, required this.subtitle});

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 40, horizontal: 24),
    child: Column(
      children: [
        Icon(Icons.fact_check_outlined, size: 44, color: Colors.grey.shade300),
        const SizedBox(height: 12),
        Text(title, style: TextStyle(fontSize: 15, color: Colors.grey.shade600)),
        const SizedBox(height: 4),
        Text(subtitle, textAlign: TextAlign.center, style: TextStyle(fontSize: 12.5, color: Colors.grey.shade500)),
      ],
    ),
  );
}
