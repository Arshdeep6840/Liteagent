package com.example.liteagent_app

import android.animation.ValueAnimator
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.PixelFormat
import android.graphics.Shader
import android.graphics.drawable.GradientDrawable
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.provider.Settings
import android.text.TextUtils
import android.util.TypedValue
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.WindowManager
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import kotlin.math.abs
import kotlin.math.sin

/**
 * Gemini-style floating LiteAgent assistant overlay (`TYPE_APPLICATION_OVERLAY`).
 *
 * Implements the exact 6-state glassmorphism UX from the reference design:
 *   - IDLE: Compact draggable glowing purple/blue/cyan robot button snapped to screen edge
 *   - ACTIVATING: Expanding neon rings around robot + compact "Hey Lite · Listening..." pill
 *   - OPTIONS: Glass popup with robot mascot, "How can I help you?", Chat / Voice / Settings
 *   - LISTENING: Glass voice card with animated multi-color gradient waveform + Mute + Close
 *   - PROCESSING: Compact horizontal pill with robot + transcript/"Thinking..." + 3-dot animation
 *   - RESPONDING / EXPANDED: Glass response card with Expand/Collapse, Scroll, Copy, TTS, Share
 *
 * Remembers the floating button's last edge/position across app restarts and safely
 * clamps away from status bar & system navigation bars.
 */
class WakeVisualOverlay(
    private val context: Context,
    private val onStartVoice: () -> Unit,
    private val onFinishVoiceEarly: () -> Unit,
    private val onMuteToggle: () -> Boolean,
    private val onTypeSubmit: (String) -> Unit,
    private val onSpeakText: (String) -> Unit,
    private val onStopSpeaking: () -> Unit,
    private val onOpenApp: () -> Unit,
    private val onOpenSettings: () -> Unit,
    private val onCancelActive: () -> Unit,
) {
    enum class UiState { IDLE, ACTIVATING, OPTIONS, LISTENING, PROCESSING, RESPONDING, EXPANDED }

    companion object {
        private const val PREFS = "liteagent_overlay_pos"
        private const val KEY_SIDE_RIGHT = "side_right"
        private const val KEY_POS_Y = "pos_y"
    }

    private val mainHandler = Handler(Looper.getMainLooper())
    private val wm = context.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    // Two independent overlay windows so the draggable robot button ALWAYS stays
    // cleanly edge-snapped while the glassmorphism popup positions smartly above it!
    private var bubbleView: FrameLayout? = null
    private var bubbleRobot: LiteAgentRobotView? = null
    private var bubbleParams: WindowManager.LayoutParams? = null

    private var popupView: LinearLayout? = null
    private var popupParams: WindowManager.LayoutParams? = null

    private var waveBars: List<View> = emptyList()
    private var waveAnim: ValueAnimator? = null
    private var dotsAnim: ValueAnimator? = null
    private var dotViews: List<View> = emptyList()
    private var liveLevel = 0f
    private var currentState = UiState.IDLE
    private var currentResponse = ""
    private var currentPrompt = ""
    private var isMuted = false
    private var isTyping = false
    private var isSpeaking = false
    private var autoCollapseRunnable: Runnable? = null

    fun canShow(): Boolean =
        Build.VERSION.SDK_INT < Build.VERSION_CODES.M || Settings.canDrawOverlays(context)

    /** Show the persistent draggable floating robot button (IDLE state). */
    fun ensureBubbleShown() {
        mainHandler.post {
            if (!canShow()) return@post
            if (bubbleView == null) attachBubble()
            bubbleRobot?.ringActive = (currentState == UiState.ACTIVATING || currentState == UiState.LISTENING)
        }
    }

    /** Hide both bubble and popup completely (e.g., when user disables background mode). */
    fun removeAll() {
        mainHandler.post {
            cancelAutoCollapse()
            stopWaveAnim()
            stopDotsAnim()
            removePopupInternal()
            removeBubbleInternal()
        }
    }

    /** Re-clamp bubble & popup cleanly after screen rotation or resolution change. */
    fun onConfigurationChanged() {
        mainHandler.post {
            val bp = bubbleParams ?: return@post
            val bv = bubbleView ?: return@post
            val dm = context.resources.displayMetrics
            bp.y = bp.y.coerceIn(dp(64), (dm.heightPixels - dp(120)).coerceAtLeast(dp(80)))
            try {
                wm.updateViewLayout(bv, bp)
            } catch (_: Exception) {
            }
            if (popupView != null) positionPopupRelativeToBubble()
        }
    }

    /** Transition to a specific overlay state with optional transcript / response / auto-collapse. */
    fun showState(
        state: UiState,
        title: String = "",
        body: String = "",
        autoCollapseMs: Long = 0L,
    ) {
        mainHandler.post {
            if (!canShow()) return@post
            cancelAutoCollapse()
            if (bubbleView == null) attachBubble()

            currentState = state
            bubbleRobot?.ringActive = (state == UiState.ACTIVATING || state == UiState.LISTENING)
            stopWaveAnim()
            stopDotsAnim()

            when (state) {
                UiState.IDLE -> {
                    isTyping = false
                    removePopupInternal()
                }
                UiState.ACTIVATING -> {
                    isTyping = false
                    renderActivatingPill(title.ifBlank { "Hey Lite" }, body.ifBlank { "Listening..." })
                }
                UiState.OPTIONS -> {
                    isTyping = false
                    renderOptionsPanel()
                }
                UiState.LISTENING -> {
                    isTyping = false
                    renderVoiceModeCard(title.ifBlank { if (isMuted) "Muted" else "Listening..." })
                }
                UiState.PROCESSING -> {
                    isTyping = false
                    currentPrompt = title.ifBlank { body.ifBlank { "Thinking..." } }
                    renderProcessingPill(currentPrompt)
                }
                UiState.RESPONDING -> {
                    isTyping = false
                    currentResponse = body
                    if (title.isNotBlank()) currentPrompt = title
                    renderResponseCard(expanded = false)
                }
                UiState.EXPANDED -> {
                    isTyping = false
                    if (body.isNotBlank()) currentResponse = body
                    renderResponseCard(expanded = true)
                }
            }

            if (autoCollapseMs > 0L && !isTyping && state != UiState.IDLE) {
                val r = Runnable { showState(UiState.IDLE) }
                autoCollapseRunnable = r
                mainHandler.postDelayed(r, autoCollapseMs)
            }
        }
    }

    fun setSpeaking(speaking: Boolean) {
        mainHandler.post {
            isSpeaking = speaking
            if (currentState == UiState.RESPONDING || currentState == UiState.EXPANDED) {
                renderResponseCard(expanded = currentState == UiState.EXPANDED)
            }
        }
    }

    fun updateLevel(level: Float) {
        liveLevel = level.coerceIn(0f, 1f)
    }

    fun collapseToIdle(delayMs: Long = 0L) {
        mainHandler.post {
            cancelAutoCollapse()
            if (isTyping) return@post
            if (delayMs <= 0L) {
                showState(UiState.IDLE)
            } else {
                val r = Runnable { showState(UiState.IDLE) }
                autoCollapseRunnable = r
                mainHandler.postDelayed(r, delayMs)
            }
        }
    }

    private fun cancelAutoCollapse() {
        autoCollapseRunnable?.let { mainHandler.removeCallbacks(it) }
        autoCollapseRunnable = null
    }

    private fun dp(value: Int): Int = TypedValue.applyDimension(
        TypedValue.COMPLEX_UNIT_DIP,
        value.toFloat(),
        context.resources.displayMetrics
    ).toInt()

    private fun overlayWindowType(): Int = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
        WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY
    } else {
        @Suppress("DEPRECATION")
        WindowManager.LayoutParams.TYPE_PHONE
    }

    /** Translucent lavender-blue-cyan glassmorphism card background matching reference! */
    private fun glassCardDrawable(cornerDp: Int = 26): GradientDrawable {
        return GradientDrawable(
            GradientDrawable.Orientation.TL_BR,
            intArrayOf(
                Color.parseColor("#EBF1F5FF"),
                Color.parseColor("#E8E6E9FF"),
                Color.parseColor("#E6DFF4FF")
            )
        ).apply {
            shape = GradientDrawable.RECTANGLE
            cornerRadius = dp(cornerDp).toFloat()
            setStroke(dp(1), Color.parseColor("#B3A5B4FC"))
        }
    }

    private fun attachBubble() {
        val dm = context.resources.displayMetrics
        val sideRight = prefs.getBoolean(KEY_SIDE_RIGHT, true)
        val savedY = prefs.getInt(KEY_POS_Y, dp(160))
            .coerceIn(dp(64), (dm.heightPixels - dp(140)).coerceAtLeast(dp(80)))

        val sizePx = dp(68)
        val container = FrameLayout(context)
        val robot = LiteAgentRobotView(context, showHalo = true, showRings = false)
        container.addView(robot, FrameLayout.LayoutParams(sizePx, sizePx))

        val params = WindowManager.LayoutParams(
            sizePx,
            sizePx,
            overlayWindowType(),
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = (if (sideRight) Gravity.END else Gravity.START) or Gravity.BOTTOM
            x = dp(10)
            y = savedY
        }

        // Smooth drag + snap-to-nearest-edge + tap detection
        var downX = 0f
        var downY = 0f
        var startX = 0
        var startY = 0
        var isRight = sideRight
        var moved = false

        container.setOnTouchListener { _, ev ->
            val p = bubbleParams ?: return@setOnTouchListener false
            when (ev.action) {
                MotionEvent.ACTION_DOWN -> {
                    downX = ev.rawX
                    downY = ev.rawY
                    startX = p.x
                    startY = p.y
                    moved = false
                    true
                }
                MotionEvent.ACTION_MOVE -> {
                    val dx = ev.rawX - downX
                    val dy = downY - ev.rawY
                    if (abs(dx) > dp(6) || abs(dy) > dp(6)) moved = true
                    if (moved) {
                        p.y = (startY + dy.toInt()).coerceIn(dp(56), dm.heightPixels - dp(110))
                        p.x = (if (isRight) startX - dx.toInt() else startX + dx.toInt())
                            .coerceIn(0, dm.widthPixels - sizePx)
                        try {
                            wm.updateViewLayout(container, p)
                        } catch (_: Exception) {
                        }
                        if (popupView != null) positionPopupRelativeToBubble()
                    }
                    true
                }
                MotionEvent.ACTION_UP -> {
                    if (!moved) {
                        onBubbleTapped()
                    } else {
                        // Snap to nearest horizontal edge & persist position
                        isRight = ev.rawX >= dm.widthPixels / 2f
                        p.gravity = (if (isRight) Gravity.END else Gravity.START) or Gravity.BOTTOM
                        p.x = dp(10)
                        prefs.edit()
                            .putBoolean(KEY_SIDE_RIGHT, isRight)
                            .putInt(KEY_POS_Y, p.y)
                            .apply()
                        try {
                            wm.updateViewLayout(container, p)
                        } catch (_: Exception) {
                        }
                        if (popupView != null) positionPopupRelativeToBubble()
                    }
                    true
                }
                else -> false
            }
        }

        try {
            wm.addView(container, params)
            bubbleView = container
            bubbleRobot = robot
            bubbleParams = params
        } catch (_: Exception) {
            bubbleView = null
        }
    }

    private fun onBubbleTapped() {
        when (currentState) {
            UiState.IDLE -> showState(UiState.OPTIONS)
            UiState.OPTIONS, UiState.RESPONDING, UiState.EXPANDED -> showState(UiState.IDLE)
            UiState.LISTENING, UiState.ACTIVATING -> onFinishVoiceEarly()
            UiState.PROCESSING -> {
                onCancelActive()
                showState(UiState.IDLE)
            }
        }
    }

    private fun showPopupContainer(content: View, widthDp: Int = 308, focusable: Boolean = false) {
        removePopupInternal()
        val dm = context.resources.displayMetrics
        val maxW = minOf(dp(widthDp), dm.widthPixels - dp(28))

        val wrapper = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            alpha = 0f
            translationY = dp(14).toFloat()
            addView(content)
        }

        val flags = (if (focusable) 0 else WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE) or
            WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
            WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON

        val bp = bubbleParams
        val params = WindowManager.LayoutParams(
            maxW,
            WindowManager.LayoutParams.WRAP_CONTENT,
            overlayWindowType(),
            flags,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.CENTER_HORIZONTAL or Gravity.BOTTOM
            y = ((bp?.y ?: dp(140)) + dp(78))
                .coerceIn(dp(110), (dm.heightPixels - dp(260)).coerceAtLeast(dp(140)))
        }

        try {
            wm.addView(wrapper, params)
            popupView = wrapper
            popupParams = params
            wrapper.animate()
                .alpha(1f)
                .translationY(0f)
                .setDuration(220)
                .start()
        } catch (_: Exception) {
            popupView = null
        }
    }

    private fun positionPopupRelativeToBubble() {
        val pv = popupView ?: return
        val pp = popupParams ?: return
        val bp = bubbleParams ?: return
        val dm = context.resources.displayMetrics
        pp.y = (bp.y + dp(78)).coerceIn(dp(100), (dm.heightPixels - dp(260)).coerceAtLeast(dp(130)))
        try {
            wm.updateViewLayout(pv, pp)
        } catch (_: Exception) {
        }
    }

    private fun removePopupInternal() {
        isTyping = false
        hideKeyboard()
        val v = popupView
        popupView = null
        popupParams = null
        waveBars = emptyList()
        dotViews = emptyList()
        if (v != null) {
            try {
                wm.removeView(v)
            } catch (_: Exception) {
            }
        }
    }

    private fun removeBubbleInternal() {
        val v = bubbleView
        bubbleView = null
        bubbleRobot = null
        bubbleParams = null
        if (v != null) {
            try {
                wm.removeView(v)
            } catch (_: Exception) {
            }
        }
    }

    // ==================== PANEL 2: ACTIVATION ("Hey Lite · Listening...") ====================
    private fun renderActivatingPill(title: String, subtitle: String) {
        val pill = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16), dp(12), dp(18), dp(12))
            elevation = dp(10).toFloat()
            background = glassCardDrawable(22)
        }

        val waveMini = buildMiniWaveBars(5, maxHeightDp = 22)
        pill.addView(waveMini)

        val col = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                marginStart = dp(12)
            }
        }
        col.addView(
            TextView(context).apply {
                text = title
                setTextColor(Color.parseColor("#0F172A"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 15f)
                paint.isFakeBoldText = true
            }
        )
        col.addView(
            TextView(context).apply {
                text = subtitle
                setTextColor(Color.parseColor("#334155"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
            }
        )
        pill.addView(col)
        showPopupContainer(pill, widthDp = 220)
        startWaveAnim(listening = true)
    }

    // ==================== PANEL 3: ASSISTANT WELCOME PANEL (Chat / Voice / Settings) ====================
    private fun renderOptionsPanel() {
        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(20), dp(18), dp(20), dp(18))
            elevation = dp(14).toFloat()
            background = glassCardDrawable(28)
        }

        // Top close icon row
        val header = FrameLayout(context).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        val mascot = LiteAgentRobotView(context, showHalo = false, showRings = false)
        header.addView(
            mascot,
            FrameLayout.LayoutParams(dp(74), dp(74), Gravity.CENTER_HORIZONTAL)
        )
        val close = ImageButton(context).apply {
            setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
            setColorFilter(Color.parseColor("#475569"))
            background = null
            setOnClickListener { showState(UiState.IDLE) }
        }
        header.addView(close, FrameLayout.LayoutParams(dp(34), dp(34), Gravity.END or Gravity.TOP))
        card.addView(header)

        card.addView(
            TextView(context).apply {
                text = "How can I help you?"
                setTextColor(Color.parseColor("#0F172A"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 17f)
                paint.isFakeBoldText = true
                setPadding(0, dp(4), 0, dp(16))
            }
        )

        // Inline Type input row (hidden until user taps Chat!)
        val inputRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            visibility = View.GONE
            setPadding(dp(12), dp(4), dp(6), dp(4))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                bottomMargin = dp(12)
            }
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(999).toFloat()
                setColor(Color.WHITE)
                setStroke(dp(1), Color.parseColor("#60A5FA"))
            }
        }
        val edit = EditText(context).apply {
            hint = "Ask Hey Lite…"
            setHintTextColor(Color.parseColor("#94A3B8"))
            setTextColor(Color.parseColor("#0F172A"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
            background = null
            isSingleLine = true
            imeOptions = EditorInfo.IME_ACTION_SEND
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            setOnEditorActionListener { _, id, _ ->
                if (id == EditorInfo.IME_ACTION_SEND) {
                    val txt = text.toString().trim()
                    if (txt.isNotEmpty()) {
                        isTyping = false
                        hideKeyboard()
                        onTypeSubmit(txt)
                    }
                    true
                } else {
                    false
                }
            }
        }
        val sendBtn = ImageButton(context).apply {
            setImageResource(android.R.drawable.ic_menu_send)
            setColorFilter(Color.WHITE)
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                colors = intArrayOf(Color.parseColor("#3B82F6"), Color.parseColor("#6366F1"))
            }
            val p = dp(8)
            setPadding(p, p, p, p)
            layoutParams = LinearLayout.LayoutParams(dp(34), dp(34))
            setOnClickListener {
                val txt = edit.text.toString().trim()
                if (txt.isNotEmpty()) {
                    isTyping = false
                    hideKeyboard()
                    onTypeSubmit(txt)
                }
            }
        }
        inputRow.addView(edit)
        inputRow.addView(sendBtn)
        card.addView(inputRow)

        // 3 Circular Option Buttons: Chat, Voice, Settings
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        row.addView(
            makeOptionColumn("Chat", android.R.drawable.stat_notify_chat) {
                isTyping = true
                inputRow.visibility = View.VISIBLE
                setPopupFocusable(true)
                edit.requestFocus()
                mainHandler.postDelayed({
                    val imm = context.getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
                    imm?.showSoftInput(edit, InputMethodManager.SHOW_IMPLICIT)
                }, 120)
            }
        )
        row.addView(
            makeOptionColumn("Voice", android.R.drawable.ic_btn_speak_now) {
                onStartVoice()
            }
        )
        row.addView(
            makeOptionColumn("Settings", android.R.drawable.ic_menu_preferences) {
                onOpenSettings()
                showState(UiState.IDLE)
            }
        )
        card.addView(row)
        showPopupContainer(card, widthDp = 296)
    }

    private fun makeOptionColumn(label: String, iconRes: Int, onClick: () -> Unit): LinearLayout {
        return LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            addView(
                FrameLayout(context).apply {
                    layoutParams = LinearLayout.LayoutParams(dp(50), dp(50))
                    background = GradientDrawable().apply {
                        shape = GradientDrawable.OVAL
                        setColor(Color.parseColor("#CCFFFFFF"))
                        setStroke(dp(1), Color.parseColor("#99CBD5E1"))
                    }
                    addView(
                        ImageView(context).apply {
                            setImageResource(iconRes)
                            setColorFilter(Color.parseColor("#1E293B"))
                            layoutParams = FrameLayout.LayoutParams(dp(23), dp(23), Gravity.CENTER)
                        }
                    )
                }
            )
            addView(
                TextView(context).apply {
                    text = label
                    setTextColor(Color.parseColor("#1E293B"))
                    setTextSize(TypedValue.COMPLEX_UNIT_SP, 12.5f)
                    paint.isFakeBoldText = true
                    setPadding(0, dp(6), 0, 0)
                }
            )
            setOnClickListener { onClick() }
        }
    }

    // ==================== PANEL 4: VOICE MODE (Gradient Waveform + Mute + Close) ====================
    private fun renderVoiceModeCard(statusText: String) {
        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_HORIZONTAL
            setPadding(dp(18), dp(14), dp(18), dp(16))
            elevation = dp(14).toFloat()
            background = glassCardDrawable(28)
        }

        val topRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        val muteBtn = ImageButton(context).apply {
            setImageResource(
                if (isMuted) android.R.drawable.ic_lock_silent_mode
                else android.R.drawable.ic_btn_speak_now
            )
            setColorFilter(if (isMuted) Color.parseColor("#DC2626") else Color.parseColor("#1E293B"))
            background = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(Color.parseColor(if (isMuted) "#33EF4444" else "#80FFFFFF"))
            }
            val p = dp(6)
            setPadding(p, p, p, p)
            layoutParams = LinearLayout.LayoutParams(dp(34), dp(34))
            setOnClickListener {
                isMuted = onMuteToggle()
                renderVoiceModeCard(if (isMuted) "Muted" else "Listening...")
            }
        }
        topRow.addView(muteBtn)
        topRow.addView(View(context), LinearLayout.LayoutParams(0, 1, 1f))
        val closeBtn = ImageButton(context).apply {
            setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
            setColorFilter(Color.parseColor("#334155"))
            background = null
            layoutParams = LinearLayout.LayoutParams(dp(34), dp(34))
            setOnClickListener {
                onCancelActive()
                showState(UiState.IDLE)
            }
        }
        topRow.addView(closeBtn)
        card.addView(topRow)

        val wave = buildMiniWaveBars(13, maxHeightDp = 46)
        wave.setPadding(0, dp(6), 0, dp(10))
        wave.setOnClickListener {
            if (isMuted) {
                isMuted = onMuteToggle()
                onStartVoice()
            } else {
                onFinishVoiceEarly()
            }
        }
        card.addView(wave)

        card.addView(
            TextView(context).apply {
                text = statusText
                setTextColor(Color.parseColor("#1E293B"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                paint.isFakeBoldText = true
            }
        )

        showPopupContainer(card, widthDp = 286)
        startWaveAnim(listening = !isMuted)
    }

    private fun buildMiniWaveBars(count: Int, maxHeightDp: Int): LinearLayout {
        val row = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                dp(maxHeightDp + 10)
            )
        }
        val palette = intArrayOf(
            Color.parseColor("#22D3EE"),
            Color.parseColor("#3B82F6"),
            Color.parseColor("#6366F1"),
            Color.parseColor("#A855F7"),
            Color.parseColor("#EC4899"),
        )
        val bars = mutableListOf<View>()
        for (i in 0 until count) {
            val c = palette[(i * palette.size) / count]
            val bar = View(context).apply {
                layoutParams = LinearLayout.LayoutParams(dp(4), dp(10)).apply {
                    marginStart = dp(2)
                    marginEnd = dp(2)
                }
                background = GradientDrawable().apply {
                    shape = GradientDrawable.RECTANGLE
                    cornerRadius = dp(999).toFloat()
                    setColor(c)
                }
            }
            bars.add(bar)
            row.addView(bar)
        }
        waveBars = bars
        return row
    }

    private fun startWaveAnim(listening: Boolean) {
        stopWaveAnim()
        if (!listening || waveBars.isEmpty()) return
        waveAnim = ValueAnimator.ofFloat(0f, (Math.PI * 2).toFloat()).apply {
            duration = 950L
            repeatCount = ValueAnimator.INFINITE
            addUpdateListener { anim ->
                val t = anim.animatedValue as Float
                val n = waveBars.size
                waveBars.forEachIndexed { idx, bar ->
                    val norm = (idx - (n - 1) / 2f) / (n / 2f)
                    val env = (1f - norm * norm * 0.72f).coerceAtLeast(0.22f)
                    val wobble = 0.45f + 0.55f * abs(sin((t + idx * 0.65f).toDouble()).toFloat())
                    val amp = (0.35f + liveLevel * 0.65f) * env * wobble
                    val hDp = (8 + (amp * (if (n > 8) 38f else 16f))).toInt()
                    val lp = bar.layoutParams
                    lp.height = dp(hDp)
                    bar.layoutParams = lp
                }
                liveLevel *= 0.88f
            }
            start()
        }
    }

    private fun stopWaveAnim() {
        waveAnim?.cancel()
        waveAnim = null
    }

    // ==================== PANEL 5: PROCESSING (Compact Pill + 3 Dots) ====================
    private fun renderProcessingPill(text: String) {
        val pill = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(12), dp(10), dp(16), dp(10))
            elevation = dp(12).toFloat()
            background = glassCardDrawable(999)
        }
        pill.addView(
            LiteAgentRobotView(context, showHalo = false, showRings = false),
            LinearLayout.LayoutParams(dp(42), dp(42)).apply { marginEnd = dp(10) }
        )
        pill.addView(
            TextView(context).apply {
                this.text = text
                setTextColor(Color.parseColor("#0F172A"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
                paint.isFakeBoldText = true
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
        )

        val dotsRow = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(8), 0, 0, 0)
        }
        val dots = mutableListOf<View>()
        repeat(3) {
            val d = View(context).apply {
                layoutParams = LinearLayout.LayoutParams(dp(6), dp(6)).apply { marginEnd = dp(3) }
                background = GradientDrawable().apply {
                    shape = GradientDrawable.OVAL
                    setColor(Color.parseColor("#4F46E5"))
                }
            }
            dots.add(d)
            dotsRow.addView(d)
        }
        dotViews = dots
        pill.addView(dotsRow)

        showPopupContainer(pill, widthDp = 304)
        startDotsAnim()
    }

    private fun startDotsAnim() {
        stopDotsAnim()
        dotsAnim = ValueAnimator.ofFloat(0f, (Math.PI * 2).toFloat()).apply {
            duration = 1000L
            repeatCount = ValueAnimator.INFINITE
            addUpdateListener { anim ->
                val t = anim.animatedValue as Float
                dotViews.forEachIndexed { idx, v ->
                    v.alpha = 0.25f + 0.75f * abs(sin((t + idx * 0.9f).toDouble()).toFloat())
                }
            }
            start()
        }
    }

    private fun stopDotsAnim() {
        dotsAnim?.cancel()
        dotsAnim = null
    }

    // ==================== PANEL 6: RESPONSE CARD (Scrollable + Expand/Copy/TTS/Share) ====================
    private fun renderResponseCard(expanded: Boolean) {
        val card = LinearLayout(context).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(14), dp(16), dp(14))
            elevation = dp(14).toFloat()
            background = glassCardDrawable(26)
        }

        // Top row: LiteAgent robot badge + title + Expand/Collapse + Close
        val header = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        header.addView(
            LiteAgentRobotView(context, showHalo = false, showRings = false),
            LinearLayout.LayoutParams(dp(28), dp(28)).apply { marginEnd = dp(8) }
        )
        header.addView(
            TextView(context).apply {
                text = if (currentPrompt.isNotBlank()) currentPrompt else "LiteAgent"
                setTextColor(Color.parseColor("#0F172A"))
                setTextSize(TypedValue.COMPLEX_UNIT_SP, 14f)
                paint.isFakeBoldText = true
                maxLines = 1
                ellipsize = TextUtils.TruncateAt.END
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            }
        )
        header.addView(
            ImageButton(context).apply {
                setImageResource(
                    if (expanded) android.R.drawable.arrow_down_float
                    else android.R.drawable.arrow_up_float
                )
                setColorFilter(Color.parseColor("#334155"))
                background = null
                layoutParams = LinearLayout.LayoutParams(dp(30), dp(30))
                setOnClickListener {
                    showState(if (expanded) UiState.RESPONDING else UiState.EXPANDED)
                }
            }
        )
        header.addView(
            ImageButton(context).apply {
                setImageResource(android.R.drawable.ic_menu_close_clear_cancel)
                setColorFilter(Color.parseColor("#334155"))
                background = null
                layoutParams = LinearLayout.LayoutParams(dp(30), dp(30))
                setOnClickListener {
                    onStopSpeaking()
                    showState(UiState.IDLE)
                }
            }
        )
        card.addView(header)

        // Scrollable response body
        val scroll = ScrollView(context).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                topMargin = dp(8)
                bottomMargin = dp(12)
            }
        }
        val bodyView = TextView(context).apply {
            text = currentResponse.ifBlank { "Done." }
            setTextColor(Color.parseColor("#1E293B"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 13.5f)
            setLineSpacing(dp(2).toFloat(), 1.1f)
            maxLines = if (expanded) 16 else 5
            ellipsize = TextUtils.TruncateAt.END
            autoLinkMask = android.text.util.Linkify.WEB_URLS
            setLinkTextColor(Color.parseColor("#2563EB"))
        }
        scroll.addView(bodyView)
        card.addView(scroll)

        // Action pills: Copy, Speak/Stop, Share, Open Chat
        val actions = LinearLayout(context).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        actions.addView(
            makePillAction("Copy") {
                val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
                cm.setPrimaryClip(ClipData.newPlainText("LiteAgent", currentResponse))
                Toast.makeText(context, "Copied", Toast.LENGTH_SHORT).show()
            }
        )
        actions.addView(
            makePillAction(if (isSpeaking) "Stop" else "Speak") {
                if (isSpeaking) {
                    onStopSpeaking()
                } else {
                    onSpeakText(currentResponse)
                }
            }
        )
        actions.addView(
            makePillAction("Share") {
                val share = Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_TEXT, currentResponse)
                }
                val chooser = Intent.createChooser(share, "Share via LiteAgent")
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                try {
                    context.startActivity(chooser)
                } catch (_: Exception) {
                }
            }
        )
        actions.addView(
            makePillAction("Open") {
                onOpenApp()
                showState(UiState.IDLE)
            }
        )
        card.addView(actions)

        showPopupContainer(card, widthDp = if (expanded) 332 else 308)
    }

    private fun makePillAction(label: String, onClick: () -> Unit): TextView {
        return TextView(context).apply {
            text = label
            setTextColor(Color.parseColor("#1E293B"))
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 12f)
            paint.isFakeBoldText = true
            setPadding(dp(12), dp(7), dp(12), dp(7))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                marginEnd = dp(6)
            }
            background = GradientDrawable().apply {
                shape = GradientDrawable.RECTANGLE
                cornerRadius = dp(999).toFloat()
                setColor(Color.parseColor("#CCFFFFFF"))
                setStroke(dp(1), Color.parseColor("#99CBD5E1"))
            }
            setOnClickListener { onClick() }
        }
    }

    private fun setPopupFocusable(focusable: Boolean) {
        val pv = popupView ?: return
        val pp = popupParams ?: return
        pp.flags = if (focusable) {
            pp.flags and WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE.inv()
        } else {
            pp.flags or WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
        }
        try {
            wm.updateViewLayout(pv, pp)
        } catch (_: Exception) {
        }
    }

    private fun hideKeyboard() {
        val imm = context.getSystemService(Context.INPUT_METHOD_SERVICE) as? InputMethodManager
        popupView?.windowToken?.let { imm?.hideSoftInputFromWindow(it, 0) }
    }
}
