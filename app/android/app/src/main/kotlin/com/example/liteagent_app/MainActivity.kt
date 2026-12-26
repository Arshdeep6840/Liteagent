package com.example.liteagent_app

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.MethodChannel

class MainActivity : FlutterActivity() {
    private val channelName = "com.liteagent/device_bridge"

    override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
        super.configureFlutterEngine(flutterEngine)
        MethodChannel(flutterEngine.dartExecutor.binaryMessenger, channelName)
            .setMethodCallHandler { call, result ->
                try {
                    when (call.method) {
                        "getDeviceInfo" -> result.success(
                            mapOf(
                                "platform" to "android",
                                "manufacturer" to Build.MANUFACTURER,
                                "model" to Build.MODEL,
                                "sdkInt" to Build.VERSION.SDK_INT,
                                "release" to Build.VERSION.RELEASE,
                                "capabilities" to listOf(
                                    "openApp",
                                    "openSettings",
                                    "composeSms",
                                    "dialNumber",
                                    "shareText",
                                    "openUrl"
                                )
                            )
                        )
                        "openApp" -> {
                            val pkg = call.argument<String>("packageName")
                                ?: return@setMethodCallHandler result.error(
                                    "INVALID_ARGS",
                                    "packageName required",
                                    null
                                )
                            val intent = packageManager.getLaunchIntentForPackage(pkg)
                            if (intent != null) {
                                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                startActivity(intent)
                                result.success(true)
                            } else {
                                result.error("APP_NOT_FOUND", "Cannot launch $pkg", null)
                            }
                        }
                        "openSettings" -> {
                            val section = call.argument<String>("section") ?: "general"
                            val action = when (section.lowercase()) {
                                "wifi" -> Settings.ACTION_WIFI_SETTINGS
                                "bluetooth" -> Settings.ACTION_BLUETOOTH_SETTINGS
                                "display" -> Settings.ACTION_DISPLAY_SETTINGS
                                "sound" -> Settings.ACTION_SOUND_SETTINGS
                                "apps" -> Settings.ACTION_APPLICATION_SETTINGS
                                "notifications" -> Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS
                                else -> Settings.ACTION_SETTINGS
                            }
                            startActivity(Intent(action).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                            result.success(true)
                        }
                        "composeSms" -> {
                            val number = call.argument<String>("number") ?: ""
                            val body = call.argument<String>("body") ?: ""
                            val intent = Intent(Intent.ACTION_SENDTO, Uri.parse("smsto:$number")).apply {
                                putExtra("sms_body", body)
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            }
                            startActivity(intent)
                            result.success(true)
                        }
                        "dialNumber" -> {
                            val number = call.argument<String>("number") ?: ""
                            val intent = Intent(Intent.ACTION_DIAL, Uri.parse("tel:$number")).apply {
                                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            }
                            startActivity(intent)
                            result.success(true)
                        }
                        "shareText" -> {
                            val text = call.argument<String>("text") ?: ""
                            val intent = Intent(Intent.ACTION_SEND).apply {
                                type = "text/plain"
                                putExtra(Intent.EXTRA_TEXT, text)
                            }
                            startActivity(
                                Intent.createChooser(intent, "Share via LiteAgent")
                                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            )
                            result.success(true)
                        }
                        "openUrl" -> {
                            val raw = call.argument<String>("url")?.trim()
                            if (raw.isNullOrEmpty()) {
                                return@setMethodCallHandler result.error(
                                    "INVALID_ARGS",
                                    "url required",
                                    null
                                )
                            }
                            val uri = Uri.parse(raw)
                            val scheme = uri.scheme?.lowercase()
                            if (scheme != "http" && scheme != "https" && scheme != "mailto") {
                                return@setMethodCallHandler result.error(
                                    "UNSUPPORTED_SCHEME",
                                    "Only http, https, and mailto URLs are allowed",
                                    null
                                )
                            }
                            val action = if (scheme == "mailto") Intent.ACTION_SENDTO else Intent.ACTION_VIEW
                            val intent = Intent(action, uri).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                            startActivity(intent)
                            result.success(true)
                        }
                        else -> result.notImplemented()
                    }
                } catch (e: Exception) {
                    result.error("DEVICE_BRIDGE_ERROR", e.message, null)
                }
            }
    }
}
