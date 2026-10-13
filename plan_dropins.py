"""Dry run of mid-song "drop-ins": for each song in a playlist, find the moment near the end
where the RJ would talk over the music, and what he'd say. No playback; check the picks by
jumping to the printed timestamps in Spotify.

Usage:
    python plan_dropins.py                       # the 'Midnight Amp - drop-in tests' playlist
    python plan_dropins.py <playlist name or URL>
    python plan_dropins.py --no-voice            # skip voicing (faster)
    python plan_dropins.py --from 11             # start at song 11 of the playlist
"""

import os
import sys
import time

import soundfile as sf
from dotenv import load_dotenv

from make_test_playlist import PLAYLIST_NAME
from rj import lyrics
from rj.spotify_client import get_spotify
from rj.writer import RJWriter

END_MARGIN_S = 12  # the RJ must have finished this long before the song ends


def playlist_tracks(sp, name_or_url: str) -> list[dict]:
    if "spotify.com" in name_or_url or name_or_url.startswith("spotify:"):
        playlist_id = name_or_url
    else:
        found = next((p for p in sp.current_user_playlists(limit=50)["items"] if p and p["name"] == name_or_url), None)
        if not found:
            sys.exit(f"Playlist not found: {name_or_url}")
        playlist_id = found["id"]
    items = sp.playlist_items(playlist_id, additional_types=["track"])["items"]
    # Newer API responses call each entry's song "item"; older ones "track".
    songs = [it.get("item") or it.get("track") for it in items]
    return [t for t in songs if t and t.get("type") == "track"]


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    load_dotenv()
    start_at = int(sys.argv[sys.argv.index("--from") + 1]) if "--from" in sys.argv else 1
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] != "--from"]
    with_voice = "--no-voice" not in sys.argv
    sp = get_spotify()
    tracks = playlist_tracks(sp, args[0] if args else PLAYLIST_NAME)
    writer = RJWriter()
    voice = None
    if with_voice:
        from rj.voice import RJVoice
        voice = RJVoice()
        os.makedirs("samples/dropins", exist_ok=True)

    summary = []
    for i, track in enumerate(tracks):
        if i + 1 < start_at:
            continue
        upcoming = tracks[i + 1] if i + 1 < len(tracks) else None
        duration = track["duration_ms"] / 1000
        title = f"{track['name']} — {track['artists'][0]['name']} ({lyrics.mmss(duration)[:-2]})"
        print(f"\n{i + 1:2d}. {title}")

        lines = lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"], duration)
        if not lines:
            print("    no timed lyrics for this version → no drop-in (switchover link as usual)")
            summary.append((title, "no lyrics"))
            continue

        t0 = time.monotonic()
        try:
            plan = writer.plan_drop_in(track, upcoming, lyrics.ending_excerpt(lines, duration))
        except Exception as e:  # e.g. a network timeout: note it and move on to the next song
            print(f"    ⚠ planning failed: {type(e).__name__}: {e}")
            summary.append((title, "error"))
            continue
        took = time.monotonic() - t0
        if not plan["drop_in"]:
            print(f"    skip ({took:.1f}s): {plan['reason']}")
            summary.append((title, "skip"))
            continue

        start, window = plan["start_seconds"], plan["window_seconds"]
        print(f"    drop in at {lyrics.mmss(start)} over a {window:.0f}s moment ({took:.1f}s to plan)")
        print(f"    moment: {plan['moment']}")
        print(f"    why:    {plan['reason']}")
        print(f"    🎙️  {plan['line']}")

        verdict = "ok"
        if voice:
            audio, sr = voice.synth(plan["line"])
            speech = len(audio) / sr
            path = f"samples/dropins/{i + 1:02d}.wav"
            sf.write(path, audio, sr)
            ends = start + speech
            problems = []
            if speech > window + 1.5:
                problems.append(f"speech {speech:.1f}s is longer than the {window:.0f}s moment")
            if ends > duration - END_MARGIN_S:
                problems.append(f"ends at {lyrics.mmss(ends)}, too close to the song's end")
            verdict = "; ".join(problems) or "ok"
            print(f"    voiced: {speech:.1f}s, ends at {lyrics.mmss(ends)} → {verdict}   ({path})")
        summary.append((title, f"drop-in at {lyrics.mmss(start)} ({verdict})"))

    print("\nSummary")
    for title, result in summary:
        print(f"  {title:60s} {result}")


if __name__ == "__main__":
    main()
