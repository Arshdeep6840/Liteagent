import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

/// Explicit voice interaction states shared across mobile & desktop clients.
enum VoiceState { idle, listening, processing, speaking, error }

/// Persisted per-user Voice Assistant & Wake Word settings.
class VoiceSettings {
  final bool enabled;
  final bool wakeWordEnabled;
  final String wakePhrase;
  final String mode; // push_to_talk | continuous
  final bool ttsEnabled;
  final String microphoneId;
  final String language;
  final String voiceName;
  final double speechSpeed;
  final int silenceTimeoutMs;
  final bool saveRecordings;
  final double wakeWordThreshold;

  const VoiceSettings({
    this.enabled = false,
    this.wakeWordEnabled = false,
    this.wakePhrase = 'Hey Lite',
    this.mode = 'push_to_talk',
    this.ttsEnabled = true,
    this.microphoneId = '',
    this.language = 'en-US',
    this.voiceName = '',
    this.speechSpeed = 1.0,
    this.silenceTimeoutMs = 1500,
    this.saveRecordings = false,
    this.wakeWordThreshold = 0.5,
  });

  factory VoiceSettings.fromJson(Map<String, dynamic> json) {
    return VoiceSettings(
      enabled: json['enabled'] == true,
      wakeWordEnabled: json['wake_word_enabled'] == true,
      wakePhrase: '${json['wake_phrase'] ?? 'Hey Lite'}'.trim().isEmpty
          ? 'Hey Lite'
          : '${json['wake_phrase']}'.trim(),
      mode: json['mode'] == 'continuous' ? 'continuous' : 'push_to_talk',
      ttsEnabled: json['tts_enabled'] != false,
      microphoneId: '${json['microphone_id'] ?? ''}',
      language: '${json['language'] ?? 'en-US'}',
      voiceName: '${json['voice_name'] ?? ''}',
      speechSpeed: ((json['speech_speed'] as num?)?.toDouble() ?? 1.0).clamp(0.5, 2.0),
      silenceTimeoutMs: ((json['silence_timeout_ms'] as num?)?.toInt() ?? 1500).clamp(500, 5000),
      saveRecordings: json['save_recordings'] == true,
      wakeWordThreshold:
          ((json['wake_word_threshold'] as num?)?.toDouble() ?? 0.5).clamp(0.1, 0.95),
    );
  }

  Map<String, dynamic> toJson() => {
        'enabled': enabled,
        'wake_word_enabled': wakeWordEnabled,
        'wake_phrase': wakePhrase,
        'mode': mode,
        'tts_enabled': ttsEnabled,
        'microphone_id': microphoneId,
        'language': language,
        'voice_name': voiceName,
        'speech_speed': speechSpeed,
        'silence_timeout_ms': silenceTimeoutMs,
        'save_recordings': saveRecordings,
        'wake_word_threshold': wakeWordThreshold,
      };

  VoiceSettings copyWith({
    bool? enabled,
    bool? wakeWordEnabled,
    String? wakePhrase,
    String? mode,
    bool? ttsEnabled,
    String? microphoneId,
    String? language,
    String? voiceName,
    double? speechSpeed,
    int? silenceTimeoutMs,
    bool? saveRecordings,
    double? wakeWordThreshold,
  }) {
    return VoiceSettings(
      enabled: enabled ?? this.enabled,
      wakeWordEnabled: wakeWordEnabled ?? this.wakeWordEnabled,
      wakePhrase: wakePhrase ?? this.wakePhrase,
      mode: mode ?? this.mode,
      ttsEnabled: ttsEnabled ?? this.ttsEnabled,
      microphoneId: microphoneId ?? this.microphoneId,
      language: language ?? this.language,
      voiceName: voiceName ?? this.voiceName,
      speechSpeed: speechSpeed ?? this.speechSpeed,
      silenceTimeoutMs: silenceTimeoutMs ?? this.silenceTimeoutMs,
      saveRecordings: saveRecordings ?? this.saveRecordings,
      wakeWordThreshold: wakeWordThreshold ?? this.wakeWordThreshold,
    );
  }
}

/// Live Hub capability report from GET /api/v1/voice/status.
class VoiceEngineStatus {
  final bool sttAvailable;
  final String sttEngine;
  final bool ttsAvailable;
  final String ttsEngine;
  final bool wakeWordAvailable;
  final bool wakeWordModelExists;
  final String wakeWordEngine;
  final String wakeWordLicense;

  const VoiceEngineStatus({
    this.sttAvailable = false,
    this.sttEngine = 'unavailable',
    this.ttsAvailable = false,
    this.ttsEngine = 'unavailable',
    this.wakeWordAvailable = false,
    this.wakeWordModelExists = false,
    this.wakeWordEngine = 'openwakeword',
    this.wakeWordLicense = '',
  });

  factory VoiceEngineStatus.fromJson(Map<String, dynamic> json) {
    return VoiceEngineStatus(
      sttAvailable: json['stt_available'] == true,
      sttEngine: '${json['stt_engine'] ?? 'unavailable'}',
      ttsAvailable: json['tts_available'] == true,
      ttsEngine: '${json['tts_engine'] ?? 'unavailable'}',
      wakeWordAvailable: json['wakeword_available'] == true,
      wakeWordModelExists: json['wakeword_model_exists'] == true,
      wakeWordEngine: '${json['wakeword_engine'] ?? 'openwakeword'}',
      wakeWordLicense: '${json['wakeword_license'] ?? ''}',
    );
  }
}

/// Strip leading wake phrase locally when preparing recognized voice text.
String stripWakePhrase(String raw, {String wakePhrase = 'Hey Lite'}) {
  final text = raw.trim();
  if (text.isEmpty) return '';
  final escaped = RegExp.escape(wakePhrase.trim()).replaceAll(r'\ ', r'[\s,]+');
  final pat = RegExp(
    r'^\s*(?:' '$escaped' r'|hey[\s,]+lite|hey[\s,]+light|hi[\s,]+lite|ok(?:ay)?[\s,]+lite)[\s,.:;!?-]*',
    caseSensitive: false,
  );
  return text.replaceFirst(pat, '').trim();
}

/// Voice API client passing Bearer auth and degrading gracefully when optional
/// voice extras are disabled (HTTP 503) on the Hub.
class VoiceLoopClient {
  final String baseUrl;
  final String apiToken;
  final http.Client _client;

  VoiceLoopClient({
    required this.baseUrl,
    required this.apiToken,
    http.Client? client,
  }) : _client = client ?? http.Client();

  String get _cleanBase => baseUrl.replaceAll(RegExp(r'/+$'), '');
  Map<String, String> get _authHeaders => {
        'Authorization': 'Bearer $apiToken',
        if (_cleanBase.contains('ngrok')) 'ngrok-skip-browser-warning': 'true',
      };

  /// Fetch honest Hub availability for STT, TTS, and openWakeWord.
  Future<VoiceEngineStatus> getStatus() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/voice/status'),
      headers: _authHeaders,
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Voice status failed (${resp.statusCode})');
    }
    return VoiceEngineStatus.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  /// Load persisted per-user voice settings.
  Future<VoiceSettings> getSettings() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/voice/settings'),
      headers: _authHeaders,
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Load voice settings failed (${resp.statusCode})');
    }
    return VoiceSettings.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  /// Persist per-user voice settings.
  Future<VoiceSettings> saveSettings(VoiceSettings settings) async {
    final resp = await _client.put(
      Uri.parse('$_cleanBase/api/v1/voice/settings'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode(settings.toJson()),
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Save voice settings failed (${resp.statusCode}): ${resp.body}');
    }
    return VoiceSettings.fromJson(jsonDecode(resp.body) as Map<String, dynamic>);
  }

  /// Normalize and deduplicate a voice command via the Hub orchestrator.
  Future<Map<String, dynamic>> prepareCommand(
    String text, {
    String wakePhrase = 'Hey Lite',
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/voice/command'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'text': text, 'wake_phrase': wakePhrase}),
    );
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('Prepare command failed (${resp.statusCode})');
    }
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  /// Transcribe recorded audio bytes via POST /api/v1/voice/transcribe.
  /// Returns null when the Hub reports voice extras are disabled (503).
  Future<String?> transcribe({
    required Uint8List audioBytes,
    String filename = 'recording.wav',
  }) async {
    final req = http.MultipartRequest(
      'POST',
      Uri.parse('$_cleanBase/api/v1/voice/transcribe'),
    );
    req.headers.addAll(_authHeaders);
    req.files.add(http.MultipartFile.fromBytes('file', audioBytes, filename: filename));
    final streamed = await _client.send(req);
    if (streamed.statusCode == 503) return null;
    final body = await streamed.stream.bytesToString();
    if (streamed.statusCode < 200 || streamed.statusCode >= 300) {
      throw Exception('STT failed (${streamed.statusCode}): $body');
    }
    final decoded = jsonDecode(body) as Map<String, dynamic>;
    return decoded['text']?.toString();
  }

  /// Synthesize speech WAV bytes via POST /api/v1/voice/speak.
  /// Returns null when the Hub reports voice extras are disabled (503).
  Future<Uint8List?> speak(String text) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/voice/speak'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'text': text}),
    );
    if (resp.statusCode == 503) return null;
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('TTS failed (${resp.statusCode}): ${resp.body}');
    }
    return resp.bodyBytes;
  }

  void dispose() => _client.close();
}
