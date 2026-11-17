"""Check the demo's songs and write the playlist (demo/songs.json).

Drop the MP3s into demo/music/ (any file names), then run:
    .venv/Scripts/python web/import_songs.py

For each song in PLAYLIST it finds the file (by title words in the file name or its tags), checks the length against
LRCLIB's timed lyrics (a different version, such as a radio edit or a video cut, makes talk breaks miss the vocals),
warns about long silence at the start, and writes demo/songs.json with the right title, artist, album and year.
Files in demo/music/ that aren't in the playlist are listed, not deleted.
"""

import glob
import json
import os
import re
import sys

import numpy as np
import requests
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from rj import lyrics  # noqa: E402

MUSIC = "demo/music"
OUT = "demo/songs.json"
HEADERS = {"User-Agent": "SpotifyAIRJ/0.1 (personal project)"}

# title, artist, featuring, album, year, expected length (s), words that find the file
PLAYLIST = [
    ("Uptown Funk", "Mark Ronson", ["Bruno Mars"], "Uptown Special", "2014", 270, ["uptown", "funk"]),
    ("Shape of You", "Ed Sheeran", [], "÷ (Divide)", "2017", 234, ["shape", "you"]),
    ("Despacito", "Luis Fonsi", ["Daddy Yankee"], "Vida", "2017", 229, ["despacito"]),  # the 3:49 single
    ("Believer", "Imagine Dragons", [], "Evolve", "2017", 204, ["believer"]),
    ("Someone You Loved", "Lewis Capaldi", [], "Divinely Uninspired to a Hellish Extent", "2018", 182, ["someone", "loved"]),
    ("Circles", "Post Malone", [], "Hollywood's Bleeding", "2019", 215, ["circles"]),
    ("bad guy", "Billie Eilish", [], "When We All Fall Asleep, Where Do We Go?", "2019", 194, ["bad", "guy"]),
    ("Blinding Lights", "The Weeknd", [], "After Hours", "2019", 200, ["blinding", "lights"]),
    ("As It Was", "Harry Styles", [], "Harry's House", "2022", 167, ["as", "it", "was"]),
    ("Levitating", "Dua Lipa", [], "Future Nostalgia", "2020", 204, ["levitating"]),
    # Added Nov 17: songs with hooks, chants and grooves mid-song, so drop-ins aren't all near the end.
    ("Get Lucky", "Daft Punk", ["Pharrell Williams", "Nile Rodgers"], "Random Access Memories", "2013", 248, ["get", "lucky"]),  # radio edit
    ("Hey Ya!", "OutKast", [], "Speakerboxxx/The Love Below", "2003", 235, ["hey", "ya"]),
    ("Happy", "Pharrell Williams", [], "Despicable Me 2", "2013", 233, ["happy"]),
    ("Can't Stop the Feeling!", "Justin Timberlake", [], "Trolls", "2016", 236, ["stop", "feeling"]),
    ("Shut Up and Dance", "Walk the Moon", [], "Talking Is Hard", "2014", 199, ["shut", "dance"]),
]


def words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9']+", text.lower()))


def find_file(keys: list[str], files: list[str], expected: float) -> str | None:
    """The file whose name has all of [keys]; if several do (another version), the one closest to [expected] s."""
    hits = [f for f in files if set(keys) <= words(os.path.basename(f))]
    return min(hits, key=lambda f: abs(sf.info(f).duration - expected)) if hits else None


def lead_silence(path: str) -> float:
    """Seconds of near-silence at the start (a long one shifts every timing)."""
    audio, sr = sf.read(path, frames=sf.info(path).samplerate * 15, dtype="float32", always_2d=True)
    loud = np.nonzero(np.abs(audio).max(axis=1) > 0.01)[0]
    return loud[0] / sr if len(loud) else 15.0


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    files = sorted(glob.glob(os.path.join(MUSIC, "*.mp3")))
    used, songs, problems = set(), [], 0
    for title, artist, feat, album, year, expected, keys in PLAYLIST:
        path = find_file(keys, files, expected)
        if not path:
            print(f"MISSING  {artist} - {title} (about {expected // 60}:{expected % 60:02d})")
            problems += 1
            continue
        used.add(path)
        dur = sf.info(path).duration
        r = requests.get("https://lrclib.net/api/search", params={"track_name": title, "artist_name": artist},
                         headers=HEADERS, timeout=25).json()
        near = sorted([x for x in r if abs(x["duration"] - dur) <= 3 and x.get("syncedLyrics")],
                      key=lambda x: abs(x["duration"] - dur))
        silence = lead_silence(path)
        if near:
            vocals = lyrics.first_vocal(lyrics._parse(near[0]["syncedLyrics"]), title, artist)
            status = f"ok       vocals at {vocals:.0f}s"
        else:
            lengths = sorted({int(x["duration"]) for x in r if x.get("syncedLyrics")})
            status = f"WRONG VERSION? no timed lyrics for this length (LRCLIB has: {lengths[:6]})"
            problems += 1
        warn = f"  (starts with {silence:.1f}s of silence)" if silence > 1.0 else ""
        print(f"{status:60s} {int(dur) // 60}:{int(dur) % 60:02d}  {artist} - {title}{warn}")
        songs.append({"file": os.path.basename(path), "title": title, "artist": artist, "featuring": feat,
                      "album": album, "year": year})
    extra = [os.path.basename(f) for f in files if f not in used]
    if extra:
        print("\nNot in the playlist (left as they are):\n  " + "\n  ".join(extra))
    json.dump(songs, open(OUT, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    print(f"\nWrote {OUT}: {len(songs)} songs." + (f" {problems} to look at." if problems else " All good."))


if __name__ == "__main__":
    main()
