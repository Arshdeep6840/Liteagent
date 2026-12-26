import 'dart:async';

import 'package:flutter/foundation.dart';

import '../../core/api_client.dart';

enum HubMode { online, offlineChat, syncing }

/// Pings /api/v1/health with a 3-second timeout and switches between online & offline modes.
class HubConnectivityWatcher extends ChangeNotifier {
  final LiteAgentApiClient apiClient;
  final Future<void> Function()? onReconnect;
  final Duration pollInterval;

  HubMode _mode = HubMode.online;
  Timer? _timer;

  HubConnectivityWatcher({
    required this.apiClient,
    this.onReconnect,
    this.pollInterval = const Duration(seconds: 15),
  });

  HubMode get mode => _mode;
  bool get isOnline => _mode == HubMode.online || _mode == HubMode.syncing;

  void start() {
    checkNow();
    _timer?.cancel();
    _timer = Timer.periodic(pollInterval, (_) => checkNow());
  }

  /// Pause periodic polling (e.g., when app moves to background to save battery).
  void pause() {
    _timer?.cancel();
    _timer = null;
  }

  Future<bool> checkNow() async {
    final wasOffline = _mode == HubMode.offlineChat;
    try {
      await apiClient.getHealth().timeout(const Duration(seconds: 3));
      if (wasOffline && onReconnect != null) {
        _mode = HubMode.syncing;
        notifyListeners();
        await onReconnect!();
      }
      _mode = HubMode.online;
      notifyListeners();
      return true;
    } catch (_) {
      _mode = HubMode.offlineChat;
      notifyListeners();
      return false;
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }
}
