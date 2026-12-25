import 'dart:async';

import 'package:llama_cpp_dart/llama_cpp_dart.dart';

/// Managed-isolate local 2B-4B GGUF inference with a strict 5-minute idle unload timer (NFR-003).
class OfflineLocalLlmService {
  final String modelPath;
  final Duration idleTimeout;

  LlamaParent? _llama;
  Timer? _idleTimer;
  bool _loaded = false;

  OfflineLocalLlmService({
    required this.modelPath,
    this.idleTimeout = const Duration(minutes: 5),
  });

  bool get isLoaded => _loaded;

  Future<void> ensureLoaded() async {
    _resetIdleTimer();
    if (_loaded && _llama != null) return;

    final loadCommand = LlamaLoad(
      path: modelPath,
      modelParams: ModelParams()..nGpuLayers = 0,
      contextParams: ContextParams()..nCtx = 4096,
      samplingParams: SamplerParams()..temp = 0.2,
    );
    _llama = LlamaParent(loadCommand);
    await _llama!.init();
    _loaded = true;
  }

  Stream<String> generate(String prompt) async* {
    await ensureLoaded();
    _resetIdleTimer();
    _llama!.sendPrompt(prompt);
    await for (final token in _llama!.stream) {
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
    if (_llama != null) {
      await _llama!.dispose();
      _llama = null;
    }
    _loaded = false;
  }
}
