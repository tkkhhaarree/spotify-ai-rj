"""Spotify login and client setup (Authorization Code with PKCE, so no client secret)."""

import os
import time

import requests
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


class SpotifyLoginExpired(RuntimeError):
    def __init__(self):
        super().__init__("Spotify login expired. Run `.venv\\Scripts\\python phase1.py` to log in again.")


class _ShowSafePKCE(SpotifyPKCE):
    """spotipy's PKCE login, made safe for long-running shows.

    Out of the box, a token refresh has no network timeout (it can wait forever on a stalled
    connection), and if a refresh fails spotipy falls back to the interactive browser login,
    which silently waits for a redirect. Here: refreshes time out and retry, and once we're
    on air a dead login raises SpotifyLoginExpired instead of opening a browser.
    """

    allow_browser_login = True

    def get_authorization_code(self, response=None):
        if not self.allow_browser_login and response is None:
            raise SpotifyLoginExpired()
        return super().get_authorization_code(response)

    def refresh_access_token(self, refresh_token):
        for attempt in range(1, 5):
            try:
                return super().refresh_access_token(refresh_token)
            except requests.exceptions.RequestException as e:  # timeouts, dropped connections
                if attempt == 4:
                    raise
                print(f"   (Spotify token refresh failed: {type(e).__name__}; retrying)")
                time.sleep(2 * attempt)


def get_spotify() -> spotipy.Spotify:
    load_dotenv()
    auth = _ShowSafePKCE(
        client_id=os.environ["SPOTIFY_CLIENT_ID"],
        redirect_uri=os.environ["SPOTIFY_REDIRECT_URI"],
        scope=" ".join(SCOPES),
        cache_handler=spotipy.CacheFileHandler(cache_path=".cache-spotify"),
        open_browser=True,
        requests_timeout=15,
    )
    auth.get_access_token()  # log in now if needed (browser), while someone is watching...
    auth.allow_browser_login = False  # ...and never silently wait on a browser mid-show
    return spotipy.Spotify(
        auth_manager=auth,
        requests_timeout=10,
        # Don't auto-retry 429 "too many requests": spotipy would silently sleep for the whole
        # Retry-After period (can be minutes). Let it surface so we can see and handle it.
        status_forcelist=(500, 502, 503, 504),
    )


def describe(track: dict | None) -> str:
    if not track:
        return "(nothing)"
    artists = ", ".join(a["name"] for a in track["artists"])
    return f"{track['name']} — {artists}"
