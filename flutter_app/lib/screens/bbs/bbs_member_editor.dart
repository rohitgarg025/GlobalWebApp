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
Future<BbsMember?> editMember(BuildContext context, int projectId, BbsCatalog catalog, {BbsMember? member}) =>
    showDialog<BbsMember>(
      context: context,
      barrierDismissible: false,
      builder: (_) => _MemberDialog(projectId: projectId, catalog: catalog, member: member),
    );

class _Group {
  String role;
  int dia;
  final Map<String, TextEditingController> f = {};
  bool cranked;
  String? shape;
  bool more = false;
  _Group(this.role, this.dia, Map<String, dynamic> v)
    : cranked = v['alternate_cranked'] == true,
      shape = v['shape'] as String? {
    for (final k in [
      'nos',
      'spacing_mm',
      'confinement_spacing_mm',
      'legs',
      'length_mm',
      'end_leg_mm',
      'inner_link_width_mm',
      ...kMoreFields.keys,
    ]) {
      f[k] = TextEditingController(text: v[k] == null ? '' : _num(v[k]));
    }
    final params = Map<String, dynamic>.from((v['params'] as Map?) ?? {});
    for (final e in params.entries) {
      f['p_${e.key}'] = TextEditingController(text: _num(e.value));
    }
  }

  static String _num(Object? v) => v is num ? (v == v.roundToDouble() ? v.toInt().toString() : '$v') : '${v ?? ''}';

  TextEditingController ctl(String k) => f.putIfAbsent(k, TextEditingController.new);

  Json toJson(BbsCatalog catalog) {
    num? n(String k) => num.tryParse(ctl(k).text.trim());
    final g = <String, dynamic>{'role': role, 'dia': dia};
    for (final k in [
      'nos',
      'legs',
      'spacing_mm',
      'confinement_spacing_mm',
      'length_mm',
      'end_leg_mm',
      'inner_link_width_mm',
      ...kMoreFields.keys,
    ]) {
      final v = n(k);
      if (v != null) g[k] = kIntFields.contains(k) ? v.toInt() : v;
    }
    if (cranked) g['alternate_cranked'] = true;
    if ((role == 'custom' || role == 'bars') && shape != null) {
      final sh = catalog.shapes.firstWhere((s) => s['key'] == shape);
      g['shape'] = shape;
      g['params'] = {
        for (final p in [...(sh['params'] as List), ...(sh['optional'] as List)])
          if (n('p_$p') != null) '$p': n('p_$p'),
      };
    }
    return g;
  }

  void dispose() {
    for (final c in f.values) {
      c.dispose();
    }
  }
}

class _MemberDialog extends StatefulWidget {
  final int projectId;
  final BbsCatalog catalog;
  final BbsMember? member;
  const _MemberDialog({required this.projectId, required this.catalog, this.member});

  @override
  State<_MemberDialog> createState() => _MemberDialogState();
}

class _MemberDialogState extends State<_MemberDialog> {
  late String _type;
  final _code = TextEditingController();
  final _floor = TextEditingController();
  final _count = TextEditingController(text: '1');
  final Map<String, TextEditingController> _geo = {};
  final List<_Group> _groups = [];
  bool _saving = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    final m = widget.member;
    final spec = m?.spec;
    _type = m?.type ?? 'beam';
    if (m != null) {
      _code.text = m.code;
      _floor.text = m.floor;
      _count.text = '${m.count}';
    }
    final geo = Map<String, dynamic>.from((spec?['geometry'] as Map?) ?? {});
    for (final e in geo.entries) {
      _geo[e.key] = TextEditingController(text: _Group._num(e.value));
    }
    for (final g in ((spec?['groups'] as List?) ?? [])) {
      final v = Map<String, dynamic>.from(g as Map);
      _groups.add(_Group(v['role'] as String, v['dia'] as int, v));
    }
    if (_groups.isEmpty) _addGroup();
  }

  @override
  void dispose() {
    for (final c in [_code, _floor, _count, ..._geo.values]) {
      c.dispose();
    }
    for (final g in _groups) {
      g.dispose();
    }
    super.dispose();
  }

  Json get _info => widget.catalog.typeInfo(_type);
  List<String> get _roles => [for (final r in (_info['roles'] as List? ?? [])) (r as Map)['role'] as String];
  String _roleLabel(String r) =>
      ((_info['roles'] as List? ?? []).firstWhere((x) => (x as Map)['role'] == r, orElse: () => {'label': r})
              as Map)['label']
          as String;

  void _addGroup() {
    final used = _groups.map((g) => g.role).toSet();
    final role = _roles.firstWhere((r) => !used.contains(r), orElse: () => _roles.first);
    setState(() => _groups.add(_Group(role, role == 'stirrup' || role == 'tie' ? 8 : 12, {})));
  }

  Future<void> _save() async {
    final geometry = <String, dynamic>{};
    for (final k in [...(_info['geometry_required'] as List), ...(_info['geometry_optional'] as List)]) {
      final v = num.tryParse(_geo[k]?.text.trim() ?? '');
      if (v != null) geometry['$k'] = v;
    }
    final spec = {
      'member_type': _type,
      'member_code': _code.text.trim(),
      'floor_level': _floor.text.trim().toUpperCase(),
      'count': int.tryParse(_count.text.trim()) ?? 1,
      'geometry': geometry,
      'groups': [for (final g in _groups) g.toJson(widget.catalog)],
    };
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final saved = await BbsApi.saveMember(widget.projectId, spec, id: widget.member?.id);
      if (mounted) Navigator.pop(context, saved);
    } catch (e) {
      if (mounted) {
        setState(() {
          _saving = false;
          _error = bbsErr(e);
        });
      }
    }
  }

  Widget _numField(TextEditingController c, String label, {double width = 150}) => SizedBox(
    width: width,
    child: TextField(
      controller: c,
      keyboardType: TextInputType.number,
      decoration: InputDecoration(labelText: label, isDense: true, border: const OutlineInputBorder()),
    ),
  );

  @override
  Widget build(BuildContext context) {
    final editing = widget.member != null;
    final geoKeys = [...(_info['geometry_required'] as List? ?? []), ...(_info['geometry_optional'] as List? ?? [])];
    return AlertDialog(
      title: Text(editing ? 'Edit ${widget.member!.code}' : 'Add member'),
      content: SizedBox(
        width: 760,
        child: SingleChildScrollView(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_error != null) ErrorBanner(_error!),
              Wrap(
                spacing: 12,
                runSpacing: 12,
                children: [
                  SizedBox(
                    width: 150,
                    child: DropdownButtonFormField<String>(
                      initialValue: _type,
                      decoration: const InputDecoration(labelText: 'Type', isDense: true, border: OutlineInputBorder()),
                      items: [
                        for (final t in widget.catalog.memberTypes)
                          DropdownMenuItem(value: t['type'] as String, child: Text(titleCase(t['type'] as String))),
                      ],
                      onChanged: editing
                          ? null
                          : (t) => setState(() {
                              _type = t!;
                              for (final g in _groups) {
                                g.dispose();
                              }
                              _groups.clear();
                              _addGroup();
                            }),
                    ),
                  ),
                  SizedBox(
                    width: 130,
                    child: TextField(
                      controller: _code,
                      decoration: const InputDecoration(
                        labelText: 'Member ID',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  SizedBox(
                    width: 110,
                    child: TextField(
                      controller: _floor,
                      decoration: const InputDecoration(
                        labelText: 'Floor',
                        isDense: true,
                        border: OutlineInputBorder(),
                      ),
                    ),
                  ),
                  _numField(_count, 'Identical members', width: 140),
                ],
              ),
              const SizedBox(height: 16),
              const Text('Geometry', style: TextStyle(fontWeight: FontWeight.w600)),
              const SizedBox(height: 8),
              Wrap(
                spacing: 12,
                runSpacing: 12,
                children: [
                  for (final k in geoKeys)
                    _numField(
                      _geo.putIfAbsent('$k', TextEditingController.new),
                      kGeometryLabel['$k'] ?? titleCase('$k'),
                      width: 200,
                    ),
                ],
              ),
              const SizedBox(height: 16),
              Row(
                children: [
                  const Expanded(
                    child: Text('Reinforcement', style: TextStyle(fontWeight: FontWeight.w600)),
                  ),
                  TextButton.icon(onPressed: _addGroup, icon: const Icon(Icons.add), label: const Text('Add bars')),
                ],
              ),
              for (final g in _groups) _groupCard(g),
            ],
          ),
        ),
      ),
      actions: [
        TextButton(onPressed: _saving ? null : () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: _saving ? null : _save, child: Text(_saving ? 'Saving…' : 'Save')),
      ],
    );
  }

  Widget _groupCard(_Group g) {
    final link = g.role == 'stirrup' || g.role == 'tie';
    const longitudinal = {
      'top',
      'bottom',
      'extra_top_left',
      'extra_top_right',
      'extra_bottom',
      'side_face',
      'vertical',
    };
    final mesh = !link && !(longitudinal.contains(g.role) && (_type == 'beam' || _type == 'column'));
    final custom = g.role == 'custom' || g.role == 'bars';
    final shape = custom && g.shape != null ? widget.catalog.shapes.firstWhere((s) => s['key'] == g.shape) : null;
    return Container(
      margin: const EdgeInsets.only(top: 8),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        border: Border.all(color: kBbsLine),
        borderRadius: BorderRadius.circular(4),
      ),
      child: Wrap(
        spacing: 12,
        runSpacing: 12,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          SizedBox(
            width: 210,
            child: DropdownButtonFormField<String>(
              initialValue: g.role,
              isExpanded: true,
              decoration: const InputDecoration(labelText: 'Bars', isDense: true, border: OutlineInputBorder()),
              items: [for (final r in _roles) DropdownMenuItem(value: r, child: Text(_roleLabel(r)))],
              onChanged: (r) => setState(() => g.role = r!),
            ),
          ),
          SizedBox(
            width: 90,
            child: DropdownButtonFormField<int>(
              initialValue: kDias.contains(g.dia) ? g.dia : null,
              decoration: const InputDecoration(labelText: 'Dia', isDense: true, border: OutlineInputBorder()),
              items: [for (final d in kDias) DropdownMenuItem(value: d, child: Text('$d'))],
              onChanged: (d) => setState(() => g.dia = d!),
            ),
          ),
          if (!link) _numField(g.ctl('nos'), mesh ? 'Nos (or spacing)' : 'Nos/member', width: 150),
          if (link || mesh) _numField(g.ctl('spacing_mm'), link ? 'Middle spacing' : 'Spacing (mm)'),
          if (link) _numField(g.ctl('confinement_spacing_mm'), 'End-zone spacing'),
          if (link) _numField(g.ctl('legs'), 'Legs', width: 80),
          if (link) _numField(g.ctl('inner_link_width_mm'), 'Inner link width', width: 150),
          if (!link) _numField(g.ctl('length_mm'), 'Length (mm)', width: 150),
          if (!link) _numField(g.ctl('end_leg_mm'), 'End leg (mm)', width: 150),
          if (g.more)
            for (final e in kMoreFields.entries) _numField(g.ctl(e.key), e.value, width: 150),
          TextButton(
            onPressed: () => setState(() => g.more = !g.more),
            child: Text(g.more ? 'Fewer fields' : 'More fields'),
          ),
          if (g.role.startsWith('bottom') && _type == 'slab')
            Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Checkbox(value: g.cranked, onChanged: (v) => setState(() => g.cranked = v ?? false)),
                const Text('Alternate bars cranked'),
              ],
            ),
          if (custom)
            SizedBox(
              width: 160,
              child: DropdownButtonFormField<String>(
                initialValue: g.shape,
                decoration: const InputDecoration(labelText: 'Shape', isDense: true, border: OutlineInputBorder()),
                items: [
                  for (final s in widget.catalog.shapes)
                    DropdownMenuItem(value: s['key'] as String, child: Text(s['name'] as String)),
                ],
                onChanged: (s) => setState(() => g.shape = s),
              ),
            ),
          if (shape != null) ShapeSketch(shape['sketch_svg'] as String?),
          if (shape != null)
            for (final p in [...(shape['params'] as List), ...(shape['optional'] as List)])
              _numField(g.ctl('p_$p'), '$p (mm)', width: 100),
          IconButton(
            tooltip: 'Remove',
            icon: const Icon(Icons.delete_outline),
            onPressed: () => setState(() {
              _groups.remove(g);
              g.dispose();
            }),
          ),
        ],
      ),
    );
  }
}

/// A member read from a drawing: its facts, conflicts to resolve and corrections.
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
