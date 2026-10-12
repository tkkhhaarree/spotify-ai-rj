package com.example.spotifyrj.rj

import android.content.Context
import android.content.SharedPreferences
import com.example.spotifyrj.BuildConfig

/**
 * Everything the user can tune on the Settings screen, saved on the phone.
 * Defaults come from the project's .env at build time. Values are read fresh each time
 * they're used, so changes apply to the very next link without restarting the show.
 */
class RJSettings(context: Context) {
    private val prefs: SharedPreferences =
        context.applicationContext.getSharedPreferences("rj_settings", Context.MODE_PRIVATE)

    /** Extra loudness for the RJ, in dB, applied with Android's LoudnessEnhancer (compress + boost). */
    var voiceBoostDb: Float by FloatPref("voice_boost_db", 8f)

    /** Kokoro speaking speed (1.0 = normal). */
    var voiceSpeed: Float by FloatPref("voice_speed", BuildConfig.RJ_VOICE_SPEED)

    /** The RJ starts talking this many seconds before the song ends. */
    var talkOverSeconds: Float by FloatPref("talk_over_s", BuildConfig.RJ_TALK_OVER_SECONDS)

    /** The next song starts this many seconds before the RJ finishes. */
    var overlapSeconds: Float by FloatPref("overlap_s", BuildConfig.RJ_OVERLAP_SECONDS)

    /** The next song stays dipped this many seconds after the RJ's last word, then comes back up. */
    var holdDipSeconds: Float by FloatPref("hold_dip_s", 0.5f)

    /** Start writing + voicing the link this many seconds before the song ends. */
    var leadSeconds: Float by FloatPref("lead_s", BuildConfig.RJ_PHONE_LEAD_SECONDS)

    /** Give the exact time only on every Nth link. */
    var timeCheckEvery: Int
        get() = prefs.getInt("time_check_every", 4)
        set(value) = prefs.edit().putInt("time_check_every", value).apply()

    /** Which Claude model writes the links. */
    var model: String
        get() = prefs.getString("model", BuildConfig.RJ_MODEL) ?: BuildConfig.RJ_MODEL
        set(value) = prefs.edit().putString("model", value).apply()

    fun resetToDefaults() = prefs.edit().clear().apply()

    private inner class FloatPref(private val key: String, private val default: Float) {
        operator fun getValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>): Float = prefs.getFloat(key, default)
        operator fun setValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>, value: Float) =
            prefs.edit().putFloat(key, value).apply()
    }

    companion object {
        val MODELS = listOf(
            "claude-opus-5-5" to "Opus 5.5 (wittiest)",
            "claude-sonnet-5-5" to "Sonnet 5.5",
            "claude-haiku-5-5" to "Haiku 5.5 (fastest, cheapest)",
        )
    }
}
