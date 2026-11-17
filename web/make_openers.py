"""Make the first song's moments ahead, for every host and song: python -m web.make_openers [--force] [host ...]

A show's first song would otherwise start with nothing ready (the director and the voice take ~15 s). The
first song's plan is fixed: the RJ welcomes the listener over it, then it plays out into the next song (nothing
depends on which song follows, which a shuffle changes). The line is written and voiced by the real RJ, as in a
fresh show, and kept in demo/openers/<host>/<song id>.json plus .mp3; web/server.py hands it out when that song
opens a show. Lines that name another song in the playlist are made again.
"""

import json
import os
import re
import sys
from datetime import datetime

import soundfile as sf

import phase4
from rj import hosts
from rj.writer import RJWriter
from web import server

TRIES = 3  # lines per song before giving up on it (it then plays live)
# Made ahead, the line can't know when it airs: a morning visitor mustn't hear "tonight".
TIME_WORDS = re.compile(r"\b(night|tonight|morning|afternoon|evening|today|tomorrow|weekend|monday|tuesday|"
                        r"wednesday|thursday|friday|saturday|sunday|after midnight|o'clock)\b", re.I)
AIRS_ANY_HOUR = " (no time of day or night: this can air at any hour)"  # asked, not shown in the notes
BRIEF = {"kind": "drop_in", "length": "standard", "angle": "the first time you speak in this show: say hello and welcome the listener in",
         "entry": None, "outro_s": None, "extra": None,
         "why": "First song of the show: the host says hello over it, then it plays straight into the next one."}
AFTERNOON = datetime(2026, 11, 18, 15, 0)  # a weekday afternoon: the line isn't asked to mention the time


def _names(song_id: str) -> list[str]:
    """Artists of the other songs: an opener can't know which of them comes next. (Not titles: "As It Was" and
    "Circles" turn up in ordinary sentences.)"""
    own = {a["name"].lower() for a in server.SONGS[song_id]["artists"]}
    return sorted({a["name"].lower() for t in server.SONGS.values() if t["id"] != song_id
                   for a in t["artists"] if a["name"].lower() not in own})


def _mentions(text: str | None, names: list[str]) -> bool:
    return bool(text) and any(n in text.lower() for n in names)


def _timeless(line: str, host_key: str) -> bool:
    """No time of day (the station's own taglines aside: Lowrider's is "low and slow, all night long") and no
    stray JSON from the model."""
    for tagline in hosts.get(host_key).station.taglines:
        line = re.sub(re.escape(tagline.strip(" .!")), "", line, flags=re.I)
    return not TIME_WORDS.search(line) and not any(c in line for c in "{}`")


def _fresh_writer(host_key: str) -> RJWriter:
    writer = RJWriter(hosts.get(host_key))
    writer.now = lambda: AFTERNOON
    writer.lines_said = 1  # not the time-check line: a time made ahead would be wrong when it airs
    return writer


def make(host_key: str, song_id: str) -> bool:
    track = server.SONGS[song_id]
    order = list(server.SONGS)
    i = order.index(song_id)
    queue = [server.SONGS[x] for x in order[i + 1:] + order[:i]]
    names = _names(song_id)
    brief = dict(BRIEF)
    for _ in range(TRIES):
        writer = _fresh_writer(host_key)
        plan = phase4.plan_drop_in(None, writer, server.voice_for(host_key), track, 0.0, brief["length"],
                                   brief["angle"] + AIRS_ANY_HOUR, None, False, [], [])  # no next song: any can follow
        if not plan.get("drop_in") or _mentions(plan["line"], names) or not _timeless(plan["line"], host_key):
            print(f"  retry {track['name']}: {plan.get('line') or plan.get('reason')}", flush=True)
            continue
        audio, sr = plan.pop("audio"), plan.pop("sr")
        folder = os.path.join(server.OPENERS_DIR, host_key)
        os.makedirs(folder, exist_ok=True)
        sf.write(os.path.join(folder, song_id + ".mp3"), audio, sr, format="MP3")
        opener = {"brief": brief, "drop": plan, "seconds": len(audio) / sr,
                  "writer": {"lines_said": writer.lines_said, "station_ids_given": writer.station_ids_given,
                             "taglines_used": writer.taglines_used}}
        with open(os.path.join(folder, song_id + ".json"), "w", encoding="utf-8") as f:
            json.dump(opener, f, indent=1, default=float)
        print(f"{host_key:7} {track['name']:22} {brief['kind']:10} {plan['start_seconds']:5.1f}s  {plan['line']}",
              flush=True)
        return True
    print(f"{host_key:7} {track['name']:22} -- no opener (plays live)", flush=True)
    return False


def main() -> None:
    args = sys.argv[1:]
    force = "--force" in args
    host_keys = [a for a in args if a != "--force"] or list(server.HOST_KEYS)
    for host_key in host_keys:
        for song_id in server.SONGS:
            if not force and os.path.exists(os.path.join(server.OPENERS_DIR, host_key, song_id + ".json")):
                continue
            make(host_key, song_id)


if __name__ == "__main__":
    main()
