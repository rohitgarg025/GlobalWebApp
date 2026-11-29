import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/bbs_api.dart';
import '../../services/download_service.dart' show downloadFileOnWeb;
import 'bbs_common.dart';
import 'bbs_member_editor.dart';

const _typeLabel = {
  'beam': 'Beams',
  'column': 'Columns',
  'footing': 'Footings',
  'raft': 'Raft',
  'pedestal': 'Pedestals',
  'pit': 'Pits & sumps',
  'slab': 'Slabs',
  'wall': 'Walls',
  'staircase': 'Staircases',
  'other': 'Other',
};

const _specSource = {
  'drawing': 'read from the drawing',
  'project': 'from another drawing',
  'default': 'assumed',
  'standard': 'standard',
};

/// What one drawing gives, the way a person would get it from Claude: the BBS (download), the
/// specs it was calculated with and where each came from, the assumptions made — each with a
/// button to confirm or correct it — the details missing, and the members found.
class BbsDrawingResult extends StatefulWidget {
  final int drawingId;
  final int projectId;
  final BbsCatalog catalog;
  final int version; // bumped when the drawing is read again
  final VoidCallback onUpload;
  final Future<Json> Function(int drawingId) loader;
  final Future<(Uint8List, String)> Function(int drawingId) download;
  final Future<Json> Function(int drawingId) issue;
  final bool wholeProject; // the combined BBS of all the project's drawings (drawingId = project id)
  const BbsDrawingResult({
    super.key,
    required this.drawingId,
    required this.projectId,
    required this.catalog,
    required this.version,
    required this.onUpload,
    this.loader = BbsApi.drawingResult,
    this.download = BbsApi.drawingXlsx,
    this.issue = BbsApi.issueDrawing,
    this.wholeProject = false,
  });

  @override
  State<BbsDrawingResult> createState() => _BbsDrawingResultState();
}

class _BbsDrawingResultState extends State<BbsDrawingResult> {
  Json? _r;
  String? _error;
  bool _busy = false;
  final Set<String> _working = {};
  bool _allItems = false;
  bool _allMembers = false;
  bool _allSpecs = false;

  bool get _canIssue => AuthService.instance.isAdmin || AuthService.instance.modules.contains('bbs_approve');

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(BbsDrawingResult old) {
    super.didUpdateWidget(old);
    if (old.version != widget.version || old.drawingId != widget.drawingId) _load();
  }

  Future<void> _load() async {
    try {
      final r = await widget.loader(widget.drawingId);
      if (mounted) setState(() => _r = r);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _run(Future<void> Function() action, {String? item}) async {
    setState(() {
      _error = null;
      if (item != null) {
        _working.add(item);
      } else {
        _busy = true;
      }
    });
    try {
      await action();
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) {
        setState(() {
          _busy = false;
          if (item != null) _working.remove(item);
        });
      }
    }
  }

  Future<void> _download() => _run(() async {
    final (bytes, name) = await widget.download(widget.drawingId);
    downloadFileOnWeb(bytes, name);
  });

  Future<void> _downloadIssued(int runId, int rev) => _run(() async {
    final bytes = await BbsApi.exportXlsx(runId);
    final base = ((_r?['filename'] as String?) ?? 'drawing').replaceAll(
      RegExp(r'\.(dwg|dxf)$', caseSensitive: false),
      '',
    );
    downloadFileOnWeb(bytes, 'BBS_${base.replaceAll(RegExp(r'[^A-Za-z0-9_-]+'), '_')}_R$rev.xlsx');
  });

  Future<void> _issue() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Approve and issue this BBS?'),
        content: Text(
          "${widget.wholeProject ? "The project's combined BBS" : "The drawing's BBS"} is locked as an issued "
          'revision for execution. Reading a drawing again or '
          'answering more questions later makes a new revision.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Approve and issue')),
        ],
      ),
    );
    if (ok == true) await _run(() async => widget.issue(widget.drawingId));
  }

  Future<void> _confirm(Json item, {num? value}) {
    final body = Map<String, dynamic>.from(item['action'] as Map);
    if (value != null) body['value'] = value;
    return _run(() => BbsApi.confirm(item['member_id'] as int, body), item: item['id'] as String);
  }

  Future<void> _change(Json item) async {
    final action = item['action'] as Map;
    final ctrl = TextEditingController(text: fmtNum(action['value'] as num? ?? 0));
    final v = await showDialog<num>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text(item['text'] as String),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          keyboardType: TextInputType.number,
          decoration: const InputDecoration(labelText: 'Correct value', suffixText: 'mm'),
          onSubmitted: (t) => Navigator.pop(c, num.tryParse(t)),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, num.tryParse(ctrl.text)), child: const Text('Save')),
        ],
      ),
    );
    ctrl.dispose();
    if (v != null) await _confirm(item, value: v);
  }

  Future<void> _openMember(int memberId) async {
    try {
      final m = await BbsApi.member(memberId);
      if (!mounted) return;
      final changed = await showMemberFacts(context, m, widget.catalog) == true;
      if (changed) await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _choose(Json item, Json choice) =>
      _run(() => BbsApi.choose(item['member_id'] as int, choice), item: item['id'] as String);

  @override
  Widget build(BuildContext context) {
    final r = _r;
    if (r == null) {
      return _error == null
          ? const Padding(padding: EdgeInsets.symmetric(vertical: 12), child: LinearProgressIndicator())
          : ErrorBanner(_error!, onClose: () => setState(() => _error = null));
    }
    final totals = r['totals'] as Map;
    final kg = (totals['weight_kg'] as num).toDouble();
    final ready = totals['members_ready'] as int;
    final items = ((r['attention'] as List?) ?? []).cast<Json>();
    final assumptions = items.where((i) => i['kind'] != 'missing').toList();
    final missing = items.where((i) => i['kind'] == 'missing').toList();
    final specs = ((r['specs'] as List?) ?? []).cast<Json>();
    final members = ((r['members'] as List?) ?? []).cast<Json>();
    final toCheck = r['to_check'] as int;
    final issued = r['issued'] as Map?;
    final assumedSpecs = specs.where((s) => s['source'] == 'default').length;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        // ── the BBS ──
        Wrap(
          spacing: 28,
          runSpacing: 12,
          crossAxisAlignment: WrapCrossAlignment.end,
          children: [
            _big(ready == 0 ? '—' : '${(kg / 1000).toStringAsFixed(kg < 10000 ? 2 : 1)} t', 'steel'),
            _big('$ready of ${members.length}', 'members in the BBS'),
            _big(
              '${assumptions.length + assumedSpecs}',
              'assumptions',
              color: assumptions.isEmpty ? kBbsInk : kBbsAccent,
            ),
            _big(
              '${missing.fold<int>(0, (a, i) => a + ((i['member_codes'] as List?)?.length ?? 0))}',
              'missing details',
              color: missing.isEmpty ? kBbsInk : kBbsAccent,
            ),
          ],
        ),
        const SizedBox(height: 14),
        Wrap(
          spacing: 12,
          runSpacing: 8,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            FilledButton.icon(
              onPressed: ready == 0 || _busy ? null : _download,
              icon: _busy
                  ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.download),
              label: Text(issued == null ? 'Download BBS (Excel)' : 'Download latest (draft)'),
            ),
            if (issued != null)
              OutlinedButton.icon(
                onPressed: _busy ? null : () => _downloadIssued(issued['run_id'] as int, issued['revision'] as int),
                icon: const Icon(Icons.verified_outlined),
                label: Text('Issued BBS R${issued['revision']}'),
              ),
            if (_canIssue && ready > 0)
              OutlinedButton.icon(
                onPressed: _busy || toCheck > 0 ? null : _issue,
                icon: const Icon(Icons.approval_outlined),
                label: const Text('Approve and issue'),
              ),
          ],
        ),
        const SizedBox(height: 6),
        Text(
          [
            if (issued != null)
              'Issued R${issued['revision']} by ${issued['approved_by'] ?? '—'} on ${fmtDate(issued['approved_at'] as String?)}.',
            if (ready > 0)
              'The Excel file lists the specs used, every assumption (shaded rows) and the members still missing details.',
            if (_canIssue && toCheck > 0) 'Answer the assumptions below to approve and issue it.',
          ].join(' '),
          style: const TextStyle(color: kBbsMuted, fontSize: 13),
        ),
        if (ready > 0) ...[
          const SizedBox(height: 14),
          _chips('By bar size', {
            for (final e in (totals['by_dia'] as Map).entries) '${e.key} mm': (e.value as num).toDouble(),
          }),
          const SizedBox(height: 10),
          _chips('By element', {
            for (final e in (totals['by_type'] as Map).entries)
              _typeLabel[e.key] ?? titleCase(e.key as String): (e.value as num).toDouble(),
          }),
        ],
        // ── specs ──
        _section('Specs used', 'From the general notes where the drawing states them; anything not stated is assumed.'),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final s in specs.where((s) => _allSpecs || s['source'] != 'standard')) _spec(s),
            TextButton(
              onPressed: () => setState(() => _allSpecs = !_allSpecs),
              child: Text(_allSpecs ? 'Fewer' : 'Standard practice used'),
            ),
          ],
        ),
        // ── assumptions ──
        if (assumptions.isNotEmpty) ...[
          _section(
            'Assumptions made (${assumptions.length})',
            "Values the drawing doesn't state were estimated. Check each one.",
          ),
          for (final i in _allItems ? assumptions : assumptions.take(10)) _item(i),
          if (assumptions.length > 10)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: () => setState(() => _allItems = !_allItems),
                child: Text(_allItems ? 'Show fewer' : 'Show all ${assumptions.length}'),
              ),
            ),
        ],
        // ── missing ──
        if (missing.isNotEmpty) ...[
          _section('Details missing', 'These members are on the drawing but not in the BBS yet.'),
          for (final i in missing) _item(i),
        ],
        // ── members ──
        if (members.isNotEmpty) ...[
          _section('Members (${members.length})', null),
          for (final m in _allMembers ? members : members.take(12)) _member(m),
          if (members.length > 12)
            Align(
              alignment: Alignment.centerLeft,
              child: TextButton(
                onPressed: () => setState(() => _allMembers = !_allMembers),
                child: Text(_allMembers ? 'Show fewer' : 'Show all ${members.length}'),
              ),
            ),
        ],
      ],
    );
  }

  Widget _section(String title, String? sub) => Padding(
    padding: const EdgeInsets.only(top: 22, bottom: 8),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: const TextStyle(fontSize: 15, fontWeight: FontWeight.w700, color: kBbsInk),
        ),
        if (sub != null) Text(sub, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
      ],
    ),
  );

  Widget _big(String value, String label, {Color color = kBbsInk}) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(
        value,
        style: TextStyle(fontSize: 26, fontWeight: FontWeight.w700, color: color),
      ),
      Text(label, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
    ],
  );

  Widget _chips(String title, Map<String, double> kgs) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(title, style: const TextStyle(fontSize: 12, color: kBbsMuted, letterSpacing: 0.4)),
      const SizedBox(height: 6),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          for (final e in kgs.entries)
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: kBbsHead,
                border: Border.all(color: kBbsLine),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Text.rich(
                TextSpan(
                  children: [
                    TextSpan(
                      text: '${e.key}  ',
                      style: const TextStyle(color: kBbsMuted),
                    ),
                    TextSpan(
                      text: '${(e.value / 1000).toStringAsFixed(2)} t',
                      style: const TextStyle(fontWeight: FontWeight.w600, fontFeatures: [FontFeature.tabularFigures()]),
                    ),
                  ],
                ),
                style: const TextStyle(fontSize: 13),
              ),
            ),
        ],
      ),
    ],
  );

  Widget _spec(Json s) {
    final assumed = s['source'] == 'default';
    return Tooltip(
      message: (s['basis'] as String?) ?? '',
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
        decoration: BoxDecoration(
          color: assumed ? kBbsFlagBg : kBbsHead,
          border: Border.all(color: assumed ? kBbsAccent : kBbsLine),
          borderRadius: BorderRadius.circular(6),
        ),
        child: Text.rich(
          TextSpan(
            children: [
              TextSpan(
                text: '${s['item']}  ',
                style: const TextStyle(color: kBbsMuted),
              ),
              TextSpan(
                text: '${s['value']}',
                style: const TextStyle(fontWeight: FontWeight.w600),
              ),
              TextSpan(
                text: '  · ${_specSource[s['source']] ?? s['source']}',
                style: TextStyle(color: assumed ? kBbsAccent : kBbsMuted, fontSize: 12),
              ),
            ],
          ),
          style: const TextStyle(fontSize: 13),
        ),
      ),
    );
  }

  Widget _member(Json m) {
    final ready = m['status'] == 'ready';
    final kg = m['weight_kg'] as num?;
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 6),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: kBbsLine)),
      ),
      child: Row(
        children: [
          SizedBox(
            width: 120,
            child: Text(m['member_code'] as String, style: const TextStyle(fontWeight: FontWeight.w600)),
          ),
          SizedBox(
            width: 110,
            child: Text(titleCase(m['member_type'] as String), style: const TextStyle(color: kBbsMuted)),
          ),
          Expanded(
            child: Text(
              ready
                  ? '${m['bars']} bar rows · ${(kg ?? 0).toStringAsFixed(1)} kg${(m['count'] as int? ?? 1) > 1 ? ' (×${m['count']})' : ''}'
                  : (m['problem'] as String?) ?? (kStatusLabel[m['status']] ?? titleCase(m['status'] as String)),
              style: TextStyle(color: ready ? kBbsInk : kBbsAccent, fontSize: 13),
            ),
          ),
          TextButton(onPressed: () => _openMember(m['id'] as int), child: const Text('Edit')),
        ],
      ),
    );
  }

  Widget _item(Json i) {
    final kind = i['kind'] as String;
    final working = _working.contains(i['id']);
    final (icon, color) = switch (kind) {
      'conflict' => (Icons.compare_arrows, kBbsError),
      'missing' => (Icons.upload_file, kBbsMuted),
      'estimate' => (Icons.straighten, kBbsAccent),
      _ => (Icons.fact_check_outlined, kBbsAccent),
    };
    final detail = [i['detail'], i['where']].whereType<String>().where((s) => s.isNotEmpty).join(' · ');
    final options = ((i['options'] as List?) ?? []).cast<Json>();
    final actions = <Widget>[
      if (working)
        const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
      else if (kind == 'missing')
        OutlinedButton(onPressed: widget.onUpload, child: const Text('Upload drawing'))
      else if (kind == 'conflict') ...[
        for (final o in options)
          OutlinedButton(
            onPressed: () => _choose(i, Map<String, dynamic>.from(o['choice'] as Map)),
            child: Text(o['label'] as String),
          ),
        if (options.isEmpty) TextButton(onPressed: () => _openMember(i['member_id'] as int), child: const Text('Open')),
      ] else ...[
        if (i['can_confirm'] != false)
          FilledButton.tonal(onPressed: () => _confirm(i), child: const Text('Looks right')),
        if (i['can_change'] == true)
          OutlinedButton(onPressed: () => _change(i), child: const Text('Change'))
        else
          TextButton(
            onPressed: () => _openMember(i['member_id'] as int),
            child: Text(i['can_confirm'] == false ? 'Fix' : 'Edit'),
          ),
      ],
    ];
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 10),
      decoration: const BoxDecoration(
        border: Border(bottom: BorderSide(color: kBbsLine)),
      ),
      child: Wrap(
        crossAxisAlignment: WrapCrossAlignment.center,
        spacing: 12,
        runSpacing: 8,
        children: [
          ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 720),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(icon, size: 20, color: color),
                const SizedBox(width: 10),
                Flexible(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        i['text'] as String,
                        style: const TextStyle(color: kBbsInk, fontWeight: FontWeight.w500),
                      ),
                      if (detail.isNotEmpty) Text(detail, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
                    ],
                  ),
                ),
              ],
            ),
          ),
          ...actions,
        ],
      ),
    );
  }
}

/// The numbered circle in front of each step of the page.
class StepBadge extends StatelessWidget {
  final String label;
  const StepBadge(this.label, {super.key});

  @override
  Widget build(BuildContext context) => Container(
    width: 26,
    height: 26,
    alignment: Alignment.center,
    decoration: const BoxDecoration(color: kBbsAccent, shape: BoxShape.circle),
    child: Text(
      label,
      style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 13),
    ),
  );
}
