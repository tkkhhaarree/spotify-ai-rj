"""Phase 1: log in to Spotify, show now playing + queue, and control playback.

Usage:
    python phase1.py            # show now playing and the next few songs
    python phase1.py pause|play|next|prev
"""

import sys

from rj.spotify_client import describe, get_spotify


def show_status(sp) -> None:
    playback = sp.current_playback()
    if not playback or not playback.get("item"):
        print("Nothing is playing. Start a song in the Spotify app on any device, then run this again.")
        return

    track = playback["item"]
    progress = playback["progress_ms"] // 1000
    duration = track["duration_ms"] // 1000
    state = "▶ Playing" if playback["is_playing"] else "⏸ Paused"
    print(f"Device : {playback['device']['name']} (volume {playback['device']['volume_percent']}%)")
    print(f"{state}: {describe(track)}")
    print(f"Album  : {track['album']['name']} ({track['album']['release_date'][:4]})")
    print(f"Time   : {progress // 60}:{progress % 60:02d} / {duration // 60}:{duration % 60:02d}")

    queue = sp.queue().get("queue", [])
    print("\nUp next:")
    for i, item in enumerate(queue[:5], 1):
        print(f"  {i}. {describe(item)}")
    if not queue:
        print("  (queue is empty)")


def main() -> None:
    sp = get_spotify()
    me = sp.current_user()
    print(f"Logged in as {me['display_name']} ({me.get('product', 'unknown')} plan)\n")

    command = sys.argv[1] if len(sys.argv) > 1 else "status"
    actions = {
        "pause": sp.pause_playback,
        "play": sp.start_playback,
        "next": sp.next_track,
        "prev": sp.previous_track,
    }
    if command in actions:
        actions[command]()
        print(f"Sent '{command}'.")
    elif command != "status":
        sys.exit(__doc__)
    else:
        show_status(sp)


if __name__ == "__main__":
    main()
