"""Timed (synced) lyrics from LRCLIB (https://lrclib.net), a free, open lyrics database.

We only use the timings to find good moments for the RJ to talk over a song's ending;
the RJ is told not to recite lyrics.

LRCLIB can be slow (10-20 s) or briefly unreachable, so lookups wait longer, retry, and are
cached on disk per Spotify track: a song's lyrics are fetched once, ever.
"""

import json
import os
import re
import time

import requests

API = "https://lrclib.net/api"
HEADERS = {"User-Agent": "SpotifyAIRJ/0.1 (personal project)"}
TIMEOUT_S = 25
ATTEMPTS = 3
MAX_DURATION_DIFF = 3.0  # seconds; different edits of a song have different timings
CACHE_DIR = os.path.join("cache", "lyrics")

FOUND, NOT_FOUND, NETWORK_ERROR = "found", "no timed lyrics for this version", "couldn't reach the lyrics service"

_LINE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)")


def fetch(title: str, artist: str, album: str, duration_s: float, track_id: str | None = None):
    """Timed lyric lines for this exact version of the song.

    Returns (lines, status): lines is [(seconds, text), ...] or None, and status is
    FOUND, NOT_FOUND or NETWORK_ERROR. Found and not-found results are cached by track_id.
    """
    cached = _read_cache(track_id)
    if cached is not None:
        return (cached or None), (FOUND if cached else NOT_FOUND)
    try:
        lrc = _lookup(title, artist, album, duration_s)
    except requests.RequestException:
        return None, NETWORK_ERROR  # not cached: try again next time
    lines = _parse(lrc) if lrc else []
    _write_cache(track_id, lines)
    return (lines or None), (FOUND if lines else NOT_FOUND)


def peek(track_id: str | None) -> list[tuple[float, str]] | None:
    """Cached lyrics only, no network: the lines, [] if known to have none, None if not looked up yet."""
    return _read_cache(track_id)


def _lookup(title: str, artist: str, album: str, duration_s: float) -> str | None:
    """The synced LRC text, None if LRCLIB has none for this version; raises on network failure."""
    r = _get("get", {"track_name": title, "artist_name": artist, "album_name": album, "duration": round(duration_s)})
    if r.ok and r.json().get("syncedLyrics"):
        return r.json()["syncedLyrics"]
    # Exact lookup failed: search, and accept a synced result whose length matches ours.
    r = _get("search", {"track_name": title, "artist_name": artist})
    candidates = [
        c for c in (r.json() if r.ok else [])
        if c.get("syncedLyrics") and abs((c.get("duration") or 0) - duration_s) <= MAX_DURATION_DIFF
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda c: abs(c["duration"] - duration_s))["syncedLyrics"]


def _get(endpoint: str, params: dict) -> requests.Response:
    for attempt in range(1, ATTEMPTS + 1):
        try:
            return requests.get(f"{API}/{endpoint}", headers=HEADERS, timeout=TIMEOUT_S, params=params)
        except requests.RequestException:
            if attempt == ATTEMPTS:
                raise
            time.sleep(2 * attempt)


def _read_cache(track_id: str | None) -> list[tuple[float, str]] | None:
    if not track_id:
        return None
    try:
        with open(os.path.join(CACHE_DIR, f"{track_id}.json"), encoding="utf-8") as f:
            return [tuple(x) for x in json.load(f)]
    except (OSError, ValueError):
        return None


def _write_cache(track_id: str | None, lines: list[tuple[float, str]]) -> None:
    if not track_id:
        return
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, f"{track_id}.json"), "w", encoding="utf-8") as f:
        json.dump(lines, f)


def _parse(lrc: str) -> list[tuple[float, str]]:
    lines = []
    for raw in lrc.splitlines():
        m = _LINE.match(raw.strip())
        if m:
            lines.append((int(m[1]) * 60 + float(m[2]), m[3].strip()))
    return lines


def mmss(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def ending_excerpt(lines: list[tuple[float, str]], duration_s: float, last_s: float = 100) -> str:
    """The last `last_s` seconds of timed lyrics, with stretches without vocals marked,
    formatted for Claude to read."""
    start = duration_s - last_s
    out = []
    prev_t = None
    for t, text in lines:
        if t < start:
            prev_t = t
            continue
        if prev_t is not None and t - prev_t >= 8:
            out.append(f"   ({t - prev_t:.0f}s with no vocals)")
        out.append(f"[{mmss(t)}] {text or '(vocals end / instrumental)'}")
        prev_t = t
    if prev_t is not None and duration_s - prev_t >= 8:
        out.append(f"   ({duration_s - prev_t:.0f}s with no vocals until the song ends)")
    out.append(f"[{mmss(duration_s)}] (song ends)")
    return "\n".join(out)


_CREDIT = re.compile(r"lyrics|written by|composed|produced|lrc|^\W", re.IGNORECASE)


def _is_credit(text: str, title: str | None, artist: str | None) -> bool:
    """Lines some lyric files put first that aren't sung: "☆Nirvana - Smells Like Teen Spirit",
    "Lyrics by ...", "♪" and the like."""
    low = text.lower()
    if _CREDIT.search(text):
        return True
    return bool(title and artist and title.lower().split(" - ")[0] in low and artist.lower() in low)


def first_vocal(lines: list[tuple[float, str]] | None, title: str | None = None,
                artist: str | None = None) -> float | None:
    """When the singing starts: the first line with words that isn't a credit (the "post")."""
    for t, text in lines or []:
        if text.strip() and not _is_credit(text.strip(), title, artist):
            return t
    return None
