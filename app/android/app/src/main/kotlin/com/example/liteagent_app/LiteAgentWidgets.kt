package com.example.liteagent_app

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.content.Intent
import android.widget.RemoteViews

/**
 * Shared PendingIntent builders for LiteAgent's native Android Home Screen widgets.
 *
 * Only includes widgets backed by real LiteAgent features (no fake weather/news/QR widgets).
 */
private object WidgetIntents {
    fun openChat(context: Context, reqCode: Int, prompt: String? = null): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_SINGLE_TOP or
                Intent.FLAG_ACTIVITY_CLEAR_TOP
            if (!prompt.isNullOrBlank()) {
                putExtra(MainActivity.EXTRA_INITIAL_PROMPT, prompt)
            }
        }
        return PendingIntent.getActivity(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    fun openVoice(context: Context, reqCode: Int): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_SINGLE_TOP or
                Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(MainActivity.EXTRA_OPEN_VOICE_ASSISTANT, true)
        }
        return PendingIntent.getActivity(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    fun openSettings(context: Context, reqCode: Int): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or
                Intent.FLAG_ACTIVITY_SINGLE_TOP or
                Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra(MainActivity.EXTRA_OPEN_VOICE_SETTINGS, true)
        }
        return PendingIntent.getActivity(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }
}

/** 4x2 "LiteAgent — How can I help you today?" Ask & Mic widget. */
class AskWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(
        context: Context,
        appWidgetManager: AppWidgetManager,
        appWidgetIds: IntArray
    ) {
        for (id in appWidgetIds) {
            val views = RemoteViews(context.packageName, R.layout.widget_ask).apply {
                setOnClickPendingIntent(R.id.widget_ask_root, WidgetIntents.openChat(context, 101))
                setOnClickPendingIntent(R.id.widget_ask_prompt, WidgetIntents.openChat(context, 102))
                setOnClickPendingIntent(R.id.widget_ask_mic, WidgetIntents.openVoice(context, 103))
            }
            appWidgetManager.updateAppWidget(id, views)
        }
    }
}

/** 4x1 "Tap to speak · Say Hey Lite" voice trigger bar widget. */
class VoiceWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(
        context: Context,
        appWidgetManager: AppWidgetManager,
        appWidgetIds: IntArray
    ) {
        for (id in appWidgetIds) {
            val views = RemoteViews(context.packageName, R.layout.widget_voice).apply {
                setOnClickPendingIntent(R.id.widget_voice_root, WidgetIntents.openVoice(context, 201))
            }
            appWidgetManager.updateAppWidget(id, views)
        }
    }
}

/** 4x1 Quick Actions widget: Chat, Voice, PC Status, Settings. */
class QuickActionsWidgetProvider : AppWidgetProvider() {
    override fun onUpdate(
        context: Context,
        appWidgetManager: AppWidgetManager,
        appWidgetIds: IntArray
    ) {
        for (id in appWidgetIds) {
            val views = RemoteViews(context.packageName, R.layout.widget_actions).apply {
                setOnClickPendingIntent(R.id.wa_chat, WidgetIntents.openChat(context, 301))
                setOnClickPendingIntent(R.id.wa_voice, WidgetIntents.openVoice(context, 302))
                setOnClickPendingIntent(
                    R.id.wa_status,
                    WidgetIntents.openChat(context, 303, prompt = "Get my PC system status")
                )
                setOnClickPendingIntent(R.id.wa_settings, WidgetIntents.openSettings(context, 304))
            }
            appWidgetManager.updateAppWidget(id, views)
        }
    }
}
