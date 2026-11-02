package com.example.spotifyrj.rj

import com.anthropic.client.AnthropicClient
import com.anthropic.client.okhttp.AnthropicOkHttpClient
import com.anthropic.core.JsonValue
import com.anthropic.models.beta.messages.BetaJsonOutputFormat
import com.anthropic.models.beta.messages.BetaMessage
import com.anthropic.models.beta.messages.BetaOutputConfig
import com.anthropic.models.beta.messages.BetaStopReason
import com.anthropic.models.beta.messages.MessageCreateParams
import com.example.spotifyrj.BuildConfig
import com.example.spotifyrj.spotify.Track
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.time.LocalDateTime

/**
 * Decides what the RJ is asked to say, and asks Claude. Kotlin port of rj/writer.py; all prompt
 * text lives in [Prompts]. [model] is read for each request (the Settings choice); the host is set
 * per show ([startShow]).
 */
class RJWriter(private val model: () -> String) {
    @Volatile var host: Host = Hosts.ROCK
        private set
    private val client: AnthropicClient = AnthropicOkHttpClient.builder()
        .apiKey(BuildConfig.ANTHROPIC_API_KEY)
        .build()
    private val history = mutableListOf<String>() // what he said recently, so he doesn't repeat himself
    private var linesSaid = 0 // everything he's asked to say counts: switchovers and drop-ins
    private var stationIdsGiven = 0
    private var taglinesUsed = 0

    /** A show is starting with [host]. A different host starts with a clean memory (not the other RJ's lines). */
    @Synchronized
    fun startShow(host: Host) {
        if (host != this.host) {
            history.clear()
            linesSaid = 0
            stationIdsGiven = 0
            taglinesUsed = 0
        }
        this.host = host
    }

    /** Claude's answer to a drop-in request (see [Prompts.DROP_IN_SCHEMA]). */
    data class DropInPick(
        val dropIn: Boolean,
        val moment: String,
        val reason: String,
        val momentStartS: Double,
        val momentEndS: Double,
        val startS: Double,
        val line: String,
    )

    // ── Shared per-request instructions ─────────────────────────────────────

    /** [onAirInS]: how far from now the line will be heard, so a time check fits the moment it airs. */
    private fun timeInstruction(onAirInS: Double): String {
        val now = LocalDateTime.now().plusSeconds(maxOf(onAirInS, 0.0).toLong())
        return if (linesSaid % Station.TIME_CHECK_EVERY == 0) Prompts.timeCheck(now, spokenTime(now), partOfDay(now.hour))
        else Prompts.partOfDay(now, partOfDay(now.hour))
    }

    /** Real RJs drop the station name now and then, not every time; we pick which lines do. */
    private fun stationIdInstruction(): String {
        if (linesSaid % Station.STATION_ID_EVERY != 1) return Prompts.STATION_ID_NONE
        val useTagline = stationIdsGiven % Station.TAGLINE_EVERY == 0
        stationIdsGiven++
        val station = host.station
        if (!useTagline) return Prompts.stationIdPlain(station)
        return Prompts.stationIdTagline(station.taglines[taglinesUsed++ % station.taglines.size])
    }

    /** Time, station and pet-name instructions for the next thing the RJ says (and count it). */
    @Synchronized
    private fun shared(onAirInS: Double = 0.0): List<String> {
        val parts = mutableListOf(timeInstruction(onAirInS), stationIdInstruction())
        // Left to themselves, chatty hosts use a pet name in every line; we allow one now and then.
        if (host.petNameEvery > 0) {
            parts += if (linesSaid % host.petNameEvery == 0) Prompts.PET_NAME_OK else Prompts.PET_NAME_NONE
        }
        // Offset from the pet-name lines, so the one cheeky line doesn't get both.
        val every = host.swearEvery
        if (every > 0) { // 0 = not rationed: the personality decides
            parts += if (linesSaid % every == every / 2) Prompts.SWEAR_OK else Prompts.SWEAR_NONE
        }
        linesSaid++
        return parts
    }

    @Synchronized
    private fun recentLines(): List<String> =
        if (history.isEmpty()) emptyList() else listOf(Prompts.recentLines(history.takeLast(RECENT_LINES)))

    @Synchronized
    private fun remember(line: String) {
        history += line
    }

    private fun ask(
        parts: List<String>, outputConfig: BetaOutputConfig, maxTokens: Long, system: String = Prompts.persona(host),
    ): BetaMessage {
        val params = MessageCreateParams.builder()
            .model(model())
            .maxTokens(maxTokens)
            .system(system)
            .outputConfig(outputConfig)
            .addBeta("server-side-fallback-2026-07-01")
            .fallbacksDefault()
            .addUserMessage(parts.joinToString("\n\n"))
            .build()
        return client.beta().messages().create(params)
    }

    private fun BetaMessage.text() = content().mapNotNull { it.text().orElse(null)?.text() }.joinToString("")

    // ── Mid-song drop-in ────────────────────────────────────────────────────

    /** Ask Claude whether and when to talk over the current song's ending, and what to say. */
    suspend fun planDropIn(current: Track, upcoming: Track?, lyricsExcerpt: String, progressS: Double = 0.0): DropInPick =
        withContext(Dispatchers.IO) {
            val durationS = current.durationMs / 1000.0
            val topics = Prompts.DROP_IN_TOPICS.getValue(host.key)
            val topic = topics[linesSaid % topics.size]
            val parts = mutableListOf(Prompts.DROP_IN_GUIDE)
            val earliestS = maxOf(durationS / 2, durationS - 100)
            val latestS = durationS - 15
            // The moment isn't picked yet: assume the middle of the window it'll be picked from.
            parts += shared((earliestS + latestS) / 2 - progressS)
            parts += Prompts.dropInSong(describe(current), durationS)
            if (upcoming != null) parts += Prompts.dropInUpcoming(describe(upcoming))
            parts += Prompts.dropInLyrics(lyricsExcerpt)
            parts += Prompts.dropInTimingRules(earliestS, latestS)
            parts += Prompts.dropInTopic(topic)
            if (topic != Prompts.TEASE_TOPIC) parts += Prompts.DROP_IN_NO_NEXT_SONG
            parts += recentLines()

            // Medium effort: picking the moment means actually reading the timed lyrics.
            val format = BetaJsonOutputFormat.builder()
                .schema(BetaJsonOutputFormat.Schema.builder()
                    .putAllAdditionalProperties(Prompts.DROP_IN_SCHEMA.mapValues { JsonValue.from(it.value) })
                    .build())
                .build()
            val response = ask(
                parts,
                BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.MEDIUM).format(format).build(),
                maxTokens = 4000L,
            )
            if (response.stopReason().orElse(null) == BetaStopReason.REFUSAL) {
                return@withContext DropInPick(false, "", "declined", 0.0, 0.0, 0.0, "")
            }
            val json = JSONObject(response.text())
            val pick = DropInPick(
                dropIn = json.getBoolean("drop_in"),
                moment = json.optString("moment"),
                reason = json.optString("reason"),
                momentStartS = json.optDouble("moment_start_seconds", 0.0),
                momentEndS = json.optDouble("moment_end_seconds", 0.0),
                startS = json.optDouble("start_seconds", 0.0),
                line = clean(json.optString("line")),
            )
            if (pick.dropIn && pick.line.isNotEmpty()) remember(pick.line)
            pick
        }

    // ── Program director ────────────────────────────────────────────────────

    /** Ask Claude, as the station's program director, what this handover gets (see [Director]). */
    suspend fun chooseMoment(
        current: Track, upcoming: Track, lyricsExcerpt: String?, introS: Double?, introKnown: Boolean,
        history: List<String>, bag: Map<Moment, Int>, options: List<Moment>, ahead: List<String>, borrowed: Boolean,
    ): Pair<Moment, String> = withContext(Dispatchers.IO) {
        val parts = mutableListOf(Prompts.directorCurrent(describe(current), current.durationMs / 1000.0))
        parts += lyricsExcerpt?.let(Prompts::directorLyrics) ?: Prompts.DIRECTOR_NO_LYRICS
        val intro = when {
            !introKnown -> Prompts.DIRECTOR_INTRO_UNKNOWN
            introS == null || introS < 1.5 -> Prompts.DIRECTOR_INTRO_NONE
            else -> Prompts.directorIntro(introS)
        }
        parts += Prompts.directorNext(describe(upcoming), intro)
        if (ahead.isNotEmpty()) parts += Prompts.directorAhead(ahead)
        parts += if (history.isEmpty()) Prompts.DIRECTOR_HISTORY_NONE else Prompts.directorHistory(history)
        val left = bag.filterValues { it > 0 }
        val counts = left.entries.joinToString(", ") { (m, n) -> "$n ${KEYS.getValue(m).replace('_', ' ')}" }.ifEmpty { "none" }
        parts += Prompts.directorBag(left.values.sum(), Station.FORMAT_MIX.values.sum(), counts)
        if (borrowed) parts += Prompts.DIRECTOR_BORROWED
        if (options.size < 4) parts += Prompts.directorOptions(options.joinToString(", ") { KEYS.getValue(it).replace('_', ' ') })
        parts += Prompts.DIRECTOR_DECIDE
        val format = BetaJsonOutputFormat.builder()
            .schema(BetaJsonOutputFormat.Schema.builder()
                .putAllAdditionalProperties(Prompts.directorSchema(options.map { KEYS.getValue(it) }).mapValues { JsonValue.from(it.value) })
                .build())
            .build()
        val response = ask(
            parts, BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.LOW).format(format).build(), 2000L,
            system = Prompts.directorSystem(host),
        )
        val json = JSONObject(response.text())
        val choice = KEYS.entries.first { it.value == json.getString("choice") }.key
        choice to json.optString("reason")
    }

    // ── News bulletin (see [News]) ──────────────────────────────────────────

    data class NewsParts(val opening: String, val stories: List<String>, val closing: String, val script: String)

    /** The bulletin in the host's words, in parts (a chime plays between stories). */
    fun writeNews(items: List<String>, weather: String?, nextArtist: String?, upcoming: String?): NewsParts {
        val parts = mutableListOf(Prompts.NEWS_GUIDE)
        parts += shared()
        if (weather != null) parts += Prompts.newsWeather(weather)
        parts += Prompts.newsItems(items)
        if (nextArtist != null) parts += Prompts.newsNextArtist(nextArtist)
        if (upcoming != null) parts += Prompts.newsUpcoming(upcoming)
        parts += recentLines()
        val format = BetaJsonOutputFormat.builder()
            .schema(BetaJsonOutputFormat.Schema.builder()
                .putAllAdditionalProperties(Prompts.NEWS_SCHEMA.mapValues { JsonValue.from(it.value) })
                .build())
            .build()
        val response = ask(parts, BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.MEDIUM).format(format).build(), 4000L)
        val json = JSONObject(response.text())
        val stories = json.getJSONArray("stories").let { a -> (0 until a.length()).map { clean(a.getString(it)) } }
            .filter { it.isNotBlank() }
        val opening = clean(json.optString("opening"))
        val closing = clean(json.optString("closing"))
        val script = (listOf(opening) + stories + listOf(closing)).joinToString(" / ")
        remember(script)
        return NewsParts(opening, stories, closing, script)
    }

    /**
     * A web search (Claude's server-side tool) for [prompt]: the reply text, and each search result's page age
     * by url (so dates can be checked in code; the basic tool, which lets Claude see the results directly).
     */
    fun searchNews(prompt: String): Pair<String, Map<String, String>> {
        val ages = mutableMapOf<String, String>()
        var builder = MessageCreateParams.builder()
            .model(model())
            .maxTokens(8000L)
            .addTool(com.anthropic.models.beta.messages.BetaWebSearchTool20250305.builder().maxUses(4L).build())
            .outputConfig(BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.MEDIUM).build())
            .addBeta("server-side-fallback-2026-07-01")
            .fallbacksDefault()
            .addUserMessage(prompt)
        var response: BetaMessage
        var turns = 0
        while (true) {
            response = client.beta().messages().create(builder.build())
            for (block in response.content()) {
                val result = block.webSearchToolResult().orElse(null) ?: continue
                if (result.content().isResultBlocks()) {
                    for (r in result.content().asResultBlocks()) r.pageAge().orElse(null)?.let { ages[r.url()] = it }
                }
            }
            // A long server-tool turn can pause; resume it.
            if (response.stopReason().orElse(null) != BetaStopReason.PAUSE_TURN || ++turns >= 4) break
            builder = builder.addMessage(response.toParam())
        }
        return response.text() to ages
    }

    // ── Switchover link ─────────────────────────────────────────────────────

    /** A switchover link. With [introS]/[totalS], it's sized to finish as the next song's vocals start. */
    suspend fun writeLink(
        ended: Track?, upcoming: Track, introS: Double? = null, totalS: Double? = null, onAirInS: Double = 0.0,
    ): String =
        withContext(Dispatchers.IO) {
            val parts = mutableListOf(Prompts.SWITCHOVER_GUIDE)
            parts += shared(onAirInS)
            if (introS != null && totalS != null) parts += Prompts.switchoverHitThePost(introS, totalS)
            parts += if (ended != null) Prompts.switchoverSongs(describe(ended), describe(upcoming))
            else Prompts.switchoverUpcomingOnly(describe(upcoming))
            parts += recentLines()
            parts += Prompts.SWITCHOVER_WRITE_NOW

            // Short creative line; keep latency down.
            val response = ask(parts, BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.LOW).build(), 2000L)
            val line = if (response.stopReason().orElse(null) == BetaStopReason.REFUSAL) {
                Prompts.switchoverFallback(describe(upcoming))
            } else {
                clean(response.text())
            }
            remember(line)
            line
        }

    private fun describe(t: Track) = "\"${t.name}\" by ${t.artists} (album \"${t.album}\", ${t.year})"

    companion object {
        /** The director's names for each [Moment] (same as the PC's). */
        val KEYS = mapOf(
            Moment.STRAIGHT to "straight", Moment.STATION_ID to "station_id",
            Moment.TALK_BREAK to "talk_break", Moment.DROP_IN to "drop_in",
        )

        /** How many of the RJ's recent lines he sees, so he doesn't repeat jokes (3 was too few). */
        const val RECENT_LINES = 10

        /** Let the moment play at least this long before the RJ comes in. */
        const val SETTLE_IN_S = 2.5

        /**
         * What the voice should read: no stray quote marks, braces or brackets wrapped around (or left
         * dangling on) the line, no HTML-ish tags (Sonnet once ended a drop-in line with "</br>"), and no
         * leaked field names ("moment_start_seconds_placeholder").
         */
        fun clean(line: String) = line.replace(Regex("</?[A-Za-z][^>]*>"), " ")
            .replace(Regex("[A-Za-z0-9]*_[A-Za-z0-9_]*"), " ") // leaked field names (spoken English has no underscores)
            .replace(Regex("\\s+"), " ")
            .trim().trim('"', '“', '”', '{', '}', '[', ']').trim()

        private val HOURS = listOf("midnight", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
            "ten", "eleven", "noon")

        /**
         * The time the way a radio host says it, to the nearest quarter: "just gone eleven", "coming up to
         * half past five", "quarter to nine", "midnight". (Left to itself, Claude rounds 5:23 to "gone half five".)
         */
        fun spokenTime(t: LocalDateTime): String {
            val minutes = t.hour * 60 + t.minute
            val quarter = Math.round(minutes / 15.0).toInt() * 15
            val off = minutes - quarter
            val h = (quarter % (24 * 60)) / 60
            val m = quarter % 60
            fun name(hour: Int) = if (hour == 0 || hour == 12) HOURS[hour] else HOURS[if (hour % 12 == 0) 12 else hour % 12]
            val mark = when (m) {
                0 -> if (h == 0 || h == 12) name(h) else "${name(h)} o'clock"
                15 -> "quarter past ${name(h)}"
                30 -> "half past ${name(h)}"
                else -> "quarter to ${name((h + 1) % 24)}"
            }
            return when {
                kotlin.math.abs(off) <= 2 -> mark
                off > 0 -> "just gone $mark"
                else -> "coming up to $mark"
            }
        }

        /** Midnight to 5 a.m. is still "late night", not "morning" (otherwise: "before coffee" jokes at 12:30 a.m.). */
        fun partOfDay(hour: Int) = when {
            hour < 5 -> "late night, after midnight"
            hour < 12 -> "morning"
            hour < 17 -> "afternoon"
            hour < 21 -> "evening"
            else -> "night"
        }

        /**
         * Where to actually start talking, given how long the voiced line really is.
         *
         * Claude picks the moment and a start; the voiced line's real length is only known later.
         * Keep the start a little into the moment (let the hook land), and if the line would run
         * past the end of the moment, move it earlier as far as that rule allows.
         * Returns (start seconds, note), where the note says what was adjusted, if anything.
         */
        fun fitDropIn(pick: DropInPick, speechS: Double): Pair<Double, String> {
            val mStart = pick.momentStartS
            val mEnd = pick.momentEndS
            var start = pick.startS
            val notes = mutableListOf<String>()
            if (start < mStart + SETTLE_IN_S) {
                start = mStart + SETTLE_IN_S
                notes += "moved later to let the moment land"
            }
            if (start + speechS > mEnd && start > mStart + SETTLE_IN_S) {
                start = maxOf(mStart + SETTLE_IN_S, mEnd - speechS)
                notes += "moved earlier to finish inside the moment"
            }
            if (start + speechS > mEnd + 1) notes += "runs %.1fs past the moment".format(java.util.Locale.US, start + speechS - mEnd)
            return start to notes.joinToString("; ")
        }
    }
}
