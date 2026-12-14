import 'package:flutter/material.dart';
import 'package:file_picker/file_picker.dart';

import '../../models/mpr_record.dart';
import '../../models/report_type.dart';
import '../../services/api_service.dart';
import '../../services/download_service.dart' show downloadFileOnWeb;
import '../../services/project_api.dart' show Project, ProjectApi;
import '../../widgets/project_picker.dart';
import 'step3_output_screen.dart';

class Step2FileSelectScreen extends StatefulWidget {
  final ReportType reportType;
  const Step2FileSelectScreen({super.key, required this.reportType});

  @override
  State<Step2FileSelectScreen> createState() => _Step2FileSelectScreenState();
}

class _Step2FileSelectScreenState extends State<Step2FileSelectScreen> {
  final _api = ApiService();
  bool _generating = false;
  String? _error;

  // ── Fixed-count mode (requiredFilesCount > 0) ──────────────────────────────
  // One nullable slot per required file, order is guaranteed.
  late List<PlatformFile?> _slotFiles;

  // ── Multi-project mode (requiredFilesCount == -1) ─────────────────────────
  // Each "set" is a list of 3 nullable slots.
  final List<List<PlatformFile?>> _projectSets = [];

  // ── Month (report types that need one, e.g. the MPR) ───────────────────────
  DateTime? _month;
  bool _monthConfirmed = false;

  // Problems the backend found in the files, by 1-based slot (0 = not one file).
  Map<int, List<String>> _inputErrors = {};

  static const _monthNames = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December',
  ];

  // ── Project (report types that need one, e.g. the MPR) ─────────────────────
  // Either the Project Name read from the Resource Reconciliation, confirmed by the user
  // (the default), or a project chosen in the app.
  bool _useFileName = true;
  bool _checkingName = false;
  String? _nameCheckError;
  List<String> _fileProjectNames = [];
  int? _matchId; // app project with the files' name
  String? _matchName;
  bool _nameConfirmed = false;
  List<Project> _projects = [];
  Project? _project;
  bool _loadingProjects = false;
  List<MprRecord> _history = [];
  bool _loadingHistory = false;
  String? _historyError;
  final Set<int> _downloadingMpr = {};

  bool get _needsMonth => widget.reportType.requiresMonth;
  bool get _needsProject => widget.reportType.requiresProject;
  bool get _isMultiProject => widget.reportType.requiredFilesCount == -1;
  int get _filesPerSet => widget.reportType.filesPerProject ?? 3;

  @override
  void initState() {
    super.initState();
    if (!_isMultiProject) {
      _slotFiles = List.filled(widget.reportType.requiredFilesCount, null);
    } else {
      _projectSets.add(List.filled(_filesPerSet, null));
    }
    if (_needsMonth) {
      final now = DateTime.now();
      _month = DateTime(now.year, now.month - 1); // reports are usually for last month
    }
    if (_needsProject) _loadProjects();
  }

  Future<void> _loadProjects() async {
    setState(() => _loadingProjects = true);
    try {
      final projects =
          (await ProjectApi.listProjects()).where((p) => p.status != 'archived').toList();
      if (mounted) setState(() => _projects = projects);
    } catch (e) {
      if (mounted) {
        setState(() =>
            _error = 'Could not load projects: ${e.toString().replaceFirst('Exception: ', '')}');
      }
    } finally {
      if (mounted) setState(() => _loadingProjects = false);
    }
  }

  Future<void> _pickProject(Project p) async {
    setState(() {
      _project = p;
      _history = [];
      _historyError = null;
      _inputErrors.remove(0);
    });
    await _loadHistory();
  }

  Future<void> _loadHistory() async {
    final title = _historyTitle;
    if (title == null) {
      setState(() => _history = []);
      return;
    }
    final int? projectId = _useFileName ? _matchId : _project?.id;
    final String? projectName = projectId == null ? _fileProjectNames.single : null;
    setState(() {
      _loadingHistory = true;
      _historyError = null;
    });
    try {
      final reports = await _api.listMprs(projectId: projectId, projectName: projectName);
      if (mounted && _historyTitle == title) setState(() => _history = reports);
    } catch (e) {
      if (mounted) setState(() => _historyError = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _loadingHistory = false);
    }
  }

  Future<void> _downloadMpr(MprRecord r) async {
    setState(() => _downloadingMpr.add(r.id));
    try {
      final bytes = await _api.downloadMpr(r.id);
      downloadFileOnWeb(bytes, r.fileName);
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Download failed: ${e.toString().replaceFirst('Exception: ', '')}'),
          backgroundColor: Colors.red[700],
        ));
      }
    } finally {
      if (mounted) setState(() => _downloadingMpr.remove(r.id));
    }
  }

  bool get _isValidFileCount {
    if (!_isMultiProject) {
      return _slotFiles.every((f) => f != null);
    } else {
      return _projectSets.isNotEmpty &&
          _projectSets.every((set) => set.every((f) => f != null));
    }
  }

  bool get _canGenerate =>
      _isValidFileCount &&
      (!_needsMonth || (_month != null && _monthConfirmed)) &&
      (!_needsProject ||
          (_useFileName ? (_fileProjectNames.length == 1 && _nameConfirmed) : _project != null));

  String _normName(String s) => s.trim().toLowerCase().split(RegExp(r'\s+')).join(' ');

  /// The project the Earlier MPRs list is for, or null when there isn't one yet.
  String? get _historyTitle {
    if (!_needsProject) return null;
    if (_useFileName) return _fileProjectNames.length == 1 ? (_matchName ?? _fileProjectNames.single) : null;
    return _project?.name;
  }

  String _monthLabel(DateTime m) => '${_monthNames[m.month - 1]} ${m.year}';
  String _monthValue(DateTime m) => '${m.year}-${m.month.toString().padLeft(2, '0')}';

  /// This month and the 23 before it, newest first.
  List<DateTime> get _monthOptions {
    final now = DateTime.now();
    return List.generate(24, (i) => DateTime(now.year, now.month - i));
  }

  List<PlatformFile> get _orderedFiles {
    if (!_isMultiProject) {
      return _slotFiles.whereType<PlatformFile>().toList();
    } else {
      return _projectSets.expand((set) => set.whereType<PlatformFile>()).toList();
    }
  }

  Future<void> _pickFileForSlot(int slotIndex) async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['xlsx', 'xls'],
      allowMultiple: false,
      withData: true,
    );
    if (result != null && result.files.isNotEmpty) {
      setState(() {
        _slotFiles[slotIndex] = result.files.first;
        _inputErrors.remove(slotIndex + 1);
        _error = null;
      });
      if (_needsProject && slotIndex == 0) _readProjectName(result.files.first);
    }
  }

  void _clearSlot(int slotIndex) {
    setState(() {
      _slotFiles[slotIndex] = null;
      if (_needsProject && slotIndex == 0) {
        _fileProjectNames = [];
        _matchId = null;
        _matchName = null;
        _nameConfirmed = false;
        _nameCheckError = null;
        if (_useFileName) _history = [];
      }
    });
  }

  /// Reads the Project Name from the Resource Reconciliation so the user can confirm it.
  Future<void> _readProjectName(PlatformFile file) async {
    setState(() {
      _checkingName = true;
      _nameCheckError = null;
      _fileProjectNames = [];
      _matchId = null;
      _matchName = null;
      _nameConfirmed = false;
    });
    try {
      final check = await _api.readMprProjectName(file);
      if (!mounted || !identical(_slotFiles[0], file)) return;
      setState(() {
        _fileProjectNames = check.projectNames;
        _matchId = check.projectId;
        _matchName = check.projectName;
      });
      if (_useFileName) await _loadHistory();
    } catch (e) {
      if (mounted) setState(() => _nameCheckError = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      if (mounted) setState(() => _checkingName = false);
    }
  }

  void _setUseFileName(bool value) {
    if (value == _useFileName) return;
    setState(() {
      _useFileName = value;
      _history = [];
      _inputErrors.remove(0);
    });
    _loadHistory();
  }

  Future<void> _pickFileForProjectSlot(int setIndex, int slotIndex) async {
    final result = await FilePicker.platform.pickFiles(
      type: FileType.custom,
      allowedExtensions: ['xlsx', 'xls'],
      allowMultiple: false,
      withData: true,
    );
    if (result != null && result.files.isNotEmpty) {
      setState(() {
        _projectSets[setIndex][slotIndex] = result.files.first;
        _error = null;
      });
    }
  }

  void _addProjectSet() {
    setState(() {
      _projectSets.add(List.filled(_filesPerSet, null));
    });
  }

  void _removeProjectSet(int setIndex) {
    setState(() {
      _projectSets.removeAt(setIndex);
    });
  }

  Future<void> _generate() async {
    if (!_canGenerate) return;

    setState(() {
      _generating = true;
      _error = null;
      _inputErrors = {};
    });

    try {
      final result = await _api.generateReport(
        reportTypeId: widget.reportType.id,
        files: _orderedFiles,
        reportMonth: _needsMonth ? _monthValue(_month!) : null,
        monthConfirmed: _monthConfirmed,
        projectId: _needsProject && !_useFileName ? _project?.id : null,
        projectName: _needsProject && _useFileName ? _fileProjectNames.single : null,
      );
      if (mounted) {
        Navigator.of(context)
            .push(
          MaterialPageRoute(
            builder: (_) => Step3OutputScreen(result: result, api: _api),
          ),
        )
            .then((_) {
          if (mounted && _needsProject) _loadHistory(); // the new MPR is now in the list
        });
      }
    } on ReportValidationException catch (e) {
      final bySlot = <int, List<String>>{};
      for (final err in e.errors) {
        bySlot.putIfAbsent(err.slot, () => []).add(err.message);
      }
      setState(() {
        _inputErrors = bySlot;
        _error = '${e.message} Fix the problems listed and generate again.';
      });
    } catch (e) {
      setState(() => _error = e.toString().replaceFirst('Exception: ', ''));
    } finally {
      setState(() => _generating = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF5F7FA),
      appBar: AppBar(
        backgroundColor: Colors.transparent,
        elevation: 0,
        leading: IconButton(
          icon: const Icon(Icons.arrow_back, color: Color(0xFF0066CC)),
          onPressed: () => Navigator.of(context).pop(),
        ),
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.symmetric(vertical: 24),
        child: Center(
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 640),
            child: Card(
              elevation: 4,
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
              child: Padding(
                padding: const EdgeInsets.all(40),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    _buildHeader(),
                    const SizedBox(height: 32),
                    _buildStepIndicator(2),
                    const SizedBox(height: 28),
                    Text(
                      'Select Input Files',
                      style: Theme.of(context)
                          .textTheme
                          .titleLarge
                          ?.copyWith(fontWeight: FontWeight.w600),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      widget.reportType.description,
                      style: TextStyle(color: Colors.grey[600], fontSize: 14),
                    ),
                    const SizedBox(height: 24),
                    if (_needsProject) ...[
                      _buildProjectPicker(),
                      const SizedBox(height: 16),
                    ],
                    if (_needsMonth) ...[
                      _buildMonthPicker(),
                      const SizedBox(height: 20),
                    ],
                    if (_isMultiProject)
                      _buildMultiProjectSlots()
                    else
                      _buildFixedSlots(),
                    if (_needsProject && _useFileName) ...[
                      const SizedBox(height: 8),
                      _buildFileProjectConfirmation(),
                    ],
                    if (_needsMonth) ...[
                      const SizedBox(height: 8),
                      _buildMonthConfirmation(),
                    ],
                    if (_error != null) ...[
                      const SizedBox(height: 16),
                      _buildError(),
                    ],
                    const SizedBox(height: 28),
                    _buildActions(),
                    if (_historyTitle != null) ...[
                      const SizedBox(height: 32),
                      _buildHistory(),
                    ],
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  // ── Fixed-count slot UI ────────────────────────────────────────────────────

  Widget _buildFixedSlots() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildInfoBanner(
          'Select each file in the correct order using the buttons below.',
        ),
        const SizedBox(height: 16),
        ...List.generate(
          widget.reportType.requiredFilesCount,
          (i) => _buildFileSlot(
            slotNumber: i + 1,
            label: i < widget.reportType.inputFileLabels.length
                ? widget.reportType.inputFileLabels[i]
                : 'File ${i + 1}',
            file: _slotFiles[i],
            onPick: () => _pickFileForSlot(i),
            onClear: () => _clearSlot(i),
            errors: _inputErrors[i + 1] ?? const [],
          ),
        ),
      ],
    );
  }

  // ── Multi-project slot UI ──────────────────────────────────────────────────

  Widget _buildMultiProjectSlots() {
    final labels = widget.reportType.inputFileLabels;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildInfoBanner(
          'Add one set of files per project. '
          'Each set must contain ${_filesPerSet} files in order.',
        ),
        const SizedBox(height: 16),
        ...List.generate(_projectSets.length, (setIdx) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                    decoration: BoxDecoration(
                      color: const Color(0xFF0066CC).withValues(alpha: 0.1),
                      borderRadius: BorderRadius.circular(6),
                    ),
                    child: Text(
                      'Project ${setIdx + 1}',
                      style: const TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                        color: Color(0xFF0066CC),
                      ),
                    ),
                  ),
                  const Spacer(),
                  if (_projectSets.length > 1)
                    TextButton.icon(
                      onPressed: () => _removeProjectSet(setIdx),
                      icon: const Icon(Icons.delete_outline, size: 16),
                      label: const Text('Remove', style: TextStyle(fontSize: 13)),
                      style: TextButton.styleFrom(foregroundColor: Colors.red[400]),
                    ),
                ],
              ),
              const SizedBox(height: 8),
              ...List.generate(_filesPerSet, (slotIdx) {
                final label = slotIdx < labels.length
                    ? labels[slotIdx]
                    : 'File ${slotIdx + 1}';
                return _buildFileSlot(
                  slotNumber: slotIdx + 1,
                  label: label,
                  file: _projectSets[setIdx][slotIdx],
                  onPick: () => _pickFileForProjectSlot(setIdx, slotIdx),
                  onClear: () =>
                      setState(() => _projectSets[setIdx][slotIdx] = null),
                );
              }),
              if (setIdx < _projectSets.length - 1)
                const Divider(height: 32),
            ],
          );
        }),
        const SizedBox(height: 12),
        OutlinedButton.icon(
          onPressed: _addProjectSet,
          icon: const Icon(Icons.add, size: 18),
          label: const Text('Add Another Project'),
          style: OutlinedButton.styleFrom(
            foregroundColor: const Color(0xFF0066CC),
            side: const BorderSide(color: Color(0xFF0066CC)),
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8)),
          ),
        ),
      ],
    );
  }

  // ── Shared file slot widget ────────────────────────────────────────────────

  Widget _buildFileSlot({
    required int slotNumber,
    required String label,
    required PlatformFile? file,
    required VoidCallback onPick,
    required VoidCallback onClear,
    List<String> errors = const [],
  }) {
    final filled = file != null;
    final hasErrors = errors.isNotEmpty;
    final slot = Container(
      margin: EdgeInsets.only(bottom: hasErrors ? 4 : 10),
      decoration: BoxDecoration(
        color: filled ? Colors.green.withValues(alpha: 0.04) : Colors.grey[50],
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: hasErrors
              ? Colors.red.shade300
              : (filled ? Colors.green.shade300 : Colors.grey.shade300),
          width: 1.2,
        ),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
        child: Row(
          children: [
            // Slot number badge
            Container(
              width: 26,
              height: 26,
              decoration: BoxDecoration(
                color: filled
                    ? Colors.green.withValues(alpha: 0.15)
                    : const Color(0xFF0066CC).withValues(alpha: 0.1),
                shape: BoxShape.circle,
              ),
              child: Center(
                child: filled
                    ? Icon(Icons.check, size: 14, color: Colors.green[700])
                    : Text(
                        '$slotNumber',
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.bold,
                          color: Color(0xFF0066CC),
                        ),
                      ),
              ),
            ),
            const SizedBox(width: 12),
            // Label + filename
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    style: TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                      color: filled ? Colors.black87 : Colors.grey[700],
                    ),
                  ),
                  if (filled) ...[
                    const SizedBox(height: 2),
                    Row(
                      children: [
                        const Icon(Icons.description_outlined,
                            size: 13, color: Colors.green),
                        const SizedBox(width: 4),
                        Expanded(
                          child: Text(
                            file!.name,
                            style: TextStyle(
                                fontSize: 12, color: Colors.grey[600]),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        const SizedBox(width: 6),
                        Text(
                          _formatSize(file.size),
                          style: TextStyle(
                              fontSize: 11, color: Colors.grey[500]),
                        ),
                      ],
                    ),
                  ] else
                    Text(
                      'No file selected',
                      style: TextStyle(fontSize: 12, color: Colors.grey[400]),
                    ),
                ],
              ),
            ),
            const SizedBox(width: 8),
            // Action button
            if (filled)
              IconButton(
                icon: Icon(Icons.close, size: 18, color: Colors.grey[500]),
                tooltip: 'Remove file',
                onPressed: onClear,
                padding: EdgeInsets.zero,
                constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              )
            else
              ElevatedButton(
                onPressed: onPick,
                style: ElevatedButton.styleFrom(
                  backgroundColor: const Color(0xFF0066CC),
                  foregroundColor: Colors.white,
                  padding:
                      const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                  shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(7)),
                  elevation: 0,
                  textStyle: const TextStyle(
                      fontSize: 13, fontWeight: FontWeight.w500),
                ),
                child: const Text('Browse'),
              ),
          ],
        ),
      ),
    );
    if (!hasErrors) return slot;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        slot,
        Padding(
          padding: const EdgeInsets.only(left: 14, right: 14, bottom: 12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: errors
                .map((msg) => Padding(
                      padding: const EdgeInsets.only(top: 2),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Icon(Icons.error_outline, size: 14, color: Colors.red[700]),
                          const SizedBox(width: 6),
                          Expanded(
                            child: Text(msg,
                                style: TextStyle(fontSize: 12, color: Colors.red[700])),
                          ),
                        ],
                      ),
                    ))
                .toList(),
          ),
        ),
      ],
    );
  }

  // ── App project and earlier reports (MPR) ──────────────────────────────────

  Widget _buildProjectPicker() {
    final fileName = _fileProjectNames.length == 1 ? _fileProjectNames.single : null;
    final mismatch = !_useFileName &&
        _project != null &&
        fileName != null &&
        _normName(fileName) != _normName(_project!.name);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Project *',
            style: TextStyle(fontSize: 12, color: Colors.grey[700], fontWeight: FontWeight.w600)),
        const SizedBox(height: 6),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            ChoiceChip(
              label: const Text('From the files'),
              selected: _useFileName,
              onSelected: _generating ? null : (_) => _setUseFileName(true),
            ),
            ChoiceChip(
              label: const Text('Choose a project in the app'),
              selected: !_useFileName,
              onSelected: _generating ? null : (_) => _setUseFileName(false),
            ),
          ],
        ),
        const SizedBox(height: 8),
        if (_useFileName)
          Text(
            'The project name is read from the Resource Reconciliation once you add it below. '
            'You confirm it before generating.',
            style: TextStyle(fontSize: 12, color: Colors.grey[600]),
          )
        else ...[
          if (_loadingProjects)
            const SizedBox(
                height: 44, child: Center(child: CircularProgressIndicator(strokeWidth: 2)))
          else
            ProjectPicker(projects: _projects, selected: _project, onChanged: _pickProject),
          const SizedBox(height: 4),
          Text(
            'Its Project Schedule, Hindrance Register and earlier MPRs are added to the report.',
            style: TextStyle(fontSize: 12, color: Colors.grey[600]),
          ),
          if (mismatch)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(
                'The Resource Reconciliation is for “$fileName”, not “${_project!.name}”.',
                style: TextStyle(fontSize: 12, color: Colors.amber[900], fontWeight: FontWeight.w600),
              ),
            ),
        ],
      ],
    );
  }

  /// The project name read from the files, with the box the user ticks to confirm it.
  Widget _buildFileProjectConfirmation() {
    Widget message(String text, {Color? color}) => Padding(
          padding: const EdgeInsets.symmetric(vertical: 6),
          child: Text(text, style: TextStyle(fontSize: 13, color: color ?? Colors.grey[700])),
        );
    if (_slotFiles.isEmpty || _slotFiles[0] == null) {
      return message('Add the Resource Reconciliation to read the project name.');
    }
    if (_checkingName) {
      return const Padding(
        padding: EdgeInsets.symmetric(vertical: 6),
        child: Row(children: [
          SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
          SizedBox(width: 10),
          Text('Reading the project name…', style: TextStyle(fontSize: 13)),
        ]),
      );
    }
    if (_nameCheckError != null || _fileProjectNames.isEmpty) {
      return message(
          'Couldn’t read a Project Name from the Resource Reconciliation. Check the file in '
          'slot 1, or choose a project in the app.',
          color: Colors.red[700]);
    }
    if (_fileProjectNames.length > 1) {
      return message(
          'The Resource Reconciliation has ${_fileProjectNames.length} projects '
          '(${_fileProjectNames.join(', ')}). The MPR needs files for one project.',
          color: Colors.red[700]);
    }
    final name = _fileProjectNames.single;
    final linked = _matchName != null;
    return Container(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 4),
      decoration: BoxDecoration(
        color: const Color(0xFF0066CC).withValues(alpha: 0.05),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: const Color(0xFF0066CC).withValues(alpha: 0.25)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Project in the files', style: TextStyle(fontSize: 12, color: Colors.grey[600])),
          Text(name, style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700)),
          const SizedBox(height: 4),
          Text(
            linked
                ? 'Linked to the app project “$_matchName”: its Project Schedule, Hindrance '
                    'Register and earlier MPRs are added to the report.'
                : 'Not a project in the app yet. The MPR is saved under this name, without the '
                    'schedule and hindrances. Earlier MPRs under this name are still compared.',
            style: TextStyle(fontSize: 12, color: Colors.grey[700]),
          ),
          CheckboxListTile(
            value: _nameConfirmed,
            onChanged: _generating ? null : (v) => setState(() => _nameConfirmed = v ?? false),
            controlAffinity: ListTileControlAffinity.leading,
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: Text('Yes, this MPR is for $name.', style: const TextStyle(fontSize: 13)),
          ),
        ],
      ),
    );
  }

  Widget _buildHistory() {
    final title = _historyTitle!;
    Widget body;
    if (_loadingHistory) {
      body = const Padding(
        padding: EdgeInsets.all(12),
        child: Center(child: CircularProgressIndicator(strokeWidth: 2)),
      );
    } else if (_historyError != null) {
      body = Text(_historyError!, style: TextStyle(fontSize: 13, color: Colors.red[700]));
    } else if (_history.isEmpty) {
      body = Text('None yet. The first MPR you generate for this project will appear here.',
          style: TextStyle(fontSize: 13, color: Colors.grey[600]));
    } else {
      body = Column(
        children: _history.map((r) {
          final busy = _downloadingMpr.contains(r.id);
          final by = [r.createdLabel, if (r.createdBy != null) r.createdBy!]
              .where((t) => t.isNotEmpty)
              .join(' · ');
          return Container(
            margin: const EdgeInsets.only(bottom: 8),
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
            decoration: BoxDecoration(
              color: Colors.white,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: Colors.grey.shade200),
            ),
            child: Row(
              children: [
                const Icon(Icons.table_chart, color: Color(0xFF0066CC), size: 20),
                const SizedBox(width: 12),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(r.monthLabel,
                          style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
                      if (by.isNotEmpty)
                        Text('Generated $by',
                            style: TextStyle(fontSize: 12, color: Colors.grey[600])),
                    ],
                  ),
                ),
                if (r.warnings.isNotEmpty)
                  Tooltip(
                    message: r.warnings.join('\n\n'),
                    child: Icon(Icons.warning_amber_rounded, size: 18, color: Colors.amber[800]),
                  ),
                IconButton(
                  tooltip: 'Download ${r.fileName}',
                  onPressed: busy ? null : () => _downloadMpr(r),
                  icon: busy
                      ? const SizedBox(
                          width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2))
                      : const Icon(Icons.download, color: Color(0xFF0066CC)),
                ),
              ],
            ),
          );
        }).toList(),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Earlier MPRs for $title',
            style: Theme.of(context).textTheme.titleMedium?.copyWith(fontWeight: FontWeight.w600)),
        const SizedBox(height: 10),
        body,
      ],
    );
  }

  // ── Month picker and confirmation (MPR) ────────────────────────────────────

  Widget _buildMonthPicker() {
    return DropdownButtonFormField<DateTime>(
      initialValue: _month,
      isExpanded: true,
      decoration: const InputDecoration(
        labelText: 'Report month *',
        border: OutlineInputBorder(),
        isDense: true,
      ),
      items: _monthOptions
          .map((m) => DropdownMenuItem(value: m, child: Text(_monthLabel(m))))
          .toList(),
      onChanged: _generating ? null : (m) => setState(() => _month = m),
    );
  }

  Widget _buildMonthConfirmation() {
    final month = _month == null ? 'the selected month' : _monthLabel(_month!);
    return CheckboxListTile(
      value: _monthConfirmed,
      onChanged:
          _generating ? null : (v) => setState(() => _monthConfirmed = v ?? false),
      controlAffinity: ListTileControlAffinity.leading,
      contentPadding: EdgeInsets.zero,
      dense: true,
      title: Text(
        'The Resource Reconciliation and Stock Report are exported as of the end of $month.',
        style: const TextStyle(fontSize: 13),
      ),
    );
  }

  // ── Supporting widgets ─────────────────────────────────────────────────────

  Widget _buildInfoBanner(String message) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: const Color(0xFFE8F0FE),
        borderRadius: BorderRadius.circular(8),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Icon(Icons.info_outline, size: 16, color: Color(0xFF0066CC)),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              message,
              style: const TextStyle(
                fontSize: 13,
                color: Color(0xFF0066CC),
                fontWeight: FontWeight.w500,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildHeader() {
    return Row(
      children: [
        Container(
          width: 40,
          height: 40,
          decoration: BoxDecoration(
            color: const Color(0xFF0066CC),
            borderRadius: BorderRadius.circular(8),
          ),
          child: const Icon(Icons.assessment, color: Colors.white, size: 22),
        ),
        const SizedBox(width: 12),
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'Global Buildestate',
              style: TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.bold,
                  color: Color(0xFF0066CC)),
            ),
            Text('Report Transformer',
                style: TextStyle(fontSize: 12, color: Colors.grey[500])),
          ],
        ),
      ],
    );
  }

  Widget _buildStepIndicator(int current) {
    return Row(
      children: List.generate(3, (i) {
        final step = i + 1;
        final active = step == current;
        final done = step < current;
        return Expanded(
          child: Row(
            children: [
              Container(
                width: 28,
                height: 28,
                decoration: BoxDecoration(
                  color: done
                      ? Colors.green
                      : (active ? const Color(0xFF0066CC) : Colors.grey[300]),
                  shape: BoxShape.circle,
                ),
                child: Center(
                  child: done
                      ? const Icon(Icons.check, color: Colors.white, size: 16)
                      : Text(
                          '$step',
                          style: TextStyle(
                            color: active ? Colors.white : Colors.grey[600],
                            fontSize: 13,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                ),
              ),
              if (i < 2)
                Expanded(
                  child: Container(
                      height: 2,
                      color: done ? Colors.green : Colors.grey[300]),
                ),
            ],
          ),
        );
      }),
    );
  }

  Widget _buildError() {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: Colors.red[50],
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: Colors.red[200]!),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(Icons.error_outline, color: Colors.red[700], size: 18),
          const SizedBox(width: 8),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(_error!, style: TextStyle(color: Colors.red[700], fontSize: 13)),
                ...(_inputErrors[0] ?? const <String>[]).map((msg) => Padding(
                      padding: const EdgeInsets.only(top: 6),
                      child: Text('• $msg',
                          style: TextStyle(color: Colors.red[700], fontSize: 13)),
                    )),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildActions() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (_generating) ...[
          LinearProgressIndicator(
            backgroundColor: Colors.grey[200],
            valueColor:
                const AlwaysStoppedAnimation<Color>(Color(0xFF0066CC)),
          ),
          const SizedBox(height: 12),
          const Center(
            child: Text('Generating report…',
                style: TextStyle(color: Colors.grey, fontSize: 13)),
          ),
          const SizedBox(height: 12),
        ],
        ElevatedButton(
          onPressed: (_canGenerate && !_generating) ? _generate : null,
          style: ElevatedButton.styleFrom(
            backgroundColor: const Color(0xFF0066CC),
            foregroundColor: Colors.white,
            padding: const EdgeInsets.symmetric(vertical: 16),
            shape:
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
          ),
          child: _generating
              ? const SizedBox(
                  height: 20,
                  width: 20,
                  child: CircularProgressIndicator(
                      color: Colors.white, strokeWidth: 2),
                )
              : const Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(Icons.play_arrow, size: 20),
                    SizedBox(width: 8),
                    Text('Generate Report',
                        style: TextStyle(
                            fontSize: 16, fontWeight: FontWeight.w600)),
                  ],
                ),
        ),
      ],
    );
  }

  String _formatSize(int bytes) {
    if (bytes < 1024) return '$bytes B';
    if (bytes < 1024 * 1024) return '${(bytes / 1024).toStringAsFixed(1)} KB';
    return '${(bytes / (1024 * 1024)).toStringAsFixed(1)} MB';
  }
}
