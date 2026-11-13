package com.example.spotifyrj.rj

import com.example.spotifyrj.spotify.Track
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Program director mode: Claude decides what each song gets, in place of the shuffled format clock, and when the
 * host talks, how long ([Station.LENGTHS]), about what (an angle the host turns into the line), where a talk break
 * comes in, and now and then a second moment in the same song. Port of rj/director.py.
 *
 * - The format clock's round of 10 still sets the mix; the director only picks which song gets what.
 * - Options that can't be delivered in time are removed in code first (Claude is poor at timing): no talk
 *   break if the song is too short to prepare one on the phone, no drop-in without timed lyrics or time to
 *   plan it. If nothing left in the round is possible, it borrows from the next round.
 * - Lengths are checked in code too ([Lengths]); a length that isn't allowed comes down to the nearest one.
 * - Where the host speaks: a drop-in anywhere in the song from when it can be ready, and a talk break's entry
 *   (over the end, from the start of the instrumental outro, or cold after the song ends), from the song's shape.
 * - It sees the next few handovers from Spotify's queue, and what the host said recently.
 * - If Claude fails or is slow, that song falls back to the plain format clock (and a random length).
 */
class Director(
    private val writer: RJWriter,
    private val lyrics: Lyrics,
    private val clock: FormatClock,
    private val lengths: Lengths,
    private val scope: CoroutineScope, // for warming the lyrics cache in the background
) {
    private val history = ArrayDeque<String>()
    @Volatile private var lastExtra = false // the last song had two moments (no two such songs in a row)
    private val angleTypes = ArrayDeque<String>() // the kinds of angle used recently, newest last
    private val played = ArrayDeque<String>() // ids of the songs decided before this one (to guess instrumentals)

    /**
     * No kind of angle twice in a row, and a play on the title at most once in [TITLE_PLAY_EVERY] angles (left
     * free, the director kept building lines on the song's hook).
     */
    @Synchronized
    private fun allowedAngleTypes(): List<String> {
        val last = angleTypes.lastOrNull()
        return ANGLE_TYPES.filter { it != last && !(it == "title_play" && "title_play" in angleTypes) }
    }

    /** What [track] gets. Never throws (except cancellation): falls back to the clock. */
    suspend fun decide(track: Track, queue: List<Track>, progressS: Double): Brief {
        val result = try {
            withTimeoutOrNull(TIMEOUT_MS) { decideNow(track, queue, progressS) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            null.also { android.util.Log.w("SpotifyRJ", "Director failed: ${e.message}") }
        }
        val brief = if (result != null) {
            clock.take(result.kind)
            result
        } else {
            brief(clock.next(), "format clock (director unavailable)")
        }
        lengths.note(brief.length, brief.kind)
        lastExtra = brief.extra != null
        synchronized(this) {
            played.addLast(track.id)
            while (played.size > Lyrics.NEIGHBOURS) played.removeFirst()
        }
        synchronized(this) {
            brief.angleTypes.forEach(angleTypes::addLast)
            while (angleTypes.size > TITLE_PLAY_EVERY) angleTypes.removeFirst()
        }
        remember(track, queue.firstOrNull(), brief)
        return brief
    }

    /** The last decision was for a song that didn't play after all (decided ahead, then another came on). */
    @Synchronized
    fun forgetLast() {
        history.removeLastOrNull()
    }

    @Synchronized
    private fun remember(track: Track, upcoming: Track?, brief: Brief) {
        var what = brief.kind.label + (brief.length?.let { " (${it.replace('_', '-')})" } ?: "")
        if (brief.entry != null && brief.entry != "over_end") what += ", ${brief.entry} entry"
        if (brief.extra != null) what += " + a drop-in (${brief.extra.length.replace('_', '-')}) earlier in the song"
        // Spelled out which song got what: "- A -> B: drop-in" read as B having had the drop-in.
        history.addLast("- ${track.name}: $what${upcoming?.let { " (then ${it.name})" } ?: ""}")
        while (history.size > 6) history.removeFirst()
    }

    private fun brief(kind: Moment, why: String) = Brief(kind, lengths.pick(kind), why = why)

    private suspend fun decideNow(track: Track, queue: List<Track>, progressS: Double): Brief {
        val durationS = track.durationMs / 1000.0
        val upcoming = queue.firstOrNull()
        val lines = lyrics.fetch(track).lines
        val upLines = upcoming?.let { lyrics.fetch(it) }
        // Warm the lyrics cache for the songs after next, for this decision's look-ahead and the next ones.
        scope.launch { queue.drop(1).take(LOOK_AHEAD).forEach { runCatching { lyrics.fetch(it) } } }

        // What can actually be delivered for this song (code decides; Claude is poor at timing).
        val feasible = mutableListOf(Moment.STRAIGHT, Moment.STATION_ID)
        if (upcoming != null && durationS - progressS >= MIN_TALK_BREAK_S) feasible += Moment.TALK_BREAK
        val window = RJWriter.dropInWindow(durationS, progressS, MIN_DROP_IN_S)
        val playedIds = synchronized(this) { played.toList() }
        val afterIds = queue.map { it.id }
        val instr = lyrics.instrumental(track.id, playedIds, afterIds) // no vocals: a drop-in can go anywhere
        val nextInstr = upcoming?.let { lyrics.instrumental(it.id, playedIds + track.id, afterIds.drop(1)) }
        if ((lines != null || instr != null) && window.second - window.first >= 8) feasible += Moment.DROP_IN
        val entries = mutableListOf("over_end", "cold")
        val tail = outroTail(track, lines)
        if (tail != null && durationS - progressS >= MIN_TALK_BREAK_S + tail) entries.add(1, "outro")
        val bag = clock.remaining()
        var options = feasible.filter { (bag[it] ?: 0) > 0 }
        val borrowed = options.isEmpty()
        if (borrowed) options = feasible // nothing left in this round fits: borrow from the next one
        if (options.size == 1) {
            return brief(options[0], "the only option that fits" + if (borrowed) " (borrowed from the next round)" else "")
        }
        if (upcoming == null) {
            return brief(if (Moment.STATION_ID in options) Moment.STATION_ID else options[0], "nothing queued after this song")
        }

        val ahead = queue.take(LOOK_AHEAD).zip(queue.drop(1).take(LOOK_AHEAD)).map { (a, b) ->
            val aLines = lyrics.peek(a.id)
            val bLines = lyrics.peek(b.id)
            val bIntro = bLines?.takeIf { it.isNotEmpty() }?.let { Lyrics.firstVocal(it, b.name, b.mainArtist) }
            val intro = when {
                bLines == null -> "?"
                bIntro == null || bIntro < 1.5 -> "none"
                else -> "%.0fs".format(java.util.Locale.US, bIntro)
            }
            val has = when {
                aLines == null -> "?"
                aLines.isNotEmpty() -> "yes"
                else -> "no"
            }
            "- ${a.name} (${a.mainArtist}) -> ${b.name} (${b.mainArtist}): timed lyrics for the first song: $has; " +
                "intro before the second's vocals: $intro"
        }
        // Two moments (a drop-in as well as a talk break / station ID): if there's room before the ending.
        val before = RJWriter.dropInWindow(durationS, progressS, MIN_DROP_IN_S, beforeBreak = true)
        val extraWindow = before.takeIf {
            (lines != null || instr != null) && it.second - it.first >= 8 && !lastExtra &&
                (Moment.TALK_BREAK in options || Moment.STATION_ID in options)
        }
        val start = maxOf(window.first - 20, 0.0) // a little before the earliest drop-in, to show a hook coming round
        val excerpt = lines?.let { Lyrics.excerptFrom(it, durationS, start) }
        val shape = instr?.let { "instrumental, no vocals ($it)" } ?: lines?.let { Lyrics.shape(it, durationS, track.name, track.mainArtist) }
        val introS = upLines?.lines?.let { Lyrics.firstVocal(it, upcoming.name, upcoming.mainArtist) }
        val pick = writer.chooseMoment(
            track, upcoming, excerpt, introS, introKnown = upLines?.lines != null,
            history = synchronized(this) { history.toList() }, bag = bag, options = options, ahead = ahead,
            borrowed = borrowed, shape = shape, lyricsFromS = start,
            lengths = mapOf(Moment.TALK_BREAK to lengths.allowed(Moment.TALK_BREAK), Moment.DROP_IN to lengths.allowed(Moment.DROP_IN)),
            entries = entries, extraWindow = extraWindow, angleTypes = allowedAngleTypes(),
            instrumental = instr, nextInstrumental = nextInstr,
        )
        val kind = pick.choice
        val length = lengths.fit(kind, pick.length) // null for straight / station ID
        var why = pick.reason
        if (length != null && pick.length != length) {
            why += " (asked for ${pick.length.replace('_', '-')}, made it ${length.replace('_', '-')})"
        }
        val entry = if (kind == Moment.TALK_BREAK) pick.entry.takeIf { it in entries } ?: "over_end" else null
        val extra = if (extraWindow != null && pick.alsoDropIn && (kind == Moment.TALK_BREAK || kind == Moment.STATION_ID)) {
            Extra(pick.dropInLength.takeIf { it in Station.DROP_IN_LENGTHS } ?: "short", pick.dropInAngle.ifBlank { null })
        } else null
        val used = listOfNotNull(pick.angleType.takeIf { length != null && it != "none" },
            pick.dropInAngleType.takeIf { extra != null && it != "none" })
        return Brief(
            kind, length, angle = if (length != null) pick.angle.ifBlank { null } else null,
            entry = entry, outroS = if (entry == "outro") tail else null, extra = extra, why = why, angleTypes = used,
        )
    }

    companion object {
        const val LOOK_AHEAD = 4 // handovers after this one shown to the director (Spotify's queue is reliable that far)
        const val TIMEOUT_MS = 20_000L // longer than this and the song gets the format clock's pick instead
        // What the phone can prepare in time (it voices at ~2.2x real time; a talk break took up to ~80 s).
        const val MIN_TALK_BREAK_S = 100.0 // a talk break needs this much of the song left at its start
        const val MIN_DROP_IN_S = 45.0 // a drop-in needs this long to be planned and voiced (from when it's decided)

        // A talk break can come in as the singing ends ("outro") when the instrumental outro is this long: shorter is
        // just the usual "over the end", and a much longer one is likely a solo or a jam.
        const val OUTRO_MIN_S = 6.0
        const val OUTRO_MAX_S = 30.0
        private const val OUTRO_AFTER_VOCALS_S = 0.5 // come in this long after the last sung line ends
        val ANGLE_TYPES = listOf("fact", "story", "listener", "life", "era", "tease", "callback", "title_play")
        const val TITLE_PLAY_EVERY = 5 // a play on the song's title at most once in this many angles

        /** How long the song plays after the RJ would come in for an "outro" entry (null if it can't have one). */
        fun outroTail(track: Track, lines: List<Lyrics.Line>?): Double? {
            val end = Lyrics.vocalsEnd(lines, track.name, track.mainArtist) ?: return null
            val tail = track.durationMs / 1000.0 - end - OUTRO_AFTER_VOCALS_S
            return tail.takeIf { it in OUTRO_MIN_S..OUTRO_MAX_S }
        }
    }
}
