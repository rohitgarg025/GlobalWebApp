import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import '../../services/bbs_api.dart';
import '../../services/project_api.dart';
import 'bbs_common.dart';
import 'bbs_drawings_tab.dart';
import 'bbs_members_tab.dart';
import 'bbs_run_screen.dart';
import 'bbs_runs_tab.dart';
import 'bbs_settings_tab.dart';

/// Bar Bending Schedule module. Everyone gets one simple page: add drawings → they are read →
/// download the BBS (with a short "Needs attention" list). Engineers with approval rights (and
/// admins) can switch on the advanced tools: members, schedules with revisions, and settings.
class BbsScreen extends StatefulWidget {
  const BbsScreen({super.key});

  @override
  State<BbsScreen> createState() => _BbsScreenState();
}

class _BbsScreenState extends State<BbsScreen> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(length: 4, vsync: this);
  List<Project> _projects = [];
  Project? _project;
  BbsCatalog? _catalog;
  String? _error;
  int _refresh = 0; // bumps child tabs to reload after changes elsewhere
  bool _advanced = false;

  bool get _expert => AuthService.instance.isAdmin || AuthService.instance.modules.contains('bbs_approve');

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _tabs.dispose();
    super.dispose();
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

  Future<void> _openRun(int runId) async {
    final catalog = _catalog;
    if (catalog == null) return;
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => BbsRunScreen(runId: runId, catalog: catalog),
      ),
    );
    if (mounted) setState(() => _refresh++);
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
                    onChanged: (id) => setState(() {
                      _project = _projects.firstWhere((p) => p.id == id);
                      _refresh++;
                    }),
                  ),
                ),
                if (_expert)
                  TextButton.icon(
                    onPressed: () => setState(() {
                      _advanced = !_advanced;
                      if (!_advanced) _tabs.index = 0;
                    }),
                    icon: Icon(_advanced ? Icons.close : Icons.tune),
                    label: Text(_advanced ? 'Close advanced tools' : 'Advanced tools'),
                  ),
              ],
            ),
          ),
          if (_error != null)
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 12, 24, 0),
              child: ErrorBanner(_error!, onClose: () => setState(() => _error = null)),
            ),
          if (_advanced)
            TabBar(
              controller: _tabs,
              isScrollable: true,
              tabAlignment: TabAlignment.start,
              labelColor: kBbsInk,
              unselectedLabelColor: kBbsMuted,
              indicatorColor: kBbsAccent,
              padding: const EdgeInsets.symmetric(horizontal: 12),
              tabs: const [
                Tab(text: 'BBS'),
                Tab(text: 'Members'),
                Tab(text: 'Schedules'),
                Tab(text: 'Settings'),
              ],
            ),
          const Divider(height: 1, color: kBbsLine),
          Expanded(
            child: project == null || catalog == null
                ? const Center(
                    child: Text('Choose a project to start.', style: TextStyle(color: kBbsMuted, fontSize: 15)),
                  )
                : TabBarView(
                    controller: _tabs,
                    physics: _advanced ? null : const NeverScrollableScrollPhysics(),
                    children: [
                      BbsDrawingsTab(
                        key: ValueKey('d${project.id}'),
                        projectId: project.id,
                        catalog: catalog,
                        onChanged: () => setState(() => _refresh++),
                        onOpenRun: _openRun,
                      ),
                      BbsMembersTab(
                        key: ValueKey('m${project.id}-$_refresh'),
                        projectId: project.id,
                        catalog: catalog,
                        onUploadDrawing: () => _tabs.animateTo(0),
                        onRunCreated: _openRun,
                      ),
                      BbsRunsTab(key: ValueKey('r${project.id}-$_refresh'), projectId: project.id, onOpen: _openRun),
                      BbsSettingsTab(key: ValueKey('s${project.id}'), projectId: project.id, catalog: catalog),
                    ],
                  ),
          ),
        ],
      ),
    );
  }
}
