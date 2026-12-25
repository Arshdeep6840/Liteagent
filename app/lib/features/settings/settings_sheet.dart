import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/secure_storage.dart';

class SettingsSheet extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;
  final VoidCallback onSaved;

  const SettingsSheet({
    super.key,
    required this.apiClient,
    required this.configStore,
    required this.onSaved,
  });

  @override
  State<SettingsSheet> createState() => _SettingsSheetState();
}

class _SettingsSheetState extends State<SettingsSheet> {
  late final TextEditingController _urlCtrl;
  late final TextEditingController _tokCtrl;
  Map<String, dynamic>? _health;
  List<Map<String, dynamic>> _tools = [];

  @override
  void initState() {
    super.initState();
    _urlCtrl = TextEditingController(text: widget.apiClient.baseUrl);
    _tokCtrl = TextEditingController(text: widget.apiClient.apiToken);
    _load();
  }

  Future<void> _load() async {
    try {
      final h = await widget.apiClient.getHealth();
      final t = await widget.apiClient.listTools();
      if (mounted) {
        setState(() {
          _health = h;
          _tools = t;
        });
      }
    } catch (_) {
      // ignore when disconnected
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
    return Scaffold(
      appBar: AppBar(title: const Text('Status & Tool Controls')),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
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
          const Divider(height: 28),
          Text('Status: ${_health?['status'] ?? 'offline'} • RSS: ${_health?['rss_mb'] ?? '?'} MB'),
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
