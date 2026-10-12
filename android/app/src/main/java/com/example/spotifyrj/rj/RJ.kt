package com.example.spotifyrj.rj

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow

/** App-wide RJ pieces, shared by the screen and the background service. */
object RJ {
    @Volatile private var voice: RJVoice? = null

    /** The one Kokoro voice for the whole app (the model is ~330 MB, so never load it twice). */
    fun voice(context: Context): RJVoice =
        voice ?: synchronized(this) { voice ?: RJVoice(context.applicationContext, settings(context)).also { voice = it } }

    @Volatile private var settings: RJSettings? = null
    @Volatile private var writer: RJWriter? = null

    fun settings(context: Context): RJSettings =
        settings ?: synchronized(this) { settings ?: RJSettings(context).also { settings = it } }

    /** The one writer, so the RJ's memory of recent lines carries across the show. */
    fun writer(context: Context): RJWriter =
        writer ?: synchronized(this) { writer ?: RJWriter(settings(context)).also { writer = it } }

    val onAir = MutableStateFlow(false)
    val status = MutableStateFlow("Off air")
}
