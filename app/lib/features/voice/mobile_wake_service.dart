import 'dart:async';
import 'dart:convert';
import 'dart:io' show Platform;
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:record/record.dart';
import 'package:web_socket_channel/io.dart';
import 'package:web_socket_channel/web_socket_channel.dart';

import 'voice_controller.dart';

/// Encode raw little-endian 16-bit mono/stereo PCM into a standard RIFF/WAVE file.
Uint8List encodePcm16Wav(
  Uint8List pcmBytes, {
  int sampleRate = 16000,
  int numChannels = 1,
}) {
  final byteRate = sampleRate * numChannels * 2;
  final blockAlign = numChannels * 2;
  final dataLen = pcmBytes.length;
  final out = ByteData(44 + dataLen);

  // RIFF chunk descriptor
  out.setUint8(0, 0x52); // R
  out.setUint8(1, 0x49); // I
  out.setUint8(2, 0x46); // F
  out.setUint8(3, 0x46); // F
  out.setUint32(4, 36 + dataLen, Endian.little);
  out.setUint8(8, 0x57); // W
  out.setUint8(9, 0x41); // A
  out.setUint8(10, 0x56); // V
  out.setUint8(11, 0x45); // E

  // fmt subchunk
  out.setUint8(12, 0x66); // f
  out.setUint8(13, 0x6D); // m
  out.setUint8(14, 0x74); // t
  out.setUint8(15, 0x20); // ' '
  out.setUint32(16, 16, Endian.little); // PCM subchunk size
  out.setUint16(20, 1, Endian.little); // PCM format = 1
  out.setUint16(22, numChannels, Endian.little);
  out.setUint32(24, sampleRate, Endian.little);
  out.setUint32(28, byteRate, Endian.little);
  out.setUint16(32, blockAlign, Endian.little);
  out.setUint16(34, 16, Endian.little); // bits per sample

  // data subchunk
  out.setUint8(36, 0x64); // d
  out.setUint8(37, 0x61); // a
  out.setUint8(38, 0x74); // t
  out.setUint8(39, 0x61); // a
  out.setUint32(40, dataLen, Endian.little);

  final result = out.buffer.asUint8List();
  result.setRange(44, 44 + dataLen, pcmBytes);
  return result;
}

/// Normalized RMS energy (0.0..1.0) for a little-endian PCM16 chunk.
double computePcm16Rms(Uint8List pcmBytes) {
  final sampleCount = pcmBytes.length ~/ 2;
  if (sampleCount == 0) return 0.0;
  final data = ByteData.sublistView(pcmBytes);
  var sumSq = 0.0;
  for (var i = 0; i < sampleCount; i++) {
    final sample = data.getInt16(i * 2, Endian.little) / 32768.0;
    sumSq += sample * sample;
  }
  return math.sqrt(sumSq / sampleCount);
}

/// Build the WebSocket URI for /api/v1/voice/wakeword from the Hub HTTP(S) base URL.
Uri buildWakeWordWsUri(String baseUrl) {
  final clean = baseUrl.trim().replaceAll(RegExp(r'/+$'), '');
  final parsed = Uri.parse(clean);
  final scheme = parsed.scheme == 'https' ? 'wss' : 'ws';
  final port = parsed.hasPort ? parsed.port : null;
  final prefix = parsed.path == '/' ? '' : parsed.path.replaceAll(RegExp(r'/+$'), '');
  return Uri(
    scheme: scheme,
    host: parsed.host,
    port: port,
    path: '$prefix/api/v1/voice/wakeword',
  );
}

/// Bridge to the native Android `WakeWordForegroundService`
/// (`foregroundServiceType="microphone"`), keeping "Hey Lite" active even when
/// Lite Agent is minimized, switched away, or swiped closed from Recents.
class BackgroundWakeWordBridge {
  static const MethodChannel _channel = MethodChannel('com.liteagent/voice');
  static const EventChannel _events = EventChannel('com.liteagent/wake_bg_events');

  static bool get isSupported => !kIsWeb && Platform.isAndroid;

  static Stream<Map<String, dynamic>> get stateStream {
    if (!isSupported) return const Stream.empty();
    return _events.receiveBroadcastStream().map((event) {
      if (event is Map) return Map<String, dynamic>.from(event);
      return const <String, dynamic>{};
    });
  }

  static Future<Map<String, dynamic>> getState() async {
    if (!isSupported) {
      return const {'enabled': false, 'running': false, 'state': 'stopped', 'message': ''};
    }
    try {
      final res = await _channel.invokeMapMethod<String, dynamic>('getBackgroundWakeWordState');
      return res ?? const {'enabled': false, 'running': false, 'state': 'stopped', 'message': ''};
    } catch (_) {
      return const {'enabled': false, 'running': false, 'state': 'stopped', 'message': ''};
    }
  }

  static Future<bool> start({
    required String baseUrl,
    required String apiToken,
    required VoiceSettings settings,
  }) async {
    if (!isSupported) return false;
    try {
      final ok = await _channel.invokeMethod<bool>('startBackgroundWakeWord', {
        'baseUrl': baseUrl,
        'apiToken': apiToken,
        'wakePhrase': settings.wakePhrase,
        'threshold': settings.wakeWordThreshold,
        'silenceTimeoutMs': settings.silenceTimeoutMs,
        'ttsEnabled': settings.ttsEnabled,
        'speechSpeed': settings.speechSpeed,
      });
      return ok == true;
    } catch (_) {
      return false;
    }
  }

  static Future<void> stop() async {
    if (!isSupported) return;
    try {
      await _channel.invokeMethod<void>('stopBackgroundWakeWord');
    } catch (_) {}
  }

  static Future<bool> triggerListen() async {
    if (!isSupported) return false;
    try {
      final ok = await _channel.invokeMethod<bool>('triggerBackgroundListen');
      return ok == true;
    } catch (_) {
      return false;
    }
  }

  static Future<bool> isIgnoringBatteryOptimizations() async {
    if (!isSupported) return true;
    try {
      final ok = await _channel.invokeMethod<bool>('isIgnoringBatteryOptimizations');
      return ok == true;
    } catch (_) {
      return false;
    }
  }

  static Future<void> requestIgnoreBatteryOptimizations() async {
    if (!isSupported) return;
    try {
      await _channel.invokeMethod<void>('requestIgnoreBatteryOptimizations');
    } catch (_) {}
  }

  static Future<bool> canDrawOverlays() async {
    if (!isSupported) return false;
    try {
      final ok = await _channel.invokeMethod<bool>('canDrawOverlays');
      return ok == true;
    } catch (_) {
      return false;
    }
  }

  static Future<void> requestOverlayPermission() async {
    if (!isSupported) return;
    try {
      await _channel.invokeMethod<void>('requestOverlayPermission');
    } catch (_) {}
  }
}

/// Foreground & background mobile voice / "Hey Lite" wake-word controller.
///
/// Mirrors the Web client (`client/js/voice.js`) using the already-bundled
/// `record` and `web_socket_channel` packages:
///   1. When continuous wake-word mode is enabled, streams 16 kHz mono PCM16
///      over `WS /api/v1/voice/wakeword` (Hub `openWakeWord` + `hey_lite.onnx`).
///   2. On `wake_detected` (or Push-to-Talk tap), captures PCM16 with RMS VAD
///      silence auto-stop and transcribes via Hub `POST /api/v1/voice/transcribe`
///      (`faster-whisper`), eliminating Samsung/Android `SpeechRecognizer` failures.
///   3. Falls back cleanly to on-device `NativeLocalVoiceAdapter` when offline or
///      when Hub STT is unavailable (503).
class MobileVoiceStreamController extends ChangeNotifier {
  final String Function() baseUrlGetter;
  final String Function() apiTokenGetter;
  final VoiceService fallbackVoice;
  final void Function(String command) onCommand;
  final void Function(String message)? onToast;
  final VoidCallback? onOpenOverlayRequested;
  final VoidCallback? onOpenSettingsRequested;

  AudioRecorder? _recorder;
  StreamSubscription<Uint8List>? _audioSub;
  WebSocketChannel? _ws;
  StreamSubscription<dynamic>? _wsSub;
  StreamSubscription<Map<String, dynamic>>? _bgSub;
  Timer? _reconnectTimer;
  Timer? _vadTimer;
  Timer? _errorResetTimer;

  VoiceSettings _settings = const VoiceSettings();
  VoiceEngineStatus? _engineStatus;
  VoiceState _state = VoiceState.idle;
  String _statusMessage = '';
  bool _wakeWordActive = false;
  bool _bgWakeEnabled = false;
  bool _bgWakeRunning = false;
  bool _muted = false;
  double _audioLevel = 0.0;
  void Function(String command)? _overlayCommandHandler;
  bool _wsReady = false;
  bool _foreground = true;
  bool _disposed = false;
  bool _capturingCommand = false;
  bool _captureFromSharedStream = false;
  bool _heardSpeech = false;
  bool _syncing = false;
  bool _wakeUnavailable = false;
  bool _pttCancelled = false;
  DateTime _captureStartedAt = DateTime.now();
  DateTime _lastVoiceAt = DateTime.now();
  final BytesBuilder _captureBuffer = BytesBuilder(copy: false);
  String _lastDispatched = '';
  DateTime _lastDispatchedAt = DateTime.fromMillisecondsSinceEpoch(0);
  int _reconnectAttempts = 0;

  static const int _sampleRate = 16000;
  static const double _vadRmsThreshold = 0.025;
  static const Duration _maxCaptureDuration = Duration(seconds: 15);
  static const Duration _initialNoSpeechTimeout = Duration(seconds: 6);

  MobileVoiceStreamController({
    required this.baseUrlGetter,
    required this.apiTokenGetter,
    required this.fallbackVoice,
    required this.onCommand,
    this.onToast,
    this.onOpenOverlayRequested,
    this.onOpenSettingsRequested,
  }) {
    if (BackgroundWakeWordBridge.isSupported) {
      _bgSub = BackgroundWakeWordBridge.stateStream.listen(_onBackgroundStateEvent);
    }
  }

  VoiceSettings get settings => _settings;
  VoiceEngineStatus? get engineStatus => _engineStatus;
  VoiceState get state => _state;
  bool get wakeWordActive => _wakeWordActive || _bgWakeRunning;
  bool get isBackgroundActive => _bgWakeRunning;
  bool get isListening => _state == VoiceState.listening;
  bool get isMuted => _muted;
  double get audioLevel => _audioLevel;
  String get statusMessage => _statusMessage;

  void setOverlayCommandHandler(void Function(String command)? handler) {
    _overlayCommandHandler = handler;
  }

  void setMuted(bool next) {
    _muted = next;
    if (_muted && _capturingCommand) {
      unawaited(cancelListening());
    }
    notifyListeners();
  }

  void _onBackgroundStateEvent(Map<String, dynamic> ev) {
    if (_disposed) return;
    final st = '${ev['state'] ?? ''}';
    final msg = '${ev['text'] ?? ''}';
    switch (st) {
      case 'active':
        _bgWakeRunning = true;
        _setState(VoiceState.idle, message: msg);
      case 'connecting':
      case 'reconnecting':
        _bgWakeRunning = true;
        _setState(VoiceState.idle, message: msg);
      case 'listening':
        _bgWakeRunning = true;
        _setState(VoiceState.listening, message: msg.isNotEmpty ? msg : 'Listening…');
        if (_foreground && _overlayCommandHandler == null) {
          onOpenOverlayRequested?.call();
        }
      case 'open_overlay':
        onOpenOverlayRequested?.call();
      case 'open_settings':
        onOpenSettingsRequested?.call();
      case 'run_prompt':
        if (msg.isNotEmpty) onCommand(msg);
      case 'bg_transcript':
        _bgWakeRunning = true;
        _setState(VoiceState.processing, message: msg);
      case 'processing':
        _bgWakeRunning = true;
        _setState(VoiceState.processing, message: msg.isNotEmpty ? msg : 'Processing…');
      case 'bg_approval':
        _bgWakeRunning = true;
        _setState(VoiceState.idle, message: 'Approval required: $msg');
      case 'bg_reply':
        _bgWakeRunning = true;
        _setState(VoiceState.idle);
      case 'stopped':
        _bgWakeRunning = false;
        _setState(VoiceState.idle);
    }
  }

  VoiceLoopClient _makeClient() => VoiceLoopClient(
        baseUrl: baseUrlGetter(),
        apiToken: apiTokenGetter(),
      );

  bool get _canRunWakeWord {
    if (_disposed || !_foreground || _wakeUnavailable) return false;
    final token = apiTokenGetter().trim();
    final url = baseUrlGetter().trim();
    if (token.isEmpty || url.isEmpty) return false;
    return _settings.enabled &&
        _settings.wakeWordEnabled &&
        _settings.mode == 'continuous' &&
        (_engineStatus?.wakeWordAvailable ?? false);
  }

  void _setState(VoiceState next, {String message = ''}) {
    if (_disposed) return;
    _state = next;
    _statusMessage = message;
    notifyListeners();
  }

  void _showTransientError(String message) {
    if (_disposed) return;
    _errorResetTimer?.cancel();
    _setState(VoiceState.error, message: message);
    onToast?.call(message);
    _errorResetTimer = Timer(const Duration(seconds: 3), () {
      if (!_disposed && _state == VoiceState.error) {
        _setState(VoiceState.idle);
      }
    });
  }

  /// Fetch latest Hub voice engine status and per-user voice settings.
  Future<void> syncWithHub() async {
    if (_disposed || _syncing) return;
    final token = apiTokenGetter().trim();
    final url = baseUrlGetter().trim();
    if (token.isEmpty || url.isEmpty) {
      await _stopWakeWord();
      return;
    }
    _syncing = true;
    final client = _makeClient();
    try {
      final results = await Future.wait([
        client.getStatus().timeout(const Duration(seconds: 5)),
        client.getSettings().timeout(const Duration(seconds: 5)),
      ]);
      if (_disposed) return;
      _engineStatus = results[0] as VoiceEngineStatus;
      _settings = results[1] as VoiceSettings;
      _wakeUnavailable = false;
      _reconnectAttempts = 0;
      if (BackgroundWakeWordBridge.isSupported) {
        final bg = await BackgroundWakeWordBridge.getState();
        _bgWakeEnabled = bg['enabled'] == true;
        _bgWakeRunning = bg['running'] == true;
      }
      notifyListeners();
      await _syncWakeWordLifecycle();
    } catch (_) {
      // Offline or Hub temporarily unreachable; keep current state without crashing.
    } finally {
      client.dispose();
      _syncing = false;
    }
  }

  Future<void> _syncWakeWordLifecycle() async {
    final wantsWake = _settings.enabled &&
        _settings.wakeWordEnabled &&
        _settings.mode == 'continuous' &&
        (_engineStatus?.wakeWordAvailable ?? false) &&
        apiTokenGetter().trim().isNotEmpty &&
        baseUrlGetter().trim().isNotEmpty;

    if (BackgroundWakeWordBridge.isSupported && _bgWakeEnabled) {
      if (wantsWake) {
        // Foreground Service exclusively owns the mic; stop foreground Dart WS.
        _reconnectTimer?.cancel();
        await _stopWakeWord();
        final ok = await BackgroundWakeWordBridge.start(
          baseUrl: baseUrlGetter(),
          apiToken: apiTokenGetter(),
          settings: _settings,
        );
        _bgWakeRunning = ok;
        notifyListeners();
        return;
      } else {
        await BackgroundWakeWordBridge.stop();
        _bgWakeRunning = false;
      }
    }

    if (_canRunWakeWord) {
      if (!_wakeWordActive && _ws == null) {
        await _startWakeWord();
      }
    } else {
      _reconnectTimer?.cancel();
      await _stopWakeWord();
    }
  }

  Future<void> pauseForBackground() async {
    _foreground = false;
    _reconnectTimer?.cancel();
    if (_bgWakeRunning) {
      // Keep the Android Foreground Service alive when user leaves the app.
      return;
    }
    if (_capturingCommand) {
      await cancelListening();
    }
    await _stopWakeWord();
  }

  Future<void> resumeFromBackground() async {
    _foreground = true;
    await syncWithHub();
  }

  Future<AudioRecorder> _ensureRecorder() async {
    return _recorder ??= AudioRecorder();
  }

  Future<void> _startWakeWord() async {
    if (!_canRunWakeWord || _ws != null) return;
    final url = baseUrlGetter().trim();
    final token = apiTokenGetter().trim();

    final recorder = await _ensureRecorder();
    final granted = await recorder.hasPermission(request: true);
    if (!granted) {
      _showTransientError('Microphone permission denied. Enable it in App Settings.');
      return;
    }
    if (!_canRunWakeWord) return;

    try {
      final wsUri = buildWakeWordWsUri(url);
      final channel = kIsWeb
          ? WebSocketChannel.connect(wsUri)
          : IOWebSocketChannel.connect(
              wsUri,
              headers: const {'ngrok-skip-browser-warning': 'true'},
              pingInterval: const Duration(seconds: 20),
              connectTimeout: const Duration(seconds: 8),
            );
      _ws = channel;
      _wsReady = false;

      _wsSub = channel.stream.listen(
        (dynamic raw) {
          if (raw is! String) return;
          Map<String, dynamic> msg;
          try {
            msg = jsonDecode(raw) as Map<String, dynamic>;
          } catch (_) {
            return;
          }
          final type = '${msg['type'] ?? ''}';
          if (type == 'ready') {
            _wsReady = true;
            _reconnectAttempts = 0;
            unawaited(_startAudioStreamForWakeWord());
          } else if (type == 'wake_detected') {
            if (_state == VoiceState.idle && !_capturingCommand) {
              HapticFeedback.mediumImpact();
              unawaited(_beginCommandCapture(fromSharedStream: true));
            }
          } else if (type == 'unavailable') {
            _wakeUnavailable = true;
            unawaited(_stopWakeWord());
            onToast?.call('${msg['detail'] ?? 'Wake-word engine unavailable'}');
          } else if (type == 'error') {
            unawaited(_stopWakeWord());
            final detail = '${msg['detail'] ?? 'Wake-word error'}';
            if (detail.toLowerCase().contains('unauthorized')) {
              _wakeUnavailable = true;
            }
          }
        },
        onError: (_) {
          unawaited(_handleWakeWordDisconnect());
        },
        onDone: () {
          unawaited(_handleWakeWordDisconnect());
        },
        cancelOnError: true,
      );

      await channel.ready;
      channel.sink.add(jsonEncode({
        'type': 'auth',
        'token': token,
        'threshold': _settings.wakeWordThreshold,
      }));
    } catch (_) {
      await _handleWakeWordDisconnect();
    }
  }

  Future<void> _startAudioStreamForWakeWord() async {
    if (_disposed || !_wsReady || _audioSub != null) return;
    try {
      final recorder = await _ensureRecorder();
      final stream = await recorder.startStream(
        const RecordConfig(
          encoder: AudioEncoder.pcm16bits,
          sampleRate: _sampleRate,
          numChannels: 1,
          autoGain: true,
          echoCancel: true,
          noiseSuppress: true,
        ),
      );
      if (_disposed || !_wsReady) {
        await recorder.stop();
        return;
      }
      _wakeWordActive = true;
      _audioSub = stream.listen(
        _onPcmChunk,
        onError: (_) => unawaited(_handleWakeWordDisconnect()),
        onDone: () {
          _wakeWordActive = false;
          _audioSub = null;
          if (!_disposed) notifyListeners();
        },
      );
      notifyListeners();
    } catch (e) {
      await _stopWakeWord();
      _showTransientError('Could not open microphone: $e');
    }
  }

  void _onPcmChunk(Uint8List chunk) {
    if (_disposed || chunk.isEmpty) return;
    if (_capturingCommand) {
      _captureBuffer.add(chunk);
      final rms = computePcm16Rms(chunk);
      _audioLevel = (rms * 5.0).clamp(0.0, 1.0);
      notifyListeners();
      if (rms >= _vadRmsThreshold) {
        _heardSpeech = true;
        _lastVoiceAt = DateTime.now();
      }
      return;
    }
    if (_wakeWordActive && _wsReady && _state == VoiceState.idle) {
      final ws = _ws;
      if (ws != null) {
        try {
          ws.sink.add(chunk);
        } catch (_) {
          // Disconnect handler will clean up.
        }
      }
    }
  }

  Future<void> _handleWakeWordDisconnect() async {
    await _stopWakeWord();
    if (!_canRunWakeWord) return;
    _reconnectTimer?.cancel();
    _reconnectAttempts += 1;
    final delaySecs = math.min(2 * _reconnectAttempts, 15);
    _reconnectTimer = Timer(Duration(seconds: delaySecs), () {
      if (_canRunWakeWord) {
        unawaited(_startWakeWord());
      }
    });
  }

  Future<void> _stopWakeWord() async {
    _wsReady = false;
    _wakeWordActive = false;

    final wsSub = _wsSub;
    _wsSub = null;
    if (wsSub != null) await wsSub.cancel();

    final ws = _ws;
    _ws = null;
    if (ws != null) {
      try {
        ws.sink.add(jsonEncode({'type': 'stop'}));
        await ws.sink.close();
      } catch (_) {}
    }

    if (!_capturingCommand || _captureFromSharedStream) {
      await _stopAudioStream();
    }
    if (!_disposed) notifyListeners();
  }

  Future<void> _stopAudioStream() async {
    final sub = _audioSub;
    _audioSub = null;
    if (sub != null) await sub.cancel();
    final rec = _recorder;
    if (rec != null) {
      try {
        if (await rec.isRecording()) {
          await rec.stop();
        }
      } catch (_) {}
    }
  }

  /// Toggle Push-to-Talk recording or cancel active listening.
  Future<void> togglePushToTalk() async {
    if (_bgWakeRunning) {
      if (_state == VoiceState.idle) {
        HapticFeedback.selectionClick();
        await BackgroundWakeWordBridge.triggerListen();
      }
      return;
    }
    if (_state == VoiceState.listening) {
      await finishListening();
      return;
    }
    if (_state == VoiceState.processing) return;
    if (_muted) {
      _showTransientError('Microphone is muted. Unmute to speak.');
      return;
    }
    HapticFeedback.selectionClick();

    // Refresh Hub availability lazily if we haven't synced yet.
    if (_engineStatus == null && apiTokenGetter().trim().isNotEmpty) {
      await syncWithHub();
    }

    final hubSttReady = (_engineStatus?.sttAvailable ?? false) &&
        apiTokenGetter().trim().isNotEmpty &&
        baseUrlGetter().trim().isNotEmpty;

    if (hubSttReady) {
      // Reuse the open PCM16 stream when wake word is already active to avoid Android mic conflict.
      await _beginCommandCapture(fromSharedStream: _wakeWordActive && _audioSub != null);
      return;
    }

    // Offline or Hub STT unavailable -> fallback to native Android SpeechRecognizer.
    _setState(VoiceState.listening, message: 'Listening…');
    final text = await fallbackVoice.transcribe();
    if (_disposed) return;
    final raw = (text ?? '').trim();
    if (raw.isEmpty) {
      final err = fallbackVoice.local?.lastError;
      final friendly = switch (err) {
        'stt_unavailable' => 'Speech recognition service unavailable on this device.',
        'permission_denied' => 'Microphone permission denied. Enable it in App Settings.',
        'no_match' || 'speech_error_7' => 'No speech heard — tap mic and speak clearly.',
        'speech_error_6' => 'Listening timed out — tap mic to try again.',
        'speech_error_2' || 'speech_error_1' => 'Speech network error — check connection.',
        'speech_error_8' => 'Microphone busy — try again in a second.',
        null || '' => 'Could not hear speech — try again.',
        _ => 'Voice input failed ($err).',
      };
      _showTransientError(friendly);
      return;
    }
    await _dispatchRecognizedText(raw);
  }

  Future<void> _beginCommandCapture({required bool fromSharedStream}) async {
    if (_disposed || _capturingCommand) return;
    _errorResetTimer?.cancel();
    _pttCancelled = false;
    _capturingCommand = true;
    _captureFromSharedStream = fromSharedStream;
    _heardSpeech = false;
    _captureBuffer.clear();
    _captureStartedAt = DateTime.now();
    _lastVoiceAt = DateTime.now();

    if (!fromSharedStream) {
      final recorder = await _ensureRecorder();
      final granted = await recorder.hasPermission(request: true);
      if (!granted) {
        _capturingCommand = false;
        _showTransientError('Microphone permission denied. Enable it in App Settings.');
        return;
      }
      try {
        final stream = await recorder.startStream(
          const RecordConfig(
            encoder: AudioEncoder.pcm16bits,
            sampleRate: _sampleRate,
            numChannels: 1,
            autoGain: true,
            echoCancel: true,
            noiseSuppress: true,
          ),
        );
        _audioSub = stream.listen(
          _onPcmChunk,
          onError: (_) => unawaited(cancelListening()),
        );
      } catch (e) {
        _capturingCommand = false;
        _showTransientError('Could not start microphone: $e');
        return;
      }
    }

    _setState(VoiceState.listening, message: 'Listening…');

    final silenceTimeout = Duration(milliseconds: _settings.silenceTimeoutMs);
    _vadTimer?.cancel();
    _vadTimer = Timer.periodic(const Duration(milliseconds: 120), (_) {
      if (!_capturingCommand) return;
      final now = DateTime.now();
      final elapsed = now.difference(_captureStartedAt);
      final silentFor = now.difference(_lastVoiceAt);
      if ((_heardSpeech && silentFor >= silenceTimeout) ||
          (!_heardSpeech && fromSharedStream && elapsed >= _initialNoSpeechTimeout) ||
          elapsed >= _maxCaptureDuration) {
        unawaited(finishListening());
      }
    });
  }

  /// Stop active command capture and transcribe via Hub faster-whisper.
  Future<void> finishListening() async {
    _vadTimer?.cancel();
    _vadTimer = null;
    if (!_capturingCommand) {
      await fallbackVoice.stopListening();
      if (_state == VoiceState.listening) _setState(VoiceState.idle);
      return;
    }

    final wasShared = _captureFromSharedStream;
    _capturingCommand = false;
    _captureFromSharedStream = false;
    _audioLevel = 0.0;

    if (!wasShared) {
      await _stopAudioStream();
    }

    final pcmBytes = _captureBuffer.takeBytes();
    if (_pttCancelled || pcmBytes.length < _sampleRate ~/ 2) {
      _resetWakeWindow();
      if (!_pttCancelled && pcmBytes.isNotEmpty) {
        _showTransientError('No speech heard — tap mic and speak clearly.');
      } else {
        _setState(VoiceState.idle);
      }
      return;
    }

    _setState(VoiceState.processing, message: 'Transcribing locally…');
    final client = _makeClient();
    try {
      final wav = encodePcm16Wav(pcmBytes, sampleRate: _sampleRate, numChannels: 1);
      final transcript = await client
          .transcribe(audioBytes: wav, filename: 'mobile_command.wav')
          .timeout(const Duration(seconds: 25));
      if (_disposed) return;
      final raw = (transcript ?? '').trim();
      if (raw.isEmpty) {
        _showTransientError('No speech heard — tap mic and speak clearly.');
      } else {
        await _dispatchRecognizedText(raw);
      }
    } catch (e) {
      if (!_disposed) {
        _showTransientError('Transcription failed: $e');
      }
    } finally {
      client.dispose();
      _resetWakeWindow();
    }
  }

  /// Cancel active recording without transcribing.
  Future<void> cancelListening() async {
    _pttCancelled = true;
    _vadTimer?.cancel();
    _vadTimer = null;
    final wasShared = _captureFromSharedStream;
    _capturingCommand = false;
    _captureFromSharedStream = false;
    _audioLevel = 0.0;
    _captureBuffer.clear();
    if (!wasShared) {
      await _stopAudioStream();
    }
    await fallbackVoice.stopListening();
    _resetWakeWindow();
    _setState(VoiceState.idle);
  }

  void _resetWakeWindow() {
    if (_wsReady && _ws != null) {
      try {
        _ws!.sink.add(jsonEncode({'type': 'reset'}));
      } catch (_) {}
    }
  }

  Future<void> _dispatchRecognizedText(String raw) async {
    var cmd = stripWakePhrase(raw, wakePhrase: _settings.wakePhrase);
    if (apiTokenGetter().trim().isNotEmpty && baseUrlGetter().trim().isNotEmpty) {
      final client = _makeClient();
      try {
        final prep = await client
            .prepareCommand(raw, wakePhrase: _settings.wakePhrase)
            .timeout(const Duration(seconds: 4));
        if (prep['deduplicated'] == true) {
          _setState(VoiceState.idle);
          return;
        }
        final prepared = '${prep['command_text'] ?? ''}'.trim();
        if (prepared.isNotEmpty) cmd = prepared;
      } catch (_) {
        // Use locally stripped wake phrase on transient Hub error.
      } finally {
        client.dispose();
      }
    }
    if (cmd.isEmpty) cmd = raw;
    final now = DateTime.now();
    if (cmd.toLowerCase() == _lastDispatched &&
        now.difference(_lastDispatchedAt) < const Duration(seconds: 2)) {
      _setState(VoiceState.idle);
      return;
    }
    _lastDispatched = cmd.toLowerCase();
    _lastDispatchedAt = now;
    _setState(VoiceState.idle);
    final overlayHandler = _overlayCommandHandler;
    if (overlayHandler != null) {
      overlayHandler(cmd);
    } else {
      onCommand(cmd);
    }
  }

  /// True on platforms where foreground wake-word streaming is supported.
  static bool get isMobilePlatform =>
      !kIsWeb && (Platform.isAndroid || Platform.isIOS);

  @override
  void dispose() {
    _disposed = true;
    _bgSub?.cancel();
    _reconnectTimer?.cancel();
    _vadTimer?.cancel();
    _errorResetTimer?.cancel();
    unawaited(_stopWakeWord());
    final rec = _recorder;
    _recorder = null;
    if (rec != null) unawaited(rec.dispose());
    super.dispose();
  }
}
