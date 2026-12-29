import 'dart:async';

enum LocalResourceKind { llm, stt, tts, embeddings }

enum MemoryPressureLevel { moderate, low, critical }

class ManagedLocalResource {
  final String id;
  final LocalResourceKind kind;
  final Future<void> Function() load;
  final Future<void> Function() unload;
  final bool Function() isLoaded;
  final Duration idleTimeout;

  const ManagedLocalResource({
    required this.id,
    required this.kind,
    required this.load,
    required this.unload,
    required this.isLoaded,
    this.idleTimeout = const Duration(minutes: 5),
  });
}

class _ResourceState {
  final ManagedLocalResource resource;
  bool loaded = false;
  Timer? idleTimer;
  Future<void>? pendingLoad;

  _ResourceState(this.resource);
}

/// Coordinates lazy loading and deterministic unloading of on-device resources
/// (LLM, STT, TTS, embeddings) to stay within a 6 GB Android RAM budget.
class LocalResourceOrchestrator {
  final Map<String, _ResourceState> _states = {};

  void register(ManagedLocalResource resource) {
    if (_states.containsKey(resource.id)) {
      throw ArgumentError('Resource ${resource.id} already registered.');
    }
    _states[resource.id] = _ResourceState(resource);
  }

  bool isRegistered(String id) => _states.containsKey(id);

  void unregister(String id) {
    final state = _states.remove(id);
    state?.idleTimer?.cancel();
  }

  bool isLoaded(String id) => _states[id]?.loaded ?? false;

  Set<String> get loadedIds => {
        for (final entry in _states.entries)
          if (entry.value.loaded) entry.key,
      };

  Future<void> acquire(String id) async {
    final state = _states[id];
    if (state == null) {
      throw ArgumentError('Unknown local resource: $id');
    }
    state.idleTimer?.cancel();
    state.idleTimer = null;
    if (!state.loaded) {
      final pending = state.pendingLoad;
      if (pending != null) {
        await pending;
        return;
      }
      final loadFuture = () async {
        try {
          await state.resource.load();
          state.loaded = true;
        } finally {
          state.pendingLoad = null;
        }
      }();
      state.pendingLoad = loadFuture;
      await loadFuture;
    }
  }

  void release(String id) {
    final state = _states[id];
    if (state == null || !state.loaded) return;
    state.idleTimer?.cancel();
    state.idleTimer = Timer(state.resource.idleTimeout, () {
      unload(id);
    });
  }

  Future<void> unload(String id) async {
    final state = _states[id];
    if (state == null) return;
    state.idleTimer?.cancel();
    state.idleTimer = null;
    final pending = state.pendingLoad;
    if (pending != null) {
      try {
        await pending;
      } catch (_) {}
    }
    if (!state.loaded) return;
    state.loaded = false;
    await state.resource.unload();
  }

  Future<void> unloadKind(LocalResourceKind kind) async {
    for (final entry in _states.values.toList()) {
      if (entry.resource.kind == kind) {
        await unload(entry.resource.id);
      }
    }
  }

  /// Unload progressively more resources as memory pressure increases.
  Future<void> onMemoryPressure(MemoryPressureLevel level) async {
    switch (level) {
      case MemoryPressureLevel.moderate:
        await unloadKind(LocalResourceKind.embeddings);
        break;
      case MemoryPressureLevel.low:
        await unloadKind(LocalResourceKind.embeddings);
        await unloadKind(LocalResourceKind.tts);
        await unloadKind(LocalResourceKind.stt);
        break;
      case MemoryPressureLevel.critical:
        for (final state in _states.values.toList()) {
          await unload(state.resource.id);
        }
        break;
    }
  }

  Future<void> disposeAll() async {
    for (final state in _states.values.toList()) {
      await unload(state.resource.id);
    }
  }
}
