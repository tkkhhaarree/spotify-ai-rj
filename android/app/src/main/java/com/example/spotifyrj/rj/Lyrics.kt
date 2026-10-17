package com.example.spotifyrj.rj

import com.example.spotifyrj.spotify.Track
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.math.BigDecimal
import java.math.RoundingMode
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.util.Locale

/**
 * Timed (synced) lyrics from LRCLIB (https://lrclib.net), a free, open lyrics database.
 * Port of rj/lyrics.py.
 *
 * We only use the timings to find good moments for the RJ to talk over a song's ending and
 * where the next song's vocals start; the RJ is told not to recite lyrics.
 *
 * LRCLIB can be slow (10-20 s) or briefly unreachable, so lookups wait longer, retry, and are
 * cached on the phone per Spotify track: a song's lyrics are fetched once, ever.
 */
class Lyrics(private val cacheDir: File) {
    data class Line(val t: Double, val text: String)

    /** [lines] is null when there are none; [status] is [FOUND], [NOT_FOUND] or [NETWORK_ERROR]. */
    data class Result(val lines: List<Line>?, val status: String)

    /** Timed lyric lines for this exact version of the song. Found and not-found results are cached. */
    suspend fun fetch(track: Track): Result = withContext(Dispatchers.IO) {
        readCache(track.id)?.let { cached ->
            return@withContext Result(cached.ifEmpty { null }, if (cached.isNotEmpty()) FOUND else NOT_FOUND)
        }
        val lrc = try {
            lookup(track.name, track.mainArtist, track.album, track.durationMs / 1000.0)
        } catch (e: IOException) {
            return@withContext Result(null, NETWORK_ERROR) // not cached: try again next time
        }
        val lines = lrc?.let(::parse).orEmpty()
        writeCache(track.id, lines)
        Result(lines.ifEmpty { null }, if (lines.isNotEmpty()) FOUND else NOT_FOUND)
    }

    /** The synced LRC text, null if LRCLIB has none for this version; throws on network failure. */
    private suspend fun lookup(title: String, artist: String, album: String, durationS: Double): String? {
        val exact = get("get", mapOf(
            "track_name" to title, "artist_name" to artist, "album_name" to album,
            "duration" to Math.round(durationS).toString(),
        ))
        (exact as? JSONObject)?.let(::syncedLyrics)?.let { return it }
        // Exact lookup failed: search, and accept a synced result whose length matches ours.
        val found = get("search", mapOf("track_name" to title, "artist_name" to artist)) as? JSONArray ?: return null
        return (0 until found.length()).map { found.getJSONObject(it) }
            .filter { syncedLyrics(it) != null && !it.isNull("duration") }
            .filter { Math.abs(it.optDouble("duration") - durationS) <= MAX_DURATION_DIFF }
            .minByOrNull { Math.abs(it.optDouble("duration") - durationS) }
            ?.let(::syncedLyrics)
    }

    /**
     * The entry's synced lyrics, or null. Careful: LRCLIB sends "syncedLyrics": null for songs without
     * them, and Android's org.json turns that into the string "null" with optString() (desktop
     * org.json gives ""), which would look like lyrics. So check for JSON null explicitly.
     */
    private fun syncedLyrics(entry: JSONObject): String? =
        if (entry.isNull("syncedLyrics")) null else entry.optString("syncedLyrics").takeIf { it.isNotBlank() }

    /** The parsed JSON reply, or null for a "not found" style reply; retries, then throws, on network failure. */
    private suspend fun get(endpoint: String, params: Map<String, String>): Any? {
        val query = params.entries.joinToString("&") { (k, v) -> "$k=${URLEncoder.encode(v, "UTF-8")}" }
        for (attempt in 1..ATTEMPTS) {
            try {
                val conn = URL("$API/$endpoint?$query").openConnection() as HttpURLConnection
                conn.connectTimeout = TIMEOUT_MS
                conn.readTimeout = TIMEOUT_MS
                conn.setRequestProperty("User-Agent", USER_AGENT)
                try {
                    if (conn.responseCode !in 200..299) return null
                    val text = conn.inputStream.bufferedReader().readText().trim()
                    return when {
                        text.startsWith("{") -> JSONObject(text)
                        text.startsWith("[") -> JSONArray(text)
                        else -> null
                    }
                } finally {
                    conn.disconnect()
                }
            } catch (e: IOException) {
                if (attempt == ATTEMPTS) throw e
                delay(2000L * attempt)
            }
        }
        return null
    }

    /** Cached lyrics only, no network: the lines, an empty list if known to have none, null if not looked up yet. */
    fun peek(trackId: String): List<Line>? = readCache(trackId)

    private fun cacheFile(trackId: String) = File(cacheDir, "$trackId.json")

    /** Same format as the PC cache: [[seconds, text], ...]. */
    private fun readCache(trackId: String): List<Line>? = try {
        val json = JSONArray(cacheFile(trackId).readText())
        (0 until json.length()).map { json.getJSONArray(it).let { l -> Line(l.getDouble(0), l.getString(1)) } }
    } catch (e: Exception) {
        null
    }

    private fun writeCache(trackId: String, lines: List<Line>) {
        cacheDir.mkdirs()
        val json = JSONArray()
        lines.forEach { json.put(JSONArray().put(it.t).put(it.text)) }
        cacheFile(trackId).writeText(json.toString())
    }

    companion object {
        private const val API = "https://lrclib.net/api"
        private const val USER_AGENT = "SpotifyAIRJ/0.1 (personal project)"
        private const val TIMEOUT_MS = 25_000
        private const val ATTEMPTS = 3
        private const val MAX_DURATION_DIFF = 3.0 // seconds; different edits of a song have different timings

        const val FOUND = "found"
        const val NOT_FOUND = "no timed lyrics for this version"
        const val NETWORK_ERROR = "couldn't reach the lyrics service"

        private val LRC_LINE = Regex("""\[(\d+):(\d+(?:\.\d+)?)](.*)""")

        fun parse(lrc: String): List<Line> = lrc.lines().mapNotNull { raw ->
            LRC_LINE.matchEntire(raw.trim())?.let { m ->
                Line(m.groupValues[1].toInt() * 60 + m.groupValues[2].toDouble(), m.groupValues[3].trim())
            }
        }

        fun mmss(seconds: Double): String =
            "%d:%s".format(Locale.US, (seconds / 60).toInt(), round(seconds % 60, 1).toPlainString().padStart(4, '0'))

        /** Seconds as a whole number, rounded like Python's "%.0f" (ties to even). */
        private fun whole(seconds: Double) = round(seconds, 0).toPlainString()

        /**
         * Rounds like Python's format() does: the double's exact value, ties to even. Java's own
         * formatter rounds ties up, which would make LRC times like 12.25 read 12.3 instead of 12.2.
         */
        private fun round(x: Double, decimals: Int) = BigDecimal(x).setScale(decimals, RoundingMode.HALF_EVEN)

        /**
         * The last [lastS] seconds of timed lyrics, with stretches without vocals marked,
         * formatted for Claude to read.
         */
        fun endingExcerpt(lines: List<Line>, durationS: Double, lastS: Double = 100.0): String {
            val start = durationS - lastS
            val out = mutableListOf<String>()
            var prevT: Double? = null
            for ((t, text) in lines) {
                if (t < start) {
                    prevT = t
                    continue
                }
                if (prevT != null && t - prevT >= 8) out += "   (${whole(t - prevT)}s with no vocals)"
                out += "[${mmss(t)}] ${text.ifEmpty { "(vocals end / instrumental)" }}"
                prevT = t
            }
            if (prevT != null && durationS - prevT >= 8) {
                out += "   (${whole(durationS - prevT)}s with no vocals until the song ends)"
            }
            out += "[${mmss(durationS)}] (song ends)"
            return out.joinToString("\n")
        }

        // Lines some lyric files put first that aren't sung: "☆Nirvana - Smells Like Teen Spirit",
        // "Lyrics by ...", "♪" and the like. (A line starting with a symbol rather than a letter or digit.)
        private val CREDIT = Regex("""lyrics|written by|composed|produced|lrc|^[^\p{L}\p{N}]""", RegexOption.IGNORE_CASE)

        private fun isCredit(text: String, title: String?, artist: String?): Boolean {
            if (CREDIT.containsMatchIn(text)) return true
            val low = text.lowercase()
            return title != null && artist != null &&
                title.lowercase().split(" - ")[0] in low && artist.lowercase() in low
        }

        /** When the singing starts: the first line with words that isn't a credit (the "post"). */
        fun firstVocal(lines: List<Line>?, title: String? = null, artist: String? = null): Double? =
            lines.orEmpty().firstOrNull { it.text.isNotBlank() && !isCredit(it.text.trim(), title, artist) }?.t
    }
}
