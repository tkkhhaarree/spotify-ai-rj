"""Phase 3: the RJ speaks between songs, radio style.

~LEAD_SECONDS before a song ends we write the link (Claude) and render it to audio (Kokoro).
Then, like a real radio host:

    song A ────────────╲ fading ╲__ (paused here if the RJ is still talking)
               🎙️ RJ talking ─────────────────────────╮
                                    song B ▁▂▃▅▇█────┴────── (starts quietly OVERLAP s before the RJ finishes, swells up)

- The RJ starts talking TALK_OVER seconds before song A ends, with Spotify ducked a little.
- If the RJ is still talking when song A ends, Spotify is paused.
- Song B starts OVERLAP seconds before the RJ finishes at SWELL_FROM of normal volume and rises
  to full over SWELL_SECONDS, so it swells up under the RJ's closing words.

If Spotify moves to the next song early (Crossfade/Automix), we pause it, talk, and restart
it from the top. If you skip to a song we didn't prepare for, the RJ stays quiet.

Usage:
    python phase3.py
"""

import os
import sys
import time

import spotipy
from dotenv import load_dotenv

from phase2 import next_in_queue
from rj.spotify_client import describe, get_spotify
from rj.voice import RJVoice
from rj import hosts
from rj.writer import RJWriter

load_dotenv()  # before reading the settings below

LEAD_SECONDS = 35  # start writing + rendering this long before the song ends
TALK_OVER = float(os.environ.get("RJ_TALK_OVER_SECONDS", "6"))  # RJ starts this long before song A ends
OVERLAP = float(os.environ.get("RJ_OVERLAP_SECONDS", "2.5"))  # song B starts this long before the RJ finishes
DUCK = float(os.environ.get("RJ_DUCK", "0.8"))  # Spotify volume while the RJ talks over music (1.0 = off)
# ...over a part with no singing (an intro, an outro, an instrumental gap): only a light dip (user: the usual dip
# there was too much).
INSTRUMENTAL_DUCK = 0.9
SWELL_FROM = float(os.environ.get("RJ_SWELL_FROM", "0.3"))  # song B starts at this fraction of normal volume...
SWELL_SECONDS = float(os.environ.get("RJ_SWELL_SECONDS", "3.5"))  # ...and rises to full over this long
PAUSE_GUARD = 0.6  # pause this long before our estimate of song A's end, so Spotify doesn't advance first
POLL_SLOW = 2.0
POLL_FAST = 0.25


class Volume:
    """Fades Spotify's volume, as fractions of the listener's normal volume."""

    def __init__(self, sp, normal: int | None):
        self.sp, self.normal = sp, normal
        self.enabled = normal is not None
        self.level = 1.0

    def set(self, fraction: float) -> None:
        if not self.enabled:
            return
        try:
            self.sp.volume(round(self.normal * fraction))
            self.level = fraction
        except spotipy.SpotifyException:
            self.enabled = False  # some devices (e.g. phones) don't allow remote volume control
            print("   (this device doesn't allow volume control; fades off)")

    def fade(self, to: float, seconds: float, steps: int) -> None:
        start = self.level
        for i in range(1, steps + 1):
            if not self.enabled:
                return
            self.set(start + (to - start) * i / steps)
            time.sleep(seconds / steps)

    def restore(self) -> None:
        if self.enabled and self.level != 1.0:
            self.set(1.0)


def prepare(sp, writer: RJWriter, voice: RJVoice, track: dict):
    upcoming = next_in_queue(sp)
    if not upcoming:
        return None
    started = time.monotonic()
    line = writer.write_link(track, upcoming)
    wrote = time.monotonic() - started
    audio, sr = voice.synth(line)
    print(f"   (link for '{upcoming['name']}' ready: text {wrote:.1f}s + voice {time.monotonic() - started - wrote:.1f}s)")
    return {"next_id": upcoming["id"], "line": line, "audio": audio, "sr": sr}


def skip_pressed() -> bool:
    """True if S was pressed in the console since the last check (Windows; elsewhere never)."""
    try:
        import msvcrt
    except ImportError:
        return False
    pressed = False
    while msvcrt.kbhit():
        pressed = msvcrt.getwch().lower() == "s" or pressed
    return pressed


def on_air(sp, voice: RJVoice, prepared: dict, playback: dict, already_changed: bool = False,
           overlap: float | None = None, pause_song_a: bool = True, duck: float | None = None) -> None:
    """Talk over the end of the current song and bring in the next one under the last few words.

    already_changed: Spotify has already moved to the next song (Crossfade/Automix), so
    pause it, talk, and restart it from the top.
    """
    track_id = playback["item"]["id"]
    song_end = time.monotonic() + (playback["item"]["duration_ms"] - playback["progress_ms"]) / 1000
    volume = Volume(sp, playback["device"].get("volume_percent"))

    try:
        paused = changed = already_changed
        if already_changed:
            sp.pause_playback()

        print(f"\n🎙️  RJ: {prepared['line']}\n")
        voice_end = time.monotonic() + voice.start(prepared["audio"], prepared["sr"])
        duck = DUCK if duck is None else duck  # [duck]: a lighter dip over a part with no singing
        if not already_changed and duck < 1.0:
            volume.fade(duck, seconds=0.8, steps=4)  # music dips as the RJ comes in

        # While the RJ talks: pause song A at its end if the RJ is still going; watch for an early switch.
        next_poll = time.monotonic() + 1
        overlap = OVERLAP if overlap is None else overlap
        while voice_end - time.monotonic() > overlap:
            now = time.monotonic()
            if skip_pressed():  # the listener doesn't want this one: stop talking, on to the next song
                import sounddevice as sd  # only here: a server has no sound card
                sd.stop()
                print("   (skipped)")
                voice_end = now
                if not paused:
                    sp.pause_playback()
                    paused = True
                break
            if not pause_song_a:
                pass  # let song A finish and song B start by itself (e.g. timed to hit the post)
            elif not paused and now >= song_end - PAUSE_GUARD:
                sp.pause_playback()
                paused = True
            elif not paused and now >= next_poll:
                pb = sp.current_playback()
                next_poll = now + 1
                if pb and pb.get("item") and pb["item"]["id"] != track_id:
                    sp.pause_playback()  # Spotify moved on early; hold the next song until the RJ is nearly done
                    paused = changed = True
            time.sleep(0.05)

        if paused:
            # Bring in song B quietly under the RJ's last words, then swell it up to full volume.
            volume.set(SWELL_FROM)
            if not changed:
                pb = sp.current_playback()
                changed = bool(pb and pb.get("item") and pb["item"]["id"] != track_id)
            if changed:
                sp.seek_track(0)
                sp.start_playback()
            else:
                sp.next_track()
                time.sleep(0.4)
                pb = sp.current_playback()
                if pb and not pb["is_playing"]:
                    sp.start_playback()
            volume.fade(1.0, seconds=SWELL_SECONDS, steps=8)
        else:
            # The RJ finished before song A ended; Spotify moves on by itself. Bring the music back up.
            time.sleep(max(voice_end - time.monotonic(), 0))
            volume.fade(1.0, seconds=0.8, steps=4)
    finally:
        volume.restore()  # never leave the listener's volume low, even on errors or Ctrl+C


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    sp = get_spotify()
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    writer = RJWriter(host)
    print("Loading voice...")
    voice = RJVoice(host.voice, host.voice_speed, host.voice_pitch)
    print(f"Voice: {voice.voice_spec} (speed {voice.speed}, pitch {voice.pitch})")
    print(f"Talk-over {TALK_OVER}s, duck to {DUCK:.0%}, next song {OVERLAP}s before the RJ ends "
          f"swelling from {SWELL_FROM:.0%} over {SWELL_SECONDS}s")
    print("On air! (Ctrl+C to stop)\n")

    current_id = None
    prepared = None
    try:
        while True:
            playback = sp.current_playback()
            track = playback.get("item") if playback else None
            if not track or track.get("type") != "track" or not playback["is_playing"]:
                time.sleep(POLL_SLOW)
                continue

            if track["id"] != current_id:
                if prepared and prepared["next_id"] == track["id"]:
                    on_air(sp, voice, prepared, playback, already_changed=True)
                print(f"♪ Now playing: {describe(track)}")
                current_id, prepared = track["id"], None
                continue

            remaining = (track["duration_ms"] - playback["progress_ms"]) / 1000
            if remaining <= LEAD_SECONDS and prepared is None:
                prepared = prepare(sp, writer, voice, track) or {}
                continue  # re-read progress; preparing took a few seconds

            if prepared and remaining <= TALK_OVER:
                # Spotify can move its queue forward a few seconds before the song actually
                # changes, so the prepared song may already be "currently playing" in the queue
                # view while the old song is still audible. Accept it anywhere near the front.
                q = sp.queue()
                near_front = [t["id"] for t in [q.get("currently_playing") or {}] + q.get("queue", [])[:2] if t]
                if prepared["next_id"] in near_front:
                    on_air(sp, voice, prepared, playback)
                else:
                    names = ", ".join(t["name"] for t in q.get("queue", [])[:2])
                    print(f"   (queue changed since the link was written; skipping this one. Queue now: {names})")
                prepared = {}  # done for this song
                continue

            time.sleep(POLL_FAST if remaining <= TALK_OVER + 4 else POLL_SLOW)
    except KeyboardInterrupt:
        print("\nOff air. 👋")


if __name__ == "__main__":
    main()
