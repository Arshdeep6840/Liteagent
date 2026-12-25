import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/secure_storage.dart';
import '../automation/jobs_screen.dart';
import '../memory/memory_screen.dart';

class SettingsSheet extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;
  final String routePreference;
  final ValueChanged<String>? onRouteChanged;
  final VoidCallback onSaved;

  const SettingsSheet({
    super.key,
    required this.apiClient,
    required this.configStore,
    this.routePreference = 'auto',
    this.onRouteChanged,
    required this.onSaved,
  });

  @override
  State<SettingsSheet> createState() => _SettingsSheetState();
}

class _SettingsSheetState extends State<SettingsSheet> {
  late final TextEditingController _urlCtrl;
  late final TextEditingController _tokCtrl;
  late String _routePref;
  Map<String, dynamic>? _health;
  Map<String, dynamic>? _metrics;
  List<Map<String, dynamic>> _tools = [];

  @override
  void initState() {
    super.initState();
    _urlCtrl = TextEditingController(text: widget.apiClient.baseUrl);
    _tokCtrl = TextEditingController(text: widget.apiClient.apiToken);
    _routePref = widget.routePreference;
    _load();
  }

  Future<void> _load() async {
    try {
      final h = await widget.apiClient.getHealth();
      final t = await widget.apiClient.listTools();
      Map<String, dynamic>? m;
      try {
        m = await widget.apiClient.getMetrics();
      } catch (_) {}
      if (mounted) {
        setState(() {
          _health = h;
          _metrics = m;
          _tools = t;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _health = null);
    }
  }

  @override
  void dispose() {
    _urlCtrl.dispose();
    _tokCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isOnline = _health != null;
    final badgeText = isOnline ? 'Online via Private Mesh' : 'Offline Local Mode';
    final activeModel = _health?['active_model'] ?? 'unknown';

    return Scaffold(
      appBar: AppBar(title: const Text('Status & Tool Controls')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Chip(
            avatar: Icon(
              isOnline ? Icons.cloud_done_outlined : Icons.cloud_off_outlined,
              size: 18,
            ),
            label: Text(badgeText),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _urlCtrl,
            decoration: const InputDecoration(labelText: 'Hub URL (Tailscale HTTPS)'),
          ),
          const SizedBox(height: 12),
          TextField(
            controller: _tokCtrl,
            obscureText: true,
            decoration: const InputDecoration(labelText: 'Bearer Token (Secure Storage)'),
          ),
          const SizedBox(height: 12),
          FilledButton(
            onPressed: () async {
              await widget.configStore.saveConfig(
                hubUrl: _urlCtrl.text,
                apiToken: _tokCtrl.text,
              );
              widget.apiClient.baseUrl = _urlCtrl.text.trim();
              widget.apiClient.apiToken = _tokCtrl.text.trim();
              widget.onSaved();
              await _load();
            },
            child: const Text('Save Securely'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => MemoryScreen(apiClient: widget.apiClient)),
            ),
            icon: const Icon(Icons.psychology_outlined),
            label: const Text('Manage Long-Term Memory'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(builder: (_) => JobsScreen(apiClient: widget.apiClient)),
            ),
            icon: const Icon(Icons.schedule_outlined),
            label: const Text('Scheduled Jobs'),
          ),
          const Divider(height: 28),
          Text(
            'Model: $activeModel • Status: ${_health?['status'] ?? 'offline'} '
            '• RSS: ${_health?['rss_mb'] ?? '?'} MB',
          ),
          if (_metrics != null) ...[
            const SizedBox(height: 10),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      '7-Day Observability',
                      style: TextStyle(fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      'Runs: ${_metrics!['total_runs'] ?? 0} • '
                      'Median TTFT: ${_metrics!['median_ttft_ms'] ?? '-'} ms • '
                      'Schema OK: ${(((_metrics!['schema_valid_rate'] ?? 1.0) as num) * 100).toStringAsFixed(0)}%',
                    ),
                    Text(
                      'Peak RSS: ${_metrics!['peak_rss_mb'] ?? _metrics!['rss_mb'] ?? '?'} MB',
                    ),
                  ],
                ),
              ),
            ),
          ],
          const SizedBox(height: 12),
          SegmentedButton<String>(
            segments: const [
              ButtonSegment(value: 'auto', label: Text('Auto')),
              ButtonSegment(value: 'fast', label: Text('Fast')),
              ButtonSegment(value: 'heavy', label: Text('Heavy')),
            ],
            selected: {_routePref},
            onSelectionChanged: (sel) {
              setState(() => _routePref = sel.first);
              widget.onRouteChanged?.call(_routePref);
            },
          ),
          const SizedBox(height: 12),
          ..._tools.map(
            (t) => SwitchListTile(
              title: Text('${t['name']} (Tier ${t['risk_tier']})'),
              subtitle: Text('${t['server_name']}'),
              value: t['enabled'] == true,
              onChanged: (val) async {
                await widget.apiClient.toggleTool(name: '${t['name']}', enabled: val);
                await _load();
              },
            ),
          ),
        ],
      ),
    );
  }
}
