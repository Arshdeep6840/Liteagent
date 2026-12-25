import 'dart:async';

import 'package:llama_cpp_dart/llama_cpp_dart.dart';

/// Injectable backend interface for managed-isolate GGUF inference.
abstract class LocalLlmBackend {
  Future<void> init(String modelPath);
  Stream<String> generate(String prompt);
  Future<void> dispose();
}

class LlamaCppBackend implements LocalLlmBackend {
  LlamaParent? _llama;

  @override
  Future<void> init(String modelPath) async {
    final loadCommand = LlamaLoad(
      path: modelPath,
      modelParams: ModelParams()..nGpuLayers = 0,
      contextParams: ContextParams()..nCtx = 4096,
      samplingParams: SamplerParams()..temp = 0.2,
    );
    _llama = LlamaParent(loadCommand);
    await _llama!.init();
  }

  @override
  Stream<String> generate(String prompt) {
    _llama!.sendPrompt(prompt);
    return _llama!.stream;
  }

  @override
  Future<void> dispose() async {
    if (_llama != null) {
      await _llama!.dispose();
      _llama = null;
    }
  }
}

/// Managed-isolate local 2B-4B GGUF inference with a strict 5-minute idle unload timer (NFR-003).
class OfflineLocalLlmService {
  final String modelPath;
  final Duration idleTimeout;
  final LocalLlmBackend _backend;

  Timer? _idleTimer;
  bool _loaded = false;

  OfflineLocalLlmService({
    required this.modelPath,
    this.idleTimeout = const Duration(minutes: 5),
    LocalLlmBackend? backend,
  }) : _backend = backend ?? LlamaCppBackend();

  bool get isLoaded => _loaded;

  Future<void> ensureLoaded() async {
    _resetIdleTimer();
    if (_loaded) return;
    await _backend.init(modelPath);
    _loaded = true;
  }

  Stream<String> generate(String prompt) async* {
    await ensureLoaded();
    _resetIdleTimer();
    await for (final token in _backend.generate(prompt)) {
      _resetIdleTimer();
      yield token;
    }
  }

  void _resetIdleTimer() {
    _idleTimer?.cancel();
    _idleTimer = Timer(idleTimeout, () {
      disposeWeights();
    });
  }

  Future<void> disposeWeights() async {
    _idleTimer?.cancel();
    _idleTimer = null;
    if (_loaded) {
      await _backend.dispose();
      _loaded = false;
    }
  }
}
