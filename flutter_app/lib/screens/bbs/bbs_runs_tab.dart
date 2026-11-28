import 'package:flutter/material.dart';

import '../../services/bbs_api.dart';
import 'bbs_common.dart';

/// Every BBS generated for the project, newest first, with revision and approval.
class BbsRunsTab extends StatefulWidget {
  final int projectId;
  final Future<void> Function(int runId) onOpen;
  const BbsRunsTab({super.key, required this.projectId, required this.onOpen});

  @override
  State<BbsRunsTab> createState() => _BbsRunsTabState();
}

class _BbsRunsTabState extends State<BbsRunsTab> {
  List<BbsRunSummary>? _runs;
  String? _error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await BbsApi.runs(widget.projectId);
      if (mounted) setState(() => _runs = r);
    } catch (e) {
      if (mounted) setState(() => _error = bbsErr(e));
    }
  }

  @override
  Widget build(BuildContext context) {
    final runs = _runs;
    return ListView(
      padding: const EdgeInsets.all(24),
      children: [
        const SectionTitle(
          'Schedules',
          subtitle: 'Generate a BBS from the Members tab. Approved schedules are locked; changes make a new revision.',
        ),
        if (_error != null) ErrorBanner(_error!),
        if (runs == null)
          const Center(child: CircularProgressIndicator())
        else if (runs.isEmpty)
          const Text('No schedules yet.', style: TextStyle(color: kBbsMuted))
        else
          for (final r in runs)
            InkWell(
              onTap: () async {
                await widget.onOpen(r.id);
                _load();
              },
              child: Container(
                padding: const EdgeInsets.symmetric(vertical: 12),
                decoration: const BoxDecoration(
                  border: Border(bottom: BorderSide(color: kBbsLine)),
                ),
                child: Row(
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text('${r.title} · R${r.revision}', style: const TextStyle(fontWeight: FontWeight.w600)),
                          const SizedBox(height: 2),
                          Text(
                            [
                              '${r.memberCount} member(s)',
                              fmtKg(r.totalKg),
                              r.approvedBy != null
                                  ? 'approved by ${r.approvedBy} on ${fmtDate(r.approvedAt)}'
                                  : 'by ${r.createdBy ?? '—'} on ${fmtDate(r.createdAt)}',
                            ].join(' · '),
                            style: const TextStyle(color: kBbsMuted, fontSize: 13),
                          ),
                        ],
                      ),
                    ),
                    StatusChip(r.status),
                    const Icon(Icons.chevron_right, color: kBbsMuted),
                  ],
                ),
              ),
            ),
      ],
    );
  }
}
