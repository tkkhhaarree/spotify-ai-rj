"""Create (or refresh) a private Spotify playlist of test songs for the RJ.

Usage:
    python make_test_playlist.py
"""

import sys

from rj.spotify_client import get_spotify

PLAYLIST_NAME = "Midnight Amp - drop-in tests"

# (title, artist). Endings with chants/hooks the RJ can talk over, plus two that he should leave alone.
SONGS = [
    ("Tubthumping", "Chumbawamba"),
    ("Rebel Yell", "Billy Idol"),
    ("The Look", "Roxette"),
    ("Sweet Child O' Mine", "Guns N' Roses"),  # long intros: good for talk breaks that hit the post
    ("Song 2", "Blur"),
    ("Blitzkrieg Bop", "Ramones"),
    ("We Will Rock You", "Queen"),
    ("Livin' On A Prayer", "Bon Jovi"),
    ("Should I Stay or Should I Go", "The Clash"),
    ("I Love Rock 'N Roll", "Joan Jett & the Blackhearts"),
    ("I Bet You Look Good on the Dancefloor", "Arctic Monkeys"),
    ("Don't Stop Believin'", "Journey"),
    ("Highway to Hell", "AC/DC"),
    ("Hate to Say I Told You So", "The Hives"),
    ("Smells Like Teen Spirit", "Nirvana"),
    ("I Wanna Be Sedated", "Ramones"),
    ("Basket Case", "Green Day"),
    ("Baba O'Riley", "The Who"),
    ("November Rain", "Guns N' Roses"),  # should skip: ends on guitar solo + orchestra
    ("Nothing Compares 2 U", "Sinéad O'Connor"),  # should skip: quiet, emotional
]


def find_track(sp, title: str, artist: str) -> dict | None:
    results = sp.search(q=f"track:{title} artist:{artist}", type="track", limit=10)["tracks"]["items"]
    # Prefer the original studio version: skip live/remix/karaoke/edit variants where possible.
    avoid = ("live", "remix", "karaoke", "acoustic", "demo", "instrumental", "cover")
    clean = [t for t in results if not any(w in t["name"].lower() for w in avoid)]
    return (clean or results or [None])[0]


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True)
    sp = get_spotify()

    tracks = []
    for title, artist in SONGS:
        track = find_track(sp, title, artist)
        if track is None:
            print(f"  ✗ not found: {title} — {artist}")
            continue
        mins, secs = divmod(track["duration_ms"] // 1000, 60)
        print(f"  ✓ {track['name']} — {track['artists'][0]['name']} ({mins}:{secs:02d})")
        tracks.append(track["uri"])

    existing = next((p for p in sp.current_user_playlists(limit=50)["items"] if p and p["name"] == PLAYLIST_NAME), None)
    if existing:
        sp.playlist_replace_items(existing["id"], tracks)
        playlist = existing
        print(f"\nUpdated playlist '{PLAYLIST_NAME}' ({len(tracks)} songs)")
    else:
        # POST /me/playlists (the older /users/{id}/playlists returns 403 for new apps).
        playlist = sp._post("me/playlists", payload={
            "name": PLAYLIST_NAME,
            "public": False,
            "description": "Test songs for the AI RJ: endings with chants and hooks to talk over.",
        })
        sp.playlist_add_items(playlist["id"], tracks)
        print(f"\nCreated playlist '{PLAYLIST_NAME}' ({len(tracks)} songs)")
    print(playlist["external_urls"]["spotify"])


if __name__ == "__main__":
    main()
