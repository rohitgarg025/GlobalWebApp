import 'package:flutter/material.dart';

import '../../services/bbs_api.dart';
import '../../services/project_api.dart';
import 'bbs_common.dart';
import 'bbs_drawings_tab.dart';

/// Bar Bending Schedule: pick the project (a folder for its drawings), drop in structural drawings,
/// and each one comes back with its BBS, the specs read from it, the assumptions made and the
/// details missing. No settings to fill in: every drawing's specs come from the drawing itself.
class BbsScreen extends StatefulWidget {
  const BbsScreen({super.key});

  @override
  State<BbsScreen> createState() => _BbsScreenState();
}

class _BbsScreenState extends State<BbsScreen> {
  List<Project> _projects = [];
  Project? _project;
  BbsCatalog? _catalog;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final results = await Future.wait([ProjectApi.listProjects(), BbsApi.catalog()]);
      if (!mounted) return;
      setState(() {
        _projects = results[0] as List<Project>;
        _catalog = results[1] as BbsCatalog;
        if (_projects.length == 1) _project = _projects.first;
      });
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final project = _project;
    final catalog = _catalog;
    return Container(
      color: Colors.white,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(24, 20, 24, 0),
            child: Wrap(
              spacing: 16,
              runSpacing: 12,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                const Text(
                  'Bar Bending Schedule',
                  style: TextStyle(fontSize: 22, fontWeight: FontWeight.w700, color: kBbsInk),
                ),
                SizedBox(
                  width: 320,
                  child: DropdownButtonFormField<int>(
                    initialValue: project?.id,
                    isExpanded: true,
                    decoration: const InputDecoration(
                      labelText: 'Project',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                    items: [
                      for (final p in _projects)
                        DropdownMenuItem(value: p.id, child: Text(p.code == null ? p.name : '${p.name} (${p.code})')),
                    ],
                    onChanged: (id) => setState(() => _project = _projects.firstWhere((p) => p.id == id)),
                  ),
                ),
              ],
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 12, 24, 0),
              child: ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
            ),
          const SizedBox(height: 8),
          Expanded(
            child: project == null || catalog == null
                ? const Center(
                    child: Text('Choose a project to start.', style: TextStyle(color: kBbsMuted, fontSize: 15)),
                  )
                : BbsDrawingsTab(key: ValueKey('d${project.id}'), projectId: project.id, catalog: catalog),
          ),
        ],
      ),
    );
  }
}
