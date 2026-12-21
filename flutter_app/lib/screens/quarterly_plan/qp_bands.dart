import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../services/auth_service.dart';
import '../../services/quarterly_plan_api.dart';

/// Permission (not a screen) to change the bands for everyone.
const String kBandsPermission = 'quarterly_plan_bands';

bool get canEditBands => AuthService.instance.modules.contains(kBandsPermission);

const double kGreenMax = 100;
const int kDecimals = 2;
const int kMinLevels = 3;
const int kMaxLevels = 5;
const List<String> _editableKeys = ['green', 'yellow', 'orange'];
const List<String> _editableLabels = ['Green', 'Yellow', 'Orange'];
const List<double> kDefaultMins = [75, 50];

/// Text and fill colour of each band.
const Map<String, Color> kBandText = {
  'blue': Color(0xFF1565C0),
  'green': Color(0xFF2E7D32),
  'yellow': Color(0xFF8A6D00),
  'orange': Color(0xFFB85600),
  'red': Color(0xFFC62828),
};
const Map<String, Color> kBandFill = {
  'blue': Color(0xFFDCEBFB),
  'green': Color(0xFFDCF1DE),
  'yellow': Color(0xFFFFF6C7),
  'orange': Color(0xFFFFE3CC),
  'red': Color(0xFFFBDADA),
};
const Map<String, Color> kBandSolid = {
  'blue': Color(0xFF1E88E5),
  'green': Color(0xFF43A047),
  'yellow': Color(0xFFFBC02D),
  'orange': Color(0xFFF57C00),
  'red': Color(0xFFE53935),
};

/// Bands built from the lower limits of Green / Yellow / Orange. Each band runs from its lower
/// limit up to, but not including, the lower limit of the band above it (Green up to and
/// including 100%), so every percentage falls in exactly one band: no gaps, no overlaps.
List<QpBand> bandsFromMins(List<double> mins) {
  final out = <QpBand>[const QpBand(key: 'blue', label: 'Blue', min: kGreenMax, minIncl: false)];
  var upper = kGreenMax;
  var incl = true;
  for (var i = 0; i < mins.length; i++) {
    out.add(QpBand(
        key: _editableKeys[i], label: _editableLabels[i], min: mins[i], max: upper, maxIncl: incl, editable: true));
    upper = mins[i];
    incl = false;
  }
  out.add(QpBand(key: 'red', label: 'Red', max: upper));
  return out;
}

/// The bands in use. Starts at the default and is replaced once loaded from the server.
final ValueNotifier<QpBandSet> qpBands = ValueNotifier(QpBandSet(levels: bandsFromMins(kDefaultMins)));

Future<void> loadBands() async {
  try {
    qpBands.value = await QpBandsApi.getBands();
  } catch (_) {
    // keep the default; the reports still work
  }
}

/// The percentage shown on screen for a ratio: 2 decimals, half rounds up (as the server).
double pctOf(double ratio) => (ratio * 100 * 100 + 0.5).floorToDouble() / 100;

/// 75 -> '75', 14.5 -> '14.5', 33.333 -> '33.33'.
String fmtPctNum(double v) {
  final s = v.toStringAsFixed(kDecimals);
  return s.contains('.') ? s.replaceFirst(RegExp(r'\.?0+$'), '') : s;
}

QpBand bandOf(double ratio, [List<QpBand>? levels]) {
  final p = pctOf(ratio);
  final ls = levels ?? qpBands.value.levels;
  for (final b in ls) {
    if (b.contains(p)) return b;
  }
  return ls.last;
}

String _lo(QpBand b) => '${b.minIncl ? '≥' : '>'} ${fmtPctNum(b.min!)}%';
String _hi(QpBand b) => '${b.maxIncl ? '≤' : '<'} ${fmtPctNum(b.max!)}%';

/// '> 100%', '≥ 75% to ≤ 100%', '≥ 50% to < 75%', '< 50%'.
String bandRange(QpBand b) {
  if (b.max == null) return _lo(b);
  if (b.min == null) return _hi(b);
  return '${_lo(b)} to ${_hi(b)}';
}

String bandMeaning(String key) => switch (key) {
      'blue' => 'Above plan — needs attention',
      'green' => 'On track',
      'yellow' => 'Slightly behind',
      'orange' => 'Behind',
      _ => 'Critical',
    };

/// Shows the bands; people with the permission can change them for everyone.
Future<void> showBandsEditor(BuildContext context) {
  return showDialog(
    context: context,
    builder: (_) => _BandsEditor(initial: qpBands.value, editable: canEditBands),
  );
}

class _BandsEditor extends StatefulWidget {
  final QpBandSet initial;
  final bool editable;

  const _BandsEditor({required this.initial, required this.editable});

  @override
  State<_BandsEditor> createState() => _BandsEditorState();
}

class _BandsEditorState extends State<_BandsEditor> {
  late List<double?> _mins = [...widget.initial.editableMins];
  late List<TextEditingController> _ctrls = [
    for (final m in _mins) TextEditingController(text: fmtPctNum(m!))
  ];
  bool _saving = false;
  String? _serverError;

  @override
  void dispose() {
    for (final c in _ctrls) {
      c.dispose();
    }
    super.dispose();
  }

  void _setMins(List<double> mins) {
    for (final c in _ctrls) {
      c.dispose();
    }
    setState(() {
      _mins = [...mins];
      _ctrls = [for (final m in mins) TextEditingController(text: fmtPctNum(m))];
      _serverError = null;
    });
  }

  /// Green's lower limit can be up to 100%; any other must be below the level above it.
  String? _error(int i) {
    final v = _mins[i];
    if (v == null) return 'Enter a number (up to $kDecimals decimals)';
    if (i == 0 && v > kGreenMax) return 'Must be ≤ ${fmtPctNum(kGreenMax)}%';
    final above = i == 0 ? null : _mins[i - 1];
    if (above != null && v >= above) return 'Must be below ${fmtPctNum(above)}%';
    if (v <= 0) return i == _mins.length - 1 ? 'Must be above 0% so Red keeps a range' : 'Must be above 0%';
    return null;
  }

  bool get _valid => List.generate(_mins.length, _error).every((e) => e == null);

  int get _levelCount => _mins.length + 2;

  void _addLevel() {
    final last = _mins.last ?? 0;
    if (last < 0.02) return;
    final next = (last * 50).floorToDouble() / 100; // half of it, 2 decimals
    _setMins([..._mins.map((e) => e ?? 1), next]);
  }

  void _removeLast() => _setMins([for (final m in _mins.sublist(0, _mins.length - 1)) m ?? 1]);

  Future<void> _save() async {
    setState(() {
      _saving = true;
      _serverError = null;
    });
    try {
      qpBands.value = await QpBandsApi.saveBands(_mins.cast<double>());
      if (mounted) Navigator.pop(context);
    } catch (e) {
      if (mounted) setState(() => _serverError = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _reset() async {
    setState(() {
      _saving = true;
      _serverError = null;
    });
    try {
      qpBands.value = await QpBandsApi.resetBands();
      if (mounted) _setMins(qpBands.value.editableMins);
    } catch (e) {
      if (mounted) setState(() => _serverError = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final narrow = MediaQuery.sizeOf(context).width < 520;
    final preview = bandsFromMins([for (var i = 0; i < _mins.length; i++) _mins[i] ?? (i == 0 ? kGreenMax : 0)]);
    final upd = widget.initial;
    return Dialog(
      insetPadding: EdgeInsets.symmetric(horizontal: narrow ? 12 : 40, vertical: 24),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 480),
        child: Padding(
          padding: EdgeInsets.all(narrow ? 16 : 22),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(children: [
                const Icon(Icons.palette_outlined, color: Color(0xFF0066CC)),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text('Achievement colour bands',
                      style: TextStyle(fontSize: 17, fontWeight: FontWeight.w700)),
                ),
                IconButton(
                  tooltip: 'Close',
                  onPressed: () => Navigator.pop(context),
                  icon: const Icon(Icons.close, size: 20),
                ),
              ]),
              Text(
                widget.editable
                    ? 'Applies to everyone. Change a lower limit and the band below adjusts itself: it runs up to '
                        'just under that limit, so no value is left out. Decimals are allowed. '
                        'Blue, Green and Red are always present; you can add Yellow and Orange ($kMinLevels–$kMaxLevels levels).'
                    : 'Set by an administrator for everyone. Achievement is achieved ÷ planned, as a percentage.',
                style: const TextStyle(fontSize: 12.5, color: Color(0xFF6B7280)),
              ),
              const SizedBox(height: 14),
              Flexible(
                child: SingleChildScrollView(
                  child: Column(children: [
                    _fixedRow(preview.first, locked: true),
                    for (var i = 0; i < _mins.length; i++) _editRow(i, preview[i + 1], narrow),
                    _fixedRow(preview.last, locked: false),
                  ]),
                ),
              ),
              if (_serverError != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text(_serverError!, style: const TextStyle(color: Color(0xFFC62828), fontSize: 12.5)),
                ),
              if (!upd.isDefault && upd.updatedBy != null)
                Padding(
                  padding: const EdgeInsets.only(top: 8),
                  child: Text('Last changed by ${upd.updatedBy}${_when(upd.updatedAt)}',
                      style: const TextStyle(fontSize: 11.5, color: Color(0xFF6B7280))),
                ),
              if (widget.editable) ...[
                const SizedBox(height: 14),
                Wrap(
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: 8,
                  runSpacing: 8,
                  children: [
                    Wrap(spacing: 4, children: [
                      TextButton.icon(
                        onPressed: _saving || _levelCount >= kMaxLevels || (_mins.last ?? 0) < 0.02 ? null : _addLevel,
                        icon: const Icon(Icons.add, size: 18),
                        label: Text(_levelCount >= kMaxLevels
                            ? 'Max $kMaxLevels levels'
                            : 'Add ${_editableLabels[_mins.length]}'),
                      ),
                      TextButton(
                        onPressed: _saving ? null : _reset,
                        child: const Text('Reset to default'),
                      ),
                    ]),
                    Wrap(spacing: 8, children: [
                      TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
                      FilledButton(
                        style: FilledButton.styleFrom(backgroundColor: const Color(0xFF0066CC)),
                        onPressed: _saving || !_valid ? null : _save,
                        child: _saving
                            ? const SizedBox(
                                width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white))
                            : const Text('Save for everyone'),
                      ),
                    ]),
                  ],
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  String _when(String? iso) {
    final d = iso == null ? null : DateTime.tryParse(iso);
    if (d == null) return '';
    String two(int v) => v.toString().padLeft(2, '0');
    return ' on ${two(d.day)}-${two(d.month)}-${d.year}';
  }

  Widget _swatch(String key) => Container(
        width: 14,
        height: 14,
        decoration: BoxDecoration(color: kBandSolid[key], borderRadius: BorderRadius.circular(3)),
      );

  Widget _shell({required String key, required Widget child}) => Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        decoration: BoxDecoration(
          color: kBandFill[key]!.withValues(alpha: 0.55),
          borderRadius: BorderRadius.circular(8),
          border: Border.all(color: kBandFill[key]!),
        ),
        child: child,
      );

  Widget _title(QpBand b) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Row(mainAxisSize: MainAxisSize.min, children: [
            _swatch(b.key),
            const SizedBox(width: 8),
            Text(b.label, style: TextStyle(fontWeight: FontWeight.w700, color: kBandText[b.key])),
          ]),
          Padding(
            padding: const EdgeInsets.only(left: 22, top: 1),
            child: Text(bandMeaning(b.key), style: const TextStyle(fontSize: 11.5, color: Color(0xFF6B7280))),
          ),
        ],
      );

  Widget _fixedRow(QpBand b, {required bool locked}) => _shell(
        key: b.key,
        child: Row(children: [
          Expanded(child: _title(b)),
          Text(bandRange(b),
              style: TextStyle(fontWeight: FontWeight.w700, color: kBandText[b.key], fontSize: 14)),
          SizedBox(
            width: 34,
            child: Tooltip(
              message: locked ? 'Fixed: anything above 100% of plan' : 'Everything below the lowest limit above it',
              child: Icon(locked ? Icons.lock_outline : Icons.auto_fix_high_outlined,
                  size: 16, color: const Color(0xFF9AA3AF)),
            ),
          ),
        ]),
      );

  Widget _editRow(int i, QpBand b, bool narrow) {
    final err = widget.editable ? _error(i) : null;
    final removable = widget.editable && i > 0 && i == _mins.length - 1 && _levelCount > kMinLevels;
    final field = SizedBox(
      width: 86,
      child: TextField(
        controller: _ctrls[i],
        enabled: widget.editable && !_saving,
        textAlign: TextAlign.right,
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        inputFormatters: [
          // up to 3 digits, then up to 2 decimals
          FilteringTextInputFormatter.allow(RegExp(r'^\d{0,3}(\.\d{0,2})?')),
        ],
        decoration: InputDecoration(
          isDense: true,
          suffixText: '%',
          filled: true,
          fillColor: Colors.white,
          contentPadding: const EdgeInsets.symmetric(horizontal: 8, vertical: 9),
          border: OutlineInputBorder(borderRadius: BorderRadius.circular(6)),
          errorBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(6), borderSide: const BorderSide(color: Color(0xFFC62828))),
          enabledBorder: OutlineInputBorder(
              borderRadius: BorderRadius.circular(6),
              borderSide: BorderSide(color: err == null ? const Color(0xFFCFD5DD) : const Color(0xFFC62828))),
        ),
        onChanged: (v) => setState(() {
          _mins[i] = double.tryParse(v);
          _serverError = null;
        }),
      ),
    );
    final range = Row(mainAxisSize: MainAxisSize.min, children: [
      const Text('≥ ', style: TextStyle(fontWeight: FontWeight.w700)),
      field,
      Text('  to  ${b.maxIncl ? '≤' : '<'} ${fmtPctNum(b.max!)}%', style: TextStyle(fontWeight: FontWeight.w700, color: kBandText[b.key])),
      SizedBox(
        width: 34,
        child: removable
            ? IconButton(
                tooltip: 'Remove ${b.label}',
                visualDensity: VisualDensity.compact,
                padding: EdgeInsets.zero,
                onPressed: _saving ? null : _removeLast,
                icon: const Icon(Icons.remove_circle_outline, size: 18, color: Color(0xFF9AA3AF)),
              )
            : null,
      ),
    ]);
    return _shell(
      key: b.key,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (narrow) ...[
          _title(b),
          const SizedBox(height: 8),
          range,
        ] else
          Row(children: [Expanded(child: _title(b)), range]),
        if (err != null)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(err, style: const TextStyle(fontSize: 11.5, color: Color(0xFFC62828))),
          ),
      ]),
    );
  }
}
