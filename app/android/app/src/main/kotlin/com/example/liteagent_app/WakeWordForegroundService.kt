package com.example.liteagent_app

import android.Manifest
import android.annotation.SuppressLint
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ServiceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.ToneGenerator
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener
import android.util.Log
import androidx.core.app.NotificationCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString.Companion.toByteString
import org.json.JSONObject
import java.io.BufferedReader
import java.io.ByteArrayOutputStream
import java.io.InputStreamReader
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.min
import kotlin.math.sqrt

/**
 * Android Foreground Service (foregroundServiceType="microphone") that keeps
 * "Hey Lite" wake-word detection active even when the app is minimized, switched
 * away, or swiped closed from Recents, within Android privacy/OS rules (displays
 * a persistent notification with a Stop action + system green mic indicator).
 *
 * When "Hey Lite" triggers:
 *   1. Plays a short confirmation chime + vibration.
 *   2. Captures the command from the same AudioRecord with RMS VAD silence auto-stop.
 *   3. Transcribes via Hub POST /api/v1/voice/transcribe (faster-whisper).
 *   4. Executes via Hub POST /api/v1/chat/stream (SSE) so all permissions, 3-tier
 *      HITL approval gates, MCP tools, and session history behave identically.
 *   5. Posts a notification with the reply (or approval request) and speaks it via TTS.
 */
class WakeWordForegroundService : Service() {

    companion object {
        private const val TAG = "LiteAgentWakeFGS"
        private const val PREFS_NAME = "liteagent_wake_bg"
        private const val CHANNEL_BG = "liteagent_wakeword_bg"
        private const val CHANNEL_REPLY = "liteagent_wakeword_reply"
        private const val NOTIF_ID_BG = 4201
        private const val NOTIF_ID_REPLY = 4202

        const val ACTION_START = "com.example.liteagent_app.WAKE_START"
        const val ACTION_STOP = "com.example.liteagent_app.WAKE_STOP"
        const val ACTION_TRIGGER_LISTEN = "com.example.liteagent_app.WAKE_TRIGGER"

        const val EXTRA_BASE_URL = "base_url"
        const val EXTRA_API_TOKEN = "api_token"
        const val EXTRA_WAKE_PHRASE = "wake_phrase"
        const val EXTRA_THRESHOLD = "threshold"
        const val EXTRA_SILENCE_MS = "silence_timeout_ms"
        const val EXTRA_TTS_ENABLED = "tts_enabled"
        const val EXTRA_SPEECH_SPEED = "speech_speed"

        private const val SAMPLE_RATE = 16000
        private const val VAD_RMS_THRESHOLD = 0.030
        private const val MAX_CAPTURE_MS = 12_000L
        private const val NO_SPEECH_TIMEOUT_MS = 5_500L
        private const val TTS_COOLDOWN_MS = 900L
        private const val SPEECH_CONFIRM_FRAMES = 2

        @Volatile
        var isRunning: Boolean = false
            private set

        @Volatile
        var lastState: String = "stopped"
            private set

        @Volatile
        var lastMessage: String = ""
            private set

        @Volatile
        var eventListener: ((String, String) -> Unit)? = null

        fun isEnabledPref(context: Context): Boolean =
            context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .getBoolean("enabled", false)

        fun setEnabledPref(context: Context, enabled: Boolean) {
            context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
                .edit()
                .putBoolean("enabled", enabled)
                .apply()
        }
    }

    private val running = AtomicBoolean(false)
    private val wsReady = AtomicBoolean(false)
    private val capturing = AtomicBoolean(false)
    private val isSpeaking = AtomicBoolean(false)
    private val wakePending = AtomicBoolean(false)
    private val isMuted = AtomicBoolean(false)
    @Volatile private var ttsCooldownUntilMs: Long = 0L
    @Volatile private var lastOverlayLevelMs: Long = 0L
    private var echoCanceler: AcousticEchoCanceler? = null
    private var noiseSuppressor: NoiseSuppressor? = null
    private var visualOverlay: WakeVisualOverlay? = null
    private var consecutiveSpeechFrames: Int = 0
    private var maxCaptureRms: Double = 0.0

    private var baseUrl: String = ""
    private var apiToken: String = ""
    private var wakePhrase: String = "Hey Lite"
    private var threshold: Double = 0.5
    private var silenceTimeoutMs: Long = 1500L
    private var ttsEnabled: Boolean = true
    private var speechSpeed: Float = 1.0f

    private var httpClient: OkHttpClient? = null
    private var ws: WebSocket? = null
    private var audioRecord: AudioRecord? = null
    private var audioThread: Thread? = null
    private var scheduler: ScheduledExecutorService? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var tts: TextToSpeech? = null
    private var ttsReady = false
    private var pendingSpeak: String? = null
    private var reconnectAttempts = 0
    private var lastSessionId: String? = null

    private val captureBuffer = ByteArrayOutputStream()
    private val captureLock = Any()
    private var captureStartedAt = 0L
    private var lastVoiceAt = 0L
    private var heardSpeech = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        createChannels()
        visualOverlay = WakeVisualOverlay(
            context = this,
            onStartVoice = {
                if (isSpeaking.get()) {
                    try {
                        tts?.stop()
                    } catch (_: Exception) {
                    }
                    isSpeaking.set(false)
                    visualOverlay?.setSpeaking(false)
                    ttsCooldownUntilMs = System.currentTimeMillis() + 300L
                    resetWakeWindow()
                }
                if (!isMuted.get() && running.get() && wakePending.compareAndSet(false, true)) {
                    onWakeDetected()
                }
            },
            onFinishVoiceEarly = {
                if (capturing.get()) {
                    val didHear = heardSpeech
                    val pcm = synchronized(captureLock) {
                        val b = captureBuffer.toByteArray()
                        captureBuffer.reset()
                        b
                    }
                    capturing.set(false)
                    wakePending.set(false)
                    scheduler?.execute { handleCapturedCommand(pcm, didHear) }
                } else {
                    wakePending.set(false)
                    visualOverlay?.showState(WakeVisualOverlay.UiState.IDLE)
                }
            },
            onMuteToggle = {
                val next = !isMuted.get()
                isMuted.set(next)
                if (next && capturing.get()) {
                    capturing.set(false)
                    wakePending.set(false)
                    synchronized(captureLock) { captureBuffer.reset() }
                }
                next
            },
            onTypeSubmit = { typed ->
                scheduler?.execute {
                    try {
                        visualOverlay?.showState(WakeVisualOverlay.UiState.PROCESSING, title = typed)
                        emitState("bg_transcript", typed)
                        executeHubChat(typed)
                    } catch (e: Exception) {
                        visualOverlay?.showState(
                            WakeVisualOverlay.UiState.RESPONDING,
                            title = "Error",
                            body = e.message ?: "Request failed",
                            autoCollapseMs = 3500
                        )
                    } finally {
                        restoreListeningState()
                    }
                }
            },
            onSpeakText = { txt ->
                if (txt.isNotBlank()) speak(txt)
            },
            onStopSpeaking = {
                try {
                    tts?.stop()
                } catch (_: Exception) {
                }
                isSpeaking.set(false)
                visualOverlay?.setSpeaking(false)
                ttsCooldownUntilMs = System.currentTimeMillis() + 400L
                resetWakeWindow()
            },
            onOpenApp = {
                val open = Intent(this, MainActivity::class.java).apply {
                    flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                        Intent.FLAG_ACTIVITY_SINGLE_TOP or
                        Intent.FLAG_ACTIVITY_CLEAR_TOP
                    putExtra(MainActivity.EXTRA_OPEN_VOICE_ASSISTANT, true)
                }
                try {
                    startActivity(open)
                } catch (_: Exception) {
                }
            },
            onOpenSettings = {
                val open = Intent(this, MainActivity::class.java).apply {
                    flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                        Intent.FLAG_ACTIVITY_SINGLE_TOP or
                        Intent.FLAG_ACTIVITY_CLEAR_TOP
                    putExtra(MainActivity.EXTRA_OPEN_VOICE_SETTINGS, true)
                }
                try {
                    startActivity(open)
                } catch (_: Exception) {
                }
            },
            onCancelActive = {
                capturing.set(false)
                wakePending.set(false)
                try {
                    tts?.stop()
                } catch (_: Exception) {
                }
                isSpeaking.set(false)
                visualOverlay?.setSpeaking(false)
                resetWakeWindow()
                restoreListeningState()
            },
        )
        scheduler = Executors.newSingleThreadScheduledExecutor()
        httpClient = OkHttpClient.Builder()
            .connectionPool(okhttp3.ConnectionPool(2, 30, TimeUnit.SECONDS))
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(90, TimeUnit.SECONDS)
            .writeTimeout(30, TimeUnit.SECONDS)
            .pingInterval(20, TimeUnit.SECONDS)
            .build()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            setEnabledPref(this, false)
            stopServiceCleanly("Stopped")
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_TRIGGER_LISTEN) {
            if (running.get() && wsReady.get() && capturing.compareAndSet(false, true)) {
                onWakeDetected()
            }
            return START_STICKY
        }

        if (intent != null && intent.hasExtra(EXTRA_BASE_URL)) {
            saveConfigFromIntent(intent)
        }
        loadConfigFromPrefs()

        if (baseUrl.isBlank() || apiToken.isBlank()) {
            Log.w(TAG, "Missing baseUrl/apiToken; refusing to start foreground wake service")
            stopServiceCleanly("Missing Hub URL or token")
            return START_NOT_STICKY
        }

        if (Build.VERSION.SDK_INT >= 23 &&
            checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED
        ) {
            Log.w(TAG, "RECORD_AUDIO permission missing")
            stopServiceCleanly("Microphone permission required")
            return START_NOT_STICKY
        }

        setEnabledPref(this, true)
        startForegroundSafely("Connecting to \"$wakePhrase\"…")
        acquireWakeLock()
        visualOverlay?.ensureBubbleShown()

        if (running.compareAndSet(false, true)) {
            isRunning = true
            emitState("connecting", "Starting background \"$wakePhrase\"…")
            connectWebSocket()
        } else {
            // Config refreshed while running; reconnect cleanly with latest token/threshold.
            reconnectAttempts = 0
            disconnectWebSocket()
            connectWebSocket()
        }
        return START_STICKY
    }

    private fun saveConfigFromIntent(intent: Intent) {
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).edit()
        intent.getStringExtra(EXTRA_BASE_URL)?.let { prefs.putString("base_url", it.trim()) }
        intent.getStringExtra(EXTRA_API_TOKEN)?.let { prefs.putString("api_token", it.trim()) }
        intent.getStringExtra(EXTRA_WAKE_PHRASE)?.let {
            prefs.putString("wake_phrase", it.trim().ifEmpty { "Hey Lite" })
        }
        if (intent.hasExtra(EXTRA_THRESHOLD)) {
            prefs.putFloat("threshold", intent.getDoubleExtra(EXTRA_THRESHOLD, 0.5).toFloat())
        }
        if (intent.hasExtra(EXTRA_SILENCE_MS)) {
            prefs.putLong("silence_ms", intent.getIntExtra(EXTRA_SILENCE_MS, 1500).toLong())
        }
        if (intent.hasExtra(EXTRA_TTS_ENABLED)) {
            prefs.putBoolean("tts_enabled", intent.getBooleanExtra(EXTRA_TTS_ENABLED, true))
        }
        if (intent.hasExtra(EXTRA_SPEECH_SPEED)) {
            prefs.putFloat("speech_speed", intent.getDoubleExtra(EXTRA_SPEECH_SPEED, 1.0).toFloat())
        }
        prefs.apply()
    }

    private fun loadConfigFromPrefs() {
        val prefs = getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        baseUrl = (prefs.getString("base_url", "") ?: "").trim().trimEnd('/')
        apiToken = (prefs.getString("api_token", "") ?: "").trim()
        wakePhrase = (prefs.getString("wake_phrase", "Hey Lite") ?: "Hey Lite").trim()
            .ifEmpty { "Hey Lite" }
        threshold = prefs.getFloat("threshold", 0.5f).toDouble().coerceIn(0.1, 0.95)
        silenceTimeoutMs = prefs.getLong("silence_ms", 1500L).coerceIn(500L, 5000L)
        ttsEnabled = prefs.getBoolean("tts_enabled", true)
        speechSpeed = prefs.getFloat("speech_speed", 1.0f).coerceIn(0.5f, 2.0f)
    }

    private fun createChannels() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(
                CHANNEL_BG,
                "Wake Word Listening",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Ongoing indicator while Lite Agent listens for \"Hey Lite\""
                setShowBadge(false)
            }
        )
        nm.createNotificationChannel(
            NotificationChannel(
                CHANNEL_REPLY,
                "Voice Replies",
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Assistant answers and approvals triggered by \"Hey Lite\""
            }
        )
    }

    private fun buildOngoingNotification(text: String): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val openPi = PendingIntent.getActivity(
            this,
            0,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val stopIntent = Intent(this, WakeWordForegroundService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPi = PendingIntent.getService(
            this,
            1,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        return NotificationCompat.Builder(this, CHANNEL_BG)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle("Lite Agent — $wakePhrase")
            .setContentText(text)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setContentIntent(openPi)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Stop", stopPi)
            .build()
    }

    private fun startForegroundSafely(text: String) {
        val notif = buildOngoingNotification(text)
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(
                    NOTIF_ID_BG,
                    notif,
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
                )
            } else {
                startForeground(NOTIF_ID_BG, notif)
            }
        } catch (e: Exception) {
            Log.e(TAG, "startForeground failed: ${e.message}")
            stopSelf()
        }
    }

    private fun updateOngoingNotification(text: String) {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID_BG, buildOngoingNotification(text))
    }

    private fun postReplyNotification(title: String, body: String, openApp: Boolean = false) {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP or
                Intent.FLAG_ACTIVITY_NEW_TASK
            putExtra(MainActivity.EXTRA_OPEN_VOICE_ASSISTANT, true)
        }
        if (openApp) {
            try {
                startActivity(openIntent)
            } catch (_: Exception) {
            }
        }
        val openPi = PendingIntent.getActivity(
            this,
            2,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notif = NotificationCompat.Builder(this, CHANNEL_REPLY)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setContentIntent(openPi)
            .build()
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIF_ID_REPLY, notif)
    }

    private fun acquireWakeLock() {
        if (wakeLock?.isHeld == true) return
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "LiteAgent::WakeWord").apply {
            setReferenceCounted(false)
            acquire()
        }
    }

    private fun releaseWakeLock() {
        try {
            if (wakeLock?.isHeld == true) wakeLock?.release()
        } catch (_: Exception) {
        }
        wakeLock = null
    }

    private fun buildWsUrl(): String {
        val scheme = if (baseUrl.startsWith("https://", ignoreCase = true)) "wss://" else "ws://"
        val stripped = baseUrl
            .removePrefix("https://")
            .removePrefix("http://")
            .trimEnd('/')
        return "$scheme$stripped/api/v1/voice/wakeword"
    }

    private fun connectWebSocket() {
        if (!running.get()) return
        val client = httpClient ?: return
        val req = Request.Builder()
            .url(buildWsUrl())
            .header("ngrok-skip-browser-warning", "true")
            .build()

        wsReady.set(false)
        ws = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                val auth = JSONObject()
                    .put("type", "auth")
                    .put("token", apiToken)
                    .put("threshold", threshold)
                    .toString()
                webSocket.send(auth)
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                val msg = try {
                    JSONObject(text)
                } catch (_: Exception) {
                    return
                }
                when (msg.optString("type")) {
                    "ready" -> {
                        reconnectAttempts = 0
                        wsReady.set(true)
                        startAudioCaptureLoop()
                        updateOngoingNotification("Listening for \"$wakePhrase\"")
                        emitState("active", "Wake word active: \"$wakePhrase\" (background)")
                    }
                    "wake_detected" -> {
                        val now = System.currentTimeMillis()
                        if (isSpeaking.get() || now < ttsCooldownUntilMs) {
                            Log.d(TAG, "Ignoring wake trigger during TTS echo cooldown")
                            resetWakeWindow()
                        } else if (running.get() && wakePending.compareAndSet(false, true) && !capturing.get()) {
                            onWakeDetected()
                        }
                    }
                    "unavailable" -> {
                        val detail = msg.optString("detail", "Wake-word engine unavailable")
                        Log.w(TAG, "Wake engine unavailable: $detail")
                        stopServiceCleanly(detail)
                    }
                    "error" -> {
                        val detail = msg.optString("detail", "Wake-word error")
                        Log.w(TAG, "Wake WS error: $detail")
                        if (detail.contains("unauthorized", ignoreCase = true)) {
                            stopServiceCleanly("Unauthorized token")
                        }
                    }
                }
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                Log.w(TAG, "Wake WS failure: ${t.message}")
                if (running.get()) scheduleReconnect()
            }

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                wsReady.set(false)
                if (running.get() && code != 1000 && code != 4401) {
                    scheduleReconnect()
                }
            }
        })
    }

    private fun scheduleReconnect() {
        wsReady.set(false)
        stopAudioCaptureLoop()
        if (!running.get()) return
        reconnectAttempts += 1
        val delaySecs = min(2L * reconnectAttempts, 15L)
        updateOngoingNotification("Reconnecting in ${delaySecs}s…")
        emitState("reconnecting", "Reconnecting wake word…")
        scheduler?.schedule({
            if (running.get() && !wsReady.get()) {
                disconnectWebSocket()
                connectWebSocket()
            }
        }, delaySecs, TimeUnit.SECONDS)
    }

    private fun disconnectWebSocket() {
        wsReady.set(false)
        try {
            ws?.send("{\"type\":\"stop\"}")
            ws?.close(1000, "stop")
        } catch (_: Exception) {
        }
        ws = null
    }

    @SuppressLint("MissingPermission")
    private fun startAudioCaptureLoop() {
        if (audioThread?.isAlive == true) return
        val minBuf = AudioRecord.getMinBufferSize(
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT
        )
        val bufferSize = maxOf(minBuf * 2, 5120)
        var rec: AudioRecord? = null
        for (source in listOf(MediaRecorder.AudioSource.VOICE_RECOGNITION, MediaRecorder.AudioSource.MIC)) {
            try {
                val candidate = AudioRecord(
                    source,
                    SAMPLE_RATE,
                    AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT,
                    bufferSize
                )
                if (candidate.state == AudioRecord.STATE_INITIALIZED) {
                    rec = candidate
                    break
                } else {
                    candidate.release()
                }
            } catch (_: Exception) {
            }
        }
        if (rec == null) {
            Log.e(TAG, "Failed to initialize AudioRecord")
            stopServiceCleanly("Could not open microphone")
            return
        }
        audioRecord = rec
        try {
            if (AcousticEchoCanceler.isAvailable()) {
                echoCanceler = AcousticEchoCanceler.create(rec.audioSessionId)?.apply {
                    enabled = true
                }
            }
            if (NoiseSuppressor.isAvailable()) {
                noiseSuppressor = NoiseSuppressor.create(rec.audioSessionId)?.apply {
                    enabled = true
                }
            }
        } catch (e: Exception) {
            Log.w(TAG, "Audio effects setup skipped: ${e.message}")
        }
        rec.startRecording()

        audioThread = Thread({
            val chunk = ByteArray(2560) // 80 ms @ 16 kHz mono PCM16
            while (running.get()) {
                val read = rec.read(chunk, 0, chunk.size)
                if (read <= 0) {
                    if (read < 0) Log.w(TAG, "AudioRecord read error=$read")
                    continue
                }
                val now = System.currentTimeMillis()
                // Hard echo gate & mute gate: never feed TTS playback, echo tail, or muted mic into wake word or STT!
                if (isMuted.get() || isSpeaking.get() || now < ttsCooldownUntilMs) {
                    continue
                }
                if (capturing.get()) {
                    synchronized(captureLock) {
                        captureBuffer.write(chunk, 0, read)
                    }
                    val rms = computeRms(chunk, read)
                    if (now - lastOverlayLevelMs >= 70L) {
                        lastOverlayLevelMs = now
                        visualOverlay?.updateLevel((rms * 5.0).toFloat())
                    }
                    if (rms > maxCaptureRms) maxCaptureRms = rms
                    if (rms >= VAD_RMS_THRESHOLD) {
                        consecutiveSpeechFrames += 1
                        if (consecutiveSpeechFrames >= SPEECH_CONFIRM_FRAMES) {
                            heardSpeech = true
                            lastVoiceAt = now
                        }
                    } else {
                        consecutiveSpeechFrames = 0
                    }
                    val elapsed = now - captureStartedAt
                    val silentFor = now - lastVoiceAt
                    if ((heardSpeech && silentFor >= silenceTimeoutMs) ||
                        (!heardSpeech && elapsed >= NO_SPEECH_TIMEOUT_MS) ||
                        elapsed >= MAX_CAPTURE_MS
                    ) {
                        val didHearSpeech = heardSpeech
                        val peakRms = maxCaptureRms
                        val pcm = synchronized(captureLock) {
                            val bytes = captureBuffer.toByteArray()
                            captureBuffer.reset()
                            bytes
                        }
                        capturing.set(false)
                        wakePending.set(false)
                        Log.i(TAG, "Capture done bytes=${pcm.size} heardSpeech=$didHearSpeech peakRms=${"%.4f".format(peakRms)}")
                        scheduler?.execute { handleCapturedCommand(pcm, didHearSpeech) }
                    }
                } else if (wsReady.get() && !wakePending.get()) {
                    ws?.send(chunk.toByteString(0, read))
                }
            }
        }, "LiteAgentWakeAudio").also { it.start() }
    }

    private fun stopAudioCaptureLoop() {
        val thread = audioThread
        audioThread = null
        val rec = audioRecord
        audioRecord = null
        try {
            echoCanceler?.release()
        } catch (_: Exception) {
        }
        echoCanceler = null
        try {
            noiseSuppressor?.release()
        } catch (_: Exception) {
        }
        noiseSuppressor = null
        try {
            rec?.stop()
            rec?.release()
        } catch (_: Exception) {
        }
        if (thread != null && thread != Thread.currentThread()) {
            try {
                thread.join(500)
            } catch (_: Exception) {
            }
        }
    }

    private fun onWakeDetected() {
        Log.i(TAG, "Wake detected for \"$wakePhrase\" — activating floating overlay & chime")
        playWakeFeedback()
        // Panel 2: Activation ("Hey Lite · Listening..." + expanding neon rings!)
        visualOverlay?.showState(
            WakeVisualOverlay.UiState.ACTIVATING,
            title = wakePhrase,
            body = "Listening..."
        )
        updateOngoingNotification("Listening for command…")
        emitState("listening", "Listening…")
        // Delay command capture by 220 ms so the chime finishes cleanly, then transition to Panel 4!
        scheduler?.schedule({
            if (!running.get()) {
                wakePending.set(false)
                return@schedule
            }
            synchronized(captureLock) {
                captureBuffer.reset()
            }
            captureStartedAt = System.currentTimeMillis()
            lastVoiceAt = captureStartedAt
            heardSpeech = false
            consecutiveSpeechFrames = 0
            maxCaptureRms = 0.0
            capturing.set(true)
            visualOverlay?.showState(WakeVisualOverlay.UiState.LISTENING, title = "Listening...")
        }, 220, TimeUnit.MILLISECONDS)
    }

    private fun playWakeFeedback() {
        try {
            val tg = ToneGenerator(AudioManager.STREAM_NOTIFICATION, 75)
            tg.startTone(ToneGenerator.TONE_PROP_BEEP, 120)
            scheduler?.schedule({ tg.release() }, 200, TimeUnit.MILLISECONDS)
        } catch (_: Exception) {
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as VibratorManager
                vm.defaultVibrator.vibrate(
                    VibrationEffect.createOneShot(60, VibrationEffect.DEFAULT_AMPLITUDE)
                )
            } else {
                @Suppress("DEPRECATION")
                val v = getSystemService(Context.VIBRATOR_SERVICE) as Vibrator
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                    v.vibrate(VibrationEffect.createOneShot(60, VibrationEffect.DEFAULT_AMPLITUDE))
                } else {
                    @Suppress("DEPRECATION")
                    v.vibrate(60)
                }
            }
        } catch (_: Exception) {
        }
    }

    private fun handleCapturedCommand(pcmBytes: ByteArray, heardSpeech: Boolean) {
        try {
            resetWakeWindow()
            if (!heardSpeech || pcmBytes.size < SAMPLE_RATE) {
                Log.i(TAG, "Skipping STT (heardSpeech=$heardSpeech bytes=${pcmBytes.size})")
                visualOverlay?.showState(
                    WakeVisualOverlay.UiState.ACTIVATING,
                    title = wakePhrase,
                    body = "Didn't catch that",
                    autoCollapseMs = 1800
                )
                restoreListeningState()
                return
            }
            // Panel 5: Compact Processing Pill ("Thinking..." + 3-dot pulse)
            visualOverlay?.showState(WakeVisualOverlay.UiState.PROCESSING, title = "Thinking...")
            updateOngoingNotification("Transcribing command…")
            emitState("processing", "Transcribing locally…")

            val wav = encodeWav(pcmBytes, SAMPLE_RATE, 1)
            val rawTranscript = transcribeWav(wav)?.trim().orEmpty()
            Log.i(TAG, "Whisper transcript: \"$rawTranscript\"")
            val cleaned = stripWakePhrase(rawTranscript)
            if (cleaned.isEmpty() || cleaned.length < 2) {
                visualOverlay?.showState(
                    WakeVisualOverlay.UiState.ACTIVATING,
                    title = wakePhrase,
                    body = "Didn't catch a command",
                    autoCollapseMs = 2000
                )
                restoreListeningState()
                return
            }

            visualOverlay?.showState(WakeVisualOverlay.UiState.PROCESSING, title = cleaned)
            updateOngoingNotification("Running: $cleaned")
            emitState("bg_transcript", cleaned)
            emitState("processing", "Running: $cleaned")
            executeHubChat(cleaned)
        } catch (e: Exception) {
            Log.w(TAG, "Command pipeline failed: ${e.message}")
            visualOverlay?.showState(
                WakeVisualOverlay.UiState.RESPONDING,
                title = "Voice error",
                body = e.message ?: "Command failed",
                autoCollapseMs = 3500
            )
            postReplyNotification("Lite Agent Voice Error", e.message ?: "Command failed")
        } finally {
            wakePending.set(false)
            restoreListeningState()
        }
    }

    private fun transcribeWav(wavBytes: ByteArray): String? {
        val client = httpClient ?: return null
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart(
                "file",
                "bg_command.wav",
                wavBytes.toRequestBody("audio/wav".toMediaType())
            )
            .build()
        val req = Request.Builder()
            .url("$baseUrl/api/v1/voice/transcribe")
            .header("Authorization", "Bearer $apiToken")
            .header("ngrok-skip-browser-warning", "true")
            .post(body)
            .build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw RuntimeException("STT HTTP ${resp.code}")
            }
            val json = JSONObject(resp.body?.string() ?: "{}")
            return json.optString("text", "")
        }
    }

    private fun executeHubChat(prompt: String) {
        val client = httpClient ?: return
        val payload = JSONObject().put("prompt", prompt)
        lastSessionId?.let { if (it.isNotBlank()) payload.put("session_id", it) }

        val req = Request.Builder()
            .url("$baseUrl/api/v1/chat/stream")
            .header("Authorization", "Bearer $apiToken")
            .header("ngrok-skip-browser-warning", "true")
            .post(payload.toString().toRequestBody("application/json".toMediaType()))
            .build()

        val replyBuf = StringBuilder()
        var needsApproval = false
        var approvalTool = ""

        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) {
                throw RuntimeException("Chat HTTP ${resp.code}")
            }
            val stream = resp.body?.byteStream() ?: return
            BufferedReader(InputStreamReader(stream, Charsets.UTF_8)).use { reader ->
                var currentEvent = "message"
                var line: String?
                while (reader.readLine().also { line = it } != null) {
                    val l = line ?: break
                    if (l.isEmpty()) {
                        currentEvent = "message"
                        continue
                    }
                    if (l.startsWith("event:")) {
                        currentEvent = l.substring(6).trim()
                    } else if (l.startsWith("data:")) {
                        val raw = l.substring(5).trim()
                        val data = try {
                            JSONObject(raw)
                        } catch (_: Exception) {
                            continue
                        }
                        when (currentEvent) {
                            "status" -> {
                                val sid = data.optString("session_id", "")
                                if (sid.isNotBlank()) lastSessionId = sid
                            }
                            "token" -> replyBuf.append(data.optString("delta", ""))
                            "approval_required" -> {
                                needsApproval = true
                                approvalTool = data.optString("tool_name", "tool")
                            }
                            "error" -> {
                                if (replyBuf.isEmpty()) {
                                    replyBuf.append(data.optString("message", "Task failed"))
                                }
                            }
                        }
                    }
                }
            }
        }

        if (needsApproval) {
            val msg = "Approval needed to run $approvalTool. Tap Open to review."
            visualOverlay?.showState(
                WakeVisualOverlay.UiState.RESPONDING,
                title = "Approval required",
                body = msg,
                autoCollapseMs = 8000
            )
            postReplyNotification("Approval Required — $prompt", msg, openApp = true)
            if (ttsEnabled) speak("Approval needed for $approvalTool. Open Lite Agent to confirm.")
            emitState("bg_approval", approvalTool)
            return
        }

        val answer = replyBuf.toString().trim()
            .replace(Regex("```[\\s\\S]*?```"), " Code block available in chat. ")
            .replace(Regex("[#*_`>~]"), "")
            .trim()
        val display = answer.ifEmpty { "Done." }
        // Panel 6: Glassmorphism Response Card with Copy, Speak, Share, Expand!
        visualOverlay?.showState(
            WakeVisualOverlay.UiState.RESPONDING,
            title = prompt,
            body = display,
            autoCollapseMs = 0L
        )
        postReplyNotification(prompt, display.take(400), openApp = false)
        if (ttsEnabled) speak(display.take(500))
        emitState("bg_reply", lastSessionId.orEmpty())
    }

    private fun attachTtsListener() {
        tts?.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(utteranceId: String?) {
                isSpeaking.set(true)
                visualOverlay?.setSpeaking(true)
            }

            override fun onDone(utteranceId: String?) {
                isSpeaking.set(false)
                visualOverlay?.setSpeaking(false)
                ttsCooldownUntilMs = System.currentTimeMillis() + TTS_COOLDOWN_MS
                resetWakeWindow()
            }

            @Deprecated("Deprecated in Java")
            override fun onError(utteranceId: String?) {
                isSpeaking.set(false)
                visualOverlay?.setSpeaking(false)
                ttsCooldownUntilMs = System.currentTimeMillis() + TTS_COOLDOWN_MS
                resetWakeWindow()
            }
        })
    }

    private fun speak(text: String) {
        if (text.isBlank()) return
        // Pre-arm echo guard before TTS even emits audio so frame 0 is never captured.
        isSpeaking.set(true)
        ttsCooldownUntilMs = System.currentTimeMillis() + TTS_COOLDOWN_MS
        if (ttsReady && tts != null) {
            attachTtsListener()
            tts?.setSpeechRate(speechSpeed)
            tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, "liteagent-bg-${System.nanoTime()}")
            return
        }
        pendingSpeak = text
        tts = TextToSpeech(applicationContext) { status ->
            if (status == TextToSpeech.SUCCESS) {
                ttsReady = true
                attachTtsListener()
                try {
                    tts?.language = Locale.getDefault()
                    tts?.setSpeechRate(speechSpeed)
                } catch (_: Exception) {
                }
                pendingSpeak?.let {
                    pendingSpeak = null
                    tts?.speak(it, TextToSpeech.QUEUE_FLUSH, null, "liteagent-bg-${System.nanoTime()}")
                }
            } else {
                isSpeaking.set(false)
            }
        }
    }

    private fun resetWakeWindow() {
        try {
            if (wsReady.get()) ws?.send("{\"type\":\"reset\"}")
        } catch (_: Exception) {
        }
    }

    private fun restoreListeningState() {
        if (!running.get()) return
        if (wsReady.get()) {
            updateOngoingNotification("Listening for \"$wakePhrase\"")
            emitState("active", "Wake word active: \"$wakePhrase\" (background)")
        }
    }

    private fun stripWakePhrase(raw: String): String {
        val text = raw.trim()
        if (text.isEmpty()) return ""
        val escaped = Regex.escape(wakePhrase).replace("\\ ", "[\\s,]+")
        val regex = Regex(
            "^\\s*(?:$escaped|hey[\\s,]+lite|hey[\\s,]+light|hi[\\s,]+lite|ok(?:ay)?[\\s,]+lite)[\\s,.:;!?-]*",
            RegexOption.IGNORE_CASE
        )
        return text.replaceFirst(regex, "").trim()
    }

    private fun computeRms(pcm: ByteArray, length: Int): Double {
        val samples = length / 2
        if (samples == 0) return 0.0
        var sumSq = 0.0
        var i = 0
        while (i + 1 < length) {
            val lo = pcm[i].toInt() and 0xFF
            val hi = pcm[i + 1].toInt()
            val sample = ((hi shl 8) or lo).toShort() / 32768.0
            sumSq += sample * sample
            i += 2
        }
        return sqrt(sumSq / samples)
    }

    private fun encodeWav(pcm: ByteArray, sampleRate: Int, channels: Int): ByteArray {
        val byteRate = sampleRate * channels * 2
        val header = ByteBuffer.allocate(44).order(ByteOrder.LITTLE_ENDIAN)
        header.put('R'.code.toByte()).put('I'.code.toByte()).put('F'.code.toByte()).put('F'.code.toByte())
        header.putInt(36 + pcm.size)
        header.put('W'.code.toByte()).put('A'.code.toByte()).put('V'.code.toByte()).put('E'.code.toByte())
        header.put('f'.code.toByte()).put('m'.code.toByte()).put('t'.code.toByte()).put(' '.code.toByte())
        header.putInt(16)
        header.putShort(1.toShort())
        header.putShort(channels.toShort())
        header.putInt(sampleRate)
        header.putInt(byteRate)
        header.putShort((channels * 2).toShort())
        header.putShort(16.toShort())
        header.put('d'.code.toByte()).put('a'.code.toByte()).put('t'.code.toByte()).put('a'.code.toByte())
        header.putInt(pcm.size)
        return header.array() + pcm
    }

    private fun emitState(state: String, message: String) {
        lastState = state
        lastMessage = message
        eventListener?.invoke(state, message)
    }

    override fun onConfigurationChanged(newConfig: android.content.res.Configuration) {
        super.onConfigurationChanged(newConfig)
        visualOverlay?.onConfigurationChanged()
    }

    private fun stopServiceCleanly(reason: String) {
        running.set(false)
        isRunning = false
        capturing.set(false)
        wakePending.set(false)
        isSpeaking.set(false)
        visualOverlay?.removeAll()
        disconnectWebSocket()
        stopAudioCaptureLoop()
        releaseWakeLock()
        try {
            tts?.stop()
            tts?.shutdown()
        } catch (_: Exception) {
        }
        tts = null
        ttsReady = false
        emitState("stopped", reason)
        try {
            stopForeground(STOP_FOREGROUND_REMOVE)
        } catch (_: Exception) {
        }
        stopSelf()
    }

    override fun onDestroy() {
        running.set(false)
        isRunning = false
        capturing.set(false)
        wakePending.set(false)
        isSpeaking.set(false)
        visualOverlay?.removeAll()
        visualOverlay = null
        disconnectWebSocket()
        stopAudioCaptureLoop()
        releaseWakeLock()
        try {
            tts?.stop()
            tts?.shutdown()
        } catch (_: Exception) {
        }
        tts = null
        scheduler?.shutdownNow()
        scheduler = null
        emitState("stopped", "")
        super.onDestroy()
    }
}
