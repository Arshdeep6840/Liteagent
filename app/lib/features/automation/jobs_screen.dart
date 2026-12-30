import 'package:flutter/material.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../common/glass_orb.dart';
import '../common/ui_components.dart';

/// Bridges incoming SSE `approval_required` events to local OS notifications.
class LocalApprovalNotifier {
  final FlutterLocalNotificationsPlugin _plugin;
  bool _initialized = false;

  LocalApprovalNotifier({FlutterLocalNotificationsPlugin? plugin})
      : _plugin = plugin ?? FlutterLocalNotificationsPlugin();

  Future<void> init({void Function(String? payload)? onTap}) async {
    if (_initialized) return;
    try {
      const settings = InitializationSettings(
        android: AndroidInitializationSettings('@mipmap/ic_launcher'),
        iOS: DarwinInitializationSettings(),
        macOS: DarwinInitializationSettings(),
        linux: LinuxInitializationSettings(defaultActionName: 'Open Approval'),
      );
      await _plugin.initialize(
        settings,
        onDidReceiveNotificationResponse: (resp) => onTap?.call(resp.payload),
      );
      _initialized = true;
    } catch (_) {
      // Safe fallback in headless tests / unsupported platforms
    }
  }

  Future<void> showApprovalAlert({
    required String approvalId,
    required String toolName,
    required int riskTier,
  }) async {
    if (!_initialized) return;
    try {
      const details = NotificationDetails(
        android: AndroidNotificationDetails(
          'liteagent_hitl',
          'HITL Approvals',
          importance: Importance.high,
          priority: Priority.high,
        ),
        iOS: DarwinNotificationDetails(),
        macOS: DarwinNotificationDetails(),
      );
      await _plugin.show(
        approvalId.hashCode,
        'Approval Required (Tier $riskTier)',
        'Tap to review $toolName',
        details,
        payload: approvalId,
      );
    } catch (_) {}
  }
}

class JobsScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const JobsScreen({super.key, required this.apiClient});

  @override
  State<JobsScreen> createState() => _JobsScreenState();
}

class _JobsScreenState extends State<JobsScreen> {
  List<Map<String, dynamic>> _jobs = [];
  bool _loading = true;
  String? _error;

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final rows = await widget.apiClient.listJobs();
      if (mounted) setState(() => _jobs = rows);
    } catch (e) {
      if (mounted) setState(() => _error = 'Failed to load scheduled jobs: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _createJobDialog() async {
    final nameCtrl = TextEditingController();
    final cronCtrl = TextEditingController(text: '0 8 * * *');
    final promptCtrl = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('New Scheduled Job'),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            TextField(controller: nameCtrl, decoration: const InputDecoration(labelText: 'Name')),
            const SizedBox(height: LiteAgentTokens.sm),
            TextField(controller: cronCtrl, decoration: const InputDecoration(labelText: 'Cron')),
            const SizedBox(height: LiteAgentTokens.sm),
            TextField(
              controller: promptCtrl,
              decoration: const InputDecoration(labelText: 'Prompt'),
              maxLines: 3,
            ),
          ],
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Create')),
        ],
      ),
    );
    if (ok == true && nameCtrl.text.trim().isNotEmpty && promptCtrl.text.trim().isNotEmpty) {
      try {
        await widget.apiClient.createJob(
          name: nameCtrl.text.trim(),
          cronExpr: cronCtrl.text.trim(),
          prompt: promptCtrl.text.trim(),
        );
        await _refresh();
      } catch (e) {
        if (mounted) setState(() => _error = 'Create failed: $e');
      }
    }
    nameCtrl.dispose();
    cronCtrl.dispose();
    promptCtrl.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          title: const Text('Scheduled Jobs'),
          actions: [
            IconButton(
              tooltip: 'New job',
              icon: const Icon(Icons.add),
              onPressed: _createJobDialog,
            ),
          ],
        ),
        body: Column(
        children: [
          if (_error != null)
            Padding(
              padding: const EdgeInsets.all(LiteAgentTokens.lg),
              child: ErrorBannerView(message: _error!, onRetry: _refresh),
            ),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _jobs.isEmpty
                    ? EmptyStateView(
                        icon: Icons.schedule_outlined,
                        title: 'No scheduled jobs',
                        subtitle: 'Automate recurring prompts safely (Tier 1/2 actions pause for approval).',
                        action: FilledButton.icon(
                          onPressed: _createJobDialog,
                          icon: const Icon(Icons.add, size: 18),
                          label: const Text('Create Job'),
                        ),
                      )
                    : ListView.separated(
                        padding: const EdgeInsets.all(LiteAgentTokens.lg),
                        itemCount: _jobs.length,
                        separatorBuilder: (_, __) => const SizedBox(height: 8),
                        itemBuilder: (_, idx) {
                          final job = _jobs[idx];
                          final id = '${job['id']}';
                          final enabled = job['enabled'] == true;
                          final lastStatus = job['last_status'] ?? 'never run';
                          return Card(
                            child: Padding(
                              padding: const EdgeInsets.all(LiteAgentTokens.md),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Expanded(
                                        child: Text(
                                          '${job['name']}',
                                          style: const TextStyle(fontWeight: FontWeight.w600),
                                        ),
                                      ),
                                      Switch(
                                        value: enabled,
                                        onChanged: (val) async {
                                          try {
                                            await widget.apiClient.updateJob(id, enabled: val);
                                            await _refresh();
                                          } catch (e) {
                                            if (mounted) {
                                              setState(() => _error = 'Update failed: $e');
                                            }
                                          }
                                        },
                                      ),
                                    ],
                                  ),
                                  Text(
                                    '${job['cron_expr']} • $lastStatus',
                                    style: Theme.of(context).textTheme.bodySmall,
                                  ),
                                  const SizedBox(height: 8),
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.end,
                                    children: [
                                      TextButton.icon(
                                        onPressed: () async {
                                          try {
                                            await widget.apiClient.runJobNow(id);
                                            await _refresh();
                                          } catch (e) {
                                            if (mounted) {
                                              setState(() => _error = 'Run failed: $e');
                                            }
                                          }
                                        },
                                        icon: const Icon(Icons.play_arrow, size: 18),
                                        label: const Text('Run Now'),
                                      ),
                                      IconButton(
                                        tooltip: 'Delete job',
                                        icon: const Icon(Icons.delete_outline),
                                        onPressed: () async {
                                          try {
                                            await widget.apiClient.deleteJob(id);
                                            await _refresh();
                                          } catch (e) {
                                            if (mounted) {
                                              setState(() => _error = 'Delete failed: $e');
                                            }
                                          }
                                        },
                                      ),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
          ),
        ],
      ),
      ),
    );
  }
}
