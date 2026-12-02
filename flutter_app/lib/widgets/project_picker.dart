import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../services/project_api.dart' show Project;

const Color _kAccent = Color(0xFFB4450E);
const Color _kInk = Color(0xFF171A1C);
const Color _kMuted = Color(0xFF5B6168);
const Color _kField = Color(0xFFCFD3CC);
const Color _kHighlight = Color(0xFFFFF4EC);
const double _kRowHeight = 56;

/// True when every word of [query] appears in the project's name, code, location or client
/// (case ignored). An empty query matches every project.
bool projectMatches(Project p, String query) {
  final words = query.toLowerCase().split(RegExp(r'\s+')).where((w) => w.isNotEmpty);
  if (words.isEmpty) return true;
  final hay = [p.name, p.code, p.location, p.clientName].whereType<String>().join(' ').toLowerCase();
  return words.every(hay.contains);
}

/// The projects matching [query], in their given order.
List<Project> filterProjects(List<Project> projects, String query) =>
    projects.where((p) => projectMatches(p, query)).toList();

/// A button showing the selected project; clicking it opens a searchable list of projects.
class ProjectPicker extends StatelessWidget {
  final List<Project> projects;
  final Project? selected;
  final ValueChanged<Project> onChanged;

  const ProjectPicker({super.key, required this.projects, required this.selected, required this.onChanged});

  Future<void> _open(BuildContext context) async {
    final picked = await showDialog<Project>(
      context: context,
      builder: (_) => ProjectSearchDialog(projects: projects, selectedId: selected?.id),
    );
    if (picked != null) onChanged(picked);
  }

  @override
  Widget build(BuildContext context) {
    final label = selected?.name ?? (projects.isEmpty ? 'No projects' : 'Select project');
    return ConstrainedBox(
      constraints: const BoxConstraints(minWidth: 220, maxWidth: 300),
      child: Tooltip(
        message: 'Search and select a project',
        child: InkWell(
          onTap: projects.isEmpty ? null : () => _open(context),
          borderRadius: BorderRadius.circular(8),
          child: Container(
            height: 44,
            padding: const EdgeInsets.symmetric(horizontal: 12),
            decoration: BoxDecoration(
              color: Colors.white,
              border: Border.all(color: _kField),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Row(
              children: [
                const Icon(Icons.search, size: 18, color: _kMuted),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(label,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                          fontSize: 14,
                          fontWeight: selected == null ? FontWeight.w400 : FontWeight.w600,
                          color: selected == null ? const Color(0xFF8A9096) : _kInk)),
                ),
                const Icon(Icons.arrow_drop_down, color: _kMuted),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// Search box over a project list: type to filter, arrows to move, Enter to pick, Esc to close.
/// Pops the picked [Project].
class ProjectSearchDialog extends StatefulWidget {
  final List<Project> projects;
  final int? selectedId;

  const ProjectSearchDialog({super.key, required this.projects, this.selectedId});

  @override
  State<ProjectSearchDialog> createState() => _ProjectSearchDialogState();
}

class _ProjectSearchDialogState extends State<ProjectSearchDialog> {
  final _query = TextEditingController();
  final _scroll = ScrollController();
  // the field's own node sees arrow keys before the text field's caret shortcuts do
  late final _focus = FocusNode(onKeyEvent: _onKey);
  late List<Project> _shown = widget.projects;
  int _highlight = 0;

  @override
  void initState() {
    super.initState();
    final i = widget.projects.indexWhere((p) => p.id == widget.selectedId);
    if (i > 0) {
      _highlight = i;
      WidgetsBinding.instance.addPostFrameCallback((_) => _reveal());
    }
  }

  @override
  void dispose() {
    _query.dispose();
    _scroll.dispose();
    _focus.dispose();
    super.dispose();
  }

  void _filter(String q) {
    setState(() {
      _shown = filterProjects(widget.projects, q);
      _highlight = 0;
    });
    if (_scroll.hasClients) _scroll.jumpTo(0);
  }

  void _move(int by) {
    if (_shown.isEmpty) return;
    setState(() => _highlight = (_highlight + by).clamp(0, _shown.length - 1));
    _reveal();
  }

  /// Scroll just enough to keep the highlighted row in view.
  void _reveal() {
    if (!_scroll.hasClients) return;
    final top = _highlight * _kRowHeight;
    final view = _scroll.position.viewportDimension;
    if (top < _scroll.offset) {
      _scroll.jumpTo(top);
    } else if (top + _kRowHeight > _scroll.offset + view) {
      _scroll.jumpTo(top + _kRowHeight - view);
    }
  }

  void _pick([Project? p]) {
    final project = p ?? (_shown.isEmpty ? null : _shown[_highlight]);
    if (project != null) Navigator.of(context).pop(project);
  }

  KeyEventResult _onKey(FocusNode _, KeyEvent e) {
    if (e is! KeyDownEvent && e is! KeyRepeatEvent) return KeyEventResult.ignored;
    if (e.logicalKey == LogicalKeyboardKey.arrowDown) {
      _move(1);
      return KeyEventResult.handled;
    }
    if (e.logicalKey == LogicalKeyboardKey.arrowUp) {
      _move(-1);
      return KeyEventResult.handled;
    }
    return KeyEventResult.ignored;
  }

  @override
  Widget build(BuildContext context) {
    return Dialog(
      alignment: Alignment.topCenter,
      insetPadding: const EdgeInsets.fromLTRB(16, 72, 16, 48),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
      backgroundColor: Colors.white,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 460, maxHeight: 480),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.all(12),
              child: TextField(
                  key: const ValueKey('project-search'),
                  controller: _query,
                  focusNode: _focus,
                  autofocus: true,
                  onChanged: _filter,
                  onSubmitted: (_) => _pick(),
                  style: const TextStyle(fontSize: 14),
                  decoration: InputDecoration(
                    hintText: 'Search projects by name, code, location or client…',
                    hintStyle: const TextStyle(fontSize: 14, color: Color(0xFF8A9096)),
                    prefixIcon: const Icon(Icons.search, size: 18, color: _kMuted),
                    isDense: true,
                    contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 13),
                    border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8), borderSide: const BorderSide(color: _kField)),
                    enabledBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8), borderSide: const BorderSide(color: _kField)),
                    focusedBorder: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(8),
                        borderSide: const BorderSide(color: _kAccent, width: 1.5)),
                  ),
                ),
            ),
            const Divider(height: 1, color: Color(0xFFE6E8E3)),
            Flexible(
              child: _shown.isEmpty
                  ? Padding(
                      padding: const EdgeInsets.symmetric(vertical: 32, horizontal: 16),
                      child: Text('No projects match “${_query.text.trim()}”',
                          textAlign: TextAlign.center, style: const TextStyle(fontSize: 13, color: _kMuted)),
                    )
                  : ListView.builder(
                      controller: _scroll,
                      shrinkWrap: true,
                      itemExtent: _kRowHeight,
                      itemCount: _shown.length,
                      itemBuilder: (_, i) => _row(_shown[i], i == _highlight),
                    ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _row(Project p, bool highlighted) {
    final sub = [p.code, p.location].whereType<String>().where((s) => s.trim().isNotEmpty).join(' · ');
    final selected = p.id == widget.selectedId;
    return Material(
      color: highlighted ? _kHighlight : Colors.white,
      child: InkWell(
        onTap: () => _pick(p),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16),
          child: Row(
            children: [
              Expanded(
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(p.name,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600, color: _kInk)),
                    if (sub.isNotEmpty) ...[
                      const SizedBox(height: 2),
                      Text(sub,
                          overflow: TextOverflow.ellipsis, style: const TextStyle(fontSize: 12, color: _kMuted)),
                    ],
                  ],
                ),
              ),
              if (selected) const Icon(Icons.check, size: 18, color: _kAccent),
            ],
          ),
        ),
      ),
    );
  }
}
