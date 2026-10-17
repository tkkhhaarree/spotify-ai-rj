"""Phase 4: a radio-style show. Each song ending gets one of four moments, dealt from a
"format clock" (station.FORMAT_MIX, a shuffle bag so the mix holds every 10 songs):

  straight     the next song just starts, no talk
  station_id   a short station ident as one song hands over to the next
  talk_break   the RJ talks over the ending and the next song's intro, timed so his last word
               lands as its vocals start ("hitting the post"; a normal link if we can't tell)
  drop_in      the RJ talks over a closing hook (Claude picks the moment from timed lyrics);
               if there's no good spot in this song, it becomes a talk break

Usage:
    python phase4.py           # play your playlist normally; the RJ follows along
    python phase4.py --jump    # test mode: skip ahead to each moment, then on to the next song
    python phase4.py --host pop  # Roxy on Neon 101.5 (default: --host rock, or RJ_HOST in .env)
    python phase4.py --no-news   # no news bulletins (they're on when the station has its bulletin jingles)
    python phase4.py --director  # program director: Claude picks what each song ending gets (or RJ_DIRECTOR=1)
"""

import concurrent.futures
import glob
import os
import sys
import time

import requests
import spotipy
import soundfile as sf
from dotenv import load_dotenv

import phase3
from phase2 import next_in_queue
from rj import hosts, lyrics, news, station
from rj.director import Director, LABELS as DIRECTOR_LABELS
from rj.format_clock import FormatClock
from rj.spotify_client import SpotifyLoginExpired, describe, get_spotify
from rj.voice import RJVoice
from rj.writer import RJWriter, fit_drop_in

DROPIN_DUCK = 0.80  # Spotify volume while the RJ talks over a song that's still going (fraction of normal)
DIP_SECONDS = 0.6  # how fast the music dips as he comes in
RISE_SECONDS = 1.5  # how fast it comes back up after his last word
END_MARGIN_S = 10  # a drop-in must finish at least this long before the song ends

TALK_OVER_A_S = 10  # talk break: how much of the ending song the RJ talks over (aim)
MIN_OVER_A_S, MAX_OVER_A_S = 2, 25  # ...whatever his line's real length turns out to be
MAX_INTRO_S = 25  # treat longer instrumental intros as "talk over the first 25 s"
IDENT_OVER_A_S = 3.5  # station ident: start this long before the song ends (songs often fade out at the very end)
# Program director mode: what can be prepared in time on the PC (Claude + Kokoro take a few seconds).
DIRECTOR_MIN_TALK_BREAK_S = 45  # a talk break needs this much of the song left at its start
DIRECTOR_MIN_DROP_IN_S = 25  # a drop-in needs this long before the end of its window
# News bulletin (rj/news.py): about once every NEWS_EVERY songs, between songs like a jingle.
NEWS_EVERY = 10
NEWS_LEAD_S = 90  # start fetching, writing and voicing it this long before the song ends
NEWS_MIN_LEFT_S = 100  # only give a song the bulletin if this much of it is left when it starts
NEWS_OVER_A_S = 1.5  # the intro jingle starts this long before song A ends (then song A pauses)
NEWS_OVERLAP_S = 1.0  # song B comes in under the outro jingle's ring-out
JINGLE_OVER_A_S = 1.5  # jingle (it's music): start just before song A ends, then song A pauses...
JINGLE_OVERLAP_S = 1.0  # ...and song B comes in under the jingle's last chord as it rings out
JINGLE_GAIN = 0.65  # jingles are mastered loud (about 6 dB above a spoken ident); bring them into line

JUMP_LEAD_S = 8  # --jump: land this long before a drop-in
JUMP_AFTER_S = 8  # --jump: keep listening this long after a drop-in, then skip to the next song
JUMP_TO_END_S = 50  # --jump: for the other moments, skip to this long before the song ends

KIND_LABELS = {
    "straight": "straight into the next song",
    "station_id": "station ID",
    "talk_break": "talk break",
    "drop_in": "drop-in",
    "news": "news bulletin",
}


def log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')}  {msg}")


_prefetcher = concurrent.futures.ThreadPoolExecutor(max_workers=1)


def prefetch_next(sp) -> None:
    """Fetch (and cache) the next song's timed lyrics in the background, ahead of time."""
    def work():
        upcoming = next_in_queue(sp)
        if upcoming:
            lyrics.fetch(upcoming["name"], upcoming["artists"][0]["name"], upcoming["album"]["name"],
                         upcoming["duration_ms"] / 1000, upcoming["id"])
    _prefetcher.submit(work)


# ── Preparing each kind of moment (runs in the background) ───────────────────

def prepare_news(sp, writer: RJWriter, voice: RJVoice, host, track: dict, with_weather: bool) -> dict | None:
    """The news bulletin: news + weather -> parts in the host's words -> voiced, wrapped in its jingles."""
    queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
    t0 = time.monotonic()
    seg = news.build_segment(writer, voice, host, [track] + queue, with_weather)
    if not seg:
        return None
    upcoming = queue[0] if queue else None
    return {**seg, "next_id": upcoming["id"] if upcoming else "", "start_before_end": NEWS_OVER_A_S,
            "overlap": NEWS_OVERLAP_S, "pause_song_a": True, "prep_s": time.monotonic() - t0}


def plan_drop_in(sp, writer: RJWriter, voice: RJVoice, track: dict, progress: float = 0.0) -> dict:
    """Timed lyrics → Claude's pick → voiced line."""
    duration = track["duration_ms"] / 1000
    lines, status = lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"], duration, track["id"])
    if not lines:
        return {"drop_in": False, "reason": status}
    t0 = time.monotonic()
    plan = writer.plan_drop_in(track, next_in_queue(sp), lyrics.ending_excerpt(lines, duration), progress_s=progress)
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


def prepare_talk_break(sp, writer: RJWriter, voice: RJVoice, track: dict, song_end: float = 0.0) -> dict | None:
    """A switchover link, timed to hit the post when we know where the next song's vocals start.
    [song_end]: time.monotonic() when the current song ends (so the time check fits when it airs)."""
    upcoming = next_in_queue(sp)
    if not upcoming:
        return None
    up_lines, _ = lyrics.fetch(upcoming["name"], upcoming["artists"][0]["name"], upcoming["album"]["name"],
                               upcoming["duration_ms"] / 1000, upcoming["id"])
    intro = lyrics.first_vocal(up_lines, upcoming["name"], upcoming["artists"][0]["name"])
    t0 = time.monotonic()
    if intro is not None and intro >= 1.5:
        intro = min(intro, MAX_INTRO_S)
        line = writer.write_link(track, upcoming, intro_s=intro, total_s=TALK_OVER_A_S + intro,
                                 on_air_in_s=song_end - time.monotonic() - TALK_OVER_A_S)
    else:
        intro_note = "vocals start straight away" if intro is not None else "next song's vocal start unknown"
        intro = None  # a normal link
        line = writer.write_link(track, upcoming, on_air_in_s=song_end - time.monotonic() - phase3.TALK_OVER)
    audio, sr = voice.synth(line)
    speech = len(audio) / sr
    prepared = {"next_id": upcoming["id"], "next_name": upcoming["name"], "line": line, "audio": audio, "sr": sr,
                "speech": speech, "intro": intro, "prep_s": time.monotonic() - t0,
                "intro_note": None if intro is not None else intro_note}
    if intro is not None:
        # Start so he finishes `intro` seconds after this song ends: song B starts by itself at the
        # end of song A, and its vocals come in just as he stops.
        prepared["start_before_end"] = min(max(speech - intro, MIN_OVER_A_S), MAX_OVER_A_S)
        prepared["overlap"], prepared["pause_song_a"] = 0.0, False
    else:
        prepared["start_before_end"] = phase3.TALK_OVER
        prepared["overlap"], prepared["pause_song_a"] = None, True  # phase-3 behaviour
    return prepared


def load_jingles(host) -> list[dict]:
    """The station's jingles (audio/jingles/<station>_*.wav, made by `jingle.py --use`), if it has any."""
    slug = host.station.name.lower().replace(" ", "_")
    jingles = []
    for path in sorted(glob.glob(f"audio/jingles/{slug}_*.wav")):
        audio, sr = sf.read(path, dtype="float32")
        jingles.append({"line": f"[jingle: {os.path.basename(path)[:-4]}]", "audio": audio * JINGLE_GAIN, "sr": sr})
    return jingles


def prepare_ident(sp, idents: list[dict], jingles: list[dict], count: int) -> dict:
    """A spoken ident over the end of the song, or (one in station.JINGLE_EVERY) a jingle in between songs."""
    upcoming = next_in_queue(sp)
    next_id = upcoming["id"] if upcoming else ""
    if jingles and count % station.JINGLE_EVERY == station.JINGLE_EVERY - 1:
        jingle = jingles[(count // station.JINGLE_EVERY) % len(jingles)]
        return {**jingle, "next_id": next_id, "start_before_end": JINGLE_OVER_A_S,
                "overlap": JINGLE_OVERLAP_S, "pause_song_a": True}
    spoken = count - count // station.JINGLE_EVERY if jingles else count  # spoken idents so far
    ident = idents[spoken % len(idents)]
    return {**ident, "next_id": next_id, "start_before_end": IDENT_OVER_A_S,
            "overlap": 0.0, "pause_song_a": False}


# ── Running the moments ──────────────────────────────────────────────────────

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
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    sp = get_spotify()
    writer = RJWriter(host)
    print(f"Loading voice for {host.rj_name} on {host.station.name} {host.station.frequency}...")
    voice = RJVoice(host.voice, host.voice_speed, host.voice_pitch)
    idents = []
    for text in host.station.idents:
        audio, sr = voice.synth(text)
        idents.append({"line": text, "audio": audio, "sr": sr})
    jingles = load_jingles(host)
    if jingles:
        log(f"{len(jingles)} station jingles (one station ID in {station.JINGLE_EVERY})")
    worker = concurrent.futures.ThreadPoolExecutor(max_workers=1)  # Claude + voice, one job at a time
    clock = FormatClock()
    # Program director mode: Claude picks which song gets what (the clock's round still sets the mix).
    director = None
    if "--director" in sys.argv or os.environ.get("RJ_DIRECTOR") == "1":
        director = Director(writer, clock, min_talk_break_s=DIRECTOR_MIN_TALK_BREAK_S, min_drop_in_s=DIRECTOR_MIN_DROP_IN_S)
    idents_played = 0
    # News bulletins: only if the station has its bulletin jingles (jingle.py --news --use), and not --no-news.
    news_on = "--no-news" not in sys.argv and news.pieces(host) is not None
    songs_since_news, bulletins = 0, 0
    if news_on:
        log(f"News bulletin about once every {NEWS_EVERY} songs (press S to skip anything the RJ says)")
    log("On air" + (" (test mode: jumping ahead to each moment)" if jump else "") + ". Ctrl+C to stop.\n")

    current_id = None
    kind = None  # what this song's ending gets
    plan_future = plan = None  # drop-in
    switch_future = switch = None  # talk break / station ID
    done = False  # this song's moment has happened (or been given up)
    jumped = False
    hold_until = 0.0  # --jump: don't jump within this song before this many seconds in
    hold_next = 0.0  # ...set for the next song after a talk break / ident, to hear its vocals land

    try:
        while True:
            try:
                playback = sp.current_playback()
                track = playback.get("item") if playback else None
                if not track or track.get("type") != "track" or not playback["is_playing"]:
                    time.sleep(1)
                    continue

                duration = track["duration_ms"] / 1000
                progress = playback["progress_ms"] / 1000
                remaining = duration - progress

                if track["id"] != current_id:
                    current_id = track["id"]
                    if director:
                        queue = [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
                        kind, why = director.decide(track, queue, progress)
                        log(f"   director: {DIRECTOR_LABELS[kind]} ({why})")
                    else:
                        kind = clock.next()
                    songs_since_news += 1
                    if news_on and songs_since_news >= NEWS_EVERY and remaining >= NEWS_MIN_LEFT_S:
                        kind, songs_since_news = "news", 0
                    plan_future = plan = switch_future = switch = None
                    done = jumped = False
                    hold_until, hold_next = hold_next, 0.0
                    log(f"♪ {describe(track)}  ({lyrics.mmss(duration)[:-2]})  → ending: {KIND_LABELS[kind]}")
                    prefetch_next(sp)
                    if kind == "drop_in":
                        plan_future = worker.submit(plan_drop_in, sp, writer, voice, track, progress)
                    continue

                # ── Drop-in ──
                if kind == "drop_in" and not done:
                    if plan is None and plan_future is not None and plan_future.done():
                        try:
                            plan = plan_future.result()
                        except Exception as e:  # network hiccup etc.
                            plan = {"drop_in": False, "reason": f"planning failed ({type(e).__name__})"}
                        if plan["drop_in"] and progress > plan["start_seconds"] - 1:
                            plan = {"drop_in": False, "reason": "that moment has already passed"}
                        if plan["drop_in"]:
                            log(f"   plan: moment {lyrics.mmss(plan['moment_start_seconds'])}–{lyrics.mmss(plan['moment_end_seconds'])}, "
                                f"RJ in at {lyrics.mmss(plan['start_seconds'])} for {plan['speech']:.1f}s "
                                f"(planned in {plan.get('plan_s', 0):.1f}s) · {plan['moment']}")
                            if plan.get("timing_note"):
                                log(f"   timing: Claude said {lyrics.mmss(plan['claude_start'])}, {plan['timing_note']}")
                        else:
                            log(f"   no drop-in ({plan['reason']}) → talk break instead")
                            kind = "talk_break"
                    elif plan and plan["drop_in"] and jump and not jumped:
                        if progress >= hold_until:
                            jumped = True
                            target = max(plan["start_seconds"] - JUMP_LEAD_S, 0)
                            sp.seek_track(int(target * 1000))
                            log(f"   (jumped to {lyrics.mmss(target)})")
                            time.sleep(0.5)
                            continue
                    elif plan and plan["drop_in"]:
                        until = plan["start_seconds"] - DIP_SECONDS - progress
                        if until <= 3:
                            time.sleep(max(until, 0))  # fine-grained wait for the exact moment
                            drop_in(sp, voice, plan, playback)
                            done = True
                            log("   drop-in done; the song plays out, next song starts clean")
                            if jump:
                                time.sleep(JUMP_AFTER_S)
                                sp.next_track()
                                time.sleep(1)
                            continue

                # ── Straight ──
                if kind == "straight" and jump and not jumped and duration > JUMP_TO_END_S and progress >= hold_until:
                    jumped = True
                    sp.seek_track(int((duration - 12) * 1000))
                    log("   (jumped near the end to hear the straight segue)")
                    continue

                # ── Talk break / station ID ──
                if kind in ("talk_break", "station_id", "news") and not done:
                    if jump and not jumped and remaining > JUMP_TO_END_S and progress >= hold_until:
                        jumped = True
                        sp.seek_track(int((duration - JUMP_TO_END_S) * 1000))
                        log(f"   (jumped to {lyrics.mmss(duration - JUMP_TO_END_S)})")
                        continue
                    lead = NEWS_LEAD_S if kind == "news" else phase3.LEAD_SECONDS + 10
                    if switch_future is None and remaining <= lead:
                        if kind == "news":
                            switch_future = worker.submit(prepare_news, sp, writer, voice, host, track,
                                                          bulletins % 2 == 0)  # weather on every other one
                            bulletins += 1
                        elif kind == "talk_break":
                            switch_future = worker.submit(prepare_talk_break, sp, writer, voice, track,
                                                          time.monotonic() + remaining)
                        else:
                            switch_future = worker.submit(prepare_ident, sp, idents, jingles, idents_played)
                            idents_played += 1
                    if switch is None and switch_future is not None and switch_future.done():
                        try:
                            switch = switch_future.result() or {"line": None}
                        except Exception as e:
                            log(f"   ⚠ couldn't prepare the {KIND_LABELS[kind]}: {type(e).__name__}")
                            switch = {"line": None}
                        if switch.get("line") and kind == "news":
                            log(f"   news bulletin ready: {switch['seconds']:.0f}s, {len(switch['items'])} stories "
                                f"(prepared in {switch['prep_s']:.0f}s): {switch['line']}")
                        if switch.get("line") and kind == "talk_break":
                            post = (f"hits the post: next song's vocals at {switch['intro']:.1f}s"
                                    if switch.get("intro") else f"normal link ({switch.get('intro_note')})")
                            log(f"   talk break ready: {switch['speech']:.1f}s, starts {switch['start_before_end']:.1f}s "
                                f"before the end · {post} (prepared in {switch['prep_s']:.1f}s)")
                        if not switch.get("line"):
                            done = True
                    if switch and switch.get("line") and remaining <= switch["start_before_end"]:
                        # Same transition engine for both: music dips under the voice, the song hands
                        # over, music comes back up when he stops.
                        phase3.on_air(sp, voice, switch, playback,
                                      overlap=switch["overlap"], pause_song_a=switch["pause_song_a"])
                        done = True
                        # --jump: let the next song's vocals come in before skipping ahead in it.
                        hold_next = (switch.get("intro") or 3) + 5
                        continue

                near = (kind == "drop_in" and plan and plan.get("drop_in") and not done
                        and plan["start_seconds"] - progress < 6) or remaining < 30
                time.sleep(0.25 if near else 1.0)
            except SpotifyLoginExpired:
                raise
            except (requests.RequestException, spotipy.SpotifyException) as e:
                # A network blip or Spotify hiccup must never freeze or end the show.
                log(f"   ⚠ Spotify unreachable ({type(e).__name__}); retrying in 3s")
                time.sleep(3)
    except KeyboardInterrupt:
        print("\nOff air. 👋")
    except SpotifyLoginExpired as e:
        print(f"\n⚠ {e}")
    finally:
        worker.shutdown(wait=False, cancel_futures=True)
        _prefetcher.shutdown(wait=False, cancel_futures=True)


if __name__ == "__main__":
    main()
