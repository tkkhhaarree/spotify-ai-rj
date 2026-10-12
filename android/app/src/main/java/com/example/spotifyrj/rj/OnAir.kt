package com.example.spotifyrj.rj

import android.os.SystemClock
import android.util.Log
import com.example.spotifyrj.spotify.Playback
import com.example.spotifyrj.spotify.SpotifyApi
import com.example.spotifyrj.spotify.SpotifyException
import com.example.spotifyrj.spotify.SpotifySessionExpired
import com.example.spotifyrj.spotify.Track
import com.k2fsa.sherpa.onnx.GeneratedAudio
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Deferred
import kotlinx.coroutines.async
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive

/**
 * The RJ show loop: a port of phase3.py for the phone.
 *
 *   song A ────────────╲ fading ╲__ (paused here if the RJ is still talking)
 *              🎙️ RJ talking ─────────────────────────╮
 *                                 song B (ducked) ────┴──↗ full volume once the RJ stops
 *
 * Differences from the PC: the link is written + voiced in the background starting
 * LEAD seconds before the end (Kokoro takes ~40 s on the phone), and Spotify is ducked by
 * Android audio focus instead of Web API volume steps.
 */
class OnAir(
    private val api: SpotifyApi,
    private val writer: RJWriter,
    private val voice: RJVoice,
    private val settings: RJSettings,
    private val status: (String) -> Unit,
) {
    // Read fresh from Settings each time, so changes apply to the next link.
    private val leadS get() = settings.leadSeconds.toDouble()
    private val talkOverS get() = settings.talkOverSeconds.toDouble()
    private val overlapMs get() = (settings.overlapSeconds * 1000).toLong()
    private val holdDipMs get() = (settings.holdDipSeconds * 1000).toLong()

    /** How long it takes to get song B playing (Spotify round trips); learned per transition. */
    private var startLatencyMs = 1000L

    private class Prepared(val nextId: String, val line: String, val audio: GeneratedAudio)

    suspend fun run() = coroutineScope {
        status("Loading voice...")
        voice.load()
        status("On air, waiting for music")

        var currentId: String? = null
        var preparing: Deferred<Prepared?>? = null
        var done = false // already talked (or gave up) for the current song

        while (isActive) {
            val playback = try {
                api.playback()
            } catch (e: CancellationException) {
                throw e
            } catch (e: SpotifySessionExpired) {
                throw e // login is gone: stop the show with a clear message
            } catch (e: Exception) {
                Log.w(TAG, "Polling failed: ${e.message}")
                delay(POLL_SLOW_MS)
                continue
            }
            val track = playback?.track
            if (playback == null || track == null || !playback.isPlaying) {
                delay(POLL_SLOW_MS)
                continue
            }

            if (track.id != currentId) {
                // Spotify moved on before our cut-in (e.g. Crossfade/Automix, or the link was late):
                // pause the new song, talk, and restart it from the top.
                val ready = preparing?.takeIf { it.isCompleted }?.await()
                if (currentId != null && !done && ready != null && ready.nextId == track.id) {
                    goOnAir(ready, playback, alreadyChanged = true)
                }
                preparing?.cancel()
                preparing = null
                done = false
                currentId = track.id
                Log.i(TAG, "Now playing: ${track.name} — ${track.artists}")
                status("♪ ${track.name} — ${track.artists}")
                continue
            }

            val remaining = (track.durationMs - playback.progressMs) / 1000.0
            if (preparing == null && !done && remaining <= leadS) {
                val upcoming = try {
                    api.queue().firstOrNull()
                } catch (e: SpotifySessionExpired) {
                    throw e
                } catch (e: Exception) {
                    null
                }
                if (upcoming == null) {
                    done = true // nothing queued (or couldn't tell): stay quiet this time
                } else {
                    status("♪ ${track.name} — writing the link for '${upcoming.name}'...")
                    preparing = async { prepare(track, upcoming) }
                }
            }

            val ready = preparing?.takeIf { it.isCompleted }?.await()
            if (!done && preparing?.isCompleted == true && ready == null) done = true // preparing failed
            if (!done && ready != null && remaining <= talkOverS) {
                val nearFront = try {
                    api.nearFrontIds()
                } catch (e: SpotifySessionExpired) {
                    throw e
                } catch (e: Exception) {
                    emptyList()
                }
                if (ready.nextId in nearFront) {
                    goOnAir(ready, playback, alreadyChanged = false)
                } else {
                    Log.i(TAG, "Queue changed since the link was written; skipping")
                }
                done = true
                preparing = null
                continue
            }

            delay(if (remaining <= talkOverS + 4) POLL_FAST_MS else POLL_SLOW_MS)
        }
    }

    private suspend fun prepare(ended: Track, upcoming: Track): Prepared? = try {
        val t0 = SystemClock.elapsedRealtime()
        val line = writer.writeLink(ended, upcoming)
        val t1 = SystemClock.elapsedRealtime()
        val audio = voice.synth(line)
        val t2 = SystemClock.elapsedRealtime()
        Log.i(TAG, "Link for '${upcoming.name}' ready: text %.1fs + voice %.1fs"
            .format((t1 - t0) / 1000.0, (t2 - t1) / 1000.0))
        status("Link for '${upcoming.name}' ready")
        Prepared(upcoming.id, line, audio)
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        Log.e(TAG, "Preparing the link failed", e)
        status("Couldn't prepare a link: ${e.message}")
        null
    }

    /** Talk over the end of song A and bring song B in under the RJ's last words. */
    private suspend fun goOnAir(prepared: Prepared, playback: Playback, alreadyChanged: Boolean) {
        val track = playback.track ?: return
        val t0 = SystemClock.elapsedRealtime()
        fun log(event: String) = Log.i(TAG, "  [+%5dms] %s".format(SystemClock.elapsedRealtime() - t0, event))
        var paused = alreadyChanged
        var changed = alreadyChanged
        val deviceId = playback.deviceId // the phone, so we can wake it if Spotify drops it

        try {
            // Re-measure where song A is right now, timing the request so network delay doesn't
            // throw off the end estimate (the progress reading belongs to the request's midpoint).
            var songEnd = t0 + (track.durationMs - playback.progressMs)
            if (!alreadyChanged) {
                val before = SystemClock.elapsedRealtime()
                val fresh = api.playback()
                val after = SystemClock.elapsedRealtime()
                if (fresh?.track?.id == track.id) {
                    songEnd = (before + after) / 2 + (track.durationMs - fresh.progressMs)
                }
            }
            if (alreadyChanged) api.pause()
            status("🎙️ ${prepared.line}")
            Log.i(TAG, "On air: ${prepared.line}")
            val playing = voice.start(prepared.audio) // Spotify ducks via audio focus
            log("RJ starts (%.1fs of speech); song A ends in %.1fs".format(
                playing.remainingMs() / 1000.0, (songEnd - SystemClock.elapsedRealtime()) / 1000.0))
            try {
              try {
                // While the RJ talks: pause song A just before its end if the RJ is still going, and
                // check often for Spotify moving on early, so any bleed is as short as possible.
                var nextPoll = SystemClock.elapsedRealtime() + POLL_TALK_MS
                // Starting song B takes a round trip or two to Spotify, so begin that much earlier
                // to make the overlap you hear match the setting.
                while (playing.remainingMs() > overlapMs + startLatencyMs) {
                    val now = SystemClock.elapsedRealtime()
                    if (!paused && now >= songEnd - PAUSE_GUARD_MS) {
                        api.pause()
                        paused = true
                        log("paused song A (planned, %.1fs before its end)".format((songEnd - now) / 1000.0))
                    } else if (!paused && now >= nextPoll) {
                        nextPoll = now + POLL_TALK_MS
                        val current = api.playback()?.track
                        if (current != null && current.id != track.id) {
                            api.pause() // Spotify moved on early; hold the next song until the RJ is nearly done
                            paused = true
                            changed = true
                            log("Spotify moved to '${current.name}' early (expected end in %.1fs); paused it"
                                .format((songEnd - now) / 1000.0))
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
                        onDevice(deviceId, ::log) { api.play(it) }
                    } else {
                        onDevice(deviceId, ::log) { api.next(it) }
                    }
                    // Learn how long starting song B takes on this network (smoothed), for next time.
                    val took = SystemClock.elapsedRealtime() - bringInStart
                    startLatencyMs = (startLatencyMs * 0.6 + took * 0.4).toLong().coerceIn(0, 3000)
                    log("song B ${if (changed) "restarted from 0:00" else "started (next)"} under the RJ, " +
                        "%.1fs before the RJ ends (took %dms to start)".format(playing.remainingMs() / 1000.0, took))
                    if (!changed) {
                        delay(400)
                        if (api.playback()?.isPlaying != true) onDevice(deviceId, ::log) { api.play(it) }
                    }
                } else {
                    log("RJ finishing before song A ends; Spotify moves on by itself")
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
                onDevice(deviceId, ::log) { api.play(it) }
                log("music wasn't playing after the RJ; resumed it")
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            Log.e(TAG, "Transition failed", e)
            status("Transition hiccup: ${e.message?.lineSequence()?.firstOrNull()}")
            if (paused) runCatching { onDevice(deviceId, ::log) { api.play(it) } }
            if (e is SpotifySessionExpired) throw e
        }
    }

    /**
     * Runs a Spotify playback command. If Spotify says there's no active device (a paused phone
     * can drop out after a moment), wake our phone back up as the player and retry on it.
     */
    private suspend fun onDevice(deviceId: String?, log: (String) -> Unit, command: suspend (String?) -> Unit) {
        try {
            command(null)
        } catch (e: SpotifyException) {
            if (!e.isNoActiveDevice || deviceId == null) throw e
            log("Spotify dropped the phone as the active player; waking it up")
            api.transferTo(deviceId)
            delay(300)
            command(deviceId)
        }
    }

    companion object {
        private const val TAG = "SpotifyRJ"
        // Pause this long before our estimate of song A's end, so Spotify never gets to song B first.
        // (Only cuts a moment of song A that's already under the RJ's voice.)
        private const val PAUSE_GUARD_MS = 1500L
        private const val POLL_TALK_MS = 300L // how often to check for an early switch while the RJ talks
        private const val POLL_SLOW_MS = 2000L
        private const val POLL_FAST_MS = 250L
    }
}
