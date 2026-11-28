import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/bbs_api.dart';
import 'bbs_common.dart';

/// Project BBS rules (admin edits, everyone can read) and the project's consultant.
class BbsSettingsTab extends StatefulWidget {
  final int projectId;
  final BbsCatalog catalog;
  const BbsSettingsTab({super.key, required this.projectId, required this.catalog});

  @override
  State<BbsSettingsTab> createState() => _BbsSettingsTabState();
}

const _grades = ['M15', 'M20', 'M25', 'M30', 'M35', 'M40', 'M45', 'M50'];
const _steels = ['Fe415', 'Fe415D', 'Fe500', 'Fe500D', 'Fe550', 'Fe550D', 'Fe600'];
const _coverTypes = ['beam', 'column', 'footing', 'raft', 'pedestal', 'pit', 'slab', 'wall', 'staircase', 'other'];
const _exposures = {
  'mild': 'Mild',
  'moderate': 'Moderate',
  'severe': 'Severe',
  'very_severe': 'Very severe',
  'extreme': 'Extreme',
};
const _anchorage = {
  'ld_plus_10d': 'Ld + 10φ past the support face (IS 13920)',
  'full_depth': 'Leg D − 2c (site practice)',
};
const _lapModes = {'is456': 'IS 456 (Ld, 30φ / 24φ)', 'table': 'Drawing lap table by grade', 'flat': 'Flat × dia'};

class _BbsSettingsTabState extends State<BbsSettingsTab> {
  Json? _s; // settings being edited
  Json? _meta;
  List<Json> _consultants = [];
  int? _consultantId;
  String? _error;
  bool _saving = false;
  final Map<String, TextEditingController> _c = {};

  bool get _admin => AuthService.instance.isAdmin;

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    for (final c in _c.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final r = await Future.wait([BbsApi.settings(widget.projectId), BbsApi.consultants()]);
      final meta = r[0] as Json;
      if (!mounted) return;
      setState(() {
        _meta = meta;
        _s = Map<String, dynamic>.from(meta['settings'] as Map);
        _consultants = r[1] as List<Json>;
        _consultantId = (meta['consultant'] as Map?)?['id'] as int?;
        for (final c in _c.values) {
          c.dispose();
        }
        _c.clear();
      });
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  /// Text field bound to a (possibly nested) numeric setting, e.g. ['hooks', 'hook_180_d'].
  Widget _num(String label, List<String> path, {double width = 170, bool nullable = false, String? hint}) {
    final key = path.join('.');
    final ctl = _c.putIfAbsent(key, () {
      dynamic v = _s;
      for (final p in path) {
        v = v is Map ? v[p] : null;
      }
      return TextEditingController(text: v is num && v == v.roundToDouble() ? '${v.toInt()}' : '${v ?? ''}');
    });
    return SizedBox(
      width: width,
      child: TextField(
        controller: ctl,
        enabled: _admin,
        keyboardType: TextInputType.number,
        decoration: InputDecoration(
          labelText: label,
          hintText: hint,
          isDense: true,
          border: const OutlineInputBorder(),
        ),
        onChanged: (t) {
          Map m = _s!;
          for (final p in path.take(path.length - 1)) {
            m = m[p] as Map;
          }
          final n = num.tryParse(t.trim());
          if (n != null) {
            m[path.last] = n;
          } else if (t.trim().isEmpty && nullable) {
            m.remove(path.last);
          }
        },
      ),
    );
  }

  Widget _drop(
    String label,
    String key,
    List<String> options, {
    double width = 170,
    Map? target,
    Map<String, String>? labels,
    void Function(String?)? then,
  }) {
    final m = target ?? _s!;
    return SizedBox(
      width: width,
      child: DropdownButtonFormField<String>(
        initialValue: options.contains(m[key]) ? m[key] as String : null,
        isExpanded: true,
        decoration: InputDecoration(labelText: label, isDense: true, border: const OutlineInputBorder()),
        items: [for (final o in options) DropdownMenuItem(value: o, child: Text(labels?[o] ?? o))],
        onChanged: _admin
            ? (v) => setState(() {
                m[key] = v;
                then?.call(v);
              })
            : null,
      ),
    );
  }

  /// IS 456 Table 16 covers for the chosen exposure.
  void _applyExposure(String? e) {
    final covers = widget.catalog.exposureCovers[e];
    if (covers == null) return;
    _s!['cover_mm'] = Map<String, dynamic>.from(covers);
    for (final k in _c.keys.where((k) => k.startsWith('cover_mm.')).toList()) {
      _c.remove(k)?.dispose();
    }
  }

  Widget _gradeFor(String type) {
    final byType = (_s!['concrete_grade_by_type'] ??= <String, dynamic>{}) as Map;
    return SizedBox(
      width: 150,
      child: DropdownButtonFormField<String>(
        initialValue: byType[type] as String? ?? '',
        isExpanded: true,
        decoration: InputDecoration(labelText: titleCase(type), isDense: true, border: const OutlineInputBorder()),
        items: [
          const DropdownMenuItem(value: '', child: Text('Project grade')),
          for (final g in _grades) DropdownMenuItem(value: g, child: Text(g)),
        ],
        onChanged: _admin
            ? (v) => setState(() {
                if (v == null || v.isEmpty) {
                  byType.remove(type);
                } else {
                  byType[type] = v;
                }
              })
            : null,
      ),
    );
  }

  /// Grades in use on this project, for the drawing's lap table.
  List<String> get _usedGrades {
    final byType = (_s!['concrete_grade_by_type'] as Map?) ?? {};
    final table = ((_s!['lap_rule'] as Map)['table'] as Map?) ?? {};
    return {_s!['concrete_grade'] as String, ...byType.values.cast<String>(), ...table.keys.cast<String>()}.toList()
      ..sort();
  }

  Future<void> _save() async {
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final meta = await BbsApi.saveSettings(widget.projectId, _s!, _consultantId);
      if (mounted) {
        setState(() => _meta = meta);
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('BBS settings saved')));
      }
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _addConsultant() async {
    final name = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Add structural consultant'),
        content: TextField(
          controller: name,
          decoration: const InputDecoration(labelText: 'Name'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Add')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final c = await BbsApi.addConsultant(name.text);
      setState(() {
        _consultants = [..._consultants, c];
        _consultantId = c['id'] as int;
      });
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    if (s == null) {
      return Center(child: _error == null ? const CircularProgressIndicator() : ErrorBanner(_error!));
    }
    final lap = s['lap_rule'] as Map;
    final hooks = s['hooks'] as Map;
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        SectionTitle(
          'BBS rules for this project',
          subtitle: _meta?['is_default'] == true
              ? 'Company defaults — not yet confirmed for this project.'
              : 'Last changed by ${_meta?['updated_by'] ?? '—'} on ${fmtDate(_meta?['updated_at'] as String?)}.',
          actions: [
            if (_admin)
              FilledButton(onPressed: _saving ? null : _save, child: Text(_saving ? 'Saving…' : 'Save settings')),
          ],
        ),
        if (!_admin)
          const Padding(
            padding: EdgeInsets.only(bottom: 12),
            child: Text('Only an administrator can change these.', style: TextStyle(color: kBbsMuted)),
          ),
        if (_error != null) ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
        _section('Consultant', [
          SizedBox(
            width: 300,
            child: DropdownButtonFormField<int?>(
              initialValue: _consultantId,
              decoration: const InputDecoration(
                labelText: 'Structural consultant',
                isDense: true,
                border: OutlineInputBorder(),
              ),
              items: [
                const DropdownMenuItem<int?>(value: null, child: Text('Not set')),
                for (final c in _consultants)
                  DropdownMenuItem<int?>(value: c['id'] as int, child: Text('${c['name']}')),
              ],
              onChanged: _admin ? (v) => setState(() => _consultantId = v) : null,
            ),
          ),
          if (_admin) TextButton(onPressed: _addConsultant, child: const Text('Add consultant')),
        ]),
        const Padding(
          padding: EdgeInsets.only(bottom: 16),
          child: Text(
            'Defaults follow IS 456, IS 13920:2016, IS 2502 and SP 34. Where the drawing\'s general notes '
            'say otherwise (covers, lap table, grades), enter those here — the drawing governs.',
            style: TextStyle(color: kBbsMuted, fontSize: 13),
          ),
        ),
        _section('Materials', [
          _drop('Concrete grade', 'concrete_grade', _grades),
          _drop('Steel grade', 'steel_grade', _steels),
        ]),
        _section('Concrete grade where members differ', [for (final t in _coverTypes) _gradeFor(t)]),
        _section('Clear cover (mm)', [
          _drop(
            'Exposure (IS 456 Table 3)',
            'exposure',
            _exposures.keys.toList(),
            labels: _exposures,
            width: 220,
            then: _applyExposure,
          ),
          for (final t in _coverTypes) _num(titleCase(t), ['cover_mm', t], width: 110),
        ]),
        _section('Laps', [
          _drop(
            'Lap rule',
            'mode',
            _lapModes.keys.toList(),
            target: lap,
            labels: _lapModes,
            width: 240,
            then: (v) {
              if (v == 'table') lap['table'] ??= <String, dynamic>{};
            },
          ),
          if (lap['mode'] == 'flat') _num('Flat lap (× dia)', ['lap_rule', 'flat_factor']),
          if (lap['mode'] == 'table')
            for (final g in _usedGrades)
              _num('$g lap (× dia)', ['lap_rule', 'table', g], width: 140, nullable: true, hint: 'IS 456'),
          if (lap['mode'] != 'flat') _num('Tension min (× dia)', ['lap_rule', 'tension_min_d'], width: 200),
          if (lap['mode'] != 'flat') _num('Compression min (× dia)', ['lap_rule', 'compression_min_d'], width: 200),
        ]),
        _section('Walls, pedestals and chairs', [
          _num('Wall vertical legs (mm)', ['wall_leg_mm'], width: 200),
          _num('Pedestal tie legs (mm)', ['tie_leg_mm'], width: 200),
          SizedBox(
            width: 230,
            child: CheckboxListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: const Text('Add chairs under raft top mats'),
              value: s['auto_chairs'] != false,
              onChanged: _admin ? (v) => setState(() => s['auto_chairs'] = v ?? true) : null,
            ),
          ),
          _num('Chair dia (mm)', ['chair_dia'], width: 140),
          _num('Chair spacing (mm)', ['chair_spacing_mm'], width: 170),
          _num('Chair length (mm)', ['chair_length_mm'], width: 170, nullable: true, hint: 'from raft depth'),
        ]),
        _section('Anchorage', [
          _drop('Beam end supports', 'beam_end_anchorage', _anchorage.keys.toList(), labels: _anchorage, width: 400),
          _num('Mesh end leg (mm)', ['mesh_end_leg_mm'], width: 230, nullable: true, hint: 'D − 2c'),
        ]),
        _section('Hooks and bends', [
          _drop('IS 13920 edition', 'code_edition', ['IS13920:2016', 'IS13920:1993'], width: 190),
          _num('180° hook (× dia)', ['hooks', 'hook_180_d']),
          _num('Link hook (× dia)', ['hooks', 'link_hook_ext_d']),
          _num('Link hook min (mm)', ['hooks', 'link_hook_min_mm']),
          for (final a in ['45', '90', '135', '180'])
            _num('$a° deduction (× dia)', ['bend_deductions_d', a], width: 160),
          _drop('Link formula', 'link_formula', ['simplified', 'full']),
          if (s['link_formula'] == 'full') _num('Bend radius (× dia)', ['bend_radius_d']),
        ]),
        _section('Lengths', [
          _num('Stock length (mm)', ['stock_length_mm']),
          _num('Round cut length to (mm)', ['rounding_mm'], width: 210),
          _num('Extra top bars (× span)', ['extra_top_fraction']),
          _num('First link from face (mm)', ['first_link_offset_mm'], width: 210),
        ]),
        Text(
          'Hook extension: ${hooks['link_hook_ext_d']}d, not less than ${hooks['link_hook_min_mm']} mm. '
          'Every BBS stores the settings it was calculated with.',
          style: const TextStyle(color: kBbsMuted, fontSize: 13),
        ),
      ],
    );
  }

  Widget _section(String title, List<Widget> children) => Padding(
    padding: const EdgeInsets.only(bottom: 20),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title, style: const TextStyle(fontWeight: FontWeight.w700)),
        const SizedBox(height: 10),
        Wrap(spacing: 12, runSpacing: 12, crossAxisAlignment: WrapCrossAlignment.center, children: children),
      ],
    ),
  );
}
