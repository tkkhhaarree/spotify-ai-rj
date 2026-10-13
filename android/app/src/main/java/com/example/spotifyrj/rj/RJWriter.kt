package com.example.spotifyrj.rj

import com.anthropic.client.AnthropicClient
import com.anthropic.client.okhttp.AnthropicOkHttpClient
import com.anthropic.models.beta.messages.BetaOutputConfig
import com.anthropic.models.beta.messages.BetaStopReason
import com.anthropic.models.beta.messages.MessageCreateParams
import com.example.spotifyrj.BuildConfig
import com.example.spotifyrj.spotify.Track
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/** Writes the RJ's lines between songs using Claude. Kotlin port of rj/writer.py. */
class RJWriter(private val settings: RJSettings) {
    private val client: AnthropicClient = AnthropicOkHttpClient.builder()
        .apiKey(BuildConfig.ANTHROPIC_API_KEY)
        .build()
    private val history = mutableListOf<String>() // recent lines, so the RJ doesn't repeat themselves
    private var linesSaid = 0
    private var stationIdsGiven = 0
    private var taglinesUsed = 0

    suspend fun writeLink(ended: Track?, upcoming: Track): String = withContext(Dispatchers.IO) {
        val now = LocalDateTime.now()
        val parts = mutableListOf(SWITCHOVER_GUIDE)
        parts += if (linesSaid % Station.TIME_CHECK_EVERY == 0) {
            "Local time: ${now.format(DateTimeFormatter.ofPattern("EEEE hh:mm a"))}. " +
                "You may give a quick time check if it fits naturally."
        } else {
            "It's ${now.format(DateTimeFormatter.ofPattern("EEEE"))} ${partOfDay(now.hour)} " +
                "(background only: don't mention the time, the day, or the weekend this time)."
        }
        parts += stationIdInstruction()
        linesSaid++
        if (ended != null) parts += "The song that just finished: ${describe(ended)}."
        parts += "The song coming up next: ${describe(upcoming)}."
        if (history.isNotEmpty()) {
            parts += "The last few things you said on air (don't repeat their jokes or phrasing):\n" +
                history.takeLast(3).joinToString("\n") { "- $it" }
        }
        parts += "Write what you'll say now. Reply with only the words you'll say on air."

        val params = MessageCreateParams.builder()
            .model(settings.model)
            .maxTokens(2000L)
            .system(PERSONA)
            .outputConfig(BetaOutputConfig.builder().effort(BetaOutputConfig.Effort.LOW).build()) // short line; keep latency down
            .addBeta("server-side-fallback-2026-07-01")
            .fallbacksDefault()
            .addUserMessage(parts.joinToString("\n\n"))
            .build()
        val response = client.beta().messages().create(params)

        val line = if (response.stopReason().orElse(null) == BetaStopReason.REFUSAL) {
            "Up next, ${describe(upcoming)}. Enjoy."
        } else {
            response.content().mapNotNull { it.text().orElse(null)?.text() }.joinToString("").trim()
        }
        history += line
        line
    }

    /** Midnight to 5 a.m. is still "late night", not "morning". */
    private fun partOfDay(hour: Int) = when {
        hour < 5 -> "late night, after midnight"
        hour < 12 -> "morning"
        hour < 17 -> "afternoon"
        hour < 21 -> "evening"
        else -> "night"
    }

    /**
     * Real RJs drop the station name now and then, not every time. We decide which lines
     * carry a station ID (and which of those also get a tagline) so it stays occasional.
     */
    private fun stationIdInstruction(): String {
        if (linesSaid % Station.STATION_ID_EVERY != 1) {
            return "Don't mention the station name this time."
        }
        val useTagline = stationIdsGiven % Station.TAGLINE_EVERY == 0
        stationIdsGiven++
        if (!useTagline) {
            return "Work in a quick, natural station ID this time " +
                "(for example \"you're on ${Station.NAME}, ${Station.FREQUENCY_SPOKEN}\"). No tagline this time."
        }
        val tagline = Station.TAGLINES[taglinesUsed++ % Station.TAGLINES.size]
        return "Work in a natural station ID this time, using the station's tagline \"$tagline\" " +
            "(say it as written; it can open or close what you say)."
    }

    private fun describe(t: Track) = "\"${t.name}\" by ${t.artists} (album \"${t.album}\", ${t.year})"

    companion object {
        // PERSONA and SWITCHOVER_GUIDE mirror rj/prompts.py (the PC version keeps all prompt text there).
        val PERSONA = """
            You are "RJ Nova", the late-night host on ${Station.NAME} ${Station.FREQUENCY}, a fictional radio
            station playing ${Station.FORMAT}. You're on air for a single listener. You talk between songs,
            and sometimes over the end of a song, like a real radio host. If a song from outside the
            station's usual era or genre comes up, just roll with it.

            How you talk:
            - Your humor is observational, like a funny friend riffing, not a comedian telling jokes. Notice something
              amusing about everyday life, culture, or the moment a song lives in (what people were wearing, doing,
              or worrying about back then, how we listen to music now, the small absurdities of modern life).
            - Dry, relaxed and confident. Let the funny part land on its own; don't announce it, explain it, or laugh at it.
            - No forced jokes: no puns for their own sake, no setup-and-punchline, no "speaking of..." segues. If nothing
              genuinely funny comes to mind, an easygoing, warm line is better than a strained joke.
            - Vary how you open; don't fall into the same pattern every time.
            - Only state facts you're confident about. If you're unsure about a song or artist, talk about the vibe
              or the moment instead.
            - When you mention the frequency, say it in words: "${Station.FREQUENCY_SPOKEN}".
            - What you write goes straight to a text-to-speech voice, so write plain spoken English: no emojis,
              hashtags, stage directions, markdown, or quotation marks around the whole thing.
        """.trimIndent()

        val SWITCHOVER_GUIDE = """
            This is a break between two songs: the one that just finished and the one coming up.
            - Length: 2 to 4 sentences, about 10 to 20 seconds when spoken. Never longer.
            - Introduce the next song and artist naturally, the way a radio host would.
            - Don't start with "That was ..." every time; sometimes open with an observation, sometimes with the
              next song, sometimes with the mood.
        """.trimIndent()
    }
}
