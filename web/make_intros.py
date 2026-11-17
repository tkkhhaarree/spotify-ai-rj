"""Write and voice the show-opening intros ahead, for every host and song.

    python -m web.make_intros [host ...]          write lines (for review) into demo/intros/<host>.json, for the
                                                  songs that don't have one yet (approved lines are kept)
    python -m web.make_intros --voice [host ...]  voice the reviewed lines not voiced yet: demo/intros/<host>/<song id>.mp3

Any song can come first (the playlist shuffles), so there's one per host and song. The RJ opens the show before
the first song, then talks over its intro so his last word lands as the vocals start ("hitting the post"). The
lines are written by the real RJ (write_link, with no song before) and voiced with the server's own voice;
web/server.py hands one out when a show starts. The rest of that first song is the director's, like any other.
"""

import json
import os
import re
import sys
from datetime import datetime

import soundfile as sf

import phase4
from rj import hosts, lyrics
from rj.writer import RJWriter, post_total
from web import server

TRIES = 5
LENGTH = "standard"
ANGLE = ("the very start of the show, before the first song: say hello, welcome the listener in, and introduce "
         "this song. Keep it free of any time of day: no night, evening, morning or day names")
# Made ahead, the line can't know when it airs: a morning visitor mustn't hear "tonight".
TIME_WORDS = re.compile(r"\b(night|tonight|morning|afternoon|evening|today|tomorrow|weekend|monday|tuesday|"
                        r"wednesday|thursday|friday|saturday|sunday|after midnight|o'clock)\b", re.I)
# Instructions the model sometimes reads out ("don't mention the station name, I'm told").
LEAKS = ("mention", "i'm told", "any hour", "whatever time")
AFTERNOON = datetime(2026, 11, 18, 15, 0)  # a weekday afternoon: the line isn't asked to mention the time


def _names(song_id: str) -> list[str]:
    """Artists of the other songs: an intro can't know which of them comes next. (Not titles: "As It Was" and
    "Circles" turn up in ordinary sentences.)"""
    own = {a["name"].lower() for a in server.SONGS[song_id]["artists"]}
    return sorted({a["name"].lower() for t in server.SONGS.values() if t["id"] != song_id
                   for a in t["artists"] if a["name"].lower() not in own})


def _ok(line: str, host_key: str, names: list[str]) -> bool:
    """No other artist, no time of day (the station's own taglines aside: Lowrider's is "low and slow, all night
    long"), no instructions read out and no stray JSON from the model."""
    low = line.lower()
    if any(n in low for n in names) or any(w in low for w in LEAKS) or any(c in line for c in "{}`"):
        return False
    for tagline in hosts.get(host_key).station.taglines:
        line = re.sub(re.escape(tagline.strip(" .!")), "", line, flags=re.I)
    return not TIME_WORDS.search(line)


def _fresh_writer(host_key: str) -> RJWriter:
    writer = RJWriter(hosts.get(host_key))
    writer.now = lambda: AFTERNOON
    writer.lines_said = 1  # not the time-check line: a time made ahead would be wrong when it airs
    return writer


def vocal_start(track: dict) -> float | None:
    """Where the song's vocals start (capped like a talk break), or None if they start straight away."""
    lines, _ = lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"],
                            track["duration_ms"] / 1000, track["id"])
    intro = lyrics.first_vocal(lines, track["name"], track["artists"][0]["name"])
    return min(intro, phase4.MAX_INTRO_S) if intro is not None and intro >= 1.5 else None


def write(host_key: str) -> list[dict]:
    path = os.path.join(server.INTROS_DIR, host_key + ".json")
    kept = {i["song_id"]: i for i in json.load(open(path, encoding="utf-8")) if i["line"]} if os.path.exists(path) else {}
    writer = _fresh_writer(host_key)  # one writer per host: it sees its own recent lines, so they don't repeat
    writer.history += [i["line"] for i in kept.values()]
    out = []
    for song_id, track in server.SONGS.items():
        if song_id in kept:
            out.append(kept[song_id])
            continue
        intro = vocal_start(track)
        names = _names(song_id)
        line = None
        for _ in range(TRIES):
            line = writer.write_link(None, track, intro_s=intro, length=LENGTH, angle=ANGLE)
            if _ok(line, host_key, names):
                break
            writer.history.remove(line)
            print(f"  retry {track['name']}: {line}", flush=True)
            line = None  # none passed: left out (that show opens with the song, and the RJ comes in later)
        total = post_total(LENGTH, intro) if intro is not None else None
        out.append({"song_id": song_id, "song": f"{track['artists'][0]['name']} - {track['name']}",
                    "vocals_at_s": intro, "target_s": total, "line": line})
        print(f"{track['name']} (vocals at {intro}s, aim {total}s): {line}\n", flush=True)
    return out


def voice(host_key: str) -> None:
    folder = os.path.join(server.INTROS_DIR, host_key)
    os.makedirs(folder, exist_ok=True)
    station = hosts.get(host_key).station.name.lower()
    for intro in json.load(open(os.path.join(server.INTROS_DIR, host_key + ".json"), encoding="utf-8")):
        if not intro["line"] or os.path.exists(os.path.join(folder, intro["song_id"] + ".mp3")):
            continue
        audio, sr = server.voice_for(host_key).synth(intro["line"])
        sf.write(os.path.join(folder, intro["song_id"] + ".mp3"), audio, sr, format="MP3")
        meta = {"line": intro["line"], "seconds": len(audio) / sr, "vocals_at_s": intro["vocals_at_s"],
                "station_id": station in intro["line"].lower()}
        with open(os.path.join(folder, intro["song_id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        print(f"{host_key:7} {intro['song']:34} {meta['seconds']:5.1f}s (vocals at {intro['vocals_at_s']})", flush=True)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    os.makedirs(server.INTROS_DIR, exist_ok=True)
    for host_key in args or ["rock", "pop", "hiphop"]:
        if "--voice" in sys.argv:
            voice(host_key)
            continue
        print(f"== {host_key}", flush=True)
        lines = write(host_key)  # reads the approved lines first, so the file is opened for writing after
        with open(os.path.join(server.INTROS_DIR, host_key + ".json"), "w", encoding="utf-8") as f:
            json.dump(lines, f, indent=1, ensure_ascii=False)


if __name__ == "__main__":
    main()
