import 'package:flutter_test/flutter_test.dart';
import 'package:liteagent_app/core/api_client.dart';
import 'package:liteagent_app/features/offline/canonical_sync.dart';
import 'package:liteagent_app/features/offline/local_llm.dart';
import 'package:liteagent_app/features/offline/local_provider.dart';
import 'package:liteagent_app/features/offline/local_tools.dart';
import 'package:liteagent_app/features/offline/sync_service.dart';

class _QueuedBackend implements LocalLlmBackend {
  final List<String> outputs;
  final List<String> prompts = [];
  bool initialized = false;
  bool disposed = false;
  int _idx = 0;

  _QueuedBackend(this.outputs);

  @override
  Future<void> init(String modelPath) async {
    initialized = true;
    disposed = false;
  }

  @override
  Stream<String> generate(String prompt) async* {
    prompts.add(prompt);
    final out = outputs[_idx < outputs.length ? _idx : outputs.length - 1];
    _idx += 1;
    for (var i = 0; i < out.length; i += 5) {
      yield out.substring(i, i + 5 > out.length ? out.length : i + 5);
    }
  }

  @override
  Future<void> dispose() async {
    disposed = true;
  }
}

OfflineSyncService _syncService(InMemoryOfflineSyncStore store) => OfflineSyncService(
      apiClient: LiteAgentApiClient(
        baseUrl: 'http://127.0.0.1:8000',
        apiToken: 'a' * 32,
      ),
      store: store,
    );

void main() {
  test('strict JSON-schema validation rejects unknown, missing, and out-of-range args',
      () async {
    final store = InMemoryOfflineSyncStore();
    final runtime = LocalToolRuntime(syncService: _syncService(store));

    final unknown = await runtime.execute('create_task', {'title': 'x', 'evil': true});
    expect(unknown.ok, isFalse);
    expect(unknown.status, 'failed');
    expect(unknown.error, contains('Unknown argument'));

    final missing = await runtime.execute('create_task', {});
    expect(missing.ok, isFalse);
    expect(missing.error, contains('title'));

    final badRange = await runtime.execute('create_task', {'title': 'x', 'priority': 9});
    expect(badRange.ok, isFalse);

    final invented = await runtime.execute('run_shell', {'cmd': 'rm -rf /'});
    expect(invented.ok, isFalse);
    expect(invented.status, 'denied');
    expect(invented.error, contains('Unknown tool'));
  });

  test('risk tiers: Tier 0 auto-runs, Tier 1 asks, Tier 2 denies without approval', () async {
    final store = InMemoryOfflineSyncStore();
    final service = _syncService(store);
    final runtime = LocalToolRuntime(syncService: service);

    final list = await runtime.execute('list_tasks', {});
    expect(list.ok, isTrue);
    expect(list.status, 'completed');

    final approvals = <String>[];
    final created = await runtime.execute(
      'create_task',
      {'title': 'Buy milk', 'priority': 2},
      requestApproval: (req) async {
        approvals.add(req.toolName);
        return true;
      },
    );
    expect(created.ok, isTrue);
    expect(approvals, ['create_task']);
    final tasks = await service.listLocal('task');
    expect(tasks, hasLength(1));
    expect(tasks.first['title'], 'Buy milk');
    expect(await store.listOutbox(), hasLength(1));

    final taskId = '${tasks.first['id']}';
    final deniedDelete = await runtime.execute('delete_task', {'task_id': taskId});
    expect(deniedDelete.ok, isFalse);
    expect(deniedDelete.status, 'denied');
    expect(deniedDelete.riskTier, 2);
    expect(await service.listLocal('task'), hasLength(1));

    final approvedDelete = await runtime.execute(
      'delete_task',
      {'task_id': taskId},
      requestApproval: (req) async => req.riskTier == 2,
    );
    expect(approvedDelete.ok, isTrue);
    expect(await service.listLocal('task'), isEmpty);
  });

  test('local tool handlers persist preferences, reminders, and memories', () async {
    final store = InMemoryOfflineSyncStore();
    final service = _syncService(store);
    final runtime = LocalToolRuntime(
      syncService: service,
      tier1RequireApproval: false,
    );

    final pref = await runtime.execute('set_preference', {'key': 'voice', 'value': 'on'});
    expect(pref.ok, isTrue);
    final got = await runtime.execute('get_preference', {'key': 'voice'});
    expect((got.output!['value']), 'on');

    final reminder = await runtime.execute('create_reminder', {
      'text': 'Stand up',
      'remind_at': '2026-12-29T09:00:00Z',
    });
    expect(reminder.ok, isTrue);
    final listed = await runtime.execute('list_reminders', {});
    expect(listed.output!['count'], 1);

    final memory = await runtime.execute('save_memory', {
      'category': 'profile',
      'content': 'User prefers concise answers',
    });
    expect(memory.ok, isTrue);
    final search = await runtime.execute('search_memory', {'query': 'concise'});
    expect(search.output!['count'], 1);

    final prefDelete = await runtime.execute('delete_preference', {'key': 'voice'});
    // delete_preference is not registered; unknown tools can never run.
    expect(prefDelete.ok, isFalse);
    expect(prefDelete.status, 'denied');
  });

  test('Qwen prompt includes tool schema and parser extracts multiple tool calls', () {
    final parsed = parseLocalToolOutput(
      'Sure\n<tool_call>{"name":"list_tasks","arguments":{"limit":5}}</tool_call>\n'
      '<tool_call>{"name":"create_task","arguments":"{\\"title\\":\\"A\\"}"}</tool_call>',
    );
    expect(parsed.calls, hasLength(2));
    expect(parsed.calls.first.name, 'list_tasks');
    expect(parsed.calls.first.arguments['limit'], 5);
    expect(parsed.calls[1].arguments['title'], 'A');
    expect(parsed.text, 'Sure');

    final broken = parseLocalToolOutput('<tool_call>{not json</tool_call>');
    expect(broken.calls, isEmpty);

    final toolSpec = LocalToolSpec(
      name: 'list_tasks',
      description: 'List tasks',
      riskTier: 0,
      inputSchema: {
        'type': 'object',
        'properties': {'limit': {'type': 'integer'}},
        'required': <String>[],
        'additionalProperties': false,
      },
    );
    final prompt = buildQwenPrompt(
      [
        {'role': 'user', 'content': 'hi'},
      ],
      tools: [toolSpec],
      contextSize: 2048,
    );
    expect(prompt, contains('<|im_start|>system'));
    expect(prompt, contains('list_tasks'));
    expect(prompt, contains('<tool_call>'));
    expect(prompt, endsWith('<|im_start|>assistant\n'));
  });

  test('offline agent loop validates, executes tool, and feeds result back to model',
      () async {
    final store = InMemoryOfflineSyncStore();
    final service = _syncService(store);
    final runtime = LocalToolRuntime(syncService: service);
    final backend = _QueuedBackend([
      '<tool_call>{"name":"create_task","arguments":{"title":"Buy milk"}}</tool_call>',
      'Task created.',
    ]);
    final llm = OfflineLocalLlmService(modelPath: 'qwen.gguf', backend: backend);
    final runner = LocalAgentRunner(
      provider: LocalLlmProvider(llm: llm),
      toolRuntime: runtime,
    );

    final events = await runner.run(
      history: const [],
      prompt: 'Remember to buy milk',
      requestApproval: (req) async => true,
    ).toList();

    expect(events.any((e) => e.event == 'tool_start' && e.toolName == 'create_task'), isTrue);
    expect(events.any((e) => e.event == 'tool_result' && e.ok == true), isTrue);
    final deltas = events.where((e) => e.event == 'token').map((e) => e.delta).join();
    expect(deltas, contains('Task created.'));
    expect(events.last.event, 'done');
    expect(events.last.status, 'completed');
    expect(backend.initialized, isTrue);
    expect(await service.listLocal('task'), hasLength(1));
    // Prevents leaked tool-call markup from being streamed to the UI.
    expect(deltas, isNot(contains('<tool_call>')));
  });

  test('offline agent denies unknown tool calls without executing anything', () async {
    final store = InMemoryOfflineSyncStore();
    final runtime = LocalToolRuntime(syncService: _syncService(store));
    final backend = _QueuedBackend([
      '<tool_call>{"name":"shell_exec","arguments":{"cmd":"echo pwned"}}</tool_call>',
      'I cannot run that.',
    ]);
    final llm = OfflineLocalLlmService(modelPath: 'qwen.gguf', backend: backend);
    final runner = LocalAgentRunner(
      provider: LocalLlmProvider(llm: llm),
      toolRuntime: runtime,
    );

    final events = await runner.run(
      history: const [],
      prompt: 'Run shell',
      requestApproval: (req) async => true,
    ).toList();
    final resultEvent = events.firstWhere((e) => e.event == 'tool_result');
    expect(resultEvent.ok, isFalse);
    expect((resultEvent.result?['status']), 'denied');
    expect(events.last.status, 'completed');
  });

  test('delegation policy routes complex prompts online and falls back offline', () {
    const policy = LocalDelegationPolicy();
    final simple = policy.decide(prompt: 'What is the weather?', hubAvailable: true);
    expect(simple.delegated, isFalse);
    expect(simple.providerId, 'android-local');

    final complex = policy.decide(
      prompt: 'Refactor my codebase and then write a report step by step',
      hubAvailable: true,
    );
    expect(complex.delegated, isTrue);
    expect(complex.providerId, 'ollama-local');

    final offline = policy.decide(
      prompt: 'Refactor my codebase and then write a report step by step',
      hubAvailable: false,
    );
    expect(offline.delegated, isFalse);
    expect(offline.providerId, 'android-local');
  });
}
