"""Timed (synced) lyrics from LRCLIB (https://lrclib.net), a free, open lyrics database.

We only use the timings to find good moments for the RJ to talk over a song's ending;
the RJ is told not to recite lyrics.

LRCLIB can be slow (10-20 s) or briefly unreachable, so lookups wait longer, retry, and are
cached on disk per Spotify track: a song's lyrics are fetched once, ever.

Each track also gets a kind (`<id>.kind` next to its lyrics): "synced", "plain" (vocals, no timings),
"instrumental" (LRCLIB marks it so) or "none" (not found). Trance and electronic music is often marked
instrumental or missing; for a missing one, `instrumental()` guesses from the songs around it.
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
    FOUND, NOT_FOUND or NETWORK_ERROR. Found and not-found results are cached by track_id, with the
    track's kind (see kind()).
    """
    cached = _read_cache(track_id)
    # An entry cached as "none" before kinds existed is looked up once more, to learn whether it's instrumental.
    if cached is not None and (cached or kind(track_id) is not None):
        return (cached or None), (FOUND if cached else NOT_FOUND)
    try:
        lrc, what = _lookup(title, artist, album, duration_s)
    except requests.RequestException:
        if cached is not None:
            return None, NOT_FOUND
        return None, NETWORK_ERROR  # not cached: try again next time
    lines = _parse(lrc) if lrc else []
    _write_cache(track_id, lines)
    _write_kind(track_id, "synced" if lines else what)
    return (lines or None), (FOUND if lines else NOT_FOUND)


def kind(track_id: str | None) -> str | None:
    """From the cache, no network: "synced", "plain", "instrumental", "none", or None if not looked up yet."""
    if not track_id:
        return None
    try:
        with open(os.path.join(CACHE_DIR, f"{track_id}.kind"), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        lines = _read_cache(track_id)
        return "synced" if lines else None  # lines cached before kinds existed


NEIGHBOURS = 3  # songs before and after to look at when guessing a track LRCLIB doesn't know


def instrumental(track_id: str | None, before: list[str], after: list[str]) -> str | None:
    """Why this track counts as instrumental (no vocals to avoid), or None if it doesn't or we can't tell.
    LRCLIB marks it instrumental; or LRCLIB doesn't know it and at least 3 of the songs around it
    (NEIGHBOURS before, NEIGHBOURS after) have a known kind, two thirds or more of them instrumental.
    Cache only: the songs around it need to have been looked up already."""
    k = kind(track_id)
    if k == "instrumental":
        return "marked instrumental"
    if k in ("synced", "plain"):
        return None
    near = [kind(t) for t in list(before)[-NEIGHBOURS:] + list(after)[:NEIGHBOURS]]
    known = [x for x in near if x in ("synced", "plain", "instrumental")]
    count = known.count("instrumental")
    if len(known) >= 3 and count * 3 >= len(known) * 2:
        return f"probably instrumental: {count} of the {len(known)} known songs around it are"
    return None


def peek(track_id: str | None) -> list[tuple[float, str]] | None:
    """Cached lyrics only, no network: the lines, [] if known to have none, None if not looked up yet."""
    return _read_cache(track_id)


def _kind_of(entry: dict) -> str:
    if entry.get("instrumental"):
        return "instrumental"
    if entry.get("syncedLyrics"):
        return "synced"
    return "plain" if entry.get("plainLyrics") else "none"


def _lookup(title: str, artist: str, album: str, duration_s: float) -> tuple[str | None, str]:
    """(the synced LRC text or None, the track's kind: "synced", "plain", "instrumental" or "none") for this
    version; raises on network failure."""
    r = _get("get", {"track_name": title, "artist_name": artist, "album_name": album, "duration": round(duration_s)})
    exact = r.json() if r.ok else None
    if isinstance(exact, dict) and exact.get("syncedLyrics"):
        return exact["syncedLyrics"], "synced"
    if isinstance(exact, dict) and _kind_of(exact) in ("instrumental", "plain"):
        return None, _kind_of(exact)
    # Exact lookup failed: search, and accept a result whose length matches ours.
    r = _get("search", {"track_name": title, "artist_name": artist})
    candidates = [c for c in (r.json() if r.ok else [])
                  if abs((c.get("duration") or 0) - duration_s) <= MAX_DURATION_DIFF]
    synced = [c for c in candidates if c.get("syncedLyrics") and not c.get("instrumental")]
    if synced:
        return min(synced, key=lambda c: abs(c["duration"] - duration_s))["syncedLyrics"], "synced"
    kinds = {_kind_of(c) for c in candidates}
    return None, next((k for k in ("instrumental", "plain") if k in kinds), "none")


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


def _write_kind(track_id: str | None, what: str) -> None:
    if not track_id:
        return
    os.makedirs(CACHE_DIR, exist_ok=True)
    with open(os.path.join(CACHE_DIR, f"{track_id}.kind"), "w", encoding="utf-8") as f:
        f.write(what)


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
    return excerpt_from(lines, duration_s, duration_s - last_s)


def excerpt_from(lines: list[tuple[float, str]], duration_s: float, start: float) -> str:
    """Timed lyrics from [start] seconds to the end of the song, with stretches without vocals marked,
    formatted for Claude to read."""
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


SUNG_LINE_S = 4.0  # how long a sung line lasts, when the file doesn't mark where the singing stops
MAX_LINE_S = 8.0  # ...and at most (a held last note), when it does
GAP_S = 8.0  # a stretch without vocals this long is worth showing in the song's shape


def _sung(lines, title, artist) -> list[int]:
    return [i for i, (_, text) in enumerate(lines or []) if text.strip() and not _is_credit(text.strip(), title, artist)]


def _line_end(lines, i: int) -> float:
    """When sung line [i] ends: the next timestamp if it comes soon (often an empty "vocals end" line), else
    SUNG_LINE_S after it starts."""
    t = lines[i][0]
    if i + 1 < len(lines):
        return min(lines[i + 1][0], t + MAX_LINE_S)
    return t + SUNG_LINE_S


def vocals_end(lines: list[tuple[float, str]] | None, title: str | None = None,
               artist: str | None = None) -> float | None:
    """When the singing ends: the end of the last sung line."""
    sung = _sung(lines, title, artist)
    return _line_end(lines, sung[-1]) if sung else None


def singing_between(lines: list[tuple[float, str]] | None, start: float, end: float, title: str | None = None,
                    artist: str | None = None) -> bool:
    """Is anyone singing between [start] and [end] seconds? (So the music under the RJ can dip only lightly
    when it's instrumental.) No timed lyrics: assume yes (the usual dip)."""
    if not lines:
        return True
    return any(lines[i][0] < end and _line_end(lines, i) > start for i in _sung(lines, title, artist))


def shape(lines: list[tuple[float, str]], duration_s: float, title: str | None = None,
          artist: str | None = None) -> str:
    """The song's shape from its timed lyrics, for Claude: where the vocals start, the stretches without
    vocals, and the instrumental outro. E.g. "vocals start at 0:22; no vocals 1:51-2:05 (14s); the singing
    ends at 3:52, then 17s of music to the end"."""
    sung = _sung(lines, title, artist)
    if not sung:
        return "no sung lines"
    parts = [f"vocals start at {mmss(lines[sung[0]][0])[:-2]}"]
    gaps = []
    for a, b in zip(sung, sung[1:]):
        start, end = _line_end(lines, a), lines[b][0]
        if end - start >= GAP_S:
            gaps.append(f"{mmss(start)[:-2]}-{mmss(end)[:-2]} ({end - start:.0f}s)")
    if gaps:
        parts.append("no vocals " + ", ".join(gaps))
    end = vocals_end(lines, title, artist)
    parts.append(f"the singing ends at {mmss(end)[:-2]}, then {max(duration_s - end, 0):.0f}s of music to the end")
    return "; ".join(parts)


def first_vocal(lines: list[tuple[float, str]] | None, title: str | None = None,
                artist: str | None = None) -> float | None:
    """When the singing starts: the first line with words that isn't a credit (the "post")."""
    for t, text in lines or []:
        if text.strip() and not _is_credit(text.strip(), title, artist):
            return t
    return None
