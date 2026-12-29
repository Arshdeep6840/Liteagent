import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/core/secure_storage.dart';
import 'package:liteagent_app/features/chat/chat_screen.dart';
import 'package:liteagent_app/features/offline/canonical_sync.dart';
import 'package:liteagent_app/features/offline/connectivity.dart';
import 'package:liteagent_app/features/offline/local_llm.dart';
import 'package:liteagent_app/features/offline/local_tools.dart';
import 'package:liteagent_app/features/offline/resource_orchestrator.dart';
import 'package:liteagent_app/features/offline/sync_service.dart';

class _OfflineBackend implements LocalLlmBackend {
  @override
  Future<void> init(String modelPath) async {}

  @override
  Stream<String> generate(String prompt) async* {
    yield 'Local ';
    yield 'answer';
  }

  @override
  Future<void> dispose() async {}
}

void main() {
  testWidgets('ChatScreen offline send uses local model, canonical sync, and voice controls',
      (tester) async {
    final mockHttp = MockClient((req) async {
      // Hub is unreachable; all network calls fail so ChatScreen stays offline.
      throw Exception('offline');
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    final store = InMemoryOfflineSyncStore();
    final syncService = OfflineSyncService(apiClient: client, store: store);
    final runtime = LocalToolRuntime(syncService: syncService);
    final llm = OfflineLocalLlmService(
      modelPath: 'qwen.gguf',
      backend: _OfflineBackend(),
    );
    final resources = LocalResourceOrchestrator();
    resources.register(ManagedLocalResource(
      id: 'llm',
      kind: LocalResourceKind.llm,
      load: llm.ensureLoaded,
      unload: llm.disposeWeights,
      isLoaded: () => llm.isLoaded,
    ));
    final watcher = HubConnectivityWatcher(apiClient: client);
    await watcher.checkNow();

    await tester.pumpWidget(
      MaterialApp(
        home: ChatScreen(
          apiClient: client,
          configStore: const SecureConfigStore(),
          connectivityWatcher: watcher,
          localLlm: llm,
          syncService: syncService,
          localToolRuntime: runtime,
          resourceOrchestrator: resources,
        ),
      ),
    );
    await tester.pump();
    expect(find.byTooltip('Voice input'), findsOneWidget);
    expect(find.byTooltip('Speak replies'), findsOneWidget);

    await tester.enterText(find.byType(TextField).first, 'Hello offline');
    await tester.pump();
    await tester.tap(find.byTooltip('Send message'));
    await tester.pumpAndSettle();
    await tester.pump(const Duration(milliseconds: 100));
    await tester.pump();

    expect(find.textContaining('Local answer', findRichText: true), findsOneWidget);
    final messages = await syncService.listLocal('message');
    expect(messages, hasLength(2));
    expect(messages.any((m) => m['role'] == 'user' && m['content'] == 'Hello offline'), isTrue);
    expect(messages.any((m) => m['role'] == 'assistant' && m['content'] == 'Local answer'), isTrue);
    final conversations = await syncService.listLocal('conversation');
    expect(conversations, hasLength(1));
    expect(conversations.first['active_model'], 'android-local');
    final outbox = await store.listOutbox();
    expect(outbox, hasLength(3));
    expect(
      jsonDecode(outbox.first['data_json'] as String),
      isA<Map<String, dynamic>>(),
    );
  });
}
