import 'package:flutter/material.dart';

import '../../services/auth_service.dart';
import 'qp_pqs_tab.dart';
import 'qp_summary_tab.dart';
import 'qp_widgets.dart';

/// Quarterly Plan: Summary Sheet across all projects (only for roles with all-project access),
/// and the Quantity Planning Sheet (PQS) for everyone with the module.
class QuarterlyPlanScreen extends StatelessWidget {
  const QuarterlyPlanScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final pad = MediaQuery.sizeOf(context).width < 600 ? 12.0 : 24.0;
    // The Summary Sheet compares every project, so only all-project roles get it.
    final showSummary = AuthService.instance.hasAllProjects;
    final tabs = <Tab>[
      if (showSummary)
        const Tab(icon: Icon(Icons.summarize_outlined, size: 18), iconMargin: EdgeInsets.zero, height: 44, text: 'Summary Sheet'),
      const Tab(icon: Icon(Icons.edit_note, size: 18), iconMargin: EdgeInsets.zero, height: 44, text: 'Quantity Planning Sheet'),
    ];
    final views = <Widget>[
      if (showSummary) const QpSummaryTab(),
      const QpPqsTab(),
    ];
    return DefaultTabController(
      length: tabs.length,
      child: Column(
        children: [
          Container(
            color: Colors.white,
            padding: EdgeInsets.fromLTRB(pad, 16, pad, 0),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Container(
                      padding: const EdgeInsets.all(8),
                      decoration: BoxDecoration(
                        color: kQpBrand.withValues(alpha: 0.1),
                        borderRadius: BorderRadius.circular(8),
                      ),
                      child: const Icon(Icons.event_note, color: kQpBrand, size: 22),
                    ),
                    const SizedBox(width: 12),
                    const Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text('Quarterly Plan',
                              style: TextStyle(fontSize: 18, fontWeight: FontWeight.w700, color: kQpInk)),
                          Text('Head office · planned vs achieved quantities across projects',
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(fontSize: 12, color: Colors.grey)),
                        ],
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                TabBar(
                  isScrollable: true,
                  tabAlignment: TabAlignment.start,
                  labelColor: kQpBrand,
                  unselectedLabelColor: kQpMuted,
                  indicatorColor: kQpBrand,
                  labelStyle: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
                  tabs: tabs,
                ),
              ],
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: TabBarView(
              physics: const NeverScrollableScrollPhysics(),
              children: views,
            ),
          ),
        ],
      ),
    );
  }
}
