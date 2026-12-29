package com.example.liteagent_app

import android.Manifest
import android.content.ComponentCallbacks2
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import android.speech.tts.TextToSpeech
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.util.Locale

class MainActivity : FlutterActivity() {
    private val channelName = "com.liteagent/device_bridge"
    private val voiceChannelName = "com.liteagent/voice"
    private val voiceEventsName = "com.liteagent/voice_events"
    private val wakeBgEventsName = "com.liteagent/wake_bg_events"

    private var voiceChannel: MethodChannel? = null
    private var voiceEventSink: EventChannel.EventSink? = null
    private var wakeBgEventSink: EventChannel.EventSink? = null
    private var speechRecognizer: SpeechRecognizer? = null
    private var pendingPermissionResult: MethodChannel.Result? = null

    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var ttsInitializing = false
    private var pendingSpeech: String? = null
    private var utteranceCounter = 0
    private val ttsInitCallbacks = mutableListOf<(Boolean) -> Unit>()

    companion object {
        private const val REQ_RECORD_AUDIO = 9042
        private const val REQ_BG_MIC_PERM = 9043
        const val EXTRA_OPEN_VOICE_ASSISTANT = "open_voice_assistant"
        const val EXTRA_OPEN_VOICE_SETTINGS = "open_voice_settings"
        const val EXTRA_INITIAL_PROMPT = "initial_prompt"
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        val initialPrompt = intent.getStringExtra(EXTRA_INITIAL_PROMPT)
        if (!initialPrompt.isNullOrBlank()) {
            intent.removeExtra(EXTRA_INITIAL_PROMPT)
            runOnUiThread {
                wakeBgEventSink?.success(mapOf("state" to "run_prompt", "text" to initialPrompt))
            }
        } else if (intent.getBooleanExtra(EXTRA_OPEN_VOICE_ASSISTANT, false)) {
            intent.removeExtra(EXTRA_OPEN_VOICE_ASSISTANT)
            runOnUiThread {
                wakeBgEventSink?.success(mapOf("state" to "open_overlay", "text" to ""))
            }
        } else if (intent.getBooleanExtra(EXTRA_OPEN_VOICE_SETTINGS, false)) {
            intent.removeExtra(EXTRA_OPEN_VOICE_SETTINGS)
            runOnUiThread {
                wakeBgEventSink?.success(mapOf("state" to "open_settings", "text" to ""))
            }
        }
    }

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

        setupVoiceBridge(flutterEngine)
    }

    private fun setupVoiceBridge(flutterEngine: FlutterEngine) {
        voiceChannel = MethodChannel(flutterEngine.dartExecutor.binaryMessenger, voiceChannelName)
            .also { channel ->
                channel.setMethodCallHandler { call, result ->
                    try {
                        when (call.method) {
                            "startListening" -> handleStartListening(result)
                            "stopListening" -> {
                                try {
                                    speechRecognizer?.stopListening()
                                } catch (e: Exception) {
                                    android.util.Log.w("LiteAgentVoice", "stopListening failed: ${e.message}")
                                    destroyRecognizer()
                                }
                                result.success(true)
                            }
                            "shutdownStt" -> {
                                destroyRecognizer()
                                result.success(true)
                            }
                            "initTts" -> ensureTts { ok ->
                                if (ok) {
                                    result.success(true)
                                } else {
                                    result.error(
                                        "TTS_INIT_FAILED",
                                        "TextToSpeech initialization failed",
                                        null
                                    )
                                }
                            }
                            "speak" -> {
                                val text = call.argument<String>("text") ?: ""
                                speakText(text, result)
                            }
                            "stopSpeaking" -> {
                                pendingSpeech = null
                                tts?.stop()
                                result.success(true)
                            }
                            "shutdownTts" -> {
                                shutdownTts()
                                result.success(true)
                            }
                            "startBackgroundWakeWord" -> handleStartBackgroundWakeWord(call.arguments, result)
                            "stopBackgroundWakeWord" -> {
                                WakeWordForegroundService.setEnabledPref(this, false)
                                val stopIntent = Intent(this, WakeWordForegroundService::class.java).apply {
                                    action = WakeWordForegroundService.ACTION_STOP
                                }
                                try {
                                    startService(stopIntent)
                                } catch (_: Exception) {
                                    stopService(stopIntent)
                                }
                                result.success(true)
                            }
                            "triggerBackgroundListen" -> {
                                val triggerIntent = Intent(this, WakeWordForegroundService::class.java).apply {
                                    action = WakeWordForegroundService.ACTION_TRIGGER_LISTEN
                                }
                                try {
                                    startService(triggerIntent)
                                    result.success(true)
                                } catch (e: Exception) {
                                    result.success(false)
                                }
                            }
                            "getBackgroundWakeWordState" -> result.success(
                                mapOf(
                                    "enabled" to WakeWordForegroundService.isEnabledPref(this),
                                    "running" to WakeWordForegroundService.isRunning,
                                    "state" to WakeWordForegroundService.lastState,
                                    "message" to WakeWordForegroundService.lastMessage
                                )
                            )
                            "isIgnoringBatteryOptimizations" -> {
                                val pm = getSystemService(POWER_SERVICE) as android.os.PowerManager
                                val ignoring = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                                    pm.isIgnoringBatteryOptimizations(packageName)
                                } else {
                                    true
                                }
                                result.success(ignoring)
                            }
                            "requestIgnoreBatteryOptimizations" -> {
                                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                                    val intent = Intent(
                                        Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
                                        Uri.parse("package:$packageName")
                                    ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                    startActivity(intent)
                                }
                                result.success(true)
                            }
                            "canDrawOverlays" -> {
                                val allowed = Build.VERSION.SDK_INT < Build.VERSION_CODES.M ||
                                    Settings.canDrawOverlays(this)
                                result.success(allowed)
                            }
                            "requestOverlayPermission" -> {
                                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M) {
                                    val intent = Intent(
                                        Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                        Uri.parse("package:$packageName")
                                    ).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                                    startActivity(intent)
                                }
                                result.success(true)
                            }
                            else -> result.notImplemented()
                        }
                    } catch (e: Exception) {
                        result.error("VOICE_BRIDGE_ERROR", e.message, null)
                    }
                }
            }
        WakeWordForegroundService.eventListener = { state, message ->
            runOnUiThread {
                wakeBgEventSink?.success(
                    mapOf("state" to state, "text" to message)
                )
            }
        }
        EventChannel(flutterEngine.dartExecutor.binaryMessenger, wakeBgEventsName)
            .setStreamHandler(
                object : EventChannel.StreamHandler {
                    override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                        wakeBgEventSink = events
                    }

                    override fun onCancel(arguments: Any?) {
                        wakeBgEventSink = null
                    }
                }
            )
        EventChannel(flutterEngine.dartExecutor.binaryMessenger, voiceEventsName)
            .setStreamHandler(
                object : EventChannel.StreamHandler {
                    override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
                        voiceEventSink = events
                    }

                    override fun onCancel(arguments: Any?) {
                        voiceEventSink = null
                    }
                }
            )
    }

    private var pendingBgArgs: Any? = null

    private fun handleStartBackgroundWakeWord(args: Any?, result: MethodChannel.Result) {
        if (Build.VERSION.SDK_INT >= 23 &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
        ) {
            pendingBgArgs = args
            pendingPermissionResult = result
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_BG_MIC_PERM)
            return
        }
        startBackgroundWakeWordInternal(args, result)
    }

    private fun startBackgroundWakeWordInternal(args: Any?, result: MethodChannel.Result) {
        val map = args as? Map<*, *> ?: emptyMap<String, Any>()
        val intent = Intent(this, WakeWordForegroundService::class.java).apply {
            action = WakeWordForegroundService.ACTION_START
            putExtra(WakeWordForegroundService.EXTRA_BASE_URL, map["baseUrl"]?.toString() ?: "")
            putExtra(WakeWordForegroundService.EXTRA_API_TOKEN, map["apiToken"]?.toString() ?: "")
            putExtra(WakeWordForegroundService.EXTRA_WAKE_PHRASE, map["wakePhrase"]?.toString() ?: "Hey Lite")
            putExtra(WakeWordForegroundService.EXTRA_THRESHOLD, (map["threshold"] as? Number)?.toDouble() ?: 0.5)
            putExtra(WakeWordForegroundService.EXTRA_SILENCE_MS, (map["silenceTimeoutMs"] as? Number)?.toInt() ?: 1500)
            putExtra(WakeWordForegroundService.EXTRA_TTS_ENABLED, map["ttsEnabled"] as? Boolean ?: true)
            putExtra(WakeWordForegroundService.EXTRA_SPEECH_SPEED, (map["speechSpeed"] as? Number)?.toDouble() ?: 1.0)
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent)
            } else {
                startService(intent)
            }
            result.success(true)
        } catch (e: Exception) {
            android.util.Log.e("LiteAgentVoice", "startBackgroundWakeWord failed: ${e.message}")
            result.error("BG_WAKE_FAILED", e.message, null)
        }
    }

    private fun handleStartListening(result: MethodChannel.Result) {
        if (Build.VERSION.SDK_INT >= 23 &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
        ) {
            pendingPermissionResult = result
            requestPermissions(arrayOf(Manifest.permission.RECORD_AUDIO), REQ_RECORD_AUDIO)
            return
        }
        startListeningInternal(result)
    }

    private fun startListeningInternal(result: MethodChannel.Result) {
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            sendVoiceEvent("error", "stt_unavailable")
            result.success(false)
            return
        }
        if (speechRecognizer == null) {
            speechRecognizer = SpeechRecognizer.createSpeechRecognizer(this).also {
                it.setRecognitionListener(recognitionListener)
            }
        }
        val intent = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(
                RecognizerIntent.EXTRA_LANGUAGE_MODEL,
                RecognizerIntent.LANGUAGE_MODEL_FREE_FORM
            )
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 1)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, Locale.getDefault().toLanguageTag())
        }
        try {
            speechRecognizer?.startListening(intent)
            result.success(true)
        } catch (e: Exception) {
            sendVoiceEvent("error", e.message ?: "stt_start_failed")
            result.success(false)
        }
    }

    private val recognitionListener = object : RecognitionListener {
        override fun onReadyForSpeech(params: Bundle?) {}
        override fun onBeginningOfSpeech() {}
        override fun onRmsChanged(rmsdB: Float) {}
        override fun onBufferReceived(buffer: ByteArray?) {}
        override fun onEndOfSpeech() {}

        override fun onError(error: Int) {
            android.util.Log.w("LiteAgentVoice", "SpeechRecognizer error=$error")
            destroyRecognizer()
            sendVoiceEvent("error", "speech_error_$error")
        }

        override fun onResults(results: Bundle?) {
            val matches = results?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
            val text = matches?.firstOrNull()?.trim().orEmpty()
            if (text.isEmpty()) {
                sendVoiceEvent("error", "no_match")
            } else {
                sendVoiceEvent("final", text)
            }
        }

        override fun onPartialResults(partialResults: Bundle?) {
            val matches =
                partialResults?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
            val text = matches?.firstOrNull()?.trim().orEmpty()
            if (text.isNotEmpty()) {
                sendVoiceEvent("partial", text)
            }
        }

        override fun onEvent(eventType: Int, params: Bundle?) {}
    }

    private fun sendVoiceEvent(type: String, text: String) {
        runOnUiThread {
            voiceEventSink?.success(mapOf("type" to type, "text" to text))
        }
    }

    private fun destroyRecognizer() {
        try {
            speechRecognizer?.cancel()
            speechRecognizer?.destroy()
        } catch (_: Exception) {
        }
        speechRecognizer = null
    }

    private fun ensureTts(callback: (Boolean) -> Unit) {
        if (ttsReady && tts != null) {
            callback(true)
            return
        }
        ttsInitCallbacks.add(callback)
        if (ttsInitializing) return
        ttsInitializing = true
        tts = TextToSpeech(applicationContext) { status ->
            ttsInitializing = false
            val ok = status == TextToSpeech.SUCCESS
            if (ok) {
                ttsReady = true
                try {
                    tts?.language = Locale.getDefault()
                } catch (_: Exception) {
                }
            }
            val callbacks = ttsInitCallbacks.toList()
            ttsInitCallbacks.clear()
            callbacks.forEach { it(ok) }
            if (ok) {
                val queued = pendingSpeech
                pendingSpeech = null
                if (!queued.isNullOrBlank()) speakNow(queued)
            }
        }
    }

    private fun speakText(text: String, result: MethodChannel.Result) {
        if (text.isBlank()) {
            result.success(false)
            return
        }
        if (ttsReady && tts != null) {
            speakNow(text)
            result.success(true)
            return
        }
        pendingSpeech = text
        ensureTts { ok ->
            if (!ok) pendingSpeech = null
        }
        result.success(true)
    }

    private fun speakNow(text: String) {
        val utteranceId = "liteagent-${utteranceCounter++}"
        val clipped = if (text.length > 4000) text.substring(0, 4000) else text
        tts?.speak(clipped, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
    }

    private fun shutdownTts() {
        pendingSpeech = null
        ttsInitCallbacks.clear()
        ttsInitializing = false
        ttsReady = false
        try {
            tts?.stop()
            tts?.shutdown()
        } catch (_: Exception) {
        }
        tts = null
    }

    private fun notifyMemoryPressure(level: String) {
        runOnUiThread {
            voiceChannel?.invokeMethod("memoryPressure", mapOf("level" to level))
        }
    }

    override fun onTrimMemory(level: Int) {
        super.onTrimMemory(level)
        val mapped = when {
            level >= ComponentCallbacks2.TRIM_MEMORY_COMPLETE ||
                level == ComponentCallbacks2.TRIM_MEMORY_RUNNING_CRITICAL -> "critical"
            level >= ComponentCallbacks2.TRIM_MEMORY_MODERATE ||
                level == ComponentCallbacks2.TRIM_MEMORY_RUNNING_LOW -> "moderate"
            else -> "low"
        }
        notifyMemoryPressure(mapped)
    }

    override fun onLowMemory() {
        super.onLowMemory()
        notifyMemoryPressure("low")
    }

    override fun onRequestPermissionsResult(
        requestCode: Int,
        permissions: Array<out String>,
        grantResults: IntArray
    ) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == REQ_BG_MIC_PERM) {
            val pending = pendingPermissionResult
            val args = pendingBgArgs
            pendingPermissionResult = null
            pendingBgArgs = null
            if (pending != null) {
                if (grantResults.isNotEmpty() &&
                    grantResults[0] == PackageManager.PERMISSION_GRANTED
                ) {
                    startBackgroundWakeWordInternal(args, pending)
                } else {
                    sendVoiceEvent("error", "permission_denied")
                    pending.success(false)
                }
            }
            return
        }
        if (requestCode == REQ_RECORD_AUDIO) {
            val pending = pendingPermissionResult
            pendingPermissionResult = null
            if (pending != null) {
                if (grantResults.isNotEmpty() &&
                    grantResults[0] == PackageManager.PERMISSION_GRANTED
                ) {
                    startListeningInternal(pending)
                } else {
                    sendVoiceEvent("error", "permission_denied")
                    pending.success(false)
                }
            }
        }
    }

    override fun onDestroy() {
        WakeWordForegroundService.eventListener = null
        pendingPermissionResult?.success(false)
        pendingPermissionResult = null
        pendingBgArgs = null
        destroyRecognizer()
        shutdownTts()
        voiceChannel = null
        voiceEventSink = null
        wakeBgEventSink = null
        super.onDestroy()
    }
}
