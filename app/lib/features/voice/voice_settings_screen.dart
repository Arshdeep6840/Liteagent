import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import '../../core/api_client.dart';
import '../../core/theme.dart';
import '../device_control/mobile_bridge.dart';
import 'voice_controller.dart';

/// Persisted per-user Voice Assistant & "Hey Lite" Wake Word settings screen.
class VoiceSettingsScreen extends StatefulWidget {
  final LiteAgentApiClient apiClient;
  final VoiceLoopClient? voiceClient;

  const VoiceSettingsScreen({
    super.key,
    required this.apiClient,
    this.voiceClient,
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
      if (!mounted) return;
      setState(() {
        _status = st;
        _settings = cfg;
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
    return Scaffold(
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
                  subtitle: const Text('Requires local openWakeWord + hey_lite.onnx model'),
                  value: _settings.wakeWordEnabled,
                  onChanged: (v) => _update(_settings.copyWith(wakeWordEnabled: v)),
                ),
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
                          '• Android: Foreground listening requires RECORD_AUDIO. Always-on '
                          'background wake-word requires a foreground service notification.\n'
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
    );
  }
}
