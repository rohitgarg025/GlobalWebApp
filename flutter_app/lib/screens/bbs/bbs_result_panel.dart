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

/// Step ③ of the simple screen: what the project's BBS adds up to, the download, and the short
/// list of things to look at ("Needs attention"), each answered with one button.
class BbsResultPanel extends StatefulWidget {
  final int projectId;
  final BbsCatalog catalog;
  final int version; // bumped by the drawings list when a drawing finishes
  final bool hasDrawings;
  final VoidCallback onUpload;
  final void Function(int runId) onOpenRun;
  final Future<Json> Function(int projectId) loader;
  const BbsResultPanel({
    super.key,
    required this.projectId,
    required this.catalog,
    required this.version,
    required this.hasDrawings,
    required this.onUpload,
    required this.onOpenRun,
    this.loader = BbsApi.overview,
  });

  @override
  State<BbsResultPanel> createState() => _BbsResultPanelState();
}

class _BbsResultPanelState extends State<BbsResultPanel> {
  Json? _ov;
  String? _error;
  bool _busy = false;
  final Set<String> _working = {};
  bool _showAll = false;

  bool get _canIssue => AuthService.instance.isAdmin || AuthService.instance.modules.contains('bbs_approve');

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void didUpdateWidget(BbsResultPanel old) {
    super.didUpdateWidget(old);
    if (old.version != widget.version || old.projectId != widget.projectId) _load();
  }

  Future<void> _load() async {
    try {
      final ov = await widget.loader(widget.projectId);
      if (mounted) setState(() => _ov = ov);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _run(Future<void> Function() action, {String? item}) async {
    setState(() {
      _error = null;
      if (item != null) _working.add(item);
      if (item == null) _busy = true;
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
    final (bytes, name) = await BbsApi.projectXlsx(widget.projectId);
    downloadFileOnWeb(bytes, name);
  });

  Future<void> _downloadIssued(int runId, int rev) => _run(() async {
    final bytes = await BbsApi.exportXlsx(runId);
    downloadFileOnWeb(bytes, 'BBS_issued_R$rev.xlsx');
  });

  Future<void> _issue() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Approve and issue this BBS?'),
        content: const Text(
          'It is locked as the issued revision and can be downloaded for execution. '
          'Later changes make a new revision.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Approve and issue')),
        ],
      ),
    );
    if (ok == true) await _run(() async => BbsApi.issue(widget.projectId));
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

  Future<void> _openMember(Json item) async {
    try {
      final m = await BbsApi.member(item['member_id'] as int);
      if (!mounted) return;
      final changed = m.source == 'manual'
          ? await editMember(context, widget.projectId, widget.catalog, member: m) != null
          : await showMemberFacts(context, m, widget.catalog) == true;
      if (changed) await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _choose(Json item, Json choice) =>
      _run(() => BbsApi.choose(item['member_id'] as int, choice), item: item['id'] as String);

  @override
  Widget build(BuildContext context) {
    final ov = _ov;
    if (ov == null) {
      return _error == null
          ? const Padding(padding: EdgeInsets.all(24), child: LinearProgressIndicator())
          : ErrorBanner(_error!, onClose: () => setState(() => _error = null));
    }
    final totals = ov['totals'] as Map;
    final kg = (totals['weight_kg'] as num).toDouble();
    final ready = totals['members_ready'] as int;
    final items = ((ov['attention'] as List?) ?? []).cast<Json>();
    final toCheck = ov['to_check'] as int;
    final issued = ov['issued'] as Map?;
    final busy = (ov['drawings_busy'] as int) > 0;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        _card(
          step: '3',
          title: 'Your BBS',
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (ready == 0)
                Text(
                  !widget.hasDrawings
                      ? 'Add drawings above. The BBS appears here as soon as they have been read.'
                      : busy
                      ? 'Reading the drawings… the BBS appears here as members are found.'
                      : 'No member has everything the BBS needs yet — see "Needs attention" below.',
                  style: const TextStyle(color: kBbsMuted),
                )
              else ...[
                Wrap(
                  spacing: 32,
                  runSpacing: 12,
                  crossAxisAlignment: WrapCrossAlignment.end,
                  children: [
                    _big('${(kg / 1000).toStringAsFixed(kg < 10000 ? 2 : 1)} t', 'steel'),
                    _big('$ready', ready == 1 ? 'member' : 'members'),
                    if (toCheck > 0) _big('$toCheck', 'to check', color: kBbsAccent),
                  ],
                ),
                const SizedBox(height: 16),
                _table('By bar size', {
                  for (final e in (totals['by_dia'] as Map).entries) '${e.key} mm': (e.value as num).toDouble(),
                }),
                const SizedBox(height: 12),
                _table('By element', {
                  for (final e in (totals['by_type'] as Map).entries)
                    _typeLabel[e.key] ?? titleCase(e.key as String): (e.value as num).toDouble(),
                }),
              ],
              const SizedBox(height: 16),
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
                    label: Text(issued == null ? 'Download BBS (Excel)' : 'Download latest draft (Excel)'),
                  ),
                  if (issued != null)
                    OutlinedButton.icon(
                      onPressed: _busy
                          ? null
                          : () => _downloadIssued(issued['run_id'] as int, issued['revision'] as int),
                      icon: const Icon(Icons.verified_outlined),
                      label: Text('Issued BBS R${issued['revision']}'),
                    ),
                  if (_canIssue && ready > 0)
                    OutlinedButton.icon(
                      onPressed: _busy || toCheck > 0 || busy ? null : _issue,
                      icon: const Icon(Icons.approval_outlined),
                      label: const Text('Approve and issue'),
                    ),
                ],
              ),
              const SizedBox(height: 8),
              Text(
                [
                  if (issued != null)
                    'Issued R${issued['revision']} by ${issued['approved_by'] ?? '—'} on ${fmtDate(issued['approved_at'] as String?)}.',
                  if (ready > 0 && toCheck > 0)
                    'The download is marked DRAFT: rows still to check are shaded and listed in the file.',
                  if (_canIssue && ready > 0 && toCheck > 0) 'Clear "Needs attention" to approve and issue it.',
                  if (!_canIssue && ready > 0) 'An engineer with approval rights issues the final BBS.',
                ].join(' '),
                style: const TextStyle(color: kBbsMuted, fontSize: 13),
              ),
            ],
          ),
        ),
        if (items.isNotEmpty) ...[
          const SizedBox(height: 16),
          _card(
            step: '!',
            title: 'Needs attention (${items.length})',
            subtitle:
                'Values the drawings didn\'t state were estimated. Check them; anything not in the BBS yet is '
                'waiting for a drawing.',
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                for (final i in _showAll ? items : items.take(12)) _item(i),
                if (items.length > 12)
                  Align(
                    alignment: Alignment.centerLeft,
                    child: TextButton(
                      onPressed: () => setState(() => _showAll = !_showAll),
                      child: Text(_showAll ? 'Show fewer' : 'Show all ${items.length}'),
                    ),
                  ),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _card({required String step, required String title, String? subtitle, required Widget child}) => Container(
    padding: const EdgeInsets.all(20),
    decoration: BoxDecoration(
      color: Colors.white,
      border: Border.all(color: kBbsLine),
      borderRadius: BorderRadius.circular(10),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            StepBadge(step),
            const SizedBox(width: 10),
            Text(
              title,
              style: const TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kBbsInk),
            ),
          ],
        ),
        if (subtitle != null) ...[
          const SizedBox(height: 4),
          Text(subtitle, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
        ],
        const SizedBox(height: 14),
        child,
      ],
    ),
  );

  Widget _big(String value, String label, {Color color = kBbsInk}) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(
        value,
        style: TextStyle(fontSize: 28, fontWeight: FontWeight.w700, color: color),
      ),
      Text(label, style: const TextStyle(color: kBbsMuted, fontSize: 13)),
    ],
  );

  Widget _table(String title, Map<String, double> kgs) => Column(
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
    final actions = <Widget>[
      if (working)
        const SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2))
      else if (kind == 'missing')
        OutlinedButton(onPressed: widget.onUpload, child: const Text('Upload drawing'))
      else if (kind == 'conflict') ...[
        for (final o in ((i['options'] as List?) ?? []).cast<Json>())
          OutlinedButton(
            onPressed: () => _choose(i, Map<String, dynamic>.from(o['choice'] as Map)),
            child: Text(o['label'] as String),
          ),
        if (((i['options'] as List?) ?? []).isEmpty)
          TextButton(onPressed: () => _openMember(i), child: const Text('Open')),
      ] else ...[
        if (i['can_confirm'] != false)
          FilledButton.tonal(onPressed: () => _confirm(i), child: const Text('Looks right')),
        if (i['can_change'] == true)
          OutlinedButton(onPressed: () => _change(i), child: const Text('Change'))
        else
          TextButton(onPressed: () => _openMember(i), child: Text(i['can_confirm'] == false ? 'Fix' : 'Edit')),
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

/// The numbered circle in front of each step of the simple screen.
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
