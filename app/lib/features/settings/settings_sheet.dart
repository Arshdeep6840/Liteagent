import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/api_client.dart';
import '../../core/secure_storage.dart';
import '../../core/theme.dart';
import '../automation/jobs_screen.dart';
import '../common/glass_orb.dart';
import '../device_control/device_control_screen.dart';
import '../memory/memory_screen.dart';
import '../notifications/notification_controller.dart';
import '../notifications/notification_panel.dart';
import '../offline/local_llm.dart';
import '../offline/model_manager.dart';
import '../permissions/permissions_screen.dart';
import '../profile/developer_profile.dart';
import '../voice/voice_settings_screen.dart';

class SettingsSheet extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;
  final String routePreference;
  final ValueChanged<String>? onRouteChanged;
  final ThemeController? themeController;
  final DeveloperProfileController? profileController;
  final NotificationController? notificationController;
  final OfflineLocalLlmService? localLlm;
  final ValueChanged<OfflineLocalLlmService?>? onLocalLlmChanged;
  final VoidCallback? onVoiceSettingsChanged;
  final VoidCallback onSaved;

  const SettingsSheet({
    super.key,
    required this.apiClient,
    required this.configStore,
    this.routePreference = 'auto',
    this.onRouteChanged,
    this.themeController,
    this.profileController,
    this.notificationController,
    this.localLlm,
    this.onLocalLlmChanged,
    this.onVoiceSettingsChanged,
    required this.onSaved,
  });

  @override
  State<SettingsSheet> createState() => _SettingsSheetState();
}

class _SettingsSheetState extends State<SettingsSheet> {
  late final TextEditingController _urlCtrl;
  late final TextEditingController _tokCtrl;
  late String _routePref;
  late final OfflineModelManager _modelManager;
  int _contextSize = OfflineModelManager.defaultContextSize;
  List<File> _localModels = [];
  bool _downloading = false;
  double _downloadProgress = 0.0;
  String? _modelStatus;
  Map<String, dynamic>? _health;
  Map<String, dynamic>? _metrics;
  List<Map<String, dynamic>> _tools = [];

  @override
  void initState() {
    super.initState();
    _urlCtrl = TextEditingController(text: widget.apiClient.baseUrl);
    _tokCtrl = TextEditingController(text: widget.apiClient.apiToken);
    _routePref = widget.routePreference;
    _modelManager = OfflineModelManager(localLlm: widget.localLlm);
    _load();
  }

  @override
  void didUpdateWidget(covariant SettingsSheet oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.localLlm != oldWidget.localLlm) {
      _modelManager.localLlm = widget.localLlm;
    }
  }

  Future<void> _activateLocalModel(File modelFile) async {
    OfflineModelPreset? preset;
    for (final candidate in OfflineModelManager.presets) {
      if (candidate.filename == modelFile.uri.pathSegments.last) {
        preset = candidate;
        break;
      }
    }
    final nextSize = preset?.contextSize ?? _contextSize;
    var llm = widget.localLlm;
    if (llm == null) {
      llm = OfflineLocalLlmService(
        modelPath: modelFile.path,
        contextSize: nextSize,
      );
      _modelManager.localLlm = llm;
      widget.onLocalLlmChanged?.call(llm);
    }
    await _modelManager.activateModel(modelFile.path, contextSize: nextSize);
    if (mounted) {
      setState(() => _contextSize = _modelManager.activeContextSize);
    }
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
      await _loadLocalModels();
    } catch (_) {
      if (mounted) setState(() => _health = null);
      await _loadLocalModels();
    }
  }

  Future<void> _loadLocalModels() async {
    try {
      await _modelManager.loadActivePref();
      final models = await _modelManager.listModels();
      if (mounted) {
        setState(() {
          _localModels = models;
          _contextSize = _modelManager.activeContextSize;
        });
      }
    } catch (_) {
      // Local model directory unavailable on this platform/test environment.
    }
  }

  Future<void> _generatePersonalToken() async {
    final url = _urlCtrl.text.trim();
    if (url.isNotEmpty) widget.apiClient.baseUrl = url;
    try {
      final res = await widget.apiClient.generatePersonalToken(label: 'mobile-app');
      final token = '${res['token'] ?? ''}';
      if (!mounted || token.isEmpty) return;
      final useIt = await showDialog<bool>(
        context: context,
        barrierDismissible: false,
        builder: (ctx) => AlertDialog(
          title: const Text('Your Personal Token'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.amber.withValues(alpha: 0.14),
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: Colors.amber.withValues(alpha: 0.5)),
                ),
                child: const Text(
                  'Warning: Generating a new token creates a fresh account. All previous '
                  'chats under another token will be lost from view unless you saved your '
                  'old token. Only a one-way hash is stored, so keep this token secure to '
                  'access your chats in the future on mobile and desktop.',
                  style: TextStyle(fontSize: 12.5, height: 1.4),
                ),
              ),
              const SizedBox(height: 12),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.black26,
                  borderRadius: BorderRadius.circular(8),
                ),
                child: SelectableText(
                  token,
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12),
                ),
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: token));
                  HapticFeedback.selectionClick();
                  ScaffoldMessenger.of(ctx).showSnackBar(
                    const SnackBar(
                      content: Text('Token copied! Save it somewhere safe.'),
                      duration: Duration(seconds: 2),
                    ),
                  );
                },
                icon: const Icon(Icons.copy_rounded, size: 16),
                label: const Text('Copy Token'),
              ),
            ],
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Close')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save & Use')),
          ],
        ),
      );
      if (useIt == true && mounted) {
        _tokCtrl.text = token;
        await widget.configStore.saveConfig(hubUrl: _urlCtrl.text, apiToken: token);
        widget.apiClient.apiToken = token;
        widget.onSaved();
        await _load();
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not generate token: $e')),
        );
      }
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

    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(title: const Text('Status & Tool Controls')),
        body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (widget.profileController != null)
            ListenableBuilder(
              listenable: widget.profileController!,
              builder: (context, _) {
                final p = widget.profileController!.profile;
                if (!p.shouldDisplay) return const SizedBox.shrink();
                return Padding(
                  padding: const EdgeInsets.only(bottom: 12),
                  child: Card(
                    child: ListTile(
                      leading: DeveloperProfileAvatar(
                        profile: p,
                        apiClient: widget.apiClient,
                        size: 40,
                      ),
                      title: Text(
                        p.displayName.isNotEmpty ? p.displayName : 'My Profile',
                        style: const TextStyle(fontWeight: FontWeight.w600),
                      ),
                      subtitle: p.professionalTitle.isNotEmpty
                          ? Text(
                              p.professionalTitle,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            )
                          : const Text('Developer Profile'),
                      trailing: const Icon(Icons.chevron_right_rounded),
                      onTap: () => showDeveloperProfileSheet(
                        context,
                        controller: widget.profileController!,
                      ),
                    ),
                  ),
                );
              },
            ),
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
            onPressed: _generatePersonalToken,
            icon: const Icon(Icons.key_outlined),
            label: const Text('Generate Personal Token'),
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
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => DeviceControlScreen(apiClient: widget.apiClient),
              ),
            ),
            icon: const Icon(Icons.phonelink_setup_outlined),
            label: const Text('PC & Mobile Control'),
          ),
          const SizedBox(height: 8),
          FilledButton.tonalIcon(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => PermissionsScreen(apiClient: widget.apiClient),
              ),
            ),
            icon: const Icon(Icons.shield_outlined),
            label: const Text('Permissions & Approvals'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => VoiceSettingsScreen(
                  apiClient: widget.apiClient,
                  onSettingsChanged: widget.onVoiceSettingsChanged,
                ),
              ),
            ),
            icon: const Icon(Icons.mic_outlined),
            label: const Text('Voice Assistant & Wake Word'),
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
          if (widget.notificationController != null) ...[
            const SizedBox(height: 10),
            Card(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 10, 12, 6),
                child: NotificationPreferencesCard(
                  controller: widget.notificationController!,
                ),
              ),
            ),
          ],
          const SizedBox(height: 12),
          const Divider(height: 28),
          const Text('Offline GGUF Models', style: TextStyle(fontWeight: FontWeight.bold)),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              OutlinedButton.icon(
                onPressed: _downloading
                    ? null
                    : () async {
                        final res = await FilePicker.platform.pickFiles();
                        if (res == null || res.files.single.path == null) return;
                        try {
                          await _modelManager.importLocalFile(File(res.files.single.path!));
                          final models = await _modelManager.listModels();
                          if (mounted) {
                            setState(() {
                              _localModels = models;
                              _modelStatus = 'Imported ${res.files.single.name}';
                            });
                          }
                        } catch (e) {
                          if (mounted) setState(() => _modelStatus = '$e');
                        }
                      },
                icon: const Icon(Icons.file_open_outlined),
                label: const Text('Pick Local .gguf'),
              ),
              for (final preset in OfflineModelManager.presets)
                OutlinedButton.icon(
                  onPressed: _downloading
                      ? null
                      : () async {
                          setState(() {
                            _downloading = true;
                            _downloadProgress = 0.0;
                            _modelStatus = 'Downloading ${preset.filename}…';
                          });
                          try {
                            await _modelManager.downloadModel(
                              url: Uri.parse(preset.url),
                              filename: preset.filename,
                              expectedSha256: preset.sha256,
                              onProgress: (rec, tot) {
                                if (mounted && tot > 0) {
                                  setState(() => _downloadProgress = rec / tot);
                                }
                              },
                            );
                            final models = await _modelManager.listModels();
                            if (mounted) {
                              setState(() {
                                _localModels = models;
                                _modelStatus = 'Downloaded ${preset.filename}';
                              });
                            }
                          } catch (e) {
                            if (mounted) setState(() => _modelStatus = '$e');
                          } finally {
                            if (mounted) setState(() => _downloading = false);
                          }
                        },
                  icon: const Icon(Icons.download_outlined),
                  label: Text(preset.name),
                ),
            ],
          ),
          if (_downloading) ...[
            const SizedBox(height: 8),
            LinearProgressIndicator(value: _downloadProgress > 0 ? _downloadProgress : null),
            TextButton(
              onPressed: _modelManager.cancelDownload,
              child: const Text('Cancel Download'),
            ),
          ],
          if (_modelStatus != null) ...[
            const SizedBox(height: 6),
            Text(_modelStatus!, style: const TextStyle(fontSize: 12)),
          ],
          for (final m in _localModels)
            ListTile(
              title: Text(m.uri.pathSegments.last),
              subtitle: Text(
                _modelManager.activeModelPath == m.path ? 'Active offline model' : 'Ready',
              ),
              trailing: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextButton(
                    onPressed: () => _activateLocalModel(m),
                    child: const Text('Activate'),
                  ),
                  IconButton(
                    icon: const Icon(Icons.delete_outline),
                    onPressed: () async {
                      final wasActive = _modelManager.activeModelPath == m.path ||
                          widget.localLlm?.modelPath == m.path;
                      await _modelManager.deleteModel(m.path);
                      if (wasActive) widget.onLocalLlmChanged?.call(null);
                      final models = await _modelManager.listModels();
                      if (mounted) setState(() => _localModels = models);
                    },
                  ),
                ],
              ),
            ),
          const SizedBox(height: 8),
          Row(
            children: [
              const Expanded(child: Text('Offline context window')),
              SegmentedButton<int>(
                segments: const [
                  ButtonSegment(value: 2048, label: Text('2K')),
                  ButtonSegment(value: 4096, label: Text('4K')),
                ],
                selected: {_contextSize},
                onSelectionChanged: (sel) async {
                  final next = sel.first;
                  await _modelManager.setActiveContextSize(next);
                  if (mounted) setState(() => _contextSize = next);
                },
              ),
            ],
          ),
          const Text(
            'Qwen3 1.7B uses 2K by default for the Galaxy M32 RAM budget; '
            'select 4K for longer conversations or stronger devices.',
            style: TextStyle(fontSize: 12),
          ),
          const Divider(height: 28),
          if (widget.themeController != null) ...[
            const Text('Appearance', style: TextStyle(fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            ValueListenableBuilder<ThemeMode>(
              valueListenable: widget.themeController!,
              builder: (_, mode, __) => SegmentedButton<ThemeMode>(
                segments: const [
                  ButtonSegment(
                    value: ThemeMode.dark,
                    icon: Icon(Icons.dark_mode_outlined, size: 16),
                    label: Text('Dark'),
                  ),
                  ButtonSegment(
                    value: ThemeMode.light,
                    icon: Icon(Icons.light_mode_outlined, size: 16),
                    label: Text('Light'),
                  ),
                  ButtonSegment(
                    value: ThemeMode.system,
                    icon: Icon(Icons.brightness_auto_outlined, size: 16),
                    label: Text('System'),
                  ),
                ],
                selected: {mode},
                onSelectionChanged: (sel) => widget.themeController!.setMode(sel.first),
              ),
            ),
            const Divider(height: 28),
          ],
          const Text('Model Routing', style: TextStyle(fontWeight: FontWeight.bold)),
          const SizedBox(height: 8),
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
                final prev = t['enabled'];
                setState(() => t['enabled'] = val);
                try {
                  await widget.apiClient.toggleTool(name: '${t['name']}', enabled: val);
                } catch (e) {
                  if (!mounted) return;
                  setState(() => t['enabled'] = prev);
                  if (context.mounted) {
                    ScaffoldMessenger.of(context).showSnackBar(
                      SnackBar(content: Text('Toggle failed: $e')),
                    );
                  }
                }
              },
            ),
          ),
        ],
      ),
      ),
    );
  }
}
