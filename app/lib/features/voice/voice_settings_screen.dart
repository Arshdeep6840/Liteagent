import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../common/glass_orb.dart';
import '../device_control/mobile_bridge.dart';
import 'mobile_wake_service.dart';
import 'voice_controller.dart';

/// Persisted per-user Voice Assistant & "Hey Lite" Wake Word settings screen.
class VoiceSettingsScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final VoiceLoopClient? voiceClient;
  final VoidCallback? onSettingsChanged;

  const VoiceSettingsScreen({
    super.key,
    required this.apiClient,
    this.voiceClient,
    this.onSettingsChanged,
  });

  @override
  State<VoiceSettingsScreen> createState() => _VoiceSettingsScreenState();
}

class _VoiceSettingsScreenState extends State<VoiceSettingsScreen> {
  late final VoiceLoopClient _voice;
  late final bool _ownsVoiceClient;
  late final TextEditingController _phraseCtrl;
  VoiceSettings _settings = const VoiceSettings();
  VoiceEngineStatus? _status;
  bool _loading = true;
  bool _saving = false;
  bool _bgWakeEnabled = false;
  bool _bgWakeRunning = false;
  bool _batteryUnrestricted = true;
  bool _overlayAllowed = false;
  String? _error;

  static const _languages = <(String, String)>[
    ('en-US', 'English (US)'),
    ('en-IN', 'English (India)'),
    ('en-GB', 'English (UK)'),
    ('hi-IN', 'Hindi (India)'),
    ('pa-IN', 'Punjabi (India)'),
  ];

  @override
  void initState() {
    super.initState();
    _ownsVoiceClient = widget.voiceClient == null;
    _voice = widget.voiceClient ??
        VoiceLoopClient(
          baseUrl: widget.apiClient.baseUrl,
          apiToken: widget.apiClient.apiToken,
        );
    _phraseCtrl = TextEditingController(text: _settings.wakePhrase);
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final st = await _voice.getStatus();
      final cfg = await _voice.getSettings();
      var bgEnabled = false;
      var bgRunning = false;
      var batteryOk = true;
      var overlayOk = false;
      if (BackgroundWakeWordBridge.isSupported) {
        final bg = await BackgroundWakeWordBridge.getState();
        bgEnabled = bg['enabled'] == true;
        bgRunning = bg['running'] == true;
        batteryOk = await BackgroundWakeWordBridge.isIgnoringBatteryOptimizations();
        overlayOk = await BackgroundWakeWordBridge.canDrawOverlays();
      }
      if (!mounted) return;
      setState(() {
        _status = st;
        _settings = cfg;
        _bgWakeEnabled = bgEnabled;
        _bgWakeRunning = bgRunning;
        _batteryUnrestricted = batteryOk;
        _overlayAllowed = overlayOk;
        _phraseCtrl.text = cfg.wakePhrase;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = 'Could not load voice settings: $e';
        _loading = false;
      });
    }
  }

  Future<void> _update(VoiceSettings next) async {
    final prev = _settings;
    setState(() {
      _settings = next;
      _saving = true;
    });
    try {
      final saved = await _voice.saveSettings(next);
      if (!mounted) return;
      setState(() {
        _settings = saved;
        _saving = false;
      });
      widget.onSettingsChanged?.call();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _settings = prev;
        _saving = false;
      });
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Save failed: $e')),
      );
    }
  }

  Future<void> _toggleBackgroundWake(bool enable) async {
    if (!BackgroundWakeWordBridge.isSupported) return;
    setState(() {
      _bgWakeEnabled = enable;
      _saving = true;
    });
    try {
      if (enable) {
        final ensured = _settings.copyWith(
          enabled: true,
          wakeWordEnabled: true,
          mode: 'continuous',
        );
        final saved = await _voice.saveSettings(ensured);
        final ok = await BackgroundWakeWordBridge.start(
          baseUrl: widget.apiClient.baseUrl,
          apiToken: widget.apiClient.apiToken,
          settings: saved,
        );
        if (!mounted) return;
        setState(() {
          _settings = saved;
          _bgWakeRunning = ok;
          _bgWakeEnabled = ok;
          _saving = false;
        });
        if (!ok) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Could not start background wake word — check microphone permission.'),
            ),
          );
        }
      } else {
        await BackgroundWakeWordBridge.stop();
        if (!mounted) return;
        setState(() {
          _bgWakeRunning = false;
          _saving = false;
        });
      }
      widget.onSettingsChanged?.call();
    } catch (e) {
      if (!mounted) return;
      setState(() => _saving = false);
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text('Background wake word update failed: $e')),
      );
    }
  }

  Future<void> _requestBatteryExemption() async {
    await BackgroundWakeWordBridge.requestIgnoreBatteryOptimizations();
    await Future<void>.delayed(const Duration(seconds: 1));
    final ok = await BackgroundWakeWordBridge.isIgnoringBatteryOptimizations();
    if (mounted) setState(() => _batteryUnrestricted = ok);
  }

  Future<void> _requestOverlayPermission() async {
    await BackgroundWakeWordBridge.requestOverlayPermission();
    await Future<void>.delayed(const Duration(seconds: 1));
    final ok = await BackgroundWakeWordBridge.canDrawOverlays();
    if (mounted) setState(() => _overlayAllowed = ok);
  }

  @override
  void dispose() {
    _phraseCtrl.dispose();
    if (_ownsVoiceClient) _voice.dispose();
    super.dispose();
  }

  Widget _badge(String label, bool ok) {
    final color = ok ? LiteAgentTokens.success : LiteAgentTokens.warning;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.14),
        borderRadius: BorderRadius.circular(999),
      ),
      child: Text(
        label,
        style: TextStyle(fontSize: 11, fontWeight: FontWeight.w700, color: color),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final isMobile = !kIsWeb && (Platform.isAndroid || Platform.isIOS);
    return LiteAgentAtmosphericBackdrop(
      glowCenter: const Alignment(0.25, -0.85),
      child: Scaffold(
        backgroundColor: Colors.transparent,
        appBar: AppBar(
          title: const Text('Voice Assistant'),
          actions: [
            if (_saving)
              const Padding(
                padding: EdgeInsets.only(right: 16),
                child: Center(
                  child: SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
                ),
              ),
          ],
        ),
        body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.all(16),
              children: [
                if (_error != null)
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(12),
                      child: Row(
                        children: [
                          const Icon(Icons.error_outline, color: LiteAgentTokens.danger),
                          const SizedBox(width: 8),
                          Expanded(child: Text(_error!, style: const TextStyle(fontSize: 13))),
                          TextButton(onPressed: _load, child: const Text('Retry')),
                        ],
                      ),
                    ),
                  ),
                if (_status != null)
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.all(14),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text(
                            'Engine Status',
                            style: TextStyle(fontWeight: FontWeight.w700),
                          ),
                          const SizedBox(height: 8),
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              const Text('Acoustic Wake Word'),
                              _badge(
                                _status!.wakeWordAvailable
                                    ? 'openWakeWord ready'
                                    : 'No hey_lite.onnx',
                                _status!.wakeWordAvailable,
                              ),
                            ],
                          ),
                          const SizedBox(height: 6),
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              const Text('Speech-to-Text'),
                              _badge(
                                _status!.sttAvailable ? 'faster-whisper' : 'Not installed',
                                _status!.sttAvailable,
                              ),
                            ],
                          ),
                          const SizedBox(height: 6),
                          Row(
                            mainAxisAlignment: MainAxisAlignment.spaceBetween,
                            children: [
                              const Text('Text-to-Speech'),
                              _badge(
                                _status!.ttsAvailable ? 'piper-tts' : 'Not installed',
                                _status!.ttsAvailable,
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                const SizedBox(height: 8),
                SwitchListTile(
                  title: const Text('Enable Voice Assistant'),
                  subtitle: const Text('Voice commands use identical permissions & HITL gates'),
                  value: _settings.enabled,
                  onChanged: (v) => _update(_settings.copyWith(enabled: v)),
                ),
                SwitchListTile(
                  title: const Text('Enable Wake Word'),
                  subtitle: Text(
                    isMobile
                        ? 'Foreground "Hey Lite" detection via Hub openWakeWord'
                        : 'Requires local openWakeWord + hey_lite.onnx model',
                  ),
                  value: _settings.wakeWordEnabled,
                  onChanged: (v) => _update(
                    v
                        ? _settings.copyWith(
                            wakeWordEnabled: true,
                            enabled: true,
                            mode: 'continuous',
                          )
                        : _settings.copyWith(wakeWordEnabled: false),
                  ),
                ),
                if (BackgroundWakeWordBridge.isSupported) ...[
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 6),
                      child: Column(
                        children: [
                          SwitchListTile(
                            title: const Text('Keep Listening When Closed'),
                            subtitle: Text(
                              _bgWakeRunning
                                  ? 'Active in background — persistent notification shown'
                                  : 'Listen for "${_settings.wakePhrase}" even when app is closed or screen is off',
                            ),
                            value: _bgWakeEnabled,
                            onChanged: _toggleBackgroundWake,
                          ),
                          Padding(
                            padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                const Expanded(
                                  child: Text(
                                    'Samsung/Android Battery Sleep',
                                    style: TextStyle(fontSize: 12.5),
                                  ),
                                ),
                                _batteryUnrestricted
                                    ? _badge('Unrestricted', true)
                                    : TextButton.icon(
                                        onPressed: _requestBatteryExemption,
                                        icon: const Icon(Icons.battery_saver_outlined, size: 16),
                                        label: const Text('Allow Unrestricted'),
                                      ),
                              ],
                            ),
                          ),
                          Padding(
                            padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
                            child: Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                const Expanded(
                                  child: Text(
                                    'Floating Visual Over Other Apps',
                                    style: TextStyle(fontSize: 12.5),
                                  ),
                                ),
                                _overlayAllowed
                                    ? _badge('Enabled', true)
                                    : TextButton.icon(
                                        onPressed: _requestOverlayPermission,
                                        icon: const Icon(Icons.layers_outlined, size: 16),
                                        label: const Text('Enable Visual'),
                                      ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 6),
                ],
                SwitchListTile(
                  title: const Text('Voice Responses (TTS)'),
                  subtitle: const Text('Speak replies aloud when Hub TTS is available'),
                  value: _settings.ttsEnabled,
                  onChanged: (v) => _update(_settings.copyWith(ttsEnabled: v)),
                ),
                const Divider(height: 24),
                TextField(
                  controller: _phraseCtrl,
                  decoration: const InputDecoration(
                    labelText: 'Wake Phrase',
                    helperText: 'Default: Hey Lite',
                  ),
                  onSubmitted: (val) =>
                      _update(_settings.copyWith(wakePhrase: val.trim().isEmpty ? 'Hey Lite' : val.trim())),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _settings.mode,
                  decoration: const InputDecoration(labelText: 'Listening Mode'),
                  items: const [
                    DropdownMenuItem(value: 'push_to_talk', child: Text('Push-to-talk')),
                    DropdownMenuItem(value: 'continuous', child: Text('Continuous wake word')),
                  ],
                  onChanged: (v) {
                    if (v != null) _update(_settings.copyWith(mode: v));
                  },
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: _languages.any((l) => l.$1 == _settings.language)
                      ? _settings.language
                      : 'en-US',
                  decoration: const InputDecoration(labelText: 'Speech Language'),
                  items: [
                    for (final (code, label) in _languages)
                      DropdownMenuItem(value: code, child: Text(label)),
                  ],
                  onChanged: (v) {
                    if (v != null) _update(_settings.copyWith(language: v));
                  },
                ),
                const SizedBox(height: 16),
                Text('Speech Speed: ${_settings.speechSpeed.toStringAsFixed(1)}×'),
                Slider(
                  min: 0.5,
                  max: 2.0,
                  divisions: 15,
                  value: _settings.speechSpeed,
                  onChanged: (v) => setState(() => _settings = _settings.copyWith(speechSpeed: v)),
                  onChangeEnd: (v) => _update(_settings.copyWith(speechSpeed: v)),
                ),
                Text('Silence Timeout: ${_settings.silenceTimeoutMs} ms'),
                Slider(
                  min: 500,
                  max: 5000,
                  divisions: 45,
                  value: _settings.silenceTimeoutMs.toDouble(),
                  onChanged: (v) =>
                      setState(() => _settings = _settings.copyWith(silenceTimeoutMs: v.round())),
                  onChangeEnd: (v) => _update(_settings.copyWith(silenceTimeoutMs: v.round())),
                ),
                const SizedBox(height: 8),
                if (isMobile)
                  OutlinedButton.icon(
                    onPressed: () => MobileDeviceBridge.openSettings(section: 'apps'),
                    icon: const Icon(Icons.mic_outlined),
                    label: const Text('Manage Microphone Permission'),
                  ),
                const SizedBox(height: 12),
                const Card(
                  child: Padding(
                    padding: EdgeInsets.all(14),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Platform Limitations',
                          style: TextStyle(fontWeight: FontWeight.w700),
                        ),
                        SizedBox(height: 6),
                        Text(
                          '• Android: Enable "Keep Listening When Closed" to run a '
                          'persistent foreground microphone service (shows an ongoing '
                          'notification with Stop + Android green mic dot, unlike Google\'s '
                          'locked system-app DSP). Set battery to Unrestricted on Samsung '
                          'so OneUI does not sleep it.\n'
                          '• iOS: Apple restricts continuous background microphone capture for '
                          'third-party apps. Foreground Push-to-Talk & Shortcuts are supported; '
                          'background wake-word is not enabled on iOS.\n'
                          '• Desktop: Run scripts/desktop_wakeword.py for 100% local '
                          'openWakeWord listening while minimized.',
                          style: TextStyle(fontSize: 12.5, height: 1.45),
                        ),
                      ],
                    ),
                  ),
                ),
              ],
            ),
      ),
    );
  }
}
