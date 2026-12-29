import 'dart:async';

import 'package:llama_cpp_dart/llama_cpp_dart.dart';

/// Injectable backend interface for managed-isolate GGUF inference.
abstract class LocalLlmBackend {
  Future<void> init(String modelPath);
  Stream<String> generate(String prompt);
  Future<void> dispose();
}

/// Optional capability for backends that can apply an updated context window.
abstract class ContextAwareLlmBackend {
  void configureContextSize(int contextSize);
}

class LlamaCppBackend implements LocalLlmBackend, ContextAwareLlmBackend {
  int _contextSize;

  LlamaCppBackend({int contextSize = 2048}) : _contextSize = contextSize;

  int get contextSize => _contextSize;

  @override
  void configureContextSize(int contextSize) {
    _contextSize = contextSize;
  }

  @override
  Future<void> init(String modelPath) async {
    final loadCommand = LlamaLoad(
      path: modelPath,
      modelParams: ModelParams()..nGpuLayers = 0,
      contextParams: ContextParams()..nCtx = _contextSize,
      samplingParams: SamplerParams()..temp = 0.2,
    );
    _llama = LlamaParent(loadCommand);
    await _llama!.init();
  }

  LlamaParent? _llama;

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

/// Managed-isolate local 1.5B-2B GGUF inference with a strict 5-minute idle unload
/// timer, configurable 2K/4K context, and lazy weight initialization.
class OfflineLocalLlmService {
  final String modelPath;
  final Duration idleTimeout;
  final LocalLlmBackend _backend;

  int _contextSize;
  Timer? _idleTimer;
  bool _loaded = false;

  OfflineLocalLlmService({
    required this.modelPath,
    this.idleTimeout = const Duration(minutes: 5),
    int contextSize = 2048,
    LocalLlmBackend? backend,
  })  : _contextSize = contextSize,
        _backend = backend ?? LlamaCppBackend(contextSize: contextSize) {
    _validateContextSize(contextSize);
    if (_backend is ContextAwareLlmBackend) {
      (_backend as ContextAwareLlmBackend).configureContextSize(contextSize);
    }
  }

  static const List<int> allowedContextSizes = [2048, 4096];

  static void _validateContextSize(int value) {
    if (!allowedContextSizes.contains(value)) {
      throw ArgumentError('Unsupported context size $value; use $allowedContextSizes.');
    }
  }

  int get contextSize => _contextSize;
  bool get isLoaded => _loaded;

  Future<void> setContextSize(int contextSize) async {
    _validateContextSize(contextSize);
    if (contextSize == _contextSize) return;
    await disposeWeights();
    _contextSize = contextSize;
    if (_backend is ContextAwareLlmBackend) {
      (_backend as ContextAwareLlmBackend).configureContextSize(contextSize);
    }
  }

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
