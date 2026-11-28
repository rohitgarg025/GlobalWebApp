import 'package:flutter/material.dart';

import '../../services/bbs_api.dart';
import 'bbs_common.dart';
import 'bbs_member_editor.dart';

/// Which members can get a BBS (type × floor), the members themselves, and "Generate BBS".
class BbsMembersTab extends StatefulWidget {
  final int projectId;
  final BbsCatalog catalog;
  final VoidCallback onUploadDrawing;
  final Future<void> Function(int runId) onRunCreated;
  const BbsMembersTab({
    super.key,
    required this.projectId,
    required this.catalog,
    required this.onUploadDrawing,
    required this.onRunCreated,
  });

  @override
  State<BbsMembersTab> createState() => _BbsMembersTabState();
}

class _BbsMembersTabState extends State<BbsMembersTab> {
  BbsAvailability? _avail;
  List<BbsMember> _members = [];
  final Set<int> _selected = {};
  bool _loading = true;
  bool _generating = false;
  String? _error;
  String _filter = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await Future.wait([BbsApi.availability(widget.projectId), BbsApi.members(widget.projectId)]);
      if (!mounted) return;
      setState(() {
        _avail = r[0] as BbsAvailability;
        _members = r[1] as List<BbsMember>;
        _selected.retainWhere((id) => _members.any((m) => m.id == id && m.status == 'ready'));
        _loading = false;
      });
    } catch (e) {
      if (mounted) {
        setState(() {
          _error = bbsErr(e);
          _loading = false;
        });
      }
    }
  }

  Future<void> _add() async {
    final m = await editMember(context, widget.projectId, widget.catalog);
    if (m != null) await _load();
  }

  Future<void> _open(BbsMember m) async {
    try {
      final full = await BbsApi.member(m.id);
      if (!mounted) return;
      final changed = full.source == 'manual'
          ? await editMember(context, widget.projectId, widget.catalog, member: full) != null
          : await showMemberFacts(context, full, widget.catalog) == true;
      if (changed) await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _delete(BbsMember m) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Delete ${m.code}?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Delete')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await BbsApi.deleteMember(m.id);
      await _load();
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _generate() async {
    final title = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Generate BBS for ${_selected.length} member(s)'),
        content: TextField(
          controller: title,
          decoration: const InputDecoration(labelText: 'Title (e.g. First floor beams)', border: OutlineInputBorder()),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Generate')),
        ],
      ),
    );
    if (ok != true) return;
    setState(() => _generating = true);
    try {
      final run = await BbsApi.createRun(widget.projectId, _selected.toList(), title.text.trim());
      _selected.clear();
      await widget.onRunCreated(run.id);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _generating = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_loading) return const Center(child: CircularProgressIndicator());
    final q = _filter.toLowerCase();
    final shown = _members
        .where((m) => q.isEmpty || '${m.floor} ${m.code} ${m.type}'.toLowerCase().contains(q))
        .toList();
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        SectionTitle(
          'Which members can get a BBS?',
          subtitle: 'Ready members can be scheduled. Partial members name the drawing that is missing.',
          actions: [
            OutlinedButton.icon(onPressed: _add, icon: const Icon(Icons.add), label: const Text('Add member by hand')),
          ],
        ),
        _matrix(),
        const SizedBox(height: 28),
        SectionTitle(
          'Members',
          subtitle: '${_members.length} member(s). Tick Ready members, then generate.',
          actions: [
            SizedBox(
              width: 200,
              child: TextField(
                decoration: const InputDecoration(
                  prefixIcon: Icon(Icons.search, size: 18),
                  hintText: 'Search',
                  isDense: true,
                  border: OutlineInputBorder(),
                ),
                onChanged: (v) => setState(() => _filter = v.trim()),
              ),
            ),
            FilledButton.icon(
              onPressed: _selected.isEmpty || _generating ? null : _generate,
              icon: const Icon(Icons.play_arrow),
              label: Text(_generating ? 'Generating…' : 'Generate BBS (${_selected.length})'),
            ),
          ],
        ),
        if (shown.isEmpty)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 24),
            child: Text('No members yet.', style: TextStyle(color: kBbsMuted)),
          ),
        for (final m in shown) _memberRow(m),
      ],
    );
  }

  Widget _matrix() {
    final rows = _avail?.rows ?? [];
    if (rows.isEmpty) {
      return const Text('Upload drawings or add members to see availability.', style: TextStyle(color: kBbsMuted));
    }
    return Column(
      children: [
        for (final r in rows)
          Container(
            padding: const EdgeInsets.symmetric(vertical: 10),
            decoration: const BoxDecoration(
              border: Border(bottom: BorderSide(color: kBbsLine)),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '${titleCase('${r['member_type']}')}s${(r['floor_level'] as String).isEmpty ? '' : ', floor ${r['floor_level']}'}'
                        ' — ${r['count']} (${r['ready']} ready)',
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                    ),
                    StatusChip(r['status'] as String),
                  ],
                ),
                for (final miss in (r['missing'] as List))
                  Padding(
                    padding: const EdgeInsets.only(top: 4, left: 12),
                    child: Wrap(
                      crossAxisAlignment: WrapCrossAlignment.center,
                      spacing: 8,
                      children: [
                        Text(
                          '${((miss as Map)['members'] as List).join(', ')}: ${miss['needs']} missing'
                          '${(miss['typical_sheet_types'] as List).isEmpty ? '' : ' — needs ${(miss['typical_sheet_types'] as List).map((t) => titleCase('$t')).join(' or ')}'}',
                          style: const TextStyle(color: kBbsAccent, fontSize: 13.5),
                        ),
                        TextButton(onPressed: widget.onUploadDrawing, child: const Text('Upload drawing')),
                      ],
                    ),
                  ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _memberRow(BbsMember m) {
    final ready = m.status == 'ready';
    return InkWell(
      onTap: () => _open(m),
      child: Container(
        padding: const EdgeInsets.symmetric(vertical: 4),
        decoration: const BoxDecoration(
          border: Border(bottom: BorderSide(color: kBbsLine)),
        ),
        child: Row(
          children: [
            Checkbox(
              value: _selected.contains(m.id),
              onChanged: ready ? (v) => setState(() => v == true ? _selected.add(m.id) : _selected.remove(m.id)) : null,
            ),
            Expanded(
              child: LayoutBuilder(
                builder: (context, c) {
                  final name = Text('${m.floor} ${m.code}'.trim(), style: const TextStyle(fontWeight: FontWeight.w600));
                  final detail = Text(
                    [
                      if (c.maxWidth < 420) titleCase(m.type),
                      m.source == 'manual' ? 'entered by hand' : 'from drawing',
                      if (m.count > 1) '× ${m.count}',
                      if (m.missing.isNotEmpty) 'missing ${m.missing.map((x) => x['needs']).join(', ')}',
                    ].join(' · '),
                    style: const TextStyle(color: kBbsMuted, fontSize: 13),
                    overflow: TextOverflow.ellipsis,
                  );
                  if (c.maxWidth < 420) {
                    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [name, detail]);
                  }
                  return Row(
                    children: [
                      SizedBox(width: 160, child: name),
                      SizedBox(
                        width: 90,
                        child: Text(titleCase(m.type), style: const TextStyle(color: kBbsMuted)),
                      ),
                      Expanded(child: detail),
                    ],
                  );
                },
              ),
            ),
            StatusChip(m.status),
            IconButton(
              tooltip: 'Delete',
              icon: const Icon(Icons.delete_outline, size: 20),
              onPressed: () => _delete(m),
            ),
          ],
        ),
      ),
    );
  }
}
