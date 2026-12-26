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

  static Future<bool> openUrl(String url) async {
    final ok = await _channel.invokeMethod<bool>('openUrl', {'url': url});
    return ok ?? false;
  }
}
