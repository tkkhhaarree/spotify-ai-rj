"""Experiment: the program director, dry run. Walks a playlist song by song (no playback, no voicing) through
the same Director the show uses: the format clock's round sets the mix, code filters what can be delivered,
and Claude picks each handover's moment, length and angle. Prints each brief and its reason, then the mix.

With --lines, the host also writes each talk break and drop-in from its brief (text only, not voiced), so you
can read the brief next to the line it produced; the director then sees those lines too, as it does on air.

Usage:
    python simulate_director.py                          # the 'Midnight Amp - drop-in tests' playlist, Mike
    python simulate_director.py <playlist name or URL>
    python simulate_director.py --host pop <playlist>
    python simulate_director.py --limit 12               # only the first 12 handovers
    python simulate_director.py --lines                  # also write the lines
    python simulate_director.py --queue --host pop       # what's playing now + Spotify's queue, not a playlist
"""

import itertools
import sys
import time
from collections import Counter

from dotenv import load_dotenv

import phase4
from make_test_playlist import PLAYLIST_NAME
from plan_dropins import playlist_tracks
from rj import hosts, lyrics, station
from rj.director import Director, LABELS
from rj.format_clock import FormatClock, Lengths
from rj.spotify_client import get_spotify
from rj.writer import RJWriter, drop_in_window, outro_plan, post_total


def fetch(t: dict):
    return lyrics.fetch(t["name"], t["artists"][0]["name"], t["album"]["name"], t["duration_ms"] / 1000, t["id"])


def write_line(writer: RJWriter, cur: dict, nxt: dict, brief: dict, before_break: bool = False,
               before: list[str] = (), after: list[str] = ()) -> str:
    """[before]/[after]: ids of the songs around [cur] (to guess whether an unknown track is instrumental)."""
    """What the host says for this brief (text only), with a note on how it was placed."""
    length, angle, entry, tail = brief["length"], brief["angle"], brief["entry"] or "over_end", brief["outro_s"]
    duration = cur["duration_ms"] / 1000
    if brief["kind"] == "drop_in":
        lines, _ = fetch(cur)
        window = drop_in_window(duration, 0.0, phase4.DIRECTOR_MIN_DROP_IN_S, before_break)
        instr = None if lines else lyrics.instrumental(cur["id"], list(before), list(after))
        excerpt = lyrics.excerpt_from(lines, duration, max(window[0] - 20, 0)) if lines else ""
        plan = writer.plan_drop_in(cur, nxt, excerpt, length=length, angle=angle, window=window, instrumental=instr)
        if plan["drop_in"] or before_break:
            if not plan["drop_in"]:
                return f"[no drop-in spot: {plan['reason']}]"
            return (f"[over {lyrics.mmss(plan['moment_start_seconds'])[:-2]} of {lyrics.mmss(duration)[:-2]}: "
                    f"{plan['moment']}] {plan['line']}")
        angle, entry = None, "over_end"  # no good spot: a talk break instead, as on air
        note = f"[no drop-in spot ({plan['reason']}) → talk break] "
    else:
        note = ""
    nxt_lines, _ = fetch(nxt)
    intro = lyrics.first_vocal(nxt_lines, nxt["name"], nxt["artists"][0]["name"]) if nxt_lines else None
    intro = min(intro, phase4.MAX_INTRO_S) if intro is not None and intro >= 1.5 else None
    next_instr = lyrics.instrumental(nxt["id"], [*before, cur["id"]], list(after)[1:])
    if intro is None and next_instr:
        intro = phase4.MAX_INTRO_S  # over the beat into an instrumental track
    if entry == "outro":
        length, _ = outro_plan(length, tail, intro)
    line = writer.write_link(cur, nxt, intro_s=intro, length=length, angle=angle, entry=entry, tail_s=tail,
                             next_instrumental=bool(next_instr) and intro == phase4.MAX_INTRO_S)
    if next_instr and intro == phase4.MAX_INTRO_S and entry == "over_end":
        return f"{note}[over the beat into the next track: {next_instr}] {line}"
    if entry == "cold":
        post = "cold link after the song ends"
    elif entry == "outro":
        post = f"in over the {tail:.0f}s outro" + (f", into a {intro:.0f}s intro" if intro is not None else "")
    elif intro is None:
        post = "normal link"
    elif post_total(length, intro) is None:
        post = f"stops before the vocals at {intro:.0f}s; the intro plays on"
    else:
        post = f"hits the post at {intro:.0f}s"
    return f"{note}[{post}] {line}"


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")
    load_dotenv()
    flags = ("--host", "--limit")
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in flags]
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    with_lines = "--lines" in sys.argv
    sp = get_spotify()
    if "--queue" in sys.argv:
        playback = sp.current_playback()
        now = playback.get("item") if playback else None
        tracks = ([now] if now else []) + [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
    else:
        tracks = playlist_tracks(sp, args[0] if args else PLAYLIST_NAME)
    writer = RJWriter(host)
    director = Director(writer, FormatClock(), Lengths(), min_talk_break_s=phase4.DIRECTOR_MIN_TALK_BREAK_S,
                        min_drop_in_s=phase4.DIRECTOR_MIN_DROP_IN_S)
    count = len(tracks) - 1 if limit is None else min(limit, len(tracks) - 1)
    print(f"{host.station.name} director ({writer.model}), {count} handovers"
          + (", with the host's lines" if with_lines else "") + "\n")

    kinds, sizes, entries = [], [], []
    ids = [t["id"] for t in tracks]
    for i in range(count):
        cur, nxt = tracks[i], tracks[i + 1]
        cur_lines, _ = fetch(cur)
        nxt_lines, _ = fetch(nxt)
        intro = lyrics.first_vocal(nxt_lines, nxt["name"], nxt["artists"][0]["name"]) if nxt_lines else None
        intro_txt = "?" if nxt_lines is None else ("0s" if intro is None or intro < 1.5 else f"{intro:.0f}s")
        t0 = time.monotonic()
        brief = director.decide(cur, tracks[i + 1:], 0.0)
        took = time.monotonic() - t0
        size = f" · {brief['length'].replace('_', '-')}" if brief["length"] else ""
        if brief["entry"] and brief["entry"] != "over_end":
            size += f" · {brief['entry']} entry"
        entries.append(brief["entry"])
        print(f"{i + 1:2d}. {cur['name']} -> {nxt['name']}  [lyrics {'yes' if cur_lines else 'no'}, next intro {intro_txt}]")
        print(f"    {LABELS[brief['kind']]}{size}: {brief['why']}  ({took:.1f}s)")
        if brief["angle"]:
            print(f"    angle: {brief['angle']}")
        if brief.get("extra"):
            print(f"    + a drop-in earlier ({brief['extra']['length'].replace('_', '-')}): {brief['extra']['angle']}")
            if with_lines:
                try:
                    said = write_line(writer, cur, nxt, {"kind": "drop_in", "length": brief["extra"]["length"],
                                                         "angle": brief["extra"]["angle"], "entry": None,
                                                         "outro_s": None}, before_break=True,
                                       before=ids[max(i - 3, 0):i], after=ids[i + 1:])
                    print(f"    🎙️  {said}")
                except Exception as e:
                    print(f"    (couldn't write the drop-in: {type(e).__name__}: {e})")
        if with_lines and brief["length"]:
            try:
                said = write_line(writer, cur, nxt, brief, before=ids[max(i - 3, 0):i], after=ids[i + 1:])
                words = len(said.split("] ")[-1].split())
                print(f"    🎙️  {said}  (~{words / station.WORDS_PER_SECOND:.0f}s)")
            except Exception as e:
                print(f"    (couldn't write the line: {type(e).__name__}: {e})")
        print()
        kinds.append(brief["kind"])
        if brief["length"]:
            sizes.append(brief["length"])

    n = len(kinds)
    if not n:
        return
    mix = Counter(kinds)
    clock_total = sum(station.FORMAT_MIX.values())
    print("Mix          director    format clock")
    for key in ("straight", "station_id", "talk_break", "drop_in"):
        print(f"  {LABELS[key]:10s}  {mix[key]:2d} ({mix[key] / n:4.0%})   {station.FORMAT_MIX[key] / clock_total:4.0%}")
    lengths = Counter(sizes)
    print("\nLengths (talk breaks and drop-ins): "
          + ", ".join(f"{lengths[k]} {k.replace('_', '-')}" for k in station.LENGTHS))
    ways = Counter(e for e in entries if e)
    if ways:
        print("Talk-break entries: " + ", ".join(f"{ways[k]} {k}" for k in ("over_end", "outro", "cold")))
    print(f"Longest run of the same moment: {max(len(list(g)) for _, g in itertools.groupby(kinds))}")
    if sizes:
        print(f"Longest run of the same length: {max(len(list(g)) for _, g in itertools.groupby(sizes))}")


if __name__ == "__main__":
    main()
