package com.example.liteagent_app

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.view.View
import android.view.animation.AccelerateDecelerateInterpolator
import kotlin.math.min
import kotlin.math.sin

/**
 * Custom original LiteAgent robot mascot & neon halo View.
 *
 * Matches the glossy purple/blue/cyan floating orb button with a cute white
 * rounded robot head, dark navy visor, glowing pill eyes, side ear cups, and
 * antenna — zero external bitmaps, crisp at every DPI.
 */
class LiteAgentRobotView(
    context: Context,
    private val showHalo: Boolean = true,
    private val showRings: Boolean = false,
) : View(context) {

    var ringActive: Boolean = showRings
        set(value) {
            field = value
            invalidate()
        }

    var glowTint: Int = Color.parseColor("#6366F1")
        set(value) {
            field = value
            invalidate()
        }

    var animateBreathing: Boolean = true
        set(value) {
            field = value
            if (value) startAnim() else stopAnim()
        }

    private var phase = 0f
    private var animator: ValueAnimator? = null
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val strokePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
    }

    init {
        if (animateBreathing) startAnim()
    }

    private fun startAnim() {
        if (animator?.isRunning == true) return
        animator = ValueAnimator.ofFloat(0f, (Math.PI * 2).toFloat()).apply {
            duration = 3200L
            repeatCount = ValueAnimator.INFINITE
            interpolator = AccelerateDecelerateInterpolator()
            addUpdateListener {
                phase = it.animatedValue as Float
                invalidate()
            }
            start()
        }
    }

    private fun stopAnim() {
        animator?.cancel()
        animator = null
    }

    override fun onAttachedToWindow() {
        super.onAttachedToWindow()
        if (animateBreathing) startAnim()
    }

    override fun onDetachedFromWindow() {
        stopAnim()
        super.onDetachedFromWindow()
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        val cx = width / 2f
        val cy = height / 2f
        val base = min(width, height).toFloat()
        val bodyRadius = if (showHalo) base * 0.30f else base * 0.44f
        val breathe = 1f + sin(phase.toDouble()).toFloat() * 0.03f

        if (showHalo) {
            // Soft outer neon purple/blue/cyan glow
            paint.shader = RadialGradient(
                cx,
                cy,
                base * 0.50f,
                intArrayOf(
                    Color.argb(180, 124, 58, 237),
                    Color.argb(120, 56, 189, 248),
                    Color.argb(0, 56, 189, 248)
                ),
                floatArrayOf(0.35f, 0.72f, 1f),
                Shader.TileMode.CLAMP
            )
            canvas.drawCircle(cx, cy, base * 0.50f, paint)
            paint.shader = null

            // Optional expanding activation rings
            if (ringActive) {
                for (i in 0..2) {
                    val prog = ((phase / (Math.PI * 2).toFloat()) + i / 3f) % 1f
                    val r = bodyRadius * (1.08f + prog * 0.72f)
                    val alpha = ((1f - prog) * 185f).toInt().coerceIn(0, 255)
                    strokePaint.strokeWidth = base * 0.018f
                    strokePaint.color = if (i % 2 == 0) {
                        Color.argb(alpha, 56, 189, 248)
                    } else {
                        Color.argb(alpha, 168, 85, 247)
                    }
                    canvas.drawCircle(cx, cy, r, strokePaint)
                }
            }

            // Gradient circular button rim (purple -> electric blue -> cyan)
            paint.shader = LinearGradient(
                cx - bodyRadius,
                cy - bodyRadius,
                cx + bodyRadius,
                cy + bodyRadius,
                intArrayOf(
                    Color.parseColor("#8B5CF6"),
                    Color.parseColor("#3B82F6"),
                    Color.parseColor("#22D3EE")
                ),
                null,
                Shader.TileMode.CLAMP
            )
            canvas.drawCircle(cx, cy, bodyRadius * 1.12f * breathe, paint)
            paint.shader = null
        }

        // Draw custom LiteAgent robot mascot head centered at (cx, cy)
        val r = bodyRadius * 0.86f
        val headCy = cy + r * 0.08f

        // Antenna stem & glowing cyan orb tip
        strokePaint.strokeWidth = r * 0.14f
        strokePaint.strokeCap = Paint.Cap.ROUND
        strokePaint.color = Color.parseColor("#93C5FD")
        canvas.drawLine(cx, headCy - r * 0.72f, cx, headCy - r * 1.08f, strokePaint)
        paint.color = Color.parseColor("#38BDF8")
        canvas.drawCircle(cx, headCy - r * 1.14f, r * 0.17f, paint)
        paint.color = Color.WHITE
        canvas.drawCircle(cx - r * 0.04f, headCy - r * 1.18f, r * 0.06f, paint)

        // Side ear cups (electric blue)
        paint.color = Color.parseColor("#3B82F6")
        val earW = r * 0.22f
        val earH = r * 0.44f
        canvas.drawRoundRect(
            RectF(cx - r * 1.02f, headCy - earH / 2f, cx - r * 1.02f + earW, headCy + earH / 2f),
            earW / 2f,
            earW / 2f,
            paint
        )
        canvas.drawRoundRect(
            RectF(cx + r * 1.02f - earW, headCy - earH / 2f, cx + r * 1.02f, headCy + earH / 2f),
            earW / 2f,
            earW / 2f,
            paint
        )

        // Glossy white rounded head shell
        paint.shader = LinearGradient(
            cx,
            headCy - r * 0.78f,
            cx,
            headCy + r * 0.78f,
            intArrayOf(Color.WHITE, Color.parseColor("#E2E8F0")),
            null,
            Shader.TileMode.CLAMP
        )
        val headRect = RectF(cx - r * 0.88f, headCy - r * 0.72f, cx + r * 0.88f, headCy + r * 0.72f)
        canvas.drawRoundRect(headRect, r * 0.56f, r * 0.56f, paint)
        paint.shader = null

        // Dark navy visor screen
        paint.color = Color.parseColor("#0F172A")
        val visorRect = RectF(cx - r * 0.66f, headCy - r * 0.42f, cx + r * 0.66f, headCy + r * 0.40f)
        canvas.drawRoundRect(visorRect, r * 0.34f, r * 0.34f, paint)

        // Expressive glowing cyan-white eyes (subtle blink every cycle)
        val eyeScaleY = if (sin(phase * 1.0 + 1.2) > 0.96) 0.25f else 1f
        val eyeW = r * 0.22f
        val eyeH = r * 0.30f * eyeScaleY
        val eyeY = headCy - r * 0.01f
        paint.color = Color.parseColor("#E0F2FE")
        canvas.drawRoundRect(
            RectF(cx - r * 0.30f - eyeW / 2f, eyeY - eyeH / 2f, cx - r * 0.30f + eyeW / 2f, eyeY + eyeH / 2f),
            eyeW / 2f,
            eyeW / 2f,
            paint
        )
        canvas.drawRoundRect(
            RectF(cx + r * 0.30f - eyeW / 2f, eyeY - eyeH / 2f, cx + r * 0.30f + eyeW / 2f, eyeY + eyeH / 2f),
            eyeW / 2f,
            eyeW / 2f,
            paint
        )
    }
}
