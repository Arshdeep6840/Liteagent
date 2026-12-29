import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/offline/canonical_sync.dart';
import 'package:liteagent_app/features/offline/local_llm.dart';
import 'package:liteagent_app/features/offline/resource_orchestrator.dart';
import 'package:liteagent_app/features/offline/sync_service.dart';
import 'package:liteagent_app/features/voice/voice_controller.dart';

class _FakeLlmBackend implements LocalLlmBackend {
  bool initialized = false;
  int initCount = 0;

  @override
  Future<void> init(String modelPath) async {
    initialized = true;
    initCount += 1;
  }

  @override
  Stream<String> generate(String prompt) async* {
    yield 'ok';
  }

  @override
  Future<void> dispose() async {
    initialized = false;
  }
}

class _FakeVoiceAdapter extends LocalVoiceAdapter {
  int initSttCount = 0;
  int initTtsCount = 0;
  int unloadSttCount = 0;
  int unloadTtsCount = 0;
  int speakCount = 0;
  final partials = <String>[];
  String? listenResult;
  bool speakResult = true;
  Future<void> Function(MemoryPressureLevel)? onPressure;

  @override
  void bindMemoryPressureHandler(
    Future<void> Function(MemoryPressureLevel level) handler,
  ) {
    onPressure = handler;
  }

  @override
  Future<void> initStt() async {
    initSttCount += 1;
  }

  @override
  Future<String?> listen({
    Duration timeout = const Duration(seconds: 30),
    VoicePartialCallback? onPartial,
  }) async {
    onPartial?.call('hel');
    partials.add('hel');
    onPartial?.call('hello');
    partials.add('hello');
    return listenResult;
  }

  @override
  Future<void> stopListening() async {}

  @override
  Future<void> unloadStt() async {
    unloadSttCount += 1;
  }

  @override
  Future<void> initTts() async {
    initTtsCount += 1;
  }

  @override
  Future<bool> speak(String text) async {
    speakCount += 1;
    return speakResult;
  }

  @override
  Future<void> stopSpeaking() async {}

  @override
  Future<void> unloadTts() async {
    unloadTtsCount += 1;
  }
}

void main() {
  test('resource orchestrator lazy-loads, idle-unloads, and sheds on memory pressure',
      () async {
    final orchestrator = LocalResourceOrchestrator();
    var llmLoads = 0;
    var llmUnloads = 0;
    var sttLoads = 0;
    var sttUnloads = 0;
    var ttsLoads = 0;
    var ttsUnloads = 0;
    var embLoads = 0;
    var embUnloads = 0;
    var llmLoaded = false;
    var sttLoaded = false;
    var ttsLoaded = false;
    var embLoaded = false;

    orchestrator.register(ManagedLocalResource(
      id: 'llm',
      kind: LocalResourceKind.llm,
      load: () async {
        llmLoads += 1;
        llmLoaded = true;
      },
      unload: () async {
        llmUnloads += 1;
        llmLoaded = false;
      },
      isLoaded: () => llmLoaded,
      idleTimeout: const Duration(milliseconds: 15),
    ));
    orchestrator.register(ManagedLocalResource(
      id: 'stt',
      kind: LocalResourceKind.stt,
      load: () async {
        sttLoads += 1;
        sttLoaded = true;
      },
      unload: () async {
        sttUnloads += 1;
        sttLoaded = false;
      },
      isLoaded: () => sttLoaded,
    ));
    orchestrator.register(ManagedLocalResource(
      id: 'tts',
      kind: LocalResourceKind.tts,
      load: () async {
        ttsLoads += 1;
        ttsLoaded = true;
      },
      unload: () async {
        ttsUnloads += 1;
        ttsLoaded = false;
      },
      isLoaded: () => ttsLoaded,
    ));
    orchestrator.register(ManagedLocalResource(
      id: 'embeddings',
      kind: LocalResourceKind.embeddings,
      load: () async {
        embLoads += 1;
        embLoaded = true;
      },
      unload: () async {
        embUnloads += 1;
        embLoaded = false;
      },
      isLoaded: () => embLoaded,
    ));

    expect(orchestrator.loadedIds, isEmpty);
    await orchestrator.acquire('llm');
    await orchestrator.acquire('llm');
    expect(llmLoads, 1);
    expect(orchestrator.isLoaded('llm'), isTrue);
    orchestrator.release('llm');
    await Future<void>.delayed(const Duration(milliseconds: 40));
    expect(orchestrator.isLoaded('llm'), isFalse);
    expect(llmUnloads, 1);

    await orchestrator.acquire('llm');
    await orchestrator.acquire('embeddings');
    await orchestrator.onMemoryPressure(MemoryPressureLevel.moderate);
    expect(orchestrator.isLoaded('embeddings'), isFalse);
    expect(orchestrator.isLoaded('llm'), isTrue);

    await orchestrator.acquire('stt');
    await orchestrator.acquire('tts');
    await orchestrator.onMemoryPressure(MemoryPressureLevel.low);
    expect(orchestrator.isLoaded('stt'), isFalse);
    expect(orchestrator.isLoaded('tts'), isFalse);
    expect(orchestrator.isLoaded('llm'), isTrue);

    await orchestrator.onMemoryPressure(MemoryPressureLevel.critical);
    expect(orchestrator.isLoaded('llm'), isFalse);
    expect(llmUnloads, 2);
    expect([sttLoads, ttsLoads, embLoads], [1, 1, 1]);
    expect([sttUnloads, ttsUnloads, embUnloads], [1, 1, 1]);
  });

  test('VoiceService lazily loads local STT/TTS and unloads on memory pressure',
      () async {
    final adapter = _FakeVoiceAdapter()..listenResult = 'open notes';
    final resources = LocalResourceOrchestrator();
    final voice = VoiceService(
      local: adapter,
      resources: resources,
      idleTimeout: const Duration(minutes: 5),
    );

    expect(resources.isLoaded('voice_stt'), isFalse);
    expect(resources.isLoaded('voice_tts'), isFalse);

    final text = await voice.transcribe(onPartial: (_) {});
    expect(text, 'open notes');
    expect(adapter.partials, ['hel', 'hello']);
    expect(resources.isLoaded('voice_stt'), isTrue);
    expect(adapter.initSttCount, 1);

    expect(await voice.speak('Hi'), isTrue);
    expect(adapter.speakCount, 1);
    expect(resources.isLoaded('voice_tts'), isTrue);

    await adapter.onPressure!(MemoryPressureLevel.low);
    expect(resources.isLoaded('voice_stt'), isFalse);
    expect(resources.isLoaded('voice_tts'), isFalse);
    expect(adapter.unloadSttCount, 1);
    expect(adapter.unloadTtsCount, 1);
  });

  test('VoiceService falls back to Hub STT/TTS when on-device voice is unavailable',
      () async {
    final calls = <String>[];
    final mockHttp = MockClient((req) async {
      calls.add('${req.method} ${req.url.path}');
      if (req.url.path == '/api/v1/voice/transcribe') {
        return http.Response('{"text":"hub transcript"}', 200);
      }
      if (req.url.path == '/api/v1/voice/speak') {
        return http.Response.bytes(Uint8List.fromList([1, 2, 3]), 200);
      }
      return http.Response('{}', 404);
    });
    final hubClient = VoiceLoopClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    final adapter = _FakeVoiceAdapter()
      ..listenResult = null
      ..speakResult = false;
    final voice = VoiceService(hubClient: hubClient, local: adapter);

    final text = await voice.transcribe(
      audioBytes: Uint8List.fromList([9, 9, 9]),
      filename: 'rec.wav',
    );
    expect(text, 'hub transcript');
    expect(await voice.speak('hello'), isTrue);
    expect(calls, [
      'POST /api/v1/voice/transcribe',
      'POST /api/v1/voice/speak',
    ]);
    await voice.dispose();
  });

  test('VoiceLoopClient degrades gracefully when Hub voice extras return 503',
      () async {
    final mockHttp = MockClient((req) async {
      return http.Response('voice disabled', 503);
    });
    final hubClient = VoiceLoopClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    expect(await hubClient.transcribe(audioBytes: Uint8List.fromList([1])), isNull);
    expect(await hubClient.speak('hi'), isNull);
    hubClient.dispose();
  });

  test('background sync never acquires/loads the local LLM', () async {
    final backend = _FakeLlmBackend();
    final llm = OfflineLocalLlmService(modelPath: 'qwen.gguf', backend: backend);
    final resources = LocalResourceOrchestrator();
    resources.register(ManagedLocalResource(
      id: 'llm',
      kind: LocalResourceKind.llm,
      load: llm.ensureLoaded,
      unload: llm.disposeWeights,
      isLoaded: () => llm.isLoaded,
    ));
    final mockHttp = MockClient((req) async {
      return http.Response(
        '{"next_cursor":"c1","has_more":false,"changes":[]}',
        200,
      );
    });
    final service = OfflineSyncService(
      apiClient: LiteAgentApiClient(
        baseUrl: 'http://127.0.0.1:8000',
        apiToken: 'a' * 32,
        client: mockHttp,
      ),
      store: InMemoryOfflineSyncStore(),
    );
    await service.sync();
    expect(backend.initialized, isFalse);
    expect(backend.initCount, 0);
    expect(resources.isLoaded('llm'), isFalse);
  });
}
