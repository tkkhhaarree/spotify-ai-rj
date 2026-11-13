package com.example.spotifyrj.rj

import android.util.Log
import android.util.Xml
import com.example.spotifyrj.spotify.Track
import com.k2fsa.sherpa.onnx.GeneratedAudio
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import org.xmlpull.v1.XmlPullParser
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder
import java.time.Duration
import java.time.LocalDate
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * News bulletins (Backstage Bulletin / Neon News): real, recent music and celebrity news plus the weather,
 * in the host's own words, wrapped in the bulletin's jingles. Port of rj/news.py.
 *
 * - General news: the station's RSS feeds (last 7 days), plus world news feeds for every station ([WORLD_FEEDS],
 *   last 2 days): globally relevant headlines, so a bulletin isn't only about music.
 * - Up to one story about the next song's artist: Claude's web search; each story's date is checked here
 *   against the search result's page age (last 14 days).
 * - Weather: Open-Meteo for the city in Settings.
 * Voicing a ~45 s bulletin takes the phone ~100 s, so [OnAir] prepares it a full song ahead.
 */
class News(private val writer: RJWriter, private val voice: RJVoice, private val settings: RJSettings) {

    data class Item(
        val id: String, val source: String, val headline: String, val facts: String,
        val date: ZonedDateTime?, val url: String, val artist: String? = null,
        val world: Boolean = false, // from a world news feed (not music)
    ) {
        fun forPrompt(): String {
            val day = date?.format(DateTimeFormatter.ISO_LOCAL_DATE) ?: "date unknown"
            return "[$id] $source, $day${artist?.let { " [about $it]" } ?: ""}${if (world) " [world news]" else ""}: " +
                "$headline. $facts"
        }
    }

    /** A bulletin ready to air: one stereo clip at the jingles' rate, and what was said (for the log). */
    data class Bulletin(val audio: GeneratedAudio, val channels: Int, val script: String, val stories: Int)

    // ── Fetching ────────────────────────────────────────────────────────────

    private fun get(url: String): String {
        val conn = URL(url).openConnection() as HttpURLConnection
        conn.connectTimeout = 15_000
        conn.readTimeout = 15_000
        conn.setRequestProperty("User-Agent", "Mozilla/5.0 (personal radio project)")
        return conn.inputStream.use { it.readBytes().toString(Charsets.UTF_8) }
    }

    private fun clean(text: String?): String =
        android.text.Html.fromHtml(text.orEmpty(), android.text.Html.FROM_HTML_MODE_LEGACY).toString()
            .replace(Regex("\\s+"), " ").trim()

    /** Recent headlines from this station's feeds and the world news feeds; feeds that fail are skipped. */
    fun feedItems(hostKey: String, maxPerFeed: Int = 8): List<Item> {
        val now = ZonedDateTime.now()
        val items = mutableListOf<Item>()
        val feeds = FEEDS[hostKey].orEmpty().map { Triple(it.key, it.value, false) } +
            WORLD_FEEDS.map { Triple(it.key, it.value, true) }
        for ((source, url, world) in feeds) {
            val limit = if (world) WORLD_MAX_PER_FEED else maxPerFeed
            val maxAge = if (world) WORLD_MAX_AGE else FEED_MAX_AGE
            val xml = try {
                get(url)
            } catch (e: Exception) {
                continue
            }
            try {
                val parser = Xml.newPullParser().apply { setInput(xml.reader()) }
                var inItem = false
                var field: String? = null
                val values = mutableMapOf<String, String>()
                var count = 0
                while (parser.next() != XmlPullParser.END_DOCUMENT && count < limit) {
                    when (parser.eventType) {
                        XmlPullParser.START_TAG -> when {
                            parser.name == "item" -> { inItem = true; values.clear() }
                            inItem -> field = parser.name
                        }
                        XmlPullParser.TEXT, XmlPullParser.CDSECT -> if (inItem && field != null) {
                            values[field!!] = (values[field!!] ?: "") + parser.text
                        }
                        XmlPullParser.END_TAG -> when {
                            parser.name == "item" -> {
                                inItem = false
                                val title = clean(values["title"])
                                val date = runCatching {
                                    ZonedDateTime.parse(values["pubDate"]?.trim(), DateTimeFormatter.RFC_1123_DATE_TIME)
                                }.getOrNull()
                                if (title.isNotEmpty() && (date == null || Duration.between(date, now) <= maxAge)) {
                                    items += Item("r${items.size + 1}", source, title, clean(values["description"]).take(400),
                                        date, values["link"]?.trim().orEmpty(), world = world)
                                    count++
                                }
                            }
                            else -> field = null
                        }
                    }
                }
            } catch (e: Exception) {
                Log.w("SpotifyRJ", "Reading the $source feed failed: ${e.message}")
            }
        }
        return items
    }

    /** Recent stories about the next song's artist, found with web search and dated here. */
    fun artistItems(artist: String): List<Item> {
        val (text, ages) = writer.searchNews(Prompts.newsSearch(artist, LocalDate.now().toString(), SEARCH_MAX_DAYS))
        val json = Regex("\\[[\\s\\S]*]").find(text)?.value ?: return emptyList()
        val found = runCatching { org.json.JSONArray(json) }.getOrNull() ?: return emptyList()
        val now = ZonedDateTime.now()
        return (0 until found.length()).mapNotNull { i ->
            val f = found.optJSONObject(i) ?: return@mapNotNull null
            val url = f.optString("url")
            val date = ages[url]?.let(::ageToDate) ?: return@mapNotNull null
            if (Duration.between(date, now).toDays() > SEARCH_MAX_DAYS || f.optString("headline").isEmpty()) return@mapNotNull null
            Item("s${i + 1}", f.optString("source", "the web"), clean(f.optString("headline")),
                clean(f.optString("facts")).take(500), date, url, f.optString("artist", artist))
        }
    }

    /** "9 days ago", "3 hours ago", "October 15, 2026" -> a date. */
    private fun ageToDate(age: String): ZonedDateTime? {
        val m = Regex("(\\d+)\\s+(minute|hour|day|week|month|year)s?\\s+ago").find(age.lowercase())
        if (m != null) {
            val n = m.groupValues[1].toLong()
            val days = when (m.groupValues[2]) {
                "day" -> n; "week" -> 7 * n; "month" -> 30 * n; "year" -> 365 * n; else -> 0
            }
            return ZonedDateTime.now().minusDays(days)
        }
        return listOf("MMMM d, yyyy", "MMM d, yyyy", "yyyy-MM-dd").firstNotNullOfOrNull { pattern ->
            runCatching {
                LocalDate.parse(age.trim(), DateTimeFormatter.ofPattern(pattern, Locale.US)).atStartOfDay(java.time.ZoneId.systemDefault())
            }.getOrNull()
        }
    }

    /** Current weather and today's range for the city in Settings, as one line of facts; null if unavailable. */
    fun weather(): String? = try {
        val city = settings.weatherCity
        val name = city.substringBefore(",").trim()
        val region = city.substringAfter(",", "").trim().lowercase()
        val results = JSONObject(get("https://geocoding-api.open-meteo.com/v1/search?count=10&name=" +
            URLEncoder.encode(name, "UTF-8"))).optJSONArray("results")
        val places = (0 until (results?.length() ?: 0)).map { results!!.getJSONObject(it) }
        val place = places.firstOrNull { region.isNotEmpty() &&
            region in (it.optString("admin1") + " " + it.optString("country")).lowercase() } ?: places.firstOrNull()
        if (place == null) null else {
            val data = JSONObject(get("https://api.open-meteo.com/v1/forecast?timezone=auto&forecast_days=1" +
                "&latitude=${place.getDouble("latitude")}&longitude=${place.getDouble("longitude")}" +
                "&current=temperature_2m,weather_code,wind_speed_10m,is_day&daily=temperature_2m_max,temperature_2m_min"))
            val cur = data.getJSONObject("current")
            val day = data.getJSONObject("daily")
            fun both(c: Double) = "%.0f°C (%.0f°F)".format(Locale.US, c, c * 9 / 5 + 32)
            val sky = WEATHER_CODES[cur.getInt("weather_code")] ?: "mixed weather"
            "${place.getString("name")}, ${place.optString("admin1", place.optString("country"))}: $sky, " +
                "${both(cur.getDouble("temperature_2m"))} right now (${if (cur.getInt("is_day") == 1) "day" else "night"}), " +
                "wind %.0f km/h; today ${both(day.getJSONArray("temperature_2m_min").getDouble(0))} to ".format(Locale.US, cur.getDouble("wind_speed_10m")) +
                "${both(day.getJSONArray("temperature_2m_max").getDouble(0))}."
        }
    } catch (e: Exception) {
        Log.w("SpotifyRJ", "Weather failed: ${e.message}")
        null
    }

    // ── The bulletin ────────────────────────────────────────────────────────

    /**
     * Everything for one bulletin: news + (maybe) weather -> parts in the host's words -> voiced -> wrapped in
     * the bulletin's jingles. [upcoming] is the song after the bulletin (its artist may get one story).
     */
    suspend fun build(host: Host, upcoming: Track?, withWeather: Boolean): Bulletin? = withContext(Dispatchers.IO) {
        val pieces = voice.newsPieces(host.station) ?: return@withContext null
        var pool = feedItems(host.key)
        if (upcoming != null) pool = runCatching { artistItems(upcoming.mainArtist) }.getOrDefault(emptyList()) + pool
        if (pool.isEmpty()) return@withContext null
        val seg = writer.writeNews(
            pool.map { it.forPrompt() }, if (withWeather) weather() else null, upcoming?.mainArtist,
            upcoming?.let { "\"${it.name}\" by ${it.artists}" },
        )
        val parts = listOf(seg.opening) + seg.stories + listOf(seg.closing)
        val voiced = parts.filter { it.isNotBlank() }.map { voice.synth(it, host) }
        Bulletin(assemble(voiced, pieces), 2, seg.script, seg.stories.size)
    }

    /**
     * intro, opening, story, chime, story, ..., closing, outro as one stereo clip at the jingles' rate. The clip
     * plays with the voice's loudness boost, so the jingles are scaled down by the same amount.
     */
    private fun assemble(voiced: List<GeneratedAudio>, pieces: Map<String, Pair<GeneratedAudio, Int>>): GeneratedAudio {
        val rate = pieces.getValue("intro").first.sampleRate
        val jingleGain = (JINGLE_GAIN * Math.pow(10.0, -settings.voiceBoostDb / 20.0)).toFloat()
        val out = ArrayList<FloatArray>()
        fun gap() = FloatArray((GAP_S * rate).toInt() * 2)
        fun jingle(name: String) {
            val (audio, channels) = pieces.getValue(name)
            out += FloatArray(audio.samples.size / channels * 2) { i ->
                val frame = i / 2
                audio.samples[if (channels == 2) frame * 2 + i % 2 else frame] * jingleGain
            }
        }
        fun speech(audio: GeneratedAudio) {
            val src = audio.samples
            val n = (src.size.toLong() * rate / audio.sampleRate).toInt()
            out += FloatArray(n * 2) { i ->
                val pos = (i / 2).toDouble() * (src.size - 1) / maxOf(n - 1, 1)
                val j = pos.toInt().coerceAtMost(src.size - 2)
                val frac = (pos - j).toFloat()
                src[j] + (src[j + 1] - src[j]) * frac
            }
        }
        jingle("intro"); out += gap()
        voiced.forEachIndexed { i, audio ->
            if (i in 2 until voiced.size - 1) { out += gap(); jingle("separator"); out += gap() } // between stories
            if (i == voiced.size - 1) out += gap()
            speech(audio)
        }
        out += gap(); jingle("outro")
        val all = FloatArray(out.sumOf { it.size })
        var at = 0
        for (piece in out) { piece.copyInto(all, at); at += piece.size }
        return GeneratedAudio(all, rate)
    }

    companion object {
        val FEEDS = mapOf(
            "rock" to mapOf(
                "Ultimate Classic Rock" to "https://ultimateclassicrock.com/feed/",
                "Loudwire" to "https://loudwire.com/feed/",
                "Rolling Stone" to "https://www.rollingstone.com/music/music-news/feed/",
                "Consequence" to "https://consequence.net/feed/",
            ),
            "pop" to mapOf(
                "Billboard" to "https://www.billboard.com/c/music/music-news/feed/",
                "E! News" to "https://www.eonline.com/syndication/feeds/rssfeeds/topstories.xml",
                "Rolling Stone" to "https://www.rollingstone.com/music/music-news/feed/",
                "NME" to "https://www.nme.com/news/music/feed",
            ),
        )
        val FEED_MAX_AGE: Duration = Duration.ofDays(7)

        /** Globally relevant news for every station (NPR left out: mostly US politics; BBC Science: mostly UK-local). */
        val WORLD_FEEDS = mapOf(
            "BBC News" to "https://feeds.bbci.co.uk/news/world/rss.xml",
            "BBC News (technology)" to "https://feeds.bbci.co.uk/news/technology/rss.xml",
            "The Guardian" to "https://www.theguardian.com/world/rss",
        )
        const val WORLD_MAX_PER_FEED = 6
        val WORLD_MAX_AGE: Duration = Duration.ofDays(2) // world news goes stale faster than music news
        const val SEARCH_MAX_DAYS = 14L
        const val JINGLE_GAIN = 0.65 // like the station jingles: mastered loud, brought into line with the voice
        const val GAP_S = 0.25 // breath between a jingle and the voice
        val WEATHER_CODES = mapOf(
            0 to "clear sky", 1 to "mainly clear", 2 to "partly cloudy", 3 to "overcast", 45 to "fog", 48 to "freezing fog",
            51 to "light drizzle", 53 to "drizzle", 55 to "heavy drizzle", 61 to "light rain", 63 to "rain", 65 to "heavy rain",
            71 to "light snow", 73 to "snow", 75 to "heavy snow", 80 to "rain showers", 81 to "rain showers",
            82 to "violent rain showers", 95 to "thunderstorm", 96 to "thunderstorm with hail", 99 to "thunderstorm with hail",
        )
    }
}
