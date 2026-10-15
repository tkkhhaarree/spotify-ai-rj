"""Phase 2: watch Spotify and print an RJ link at every song change.

About LEAD_SECONDS before a song ends, we look up the next song in the queue and
ask Claude for a link, so it's ready the moment the song changes.

Usage:
    python phase2.py            # watch playback (Ctrl+C to stop)
    python phase2.py --now      # write one link for the current -> next song and exit
"""

import sys
import time

from dotenv import load_dotenv

from rj.spotify_client import describe, get_spotify
from rj import hosts
from rj.writer import RJWriter

POLL_SECONDS = 2
LEAD_SECONDS = 30


def next_in_queue(sp) -> dict | None:
    queue = sp.queue().get("queue", [])
    return queue[0] if queue and queue[0].get("type") == "track" else None


def watch(sp, writer: RJWriter) -> None:
    current = None    # track we're currently in
    prepared = None   # (upcoming track id, link) written ahead of time
    print("Watching Spotify... (Ctrl+C to stop)\n")

    while True:
        playback = sp.current_playback()
        track = playback.get("item") if playback else None
        if not track or track.get("type") != "track":
            time.sleep(POLL_SECONDS)
            continue

        if current is None:
            current = track
            print(f"♪ Now playing: {describe(track)}")

        elif track["id"] != current["id"]:
            # Song changed: use the prepared link if we guessed right, otherwise write one now.
            if prepared and prepared[0] == track["id"]:
                link = prepared[1]
            else:
                link = writer.write_link(current, track)
            print(f"\n🎙️  RJ: {link}\n")
            print(f"♪ Now playing: {describe(track)}")
            current, prepared = track, None

        remaining = (track["duration_ms"] - playback["progress_ms"]) / 1000
        if remaining <= LEAD_SECONDS and prepared is None:
            upcoming = next_in_queue(sp)
            if upcoming:
                started = time.monotonic()
                prepared = (upcoming["id"], writer.write_link(track, upcoming))
                print(f"   (link for '{upcoming['name']}' ready in {time.monotonic() - started:.1f}s)")
            else:
                prepared = ("", "")  # nothing queued; don't keep asking

        time.sleep(POLL_SECONDS)


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)  # print each line immediately, even in Git Bash
    load_dotenv()
    sp = get_spotify()
    writer = RJWriter(hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None))

    if "--now" in sys.argv:
        playback = sp.current_playback()
        track = playback.get("item") if playback else None
        upcoming = next_in_queue(sp)
        if not track or not upcoming:
            sys.exit("Need a song playing and at least one song in the queue.")
        print(f"{describe(track)}  →  {describe(upcoming)}\n")
        print(f"🎙️  RJ: {writer.write_link(track, upcoming)}")
        return

    try:
        watch(sp, writer)
    except KeyboardInterrupt:
        print("\nOff air. 👋")


if __name__ == "__main__":
    main()
