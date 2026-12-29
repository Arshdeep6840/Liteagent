import 'dart:io';

import 'package:flutter/material.dart';

import 'core/api_client.dart';
import 'core/secure_storage.dart';
import 'core/theme.dart';
import 'features/chat/chat_screen.dart';
import 'features/offline/canonical_sync.dart';
import 'features/offline/local_llm.dart';
import 'features/offline/local_tools.dart';
import 'features/offline/model_manager.dart';
import 'features/offline/resource_orchestrator.dart';
import 'features/offline/sync_service.dart';
import 'features/voice/voice_controller.dart';

final ThemeController appThemeController = ThemeController(ThemeMode.dark);

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // Low-RAM optimization: cap Flutter's decoded image cache to 24 MB / 60 images
  // (default is 100 MB / 1000 images), keeping memory lean on 2–4 GB phones.
  final imageCache = PaintingBinding.instance.imageCache;
  imageCache.maximumSize = 60;
  imageCache.maximumSizeBytes = 24 * 1024 * 1024;
  const store = SecureConfigStore();
  final url = await store.loadHubUrl();
  final token = (await store.loadApiToken()) ?? '';
  final client = LiteAgentApiClient(baseUrl: url, apiToken: token);

  final syncService = OfflineSyncService(
    apiClient: client,
    store: await openDefaultOfflineSyncStore(),
  );
  final localToolRuntime = LocalToolRuntime(syncService: syncService);
  final resources = LocalResourceOrchestrator();

  OfflineLocalLlmService? localLlm;
  try {
    final modelManager = OfflineModelManager();
    final activePath = await modelManager.loadActivePref();
    if (activePath != null && activePath.trim().isNotEmpty) {
      final file = File(activePath);
      if (await file.exists()) {
        if (await modelManager.hasValidGgufMagic(file)) {
          localLlm = OfflineLocalLlmService(
            modelPath: activePath,
            contextSize: modelManager.activeContextSize,
          );
          final llm = localLlm;
          resources.register(
            ManagedLocalResource(
              id: 'llm',
              kind: LocalResourceKind.llm,
              load: llm.ensureLoaded,
              unload: llm.disposeWeights,
              isLoaded: () => llm.isLoaded,
            ),
          );
        }
      }
    }
  } catch (_) {
    // No active model or unsupported platform: Hub remains fully functional.
  }

  final voiceService = VoiceService(
    hubClient: VoiceLoopClient(baseUrl: url, apiToken: token),
    local: NativeLocalVoiceAdapter(),
    resources: resources,
  );

  runApp(
    LiteAgentApp(
      apiClient: client,
      configStore: store,
      localLlm: localLlm,
      syncService: syncService,
      localToolRuntime: localToolRuntime,
      resourceOrchestrator: resources,
      voiceService: voiceService,
    ),
  );
}

class LiteAgentApp extends StatelessWidget {
  final LiteAgentApiClient apiClient;
  final SecureConfigStore configStore;
  final OfflineLocalLlmService? localLlm;
  final OfflineSyncService? syncService;
  final LocalToolRuntime? localToolRuntime;
  final LocalResourceOrchestrator? resourceOrchestrator;
  final VoiceService? voiceService;

  const LiteAgentApp({
    super.key,
    required this.apiClient,
    required this.configStore,
    this.localLlm,
    this.syncService,
    this.localToolRuntime,
    this.resourceOrchestrator,
    this.voiceService,
  });

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<ThemeMode>(
      valueListenable: appThemeController,
      builder: (context, mode, _) => MaterialApp(
        title: 'Lite Agent',
        debugShowCheckedModeBanner: false,
        theme: buildLiteAgentLightTheme(),
        darkTheme: buildLiteAgentDarkTheme(),
        themeMode: mode,
        home: ChatScreen(
          apiClient: apiClient,
          configStore: configStore,
          themeController: appThemeController,
          localLlm: localLlm,
          syncService: syncService,
          localToolRuntime: localToolRuntime,
          resourceOrchestrator: resourceOrchestrator,
          voiceService: voiceService,
        ),
      ),
    );
  }
}
