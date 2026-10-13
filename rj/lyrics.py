"""Timed (synced) lyrics from LRCLIB (https://lrclib.net), a free, open lyrics database.

We only use the timings to find good moments for the RJ to talk over a song's ending;
the RJ is told not to recite lyrics.
"""

import re

import requests

API = "https://lrclib.net/api"
HEADERS = {"User-Agent": "SpotifyAIRJ/0.1 (personal project)"}
MAX_DURATION_DIFF = 3.0  # seconds; different edits of a song have different timings

_LINE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\](.*)")


def fetch(title: str, artist: str, album: str, duration_s: float) -> list[tuple[float, str]] | None:
    """Timed lyric lines [(seconds, text), ...] for this exact version of the song, or None."""
    try:
        r = requests.get(f"{API}/get", headers=HEADERS, timeout=10, params={
            "track_name": title, "artist_name": artist, "album_name": album, "duration": round(duration_s),
        })
        if r.ok and r.json().get("syncedLyrics"):
            return _parse(r.json()["syncedLyrics"])
        # Exact lookup failed: search, and accept a synced result whose length matches ours.
        r = requests.get(f"{API}/search", headers=HEADERS, timeout=10,
                         params={"track_name": title, "artist_name": artist})
        candidates = [
            c for c in (r.json() if r.ok else [])
            if c.get("syncedLyrics") and abs((c.get("duration") or 0) - duration_s) <= MAX_DURATION_DIFF
        ]
        if not candidates:
            return None
        best = min(candidates, key=lambda c: abs(c["duration"] - duration_s))
        return _parse(best["syncedLyrics"])
    except (requests.RequestException, ValueError):
        return None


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
