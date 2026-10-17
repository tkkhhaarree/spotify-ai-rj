package com.example.spotifyrj.rj

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update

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
        writer ?: synchronized(this) { writer ?: RJWriter(settings(context)::model).also { writer = it } }

    /** The phone's output loudness, for loudness-aware dips (see [LevelMeter]). */
    val meter = LevelMeter()

    @Volatile private var skipAt = 0L

    /** The listener wants the RJ to stop talking (notification or main screen): on to the next song. */
    fun requestSkip() {
        skipAt = android.os.SystemClock.elapsedRealtime()
    }

    /** True once per skip request made in the last few seconds (an old tap doesn't skip a later moment). */
    fun takeSkip(): Boolean {
        val at = skipAt
        if (at == 0L) return false
        skipAt = 0L
        return android.os.SystemClock.elapsedRealtime() - at < 10_000
    }

    val onAir = MutableStateFlow(false)
    val status = MutableStateFlow("Off air")

    /** What the current song's ending gets, e.g. "Drop-in at 3:22.5 (moment 3:18.0–3:35.0)". */
    val moment = MutableStateFlow("")

    /**
     * Test mode (the PC's --jump): skip ahead to each moment, then on to the next song, so a test
     * doesn't mean listening to whole songs. Not saved: it's off whenever the app starts.
     */
    val jumpMode = MutableStateFlow(false)

    /** The show's recent events (newest last), shown on the main screen so a test can be read without logcat. */
    val events = MutableStateFlow<List<String>>(emptyList())

    fun event(text: String) {
        val stamp = java.time.LocalTime.now().format(java.time.format.DateTimeFormatter.ofPattern("HH:mm:ss"))
        events.update { (it + "$stamp  $text").takeLast(MAX_EVENTS) }
    }

    private const val MAX_EVENTS = 40
}
