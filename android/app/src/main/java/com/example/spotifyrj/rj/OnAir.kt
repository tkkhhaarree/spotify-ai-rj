package com.example.spotifyrj.rj

import android.os.SystemClock
import android.util.Log
import android.view.KeyEvent
import com.example.spotifyrj.spotify.Playback
import com.example.spotifyrj.spotify.SpotifyApi
import com.example.spotifyrj.spotify.SpotifyException
import com.example.spotifyrj.spotify.SpotifySessionExpired
import com.example.spotifyrj.spotify.Track
import com.k2fsa.sherpa.onnx.GeneratedAudio
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.supervisorScope
import kotlinx.coroutines.withContext
import java.util.Locale
import kotlin.math.roundToInt

/**
 * The RJ show: a port of phase4.py for the phone. Each song ending gets one of four moments,
 * dealt from the format clock ([Station.FORMAT_MIX], a shuffle bag so the mix holds every 10 songs):
 *
 *   straight     the next song just starts, no talk
 *   station ID   a short pre-voiced station ident as one song hands over to the next
 *   talk break   the RJ talks over the ending and the next song's intro, timed so his last word
 *                lands as its vocals start ("hitting the post"); a normal link if we can't tell
 *   drop-in      the RJ talks over a closing hook (Claude picks the moment from timed lyrics);
 *                if there's no good spot in this song, it becomes a talk break
 *
 * A normal link is phase3.py's transition:
 *
 *   song A ────────────╲ fading ╲__ (paused here if the RJ is still talking)
 *              🎙️ RJ talking ─────────────────────────╮
 *                                 song B (ducked) ────┴──↗ full volume once the RJ stops
 *
 * Each talk break and drop-in also gets a length (one-liner to long, [Station.LENGTHS]) and, from the program
 * director, an angle, an entry for talk breaks (over the end, over the outro, or cold) and now and then a second
 * moment (a drop-in earlier in a song with a talk break or ID). Once a song's own moments are ready, the next
 * song's are decided and prepared in the background ("one ahead"), as on the PC.
 *
 * Differences from the PC: Kokoro takes ~2.2x real time on the phone, so talk breaks are written
 * and voiced well ahead ([RJSettings.talkBreakLeadSeconds]) and idents are voiced once and kept;
 * Spotify is dipped by Android audio focus instead of Web API volume steps (drop-ins can use
 * Spotify's volume instead, see [RJSettings.dropInDip]).
 */
class OnAir(
    private val api: SpotifyApi,
    private val writer: RJWriter,
    private val voice: RJVoice,
    private val settings: RJSettings,
    private val lyrics: Lyrics,
    private val status: (String) -> Unit,
) {
    /** Who's hosting this show: picked in Settings, fixed until the show stops (their idents are voiced at the start). */
    val host: Host = settings.currentHost

    /** News bulletins (Backstage Bulletin / Neon News), prepared a full song ahead. */
    private val news = News(writer, voice, settings)
    @Volatile private var songsSinceNews = 0

    /** Debug (sent over USB, see RJService): make the next song's ending a news bulletin. */
    fun newsSoon() {
        songsSinceNews = Station.NEWS_EVERY
        log("TEST: news bulletin requested; preparing it during this song")
    }

    /** The station's jingles (name, audio, channels); none for a station without any. */
    private val jingles = voice.jingles(host.station)

    // Read fresh from Settings each time, so changes apply to the next moment.
    private val talkOverS get() = settings.talkOverSeconds.toDouble()
    private val overlapSettingMs get() = (settings.overlapSeconds * 1000).toLong()
    private val holdDipMs get() = (settings.holdDipSeconds * 1000).toLong()
    private val talkBreakLeadS get() = settings.talkBreakLeadSeconds.toDouble()
    private val jump get() = RJ.jumpMode.value

    /** How long it takes to get song B playing (Spotify round trips); learned per transition. */
    private var startLatencyMs = 1000L

    /** For position checks we won't wait on: a slow request finishes here, unwatched. */
    private val background = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    /**
     * A playback reading and when it was true (the request's midpoint), or null if Spotify took longer
     * than [maxMs]. On a slow network a late answer is worse than none: by the time it arrives the moment
     * has passed, so callers time things from the last reading and the phone's clock instead.
     */
    private suspend fun quickPlayback(maxMs: Long): Pair<Playback?, Long>? {
        val before = SystemClock.elapsedRealtime()
        val request = background.async { api.playback() }
        val reading = withTimeoutOrNull(maxMs) { request.await() } ?: return null
        return reading to (before + SystemClock.elapsedRealtime()) / 2
    }

    /** A voiced drop-in, ready to go. [startS] is when he starts talking, seconds into the song. */
    private class DropIn(
        val pick: RJWriter.DropInPick,
        val audio: GeneratedAudio,
        val speechS: Double,
        val startS: Double,
        val timingNote: String,
        val planS: Double,
        val instrumental: Boolean = false, // nobody singing under him: only a light dip
    )

    /** [plan] is null when there's no drop-in in this song, and [reason] says why. */
    private class DropInResult(val plan: DropIn?, val reason: String)

    /** Something said as one song hands over to the next: a talk break, a normal link, or a station ident. */
    private data class Switch(
        val nextId: String?, // the song it was written for (null for idents: they fit any song)
        val line: String,
        val audio: GeneratedAudio,
        val speechS: Double,
        val startBeforeEndS: Double, // he starts this long before song A ends
        val overlapMs: Long?, // song B starts this long before he finishes (null: the Settings value)
        val pauseSongA: Boolean, // false: song A plays out and Spotify starts song B by itself
        val introS: Double? = null, // hitting the post: song B's vocals start this far in
        val note: String = "", // why it's a normal link, if it is
        val prepS: Double = 0.0,
        val channels: Int = 1, // jingles are stereo
        val boostDb: Float? = null, // null: the Settings voice boost (jingles: none, they're mastered loud)
        val length: String = "", // talk breaks: how long (Station.LENGTHS)
        val entry: String = "over_end", // talk breaks: where he comes in (over_end, outro, cold)
        val instrumental: Boolean = false, // nobody singing under him (song A's last stretch, song B's intro): light dip
    )

    /** The next song's moments, decided and prepared during this song ("one ahead"). */
    private class Ahead(
        val track: Track,
        val after: Track?, // the song after it (what its talk break introduces)
        val decide: Deferred<Brief>,
        val before: List<String> = emptyList(), // ids of the songs before it (for guessing instrumentals)
        val afterIds: List<String> = emptyList(), // ids of the songs after it
    ) {
        var started = false // its moments have been sent off to be prepared
        var dropIn: Deferred<DropInResult>? = null
        var talkBreak: Deferred<Switch?>? = null
        var extra: Deferred<DropInResult>? = null
    }

    private fun log(text: String) {
        Log.i(TAG, text)
        RJ.event(text)
    }

    suspend fun run() = supervisorScope {
        writer.startShow(host)
        log("${host.rjName} on ${host.station.name} ${host.station.frequency}" +
            if (jingles.isNotEmpty()) " · ${jingles.size} jingles (one station ID in ${Station.JINGLE_EVERY})" else "")
        status("Loading voice...")
        voice.load()
        val idents = async { voiceIdents() }
        identsReady = idents
        val clock = FormatClock()
        val lengths = Lengths()
        // Program director mode: Claude picks which song gets what (the clock's round still sets the mix).
        val director = if (settings.programDirector) Director(writer, lyrics, clock, lengths, this) else null
        var deciding: Deferred<Brief>? = null
        fun clockBrief(): Brief {
            val k = clock.next()
            val l = lengths.pick(k)
            lengths.note(l, k)
            return Brief(k, l)
        }
        // News: about once every Station.NEWS_EVERY songs. Voicing a bulletin takes the phone ~100 s, so it's
        // prepared during the song before (once that song's own talk break or drop-in has been voiced).
        val newsOn = settings.news && voice.newsPieces(host.station) != null
        var bulletins = 0
        var newsWanted = false
        var newsJob: Deferred<News.Bulletin?>? = null
        if (newsOn) log("news bulletin about once every ${Station.NEWS_EVERY} songs")
        var identsPlayed = 0

        var currentId: String? = null
        var kind = Moment.STRAIGHT // what this song's ending gets
        var planJob: Deferred<DropInResult>? = null
        var plan: DropIn? = null // drop-in
        var switchJob: Deferred<Switch?>? = null
        var switch: Switch? = null // talk break / station ID
        var done = false // this song's moment has happened (or been given up)
        var jumped = false
        var holdUntilS = 0.0 // test mode: don't jump within this song before this many seconds in
        var holdNextS = 0.0 // ...set for the next song after a talk break / ident, to hear its vocals land
        var brief = Brief(Moment.STRAIGHT, null) // this song's: length, angle, entry, extra
        // A second moment: a drop-in earlier in a song that also gets a talk break or station ID.
        var extraJob: Deferred<DropInResult>? = null
        var extraPlan: DropIn? = null
        var extraDone = true
        var extraJumped = false
        // One ahead: the next song's moments, prepared during this song.
        var ahead: Ahead? = null
        var aheadTried = false
        var pending: Ahead? = null // what was prepared for this song (used once its brief is known)
        var pendingVersion = false // ...for another copy of it (a different length): re-time the drop-ins
        var fromAhead = false // this song's talk break was prepared during the song before
        val played = ArrayDeque<String>() // ids of the last few songs before this one (to guess instrumental tracks)
        fun playedNow() = played.toList()

        /** A prepared line that won't air: out of the host's memory (else the director thinks it was said). */
        @OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
        fun forgetPrepared(job: Deferred<*>?) {
            job?.cancel()
            if (job == null || !job.isCompleted || job.isCancelled) return
            val line = when (val r = runCatching { job.getCompleted() }.getOrNull()) {
                is DropInResult -> r.plan?.pick?.line
                is Switch -> r.line
                else -> null
            }
            line?.let(writer::forget)
        }

        /** This song's brief is known: set it up, using what was prepared during the last song if it fits. */
        fun applyBrief(b: Brief, track: Track, progressS: Double, prepared: Ahead?, version: Boolean) {
            var b2 = b
            var drop = prepared?.dropIn
            var talk = prepared?.talkBreak
            var extraPrep = prepared?.extra
            if (version) {
                // Another copy of the song, other timings: keep the decision, plan the timing again (drop-ins, an
                // outro entry). A plain talk break only depends on the next song, so it stays.
                forgetPrepared(drop); drop = null
                forgetPrepared(extraPrep); extraPrep = null
                if (b2.entry == "outro") {
                    forgetPrepared(talk); talk = null
                    val tail = Director.outroTail(track, lyrics.peek(track.id))
                    b2 = b2.copy(entry = if (tail != null) "outro" else "over_end", outroS = tail)
                }
            }
            brief = b2
            kind = b2.kind
            var label = kind.label + (b2.length?.let { " (${it.replace('_', '-')})" } ?: "")
            if (b2.entry != null && b2.entry != "over_end") label += ", ${b2.entry} entry"
            if (b2.extra != null) label += " + a drop-in earlier (${b2.extra.length.replace('_', '-')})"
            b2.why?.let { log("director → $label: $it") }
            b2.angle?.let { log("angle: $it") }
            b2.extra?.angle?.let { log("drop-in angle: $it") }
            RJ.moment.value = "This song's ending: $label"
            if (kind == Moment.DROP_IN) {
                val before = playedNow()
                planJob = drop ?: async { planDropIn(track, progressS, b2.length ?: "short", b2.angle, before = before) }
            } else {
                forgetPrepared(drop)
            }
            fromAhead = kind == Moment.TALK_BREAK && talk != null
            if (fromAhead) switchJob = talk else forgetPrepared(talk)
            val extra = b2.extra.takeIf { kind == Moment.TALK_BREAK || kind == Moment.STATION_ID }
            extraDone = extra == null
            extraJob = if (extra != null) {
                val before = playedNow()
                extraPrep ?: async { planDropIn(track, progressS, extra.length, extra.angle, beforeBreak = true, before = before) }
            } else {
                forgetPrepared(extraPrep)
                null
            }
            if (prepared != null) log("(prepared during the last song)")
        }

        log("On air" + if (jump) " (test mode: jumping ahead to each moment)" else "")
        status("On air, waiting for music")
        try {
            while (isActive) {
                try {
                    val pollStart = SystemClock.elapsedRealtime()
                    val playback = api.playback()
                    val readAtMs = (pollStart + SystemClock.elapsedRealtime()) / 2 // when this reading was true
                    val track = playback?.track
                    if (playback == null || track == null || !playback.isPlaying) {
                        delay(POLL_SLOW_MS)
                        continue
                    }
                    val durationS = track.durationMs / 1000.0
                    val progressS = playback.progressMs / 1000.0
                    val remainingS = durationS - progressS

                    if (track.id != currentId) {
                        currentId?.let { played.addLast(it); while (played.size > Lyrics.NEIGHBOURS) played.removeFirst() }
                        // A talk break that was ready but didn't get to air before Spotify moved on (it was
                        // late, or Crossfade/Automix): pause the new song, talk, restart it from the top.
                        val late = switchJob?.takeIf { it.isCompleted && !it.isCancelled }?.await() ?: switch
                        if (currentId != null && !done && kind == Moment.TALK_BREAK && late?.nextId == track.id) {
                            log("talk break for '${track.name}' missed its moment; running it now")
                            goOnAir(late.copy(pauseSongA = true, overlapMs = null), playback, readAtMs, alreadyChanged = true)
                        }
                        planJob?.cancel()
                        switchJob?.cancel()
                        extraJob?.cancel()
                        planJob = null; plan = null; switchJob = null; switch = null
                        extraJob = null; extraPlan = null; extraDone = true; extraJumped = false
                        brief = Brief(Moment.STRAIGHT, null)
                        done = false; jumped = false
                        // What was prepared for the next song: is this it? (Spotify can play another copy than its
                        // queue showed: Glamorous with another id, a 2018 remaster for the queue's 2001 one.)
                        val prepared = ahead
                        val match = prepared?.let { matchSong(it.track, track) }
                        ahead = null
                        aheadTried = false
                        pending = null
                        if (prepared != null && match == null) {
                            log("(dropped what was prepared for '${prepared.track.name}' [${prepared.track.id}]: " +
                                "'${track.name}' [${track.id}] came on)")
                            prepared.decide.cancel()
                            listOf(prepared.dropIn, prepared.talkBreak, prepared.extra).forEach { forgetPrepared(it) }
                            director?.forgetLast()
                        }
                        holdUntilS = holdNextS; holdNextS = 0.0
                        currentId = track.id
                        deciding?.cancel()
                        deciding = null
                        status("♪ ${track.name} — ${track.artists}")
                        songsSinceNews++
                        val bulletin = newsJob
                        if (bulletin != null) {
                            newsJob = null
                            songsSinceNews = 0
                            kind = Moment.NEWS
                            log("♪ ${track.name} — ${track.artists} (${minSec(durationS)}) → ending: news bulletin")
                            RJ.moment.value = "This song's ending: news bulletin"
                            switchJob = async { bulletin.await()?.let(::newsSwitch) }
                            continue
                        }
                        if (newsOn && songsSinceNews >= Station.NEWS_EVERY - 1) newsWanted = true
                        if (prepared != null && match != null) {
                            if (match == "version") log("('${track.name}' came on in place of '${prepared.track.name}': " +
                                "same song, different length; timing it again)")
                            log("♪ ${track.name} — ${track.artists} (${minSec(durationS)})")
                            pending = prepared
                            pendingVersion = match == "version"
                            deciding = prepared.decide // usually done long ago
                            launch { prefetchNext() }
                            continue
                        }
                        if (director != null) {
                            // Decided in the background; the moments below wait for it.
                            log("♪ ${track.name} — ${track.artists} (${minSec(durationS)}) → director deciding...")
                            RJ.moment.value = "This song's ending: the director is deciding"
                            val queue = try {
                                api.queue()
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                emptyList()
                            }
                            deciding = async { director.decide(track, queue, progressS) }
                            continue
                        }
                        log("♪ ${track.name} — ${track.artists} (${minSec(durationS)})")
                        applyBrief(clockBrief(), track, progressS, null, false)
                        launch { prefetchNext() }
                        continue
                    }

                    // ── Program director's decision for this song ──
                    val decision = deciding
                    if (decision != null) {
                        if (!decision.isCompleted) {
                            delay(POLL_FAST_MS)
                            continue
                        }
                        deciding = null
                        val decided = try {
                            decision.await()
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            log("⚠ the decision made ahead failed (${e.javaClass.simpleName}); format clock instead")
                            clockBrief()
                        }
                        applyBrief(decided, track, playback.progressMs / 1000.0, pending, pendingVersion)
                        pending = null
                        continue
                    }

                    // ── One ahead: decide and prepare the next song's moments once this song's are ready ──
                    val ownReady = done || when (kind) {
                        Moment.DROP_IN -> planJob == null
                        Moment.TALK_BREAK, Moment.NEWS -> switch != null
                        else -> true
                    }
                    if (!aheadTried && ownReady && (extraDone || extraJob == null)) {
                        aheadTried = true
                        if (!newsWanted && newsJob == null) { // a song due a bulletin gets it, prepared on its own
                            val queue = try {
                                api.queue()
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                emptyList()
                            }
                            val up = queue.firstOrNull()
                            if (up != null) {
                                val rest = queue.drop(1)
                                // Its start is `remainingS` away: a negative position, so timing and time checks fit.
                                val at = -remainingS
                                ahead = Ahead(up, rest.firstOrNull(), async { director?.decide(up, rest, at) ?: clockBrief() },
                                    before = playedNow() + track.id, afterIds = rest.map { it.id })
                            }
                        }
                    }
                    val next = ahead
                    if (next != null && !next.started && next.decide.isCompleted) {
                        next.started = true
                        val b = try {
                            next.decide.await()
                        } catch (e: CancellationException) {
                            throw e
                        } catch (e: Exception) {
                            null
                        }
                        if (b == null) {
                            ahead = null
                        } else {
                            val at = -remainingS
                            val busy = b.kind == Moment.DROP_IN || b.kind == Moment.TALK_BREAK || b.extra != null
                            log("next song ('${next.track.name}'): ${b.kind.label}" +
                                (b.length?.let { " (${it.replace('_', '-')})" } ?: "") +
                                (if (b.extra != null) " + a drop-in earlier" else "") +
                                if (busy) ", preparing it now" else " (nothing to prepare)")
                            if (b.kind == Moment.DROP_IN) {
                                next.dropIn = async {
                                    planDropIn(next.track, at, b.length ?: "short", b.angle, next.after, before = next.before,
                                        afterIds = next.afterIds)
                                }
                            } else if (b.kind == Moment.TALK_BREAK && next.after != null) {
                                val upEndMs = SystemClock.elapsedRealtime() + (remainingS * 1000).toLong() + next.track.durationMs
                                next.talkBreak = async {
                                    prepareTalkBreak(next.track, upEndMs, b.length ?: "standard", b.angle, b.entry ?: "over_end",
                                        next.after, before = next.before, afterIds = next.afterIds.drop(1))
                                }
                            }
                            val ex = b.extra
                            if (ex != null) {
                                next.extra = async {
                                    planDropIn(next.track, at, ex.length, ex.angle, next.after, beforeBreak = true,
                                        before = next.before, afterIds = next.afterIds)
                                }
                            }
                        }
                    }

                    // ── Extra drop-in: a second moment in this song, before its talk break / station ID ──
                    if (!extraDone) {
                        val job = extraJob
                        val ready = extraPlan
                        if (ready == null && job != null && job.isCompleted) {
                            extraJob = null
                            val result = job.await()
                            val p = result.plan?.takeIf { progressS <= it.startS - 1 }
                            if (p != null) {
                                extraPlan = p
                                log("extra drop-in: RJ in at ${mmss(p.startS)} for ${secs(p.speechS)} · ${p.pick.moment}")
                            } else {
                                log("no extra drop-in (${if (result.plan != null) "that moment has already passed" else result.reason})")
                                extraDone = true
                            }
                        } else if (ready != null && jump && !extraJumped && progressS >= holdUntilS) {
                            extraJumped = true
                            val target = ready.startS - JUMP_LEAD_S
                            if (target > progressS + 1) {
                                api.seek((target * 1000).toLong())
                                log("(jumped to ${mmss(target)})")
                                delay(500)
                                continue
                            }
                        } else if (ready != null && ready.startS - progressS <= 3) {
                            dropIn(ready, playback, readAtMs)
                            extraDone = true
                            status("♪ ${track.name} — ${track.artists}")
                            log("extra drop-in done; on to this song's ending")
                            continue
                        }
                    }

                    // ── Drop-in ──
                    if (kind == Moment.DROP_IN && !done) {
                        val job = planJob
                        val ready = plan
                        if (ready == null && job != null && job.isCompleted) {
                            planJob = null
                            val result = job.await()
                            var p = result.plan
                            var reason = result.reason
                            if (p != null && progressS > p.startS - 1) {
                                p = null
                                reason = "that moment has already passed"
                            }
                            if (p != null) {
                                plan = p
                                log("plan: moment ${mmss(p.pick.momentStartS)}–${mmss(p.pick.momentEndS)}, RJ in at " +
                                    "${mmss(p.startS)} for ${secs(p.speechS)} (planned in ${secs(p.planS)}) · ${p.pick.moment}")
                                if (p.timingNote.isNotEmpty()) log("timing: Claude said ${mmss(p.pick.startS)}, ${p.timingNote}")
                                RJ.moment.value = "Drop-in at ${mmss(p.startS)} " +
                                    "(moment ${mmss(p.pick.momentStartS)}–${mmss(p.pick.momentEndS)})"
                            } else {
                                log("no drop-in ($reason) → talk break instead")
                                kind = Moment.TALK_BREAK
                                brief = brief.copy(kind = Moment.TALK_BREAK, angle = null, entry = "over_end", outroS = null)
                                RJ.moment.value = "This song's ending: talk break (no drop-in spot)"
                            }
                        } else if (ready != null && jump && !jumped) {
                            if (progressS >= holdUntilS) {
                                jumped = true
                                val target = maxOf(ready.startS - JUMP_LEAD_S, 0.0)
                                if (target > progressS) {
                                    api.seek((target * 1000).toLong())
                                    log("(jumped to ${mmss(target)})")
                                    delay(500)
                                    continue
                                }
                            }
                        } else if (ready != null && ready.startS - progressS <= 3) {
                            dropIn(ready, playback, readAtMs)
                            done = true
                            status("♪ ${track.name} — ${track.artists}")
                            log("drop-in done; the song plays out, next song starts clean")
                            if (jump) {
                                delay(JUMP_AFTER_MS)
                                api.next()
                                delay(1000)
                            }
                            continue
                        }
                    }

                    // ── Straight ──
                    if (kind == Moment.STRAIGHT && jump && !jumped && remainingS > JUMP_STRAIGHT_S + 5 && progressS >= holdUntilS) {
                        jumped = true
                        api.seek(((durationS - JUMP_STRAIGHT_S) * 1000).toLong())
                        log("(jumped near the end to hear the straight segue)")
                        continue
                    }

                    // ── Talk break / station ID ──
                    // ── News: start preparing next song's bulletin once this song's own moment is voiced ──
                    if (newsWanted && newsJob == null) {
                        val ownReady = done || when (kind) {
                            Moment.DROP_IN -> planJob == null
                            Moment.TALK_BREAK -> switch != null
                            else -> true
                        }
                        if (ownReady) {
                            newsWanted = false
                            val queue = try {
                                api.queue()
                            } catch (e: CancellationException) {
                                throw e
                            } catch (e: Exception) {
                                emptyList()
                            }
                            val withWeather = bulletins++ % 2 == 0 // weather on every other bulletin
                            newsJob = async { prepareNews(queue.getOrNull(1), withWeather) }
                        }
                    }

                    if ((kind == Moment.TALK_BREAK || kind == Moment.STATION_ID || kind == Moment.NEWS) && !done) {
                        // Test mode prepares straight away and jumps once it's ready.
                        val lead = talkBreakLeadS + if (kind == Moment.TALK_BREAK) brief.outroS ?: 0.0 else 0.0
                        if (switchJob == null && switch == null && (remainingS <= lead || jump)) {
                            switchJob = if (kind == Moment.TALK_BREAK) {
                                val songEndMs = SystemClock.elapsedRealtime() + (remainingS * 1000).toLong()
                                val b = brief
                                val before = playedNow()
                                async {
                                    prepareTalkBreak(track, songEndMs, b.length ?: "standard", b.angle, b.entry ?: "over_end",
                                        before = before)
                                }
                            } else {
                                val n = identsPlayed++
                                async { prepareIdent(idents, n) }
                            }
                        }
                        val job = switchJob
                        if (switch == null && job != null && job.isCompleted) {
                            switchJob = null
                            val s = job.await()
                            if (s == null) {
                                done = true // nothing to say this time (reason already logged)
                                RJ.moment.value = "This song's ending: straight into the next song"
                            } else {
                                switch = s
                                if (kind == Moment.TALK_BREAK) {
                                    log("talk break ready (${s.length.replace('_', '-')}): ${secs(s.speechS)}, starts " +
                                        "${secs(s.startBeforeEndS)} before the end · ${landing(s)}" +
                                        (if (s.instrumental) " (no singing under him: light dip)" else "") + " (prepared in " +
                                        "${secs(s.prepS)}${if (fromAhead) ", during the song before" else ""})")
                                    RJ.moment.value = "Talk break, ${secs(s.speechS)}, starts ${secs(s.startBeforeEndS)} " +
                                        "before the end" + if (s.introS != null) " (hits the post)" else ""
                                } else if (kind == Moment.NEWS) {
                                    RJ.moment.value = "News bulletin, ${secs(s.speechS)}"
                                } else {
                                    RJ.moment.value = "Station ID, ${secs(s.startBeforeEndS)} before the end"
                                }
                            }
                        }
                        val s = switch
                        if (s != null) {
                            if (jump && !jumped && extraDone && progressS >= holdUntilS) {
                                jumped = true
                                val target = durationS - s.startBeforeEndS - JUMP_LEAD_S
                                if (target > progressS + 3) {
                                    api.seek((target * 1000).toLong())
                                    log("(jumped to ${mmss(target)})")
                                    delay(500)
                                    continue
                                }
                            }
                            // goOnAir waits for the exact moment itself, from a fresh position reading.
                            if (remainingS <= s.startBeforeEndS + PRECISE_START_S) {
                                if (s.nextId == null || s.nextId in api.nearFrontIds()) {
                                    // Ready too late to hit the post: run it as a normal link instead.
                                    val late = s.introS != null && remainingS < s.startBeforeEndS - LATE_S
                                    if (late) log("talk break ready late; normal link timing instead")
                                    goOnAir(if (late) s.copy(pauseSongA = true, overlapMs = null) else s, playback, readAtMs, alreadyChanged = false)
                                } else {
                                    log("queue changed since the talk break was written; skipping it")
                                }
                                done = true
                                // Test mode: let the next song's vocals come in before skipping ahead in it.
                                holdNextS = (s.introS ?: 3.0) + 5
                                continue
                            }
                        }
                    }

                    val near = (kind == Moment.DROP_IN && plan != null && !done && plan.startS - progressS < 6) ||
                        remainingS < 30 || extraPlan?.let { !extraDone && it.startS - progressS < 6 } == true
                    delay(if (near) POLL_FAST_MS else POLL_SLOW_MS)
                } catch (e: CancellationException) {
                    throw e
                } catch (e: SpotifySessionExpired) {
                    throw e // login is gone: stop the show with a clear message
                } catch (e: Exception) {
                    // A network blip or Spotify hiccup must never freeze or end the show.
                    Log.w(TAG, "Show loop hiccup", e)
                    log("⚠ ${e.javaClass.simpleName}: ${e.message?.lineSequence()?.firstOrNull()}; retrying in 3s")
                    delay(3000)
                }
            }
        } finally {
            RJ.moment.value = ""
        }
    }

    // ── Preparing each kind of moment (runs in the background) ──────────────

    /** Fetch (and cache) the next song's timed lyrics ahead of time. */
    private suspend fun prefetchNext() {
        try {
            api.queue().firstOrNull()?.let { lyrics.fetch(it) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.w(TAG, "Prefetching lyrics failed: ${e.message}")
        }
    }

    /** Voices the station idents, or loads them from the phone (voiced once, ever). */
    private suspend fun voiceIdents(): List<Pair<String, GeneratedAudio>> {
        val t0 = SystemClock.elapsedRealtime()
        val ready = host.station.idents.mapNotNull { text ->
            try {
                text to voice.synthCached(text, host)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.e(TAG, "Voicing an ident failed", e)
                null
            }
        }
        log("station idents ready: ${ready.size} of ${host.station.idents.size} (${secs((SystemClock.elapsedRealtime() - t0) / 1000.0)})")
        return ready
    }

    /**
     * Timed lyrics → Claude's pick → voiced line, [length] long, about [angle] (the director's idea).
     * [progressS]: where the song is now (negative: it starts that far from now, prepared ahead). [after]: the
     * song after it (default: next in Spotify's queue). [beforeBreak]: the song also has a talk break or station
     * ID at its end, so the drop-in finishes well before it.
     */
    private suspend fun planDropIn(
        track: Track, progressS: Double, length: String = "short", angle: String? = null, after: Track? = null,
        beforeBreak: Boolean = false, before: List<String> = emptyList(), afterIds: List<String>? = null,
    ): DropInResult = try {
        val durationS = track.durationMs / 1000.0
        val found = lyrics.fetch(track)
        val lines = found.lines
        val queue = if (after == null || afterIds == null) try {
            api.queue()
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            emptyList()
        } else emptyList()
        val upcoming = after ?: queue.firstOrNull()
        // No lyrics but instrumental (LRCLIB says so, or a guess from the songs around): anywhere works, light dip.
        val instr = if (lines == null) lyrics.instrumental(track.id, before, afterIds ?: queue.map { it.id }) else null
        if (lines == null && instr == null) {
            DropInResult(null, found.status)
        } else {
            val t0 = SystemClock.elapsedRealtime()
            val window = RJWriter.dropInWindow(durationS, progressS, Director.MIN_DROP_IN_S, beforeBreak)
            val excerpt = lines?.let { Lyrics.excerptFrom(it, durationS, maxOf(window.first - 20, 0.0)) } ?: ""
            val pick = writer.planDropIn(track, upcoming, excerpt, progressS, window, length, angle, instr)
            val planS = (SystemClock.elapsedRealtime() - t0) / 1000.0
            if (!pick.dropIn || pick.line.isEmpty()) {
                DropInResult(null, pick.reason.ifEmpty { "nothing to say" })
            } else {
                val audio = voice.synth(pick.line, host)
                val speechS = audio.samples.size.toDouble() / audio.sampleRate
                val (startS, note) = RJWriter.fitDropIn(pick, speechS)
                if (startS + speechS > durationS - END_MARGIN_S) {
                    DropInResult(null, "line (${secs(speechS)}) would run too close to the end of the song")
                } else {
                    val instrumental = instr != null || !Lyrics.singingBetween(lines, startS, startS + speechS, track.name, track.mainArtist)
                    DropInResult(DropIn(pick, audio, speechS, startS, note, planS, instrumental), "")
                }
            }
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Log.e(TAG, "Planning the drop-in failed", e)
        DropInResult(null, "planning failed (${e.javaClass.simpleName})")
    }

    /**
     * A switchover link, [length] long, timed to hit the post when we know where the next song's vocals start.
     * [songEndMs]: when [track] ends (elapsedRealtime), so the time check fits when it airs. [angle]: the
     * director's idea. [entry]: where he comes in: "over_end" (the last few seconds of the song), "outro" (as the
     * singing ends, over the instrumental outro) or "cold" (after the song ends, music paused). [upcoming]: the
     * song it hands over to (default: next in Spotify's queue; given when prepared a song ahead).
     */
    private suspend fun prepareTalkBreak(
        track: Track, songEndMs: Long, length: String = "standard", angle: String? = null, entry: String = "over_end",
        upcoming: Track? = null, before: List<String> = emptyList(), afterIds: List<String>? = null,
    ): Switch? = try {
        val queue = if (upcoming == null || afterIds == null) api.queue() else emptyList()
        val next = upcoming ?: queue.firstOrNull()
        val laterIds = afterIds ?: queue.drop(1).map { it.id }
        if (next == null) {
            log("talk break: nothing queued after this song")
            null
        } else {
            status("♪ ${track.name} — writing the talk break for '${next.name}'...")
            val t0 = SystemClock.elapsedRealtime()
            val upLyrics = lyrics.fetch(next)
            val vocals = Lyrics.firstVocal(upLyrics.lines, next.name, next.mainArtist)
            // Instrumental tracks (LRCLIB says so, or a guess from the songs around): talk over the beat, light dip.
            val aInstr = lyrics.instrumental(track.id, before, listOf(next.id) + laterIds)
            val bInstr = lyrics.instrumental(next.id, before + track.id, laterIds)
            val overBeat = vocals == null && bInstr != null // no vocals to land on: over the beat into its start
            val intro = if (overBeat) MAX_INTRO_S else vocals?.takeIf { it >= MIN_INTRO_S }?.let { minOf(it, MAX_INTRO_S) }
            val note = when {
                intro != null -> ""
                vocals != null -> "vocals start straight away"
                else -> "next song's vocal start unknown: ${upLyrics.status}"
            }
            var way = entry
            var len = length
            var tail: Double? = null
            if (way == "outro") {
                tail = Director.outroTail(track, lyrics.fetch(track).lines)
                if (tail == null) way = "over_end" else len = RJWriter.outroPlan(len, tail, intro).first
            }
            val toEndS = (songEndMs - SystemClock.elapsedRealtime()) / 1000.0 // until this song ends
            val line = when {
                way == "cold" -> writer.writeLink(track, next, onAirInS = toEndS, length = len, angle = angle, entry = "cold")
                way == "outro" -> writer.writeLink(track, next, introS = intro, onAirInS = toEndS - tail!!, length = len,
                    angle = angle, entry = "outro", tailS = tail)
                intro != null -> {
                    val total = RJWriter.postTotal(len, intro)
                    val overA = total?.let { maxOf(it - intro, MIN_OVER_A_S) } ?: MIN_OVER_A_S
                    writer.writeLink(track, next, introS = intro, onAirInS = toEndS - overA, length = len, angle = angle,
                        nextInstrumental = overBeat)
                }
                else -> writer.writeLink(track, next, onAirInS = toEndS - talkOverS, length = len, angle = angle)
            }
            val audio = voice.synth(line, host)
            val speechS = audio.samples.size.toDouble() / audio.sampleRate
            val prepS = (SystemClock.elapsedRealtime() - t0) / 1000.0
            val base = Switch(nextId = next.id, line = line, audio = audio, speechS = speechS, startBeforeEndS = talkOverS,
                overlapMs = null, pauseSongA = true, note = if (overBeat) "next track $bInstr: over the beat" else note,
                prepS = prepS, length = len, entry = way)
            val sw = when {
                // Song A plays out and pauses; he starts as it ends, song B comes in under his last words.
                way == "cold" -> base.copy(startBeforeEndS = COLD_START_S, note = "cold link")
                // Come in as the singing ends. With an intro, song B starts by itself and he lands on its vocals (or
                // stops before them); if his line runs longer than outro + intro, start a little earlier.
                way == "outro" && intro != null -> base.copy(startBeforeEndS = maxOf(tail!!, speechS - intro),
                    overlapMs = 0L, pauseSongA = false, introS = intro)
                way == "outro" -> base.copy(startBeforeEndS = tail!!)
                // Start so he finishes `intro` seconds after this song ends: song B starts by itself at
                // the end of song A, and its vocals come in just as he stops.
                intro != null -> base.copy(startBeforeEndS = (speechS - intro).coerceIn(MIN_OVER_A_S, MAX_OVER_A_S),
                    overlapMs = 0L, pauseSongA = false, introS = intro)
                else -> base
            }
            // A light dip when nobody's singing under him: song A's last stretch has no vocals, and he finishes by the
            // next song's vocals (it starts by itself under him). Normal and cold links keep the usual behaviour.
            if (sw.pauseSongA) {
                sw
            } else {
                val durationS = track.durationMs / 1000.0
                val overA = aInstr != null || !Lyrics.singingBetween(lyrics.fetch(track).lines, durationS - sw.startBeforeEndS,
                    durationS, track.name, track.mainArtist)
                val intoB = sw.speechS - sw.startBeforeEndS
                sw.copy(instrumental = overA && (intoB <= 0 || (sw.introS != null && intoB <= sw.introS + 1)))
            }
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: SpotifySessionExpired) {
        throw e
    } catch (e: Exception) {
        Log.e(TAG, "Preparing the talk break failed", e)
        log("⚠ couldn't prepare the talk break: ${e.javaClass.simpleName}")
        null
    }

    /** Where a prepared talk break actually ends, from its real numbers (for the log). */
    private fun landing(s: Switch): String {
        if (s.entry == "cold") return "cold link after the song ends"
        val wayIn = if (s.entry == "outro") "comes in over the outro, " else ""
        if (!s.pauseSongA || s.introS != null) {
            val intoB = s.speechS - s.startBeforeEndS // seconds into the next song when he stops
            if (intoB <= 0) return wayIn + "finishes ${secs(-intoB)} before the song ends"
            val intro = s.introS
            if (intro != null) {
                if (kotlin.math.abs(intoB - intro) <= 2.5) return wayIn + "hits the post: next song's vocals at ${secs(intro)}"
                if (intoB < intro) return wayIn + "stops ${secs(intro - intoB)} before the next song's vocals (intro plays on)"
                return wayIn + "runs ${secs(intoB - intro)} over the next song's vocals"
            }
        }
        return wayIn + "normal link (${s.note.ifEmpty { "next song starts under his last words" }})"
    }

    /**
     * Is [b] (playing) the song [a] was prepared for? "same": the same id, or the same title (ignoring " - Radio
     * Edit"-style suffixes and brackets), main artist and nearly the same length. "version": another copy or mix
     * of it with a different length (other timings). null: a different song.
     */
    private fun matchSong(a: Track, b: Track): String? {
        if (a.id == b.id) return "same"
        fun base(t: Track) = t.name.replace(Regex("""\s+-\s+.*$|\s*[(\[].*?[)\]]"""), "").trim().lowercase()
        if (base(a) != base(b) || a.mainArtist.lowercase() != b.mainArtist.lowercase()) return null
        return if (kotlin.math.abs(a.durationMs - b.durationMs) <= 3000) "same" else "version"
    }

    private suspend fun prepareIdent(idents: Deferred<List<Pair<String, GeneratedAudio>>>, count: Int): Switch? {
        // One station ID in Station.JINGLE_EVERY is a jingle: it's music, so it plays between the songs
        // (song A pauses at its end) and song B comes in under its last chord.
        if (jingles.isNotEmpty() && count % Station.JINGLE_EVERY == Station.JINGLE_EVERY - 1) {
            val (name, audio, channels) = jingles[(count / Station.JINGLE_EVERY) % jingles.size]
            return Switch(
                nextId = null, line = "[jingle: $name]", audio = audio,
                speechS = audio.samples.size.toDouble() / channels / audio.sampleRate,
                startBeforeEndS = JINGLE_OVER_A_S, overlapMs = JINGLE_OVERLAP_MS, pauseSongA = true,
                channels = channels, boostDb = 0f,
            )
        }
        if (!idents.isCompleted) {
            log("station idents are still being voiced; straight into the next song this time")
            return null
        }
        val list = idents.await()
        if (list.isEmpty()) return null
        val spoken = if (jingles.isNotEmpty()) count - count / Station.JINGLE_EVERY else count // spoken idents so far
        val (line, audio) = list[spoken % list.size]
        return Switch(
            nextId = null, line = line, audio = audio, speechS = audio.samples.size.toDouble() / audio.sampleRate,
            startBeforeEndS = IDENT_OVER_A_S, overlapMs = 0L, pauseSongA = false,
        )
    }

    /** Fetch, write, voice and wrap the bulletin ([upcoming] = the song after it; its artist may get a story). */
    private suspend fun prepareNews(upcoming: Track?, withWeather: Boolean): News.Bulletin? = try {
        val t0 = SystemClock.elapsedRealtime()
        news.build(host, upcoming, withWeather).also { b ->
            if (b == null) log("news bulletin: nothing to report this time")
            else log("news bulletin ready: ${secs(b.audio.samples.size / 2.0 / b.audio.sampleRate)}, ${b.stories} " +
                "stories (prepared in ${secs((SystemClock.elapsedRealtime() - t0) / 1000.0)}): ${b.script}")
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Log.e(TAG, "Preparing the news bulletin failed", e)
        log("news bulletin failed (${e.javaClass.simpleName})")
        null
    }

    /** A bulletin as a handover: it plays between the songs, like a jingle. */
    private fun newsSwitch(b: News.Bulletin) = Switch(
        nextId = null, line = "[news] ${b.script}", audio = b.audio,
        speechS = b.audio.samples.size.toDouble() / b.channels / b.audio.sampleRate,
        startBeforeEndS = NEWS_OVER_A_S, overlapMs = NEWS_OVERLAP_MS, pauseSongA = true,
        channels = b.channels, boostDb = null, // the voice's usual boost; News already scaled the jingles for it
    )

    // ── Running the moments ─────────────────────────────────────────────────

    /** Dip the music, say the line over the song, bring the music back up. */
    private suspend fun dropIn(plan: DropIn, playback: Playback, readAtMs: Long) {
        val track = playback.track ?: return
        // Time the start from a fresh position reading if Spotify answers quickly; otherwise from the
        // loop's last reading and the phone's clock (a slow answer would make him late).
        var voiceAt = readAtMs + (plan.startS * 1000).toLong() - playback.progressMs
        val fresh = quickPlayback(FRESH_READING_MAX_MS)
        if (fresh == null) {
            log("(Spotify slow to answer; timing from the last reading)")
        } else {
            val (reading, at) = fresh
            if (reading?.track?.id != track.id) return
            voiceAt = at + (plan.startS * 1000).toLong() - reading.progressMs
        }
        delay(maxOf(voiceAt - DIP_MS - SystemClock.elapsedRealtime(), 0))

        // Measured just before he talks, so it's the music alone. Nobody singing under him: only a light dip, with
        // Spotify's own volume (Android's dip has one depth, too deep for an instrumental stretch).
        val measured = dipFor(settings.dropInLevel)
        val choice = if (plan.instrumental && measured.dip) {
            DipChoice(true, INSTRUMENTAL_LEVEL, "no singing under him: light dip (${measured.note})")
        } else measured
        log(choice.note)
        val volume = playback.volumePercent
            ?.takeIf { (settings.dropInDip == RJSettings.DIP_SPOTIFY || plan.instrumental) && choice.dip }
            ?.let { SpotifyVolume(it, playback.deviceId) }
        log("🎙️ RJ (over the song): ${plan.pick.line}")
        status("🎙️ ${plan.pick.line}")
        var playing: RJVoice.Playing? = null
        try {
            playing = when {
                !choice.dip -> voice.start(plan.audio, dip = false) // quiet passage: leave the music alone
                volume != null && volume.fade(choice.spotifyLevel, DIP_MS, 3) ->
                    voice.start(plan.audio, dip = false) // Spotify's own volume is already down
                plan.instrumental -> voice.start(plan.audio, dip = false) // Spotify won't take a light dip: none
                else -> voice.start(plan.audio, dip = true, delayMs = DIP_MS) // Android dips Spotify, then he talks
            }
            while (playing.remainingMs() > -200) {
                if (RJ.takeSkip()) {
                    playing.stop()
                    log("drop-in skipped by the listener")
                    break
                }
                delay(100)
            }
            volume?.fade(1f, RISE_MS, 6)
        } finally {
            playing?.stop()
            withContext(NonCancellable) { volume?.restore() }
        }
    }

    /** The station idents, once voiced (used by the debug test below). */
    private var identsReady: Deferred<List<Pair<String, GeneratedAudio>>>? = null

    /**
     * Debug test (sent over USB, see RJService): say a station ident right now, over whatever is playing,
     * with the loudness-aware dip forced on. Lets us check the dip decision at a chosen spot in a song.
     */
    suspend fun testDropIn() {
        val idents = identsReady?.takeIf { it.isCompleted }?.await().orEmpty()
        val (line, audio) = idents.randomOrNull() ?: return log("TEST drop-in: idents not ready yet")
        val choice = dipFor(settings.dropInLevel, forceDynamic = true)
        log("TEST drop-in: ${choice.note}")
        log("🎙️ RJ (test): $line")
        val playing = if (choice.dip) voice.start(audio, dip = true, delayMs = DIP_MS) else voice.start(audio, dip = false)
        try {
            playing.awaitEnd()
        } finally {
            playing.stop()
        }
    }

    /** How much to dip the music under a drop-in, and the log line explaining it. */
    private class DipChoice(val dip: Boolean, val spotifyLevel: Float, val note: String)

    /**
     * Loudness-aware dip: loud passages get the usual dip ([fullLevel]); quiet ones get less, or none
     * (the music would all but vanish under him). Measured over the last [MEASURE_MS], before he talks.
     * Android's own dip has one fixed depth, so in that mode "less" means none below the midpoint.
     */
    private fun dipFor(fullLevel: Float, forceDynamic: Boolean = false): DipChoice {
        val db = RJ.meter.averageDb(MEASURE_MS)
            ?: return DipChoice(true, fullLevel, "music level: not measured (usual dip)")
        val level = "music level before the RJ: %.1f dB".format(Locale.US, db)
        if (db <= METER_DEAD_DB) {
            // Music doesn't measure as pure silence while it plays: the meter has lost the output (seen on Nov 13,
            // -96 dB under a chorus, so the drop-in got no dip). Use the usual dip and re-attach the meter.
            RJ.meter.stop()
            val back = RJ.meter.start()
            return DipChoice(true, fullLevel, "$level: the meter isn't hearing the music (usual dip; " +
                if (back) "meter restarted)" else "meter couldn't restart)")
        }
        if (!settings.dynamicDip && !forceDynamic) return DipChoice(true, fullLevel, "$level (usual dip; loudness-aware dips are off)")
        val loudness = ((db - QUIET_DB) / (LOUD_DB - QUIET_DB)).coerceIn(0.0, 1.0).toFloat() // 0 quiet … 1 loud
        return when {
            loudness >= 1f -> DipChoice(true, fullLevel, "$level → loud: usual dip")
            loudness <= 0f -> DipChoice(false, 1f, "$level → quiet: no dip")
            else -> DipChoice(
                dip = true, // Android's dip has one depth: anything above near-silence gets it
                spotifyLevel = 1f - loudness * (1f - fullLevel),
                note = "$level → in between (%.0f%% of the way to loud)".format(Locale.US, loudness * 100),
            )
        }
    }

    /** Spotify's own volume for the drop-in dip, as fractions of the listener's normal volume. */
    private inner class SpotifyVolume(private val normal: Int, private val deviceId: String?) {
        private var level = 1f
        private var works = true

        /** False if Spotify refuses volume changes on this device (then we use Android's dip). */
        suspend fun fade(to: Float, ms: Long, steps: Int): Boolean {
            val from = level
            for (i in 1..steps) {
                if (!works) return false
                try {
                    api.setVolume((normal * (from + (to - from) * i / steps)).roundToInt(), deviceId)
                    level = from + (to - from) * i / steps
                } catch (e: CancellationException) {
                    throw e
                } catch (e: Exception) {
                    works = false
                    log("(Spotify won't take volume changes here; using Android's dip)")
                    return false
                }
                delay(ms / steps)
            }
            return true
        }

        /** Never leave the listener's volume low, even on errors. */
        suspend fun restore() {
            if (level != 1f) runCatching { api.setVolume(normal, deviceId) }
        }
    }

    /**
     * Talk over the end of song A and hand over to song B (phase3.py's on_air). With
     * [Switch.pauseSongA], song A is paused at its end if he's still talking and song B is brought
     * in [Switch.overlapMs] before he finishes; without it, song A plays out and Spotify starts
     * song B by itself under his voice (hitting the post, idents).
     *
     * [alreadyChanged]: Spotify has already moved to song B, so pause it, talk, and restart it from the top.
     */
    private suspend fun goOnAir(s: Switch, playback: Playback, readAtMs: Long, alreadyChanged: Boolean) {
        val track = playback.track ?: return
        val t0 = SystemClock.elapsedRealtime()
        fun log(event: String) = this.log("  [+%5dms] %s".format(Locale.US, SystemClock.elapsedRealtime() - t0, event))
        var paused = alreadyChanged
        var changed = alreadyChanged
        val deviceId = playback.deviceId // the phone, so we can wake it if Spotify drops it
        val overlapMs = s.overlapMs ?: overlapSettingMs

        try {
            // Re-measure where song A is right now, timing the request so network delay doesn't
            // throw off the end estimate (the progress reading belongs to the request's midpoint).
            var songEnd = readAtMs + (track.durationMs - playback.progressMs)
            if (!alreadyChanged) {
                // A slow answer would make him late (one ident started 7 s after the song ended when this
                // check took ~8 s), so only use it if it comes back quickly.
                val fresh = quickPlayback(FRESH_READING_MAX_MS)
                if (fresh == null) {
                    log("Spotify slow to answer; timing from the last reading")
                } else if (fresh.first?.track?.id == track.id) {
                    songEnd = fresh.second + (track.durationMs - fresh.first!!.progressMs)
                }
                // Come in exactly startBeforeEnd before song A's end (this is what makes the post land).
                delay(maxOf(songEnd - (s.startBeforeEndS * 1000).toLong() - SystemClock.elapsedRealtime(), 0))
            }
            if (alreadyChanged) api.pause()
            status("🎙️ ${s.line}")
            // Logged for calibration only: the next song starts under him and its intro may be loud,
            // so talk breaks and idents keep the usual dip for now.
            RJ.meter.averageDb(MEASURE_MS)?.let { this.log("music level before the RJ: %.1f dB (usual dip)".format(Locale.US, it)) }
            this.log("🎙️ RJ: ${s.line}")
            // Nobody singing under him: a light dip with Spotify's own volume instead of Android's (deeper) one.
            val light = if (s.instrumental) playback.volumePercent?.let { SpotifyVolume(it, deviceId) } else null
            if (light != null && light.fade(INSTRUMENTAL_LEVEL, DIP_MS, 3)) this.log("no singing under him: light dip")
            val playing = voice.start(s.audio, dip = !s.instrumental, channels = s.channels,
                boostDb = s.boostDb ?: settings.voiceBoostDb) // otherwise Spotify ducks via audio focus
            log("RJ starts (%.1fs of speech); song A ends in %.1fs".format(Locale.US,
                playing.remainingMs() / 1000.0, (songEnd - SystemClock.elapsedRealtime()) / 1000.0))
            try {
              try {
                // While the RJ talks: pause song A just before its end if the RJ is still going, and
                // check often for Spotify moving on early, so any bleed is as short as possible.
                // Starting song B takes a round trip or two to Spotify, so begin that much earlier
                // to make the overlap you hear match the setting.
                var nextPoll = SystemClock.elapsedRealtime() + POLL_TALK_MS
                while (playing.remainingMs() > overlapMs + if (s.pauseSongA || paused) startLatencyMs else 0) {
                    val now = SystemClock.elapsedRealtime()
                    if (RJ.takeSkip()) { // the listener doesn't want this one: stop talking, on to the next song
                        playing.stop()
                        log("skipped by the listener")
                        if (!paused) {
                            api.pause()
                            paused = true
                        }
                        break
                    }
                    if (!s.pauseSongA || paused) {
                        // Song A plays out; Spotify starts song B by itself under his voice.
                    } else if (now >= songEnd - PAUSE_GUARD_MS) {
                        api.pause()
                        paused = true
                        log("paused song A (planned, %.1fs before its end)".format(Locale.US, (songEnd - now) / 1000.0))
                    } else if (now >= nextPoll) {
                        nextPoll = now + POLL_TALK_MS
                        val current = api.playback()?.track
                        if (current != null && current.id != track.id) {
                            api.pause() // Spotify moved on early; hold the next song until the RJ is nearly done
                            paused = true
                            changed = true
                            log("Spotify moved to '${current.name}' early (expected end in %.1fs); paused it"
                                .format(Locale.US, (songEnd - now) / 1000.0))
                        }
                    }
                    delay(50)
                }

                // Bring in song B under the RJ's last words (it stays ducked until we release focus).
                if (paused) {
                    val bringInStart = SystemClock.elapsedRealtime()
                    if (!changed) {
                        val current = api.playback()?.track
                        changed = current != null && current.id != track.id
                    }
                    if (changed) {
                        onDevice(deviceId, ::log) { api.seekToStart(it) }
                        onDevice(deviceId, ::log, KeyEvent.KEYCODE_MEDIA_PLAY) { api.play(it) }
                    } else {
                        onDevice(deviceId, ::log, KeyEvent.KEYCODE_MEDIA_NEXT) { api.next(it) }
                    }
                    // Learn how long starting song B takes on this network (smoothed), for next time.
                    val took = SystemClock.elapsedRealtime() - bringInStart
                    startLatencyMs = (startLatencyMs * 0.6 + took * 0.4).toLong().coerceIn(0, 3000)
                    log("song B ${if (changed) "restarted from 0:00" else "started (next)"} under the RJ, " +
                        "%.1fs before the RJ ends (took %dms to start)".format(Locale.US, playing.remainingMs() / 1000.0, took))
                    if (!changed) {
                        delay(400)
                        if (api.playback()?.isPlaying != true) onDevice(deviceId, ::log, KeyEvent.KEYCODE_MEDIA_PLAY) { api.play(it) }
                    }
                } else {
                    log("RJ finishing; song A plays out and Spotify moves on by itself")
                }
              } catch (e: CancellationException) {
                throw e
              } catch (e: SpotifySessionExpired) {
                throw e
              } catch (e: Exception) {
                // A Spotify hiccup mid-transition must never cut the RJ off: log it, let him
                // finish his line, and sort the music out afterwards.
                Log.e(TAG, "Transition step failed; the RJ keeps talking", e)
                log("transition step failed: ${e.message?.lineSequence()?.firstOrNull()}")
              }
                playing.awaitEnd()
                log("RJ finished")
                delay(holdDipMs) // keep the next song dipped a moment after the RJ's last word
            } finally {
                playing.stop() // releases audio focus: Spotify comes back up smoothly
                withContext(NonCancellable) { light?.fade(1f, RISE_MS, 6); light?.restore() }
                log("dip released")
            }
            // Never leave the music stopped after the RJ is done.
            if (paused && api.playback()?.isPlaying != true) {
                onDevice(deviceId, ::log, KeyEvent.KEYCODE_MEDIA_PLAY) { api.play(it) }
                log("music wasn't playing after the RJ; resumed it")
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.e(TAG, "Transition failed", e)
            status("Transition hiccup: ${e.message?.lineSequence()?.firstOrNull()}")
            if (paused) runCatching { onDevice(deviceId, ::log, KeyEvent.KEYCODE_MEDIA_PLAY) { api.play(it) } }
            if (e is SpotifySessionExpired) throw e
        }
    }

    /**
     * Runs a Spotify playback command. If Spotify says there's no active device (a paused phone
     * can drop out after a moment), wake our phone back up as the player and retry on it.
     */
    /**
     * A Spotify command; if Spotify has dropped the phone as its player (it does after a long pause, e.g. a
     * minute-long news bulletin), wake it up and retry. If that fails too, press [mediaKey] on the phone itself:
     * that reaches the local Spotify app directly, whatever Spotify's servers think.
     */
    private suspend fun onDevice(
        deviceId: String?, log: (String) -> Unit, mediaKey: Int? = null, command: suspend (String?) -> Unit,
    ) {
        try {
            command(null)
        } catch (e: SpotifyException) {
            if (!e.isNoActiveDevice || deviceId == null) throw e
            log("Spotify dropped the phone as the active player; waking it up")
            try {
                api.transferTo(deviceId)
                delay(300)
                command(deviceId)
            } catch (e2: SpotifyException) {
                if (mediaKey == null) throw e2
                log("Spotify still can't find the phone; pressing the phone's media key instead")
                voice.mediaKey(mediaKey)
                if (mediaKey != KeyEvent.KEYCODE_MEDIA_PLAY) {
                    delay(800)
                    voice.mediaKey(KeyEvent.KEYCODE_MEDIA_PLAY) // make sure it actually plays
                }
            }
        }
    }

    private fun mmss(seconds: Double) = Lyrics.mmss(seconds)
    private fun minSec(seconds: Double) = "%d:%02d".format(Locale.US, (seconds / 60).toInt(), (seconds % 60).toInt())
    private fun secs(seconds: Double) = "%.1fs".format(Locale.US, seconds)

    companion object {
        private const val TAG = "SpotifyRJ"

        // Drop-ins (phase4.py)
        private const val DIP_MS = 600L // the music dips this long before he starts talking
        private const val RISE_MS = 1500L // ...and comes back up over this long after his last word (Spotify volume mode)
        private const val END_MARGIN_S = 10.0 // a drop-in must finish at least this long before the song ends

        // Talk breaks and idents (phase4.py)
        private const val MIN_OVER_A_S = 2.0 // ...whatever his line's real length turns out to be
        private const val MAX_OVER_A_S = 25.0
        private const val MIN_INTRO_S = 1.5 // vocals sooner than this: a normal link instead
        private const val MAX_INTRO_S = 25.0 // treat longer instrumental intros as "talk over the first 25 s"
        private const val IDENT_OVER_A_S = 3.5 // station ident: start this long before the song ends (songs often fade out)
        private const val COLD_START_S = 1.0 // cold link: start this long before song A's end (it's paused just before)
        private const val NEWS_OVER_A_S = 1.5 // a bulletin starts just before song A ends (then it pauses)...
        private const val NEWS_OVERLAP_MS = 1000L // ...and song B comes in under the outro jingle's ring-out
        private const val JINGLE_OVER_A_S = 1.5 // jingle: start just before song A ends (then it pauses)...
        private const val JINGLE_OVERLAP_MS = 1000L // ...and song B comes in under the jingle's ring-out
        private const val PRECISE_START_S = 2.0 // hand over to goOnAir this long early; it waits for the exact moment
        private const val FRESH_READING_MAX_MS = 1500L // a last-moment position check slower than this is ignored

        // Loudness-aware dips. Calibrated 2026-10-16 on the Redmi + Bluetooth (readings don't depend on the
        // phone volume): full choruses -31 to -35 dB, quiet verses about -38, breakdowns -39/-40, soft piano
        // intros and endings winding down about -43. Choruses/hooks keep the usual dip; soft passages get none.
        private const val MEASURE_MS = 2000L // average the music's level over this long before he talks
        // Recalibrated after a listening session: choruses and hooks under drop-ins measured -41 to -46 dB, and
        // the listener wanted those dipped. Only near-silence (fade-outs, soft intros) goes undipped now.
        private const val LOUD_DB = -42.0 // at or above: the usual dip
        private const val QUIET_DB = -50.0 // at or below: no dip
        private const val METER_DEAD_DB = -80.0 // at or below while music plays: the meter has lost the output
        private const val LATE_S = 2.0 // a talk break this late can't hit the post any more
        // Over a part with no singing (an intro, an outro, an instrumental gap): only a light dip, as a fraction of the
        // listener's Spotify volume (user: the usual dip there was too much). Built in, not a setting.
        private const val INSTRUMENTAL_LEVEL = 0.9f

        // Test mode (the PC's --jump)
        private const val JUMP_LEAD_S = 8.0 // land this long before a drop-in, talk break or ident
        private const val JUMP_AFTER_MS = 8000L // keep listening this long after a drop-in, then skip to the next song
        private const val JUMP_STRAIGHT_S = 12.0 // straight: skip to this long before the end

        // Pause this long before our estimate of song A's end, so Spotify never gets to song B first.
        // (Only cuts a moment of song A that's already under the RJ's voice.)
        private const val PAUSE_GUARD_MS = 1500L
        private const val POLL_TALK_MS = 300L // how often to check for an early switch while the RJ talks
        private const val POLL_SLOW_MS = 2000L
        private const val POLL_FAST_MS = 250L
    }
}
