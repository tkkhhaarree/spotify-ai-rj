package com.example.spotifyrj.rj

import android.content.Context
import android.content.SharedPreferences
import com.example.spotifyrj.BuildConfig

/**
 * Everything the user can tune on the Settings screen, saved on the phone.
 * Defaults come from the project's .env at build time. Values are read fresh each time
 * they're used, so changes apply to the very next link without restarting the show.
 *
 * The Settings screen edits a separate draft copy ([draft]); [copyFrom] saves it when the user taps Save.
 */
class RJSettings(context: Context, file: String = "rj_settings") {
    private val appContext = context.applicationContext
    private val prefs: SharedPreferences = appContext.getSharedPreferences(file, Context.MODE_PRIVATE)

    /** Extra loudness for the RJ, in dB, applied with Android's LoudnessEnhancer (compress + boost). */
    var voiceBoostDb: Float by FloatPref("voice_boost_db", 8f)

    /** Which RJ hosts the show ([Hosts]): "rock" (RJ Mike), "pop" (Roxy) or "hiphop" (Big Smoke). Applies from the next show. */
    var host: String
        get() = prefs.getString("host", BuildConfig.RJ_HOST) ?: BuildConfig.RJ_HOST
        set(value) = prefs.edit().putString("host", value).apply()

    val currentHost: Host get() = Hosts.get(host)

    /** Kokoro speaking speed for the selected host (1.0 = normal); each host keeps its own. */
    var voiceSpeed: Float
        get() = voiceSpeedFor(currentHost)
        set(value) = prefs.edit().putFloat("voice_speed_$host", value).apply()

    fun voiceSpeedFor(h: Host): Float =
        // "voice_speed" is the setting from before there were two hosts (always Mike's).
        prefs.getFloat("voice_speed_${h.key}", if (h == Hosts.ROCK) prefs.getFloat("voice_speed", h.defaultSpeed) else h.defaultSpeed)

    /**
     * Normal links (talk breaks where the next song starts singing straight away, so there's no
     * intro to talk over): the RJ starts talking this many seconds before the song ends...
     */
    var talkOverSeconds: Float by FloatPref("talk_over_s", BuildConfig.RJ_TALK_OVER_SECONDS)

    /** ...and the next song starts this many seconds before he finishes. */
    var overlapSeconds: Float by FloatPref("overlap_s", BuildConfig.RJ_OVERLAP_SECONDS)

    /** The next song stays dipped this many seconds after the RJ's last word, then comes back up. */
    var holdDipSeconds: Float by FloatPref("hold_dip_s", 0.5f)

    /**
     * Start writing + voicing a talk break this many seconds before the song ends. A talk break
     * timed to the next song's vocals can run 30+ s, and the phone voices at ~2.2x real time.
     */
    var talkBreakLeadSeconds: Float by FloatPref("talk_break_lead_s", 120f)

    /** How drop-ins lower the music: Android's audio-focus dip, or Spotify's own volume (gentler, adjustable). */
    var dropInDip: String
        get() = prefs.getString("drop_in_dip", DIP_ANDROID) ?: DIP_ANDROID
        set(value) = prefs.edit().putString("drop_in_dip", value).apply()

    /** With [DIP_SPOTIFY]: Spotify's volume under a drop-in, as a fraction of normal (PC: DROPIN_DUCK). */
    var dropInLevel: Float by FloatPref("drop_in_level", 0.8f)

    /**
     * Loudness-aware dips: measure the music just before the RJ talks; loud passages get the usual dip,
     * quiet ones a smaller dip or none. Off until the thresholds are calibrated on this phone.
     */
    var dynamicDip: Boolean
        get() = prefs.getBoolean("dynamic_dip", false)
        set(value) = prefs.edit().putBoolean("dynamic_dip", value).apply()

    /**
     * Use the lighter voice model (int8, 114 MB, in place of 310 MB) if it's on the phone: less memory,
     * likely faster on the phone's chip, and on the PC it sounded almost the same.
     */
    var lightVoiceModel: Boolean
        get() = prefs.getBoolean("light_voice_model", true)
        set(value) = prefs.edit().putBoolean("light_voice_model", value).apply()

    /**
     * Program director mode: Claude decides what each song ending gets from the songs themselves (the
     * format clock's round still sets the mix). Off: the shuffled format clock decides, as before.
     */
    var programDirector: Boolean
        get() = prefs.getBoolean("program_director", false)
        set(value) = prefs.edit().putBoolean("program_director", value).apply()

    /** News bulletins (Backstage Bulletin / Neon News) about once every [Station.NEWS_EVERY] songs. */
    var news: Boolean
        get() = prefs.getBoolean("news", true)
        set(value) = prefs.edit().putBoolean("news", value).apply()

    /** City for the weather in news bulletins, e.g. "Beverly Hills, California". */
    var weatherCity: String
        get() = prefs.getString("weather_city", DEFAULT_CITY) ?: DEFAULT_CITY
        set(value) = prefs.edit().putString("weather_city", value.ifBlank { DEFAULT_CITY }).apply()

    /** Which Claude model writes the links. */
    var model: String
        get() = prefs.getString("model", BuildConfig.RJ_MODEL) ?: BuildConfig.RJ_MODEL
        set(value) = prefs.edit().putString("model", value).apply()

    fun resetToDefaults() = prefs.edit().clear().apply()

    /** A scratch copy of the current settings, for the Settings screen to edit without touching these. */
    fun draft(): RJSettings = RJSettings(appContext, "rj_settings_draft").also { it.copyFrom(this) }

    /** Replace every setting with [other]'s (values [other] doesn't set go back to their defaults). */
    fun copyFrom(other: RJSettings) {
        val edit = prefs.edit().clear()
        other.prefs.all.forEach { (key, value) ->
            when (value) {
                is Float -> edit.putFloat(key, value)
                is Boolean -> edit.putBoolean(key, value)
                is String -> edit.putString(key, value)
                is Int -> edit.putInt(key, value)
                is Long -> edit.putLong(key, value)
            }
        }
        edit.apply()
    }

    private inner class FloatPref(private val key: String, private val default: Float) {
        operator fun getValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>): Float = prefs.getFloat(key, default)
        operator fun setValue(thisRef: Any?, property: kotlin.reflect.KProperty<*>, value: Float) =
            prefs.edit().putFloat(key, value).apply()
    }

    companion object {
        const val DIP_ANDROID = "android"
        const val DIP_SPOTIFY = "spotify"
        const val DEFAULT_CITY = "Beverly Hills, California"

        val MODELS = listOf(
            "claude-opus-5-5" to "Opus 5.5 (wittiest)",
            "claude-sonnet-5-5" to "Sonnet 5.5",
            "claude-haiku-5-5" to "Haiku 5.5 (fastest, cheapest)",
        )
    }
}
