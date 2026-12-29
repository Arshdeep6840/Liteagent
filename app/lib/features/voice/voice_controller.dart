import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;

import '../offline/resource_orchestrator.dart';

/// Push-to-talk STT and TTS voice client passing Bearer auth and degrading
/// gracefully when optional voice extras are disabled (HTTP 503) on the Hub.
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
  Map<String, String> get _authHeaders => {'Authorization': 'Bearer $apiToken'};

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

typedef VoicePartialCallback = void Function(String partial);

/// Lightweight on-device STT/TTS adapter (Android SpeechRecognizer + TextToSpeech
/// by default). Implementations are loaded lazily and can be unloaded on idle or
/// memory pressure to protect the 6 GB Galaxy M32 RAM budget.
abstract class LocalVoiceAdapter {
  Future<void> initStt();
  Future<String?> listen({
    Duration timeout = const Duration(seconds: 30),
    VoicePartialCallback? onPartial,
  });
  Future<void> stopListening();
  Future<void> unloadStt();

  Future<void> initTts();
  Future<bool> speak(String text);
  Future<void> stopSpeaking();
  Future<void> unloadTts();

  void bindMemoryPressureHandler(
    Future<void> Function(MemoryPressureLevel level) handler,
  ) {}
}

class NativeLocalVoiceAdapter extends LocalVoiceAdapter {
  static const MethodChannel _channel = MethodChannel('com.liteagent/voice');
  static const EventChannel _events = EventChannel('com.liteagent/voice_events');

  StreamSubscription<dynamic>? _eventSub;
  Completer<String?>? _listenCompleter;
  VoicePartialCallback? _onPartial;
  Timer? _timeoutTimer;
  bool _available = true;

  @override
  void bindMemoryPressureHandler(
    Future<void> Function(MemoryPressureLevel level) handler,
  ) {
    _channel.setMethodCallHandler((call) async {
      if (call.method == 'memoryPressure') {
        final raw = call.arguments is Map
            ? '${(call.arguments as Map)['level'] ?? 'low'}'
            : 'low';
        final level = switch (raw) {
          'critical' => MemoryPressureLevel.critical,
          'moderate' => MemoryPressureLevel.moderate,
          _ => MemoryPressureLevel.low,
        };
        await handler(level);
      }
      return null;
    });
  }

  void _ensureEventsSubscribed() {
    _eventSub ??= _events.receiveBroadcastStream().listen(
      (event) {
        if (event is! Map) return;
        final map = Map<String, dynamic>.from(event);
        final type = '${map['type'] ?? ''}';
        final text = '${map['text'] ?? ''}'.trim();
        if (type == 'partial') {
          if (text.isNotEmpty) _onPartial?.call(text);
        } else if (type == 'final' || type == 'result') {
          _completeListen(text.isEmpty ? null : text);
        } else if (type == 'error') {
          _completeListen(null);
        }
      },
      onError: (_) => _completeListen(null),
    );
  }

  void _completeListen(String? result) {
    _timeoutTimer?.cancel();
    _timeoutTimer = null;
    final completer = _listenCompleter;
    if (completer != null && !completer.isCompleted) {
      completer.complete(result);
    }
    _listenCompleter = null;
    _onPartial = null;
  }

  @override
  Future<void> initStt() async {
    // Native SpeechRecognizer is created on first listen to keep launch lightweight.
  }

  @override
  Future<String?> listen({
    Duration timeout = const Duration(seconds: 30),
    VoicePartialCallback? onPartial,
  }) async {
    if (!_available) return null;
    _ensureEventsSubscribed();
    _timeoutTimer?.cancel();
    _onPartial = onPartial;
    final completer = Completer<String?>();
    _listenCompleter = completer;
    try {
      final started = await _channel.invokeMethod<bool>('startListening');
      if (started != true) {
        _completeListen(null);
        return null;
      }
    } on MissingPluginException {
      _available = false;
      _completeListen(null);
      return null;
    } on PlatformException {
      _completeListen(null);
      return null;
    }
    _timeoutTimer = Timer(timeout, () {
      _channel.invokeMethod<void>('stopListening').catchError((_) {});
      _completeListen(null);
    });
    return completer.future;
  }

  @override
  Future<void> stopListening() async {
    try {
      await _channel.invokeMethod<void>('stopListening');
    } catch (_) {}
    _completeListen(null);
  }

  @override
  Future<void> unloadStt() async {
    await _eventSub?.cancel();
    _eventSub = null;
    try {
      await _channel.invokeMethod<void>('shutdownStt');
    } catch (_) {}
    _completeListen(null);
  }

  @override
  Future<void> initTts() async {
    // Native TextToSpeech engine initialized on first speak.
  }

  @override
  Future<bool> speak(String text) async {
    if (!_available || text.trim().isEmpty) return false;
    try {
      final ok = await _channel.invokeMethod<bool>('speak', {'text': text.trim()});
      return ok == true;
    } on MissingPluginException {
      _available = false;
      return false;
    } on PlatformException {
      return false;
    }
  }

  @override
  Future<void> stopSpeaking() async {
    try {
      await _channel.invokeMethod<void>('stopSpeaking');
    } catch (_) {}
  }

  @override
  Future<void> unloadTts() async {
    try {
      await _channel.invokeMethod<void>('shutdownTts');
    } catch (_) {}
  }
}

/// Lazy voice orchestrator integrated with the shared conversation/tool loop.
/// Tries on-device STT/TTS first (works offline), falls back to Hub voice extras,
/// and releases STT/TTS through the LocalResourceOrchestrator on idle/memory pressure.
class VoiceService {
  final VoiceLoopClient? hubClient;
  final LocalVoiceAdapter? local;
  final LocalResourceOrchestrator resources;
  final Duration idleTimeout;

  bool _sttLoaded = false;
  bool _ttsLoaded = false;

  VoiceService({
    this.hubClient,
    this.local,
    LocalResourceOrchestrator? resources,
    this.idleTimeout = const Duration(minutes: 5),
  }) : resources = resources ?? LocalResourceOrchestrator() {
    final adapter = local;
    final reg = this.resources;
    if (adapter != null) {
      if (!reg.isRegistered('voice_stt')) {
        reg.register(
          ManagedLocalResource(
            id: 'voice_stt',
            kind: LocalResourceKind.stt,
            load: () async {
              await adapter.initStt();
              _sttLoaded = true;
            },
            unload: () async {
              await adapter.unloadStt();
              _sttLoaded = false;
            },
            isLoaded: () => _sttLoaded,
            idleTimeout: idleTimeout,
          ),
        );
      }
      if (!reg.isRegistered('voice_tts')) {
        reg.register(
          ManagedLocalResource(
            id: 'voice_tts',
            kind: LocalResourceKind.tts,
            load: () async {
              await adapter.initTts();
              _ttsLoaded = true;
            },
            unload: () async {
              await adapter.unloadTts();
              _ttsLoaded = false;
            },
            isLoaded: () => _ttsLoaded,
            idleTimeout: idleTimeout,
          ),
        );
      }
      adapter.bindMemoryPressureHandler(reg.onMemoryPressure);
    }
  }

  bool get isListeningLoaded => _sttLoaded;
  bool get isTtsLoaded => _ttsLoaded;

  Future<String?> transcribe({
    Uint8List? audioBytes,
    String filename = 'recording.wav',
    VoicePartialCallback? onPartial,
    Duration timeout = const Duration(seconds: 30),
  }) async {
    final adapter = local;
    if (adapter != null) {
      try {
        await resources.acquire('voice_stt');
        final localText = await adapter.listen(timeout: timeout, onPartial: onPartial);
        if (localText != null && localText.trim().isNotEmpty) {
          return localText.trim();
        }
      } catch (_) {
        // Fall through to Hub voice extras if local STT fails.
      } finally {
        resources.release('voice_stt');
      }
    }
    if (hubClient != null && audioBytes != null && audioBytes.isNotEmpty) {
      try {
        return await hubClient!.transcribe(audioBytes: audioBytes, filename: filename);
      } catch (_) {
        return null;
      }
    }
    return null;
  }

  Future<bool> speak(String text) async {
    if (text.trim().isEmpty) return false;
    final adapter = local;
    if (adapter != null) {
      try {
        await resources.acquire('voice_tts');
        final ok = await adapter.speak(text);
        if (ok) return true;
      } catch (_) {
        // Fall back to Hub TTS.
      } finally {
        resources.release('voice_tts');
      }
    }
    if (hubClient != null) {
      try {
        final bytes = await hubClient!.speak(text);
        return bytes != null && bytes.isNotEmpty;
      } catch (_) {
        return false;
      }
    }
    return false;
  }

  Future<void> stopListening() async {
    await local?.stopListening();
  }

  Future<void> stopSpeaking() async {
    await local?.stopSpeaking();
  }

  Future<void> dispose() async {
    await resources.unloadKind(LocalResourceKind.stt);
    await resources.unloadKind(LocalResourceKind.tts);
    hubClient?.dispose();
  }
}
