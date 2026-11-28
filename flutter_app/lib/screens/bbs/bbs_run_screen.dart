import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/bbs_api.dart';
import '../../services/download_service.dart' show downloadFileOnWeb;
import 'bbs_common.dart';
import 'bbs_member_editor.dart' show kDias;

/// Review one BBS revision: resolve flags, edit rows (each with a reason), approve, export.
class BbsRunScreen extends StatefulWidget {
  final int runId;
  final BbsCatalog catalog;
  final Future<BbsRun> Function(int id) loader; // replaceable in tests
  const BbsRunScreen({super.key, required this.runId, required this.catalog, this.loader = BbsApi.run});

  @override
  State<BbsRunScreen> createState() => _BbsRunScreenState();
}

// column widths of the schedule grid
const _w = <double>[96, 200, 100, 52, 70, 64, 64, 84, 84, 84, 56, 88];
const _heads = [
  'Bar mark',
  'Description',
  'Shape',
  'Dia',
  'No./mbr',
  'Mbrs',
  'Nos',
  'Cut mm',
  'Total m',
  'Kg',
  'Conf.',
  '',
];

class _BbsRunScreenState extends State<BbsRunScreen> {
  BbsRun? _run;
  String? _error;
  bool _busy = false;

  bool get _canApprove => AuthService.instance.isAdmin || AuthService.instance.modules.contains('bbs_approve');

  @override
  void initState() {
    super.initState();
    _load(widget.runId);
  }

  Future<void> _load(int id) async {
    try {
      final r = await widget.loader(id);
      if (mounted) {
        setState(() {
          _run = r;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _act(Future<BbsRun> Function() f) async {
    setState(() => _busy = true);
    try {
      final r = await f();
      if (mounted) {
        setState(() {
          _run = r;
          _error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _approve() async {
    final run = _run!;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Approve ${run.title} R${run.revision}?'),
        content: Text(
          '${run.bars.length} bar marks, ${fmtKg(run.totals['total_kg'] is num ? (run.totals['total_kg'] as num).toDouble() : 0)}.\n'
          'Once approved this revision is locked and can be exported. Your name and the engine version '
          '(${run.engineVersion}) are recorded.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Approve')),
        ],
      ),
    );
    if (ok == true) await _act(() => BbsApi.approve(run.id));
  }

  Future<void> _export() async {
    final run = _run!;
    setState(() => _busy = true);
    try {
      final bytes = await BbsApi.exportXlsx(run.id);
      final safe = run.title.replaceAll(RegExp(r'[^A-Za-z0-9_-]+'), '_');
      downloadFileOnWeb(bytes, 'BBS_${safe}_${run.status == 'draft' ? 'DRAFT' : 'R${run.revision}'}.xlsx');
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _revise() => _act(() => BbsApi.revise(_run!.id));

  Future<void> _deleteDraft() async {
    try {
      await BbsApi.deleteRun(_run!.id);
      if (mounted) Navigator.pop(context);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _accept(BbsBar b, Json flag) async {
    final r = await askReason(
      context,
      widget.catalog,
      title: 'Accept as drawn',
      message: '${b.mark}: ${flag['message']}',
      confirm: 'Accept',
    );
    if (r != null) await _act(() => BbsApi.resolveFlag(b.id, flag['code'] as String, r.$1, r.$2));
  }

  Future<void> _edit(BbsBar b) async {
    final changes = await showDialog<Json>(
      context: context,
      builder: (_) => _BarEditor(bar: b, catalog: widget.catalog),
    );
    if (changes == null || changes.isEmpty || !mounted) return;
    final r = await askReason(context, widget.catalog, title: 'Why is ${b.mark} being changed?');
    if (r != null) await _act(() => BbsApi.editBar(b.id, changes, r.$1, r.$2));
  }

  void _trace(BbsBar b) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('${b.mark} — how this was calculated'),
        content: SizedBox(
          width: 620,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${b.overridden
                      ? 'Edited by an engineer'
                      : b.j['source_fact_id'] == null
                      ? 'Entered by hand'
                      : 'Read from the drawing'}'
                  ' · confidence ${(b.confidence * 100).round()}%',
                  style: const TextStyle(color: kBbsMuted),
                ),
                const SizedBox(height: 8),
                for (final s in b.trace)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 5),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text('${s['rule']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                        Text('${s['formula']}  →  ${s['value']}', style: const TextStyle(fontFamily: 'monospace')),
                        if ((s['inputs'] as Map).isNotEmpty)
                          Text(
                            (s['inputs'] as Map).entries.map((e) => '${e.key} = ${e.value}').join(', '),
                            style: const TextStyle(color: kBbsMuted, fontSize: 12.5),
                          ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final run = _run;
    return Scaffold(
      backgroundColor: Colors.white,
      appBar: AppBar(
        backgroundColor: Colors.white,
        foregroundColor: kBbsInk,
        elevation: 0,
        title: Text(run == null ? 'BBS' : '${run.title} · R${run.revision}'),
        actions: [
          if (run != null)
            Padding(
              padding: const EdgeInsets.only(right: 16),
              child: Center(child: StatusChip(run.status)),
            ),
        ],
      ),
      body: run == null
          ? Center(child: _error == null ? const CircularProgressIndicator() : ErrorBanner(_error!))
          : ListView(
              padding: const EdgeInsets.all(24),
              children: [
                if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
                _summary(run),
                const SizedBox(height: 16),
                _actions(run),
                if (run.status == 'draft' && run.openFlags > 0) _flagPanel(run),
                const SizedBox(height: 16),
                _grid(run),
                const SizedBox(height: 24),
                _byDia(run),
                const SizedBox(height: 24),
                _history(run),
              ],
            ),
    );
  }

  Widget _summary(BbsRun run) {
    final total = (run.totals['total_kg'] as num?)?.toDouble() ?? 0;
    final members = run.bars.map((b) => b.member).toSet().length;
    Widget kpi(String label, String value) => Container(
      width: 180,
      padding: const EdgeInsets.only(top: 8),
      decoration: const BoxDecoration(
        border: Border(top: BorderSide(color: kBbsInk, width: 2)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(label, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
          Text(value, style: const TextStyle(fontSize: 24, fontWeight: FontWeight.w700)),
        ],
      ),
    );
    return Wrap(
      spacing: 16,
      runSpacing: 12,
      children: [
        kpi('Members', '$members'),
        kpi('Bar marks', '${run.bars.length}'),
        kpi('Steel', fmtKg(total)),
        kpi('Open flags', '${run.openFlags}'),
      ],
    );
  }

  Widget _actions(BbsRun run) {
    final draft = run.status == 'draft';
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        if (draft && _canApprove)
          FilledButton.icon(
            onPressed: _busy || run.openFlags > 0 ? null : _approve,
            icon: const Icon(Icons.verified_outlined),
            label: const Text('Approve'),
          ),
        if (draft && !_canApprove)
          const Text('An engineer with approval rights signs this off.', style: TextStyle(color: kBbsMuted)),
        if (!draft)
          FilledButton.icon(
            onPressed: _busy ? null : _export,
            icon: const Icon(Icons.download),
            label: const Text('Excel'),
          )
        else
          OutlinedButton.icon(
            onPressed: _busy ? null : _export,
            icon: const Icon(Icons.download),
            label: const Text('Draft Excel'),
          ),
        if (!draft && !run.revisions.any((r) => r.status == 'draft'))
          OutlinedButton.icon(
            onPressed: _busy ? null : _revise,
            icon: const Icon(Icons.edit_note),
            label: const Text('New revision'),
          ),
        if (draft) TextButton(onPressed: _busy ? null : _deleteDraft, child: const Text('Delete draft')),
        if (run.approvedBy != null)
          Text(
            'Approved by ${run.approvedBy} on ${fmtDate(run.approvedAt)} · engine ${run.engineVersion}',
            style: const TextStyle(color: kBbsMuted),
          ),
      ],
    );
  }

  Widget _flagPanel(BbsRun run) {
    final flagged = run.bars.where((b) => b.openFlags.isNotEmpty).toList();
    return Container(
      margin: const EdgeInsets.only(top: 16),
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: kBbsFlagBg,
        border: Border.all(color: kBbsAccent),
        borderRadius: BorderRadius.circular(4),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'Resolve ${run.openFlags} flag(s) before approval',
            style: const TextStyle(fontWeight: FontWeight.w700, color: kBbsAccent),
          ),
          const SizedBox(height: 6),
          for (final b in flagged)
            for (final f in b.openFlags)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 3),
                child: Wrap(
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: 8,
                  children: [
                    Text('${b.member} ${b.mark}: ${f['message']}'),
                    if (f['severity'] != 'error')
                      TextButton(onPressed: _busy ? null : () => _accept(b, f), child: const Text('Accept as drawn')),
                    TextButton(onPressed: _busy ? null : () => _edit(b), child: const Text('Edit bar')),
                  ],
                ),
              ),
        ],
      ),
    );
  }

  Widget _cell(int i, Widget child, {bool right = false}) => SizedBox(
    width: _w[i],
    child: Align(alignment: right ? Alignment.centerRight : Alignment.centerLeft, child: child),
  );

  Widget _grid(BbsRun run) {
    final draft = run.status == 'draft';
    final groups = <String, List<BbsBar>>{};
    for (final b in run.bars) {
      groups.putIfAbsent(b.member, () => []).add(b);
    }
    const num = TextStyle(fontFeatures: [FontFeature.tabularFigures()]);
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            color: kBbsHead,
            padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 4),
            child: Row(
              children: [
                for (var i = 0; i < _heads.length; i++)
                  _cell(
                    i,
                    Text(
                      _heads[i],
                      style: const TextStyle(color: kBbsMuted, fontWeight: FontWeight.w500),
                    ),
                    right: i >= 3 && i <= 10,
                  ),
              ],
            ),
          ),
          for (final e in groups.entries) ...[
            Padding(
              padding: const EdgeInsets.fromLTRB(4, 12, 4, 4),
              child: Text(e.key, style: const TextStyle(fontWeight: FontWeight.w700)),
            ),
            for (final b in e.value)
              Container(
                color: b.openFlags.isNotEmpty ? kBbsFlagBg : null,
                padding: const EdgeInsets.symmetric(vertical: 4, horizontal: 4),
                child: Row(
                  children: [
                    _cell(0, Text(b.mark + (b.overridden ? ' ✎' : ''))),
                    _cell(1, Text(b.description, overflow: TextOverflow.ellipsis)),
                    _cell(2, Row(children: [ShapeSketch(b.sketch, width: 56), Text(' ${b.shapeCode}')])),
                    _cell(3, Text('${b.dia}', style: num), right: true),
                    _cell(4, Text('${b.nosPerMember}', style: num), right: true),
                    _cell(5, Text('${b.members}', style: num), right: true),
                    _cell(6, Text('${b.nos}', style: num), right: true),
                    _cell(7, Text(fmtNum(b.cutLength) + (b.laps > 0 ? '*' : ''), style: num), right: true),
                    _cell(8, Text(b.totalLength.toStringAsFixed(2), style: num), right: true),
                    _cell(9, Text(b.weight.toStringAsFixed(2), style: num), right: true),
                    _cell(
                      10,
                      Text(
                        '${(b.confidence * 100).round()}%',
                        style: TextStyle(color: b.confidence < 0.9 ? kBbsAccent : kBbsMuted, fontSize: 12.5),
                      ),
                      right: true,
                    ),
                    _cell(
                      11,
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          IconButton(
                            tooltip: 'How this was calculated',
                            visualDensity: VisualDensity.compact,
                            icon: const Icon(Icons.functions, size: 18),
                            onPressed: () => _trace(b),
                          ),
                          if (draft)
                            IconButton(
                              tooltip: 'Edit',
                              visualDensity: VisualDensity.compact,
                              icon: const Icon(Icons.edit_outlined, size: 18),
                              onPressed: _busy ? null : () => _edit(b),
                            ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
            Container(
              decoration: const BoxDecoration(
                border: Border(top: BorderSide(color: kBbsLine)),
              ),
              padding: const EdgeInsets.symmetric(vertical: 4, horizontal: 4),
              child: Row(
                children: [
                  SizedBox(
                    width: _w.take(9).fold<double>(0, (a, b) => a + b),
                    child: Text('${e.key} total', style: const TextStyle(color: kBbsMuted)),
                  ),
                  _cell(
                    9,
                    Text(
                      e.value.fold<double>(0, (a, b) => a + b.weight).toStringAsFixed(2),
                      style: const TextStyle(fontWeight: FontWeight.w700),
                    ),
                    right: true,
                  ),
                ],
              ),
            ),
          ],
          if (run.bars.any((b) => b.laps > 0))
            const Padding(
              padding: EdgeInsets.only(top: 8),
              child: Text(
                '* includes laps: the bar is longer than the stock length',
                style: TextStyle(color: kBbsMuted, fontSize: 12.5),
              ),
            ),
        ],
      ),
    );
  }

  Widget _byDia(BbsRun run) {
    final rows = ((run.totals['by_dia'] as List?) ?? []).map((e) => Map<String, dynamic>.from(e as Map)).toList();
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text('Steel by diameter', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
        const SizedBox(height: 8),
        for (final r in rows)
          SizedBox(
            width: 360,
            child: Row(
              children: [
                SizedBox(width: 80, child: Text('${r['dia_mm']} mm')),
                Expanded(child: Text('${fmtNum((r['length_m'] as num), dp: 1)} m', textAlign: TextAlign.right)),
                Expanded(child: Text(fmtKg((r['weight_kg'] as num).toDouble()), textAlign: TextAlign.right)),
              ],
            ),
          ),
        const Divider(),
        SizedBox(
          width: 360,
          child: Row(
            children: [
              const Expanded(
                child: Text('Total', style: TextStyle(fontWeight: FontWeight.w700)),
              ),
              Text(
                fmtKg(((run.totals['total_kg'] as num?) ?? 0).toDouble()),
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _history(BbsRun run) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      const Text('Revisions', style: TextStyle(fontWeight: FontWeight.w700, fontSize: 16)),
      for (final r in run.revisions)
        ListTile(
          dense: true,
          contentPadding: EdgeInsets.zero,
          selected: r.id == run.id,
          title: Text('R${r.revision} · ${fmtKg(r.totalKg)}'),
          subtitle: Text(
            r.approvedBy != null
                ? 'Approved by ${r.approvedBy} on ${fmtDate(r.approvedAt)}'
                : 'Created by ${r.createdBy ?? '—'} on ${fmtDate(r.createdAt)}',
          ),
          trailing: StatusChip(r.status),
          onTap: r.id == run.id ? null : () => _load(r.id),
        ),
    ],
  );
}

/// Edits the inputs of one bar row. Returns only what changed.
class _BarEditor extends StatefulWidget {
  final BbsBar bar;
  final BbsCatalog catalog;
  const _BarEditor({required this.bar, required this.catalog});

  @override
  State<_BarEditor> createState() => _BarEditorState();
}

class _BarEditorState extends State<_BarEditor> {
  late int _dia = widget.bar.dia;
  late String _shape = widget.bar.shapeKey;
  late final _nos = TextEditingController(text: '${widget.bar.nosPerMember}');
  late final _desc = TextEditingController(text: widget.bar.description);
  final Map<String, TextEditingController> _p = {};

  Json get _shapeInfo => widget.catalog.shapes.firstWhere((s) => s['key'] == _shape);

  TextEditingController _param(String k) => _p.putIfAbsent(k, () {
    final v = widget.bar.params[k];
    return TextEditingController(text: v == null ? '' : '${v is num && v == v.roundToDouble() ? v.toInt() : v}');
  });

  @override
  void dispose() {
    for (final c in [_nos, _desc, ..._p.values]) {
      c.dispose();
    }
    super.dispose();
  }

  Json _changes() {
    final b = widget.bar;
    final out = <String, dynamic>{};
    if (_dia != b.dia) out['dia_mm'] = _dia;
    final nos = int.tryParse(_nos.text.trim());
    if (nos != null && nos != b.nosPerMember) out['nos_per_member'] = nos;
    if (_desc.text.trim() != b.description) out['description'] = _desc.text.trim();
    if (_shape != b.shapeKey) out['shape_key'] = _shape;
    final params = <String, dynamic>{
      for (final k in [...(_shapeInfo['params'] as List), ...(_shapeInfo['optional'] as List)])
        if (num.tryParse(_param('$k').text.trim()) != null) '$k': num.parse(_param('$k').text.trim()),
    };
    final before = b.params;
    final same =
        params.length == before.length &&
        params.entries.every((e) => before[e.key] is num && (before[e.key] as num) == e.value);
    if (!same || _shape != b.shapeKey) out['params'] = params;
    return out;
  }

  @override
  Widget build(BuildContext context) {
    final keys = [...(_shapeInfo['params'] as List), ...(_shapeInfo['optional'] as List)];
    return AlertDialog(
      title: Text('Edit ${widget.bar.mark}'),
      content: SizedBox(
        width: 520,
        child: Wrap(
          spacing: 12,
          runSpacing: 12,
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            SizedBox(
              width: 480,
              child: TextField(
                controller: _desc,
                decoration: const InputDecoration(
                  labelText: 'Description',
                  isDense: true,
                  border: OutlineInputBorder(),
                ),
              ),
            ),
            SizedBox(
              width: 100,
              child: DropdownButtonFormField<int>(
                initialValue: kDias.contains(_dia) ? _dia : null,
                decoration: const InputDecoration(labelText: 'Dia', isDense: true, border: OutlineInputBorder()),
                items: [for (final d in kDias) DropdownMenuItem(value: d, child: Text('$d'))],
                onChanged: (d) => setState(() => _dia = d!),
              ),
            ),
            SizedBox(
              width: 130,
              child: TextField(
                controller: _nos,
                keyboardType: TextInputType.number,
                decoration: const InputDecoration(
                  labelText: 'Nos per member',
                  isDense: true,
                  border: OutlineInputBorder(),
                ),
              ),
            ),
            SizedBox(
              width: 170,
              child: DropdownButtonFormField<String>(
                initialValue: _shape,
                decoration: const InputDecoration(labelText: 'Shape', isDense: true, border: OutlineInputBorder()),
                items: [
                  for (final s in widget.catalog.shapes)
                    DropdownMenuItem(value: s['key'] as String, child: Text(s['name'] as String)),
                ],
                onChanged: (s) => setState(() => _shape = s!),
              ),
            ),
            ShapeSketch(_shapeInfo['sketch_svg'] as String?),
            for (final k in keys)
              SizedBox(
                width: 100,
                child: TextField(
                  controller: _param('$k'),
                  keyboardType: TextInputType.number,
                  decoration: InputDecoration(labelText: '$k (mm)', isDense: true, border: const OutlineInputBorder()),
                ),
              ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(context, _changes()), child: const Text('Next')),
      ],
    );
  }
}
