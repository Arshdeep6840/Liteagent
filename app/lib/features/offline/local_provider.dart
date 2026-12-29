import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'local_llm.dart';
import 'local_tools.dart';

class LocalProviderToolCall {
  final String name;
  final Map<String, dynamic> arguments;

  const LocalProviderToolCall({required this.name, required this.arguments});
}

class ParsedLocalOutput {
  final String text;
  final List<LocalProviderToolCall> calls;

  const ParsedLocalOutput({required this.text, required this.calls});
}

final RegExp _toolCallBlock = RegExp(
  r'<tool_call>\s*([\s\S]*?)\s*</tool_call>',
  multiLine: true,
);

/// Parse Qwen3-style tool calls (`<tool_call>{"name":..,"arguments":{..}}</tool_call>`)
/// without ever executing anything here. The app's LocalToolRuntime validates args.
ParsedLocalOutput parseLocalToolOutput(String raw) {
  final calls = <LocalProviderToolCall>[];
  for (final match in _toolCallBlock.allMatches(raw)) {
    final body = (match.group(1) ?? '').trim();
    if (body.isEmpty) continue;
    try {
      final decoded = jsonDecode(body);
      if (decoded is Map) {
        final name = (decoded['name'] ?? decoded['tool'] ?? '').toString().trim();
        var rawArgs = decoded['arguments'] ?? decoded['args'] ?? const <String, dynamic>{};
        if (rawArgs is String) {
          rawArgs = jsonDecode(rawArgs);
        }
        if (name.isNotEmpty && rawArgs is Map) {
          calls.add(
            LocalProviderToolCall(
              name: name,
              arguments: Map<String, dynamic>.from(rawArgs),
            ),
          );
        }
      }
    } catch (_) {
      // Malformed model tool call is ignored (never executed).
    }
  }
  final text = raw.replaceAll(_toolCallBlock, '').trim();
  return ParsedLocalOutput(text: text, calls: calls);
}

String _roleContent(Map<String, dynamic> message) {
  final content = '${message['content'] ?? ''}'.trim();
  final toolName = '${message['tool_name'] ?? ''}'.trim();
  if (message['role'] == 'tool' && toolName.isNotEmpty) {
    return 'Tool "$toolName" result:\n$content';
  }
  return content;
}

/// Build a ChatML/Qwen3 prompt with strict tool schemas, keeping history under
/// 80% of the configured context window (approximate 3.5 chars/token budget).
String buildQwenPrompt(
  List<Map<String, dynamic>> messages, {
  List<LocalToolSpec> tools = const [],
  int contextSize = 2048,
}) {
  final systemParts = <String>[
    'You are LiteAgent running fully offline on a phone. Be concise and accurate. /no_think',
    if (tools.isNotEmpty)
      'Available tools (JSON schemas). Call a tool only by replying with '
          '<tool_call>{"name":"tool_name","arguments":{...}}</tool_call> using one '
          'listed tool at a time. Never invent tools or extra arguments.\n'
          '${jsonEncode([for (final t in tools) {'name': t.name, 'description': t.description, 'parameters': t.inputSchema}])}',
  ];
  for (final message in messages) {
    if (message['role'] == 'system') {
      final extra = '${message['content'] ?? ''}'.trim();
      if (extra.isNotEmpty) systemParts.add(extra);
    }
  }
  final system = systemParts.join('\n\n');
  final maxChars = max(1200, (contextSize * 0.8 * 3.5).round());

  final chatMessages = messages
      .where((m) => m['role'] != 'system')
      .map((m) => {'role': '${m['role'] ?? 'user'}', 'content': _roleContent(m)})
      .toList();

  int promptLength(List<Map<String, String>> selected) {
    var total = system.length + 64;
    for (final m in selected) {
      total += m['role']!.length + m['content']!.length + 32;
    }
    return total;
  }

  while (chatMessages.length > 1 && promptLength(chatMessages) > maxChars) {
    chatMessages.removeAt(0);
  }
  if (chatMessages.isNotEmpty && promptLength(chatMessages) > maxChars) {
    final last = chatMessages.last;
    final available = max(256, maxChars - (system.length + last['role']!.length + 64));
    final content = last['content']!;
    if (content.length > available) {
      chatMessages[chatMessages.length - 1] = {
        'role': last['role']!,
        'content': content.substring(content.length - available),
      };
    }
  }

  final buffer = StringBuffer();
  buffer.write('<|im_start|>system\n$system<|im_end|>\n');
  for (final message in chatMessages) {
    final role = message['role'] == 'tool' ? 'user' : message['role'];
    buffer.write('<|im_start|>$role\n${message['content']}<|im_end|>\n');
  }
  buffer.write('<|im_start|>assistant\n');
  return buffer.toString();
}

/// On-device Qwen3 local provider adapter with the same canonical message and
/// tool contracts used by the Hub provider registry.
class LocalLlmProvider {
  final OfflineLocalLlmService llm;

  LocalLlmProvider({required this.llm});

  int get contextSize => llm.contextSize;

  String buildPrompt(
    List<Map<String, dynamic>> messages, {
    List<LocalToolSpec> tools = const [],
  }) =>
      buildQwenPrompt(messages, tools: tools, contextSize: contextSize);

  Stream<String> rawGenerate(String prompt) => llm.generate(prompt);

  Stream<String> streamChat(
    List<Map<String, dynamic>> messages, {
    List<LocalToolSpec> tools = const [],
  }) async* {
    final prompt = buildPrompt(messages, tools: tools);
    yield* llm.generate(prompt);
  }
}

class LocalAgentEvent {
  final String event;
  final String? delta;
  final String? toolName;
  final int? riskTier;
  final Map<String, dynamic>? args;
  final Map<String, dynamic>? result;
  final bool? ok;
  final String? error;
  final String? status;

  const LocalAgentEvent({
    required this.event,
    this.delta,
    this.toolName,
    this.riskTier,
    this.args,
    this.result,
    this.ok,
    this.error,
    this.status,
  });
}

/// Runs the offline agent loop entirely in the app: prompt -> local model ->
/// parse tool calls -> validate/approve/execute -> feed results back -> final answer.
class LocalAgentRunner {
  final LocalLlmProvider provider;
  final LocalToolRuntime? toolRuntime;
  final int maxSteps;
  final Duration taskTimeout;

  LocalAgentRunner({
    required this.provider,
    this.toolRuntime,
    this.maxSteps = 10,
    this.taskTimeout = const Duration(seconds: 180),
  });

  Stream<LocalAgentEvent> run({
    required List<Map<String, dynamic>> history,
    required String prompt,
    Future<bool> Function(LocalToolApprovalRequest request)? requestApproval,
  }) async* {
    final messages = <Map<String, dynamic>>[
      ...history.map((m) => Map<String, dynamic>.from(m)),
      {'role': 'user', 'content': prompt},
    ];
    final tools = toolRuntime?.tools.where((t) => t.enabled).toList() ?? const <LocalToolSpec>[];
    final stopwatch = Stopwatch()..start();
    var completed = false;

    for (var step = 1; step <= maxSteps; step++) {
      final remaining = taskTimeout - stopwatch.elapsed;
      if (remaining <= Duration.zero) {
        yield const LocalAgentEvent(
          event: 'error',
          error: 'Offline task timed out after 180s.',
        );
        yield const LocalAgentEvent(event: 'done', status: 'timeout');
        return;
      }

      final fullPrompt = provider.buildPrompt(messages, tools: tools);
      final raw = StringBuffer();
      var hold = '';
      var inToolCall = false;

      try {
        final stream = provider.rawGenerate(fullPrompt).timeout(remaining);
        await for (final token in stream) {
          if (stopwatch.elapsed > taskTimeout) {
            throw TimeoutException('Offline task timed out.');
          }
          raw.write(token);
          if (inToolCall) continue;
          hold += token;
          final idx = hold.indexOf('<tool_call>');
          if (idx >= 0) {
            if (idx > 0) {
              yield LocalAgentEvent(event: 'token', delta: hold.substring(0, idx));
            }
            hold = hold.substring(idx);
            inToolCall = true;
            continue;
          }
          final safeLength = _safeEmitLength(hold);
          if (safeLength > 0) {
            yield LocalAgentEvent(event: 'token', delta: hold.substring(0, safeLength));
            hold = hold.substring(safeLength);
          }
        }
        if (!inToolCall && hold.isNotEmpty) {
          yield LocalAgentEvent(event: 'token', delta: hold);
        }
      } on TimeoutException {
        yield const LocalAgentEvent(
          event: 'error',
          error: 'Offline task timed out after 180s.',
        );
        yield const LocalAgentEvent(event: 'done', status: 'timeout');
        return;
      } catch (e) {
        yield LocalAgentEvent(event: 'error', error: 'Local model failed: $e');
        yield const LocalAgentEvent(event: 'done', status: 'failed');
        return;
      }

      final parsed = parseLocalToolOutput(raw.toString());
      if (parsed.calls.isEmpty) {
        completed = true;
        yield const LocalAgentEvent(event: 'done', status: 'completed');
        break;
      }

      if (toolRuntime == null) {
        yield const LocalAgentEvent(
          event: 'error',
          error: 'Local tool runtime is unavailable; tool call was not executed.',
        );
        yield const LocalAgentEvent(event: 'done', status: 'failed');
        return;
      }

      messages.add({'role': 'assistant', 'content': raw.toString()});
      for (final call in parsed.calls) {
        final spec = toolRuntime!.specFor(call.name);
        yield LocalAgentEvent(
          event: 'tool_start',
          toolName: call.name,
          riskTier: spec?.riskTier ?? 2,
          args: call.arguments,
        );
        if (spec == null) {
          final denied = LocalToolResult(
            toolName: call.name,
            ok: false,
            status: 'denied',
            riskTier: 2,
            error: "Unknown tool '${call.name}' was denied.",
          );
          yield LocalAgentEvent(
            event: 'tool_result',
            toolName: call.name,
            ok: false,
            result: denied.toJson(),
          );
          messages.add({
            'role': 'tool',
            'tool_name': call.name,
            'content': jsonEncode({'error': denied.error}),
          });
          continue;
        }
        final result = await toolRuntime!.execute(
          call.name,
          call.arguments,
          requestApproval: requestApproval,
        );
        yield LocalAgentEvent(
          event: 'tool_result',
          toolName: call.name,
          ok: result.ok,
          result: result.toJson(),
        );
        messages.add({
          'role': 'tool',
          'tool_name': call.name,
          'content': jsonEncode(
            result.ok
                ? (result.output ?? {'ok': true})
                : {'error': result.error ?? result.status},
          ),
        });
      }
      if (step == maxSteps) {
        yield const LocalAgentEvent(
          event: 'error',
          error: 'Stopped after max_steps=10 tool iterations.',
        );
        yield const LocalAgentEvent(event: 'done', status: 'max_steps');
        return;
      }
    }
    if (!completed) {
      return;
    }
  }

  static int _safeEmitLength(String buffer) {
    const marker = '<tool_call>';
    final maxCheck = min(buffer.length, marker.length - 1);
    for (var length = maxCheck; length > 0; length--) {
      if (marker.startsWith(buffer.substring(buffer.length - length))) {
        return buffer.length - length;
      }
    }
    return buffer.length;
  }
}

class DelegationDecision {
  final bool delegated;
  final String providerId;
  final String reason;

  const DelegationDecision({
    required this.delegated,
    required this.providerId,
    required this.reason,
  });
}

/// Mirrors the Hub heuristic so an Android client can choose to delegate complex
/// work to desktop Ollama while online and retain local fallback when offline.
class LocalDelegationPolicy {
  static final RegExp _complexPattern = RegExp(
    r'\b(refactor|implement|debug|architect|codebase|multi[- ]step|analy[sz]e|compare|research|write (a )?(report|essay|plan)|and then|after that|step by step|first .+ then)\b',
    caseSensitive: false,
  );
  final bool enabled;

  const LocalDelegationPolicy({this.enabled = true});

  DelegationDecision decide({
    required String prompt,
    required bool hubAvailable,
  }) {
    if (!enabled || !hubAvailable) {
      return const DelegationDecision(
        delegated: false,
        providerId: 'android-local',
        reason: 'desktop delegation unavailable; offline local fallback',
      );
    }
    final complex = prompt.length > 700 || _complexPattern.hasMatch(prompt);
    if (complex) {
      return const DelegationDecision(
        delegated: true,
        providerId: 'ollama-local',
        reason: 'complex task delegated to desktop Ollama model',
      );
    }
    return const DelegationDecision(
      delegated: false,
      providerId: 'android-local',
      reason: 'fits local 1.7B model budget',
    );
  }
}
