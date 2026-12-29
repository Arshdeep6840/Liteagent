import 'dart:async';
import 'dart:io';
import 'dart:math';

import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';
import 'local_notification_service.dart';
import 'notification_models.dart';

/// Persistent, per-user notification controller:
/// - REST load/refresh for authoritative history + unread count
/// - Authenticated per-user SSE stream with exponential-backoff reconnect/resync
/// - Optimistic read/delete/preferences with server sync across devices
/// - Deduplicated native alerts and approval decisions with single-use nonces
class NotificationController extends ChangeNotifier {
  final LiteAgentApiClient apiClient;
  final LocalNotificationService? presenter;

  NotificationController({required this.apiClient, this.presenter});

  static const List<String> filters = ['all', 'unread', 'chat', 'approvals'];

  List<NotificationItem> _items = [];
  int _unreadCount = 0;
  NotificationPreferences _prefs = const NotificationPreferences();
  String _filter = 'all';
  bool _loading = false;
  bool _connected = false;
  bool _disposed = false;
  bool _started = false;
  bool _needsResync = false;
  String? _error;
  String _lastToken = '';
  String? _deviceRegisteredFor;

  StreamSubscription<SseEvent>? _sub;
  Timer? _reconnectTimer;
  int _reconnectAttempt = 0;

  final Set<String> _seenIds = {};
  final Set<String> _alertedIds = {};
  final Set<String> _resolvingApprovals = {};

  final Random _random = Random.secure();
  final String _deviceKey =
      'flutter-${Platform.operatingSystem}-${DateTime.now().microsecondsSinceEpoch}';

  // ------------------------------------------------------------------ getters

  String get filter => _filter;
  int get unreadCount => _unreadCount;
  NotificationPreferences get prefs => _prefs;
  bool get loading => _loading;
  bool get connected => _connected;
  String? get error => _error;
  bool get hasToken => apiClient.apiToken.trim().isNotEmpty;

  List<NotificationItem> get items =>
      _items.where(_matchesFilter).toList(growable: false);

  bool isResolvingApproval(String? approvalId) =>
      approvalId != null && _resolvingApprovals.contains(approvalId);

  // --------------------------------------------------------------- lifecycle

  Future<void> start() async {
    if (_disposed || _started) return;
    _started = true;
    await syncToken();
  }

  /// Detect token changes (e.g., Settings save/generate) and reset isolated state.
  Future<void> syncToken() async {
    if (_disposed) return;
    final token = apiClient.apiToken.trim();
    if (token == _lastToken) return;
    _teardownStream();
    _lastToken = token;
    _items = [];
    _unreadCount = 0;
    _seenIds.clear();
    _alertedIds.clear();
    _resolvingApprovals.clear();
    _prefs = const NotificationPreferences();
    _error = null;
    _connected = false;
    _needsResync = false;
    _deviceRegisteredFor = null;
    _notify();
    if (token.isEmpty) return;
    await refresh();
    if (!_disposed && token == apiClient.apiToken.trim() && _sub == null) {
      _connect();
    }
  }

  /// Called on connectivity restore / app resume: catch up missed history, reconnect.
  Future<void> reconnectNow() async {
    if (_disposed) return;
    final token = apiClient.apiToken.trim();
    if (token != _lastToken) {
      await syncToken();
      return;
    }
    if (token.isEmpty) return;
    if (_sub == null) {
      _cancelReconnectTimer();
      await refresh();
      if (!_disposed && token == apiClient.apiToken.trim() && _sub == null) {
        _connect();
      }
    } else {
      unawaited(refresh());
    }
  }

  Future<void> refresh() async {
    if (_disposed) return;
    final token = apiClient.apiToken.trim();
    if (token.isEmpty) {
      _items = [];
      _unreadCount = 0;
      _notify();
      return;
    }
    if (token != _lastToken) {
      await syncToken();
      return;
    }
    _loading = true;
    _notify();
    try {
      final results = await Future.wait<Map<String, dynamic>>([
        apiClient.listNotifications(filter: _filter, limit: 100),
        apiClient.getNotificationPreferences(),
      ]);
      if (_disposed || token != apiClient.apiToken.trim() || token != _lastToken) {
        return;
      }
      final page = results[0];
      _items = _parseItems(page['items']);
      for (final item in _items) {
        _seenIds.add(item.id);
      }
      _unreadCount = (page['unread_count'] as num?)?.toInt() ?? 0;
      _prefs = NotificationPreferences.fromJson(results[1]);
      _error = null;
      _registerDeviceOnce(token);
    } catch (e) {
      if (!_disposed) _error = _friendlyError(e);
    } finally {
      if (!_disposed) {
        _loading = false;
        _notify();
      }
    }
  }

  Future<void> refreshUnreadCount() async {
    if (_disposed || !hasToken) return;
    try {
      final count = await apiClient.getUnreadNotificationCount();
      if (_disposed) return;
      _unreadCount = count;
      _notify();
    } catch (_) {}
  }

  Future<void> setFilter(String next) async {
    if (_disposed || !filters.contains(next) || next == _filter) return;
    _filter = next;
    _notify();
    await refresh();
  }

  // ------------------------------------------------------------------- stream

  void _connect() {
    if (_disposed || _lastToken.isEmpty || _sub != null) return;
    _cancelReconnectTimer();
    try {
      _sub = apiClient.streamNotificationEvents().listen(
        _onEvent,
        onError: (Object err) => _handleStreamDrop(err.toString()),
        onDone: () => _handleStreamDrop(null),
        cancelOnError: false,
      );
    } catch (e) {
      _handleStreamDrop(e.toString());
    }
  }

  void _handleStreamDrop(String? error) {
    _sub?.cancel();
    _sub = null;
    if (_disposed) return;
    _connected = false;
    _needsResync = true;
    if (error != null && error.contains('401')) {
      _error = 'Token rejected (401)';
      _notify();
      return;
    }
    _notify();
    if (_reconnectTimer != null || _lastToken.isEmpty) return;
    final delaySeconds = min(1 << min(_reconnectAttempt, 4), 15);
    _reconnectAttempt++;
    _reconnectTimer = Timer(Duration(seconds: delaySeconds), () async {
      _reconnectTimer = null;
      if (_disposed || _lastToken.isEmpty) return;
      final token = apiClient.apiToken.trim();
      if (token != _lastToken) {
        await syncToken();
        return;
      }
      if (_needsResync) {
        await refresh();
        _needsResync = false;
      }
      if (!_disposed && _lastToken.isNotEmpty) _connect();
    });
  }

  void _cancelReconnectTimer() {
    _reconnectTimer?.cancel();
    _reconnectTimer = null;
  }

  void _teardownStream() {
    _cancelReconnectTimer();
    _sub?.cancel();
    _sub = null;
  }

  void _onEvent(SseEvent ev) {
    if (_disposed) return;
    final data = ev.data;
    switch (ev.event) {
      case 'connected':
        _connected = true;
        _reconnectAttempt = 0;
        _error = null;
        if (data['unread_count'] is num) {
          _unreadCount = (data['unread_count'] as num).toInt();
        }
        _notify();
        break;
      case 'notification':
        _mergeNotification(data, live: true);
        break;
      case 'notification_preferences':
        _prefs = NotificationPreferences.fromJson(data);
        _notify();
        break;
      case 'notification_updated':
        _applyUpdatedNotification(data);
        break;
      case 'notifications_read_all':
        _items = _items.map((i) => i.markRead(true)).toList(growable: true);
        _unreadCount = (data['unread_count'] as num?)?.toInt() ?? 0;
        _notify();
        break;
      case 'notifications_cleared':
        _items = [];
        _unreadCount = (data['unread_count'] as num?)?.toInt() ?? 0;
        _notify();
        break;
      case 'notification_deleted':
        final id = '${data['notification_id'] ?? ''}';
        _items.removeWhere((i) => i.id == id);
        if (data['unread_count'] is num) {
          _unreadCount = (data['unread_count'] as num).toInt();
        }
        _notify();
        break;
    }
  }

  void _mergeNotification(Map<String, dynamic> json, {bool live = false}) {
    final item = NotificationItem.fromJson(json);
    if (item.id.isEmpty) return;
    final idx = _items.indexWhere((i) => i.id == item.id);
    if (idx >= 0) {
      final old = _items[idx];
      if (old.isRead != item.isRead) {
        _unreadCount = max(0, _unreadCount + (item.isRead ? -1 : 1));
      }
      _items[idx] = item;
      _notify();
      return;
    }
    if (_seenIds.contains(item.id)) return;
    _seenIds.add(item.id);
    if (!item.isRead) _unreadCount++;
    if (_matchesFilter(item)) {
      _items.insert(0, item);
      _items.sort(_byCreatedDesc);
      if (_items.length > 200) _items.removeRange(200, _items.length);
    }
    _notify();
    if (live && !item.isRead && !_alertedIds.contains(item.id)) {
      _alertedIds.add(item.id);
      _alertFor(item);
    }
  }

  void _applyUpdatedNotification(Map<String, dynamic> data) {
    final id = '${data['id'] ?? ''}';
    final idx = _items.indexWhere((i) => i.id == id);
    if (idx >= 0) {
      final old = _items[idx];
      final updated = NotificationItem.fromJson({...oldToJson(old), ...data});
      _items[idx] = updated;
      if (data['unread_count'] is num) {
        _unreadCount = (data['unread_count'] as num).toInt();
      } else if (old.isRead != updated.isRead) {
        _unreadCount = max(0, _unreadCount + (updated.isRead ? -1 : 1));
      }
    } else if (id.isNotEmpty) {
      _seenIds.add(id);
      if (data['unread_count'] is num) {
        _unreadCount = (data['unread_count'] as num).toInt();
      }
    }
    _notify();
  }

  void _alertFor(NotificationItem item) {
    if (_prefs.soundEnabled && !(Platform.isAndroid || Platform.isIOS)) {
      unawaited(presenter?.playChime());
    }
    unawaited(
      presenter?.showNotification(
        item,
        soundEnabled: _prefs.soundEnabled,
        desktopEnabled: _prefs.desktopPush,
        mobileEnabled: _prefs.mobilePush,
      ),
    );
  }

  // ------------------------------------------------------------ mutations/UI

  Future<String?> markRead(NotificationItem item, {bool isRead = true}) async {
    if (_disposed) return null;
    final idx = _items.indexWhere((i) => i.id == item.id);
    if (idx < 0) return null;
    final old = _items[idx];
    if (old.isRead == isRead) return null;
    _items[idx] = old.markRead(isRead);
    _unreadCount = max(0, _unreadCount + (isRead ? -1 : 1));
    _notify();
    try {
      await apiClient.markNotificationRead(item.id, isRead: isRead);
      return null;
    } catch (e) {
      if (_disposed) return null;
      if (e.toString().contains('404')) {
        _items.removeWhere((i) => i.id == item.id);
        _notify();
        return null;
      }
      final restoreIdx = _items.indexWhere((i) => i.id == item.id);
      if (restoreIdx >= 0) {
        _items[restoreIdx] = old;
        _unreadCount = max(0, _unreadCount + (isRead ? 1 : -1));
      }
      _notify();
      return _friendlyError(e);
    }
  }

  Future<String?> markAllRead() async {
    if (_disposed || !hasToken) return null;
    try {
      final res = await apiClient.markAllNotificationsRead();
      _items = _items.map((i) => i.markRead(true)).toList(growable: true);
      _unreadCount = (res['unread_count'] as num?)?.toInt() ?? 0;
      _notify();
      return null;
    } catch (e) {
      return _friendlyError(e);
    }
  }

  Future<String?> deleteNotification(NotificationItem item) async {
    if (_disposed || !hasToken) return null;
    final idx = _items.indexWhere((i) => i.id == item.id);
    final removed = idx >= 0 ? _items.removeAt(idx) : item;
    final oldUnread = _unreadCount;
    if (!removed.isRead) _unreadCount = max(0, _unreadCount - 1);
    _notify();
    try {
      final res = await apiClient.deleteNotification(item.id);
      _unreadCount = (res['unread_count'] as num?)?.toInt() ?? _unreadCount;
      _notify();
      return null;
    } catch (e) {
      if (e.toString().contains('404')) return null;
      if (idx >= 0) {
        _items.insert(min(idx, _items.length), removed);
      }
      _unreadCount = oldUnread;
      _notify();
      return _friendlyError(e);
    }
  }

  Future<String?> clearAll() async {
    if (_disposed || !hasToken) return null;
    try {
      final res = await apiClient.clearNotifications();
      _items = [];
      _unreadCount = (res['unread_count'] as num?)?.toInt() ?? 0;
      _notify();
      return null;
    } catch (e) {
      return _friendlyError(e);
    }
  }

  Future<String?> togglePreference(String key, bool value) async {
    if (_disposed || !hasToken) return null;
    final previous = _prefs;
    _prefs = _prefs.withValue(key, value);
    _notify();
    try {
      final saved = await apiClient.updateNotificationPreferences({key: value});
      if (_disposed) return null;
      _prefs = NotificationPreferences.fromJson(saved);
      _notify();
      return null;
    } catch (e) {
      if (_disposed) return null;
      _prefs = previous;
      _notify();
      return _friendlyError(e);
    }
  }

  Future<String?> retryDeliveries() async {
    if (_disposed || !hasToken) return null;
    try {
      final res = await apiClient.retryNotificationDeliveries();
      final processed = (res['processed'] as num?)?.toInt() ?? 0;
      final sent = (res['sent'] as num?)?.toInt() ?? 0;
      final failed = (res['failed'] as num?)?.toInt() ?? 0;
      return 'Retried $processed delivery(ies): $sent sent, $failed failed';
    } catch (e) {
      return _friendlyError(e);
    }
  }

  /// Returns null on success or a user-facing error message.
  Future<String?> decideApproval(
    NotificationItem item,
    String decision,
  ) async {
    final approvalId = item.approvalId;
    if (_disposed || approvalId == null || !hasToken) {
      return 'Approval request is no longer valid.';
    }
    if (_resolvingApprovals.contains(approvalId)) return null;
    _resolvingApprovals.add(approvalId);
    _notify();
    try {
      await apiClient.decideApproval(
        approvalId: approvalId,
        decision: decision,
        nonce: _newNonce(),
      );
      if (!_disposed) {
        final idx = _items.indexWhere((i) => i.id == item.id);
        if (idx >= 0) {
          final old = _items[idx];
          final resolved = old.resolveApproval(decision);
          _items[idx] = resolved;
          if (!old.isRead) _unreadCount = max(0, _unreadCount - 1);
          _notify();
        }
        unawaited(
          apiClient.markNotificationRead(item.id, isRead: true).catchError(
                (_) => <String, dynamic>{},
              ),
        );
      }
      return null;
    } catch (e) {
      final msg = e.toString();
      if (!_disposed && (msg.contains('404') || msg.contains('409'))) {
        final idx = _items.indexWhere((i) => i.id == item.id);
        if (idx >= 0) {
          final old = _items[idx];
          final meta = <String, dynamic>{
            ...old.metadata,
            'actions': <String>[],
          };
          _items[idx] = old.copyWith(
            metadata: meta,
            actions: const [],
            status: msg.contains('409') ? 'resolved' : old.status,
          );
          _notify();
        }
        return msg.contains('409')
            ? 'Approval was already resolved or expired.'
            : 'Approval request not found.';
      }
      return _friendlyError(e);
    } finally {
      _resolvingApprovals.remove(approvalId);
      if (!_disposed) _notify();
    }
  }

  // ---------------------------------------------------------------- internals

  List<NotificationItem> _parseItems(Object? raw) {
    if (raw is! List) return [];
    return raw
        .whereType<Map>()
        .map((m) => NotificationItem.fromJson(
              m.map((k, v) => MapEntry('$k', v)),
            ))
        .where((n) => n.id.isNotEmpty)
        .toList(growable: true)
      ..sort(_byCreatedDesc);
  }

  bool _matchesFilter(NotificationItem item) {
    switch (_filter) {
      case 'unread':
        return !item.isRead;
      case 'chat':
        return item.category == 'chat';
      case 'approvals':
        return item.category == 'approval';
      default:
        return true;
    }
  }

  static int _byCreatedDesc(NotificationItem a, NotificationItem b) {
    final ad = DateTime.tryParse(a.createdAt)?.millisecondsSinceEpoch ?? 0;
    final bd = DateTime.tryParse(b.createdAt)?.millisecondsSinceEpoch ?? 0;
    return bd.compareTo(ad);
  }

  Map<String, dynamic> oldToJson(NotificationItem item) => {
        'id': item.id,
        'user_id': item.userId,
        'title': item.title,
        'message': item.message,
        'notification_type': item.notificationType,
        'category': item.category,
        'related_chat_id': item.relatedChatId,
        'related_task_id': item.relatedTaskId,
        'status': item.status,
        'is_read': item.isRead,
        'created_at': item.createdAt,
        'read_at': item.readAt,
        'metadata': item.metadata,
        'actions': item.actions,
      };

  void _registerDeviceOnce(String token) {
    if (_deviceRegisteredFor == token) return;
    _deviceRegisteredFor = token;
    final platform = _platformName();
    String host = 'device';
    try {
      host = Platform.localHostname;
    } catch (_) {}
    unawaited(
      apiClient
          .registerNotificationDevice(
            deviceKey: _deviceKey,
            deviceName: 'Flutter $platform ($host)'.substring(
              0,
              min('Flutter $platform ($host)'.length, 120),
            ),
            platform: platform,
            pushProvider: platform == 'android' || platform == 'ios' ? 'fcm' : '',
          )
          .catchError((_) => <String, dynamic>{}),
    );
  }

  static String _platformName() {
    if (Platform.isAndroid) return 'android';
    if (Platform.isIOS) return 'ios';
    if (Platform.isWindows) return 'windows';
    if (Platform.isMacOS) return 'macos';
    if (Platform.isLinux) return 'linux';
    return 'web';
  }

  String _newNonce() {
    final rand = _random.nextInt(1 << 32).toRadixString(16);
    return 'app-${DateTime.now().microsecondsSinceEpoch}-$rand';
  }

  String _friendlyError(Object e) {
    final msg = e.toString().replaceFirst('Exception: ', '');
    if (msg.contains('401')) return 'Token rejected (401)';
    if (msg.length > 220) return '${msg.substring(0, 220)}...';
    return msg;
  }

  void _notify() {
    if (!_disposed) notifyListeners();
  }

  @override
  void dispose() {
    _disposed = true;
    _teardownStream();
    super.dispose();
  }
}
