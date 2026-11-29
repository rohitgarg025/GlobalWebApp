import 'package:flutter/material.dart';

import '../../services/bbs_api.dart';
import 'bbs_common.dart';

const List<int> kDias = [8, 10, 12, 16, 20, 25, 32];

const Map<String, String> kGeometryLabel = {
  'width': 'Width B (mm)',
  'depth': 'Depth D (mm)',
  'clear_span': 'Clear span (mm)',
  'support_left': 'Left support (mm)',
  'support_right': 'Right support (mm)',
  'height': 'Storey height (mm)',
  'beam_depth': 'Beam depth at top (mm)',
  'lap_above': 'Continues above (1/0)',
  'length': 'Length L (mm)',
  'span_x': 'Clear span X (mm)',
  'span_y': 'Clear span Y (mm)',
  'support_x': 'Support X (mm)',
  'support_y': 'Support Y (mm)',
  'area_m2': 'Area for chairs (m²)',
  'size_x': 'Size X at raft soffit',
  'size_y': 'Size Y at raft soffit',
  'raft_depth': 'Raft thickness',
  'drop': 'Drop below raft',
  'slope_run': 'Slope run (45°)',
  'slope_rise': 'Slope rise (bar)',
  'top_height': 'Top pedestal height',
  'top_x': 'Top pedestal X',
  'top_y': 'Top pedestal Y',
  'extra_x': 'Bottom-extra zone X',
  'extra_y': 'Bottom-extra zone Y',
  'edge_n': 'On raft edge N (1/0)',
  'edge_s': 'On raft edge S (1/0)',
  'edge_e': 'On raft edge E (1/0)',
  'edge_w': 'On raft edge W (1/0)',
  'edge_projection': 'Raft beyond edge',
  'edge_leg': 'Edge up-leg',
  'wall_thickness': 'Wall thickness',
  'base_thickness': 'Base thickness',
  'wall_height': 'Wall height (from base bottom)',
  'top_cover': 'Top cover',
  'cover_slab_cover': 'Cover slab cover',
  'thickness': 'Thickness',
  'base_depth': 'Raft it starts in (thk)',
  'base_cover': 'Raft bottom cover',
};

/// Group fields beyond the basics: the columns of a site BBS row.
const Map<String, String> kMoreFields = {
  'faces': 'Faces / layers',
  'laps': 'Laps (lifts)',
  'end_leg2_mm': 'Second leg (mm)',
  'perimeter_mm': 'Perimeter (mm)',
  'distribution_mm': 'Spread over (mm)',
  'distribution_covers': 'Covers off spread',
  'run_covers': 'Covers off length',
};
const Set<String> kIntFields = {'nos', 'legs', 'faces', 'laps', 'distribution_covers', 'run_covers'};

/// Add or edit a member entered by hand. Returns the saved member.
Future<bool?> showMemberFacts(BuildContext context, BbsMember member, BbsCatalog catalog) => showDialog<bool>(
  context: context,
  builder: (_) => _FactsDialog(member: member, catalog: catalog),
);

class _FactsDialog extends StatefulWidget {
  final BbsMember member;
  final BbsCatalog catalog;
  const _FactsDialog({required this.member, required this.catalog});

  @override
  State<_FactsDialog> createState() => _FactsDialogState();
}

class _FactsDialogState extends State<_FactsDialog> {
  late BbsMember _m = widget.member;
  bool _changed = false;
  String? _error;

  String _describe(Json f) {
    final v = Map<String, dynamic>.from(f['value'] as Map);
    if (f['fact_type'] == 'geometry') {
      return v.entries.map((e) => '${titleCase(e.key)} ${e.value}').join(', ');
    }
    final parts = <String>[
      titleCase('${v['role'] ?? f['fact_type']}'),
      if (v['nos'] != null) '${v['nos']} nos',
      '${v['dia']} mm',
      if (v['legs'] != null) '${v['legs']}-legged',
      if (v['spacing_mm'] != null) '@ ${v['spacing_mm']}',
      if (v['zones'] != null)
        for (final z in v['zones'] as List) '${(z as Map)['spacing_mm']} c/c over ${z['length_mm']}',
    ];
    return parts.join(' · ');
  }

  Future<void> _use(Json f) async {
    final r = await askReason(context, widget.catalog, title: 'Use this value', message: _describe(f));
    if (r == null) return;
    try {
      final m = await BbsApi.resolveConflict(_m.id, f['id'] as int, r.$1, r.$2);
      setState(() {
        _m = m;
        _changed = true;
        _error = null;
      });
    } catch (e) {
      setState(() => _error = bbsErr(e));
    }
  }

  Future<void> _edit(Json f) async {
    final v = Map<String, dynamic>.from(f['value'] as Map);
    final keys = v.keys.where((k) => v[k] is num).toList();
    final ctl = {for (final k in keys) k: TextEditingController(text: '${v[k]}')};
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Correct ${titleCase('${v['role'] ?? f['fact_type']}')}'),
        content: Wrap(
          spacing: 12,
          runSpacing: 12,
          children: [
            for (final k in keys)
              SizedBox(
                width: 150,
                child: TextField(
                  controller: ctl[k],
                  decoration: InputDecoration(
                    labelText: titleCase(k),
                    isDense: true,
                    border: const OutlineInputBorder(),
                  ),
                ),
              ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Next')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    for (final k in keys) {
      final n = num.tryParse(ctl[k]!.text.trim());
      if (n != null) v[k] = v[k] is int ? n.toInt() : n;
    }
    final r = await askReason(context, widget.catalog, title: 'Why is this being corrected?');
    if (r == null) return;
    try {
      final m = await BbsApi.correctFact(f['id'] as int, v, r.$1, r.$2);
      setState(() {
        _m = m;
        _changed = true;
        _error = null;
      });
    } catch (e) {
      setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final facts = _m.facts;
    return AlertDialog(
      title: Row(
        children: [
          Expanded(child: Text('${_m.floor} ${_m.code}'.trim())),
          StatusChip(_m.status),
        ],
      ),
      content: SizedBox(
        width: 680,
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_error != null) ErrorBanner(_error!),
              if (_m.status == 'conflict')
                const Padding(
                  padding: EdgeInsets.only(bottom: 8),
                  child: Text(
                    'The drawings disagree. Pick the right value for each highlighted item.',
                    style: TextStyle(color: kBbsError),
                  ),
                ),
              for (final miss in _m.missing)
                Text(
                  'Missing: ${miss['needs']} — usually on ${((miss['typical_sheet_types'] as List?) ?? []).map((t) => titleCase('$t')).join(' or ')}',
                  style: const TextStyle(color: kBbsAccent),
                ),
              const SizedBox(height: 8),
              for (final f in facts)
                Container(
                  color: f['status'] == 'conflict' ? kBbsFlagBg : null,
                  padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 6),
                  child: Row(
                    children: [
                      Expanded(child: Text(_describe(f))),
                      Text(
                        '${f['extractor'] == 'user' ? 'engineer' : 'drawing'} · ${(((f['confidence'] as num?) ?? 0) * 100).round()}%',
                        style: TextStyle(
                          fontSize: 12.5,
                          color: ((f['confidence'] as num?) ?? 1) < 0.9 ? kBbsAccent : kBbsMuted,
                        ),
                      ),
                      const SizedBox(width: 8),
                      if (f['status'] == 'conflict')
                        TextButton(onPressed: () => _use(f), child: const Text('Use this'))
                      else
                        TextButton(onPressed: () => _edit(f), child: const Text('Correct')),
                    ],
                  ),
                ),
            ],
          ),
        ),
      ),
      actions: [TextButton(onPressed: () => Navigator.pop(context, _changed), child: const Text('Close'))],
    );
  }
}
