import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;

class SseEvent {
  final String event;
  final Map<String, dynamic> data;

  const SseEvent({required this.event, required this.data});
}

class SessionHistoryPage {
  final List<Map<String, dynamic>> messages;
  final List<Map<String, dynamic>> toolTraces;

  const SessionHistoryPage({required this.messages, required this.toolTraces});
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
  Map<String, String> get _baseHeaders => _cleanBase.toLowerCase().contains('ngrok')
      ? const {'ngrok-skip-browser-warning': 'true'}
      : const {};
  Map<String, String> get _authHeaders => {
        'Authorization': 'Bearer $apiToken',
        ..._baseHeaders,
      };

  Future<Map<String, dynamic>> getHealth() async {
    final resp = await _client
        .get(
          Uri.parse('$_cleanBase/api/v1/health'),
          headers: _baseHeaders,
        )
        .timeout(const Duration(seconds: 3));
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> generatePersonalToken({String label = ''}) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/tokens/generate'),
      headers: {..._baseHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'label': label}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getTokenIdentity() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/tokens/me'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listSessions({int limit = 50, int offset = 0}) async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/sessions?limit=$limit&offset=$offset'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return (jsonDecode(resp.body) as List).cast<Map<String, dynamic>>();
  }

  Future<void> deleteSession(String sessionId) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/sessions/$sessionId'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<SessionHistoryPage> fetchSessionHistory(
    String sessionId, {
    int limit = 50,
    int offset = 0,
  }) async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/sessions/$sessionId/messages?limit=$limit&offset=$offset'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final decoded = jsonDecode(resp.body);
    if (decoded is Map<String, dynamic>) {
      final msgs = (decoded['messages'] as List? ?? const []).cast<Map<String, dynamic>>();
      final traces = (decoded['tool_traces'] as List? ?? const []).cast<Map<String, dynamic>>();
      return SessionHistoryPage(messages: msgs, toolTraces: traces);
    }
    return SessionHistoryPage(
      messages: (decoded as List).cast<Map<String, dynamic>>(),
      toolTraces: const [],
    );
  }

  Future<List<Map<String, dynamic>>> listMessages(
    String sessionId, {
    int limit = 50,
    int offset = 0,
  }) async {
    final page = await fetchSessionHistory(sessionId, limit: limit, offset: offset);
    return page.messages;
  }

  Stream<SseEvent> streamChat({
    required String prompt,
    String? sessionId,
    String? modelOverride,
    List<String> images = const [],
  }) async* {
    final req = http.Request('POST', Uri.parse('$_cleanBase/api/v1/chat/stream'));
    req.headers.addAll({..._authHeaders, 'Content-Type': 'application/json'});
    req.body = jsonEncode({
      'prompt': prompt,
      'session_id': sessionId,
      if (modelOverride != null && modelOverride.isNotEmpty) 'model_override': modelOverride,
      if (images.isNotEmpty) 'images': images,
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
    String? rememberMode,
    String? nonce,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/approvals/$approvalId'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'decision': decision,
        if (modifiedArgs != null) 'modified_args': modifiedArgs,
        if (rememberMode != null && rememberMode.isNotEmpty) 'remember_mode': rememberMode,
        if (nonce != null && nonce.isNotEmpty) 'nonce': nonce,
      }),
    );
    _ensureOk(resp);
  }

  // ==================== NOTIFICATIONS (persistent, per-user sync) ====================

  Future<Map<String, dynamic>> listNotifications({
    String filter = 'all',
    int limit = 50,
    int offset = 0,
  }) async {
    final params = <String, String>{
      'limit': '$limit',
      'offset': '$offset',
      if (filter.isNotEmpty && filter != 'all') 'filter': filter,
    };
    final uri = Uri.parse('$_cleanBase/api/v1/notifications').replace(
      queryParameters: params,
    );
    final resp = await _client.get(uri, headers: _authHeaders);
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<int> getUnreadNotificationCount() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/notifications/unread-count'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['unread_count'] as num?)?.toInt() ?? 0;
  }

  Future<Map<String, dynamic>> markNotificationRead(
    String notificationId, {
    bool isRead = true,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/notifications/${Uri.encodeComponent(notificationId)}/read'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'is_read': isRead}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> markAllNotificationsRead() async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/notifications/read-all'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> deleteNotification(String notificationId) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/notifications/${Uri.encodeComponent(notificationId)}'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> clearNotifications({bool onlyRead = false}) async {
    final uri = Uri.parse('$_cleanBase/api/v1/notifications').replace(
      queryParameters: onlyRead ? const {'only_read': 'true'} : null,
    );
    final resp = await _client.delete(uri, headers: _authHeaders);
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getNotificationPreferences() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/notifications/preferences'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateNotificationPreferences(
    Map<String, bool> updates,
  ) async {
    final resp = await _client.patch(
      Uri.parse('$_cleanBase/api/v1/notifications/preferences'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode(updates),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> retryNotificationDeliveries() async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/notifications/deliveries/retry'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> registerNotificationDevice({
    required String deviceKey,
    required String deviceName,
    required String platform,
    String pushProvider = '',
    String pushToken = '',
    String pushEndpoint = '',
    String pushAuth = '',
    String pushP256dh = '',
    bool enabled = true,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/notifications/devices'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'device_key': deviceKey,
        'device_name': deviceName,
        'platform': platform,
        if (pushProvider.isNotEmpty) 'push_provider': pushProvider,
        if (pushToken.isNotEmpty) 'push_token': pushToken,
        if (pushEndpoint.isNotEmpty) 'push_endpoint': pushEndpoint,
        if (pushAuth.isNotEmpty) 'push_auth': pushAuth,
        if (pushP256dh.isNotEmpty) 'push_p256dh': pushP256dh,
        'enabled': enabled,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listNotificationDevices() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/notifications/devices'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['devices'] as List? ?? const []).cast<Map<String, dynamic>>();
  }

  Future<void> deleteNotificationDevice(String deviceId) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/notifications/devices/${Uri.encodeComponent(deviceId)}'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  /// Per-user authenticated SSE stream for notifications and read-state sync.
  Stream<SseEvent> streamNotificationEvents() async* {
    final req = http.Request('GET', Uri.parse('$_cleanBase/api/v1/notifications/events'));
    req.headers.addAll({
      ..._authHeaders,
      'Accept': 'text/event-stream',
      'Cache-Control': 'no-cache',
    });
    final streamed = await _client.send(req);
    if (streamed.statusCode == 401) {
      throw Exception('401 Unauthorized: notification stream requires a valid token');
    }
    if (streamed.statusCode != 200) {
      throw Exception('Notification stream failed (${streamed.statusCode})');
    }
    yield* _parseSse(streamed.stream);
  }

  Future<Map<String, dynamic>> getPermissions() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/permissions'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> setToolPermission({
    required String toolName,
    required String? mode,
  }) async {
    final resp = await _client.put(
      Uri.parse('$_cleanBase/api/v1/permissions/tools/${Uri.encodeComponent(toolName)}'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'mode': mode}),
    );
    _ensureOk(resp);
  }

  Future<void> setCategoryPermission({
    required String category,
    required String mode,
  }) async {
    final resp = await _client.put(
      Uri.parse('$_cleanBase/api/v1/permissions/categories/${Uri.encodeComponent(category)}'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'mode': mode}),
    );
    _ensureOk(resp);
  }

  Future<void> bulkPermissions(String action) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/permissions/bulk'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'action': action}),
    );
    _ensureOk(resp);
  }

  Future<void> setDisableAllTools(bool disabled) async {
    final resp = await _client.put(
      Uri.parse('$_cleanBase/api/v1/permissions/disable-all'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'disabled': disabled}),
    );
    _ensureOk(resp);
  }

  Future<List<Map<String, dynamic>>> getPermissionAudit({int limit = 30}) async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/permissions/audit?limit=$limit'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['items'] as List? ?? const []).cast<Map<String, dynamic>>();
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
    final resp = await _client.send(req);
    await resp.stream.drain<void>();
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

  Future<List<Map<String, dynamic>>> listMemories({String? category, bool? pinned}) async {
    final params = <String, String>{};
    if (category != null && category.isNotEmpty) params['category'] = category;
    if (pinned != null) params['pinned'] = pinned.toString();
    final uri = Uri.parse('$_cleanBase/api/v1/memory').replace(
      queryParameters: params.isEmpty ? null : params,
    );
    final resp = await _client.get(uri, headers: _authHeaders);
    _ensureOk(resp);
    return (jsonDecode(resp.body) as List).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> createMemory({
    required String category,
    required String content,
    bool pinned = false,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/memory'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'category': category, 'content': content, 'pinned': pinned}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateMemory(
    int id, {
    String? category,
    String? content,
    bool? pinned,
  }) async {
    final resp = await _client.patch(
      Uri.parse('$_cleanBase/api/v1/memory/$id'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        if (category != null) 'category': category,
        if (content != null) 'content': content,
        if (pinned != null) 'pinned': pinned,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteMemory(int id) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/memory/$id'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<List<Map<String, dynamic>>> listJobs() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/jobs'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return (jsonDecode(resp.body) as List).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> createJob({
    required String name,
    required String cronExpr,
    required String prompt,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/jobs'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'name': name, 'cron_expr': cronExpr, 'prompt': prompt}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateJob(String id, {bool? enabled}) async {
    final resp = await _client.patch(
      Uri.parse('$_cleanBase/api/v1/jobs/$id'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({if (enabled != null) 'enabled': enabled}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteJob(String id) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/jobs/$id'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<Map<String, dynamic>> runJobNow(String id) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/jobs/$id/run'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getMetrics() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/metrics'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getControlStatus() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/control/status'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> emergencyStop() async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/tasks/emergency-stop'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> resetEmergencyStop() async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/tasks/emergency-stop/reset'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listAuditLog({int limit = 50}) async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/audit?limit=$limit'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['items'] as List).cast<Map<String, dynamic>>();
  }

  Future<List<Map<String, dynamic>>> listDevices() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/devices'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['devices'] as List).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> registerDevice({
    String? deviceId,
    required String name,
    required String platform,
    List<String> capabilities = const [],
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/devices/register'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        if (deviceId != null) 'device_id': deviceId,
        'name': name,
        'platform': platform,
        'capabilities': capabilities,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> enqueueDeviceCommand({
    required String deviceId,
    required String action,
    Map<String, dynamic> args = const {},
    int riskTier = 1,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/devices/$deviceId/commands'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'action': action, 'args': args, 'risk_tier': riskTier}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateDeviceCommand({
    required String commandId,
    required String status,
    Map<String, dynamic>? result,
    String? error,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/devices/commands/$commandId'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'status': status,
        if (result != null) 'result': result,
        if (error != null) 'error': error,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  /// Resolve a relative profile avatar path against the active Hub base URL.
  String resolvePublicUrl(String pathOrUrl) {
    final trimmed = pathOrUrl.trim();
    if (trimmed.isEmpty) return '';
    if (trimmed.startsWith('http://') || trimmed.startsWith('https://')) return trimmed;
    if (trimmed.startsWith('/')) return '$_cleanBase$trimmed';
    return '$_cleanBase/$trimmed';
  }

  /// Headers for public image/SSE fetches (includes ngrok bypass when applicable).
  Map<String, String> get publicHeaders => {
        if (_cleanBase.contains('ngrok')) 'ngrok-skip-browser-warning': 'true',
      };

  /// Fetch public Developer Profile / My Identity (only configured fields).
  Future<Map<String, dynamic>> fetchDeveloperProfile({String? etag}) async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/profile'),
      headers: {
        ...publicHeaders,
        if (etag != null && etag.isNotEmpty) 'If-None-Match': '"$etag"',
      },
    );
    if (resp.statusCode == 304) return const {'_not_modified': true};
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  /// Subscribe to live Developer Profile SSE updates across mobile & desktop.
  Stream<SseEvent> streamProfileEvents() async* {
    final req = http.Request('GET', Uri.parse('$_cleanBase/api/v1/profile/events'));
    req.headers.addAll({...publicHeaders, 'Accept': 'text/event-stream'});
    final streamed = await _client.send(req);
    if (streamed.statusCode < 200 || streamed.statusCode >= 300) {
      throw Exception('HTTP ${streamed.statusCode} on /api/v1/profile/events');
    }
    yield* _parseSse(streamed.stream);
  }

  // -------------------------------------------------------------------------
  // Cross-device sync, providers, tasks/reminders/preferences, central tools
  // -------------------------------------------------------------------------

  Future<Map<String, dynamic>> getSyncInfo() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/sync/info'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> pullSync({
    String? since,
    String? deviceId,
    List<String>? entityTypes,
    bool includeChunks = true,
    int limit = 500,
  }) async {
    final params = <String, String>{
      'include_chunks': includeChunks.toString(),
      'limit': '$limit',
      if (since != null && since.isNotEmpty) 'since': since,
      if (deviceId != null && deviceId.isNotEmpty) 'device_id': deviceId,
      if (entityTypes != null && entityTypes.isNotEmpty) 'entity_types': entityTypes.join(','),
    };
    final uri = Uri.parse('$_cleanBase/api/v1/sync/pull').replace(queryParameters: params);
    final resp = await _client.get(uri, headers: _authHeaders);
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> pushSync({
    required String deviceId,
    required List<Map<String, dynamic>> changes,
    String? idempotencyKey,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/sync/push'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'device_id': deviceId,
        'idempotency_key': idempotencyKey,
        'changes': changes,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> getProviders() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/providers'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> listModels() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/models'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> decideDelegation({
    required String prompt,
    String activeProviderId = 'android-local',
    bool hubAvailable = true,
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/providers/delegate'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'prompt': prompt,
        'active_provider_id': activeProviderId,
        'hub_available': hubAvailable,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listTasks({
    String? status,
    bool includeCompleted = true,
    int limit = 200,
  }) async {
    final params = <String, String>{
      'include_completed': includeCompleted.toString(),
      'limit': '$limit',
      if (status != null && status.isNotEmpty) 'status': status,
    };
    final uri = Uri.parse('$_cleanBase/api/v1/tasks').replace(queryParameters: params);
    final resp = await _client.get(uri, headers: _authHeaders);
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['tasks'] as List? ?? const []).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> createTask({
    required String title,
    String details = '',
    int priority = 2,
    String? dueAt,
    String? sessionId,
    String deviceId = 'server',
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/tasks'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'title': title,
        'details': details,
        'priority': priority,
        'due_at': dueAt,
        'session_id': sessionId,
        'device_id': deviceId,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateTask(
    String taskId, {
    String? title,
    String? details,
    String? status,
    int? priority,
    String? dueAt,
    String? deviceId,
  }) async {
    final resp = await _client.patch(
      Uri.parse('$_cleanBase/api/v1/tasks/$taskId'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        if (title != null) 'title': title,
        if (details != null) 'details': details,
        if (status != null) 'status': status,
        if (priority != null) 'priority': priority,
        if (dueAt != null) 'due_at': dueAt,
        if (deviceId != null) 'device_id': deviceId,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteTask(String taskId) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/tasks/$taskId'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<List<Map<String, dynamic>>> listReminders({
    String? status,
    int limit = 200,
  }) async {
    final params = <String, String>{
      'limit': '$limit',
      if (status != null && status.isNotEmpty) 'status': status,
    };
    final uri = Uri.parse('$_cleanBase/api/v1/reminders').replace(queryParameters: params);
    final resp = await _client.get(uri, headers: _authHeaders);
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['reminders'] as List? ?? const []).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> createReminder({
    required String text,
    required String remindAt,
    String? taskId,
    String deviceId = 'server',
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/reminders'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'text': text,
        'remind_at': remindAt,
        'task_id': taskId,
        'device_id': deviceId,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> updateReminder(
    String reminderId, {
    String? text,
    String? remindAt,
    String? status,
  }) async {
    final resp = await _client.patch(
      Uri.parse('$_cleanBase/api/v1/reminders/$reminderId'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        if (text != null) 'text': text,
        if (remindAt != null) 'remind_at': remindAt,
        if (status != null) 'status': status,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deleteReminder(String reminderId) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/reminders/$reminderId'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<Map<String, dynamic>> listPreferences() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/preferences'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> setPreference(
    String key,
    dynamic value, {
    String deviceId = 'server',
  }) async {
    final resp = await _client.put(
      Uri.parse('$_cleanBase/api/v1/preferences/${Uri.encodeComponent(key)}'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({'value': value, 'device_id': deviceId}),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<void> deletePreference(String key) async {
    final resp = await _client.delete(
      Uri.parse('$_cleanBase/api/v1/preferences/${Uri.encodeComponent(key)}'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
  }

  Future<Map<String, dynamic>> getToolRegistry() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/tools/registry'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<Map<String, dynamic>> executeTool({
    required String toolName,
    Map<String, dynamic> args = const {},
    String? sessionId,
    String? taskRunId,
    String? idempotencyKey,
    String deviceId = 'server',
  }) async {
    final resp = await _client.post(
      Uri.parse('$_cleanBase/api/v1/tools/execute'),
      headers: {..._authHeaders, 'Content-Type': 'application/json'},
      body: jsonEncode({
        'tool_name': toolName,
        'args': args,
        'session_id': sessionId,
        'task_run_id': taskRunId,
        'idempotency_key': idempotencyKey,
        'device_id': deviceId,
      }),
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Future<List<Map<String, dynamic>>> listToolExecutions({
    String? sessionId,
    int limit = 100,
  }) async {
    final params = <String, String>{
      'limit': '$limit',
      if (sessionId != null && sessionId.isNotEmpty) 'session_id': sessionId,
    };
    final uri =
        Uri.parse('$_cleanBase/api/v1/tool-executions').replace(queryParameters: params);
    final resp = await _client.get(uri, headers: _authHeaders);
    _ensureOk(resp);
    final body = jsonDecode(resp.body) as Map<String, dynamic>;
    return (body['executions'] as List? ?? const []).cast<Map<String, dynamic>>();
  }

  Future<Map<String, dynamic>> getRagContract() async {
    final resp = await _client.get(
      Uri.parse('$_cleanBase/api/v1/rag/contract'),
      headers: _authHeaders,
    );
    _ensureOk(resp);
    return jsonDecode(resp.body) as Map<String, dynamic>;
  }

  Stream<SseEvent> _parseSse(Stream<List<int>> byteStream) async* {
    String currentEvent = 'message';
    await for (final line in byteStream.transform(utf8.decoder).transform(const LineSplitter())) {
      final trimmed = line.trimRight();
      if (trimmed.isEmpty) {
        currentEvent = 'message';
        continue;
      }
      if (trimmed.startsWith(':')) {
        continue;
      }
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
