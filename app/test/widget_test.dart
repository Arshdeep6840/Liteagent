import 'dart:async';
import 'dart:convert';

import 'package:fake_async/fake_async.dart';
import 'package:flutter/material.dart';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/core/secure_storage.dart';
import 'package:liteagent_app/features/approvals/approval_card.dart';
import 'package:liteagent_app/features/automation/jobs_screen.dart';
import 'package:liteagent_app/features/memory/memory_screen.dart';
import 'package:liteagent_app/features/settings/settings_sheet.dart';
import 'package:liteagent_app/features/share_intent/share_handler.dart';
import 'package:liteagent_app/features/offline/connectivity.dart';
import 'package:liteagent_app/features/offline/local_llm.dart';
import 'package:liteagent_app/features/offline/task_queue.dart';
import 'package:liteagent_app/main.dart';

class _FakeSecureStorage extends FlutterSecureStorage {
  final Map<String, String> data = {};

  _FakeSecureStorage() : super();

  @override
  Future<String?> read({
    required String key,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async =>
      data[key];

  @override
  Future<void> write({
    required String key,
    required String? value,
    IOSOptions? iOptions,
    AndroidOptions? aOptions,
    LinuxOptions? lOptions,
    WebOptions? webOptions,
    MacOsOptions? mOptions,
    WindowsOptions? wOptions,
  }) async {
    if (value == null) {
      data.remove(key);
    } else {
      data[key] = value;
    }
  }
}

class _FakeLlmBackend implements LocalLlmBackend {
  bool initialized = false;
  bool disposed = false;

  @override
  Future<void> init(String modelPath) async {
    initialized = true;
    disposed = false;
  }

  @override
  Stream<String> generate(String prompt) async* {
    yield 'offline: ';
    yield prompt;
  }

  @override
  Future<void> dispose() async {
    disposed = true;
  }
}

class _InMemoryQueueStore implements OfflineQueueStore {
  final List<Map<String, dynamic>> rows = [];
  int _nextId = 1;

  @override
  Future<int> insertTask({
    required String clientTaskId,
    required String prompt,
    String? sessionId,
  }) async {
    if (rows.any((r) => r['client_task_id'] == clientTaskId)) return 0;
    final id = _nextId++;
    rows.add({
      'id': id,
      'client_task_id': clientTaskId,
      'session_id': sessionId,
      'prompt': prompt,
      'status': 'queued',
    });
    return id;
  }

  @override
  Future<List<Map<String, dynamic>>> listQueued() async {
    return rows.where((r) => r['status'] == 'queued').toList();
  }

  @override
  Future<void> updateStatus(int id, String status) async {
    for (final r in rows) {
      if (r['id'] == id) r['status'] = status;
    }
  }

  @override
  Future<void> close() async {}
}

void main() {
  test('SecureConfigStore persists URL and token and injects Bearer header', () async {
    final storage = _FakeSecureStorage();
    final store = SecureConfigStore(storage: storage);
    await store.saveConfig(hubUrl: 'https://hub.tail.ts.net/', apiToken: 'secret-token-32-chars');

    final url = await store.loadHubUrl();
    final token = await store.loadApiToken();
    expect(url, 'https://hub.tail.ts.net/');
    expect(token, 'secret-token-32-chars');

    String? seenAuth;
    final mockHttp = MockClient((req) async {
      seenAuth = req.headers['Authorization'];
      return http.Response('[]', 200);
    });
    final client = LiteAgentApiClient(baseUrl: url, apiToken: token!, client: mockHttp);
    await client.listSessions();
    expect(seenAuth, 'Bearer secret-token-32-chars');
  });

  test('SSE parser handles status, token, tool_start, approval_required, tool_result, done',
      () async {
    const sseBody = ''
        ': keepalive\n\n'
        'event: status\n'
        'data: {"task_run_id":"r1","session_id":"s1","stage":"planning","step":0}\n\n'
        'event: tool_start\n'
        'data: {"tool_name":"write_file","risk_tier":1,"args":{"path":"a.txt"}}\n\n'
        'event: approval_required\n'
        'data: {"approval_id":"ap1","tool_name":"write_file","risk_tier":1,"args":{"path":"a.txt"},"expires_at":"2026-12-25T16:00:00Z"}\n\n'
        'event: tool_result\n'
        'data: {"tool_name":"write_file","ok":true,"output_preview":"ok","duration_ms":4}\n\n'
        'event: token\n'
        'data: {"delta":"Done!"}\n\n'
        'event: done\n'
        'data: {"task_run_id":"r1","session_id":"s1","total_steps":1,"status":"completed"}\n\n';

    final mockHttp = MockClient.streaming((req, bodyStream) async {
      return http.StreamedResponse(
        Stream.value(utf8.encode(sseBody)),
        200,
        headers: {'content-type': 'text/event-stream'},
      );
    });
    final client = LiteAgentApiClient(baseUrl: 'http://127.0.0.1:8000', apiToken: 'a' * 32, client: mockHttp);
    final events = await client.streamChat(prompt: 'Write a.txt').toList();
    expect(events.map((e) => e.event).toList(), [
      'status',
      'tool_start',
      'approval_required',
      'tool_result',
      'token',
      'done',
    ]);
  });

  testWidgets('ApprovalCard submits approve, modify, and reject decisions', (tester) async {
    final decisions = <(String, Map<String, dynamic>?)>[];
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: ApprovalCard(
            approval: {
              'approval_id': 'ap1',
              'tool_name': 'write_file',
              'risk_tier': 1,
              'args': {'path': 'out.txt', 'content': 'orig'},
              'expires_at': DateTime.now().toUtc().add(const Duration(minutes: 5)).toIso8601String(),
            },
            onDecide: (decision, modified) async {
              decisions.add((decision, modified));
            },
          ),
        ),
      ),
    );

    await tester.tap(find.text('Approve'));
    await tester.pump();
    await tester.tap(find.text('Edit & Approve'));
    await tester.pump();
    await tester.tap(find.text('Reject'));
    await tester.pump();

    expect(decisions.length, 3);
    expect(decisions[0].$1, 'approve');
    expect(decisions[1].$1, 'modify');
    expect(decisions[1].$2?['path'], 'out.txt');
    expect(decisions[2].$1, 'reject');
  });

  test('HubConnectivityWatcher switches to offline mode on timeout and invokes local LLM',
      () async {
    final failingHttp = MockClient((req) async => http.Response('down', 503));
    final client = LiteAgentApiClient(baseUrl: 'http://127.0.0.1:8000', apiToken: 'a' * 32, client: failingHttp);
    final watcher = HubConnectivityWatcher(apiClient: client);
    final online = await watcher.checkNow();
    expect(online, isFalse);
    expect(watcher.mode, HubMode.offlineChat);

    final backend = _FakeLlmBackend();
    final llm = OfflineLocalLlmService(modelPath: 'qwen.gguf', backend: backend);
    final out = await llm.generate('hello').join();
    expect(out, 'offline: hello');
    expect(backend.initialized, isTrue);
    await llm.disposeWeights();
    watcher.dispose();
  });

  test('OfflineLocalLlmService disposes native weights after 5 minutes of inactivity', () {
    fakeAsync((async) {
      final backend = _FakeLlmBackend();
      final llm = OfflineLocalLlmService(modelPath: 'qwen.gguf', backend: backend);

      llm.ensureLoaded();
      async.flushMicrotasks();
      expect(llm.isLoaded, isTrue);
      expect(backend.disposed, isFalse);

      async.elapse(const Duration(minutes: 4, seconds: 59));
      expect(llm.isLoaded, isTrue);

      async.elapse(const Duration(seconds: 2));
      async.flushMicrotasks();
      expect(llm.isLoaded, isFalse);
      expect(backend.disposed, isTrue);
    });
  });

  test('OfflineTaskQueue flushes pending tasks in FIFO order without duplicates', () async {
    final sentPrompts = <String>[];
    final mockHttp = MockClient.streaming((req, bodyStream) async {
      final raw = await bodyStream.bytesToString();
      sentPrompts.add((jsonDecode(raw) as Map<String, dynamic>)['prompt'] as String);
      return http.StreamedResponse(
        Stream.value(utf8.encode('event: done\ndata: {"status":"completed"}\n\n')),
        200,
      );
    });
    final client = LiteAgentApiClient(baseUrl: 'http://127.0.0.1:8000', apiToken: 'a' * 32, client: mockHttp);
    final store = _InMemoryQueueStore();
    final queue = OfflineTaskQueue(store: store);

    await queue.enqueue(prompt: 'first', clientTaskId: 'c1');
    await queue.enqueue(prompt: 'first', clientTaskId: 'c1'); // duplicate ignored
    await queue.enqueue(prompt: 'second', clientTaskId: 'c2');

    final flushed = await queue.flushAll(client);
    expect(flushed, 2);
    expect(sentPrompts, ['first', 'second']);
    expect(await queue.listPending(), isEmpty);
    expect(store.rows.every((r) => r['status'] == 'completed'), isTrue);

    // Second flush does nothing
    expect(await queue.flushAll(client), 0);
  });

  testWidgets('LiteAgentApp renders ChatScreen', (tester) async {
    final mockHttp = MockClient((_) async => http.Response('[]', 200));
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    await tester.pumpWidget(
      LiteAgentApp(apiClient: client, configStore: const SecureConfigStore()),
    );
    expect(find.text('LiteAgent'), findsOneWidget);
    expect(find.text('Send'), findsOneWidget);
  });

  testWidgets('MemoryScreen lists memories and supports pin and delete', (tester) async {
    final calls = <String>[];
    final mockHttp = MockClient((req) async {
      calls.add('${req.method} ${req.url.path}');
      if (req.method == 'GET') {
        return http.Response(
          jsonEncode([
            {
              'id': 1,
              'category': 'preference',
              'content': 'User prefers concise replies.',
              'pinned': false,
              'confidence': 1.0,
              'is_active': true,
              'created_at': '2026-12-25T00:00:00Z',
              'updated_at': '2026-12-25T00:00:00Z',
            }
          ]),
          200,
        );
      }
      if (req.method == 'PATCH') {
        return http.Response(
          jsonEncode({
            'id': 1,
            'category': 'preference',
            'content': 'User prefers concise replies.',
            'pinned': true,
            'confidence': 1.0,
            'is_active': true,
            'created_at': '2026-12-25T00:00:00Z',
            'updated_at': '2026-12-25T00:00:00Z',
          }),
          200,
        );
      }
      if (req.method == 'DELETE') {
        return http.Response('', 204);
      }
      return http.Response('{}', 200);
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    await tester.pumpWidget(MaterialApp(home: MemoryScreen(apiClient: client)));
    await tester.pumpAndSettle();

    expect(find.text('User prefers concise replies.'), findsOneWidget);
    await tester.tap(find.byIcon(Icons.push_pin_outlined));
    await tester.pumpAndSettle();
    await tester.tap(find.byIcon(Icons.delete_outline));
    await tester.pumpAndSettle();

    expect(calls, contains('PATCH /api/v1/memory/1'));
    expect(calls, contains('DELETE /api/v1/memory/1'));
  });

  testWidgets('JobsScreen renders jobs and triggers toggle and Run Now', (tester) async {
    final calls = <String>[];
    final mockHttp = MockClient((req) async {
      calls.add('${req.method} ${req.url.path}');
      if (req.method == 'GET') {
        return http.Response(
          jsonEncode([
            {
              'id': 'j1',
              'name': 'Daily Digest',
              'cron_expr': '0 8 * * *',
              'prompt': 'Summarize notes',
              'enabled': true,
              'last_status': 'completed',
              'created_at': '2026-12-25T00:00:00Z',
            }
          ]),
          200,
        );
      }
      if (req.method == 'PATCH') {
        return http.Response(
          jsonEncode({
            'id': 'j1',
            'name': 'Daily Digest',
            'cron_expr': '0 8 * * *',
            'prompt': 'Summarize notes',
            'enabled': false,
            'last_status': 'completed',
            'created_at': '2026-12-25T00:00:00Z',
          }),
          200,
        );
      }
      if (req.method == 'POST') {
        return http.Response(
          jsonEncode({'job_id': 'j1', 'task_run_id': 'tr1', 'status': 'triggered'}),
          202,
        );
      }
      return http.Response('{}', 200);
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    await tester.pumpWidget(MaterialApp(home: JobsScreen(apiClient: client)));
    await tester.pumpAndSettle();

    expect(find.text('Daily Digest'), findsOneWidget);
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Run Now'));
    await tester.pumpAndSettle();

    expect(calls, contains('PATCH /api/v1/jobs/j1'));
    expect(calls, contains('POST /api/v1/jobs/j1/run'));
  });

  testWidgets('ShareIntentSheet routes to chat or RAG ingest', (tester) async {
    String? sentPrompt;
    var ingested = false;
    final mockHttp = MockClient.streaming((req, _) async {
      if (req.url.path == '/api/v1/rag/ingest') ingested = true;
      return http.StreamedResponse(Stream.value(utf8.encode('[]')), 200);
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: ShareIntentSheet(
            payload: const SharedPayload(
              kind: SharedItemKind.url,
              label: 'spec.txt',
              text: 'https://example.com/spec',
            ),
            apiClient: client,
            onSendToChat: (prompt, _) => sentPrompt = prompt,
          ),
        ),
      ),
    );
    await tester.tap(find.text('Send to Chat'));
    await tester.pumpAndSettle();
    expect(sentPrompt, 'https://example.com/spec');

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: ShareIntentSheet(
            payload: const SharedPayload(
              kind: SharedItemKind.pdf,
              label: 'doc.pdf',
              text: 'pdf content',
            ),
            apiClient: client,
            onSendToChat: (_, __) {},
          ),
        ),
      ),
    );
    await tester.tap(find.text('Index to Knowledge Base'));
    await tester.pumpAndSettle();
    expect(ingested, isTrue);
  });

  testWidgets('SettingsSheet renders 7-day observability card', (tester) async {
    final mockHttp = MockClient((req) async {
      if (req.url.path == '/api/v1/health') {
        return http.Response(
          jsonEncode({'status': 'ok', 'active_model': 'llama3.1:8b', 'rss_mb': 150.0}),
          200,
        );
      }
      if (req.url.path == '/api/v1/metrics') {
        return http.Response(
          jsonEncode({
            'total_runs': 12,
            'median_ttft_ms': 95.0,
            'schema_valid_rate': 0.98,
            'peak_rss_mb': 172.5,
          }),
          200,
        );
      }
      return http.Response('[]', 200);
    });
    final client = LiteAgentApiClient(
      baseUrl: 'http://127.0.0.1:8000',
      apiToken: 'a' * 32,
      client: mockHttp,
    );
    await tester.pumpWidget(
      MaterialApp(
        home: SettingsSheet(
          apiClient: client,
          configStore: const SecureConfigStore(),
          onSaved: () {},
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('7-Day Observability'), findsOneWidget);
    expect(find.textContaining('Runs: 12'), findsOneWidget);
  });
}
