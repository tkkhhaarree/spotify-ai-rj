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
    private fun stationIdInstruction(length: String?): String {
        if (linesSaid % Station.STATION_ID_EVERY != 1 || length == "one_liner") return Prompts.STATION_ID_NONE
        val useTagline = stationIdsGiven % Station.TAGLINE_EVERY == 0
        stationIdsGiven++
        val station = host.station
        if (!useTagline) return Prompts.stationIdPlain(station)
        return Prompts.stationIdTagline(station.taglines[taglinesUsed++ % station.taglines.size])
    }

    /** Time, station and pet-name instructions for the next thing the RJ says (and count it). */
    @Synchronized
    private fun shared(onAirInS: Double = 0.0, length: String? = null): List<String> {
        val parts = mutableListOf(timeInstruction(onAirInS), stationIdInstruction(length))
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
    private fun recentLines(): List<String> {
        if (history.isEmpty()) return emptyList()
        val recent = history.takeLast(RECENT_LINES)
        val s = host.station
        val repeated = repeatedPhrases(recent, skip = (listOf(s.name, s.frequencySpoken, host.rjName) + s.taglines).joinToString(" "))
        return listOf(Prompts.recentLines(recent)) + if (repeated.isNotEmpty()) listOf(Prompts.avoidPhrases(repeated)) else emptyList()
    }

    @Synchronized
    private fun remember(line: String) {
        history += line
    }

    /** What the RJ said recently, for the program director (to vary angles and set up callbacks). */
    @Synchronized
    fun recentForDirector(): List<String> = history.takeLast(DIRECTOR_RECENT_LINES)

    /** A prepared line that won't air (prepared ahead, then another song came on): out of his memory. */
    @Synchronized
    fun forget(line: String) {
        history.remove(line)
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

    /**
     * Ask Claude whether and when to talk over the current song, and what to say. [lyricsExcerpt] covers
     * [window] (earliest to latest seconds for the drop-in). [progressS]: where the song is now (negative: it
     * starts that far from now, prepared ahead), so a time check fits when it airs. [length]: one of
     * [Station.DROP_IN_LENGTHS]. [angle]: the director's idea for the line (else a topic from the rotation).
     */
    suspend fun planDropIn(
        current: Track, upcoming: Track?, lyricsExcerpt: String, progressS: Double, window: Pair<Double, Double>,
        length: String = "short", angle: String? = null, instrumental: String? = null,
    ): DropInPick =
        withContext(Dispatchers.IO) {
            val durationS = current.durationMs / 1000.0
            val topics = Prompts.DROP_IN_TOPICS.getValue(host.key)
            val topic = topics[linesSaid % topics.size]
            val parts = mutableListOf(Prompts.DROP_IN_GUIDE)
            val (earliestS, latestS) = window
            // The moment isn't picked yet: assume the middle of the window it'll be picked from.
            parts += shared((earliestS + latestS) / 2 - progressS, length)
            parts += Prompts.dropInSong(describe(current), durationS)
            if (upcoming != null) parts += Prompts.dropInUpcoming(describe(upcoming))
            // An instrumental track has no lyrics: any stretch once it has built up ([instrumental] says why we think so).
            parts += if (instrumental != null) Prompts.dropInInstrumental(instrumental) else Prompts.dropInLyrics(lyricsExcerpt)
            parts += Prompts.dropInTimingRules(earliestS, latestS)
            parts += Prompts.lengthGuide(length)
            if (angle != null) {
                parts += Prompts.briefAngle(angle)
            } else {
                parts += Prompts.dropInTopic(topic)
                if (topic != Prompts.TEASE_TOPIC) parts += Prompts.DROP_IN_NO_NEXT_SONG
            }
            parts += recentLines()

            // Medium effort: picking the moment means actually reading the timed lyrics.
            val format = BetaJsonOutputFormat.builder()
                .schema(BetaJsonOutputFormat.Schema.builder()
                    .putAllAdditionalProperties(Prompts.DROP_IN_SCHEMA.mapValues { JsonValue.from(it.value) })
                    .build())
                .build()
            val config = BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.MEDIUM).format(format).build()
            val response = ask(parts, config, maxTokens = 4000L)
            if (response.stopReason().orElse(null) == BetaStopReason.REFUSAL) {
                return@withContext DropInPick(false, "", "declined", 0.0, 0.0, 0.0, "")
            }
            fun read(r: BetaMessage): DropInPick {
                val json = JSONObject(r.text())
                return DropInPick(
                    dropIn = json.getBoolean("drop_in"),
                    moment = json.optString("moment"),
                    reason = json.optString("reason"),
                    momentStartS = json.optDouble("moment_start_seconds", 0.0),
                    momentEndS = json.optDouble("moment_end_seconds", 0.0),
                    startS = json.optDouble("start_seconds", 0.0),
                    line = clean(json.optString("line")),
                )
            }
            var pick = read(response)
            if (pick.dropIn && quotesLyrics(pick.line, lyricsExcerpt)) {
                // It repeated the song's lyrics ("four scandalous in a row"-style lines): one rewrite.
                val retry = ask(parts + Prompts.dropInNoQuote(pick.line), config, maxTokens = 4000L)
                if (retry.stopReason().orElse(null) != BetaStopReason.REFUSAL) pick = read(retry)
                if (pick.dropIn && quotesLyrics(pick.line, lyricsExcerpt)) pick = pick.copy(dropIn = false, reason = "kept quoting the lyrics")
            }
            // Claude once said yes with a moment past the window and the line "x": never voice that.
            if (pick.dropIn && pick.line.split(" ").count { it.isNotBlank() } < 3) {
                pick = pick.copy(dropIn = false, reason = "no usable line ('${pick.line}')")
            } else if (pick.dropIn && pick.startS !in (earliestS - 5)..latestS) {
                pick = pick.copy(dropIn = false, reason = "picked ${Lyrics.mmss(pick.startS)}, outside the window")
            }
            if (pick.dropIn && pick.line.isNotEmpty()) remember(pick.line)
            pick
        }

    // ── Program director ────────────────────────────────────────────────────

    /** The director's answer (see [Prompts.directorSchema]); the [Director] checks it against what's allowed. */
    data class DirectorPick(
        val choice: Moment, val length: String, val entry: String, val angle: String,
        val alsoDropIn: Boolean, val dropInLength: String, val dropInAngle: String, val reason: String,
        val angleType: String = "none", val dropInAngleType: String = "none",
    )

    /**
     * Ask Claude, as the station's program director, what this handover gets (see [Director]): the moment, how
     * long and about what, where a talk break comes in, and maybe a drop-in earlier in the song as well.
     * [lyricsExcerpt]: the song's timed lyrics from [lyricsFromS] on. [lengths]: what's allowed per moment.
     * [entries]: the ways into a talk break that can be delivered. [extraWindow]: when a second moment is
     * possible, where its drop-in must go (null: not possible).
     */
    suspend fun chooseMoment(
        current: Track, upcoming: Track, lyricsExcerpt: String?, introS: Double?, introKnown: Boolean,
        history: List<String>, bag: Map<Moment, Int>, options: List<Moment>, ahead: List<String>, borrowed: Boolean,
        shape: String?, lyricsFromS: Double, lengths: Map<Moment, List<String>>, entries: List<String>,
        extraWindow: Pair<Double, Double>?, angleTypes: List<String>,
        instrumental: String? = null, nextInstrumental: String? = null,
    ): DirectorPick = withContext(Dispatchers.IO) {
        val now = LocalDateTime.now()
        val parts = mutableListOf(
            Prompts.directorNow(now, partOfDay(now.hour)),
            Prompts.directorCurrent(describe(current), current.durationMs / 1000.0),
        )
        if (shape != null) parts += Prompts.directorShape(shape)
        parts += lyricsExcerpt?.let { Prompts.directorLyrics(Lyrics.mmss(lyricsFromS).dropLast(2), it) }
            ?: instrumental?.let(Prompts::directorInstrumental) ?: Prompts.DIRECTOR_NO_LYRICS
        val intro = when {
            nextInstrumental != null && (introS == null || introS < 1.5) -> Prompts.directorIntroInstrumental(nextInstrumental)
            !introKnown -> Prompts.DIRECTOR_INTRO_UNKNOWN
            introS == null || introS < 1.5 -> Prompts.DIRECTOR_INTRO_NONE
            else -> Prompts.directorIntro(introS)
        }
        parts += Prompts.directorNext(describe(upcoming), intro)
        if (ahead.isNotEmpty()) parts += Prompts.directorAhead(ahead.map(::unescape))
        parts += if (history.isEmpty()) Prompts.DIRECTOR_HISTORY_NONE else Prompts.directorHistory(history)
        val said = recentForDirector()
        if (said.isNotEmpty()) parts += Prompts.directorRecentLines(said)
        val shown = listOf(Moment.TALK_BREAK, Moment.DROP_IN).mapNotNull { m ->
            val allowed = lengths[m].orEmpty()
            if (allowed.isEmpty() || m !in options) return@mapNotNull null
            var names = allowed.joinToString(", ")
            if (m == Moment.TALK_BREAK && "one_liner" !in allowed) names += Prompts.DIRECTOR_LONGER_DUE
            else if (m == Moment.TALK_BREAK && "long" !in allowed) names += Prompts.DIRECTOR_NO_LONG
            "${KEYS.getValue(m).replace('_', ' ')}: $names"
        }
        if (shown.isNotEmpty()) parts += Prompts.directorLengths(shown.joinToString("; "))
        parts += Prompts.directorAngleTypes(angleTypes)
        if (extraWindow != null) {
            parts += Prompts.directorExtraOk(Lyrics.mmss(extraWindow.first).dropLast(2), Lyrics.mmss(extraWindow.second).dropLast(2))
        }
        if (Moment.TALK_BREAK in options) parts += Prompts.directorEntries(entries)
        val left = bag.filterValues { it > 0 }
        val counts = left.entries.joinToString(", ") { (m, n) -> "$n ${KEYS.getValue(m).replace('_', ' ')}" }.ifEmpty { "none" }
        parts += Prompts.directorBag(left.values.sum(), Station.FORMAT_MIX.values.sum(), counts)
        if (borrowed) parts += Prompts.DIRECTOR_BORROWED
        if (options.size < 4) parts += Prompts.directorOptions(options.joinToString(", ") { KEYS.getValue(it).replace('_', ' ') })
        parts += Prompts.DIRECTOR_DECIDE
        val format = BetaJsonOutputFormat.builder()
            .schema(BetaJsonOutputFormat.Schema.builder()
                .putAllAdditionalProperties(Prompts.directorSchema(options.map { KEYS.getValue(it) }, entries, angleTypes)
                    .mapValues { JsonValue.from(it.value) })
                .build())
            .build()
        val response = ask(
            parts, BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.LOW).format(format).build(), 2000L,
            system = Prompts.directorSystem(host),
        )
        val json = JSONObject(response.text())
        DirectorPick(
            choice = KEYS.entries.first { it.value == json.getString("choice") }.key,
            length = json.optString("length", "none"),
            entry = json.optString("entry", "none"),
            angle = unescape(json.optString("angle")).trim(),
            alsoDropIn = json.optBoolean("also_drop_in", false),
            dropInLength = json.optString("drop_in_length", "none"),
            dropInAngle = unescape(json.optString("drop_in_angle")).trim(),
            reason = json.optString("reason"),
            angleType = json.optString("angle_type", "none"),
            dropInAngleType = json.optString("drop_in_angle_type", "none"),
        )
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

    /**
     * A switchover link, [length] long ([Station.LENGTHS]). With [introS] (the next song's instrumental intro),
     * it's sized to finish as the next song's vocals start ([postTotal]). [angle]: the director's idea for it.
     * [entry]: where he comes in: "over_end", "outro" (as the singing ends, over the [tailS] instrumental outro;
     * use the length from [outroPlan]) or "cold" (after the song ends, music paused).
     */
    suspend fun writeLink(
        ended: Track?, upcoming: Track, introS: Double? = null, onAirInS: Double = 0.0, length: String = "standard",
        angle: String? = null, entry: String = "over_end", tailS: Double? = null, nextInstrumental: Boolean = false,
    ): String =
        withContext(Dispatchers.IO) {
            val parts = mutableListOf(Prompts.SWITCHOVER_GUIDE)
            parts += shared(onAirInS, length)
            parts += Prompts.lengthGuide(length)
            if (entry == "cold") {
                parts += Prompts.SWITCHOVER_COLD
            } else if (entry == "outro" && tailS != null) {
                val total = outroPlan(length, tailS, introS).second
                parts += if (introS != null && kotlin.math.abs(total - (tailS + introS)) < 1) {
                    Prompts.switchoverOutroPost(tailS, introS, total)
                } else {
                    val then = when {
                        total < tailS -> Prompts.OUTRO_THEN_SONG_PLAYS_ON
                        introS != null -> Prompts.outroThenIntroPlaysOn(introS)
                        else -> Prompts.OUTRO_THEN_NEXT_SONG
                    }
                    Prompts.switchoverOutro(tailS, then, total)
                }
            } else if (nextInstrumental) {
                parts += Prompts.SWITCHOVER_INTO_INSTRUMENTAL
            } else if (introS != null) {
                val total = postTotal(length, introS)
                parts += if (total == null) Prompts.switchoverIntroOutlasts(introS) else Prompts.switchoverHitThePost(introS, total)
            }
            if (angle != null) parts += Prompts.briefAngle(angle)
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

    // unescape: Spotify sent "Joan Jett &amp; the Blackhearts" (the voice would say "amp").
    private fun describe(t: Track) = unescape("\"${t.name}\" by ${t.artists} (album \"${t.album}\", ${t.year})")

    companion object {
        /** The director's names for each [Moment] (same as the PC's). */
        val KEYS = mapOf(
            Moment.STRAIGHT to "straight", Moment.STATION_ID to "station_id",
            Moment.TALK_BREAK to "talk_break", Moment.DROP_IN to "drop_in",
        )

        /** How many of the RJ's recent lines he sees, so he doesn't repeat jokes (3 was too few). */
        const val RECENT_LINES = 10
        const val DIRECTOR_RECENT_LINES = 8 // ...and how many the director sees, to vary angles and plan callbacks

        private const val OVER_A_AIM_S = 4.0 // hitting the post: talk over at least this much of the ending song
        private const val DROP_IN_FIRST_S = 30.0 // a drop-in comes no earlier than this into the song
        private const val DROP_IN_END_S = 15.0 // ...and finishes at least this long before the end
        /** A drop-in in a song that also has a talk break or ID at its end finishes at least this long before it. */
        const val DROP_IN_BEFORE_BREAK_S = 45.0

        /**
         * Where in the song a drop-in may go: from when it can be ready ([prepS] after [progressS]; negative
         * progress = the song starts that far from now) and at least [DROP_IN_FIRST_S] in, to [DROP_IN_END_S]
         * before the end ([beforeBreak]: [DROP_IN_BEFORE_BREAK_S], clear of the song's ending).
         */
        fun dropInWindow(durationS: Double, progressS: Double, prepS: Double, beforeBreak: Boolean = false) =
            maxOf(progressS + prepS, DROP_IN_FIRST_S) to durationS - if (beforeBreak) DROP_IN_BEFORE_BREAK_S else DROP_IN_END_S

        /**
         * Hitting the post: how long the talk break should run (over the end of this song + the next song's
         * [introS]) within [length]'s range; null if the intro outlasts the break (he stops before the vocals).
         */
        fun postTotal(length: String, introS: Double): Double? {
            val (lo, hi) = Station.LENGTHS.getValue(length)
            if (introS > hi) return null
            return (introS + OVER_A_AIM_S).coerceIn(lo.toDouble(), hi.toDouble())
        }

        /**
         * An outro entry: the length to use and how long it should run, aiming to cover the [tailS] outro and
         * the next song's intro; a length too long for that comes down to one that fits.
         */
        fun outroPlan(length: String, tailS: Double, introS: Double?): Pair<String, Double> {
            val want = tailS + (introS ?: 3.0) // no intro: run a little into the next song
            val order = Station.LENGTHS.keys.toList()
            var l = length
            while (Station.LENGTHS.getValue(l).first > want && order.indexOf(l) > 0) l = order[order.indexOf(l) - 1]
            val (lo, hi) = Station.LENGTHS.getValue(l)
            return l to want.coerceIn(lo.toDouble(), hi.toDouble())
        }

        private val WORD = Regex("[a-z0-9']+")
        private val LYRIC_ROW = Regex("""^\[\d+:[\d.]+] (.*)$""")
        private const val QUOTE_WORDS = 4 // a drop-in line repeating this many words in a row from the lyrics quotes them

        /** Does [line] repeat [QUOTE_WORDS] or more words in a row from the lyrics in [lyricsExcerpt]? */
        fun quotesLyrics(line: String, lyricsExcerpt: String): Boolean {
            val sung = mutableSetOf<List<String>>()
            for (row in lyricsExcerpt.lines()) {
                val m = LYRIC_ROW.find(row.trim()) ?: continue
                val words = WORD.findAll(m.groupValues[1].lowercase()).map { it.value }.toList()
                for (i in 0..words.size - QUOTE_WORDS) sung += words.subList(i, i + QUOTE_WORDS)
            }
            val words = WORD.findAll(line.lowercase()).map { it.value }.toList()
            return (0..words.size - QUOTE_WORDS).any { words.subList(it, it + QUOTE_WORDS) in sung }
        }

        private val COMMON = ("the a an and or of to in on at for with is it it's its that this you your i i'm we so but " +
            "just be are was up out all my me he she they his her them our as by from not no").split(" ").toSet()

        /**
         * Three-word phrases that turn up in two or more of [lines] (a host's verbal tics), leaving out phrases that
         * are mostly common words or come from [skip] (the station name and taglines, which code asks for).
         */
        fun repeatedPhrases(lines: List<String>, skip: String = "", n: Int = 3, most: Int = 6): List<String> {
            val skipWords = WORD.findAll(skip.lowercase()).map { it.value }.toSet()
            val seen = mutableMapOf<List<String>, Int>()
            for (line in lines) {
                val words = WORD.findAll(line.lowercase()).map { it.value }.toList()
                (0..words.size - n).map { words.subList(it, it + n) }.toSet().forEach { seen[it] = (seen[it] ?: 0) + 1 }
            }
            return seen.filter { (gram, count) ->
                count >= 2 && gram.count { it in COMMON } < 2 && !gram.all { it in skipWords || it in COMMON }
            }.keys.map { it.joinToString(" ") }.sorted().take(most)
        }

        /** HTML entities in Spotify's names ("&amp;"), which Claude copies into its replies. */
        fun unescape(text: String) = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
            .replace("&quot;", "\"").replace("&#39;", "'").replace("&#x27;", "'")

        /** Let the moment play at least this long before the RJ comes in. */
        const val SETTLE_IN_S = 2.5

        /**
         * What the voice should read: no stray quote marks, braces or brackets wrapped around (or left
         * dangling on) the line, no HTML-ish tags (Sonnet once ended a drop-in line with "</br>"), and no
         * leaked field names ("moment_start_seconds_placeholder").
         */
        fun clean(line: String) = unescape(line)
            .replace(Regex("</?[A-Za-z][^>]*>"), " ")
            .replace(Regex("[A-Za-z0-9]*_[A-Za-z0-9_]*"), " ") // leaked field names (spoken English has no underscores)
            .replace(Regex("[\u200B-\u200F\u2060\uFEFF]"), "") // zero-width characters (Sonnet ended lines with U+200B)
            .replace(Regex("[\u0000-\u0008\u000B-\u001F\u007F]"), "") // control characters (a line once ended in a NUL)
            .replace(Regex("\\s+"), " ")
            .trim().trim('"', '“', '”', '{', '}', '[', ']').trim()
            // Leftovers after a closing quote (Sonnet ended a line with `go.”,`): keep the sentence's own punctuation.
            .replace(Regex("(?<=[.!?])[\"“”{}\\[\\],;\\s]+$"), "").trim()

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
