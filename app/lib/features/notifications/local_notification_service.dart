import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

import 'notification_models.dart';

/// Native OS notification + sound delivery for Android, iOS, macOS, Linux, and
/// Windows. All failures are swallowed so notification delivery can never break
/// chat/task execution or callers.
class LocalNotificationService {
  static const String channelId = 'liteagent_notifications';
  static const String channelName = 'LiteAgent Notifications';
  static const String channelDescription =
      'Chat completion, task, and approval notifications from LiteAgent Hub';

  final FlutterLocalNotificationsPlugin _plugin;
  bool _initialized = false;

  LocalNotificationService({FlutterLocalNotificationsPlugin? plugin})
      : _plugin = plugin ?? FlutterLocalNotificationsPlugin();

  Future<void> init({void Function(String? payload)? onTap}) async {
    if (_initialized) return;
    try {
      const settings = InitializationSettings(
        android: AndroidInitializationSettings('@mipmap/ic_launcher'),
        iOS: DarwinInitializationSettings(
          requestAlertPermission: false,
          requestBadgePermission: false,
          requestSoundPermission: false,
        ),
        macOS: DarwinInitializationSettings(
          requestAlertPermission: false,
          requestBadgePermission: false,
          requestSoundPermission: false,
        ),
        linux: LinuxInitializationSettings(defaultActionName: 'Open LiteAgent'),
      );
      await _plugin.initialize(
        settings,
        onDidReceiveNotificationResponse: (resp) => onTap?.call(resp.payload),
      );
      _initialized = true;
    } catch (_) {
      // Headless tests / unsupported platforms fall back to best-effort delivery.
      _initialized = false;
    }
  }

  NotificationDetails _details({required bool sound}) {
    final android = AndroidNotificationDetails(
      channelId,
      channelName,
      channelDescription: channelDescription,
      importance: Importance.high,
      priority: Priority.high,
      playSound: sound,
      enableVibration: true,
      styleInformation: const BigTextStyleInformation(''),
    );
    return NotificationDetails(
      android: android,
      iOS: DarwinNotificationDetails(
        presentAlert: true,
        presentBadge: true,
        presentSound: sound,
      ),
      macOS: DarwinNotificationDetails(
        presentAlert: true,
        presentBadge: true,
        presentSound: sound,
      ),
      linux: const LinuxNotificationDetails(),
    );
  }

  Future<void> showNotification(
    NotificationItem item, {
    required bool soundEnabled,
    required bool desktopEnabled,
    required bool mobileEnabled,
  }) async {
    final isMobile = Platform.isAndroid || Platform.isIOS;
    if (isMobile && !mobileEnabled) return;
    if (!isMobile && !desktopEnabled) return;
    await show(
      id: item.id,
      title: item.title.isEmpty ? 'LiteAgent' : item.title,
      body: item.message,
      payload: 'notification:${item.id}',
      sound: soundEnabled,
      actions: item.isPendingApproval ? const ['approve', 'reject'] : const [],
    );
  }

  Future<void> showApprovalAlert({
    required String approvalId,
    required String toolName,
    required int riskTier,
  }) async {
    await show(
      id: 'approval-$approvalId',
      title: 'Approval Required (Tier $riskTier)',
      body: 'Tap to review $toolName',
      payload: 'approval:$approvalId',
      sound: true,
      actions: const ['approve', 'reject'],
    );
  }

  Future<void> show({
    required String id,
    required String title,
    required String body,
    String? payload,
    bool sound = true,
    List<String> actions = const [],
  }) async {
    try {
      if (Platform.isWindows) {
        await _showWindowsToast(title, body);
        return;
      }
      if (!_initialized) {
        if (Platform.isLinux) {
          await Process.run('notify-send', [title, body]);
        }
        return;
      }
      final notificationId = id.hashCode & 0x7fffffff;
      final details = _details(sound: sound);
      if (Platform.isAndroid && actions.isNotEmpty) {
        final androidActions = actions
            .map(
              (a) => AndroidNotificationAction(
                a,
                a == 'approve' ? 'Approve' : 'Reject',
                showsUserInterface: false,
                cancelNotification: true,
              ),
            )
            .toList(growable: false);
        final withActions = AndroidNotificationDetails(
          channelId,
          channelName,
          channelDescription: channelDescription,
          importance: Importance.high,
          priority: Priority.high,
          playSound: sound,
          enableVibration: true,
          actions: androidActions,
        );
        await _plugin.show(
          notificationId,
          title,
          body,
          NotificationDetails(
            android: withActions,
            iOS: details.iOS,
            macOS: details.macOS,
            linux: details.linux,
          ),
          payload: payload,
        );
        return;
      }
      await _plugin.show(notificationId, title, body, details, payload: payload);
    } catch (_) {
      // Delivery failure must never break the app or task run.
    }
  }

  Future<void> playChime() async {
    try {
      if (Platform.isWindows) {
        await Process.start(
          'powershell',
          const [
            '-NoProfile',
            '-NonInteractive',
            '-Command',
            '[console]::beep(880,110);[console]::beep(1174,150)',
          ],
          mode: ProcessStartMode.detached,
        ).timeout(const Duration(seconds: 2));
        return;
      }
      if (Platform.isAndroid || Platform.isIOS || Platform.isMacOS) {
        await SystemSound.play(SystemSoundType.alert);
        await HapticFeedback.selectionClick();
        return;
      }
      if (Platform.isLinux) {
        await Process.run(
          'canberra-gtk-play',
          const ['-i', 'message-new-instant'],
        ).timeout(const Duration(seconds: 2));
      }
    } catch (_) {}
  }

  Future<void> requestPermissions({bool alert = true, bool sound = true}) async {
    try {
      if (Platform.isAndroid) {
        final impl = _plugin.resolvePlatformSpecificImplementation<
            AndroidFlutterLocalNotificationsPlugin>();
        await impl?.requestNotificationsPermission();
      } else if (Platform.isIOS) {
        final impl = _plugin.resolvePlatformSpecificImplementation<
            IOSFlutterLocalNotificationsPlugin>();
        await impl?.requestPermissions(alert: alert, badge: true, sound: sound);
      } else if (Platform.isMacOS) {
        final impl = _plugin.resolvePlatformSpecificImplementation<
            MacOSFlutterLocalNotificationsPlugin>();
        await impl?.requestPermissions(alert: alert, badge: true, sound: sound);
      }
    } catch (_) {}
  }

  Future<void> _showWindowsToast(String title, String body) async {
    if (!Platform.isWindows) return;
    final safeTitle = _psQuote(title.replaceAll(RegExp(r'\s+'), ' ').trim());
    final safeBody = _psQuote(body.replaceAll(RegExp(r'\s+'), ' ').trim());
    final script = '''
try {
  [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
  [Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
  \$title = [System.Security.SecurityElement]::Escape('$safeTitle')
  \$body = [System.Security.SecurityElement]::Escape('$safeBody')
  \$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
  \$xml.LoadXml("<toast><visual><binding template='ToastGeneric'><text>\$title</text><text>\$body</text></binding></visual></toast>")
  \$toast = New-Object Windows.UI.Notifications.ToastNotification \$xml
  [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('LiteAgent').Show(\$toast)
} catch {}
''';
    try {
      await Process.run(
        'powershell',
        ['-NoProfile', '-NonInteractive', '-Command', script],
      ).timeout(const Duration(seconds: 4));
    } catch (_) {}
  }

  static String _psQuote(String value) => value
      .replaceAll("'", "''")
      .replaceAll('\r', ' ')
      .replaceAll('\n', ' ');
}
