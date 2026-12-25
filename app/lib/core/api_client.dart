import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

class SseEvent {
  final String event;
  final Map<String, dynamic> data;

  const SseEvent({required this.event, required this.data});
}

class LiteAgentApiClient {
  String baseUrl;
  String apiToken;
  final http.Client _client;

  LiteAgentApiClient({
    required this.baseUrl,
    required this.apiToken,
    http.Client? client,
  }) : _client = client ?? http.Client();

  String get _cleanBase => baseUrl.replaceAll(RegExp(r'/+$'), '');
  Map<String, String> get _authHeaders => {'Authorization': 'Bearer $apiToken'};

  Future<Map<String, dynamic>> getHealth() async {
    final resp = await _client
        .get(Uri.parse('$_cleanBase/api/v1/health'))
        .timeout(const Duration(seconds: 5));
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listSessions() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/sessions'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return (jsonDecode(resp.body) as List).cast<Map<String, dynamic>>();
  }

  Future<List<Map<String, dynamic>>> listMessages(String sessionId) async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/sessions/$sessionId/messages'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final decoded = jsonDecode(resp.body);
    if (decoded is Map<String, dynamic> && decoded['messages'] is List) {
      return (decoded['messages'] as List).cast<Map<String, dynamic>>();
    }
    return (decoded as List).cast<Map<String, dynamic>>();
  }

  Stream<SseEvent> streamChat({
    required String prompt,
    String? sessionId,
    String? modelOverride,
  }) async* {
    final req = http.Request('POST', Uri.parse('$_cleanBase/api/v1/chat/stream'));
    req.headers.addAll({..._authHeaders, 'Content-Type': 'application/json'});
    req.body = jsonEncode({
      'prompt': prompt,
      'session_id': sessionId,
      'model_override': modelOverride,
    });
    final streamed = await _client.send(req);
    if (streamed.statusCode != 200) {
      throw Exception('Chat stream failed (${streamed.statusCode})');
    }
    yield* _parseSse(streamed.stream);
  }

  Stream<SseEvent> subscribeSessionEvents(String sessionId) async* {
    final req = http.Request('GET', Uri.parse('$_cleanBase/api/v1/sessions/$sessionId/events'));
    req.headers.addAll(_authHeaders);
    final streamed = await _client.send(req);
    if (streamed.statusCode != 200) {
      throw Exception('Events stream failed (${streamed.statusCode})');
    }
    yield* _parseSse(streamed.stream);
  }

  Future<void> cancelTask(String taskRunId) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/tasks/$taskRunId/cancel'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<void> decideApproval({
    required String approvalId,
    required String decision,
    Map<String, dynamic>? modifiedArgs,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/approvals/$approvalId'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'decision': decision,
        if (modifiedArgs != null) 'modified_args': modifiedArgs,
      }),
    );
    _ensureOk(resp);
  }

  Future<List<Map<String, dynamic>>> listDocs() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/rag/docs'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return (jsonDecode(resp.body) as List).cast<Map<String, dynamic>>();
  }

  Future<void> ingestFileBytes({required String filename, required Uint8List bytes}) async {
    final req = http.MultipartRequest(
      'POST',
      Uri.parse('$_cleanBase/api/v1/rag/ingest?background=true'),
    );
    req.headers.addAll(_authHeaders);
    req.files.add(http.MultipartFile.fromBytes('file', bytes, filename: filename));
    final resp = await req.send();
    if (resp.statusCode >= 300) {
      throw Exception('Ingest failed (${resp.statusCode})');
    }
  }

  Future<void> deleteDoc(String docId) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/rag/docs/$docId'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<List<Map<String, dynamic>>> listTools() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/tools'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return (jsonDecode(resp.body) as List).cast<Map<String, dynamic>>();
  }

  Future<void> toggleTool({required String name, required bool enabled}) async {
    final resp = await _client.patch(
      Uri.parse('$_cleanBase/api/v1/tools'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'name': name, 'enabled': enabled}),
    );
    _ensureOk(resp);
  }

  Stream<SseEvent> _parseSse(Stream<List<int>> byteStream) async* {
    String currentEvent = 'message';
    await for (final line in byteStream.transform(utf8.decoder).transform(const LineSplitter())) {
      final trimmed = line.trimRight();
      if (trimmed.startsWith('event:')) {
        currentEvent = trimmed.substring(6).trim();
      } else if (trimmed.startsWith('data:')) {
        final raw = trimmed.substring(5).trim();
        if (raw.isEmpty) continue;
        yield SseEvent(event: currentEvent, data: jsonDecode(raw) as Map<String, dynamic>);
      }
    }
  }

  void _ensureOk(http.Response resp) {
    if (resp.statusCode < 200 || resp.statusCode >= 300) {
      throw Exception('HTTP ${resp.statusCode}: ${resp.body}');
    }
  }

  void dispose() => _client.close();
}
