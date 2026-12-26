import Flutter
import UIKit

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private let channelName = "com.liteagent/device_bridge"

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    return super.application(application, didFinishLaunchingWithOptions: launchOptions)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)

    let channel = FlutterMethodChannel(
      name: channelName,
      binaryMessenger: engineBridge.applicationRegistrar.messenger()
    )
    channel.setMethodCallHandler { call, result in
      let args = call.arguments as? [String: Any] ?? [:]
      switch call.method {
      case "getDeviceInfo":
        let device = UIDevice.current
        result([
          "platform": "ios",
          "model": device.model,
          "systemName": device.systemName,
          "systemVersion": device.systemVersion,
          "name": device.name,
          "capabilities": ["runShortcut", "openUrl", "openSettings"]
        ])
      case "runShortcut":
        guard let name = args["name"] as? String,
              let encodedName = name.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed)
        else {
          result(FlutterError(code: "INVALID_ARGS", message: "name required", details: nil))
          return
        }
        var urlStr = "shortcuts://run-shortcut?name=\(encodedName)"
        if let input = args["input"] as? String,
           let encodedInput = input.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) {
          urlStr += "&input=text&text=\(encodedInput)"
        }
        if let url = URL(string: urlStr) {
          UIApplication.shared.open(url, options: [:]) { ok in result(ok) }
        } else {
          result(FlutterError(code: "BAD_URL", message: "Invalid shortcut URL", details: nil))
        }
      case "openUrl":
        guard let raw = args["url"] as? String,
              let url = URL(string: raw.trimmingCharacters(in: .whitespacesAndNewlines)),
              let scheme = url.scheme?.lowercased(),
              ["http", "https", "mailto"].contains(scheme)
        else {
          result(FlutterError(code: "INVALID_ARGS", message: "Valid http, https, or mailto url required", details: nil))
          return
        }
        UIApplication.shared.open(url, options: [:]) { ok in result(ok) }
      case "openSettings":
        if let url = URL(string: UIApplication.openSettingsURLString) {
          UIApplication.shared.open(url, options: [:]) { ok in result(ok) }
        } else {
          result(false)
        }
      default:
        result(FlutterMethodNotImplemented)
      }
    }
  }
}
