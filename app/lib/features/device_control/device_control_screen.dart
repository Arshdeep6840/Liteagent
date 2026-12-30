import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../common/glass_orb.dart';
import 'mobile_bridge.dart';

class DeviceControlScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;

  const DeviceControlScreen({super.key, required this.apiClient});

  @override
  State<DeviceControlScreen> createState() => _DeviceControlScreenState();
}

class _DeviceControlScreenState extends State<DeviceControlScreen> {
  Map<String, dynamic>? _controlStatus;
  List<Map<String, dynamic>> _devices = [];
  List<Map<String, dynamic>> _audit = [];
  String? _message;
  bool _loading = true;
  bool _registering = false;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() => _loading = true);
    try {
      final st = await widget.apiClient.getControlStatus();
      final devs = await widget.apiClient.listDevices();
      final aud = await widget.apiClient.listAuditLog(limit: 25);
      if (mounted) {
        setState(() {
          _controlStatus = st;
          _devices = devs;
          _audit = aud;
          _message = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _message = 'Failed to load control data: $e');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _registerThisDevice() async {
    if (_registering) return;
    setState(() => _registering = true);
    try {
      final info = await MobileDeviceBridge.getDeviceInfo();
      final platform = (info['platform'] ?? 'android').toString();
      final supported = {'windows', 'linux', 'macos', 'android', 'ios'};
      final resolvedPlatform = supported.contains(platform) ? platform : 'android';
      final deviceName = (info['model'] ?? info['name'] ?? 'LiteAgent Device').toString().trim();
      final slug = deviceName
          .toLowerCase()
          .replaceAll(RegExp(r'[^a-z0-9]+'), '-')
          .replaceAll(RegExp(r'^-+|-+$'), '');
      final stableId = '$resolvedPlatform-${slug.isEmpty ? 'device' : slug}';
      final caps = (info['capabilities'] as List?)?.map((e) => e.toString()).toList() ?? [];
      final alreadyExists = _devices.any(
        (d) =>
            d['id'] == stableId ||
            (d['name']?.toString().toLowerCase() == deviceName.toLowerCase() &&
                d['platform']?.toString().toLowerCase() == resolvedPlatform.toLowerCase()),
      );
      await widget.apiClient.registerDevice(
        deviceId: stableId,
        name: deviceName,
        platform: resolvedPlatform,
        capabilities: caps,
      );
      if (mounted) {
        setState(
          () => _message = alreadyExists
              ? 'Device updated (already registered).'
              : 'Registered this device with Hub.',
        );
      }
      await _load();
    } catch (e) {
      if (mounted) setState(() => _message = 'Register failed: $e');
    } finally {
      if (mounted) setState(() => _registering = false);
    }
  }

  Future<void> _triggerEmergencyStop() async {
    try {
      final res = await widget.apiClient.emergencyStop();
      if (mounted) {
        setState(() {
          _message = 'Emergency Stop engaged '
              '(tasks: ${res['active_tasks_cancelled']}, approvals: ${res['approvals_rejected']}).';
        });
      }
      await _load();
    } catch (e) {
      if (mounted) setState(() => _message = 'Emergency stop failed: $e');
    }
  }

  Future<void> _resetEmergencyStop() async {
    try {
      await widget.apiClient.resetEmergencyStop();
      if (mounted) setState(() => _message = 'Emergency Stop reset.');
      await _load();
    } catch (e) {
      if (mounted) setState(() => _message = 'Reset failed: $e');
    }
  }

  @override
  Widget build(BuildContext context) {
    final stopped = _controlStatus?['emergency_stopped'] == true;
    final roots = (_controlStatus?['allowed_roots'] as List?)?.join(', ') ?? '-';

    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          title: const Text('PC & Mobile Control'),
          actions: [
            IconButton(icon: const Icon(Icons.refresh), onPressed: _load),
          ],
        ),
        body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(16),
              children: [
                Card(
                  color: stopped ? const Color(0xFF450A0A) : null,
                  child: Padding(
                    padding: const EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          stopped ? 'EMERGENCY STOP ENGAGED' : 'Autonomous Control Ready',
                          style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16),
                        ),
                        const SizedBox(height: 6),
                        Text('Allowed roots: $roots', style: const TextStyle(fontSize: 12)),
                        const SizedBox(height: 10),
                        Wrap(
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            FilledButton.icon(
                              style: FilledButton.styleFrom(backgroundColor: Colors.redAccent),
                              onPressed: _triggerEmergencyStop,
                              icon: const Icon(Icons.stop_circle_outlined),
                              label: const Text('Emergency Stop'),
                            ),
                            if (stopped)
                              OutlinedButton.icon(
                                onPressed: _resetEmergencyStop,
                                icon: const Icon(Icons.play_arrow),
                                label: const Text('Reset Stop'),
                              ),
                            OutlinedButton.icon(
                              onPressed: _registering ? null : _registerThisDevice,
                              icon: const Icon(Icons.devices_outlined),
                              label: Text(_registering ? 'Registering…' : 'Register This Device'),
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                ),
                if (_message != null) ...[
                  const SizedBox(height: 8),
                  Text(_message!, style: const TextStyle(color: Colors.amber)),
                ],
                if (!kIsWeb) ...[
                  const SizedBox(height: 12),
                  const Text('Quick Mobile Actions', style: TextStyle(fontWeight: FontWeight.bold)),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      OutlinedButton.icon(
                        onPressed: () => MobileDeviceBridge.openSettings(),
                        icon: const Icon(Icons.settings_outlined),
                        label: const Text('Open Settings'),
                      ),
                      OutlinedButton.icon(
                        onPressed: () => MobileDeviceBridge.openSettings(section: 'notifications'),
                        icon: const Icon(Icons.notifications_active_outlined),
                        label: const Text('Notification Access'),
                      ),
                    ],
                  ),
                ],
                const Divider(height: 28),
                Text('Paired Devices (${_devices.length})',
                    style: const TextStyle(fontWeight: FontWeight.bold)),
                const SizedBox(height: 6),
                if (_devices.isEmpty)
                  const Text('No devices paired yet.')
                else
                  for (final d in _devices)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      leading: const Icon(Icons.smartphone),
                      title: Text('${d['name']} (${d['platform']})'),
                      subtitle: Text('Status: ${d['status']}'),
                    ),
                const Divider(height: 28),
                Text('Recent Audit Log (${_audit.length})',
                    style: const TextStyle(fontWeight: FontWeight.bold)),
                const SizedBox(height: 6),
                for (final a in _audit)
                  ListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    title: Text('T${a['risk_tier']} ${a['tool_name']} [${a['approval_status']}]'),
                    subtitle: Text('${a['output_preview'] ?? ''}',
                        maxLines: 1, overflow: TextOverflow.ellipsis),
                  ),
              ],
            ),
      ),
    );
  }
}
