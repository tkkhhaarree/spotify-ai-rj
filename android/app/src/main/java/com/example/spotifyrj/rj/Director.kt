package com.example.spotifyrj.rj

import com.example.spotifyrj.spotify.Track
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Program director mode: Claude decides what each song ending gets (straight, station ID, talk break,
 * drop-in) from the songs themselves, in place of the shuffled format clock. Port of rj/director.py.
 *
 * - The format clock's round of 10 still sets the mix; the director only picks which song gets what.
 * - Options that can't be delivered in time are removed in code first (Claude is poor at timing): no talk
 *   break if the song is too short to prepare one on the phone, no drop-in without timed lyrics or time to
 *   plan it. If nothing left in the round is possible, it borrows from the next round.
 * - It sees the next few handovers from Spotify's queue, to save a moment for a song that suits it better.
 * - If Claude fails or is slow, that song falls back to the plain format clock.
 */
class Director(
    private val writer: RJWriter,
    private val lyrics: Lyrics,
    private val clock: FormatClock,
    private val scope: CoroutineScope, // for warming the lyrics cache in the background
) {
    private val history = ArrayDeque<String>()

    /** What this song's ending gets, and why. Never throws (except cancellation): falls back to the clock. */
    suspend fun decide(track: Track, queue: List<Track>, progressS: Double): Pair<Moment, String> {
        val result = try {
            withTimeoutOrNull(TIMEOUT_MS) { decideNow(track, queue, progressS) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            null.also { android.util.Log.w("SpotifyRJ", "Director failed: ${e.message}") }
        }
        val (kind, why) = if (result != null) {
            clock.take(result.first)
            result
        } else {
            clock.next() to "format clock (director unavailable)"
        }
        remember(track, queue.firstOrNull(), kind)
        return kind to why
    }

    private fun remember(track: Track, upcoming: Track?, kind: Moment) {
        history.addLast("- ${track.name}${upcoming?.let { " -> ${it.name}" } ?: ""}: ${kind.label}")
        while (history.size > 6) history.removeFirst()
    }

    private suspend fun decideNow(track: Track, queue: List<Track>, progressS: Double): Pair<Moment, String> {
        val durationS = track.durationMs / 1000.0
        val upcoming = queue.firstOrNull()
        val lines = lyrics.fetch(track).lines
        val upLines = upcoming?.let { lyrics.fetch(it) }
        // Warm the lyrics cache for the songs after next, for this decision's look-ahead and the next ones.
        scope.launch { queue.drop(1).take(LOOK_AHEAD).forEach { runCatching { lyrics.fetch(it) } } }

        // What can actually be delivered for this song (code decides; Claude is poor at timing).
        val feasible = mutableListOf(Moment.STRAIGHT, Moment.STATION_ID)
        if (upcoming != null && durationS - progressS >= MIN_TALK_BREAK_S) feasible += Moment.TALK_BREAK
        if (lines != null && (durationS - 15) - progressS >= MIN_DROP_IN_S) feasible += Moment.DROP_IN
        val bag = clock.remaining()
        var options = feasible.filter { (bag[it] ?: 0) > 0 }
        val borrowed = options.isEmpty()
        if (borrowed) options = feasible // nothing left in this round fits: borrow from the next one
        if (options.size == 1) {
            return options[0] to "the only option that fits" + if (borrowed) " (borrowed from the next round)" else ""
        }
        if (upcoming == null) {
            return (if (Moment.STATION_ID in options) Moment.STATION_ID else options[0]) to "nothing queued after this song"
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
        val excerpt = lines?.let { Lyrics.endingExcerpt(it, durationS) }
        val introS = upLines?.lines?.let { Lyrics.firstVocal(it, upcoming.name, upcoming.mainArtist) }
        return writer.chooseMoment(
            track, upcoming, excerpt, introS, introKnown = upLines?.lines != null,
            history = history.toList(), bag = bag, options = options, ahead = ahead, borrowed = borrowed,
        )
    }

    companion object {
        const val LOOK_AHEAD = 4 // handovers after this one shown to the director (Spotify's queue is reliable that far)
        const val TIMEOUT_MS = 20_000L // longer than this and the song gets the format clock's pick instead
        // What the phone can prepare in time (it voices at ~2.2x real time; a talk break took up to ~80 s).
        const val MIN_TALK_BREAK_S = 100.0 // a talk break needs this much of the song left at its start
        const val MIN_DROP_IN_S = 45.0 // a drop-in needs this long before the end of its window
    }
}
