"""Phase 4: the RJ drops in near the end of songs, like real radio.

For each song, while it plays:
  1. Fetch its timed lyrics and ask Claude for a moment near the end to talk over (a hook,
     a chant, a closing chorus) plus what to say, then voice it. All in the background.
  2. At that moment: dip Spotify, the RJ talks, bring Spotify back up. The song plays out.
  3. Switchover: if he dropped in, the next song just starts. If there was no good moment
     (no timed lyrics, or Claude chose silence), the phase-3 switchover link plays instead.

Usage:
    python phase4.py           # play your playlist normally; the RJ follows along
    python phase4.py --jump    # test mode: skip to 8 s before each drop-in, then on to the next song
"""

import concurrent.futures
import sys
import time

import requests
import spotipy
from dotenv import load_dotenv

import phase3
from phase2 import next_in_queue
from rj import lyrics
from rj.spotify_client import SpotifyLoginExpired, describe, get_spotify
from rj.voice import RJVoice
from rj.writer import RJWriter, fit_drop_in

DROPIN_DUCK = 0.70  # Spotify volume while the RJ talks over a song that's still going (fraction of normal)
DIP_SECONDS = 0.6  # how fast the music dips as he comes in
RISE_SECONDS = 1.5  # how fast it comes back up after his last word
END_MARGIN_S = 10  # a drop-in must finish at least this long before the song ends
JUMP_LEAD_S = 8  # --jump: land this long before the drop-in
JUMP_AFTER_S = 5  # --jump: keep listening this long after the drop-in, then skip to the next song


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {msg}")


_prefetcher = concurrent.futures.ThreadPoolExecutor(max_workers=1)


def prefetch(track: dict) -> None:
    """Fetch (and cache) a track's timed lyrics in the background, ahead of time."""
    _prefetcher.submit(lyrics.fetch, track["name"], track["artists"][0]["name"], track["album"]["name"],
                       track["duration_ms"] / 1000, track["id"])


def plan_for(sp, writer: RJWriter, voice: RJVoice, track: dict) -> dict:
    """Runs in the background: timed lyrics → Claude's plan → voiced line."""
    duration = track["duration_ms"] / 1000
    artist = track["artists"][0]["name"]
    lines, status = lyrics.fetch(track["name"], artist, track["album"]["name"], duration, track["id"])
    if not lines:
        return {"track_id": track["id"], "drop_in": False, "reason": status}
    upcoming = next_in_queue(sp)
    if upcoming:  # warm the lyrics cache for the next song while this one plays
        prefetch(upcoming)
    t0 = time.monotonic()
    plan = writer.plan_drop_in(track, upcoming, lyrics.ending_excerpt(lines, duration))
    plan["track_id"] = track["id"]
    plan["plan_s"] = time.monotonic() - t0
    if plan["drop_in"]:
        audio, sr = voice.synth(plan["line"])
        plan.update(audio=audio, sr=sr, speech=len(audio) / sr)
        plan["claude_start"] = plan["start_seconds"]
        plan["start_seconds"], plan["timing_note"] = fit_drop_in(plan, plan["speech"])
        if plan["start_seconds"] + plan["speech"] > duration - END_MARGIN_S:
            plan["drop_in"] = False
            plan["reason"] = f"line ({plan['speech']:.1f}s) would run too close to the end of the song"
    return plan


def drop_in(sp, voice: RJVoice, plan: dict, playback: dict) -> None:
    """Dip the music, say the line over the song, bring the music back up."""
    volume = phase3.Volume(sp, playback["device"].get("volume_percent"))
    try:
        volume.fade(DROPIN_DUCK, seconds=DIP_SECONDS, steps=3)
        print(f"\n🎙️  RJ (over the song): {plan['line']}\n")
        length = voice.start(plan["audio"], plan["sr"])
        time.sleep(length)
        volume.fade(1.0, seconds=RISE_SECONDS, steps=6)
    finally:
        volume.restore()


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    load_dotenv()
    jump = "--jump" in sys.argv
    sp = get_spotify()
    writer = RJWriter()
    print("Loading voice...")
    voice = RJVoice()
    planner = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    log("On air" + (" (test mode: jumping to each drop-in)" if jump else "") + ". Ctrl+C to stop.\n")

    current_id = None
    future = None  # the background plan for the current song
    plan = None
    dropped = False  # already dropped in on this song
    switch = None  # prepared switchover link (only used when there's no drop-in)

    try:
        while True:
            try:
                playback = sp.current_playback()
                track = playback.get("item") if playback else None
                if not track or track.get("type") != "track" or not playback["is_playing"]:
                    time.sleep(1)
                    continue

                if track["id"] != current_id:
                    current_id, plan, dropped, switch = track["id"], None, False, None
                    log(f"♪ {describe(track)}  ({lyrics.mmss(track['duration_ms'] / 1000)[:-2]})")
                    future = planner.submit(plan_for, sp, writer, voice, track)
                    continue

                duration = track["duration_ms"] / 1000
                progress = playback["progress_ms"] / 1000

                # The plan just finished in the background.
                if plan is None and future is not None and future.done():
                    try:
                        plan = future.result()
                    except Exception as e:  # network hiccup etc.: just no drop-in this time
                        plan = {"drop_in": False, "reason": f"planning failed ({type(e).__name__})"}
                    if plan["drop_in"]:
                        log(f"   plan: moment {lyrics.mmss(plan['moment_start_seconds'])}–{lyrics.mmss(plan['moment_end_seconds'])}, "
                            f"RJ in at {lyrics.mmss(plan['start_seconds'])} for {plan['speech']:.1f}s "
                            f"(planned in {plan.get('plan_s', 0):.1f}s) · {plan['moment']}")
                        if plan.get("timing_note"):
                            log(f"   timing: Claude said {lyrics.mmss(plan['claude_start'])}, {plan['timing_note']}")
                        if progress > plan["start_seconds"] - 1:
                            log("   …but that moment has already passed; no drop-in on this song")
                            plan["drop_in"] = False
                        elif jump:
                            sp.seek_track(int(max(plan["start_seconds"] - JUMP_LEAD_S, 0) * 1000))
                            log(f"   (jumped to {lyrics.mmss(max(plan['start_seconds'] - JUMP_LEAD_S, 0))})")
                            time.sleep(0.5)
                            continue
                    else:
                        log(f"   no drop-in: {plan['reason']}")
                        if jump:
                            log("   (test mode: skipping to the next song)")
                            time.sleep(2)
                            sp.next_track()
                            time.sleep(1)
                            continue

                # Drop in at the planned moment.
                if plan and plan["drop_in"] and not dropped:
                    until = plan["start_seconds"] - DIP_SECONDS - progress
                    if until <= 3:
                        time.sleep(max(until, 0))  # fine-grained wait for the exact moment
                        drop_in(sp, voice, plan, playback)
                        dropped = True
                        log("   drop-in done; the song plays out, next song starts clean")
                        if jump:
                            time.sleep(JUMP_AFTER_S)
                            sp.next_track()
                            time.sleep(1)
                        continue

                # No drop-in on this song: fall back to the phase-3 switchover link.
                if plan and not plan["drop_in"] and not jump:
                    remaining = duration - progress
                    if switch is None and remaining <= phase3.LEAD_SECONDS:
                        switch = phase3.prepare(sp, writer, voice, track) or {}
                        continue
                    if switch and remaining <= phase3.TALK_OVER:
                        phase3.on_air(sp, voice, switch, playback)
                        switch = {}
                        continue

                near = plan and plan["drop_in"] and not dropped and plan["start_seconds"] - progress < 6
                time.sleep(0.25 if near else 1.0)
            except SpotifyLoginExpired:
                raise
            except (requests.RequestException, spotipy.SpotifyException) as e:
                # A network blip or Spotify hiccup must never freeze or end the show.
                log(f"   ⚠ Spotify unreachable ({type(e).__name__}); retrying in 3s")
                time.sleep(3)
    except KeyboardInterrupt:
        print("\nOff air. 👋")
    finally:
        planner.shutdown(wait=False, cancel_futures=True)
        _prefetcher.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
