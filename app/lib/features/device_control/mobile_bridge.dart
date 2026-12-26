import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// Cross-platform native bridge for authorized Android Intents & iOS Shortcuts.
class MobileDeviceBridge {
  static const MethodChannel _channel = MethodChannel('com.liteagent/device_bridge');

  static Future<Map<String, dynamic>> getDeviceInfo() async {
    if (kIsWeb) {
      return {'platform': 'web', 'capabilities': <String>[]};
    }
    try {
      final res = await _channel.invokeMapMethod<String, dynamic>('getDeviceInfo');
      if (res != null) return res;
    } catch (_) {
      // Fallback for desktop targets without the mobile MethodChannel handler.
    }
    return {
      'platform': Platform.operatingSystem,
      'model': Platform.localHostname,
      'capabilities': <String>[],
    };
  }

  static Future<bool> openApp(String packageName) async {
    final ok = await _channel.invokeMethod<bool>('openApp', {'packageName': packageName});
    return ok ?? false;
  }

  static Future<bool> openSettings({String section = 'general'}) async {
    final ok = await _channel.invokeMethod<bool>('openSettings', {'section': section});
    return ok ?? false;
  }

  static Future<bool> composeSms({required String number, required String body}) async {
    final ok = await _channel.invokeMethod<bool>('composeSms', {'number': number, 'body': body});
    return ok ?? false;
  }

  static Future<bool> dialNumber(String number) async {
    final ok = await _channel.invokeMethod<bool>('dialNumber', {'number': number});
    return ok ?? false;
  }

  static Future<bool> shareText(String text) async {
    final ok = await _channel.invokeMethod<bool>('shareText', {'text': text});
    return ok ?? false;
  }

  static Future<bool> runShortcut({required String name, String? input}) async {
    final ok = await _channel.invokeMethod<bool>('runShortcut', {
      'name': name,
      if (input != null) 'input': input,
    });
    return ok ?? false;
  }

  /// Validates that [raw] is a safe external URL (`http`, `https`, or `mailto`).
  static String? sanitizeSafeUrl(String raw) {
    final trimmed = raw.trim();
    if (trimmed.isEmpty || trimmed.contains(RegExp(r'[\s\x00-\x1f\x7f]'))) {
      return null;
    }
    final uri = Uri.tryParse(trimmed);
    if (uri == null || !uri.hasScheme) return null;
    final scheme = uri.scheme.toLowerCase();
    if (scheme == 'http' || scheme == 'https') {
      if (uri.host.isEmpty) return null;
      return uri.toString();
    }
    if (scheme == 'mailto') {
      if (uri.path.isEmpty) return null;
      return uri.toString();
    }
    return null;
  }

  /// Optional override used by tests to intercept external URL launches.
  @visibleForTesting
  static Future<bool> Function(String url)? debugUrlLauncher;

  /// Opens an `http`, `https`, or `mailto` URL in the OS default handler on
  /// Android, iOS, and desktop (Windows, macOS, Linux).
  static Future<bool> openUrl(String url) async {
    final clean = sanitizeSafeUrl(url);
    if (clean == null || kIsWeb) return false;

    final override = debugUrlLauncher;
    if (override != null) {
      return override(clean);
    }

    if (Platform.isAndroid || Platform.isIOS) {
      try {
        final ok = await _channel.invokeMethod<bool>('openUrl', {'url': clean});
        return ok ?? false;
      } on MissingPluginException {
        return false;
      } on PlatformException {
        return false;
      }
    }

    try {
      ProcessResult res;
      if (Platform.isWindows) {
        res = await Process.run(
          'rundll32',
          ['url.dll,FileProtocolHandler', clean],
          runInShell: false,
        );
      } else if (Platform.isMacOS) {
        res = await Process.run('open', [clean], runInShell: false);
      } else if (Platform.isLinux) {
        res = await Process.run('xdg-open', [clean], runInShell: false);
      } else {
        return false;
      }
      return res.exitCode == 0;
    } catch (_) {
      return false;
    }
  }
}
