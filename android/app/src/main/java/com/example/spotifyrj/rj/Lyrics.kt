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
 *
 * Each track also gets a kind (`<id>.kind` next to its lyrics, as on the PC): "synced", "plain" (vocals, no
 * timings), "instrumental" (LRCLIB marks it so) or "none" (not found). For a track LRCLIB doesn't know,
 * [instrumental] guesses from the songs around it.
 */
class Lyrics(private val cacheDir: File) {
    data class Line(val t: Double, val text: String)

    /** [lines] is null when there are none; [status] is [FOUND], [NOT_FOUND] or [NETWORK_ERROR]. */
    data class Result(val lines: List<Line>?, val status: String)

    /** Timed lyric lines for this exact version of the song. Found and not-found results are cached. */
    suspend fun fetch(track: Track): Result = withContext(Dispatchers.IO) {
        val cached = readCache(track.id)
        // An entry cached as "none" before kinds existed is looked up once more, to learn whether it's instrumental.
        if (cached != null && (cached.isNotEmpty() || kind(track.id) != null)) {
            return@withContext Result(cached.ifEmpty { null }, if (cached.isNotEmpty()) FOUND else NOT_FOUND)
        }
        val (lrc, what) = try {
            lookup(track.name, track.mainArtist, track.album, track.durationMs / 1000.0)
        } catch (e: IOException) {
            return@withContext Result(null, if (cached != null) NOT_FOUND else NETWORK_ERROR) // not cached: try again
        }
        val lines = lrc?.let(::parse).orEmpty()
        writeCache(track.id, lines)
        writeKind(track.id, if (lines.isNotEmpty()) "synced" else what)
        Result(lines.ifEmpty { null }, if (lines.isNotEmpty()) FOUND else NOT_FOUND)
    }

    /** From the cache, no network: "synced", "plain", "instrumental", "none", or null if not looked up yet. */
    fun kind(trackId: String): String? = try {
        File(cacheDir, "$trackId.kind").readText().trim().ifEmpty { null }
    } catch (e: IOException) {
        if (readCache(trackId)?.isNotEmpty() == true) "synced" else null // lines cached before kinds existed
    }

    /**
     * Why this track counts as instrumental (no vocals to avoid), or null if it doesn't or we can't tell:
     * LRCLIB marks it instrumental; or LRCLIB doesn't know it and at least 3 of the songs around it
     * ([NEIGHBOURS] before, [NEIGHBOURS] after) have a known kind, two thirds or more of them instrumental.
     * Cache only: the songs around it need to have been looked up already.
     */
    fun instrumental(trackId: String, before: List<String>, after: List<String>): String? {
        when (kind(trackId)) {
            "instrumental" -> return "marked instrumental"
            "synced", "plain" -> return null
        }
        val known = (before.takeLast(NEIGHBOURS) + after.take(NEIGHBOURS)).mapNotNull { kind(it) }
            .filter { it == "synced" || it == "plain" || it == "instrumental" }
        val count = known.count { it == "instrumental" }
        return if (known.size >= 3 && count * 3 >= known.size * 2) {
            "probably instrumental: $count of the ${known.size} known songs around it are"
        } else null
    }

    private fun kindOf(entry: JSONObject): String = when {
        entry.optBoolean("instrumental", false) -> "instrumental"
        syncedLyrics(entry) != null -> "synced"
        !entry.isNull("plainLyrics") && entry.optString("plainLyrics").isNotBlank() -> "plain"
        else -> "none"
    }

    /**
     * (the synced LRC text or null, the track's kind: "synced", "plain", "instrumental" or "none") for this
     * version; throws on network failure.
     */
    private suspend fun lookup(title: String, artist: String, album: String, durationS: Double): Pair<String?, String> {
        val exact = get("get", mapOf(
            "track_name" to title, "artist_name" to artist, "album_name" to album,
            "duration" to Math.round(durationS).toString(),
        )) as? JSONObject
        if (exact != null) {
            syncedLyrics(exact)?.takeIf { !exact.optBoolean("instrumental", false) }?.let { return it to "synced" }
            kindOf(exact).takeIf { it == "instrumental" || it == "plain" }?.let { return null to it }
        }
        // Exact lookup failed: search, and accept a result whose length matches ours.
        val found = get("search", mapOf("track_name" to title, "artist_name" to artist)) as? JSONArray ?: return null to "none"
        val candidates = (0 until found.length()).map { found.getJSONObject(it) }
            .filter { !it.isNull("duration") && Math.abs(it.optDouble("duration") - durationS) <= MAX_DURATION_DIFF }
        candidates.filter { syncedLyrics(it) != null && !it.optBoolean("instrumental", false) }
            .minByOrNull { Math.abs(it.optDouble("duration") - durationS) }
            ?.let { return syncedLyrics(it) to "synced" }
        val kinds = candidates.map(::kindOf).toSet()
        return null to (listOf("instrumental", "plain").firstOrNull { it in kinds } ?: "none")
    }

    private fun writeKind(trackId: String, what: String) {
        cacheDir.mkdirs()
        File(cacheDir, "$trackId.kind").writeText(what)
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
        const val NEIGHBOURS = 3 // songs before and after to look at when guessing a track LRCLIB doesn't know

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
        fun endingExcerpt(lines: List<Line>, durationS: Double, lastS: Double = 100.0): String =
            excerptFrom(lines, durationS, durationS - lastS)

        /** Timed lyrics from [start] seconds to the end of the song, with stretches without vocals marked. */
        fun excerptFrom(lines: List<Line>, durationS: Double, start: Double): String {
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

        private const val SUNG_LINE_S = 4.0 // how long a sung line lasts, when the file doesn't mark where it stops
        private const val MAX_LINE_S = 8.0 // ...and at most (a held last note), when it does
        private const val GAP_S = 8.0 // a stretch without vocals this long is worth showing in the song's shape

        private fun sung(lines: List<Line>, title: String?, artist: String?) =
            lines.indices.filter { lines[it].text.isNotBlank() && !isCredit(lines[it].text.trim(), title, artist) }

        /** When sung line [i] ends: the next timestamp if it comes soon, else [SUNG_LINE_S] after it starts. */
        private fun lineEnd(lines: List<Line>, i: Int): Double =
            if (i + 1 < lines.size) minOf(lines[i + 1].t, lines[i].t + MAX_LINE_S) else lines[i].t + SUNG_LINE_S

        /**
         * Is anyone singing between [start] and [end] seconds? (So the music under the RJ can dip only lightly
         * when it's instrumental.) No timed lyrics: assume yes (the usual dip).
         */
        fun singingBetween(lines: List<Line>?, start: Double, end: Double, title: String? = null, artist: String? = null): Boolean {
            if (lines.isNullOrEmpty()) return true
            return sung(lines, title, artist).any { lines[it].t < end && lineEnd(lines, it) > start }
        }

        /** When the singing ends: the end of the last sung line. */
        fun vocalsEnd(lines: List<Line>?, title: String? = null, artist: String? = null): Double? {
            val s = sung(lines.orEmpty(), title, artist)
            return if (s.isEmpty()) null else lineEnd(lines!!, s.last())
        }

        /**
         * The song's shape from its timed lyrics, for the director: where the vocals start, the stretches
         * without vocals, and the instrumental outro. Port of lyrics.shape().
         */
        fun shape(lines: List<Line>, durationS: Double, title: String? = null, artist: String? = null): String {
            val s = sung(lines, title, artist)
            if (s.isEmpty()) return "no sung lines"
            fun at(t: Double) = mmss(t).dropLast(2)
            val parts = mutableListOf("vocals start at ${at(lines[s.first()].t)}")
            val gaps = s.zipWithNext().mapNotNull { (a, b) ->
                val start = lineEnd(lines, a)
                val end = lines[b].t
                if (end - start >= GAP_S) "${at(start)}-${at(end)} (${whole(end - start)}s)" else null
            }
            if (gaps.isNotEmpty()) parts += "no vocals " + gaps.joinToString(", ")
            val end = vocalsEnd(lines, title, artist)!!
            parts += "the singing ends at ${at(end)}, then ${whole(maxOf(durationS - end, 0.0))}s of music to the end"
            return parts.joinToString("; ")
        }
    }
}
