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
    )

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
        // Program director mode: Claude picks which song gets what (the clock's round still sets the mix).
        val director = if (settings.programDirector) Director(writer, lyrics, clock, this) else null
        var deciding: Deferred<Pair<Moment, String>>? = null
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
                        // A talk break that was ready but didn't get to air before Spotify moved on (it was
                        // late, or Crossfade/Automix): pause the new song, talk, restart it from the top.
                        val late = switchJob?.takeIf { it.isCompleted && !it.isCancelled }?.await() ?: switch
                        if (currentId != null && !done && kind == Moment.TALK_BREAK && late?.nextId == track.id) {
                            log("talk break for '${track.name}' missed its moment; running it now")
                            goOnAir(late.copy(pauseSongA = true, overlapMs = null), playback, readAtMs, alreadyChanged = true)
                        }
                        planJob?.cancel()
                        switchJob?.cancel()
                        planJob = null; plan = null; switchJob = null; switch = null
                        done = false; jumped = false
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
                        kind = clock.next()
                        log("♪ ${track.name} — ${track.artists} (${minSec(durationS)}) → ending: ${kind.label}")
                        RJ.moment.value = "This song's ending: ${kind.label}"
                        launch { prefetchNext() }
                        if (kind == Moment.DROP_IN) planJob = async { planDropIn(track, progressS) }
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
                        val (decided, why) = decision.await()
                        kind = decided
                        log("director → ${kind.label}: $why")
                        RJ.moment.value = "This song's ending: ${kind.label}"
                        if (kind == Moment.DROP_IN) planJob = async { planDropIn(track, playback.progressMs / 1000.0) }
                        continue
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
                        if (switchJob == null && switch == null && (remainingS <= talkBreakLeadS || jump)) {
                            switchJob = if (kind == Moment.TALK_BREAK) {
                                val songEndMs = SystemClock.elapsedRealtime() + (remainingS * 1000).toLong()
                                async { prepareTalkBreak(track, songEndMs) }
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
                                    val post = if (s.introS != null) "hits the post: next song's vocals at ${secs(s.introS)}"
                                    else "normal link (${s.note})"
                                    log("talk break ready: ${secs(s.speechS)}, starts ${secs(s.startBeforeEndS)} before " +
                                        "the end · $post (prepared in ${secs(s.prepS)})")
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
                            if (jump && !jumped && progressS >= holdUntilS) {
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
                        remainingS < 30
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

    /** Timed lyrics → Claude's pick → voiced line. */
    private suspend fun planDropIn(track: Track, progressS: Double): DropInResult = try {
        val durationS = track.durationMs / 1000.0
        val found = lyrics.fetch(track)
        val lines = found.lines
        if (lines == null) {
            DropInResult(null, found.status)
        } else {
            val upcoming = try {
                api.queue().firstOrNull()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                null
            }
            val t0 = SystemClock.elapsedRealtime()
            val pick = writer.planDropIn(track, upcoming, Lyrics.endingExcerpt(lines, durationS), progressS)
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
                    DropInResult(DropIn(pick, audio, speechS, startS, note, planS), "")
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
     * A switchover link, timed to hit the post when we know where the next song's vocals start.
     * [songEndMs]: when the current song ends (elapsedRealtime), so the time check fits when it airs.
     */
    private suspend fun prepareTalkBreak(track: Track, songEndMs: Long): Switch? = try {
        val upcoming = api.queue().firstOrNull()
        if (upcoming == null) {
            log("talk break: nothing queued after this song")
            null
        } else {
            status("♪ ${track.name} — writing the talk break for '${upcoming.name}'...")
            val t0 = SystemClock.elapsedRealtime()
            val upLyrics = lyrics.fetch(upcoming)
            val vocals = Lyrics.firstVocal(upLyrics.lines, upcoming.name, upcoming.mainArtist)
            if (vocals != null && vocals >= MIN_INTRO_S) {
                val intro = minOf(vocals, MAX_INTRO_S)
                val onAirInS = (songEndMs - SystemClock.elapsedRealtime()) / 1000.0 - TALK_OVER_A_S
                val line = writer.writeLink(track, upcoming, introS = intro, totalS = TALK_OVER_A_S + intro, onAirInS = onAirInS)
                val audio = voice.synth(line, host)
                val speechS = audio.samples.size.toDouble() / audio.sampleRate
                // Start so he finishes `intro` seconds after this song ends: song B starts by itself at
                // the end of song A, and its vocals come in just as he stops.
                Switch(
                    nextId = upcoming.id, line = line, audio = audio, speechS = speechS,
                    startBeforeEndS = (speechS - intro).coerceIn(MIN_OVER_A_S, MAX_OVER_A_S),
                    overlapMs = 0L, pauseSongA = false, introS = intro,
                    prepS = (SystemClock.elapsedRealtime() - t0) / 1000.0,
                )
            } else {
                val onAirInS = (songEndMs - SystemClock.elapsedRealtime()) / 1000.0 - talkOverS
                val line = writer.writeLink(track, upcoming, onAirInS = onAirInS)
                val audio = voice.synth(line, host)
                Switch(
                    nextId = upcoming.id, line = line, audio = audio,
                    speechS = audio.samples.size.toDouble() / audio.sampleRate,
                    startBeforeEndS = talkOverS, overlapMs = null, pauseSongA = true,
                    note = if (vocals != null) "vocals start straight away" else "next song's vocal start unknown: ${upLyrics.status}",
                    prepS = (SystemClock.elapsedRealtime() - t0) / 1000.0,
                )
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

        // Measured just before he talks, so it's the music alone.
        val choice = dipFor(settings.dropInLevel)
        log(choice.note)
        val volume = playback.volumePercent
            ?.takeIf { settings.dropInDip == RJSettings.DIP_SPOTIFY && choice.dip }
            ?.let { SpotifyVolume(it, playback.deviceId) }
        log("🎙️ RJ (over the song): ${plan.pick.line}")
        status("🎙️ ${plan.pick.line}")
        var playing: RJVoice.Playing? = null
        try {
            playing = when {
                !choice.dip -> voice.start(plan.audio, dip = false) // quiet passage: leave the music alone
                volume != null && volume.fade(choice.spotifyLevel, DIP_MS, 3) ->
                    voice.start(plan.audio, dip = false) // Spotify's own volume is already down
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
            val playing = voice.start(s.audio, channels = s.channels, boostDb = s.boostDb ?: settings.voiceBoostDb) // Spotify ducks via audio focus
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
        private const val TALK_OVER_A_S = 10.0 // talk break: how much of the ending song the RJ talks over (aim)
        private const val MIN_OVER_A_S = 2.0 // ...whatever his line's real length turns out to be
        private const val MAX_OVER_A_S = 25.0
        private const val MIN_INTRO_S = 1.5 // vocals sooner than this: a normal link instead
        private const val MAX_INTRO_S = 25.0 // treat longer instrumental intros as "talk over the first 25 s"
        private const val IDENT_OVER_A_S = 3.5 // station ident: start this long before the song ends (songs often fade out)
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
        private const val LATE_S = 2.0 // a talk break this late can't hit the post any more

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
