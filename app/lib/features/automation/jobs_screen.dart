import 'package:flutter/material.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

import '../../core/api_client.dart';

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

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh() async {
    setState(() => _loading = true);
    try {
      final rows = await widget.apiClient.listJobs();
      if (mounted) setState(() => _jobs = rows);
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
            TextField(controller: cronCtrl, decoration: const InputDecoration(labelText: 'Cron')),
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
      await widget.apiClient.createJob(
        name: nameCtrl.text.trim(),
        cronExpr: cronCtrl.text.trim(),
        prompt: promptCtrl.text.trim(),
      );
      await _refresh();
    }
    nameCtrl.dispose();
    cronCtrl.dispose();
    promptCtrl.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Scheduled Jobs'),
        actions: [
          IconButton(icon: const Icon(Icons.add), onPressed: _createJobDialog),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView.builder(
              itemCount: _jobs.length,
              itemBuilder: (_, idx) {
                final job = _jobs[idx];
                final id = '${job['id']}';
                final enabled = job['enabled'] == true;
                final lastStatus = job['last_status'] ?? 'never run';
                return Card(
                  margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                  child: ListTile(
                    title: Text('${job['name']}'),
                    subtitle: Text('${job['cron_expr']} • $lastStatus'),
                    trailing: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Switch(
                          value: enabled,
                          onChanged: (val) async {
                            await widget.apiClient.updateJob(id, enabled: val);
                            await _refresh();
                          },
                        ),
                        TextButton(
                          onPressed: () async {
                            await widget.apiClient.runJobNow(id);
                            await _refresh();
                          },
                          child: const Text('Run Now'),
                        ),
                        IconButton(
                          icon: const Icon(Icons.delete_outline),
                          onPressed: () async {
                            await widget.apiClient.deleteJob(id);
                            await _refresh();
                          },
                        ),
                      ],
                    ),
                  ),
                );
              },
            ),
    );
  }
}
