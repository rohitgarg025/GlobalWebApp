import 'package:flutter/material.dart';

import 'qp_summary_tab.dart';
import 'qp_widgets.dart';

/// Quarterly Plan (head office): Summary Sheet across projects, and Create PQS (phase 2).
class QuarterlyPlanScreen extends StatelessWidget {
  const QuarterlyPlanScreen({super.key});

  @override
  Widget build(BuildContext context) {
    final pad = MediaQuery.sizeOf(context).width < 600 ? 12.0 : 24.0;
    return DefaultTabController(
      length: 2,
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
                const TabBar(
                  isScrollable: true,
                  tabAlignment: TabAlignment.start,
                  labelColor: kQpBrand,
                  unselectedLabelColor: kQpMuted,
                  indicatorColor: kQpBrand,
                  labelStyle: TextStyle(fontSize: 14, fontWeight: FontWeight.w600),
                  tabs: [
                    Tab(icon: Icon(Icons.summarize_outlined, size: 18), iconMargin: EdgeInsets.zero, height: 44, text: 'Summary Sheet'),
                    Tab(icon: Icon(Icons.edit_note, size: 18), iconMargin: EdgeInsets.zero, height: 44, text: 'Create PQS'),
                  ],
                ),
              ],
            ),
          ),
          const Divider(height: 1),
          const Expanded(
            child: TabBarView(
              physics: NeverScrollableScrollPhysics(),
              children: [
                QpSummaryTab(),
                _PqsComingSoon(),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _PqsComingSoon extends StatelessWidget {
  const _PqsComingSoon();

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Column(mainAxisSize: MainAxisSize.min, children: [
        Icon(Icons.construction_outlined, size: 48, color: Colors.grey.shade400),
        const SizedBox(height: 12),
        const Text('Create PQS — Planned Quantity Sheet',
            style: TextStyle(fontSize: 16, fontWeight: FontWeight.w700, color: kQpInk)),
        const SizedBox(height: 4),
        const Text('Coming in phase 2.', style: TextStyle(color: kQpMuted)),
      ]),
    );
  }
}
