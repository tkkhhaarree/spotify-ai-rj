"""Spotify login and client setup (Authorization Code with PKCE, so no client secret)."""

import os

import spotipy
from dotenv import load_dotenv
from spotipy.oauth2 import SpotifyPKCE

SCOPES = [
    "user-read-playback-state",
    "user-modify-playback-state",
    "user-read-currently-playing",
    "user-read-private",  # lets us confirm the account is Premium
    "playlist-read-private",
    "playlist-modify-private",  # for creating test playlists
]


def get_spotify() -> spotipy.Spotify:
    load_dotenv()
    auth = SpotifyPKCE(
        client_id=os.environ["SPOTIFY_CLIENT_ID"],
        redirect_uri=os.environ["SPOTIFY_REDIRECT_URI"],
        scope=" ".join(SCOPES),
        cache_handler=spotipy.CacheFileHandler(cache_path=".cache-spotify"),
        open_browser=True,
    )
    return spotipy.Spotify(auth_manager=auth)


def describe(track: dict | None) -> str:
    if not track:
        return "(nothing)"
    artists = ", ".join(a["name"] for a in track["artists"])
    return f"{track['name']} — {artists}"
