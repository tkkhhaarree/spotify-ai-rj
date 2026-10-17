"""Experiment: let Claude decide each handover (straight / station ID / talk break / drop-in) from the two
songs, in place of the shuffled format clock. Dry run: walks a playlist pair by pair, no playback, no
voicing; prints each decision and its reason, then the mix compared with the format clock.

Usage:
    python simulate_director.py                          # the 'Midnight Amp - drop-in tests' playlist, Mike
    python simulate_director.py <playlist name or URL>
    python simulate_director.py --host pop <playlist>
    python simulate_director.py --limit 12               # only the first 12 handovers
    python simulate_director.py --bag                    # hybrid: the format clock's round of 10 sets the mix,
                                                         # the director picks which song gets what
    python simulate_director.py --ahead 4                # also show it the next 4 handovers (to plan)
    python simulate_director.py --queue --host pop       # what's playing now + Spotify's queue, not a playlist
"""

import sys
import time
from collections import Counter

from dotenv import load_dotenv

from make_test_playlist import PLAYLIST_NAME
from plan_dropins import playlist_tracks
from rj import hosts, lyrics, station
from rj.spotify_client import get_spotify
from rj.writer import RJWriter

LABELS = {"straight": "straight", "station_id": "station ID", "talk_break": "talk break", "drop_in": "drop-in"}


def main() -> None:
    sys.stdout.reconfigure(line_buffering=True, encoding="utf-8")
    load_dotenv()
    flags = ("--host", "--limit", "--ahead")
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in flags]
    host = hosts.get(sys.argv[sys.argv.index("--host") + 1] if "--host" in sys.argv else None)
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else None
    use_bag = "--bag" in sys.argv
    look = int(sys.argv[sys.argv.index("--ahead") + 1]) if "--ahead" in sys.argv else 0
    bag: dict[str, int] = {}
    sp = get_spotify()
    if "--queue" in sys.argv:
        playback = sp.current_playback()
        now = playback.get("item") if playback else None
        tracks = ([now] if now else []) + [t for t in sp.queue().get("queue", []) if t and t.get("type") == "track"]
    else:
        tracks = playlist_tracks(sp, args[0] if args else PLAYLIST_NAME)
    writer = RJWriter(host)
    mode = ("hybrid: clock sets the mix, director places it" if use_bag else "free choice") + \
        (f", sees {look} handovers ahead" if look else "")
    print(f"{host.station.name} director ({writer.model}, {mode}), {len(tracks) - 1} handovers\n")

    def fetch(t):
        return lyrics.fetch(t["name"], t["artists"][0]["name"], t["album"]["name"], t["duration_ms"] / 1000, t["id"])

    def summary(a, b):
        """One planning line for a handover further ahead: what each side offers."""
        a_lines, _ = fetch(a)
        b_lines, _ = fetch(b)
        b_intro = lyrics.first_vocal(b_lines, b["name"], b["artists"][0]["name"]) if b_lines else None
        intro = "?" if b_lines is None else ("none" if b_intro is None or b_intro < 1.5 else f"{b_intro:.0f}s")
        return (f"- {a['name']} ({a['artists'][0]['name']}) -> {b['name']} ({b['artists'][0]['name']}): "
                f"timed lyrics for the first song: {'yes' if a_lines else 'no'}; intro before the second's vocals: {intro}")

    history, choices, notes = [], [], []
    all_pairs = list(zip(tracks, tracks[1:]))
    pairs = all_pairs[:limit]
    for i, (cur, nxt) in enumerate(pairs, 1):
        cur_lines, _ = fetch(cur)
        nxt_lines, _ = fetch(nxt)
        duration = cur["duration_ms"] / 1000
        excerpt = lyrics.ending_excerpt(cur_lines, duration) if cur_lines else None
        intro = lyrics.first_vocal(nxt_lines, nxt["name"], nxt["artists"][0]["name"]) if nxt_lines else None
        if use_bag and not any(bag.values()):
            bag = dict(station.FORMAT_MIX)  # a new round of 10
        if use_bag and not cur_lines and sum(v for k, v in bag.items() if k != "drop_in") == 0:
            bag = dict(station.FORMAT_MIX)  # only drop-ins left and this song can't take one: start a new round
        t0 = time.monotonic()
        try:
            ahead = [summary(a, b) for a, b in all_pairs[i:i + look]] if look else None
            d = writer.choose_moment(cur, nxt, excerpt, intro, nxt_lines is not None, history[-6:],
                                     bag if use_bag else None, ahead)
        except Exception as e:
            print(f"{i:2d}. {cur['name']} -> {nxt['name']}: failed ({type(e).__name__}: {e})")
            continue
        took = time.monotonic() - t0
        choice = d["choice"]
        if use_bag:
            bag[choice] -= 1
        flag = ""
        if choice == "drop_in" and not cur_lines:
            flag = "  !! drop-in without lyrics"
        if choice == "talk_break" and (intro is None or intro < 1.5):
            flag = "  (normal link: no intro to talk over)"
        intro_txt = "?" if nxt_lines is None else ("0s" if intro is None or intro < 1.5 else f"{intro:.0f}s")
        print(f"{i:2d}. {cur['name']} -> {nxt['name']}  [lyrics {'yes' if cur_lines else 'no'}, next intro {intro_txt}]")
        print(f"    {LABELS[choice]:10s} {d['reason']}  ({took:.1f}s){flag}")
        history.append(f"- {cur['name']} -> {nxt['name']}: {LABELS[choice]}")
        choices.append(choice)
        if flag:
            notes.append(f"{i}. {flag.strip()}")

    n = len(choices)
    if not n:
        return
    mix = Counter(choices)
    clock_total = sum(station.FORMAT_MIX.values())
    print("\nMix          director    format clock")
    for key in ("straight", "station_id", "talk_break", "drop_in"):
        print(f"  {LABELS[key]:10s}  {mix[key]:2d} ({mix[key] / n:4.0%})   {station.FORMAT_MIX[key] / clock_total:4.0%}")
    streak = max((len(list(g)) for _, g in __import__("itertools").groupby(choices)), default=0)
    print(f"\nLongest run of the same choice: {streak}")
    if notes:
        print("Notes:\n  " + "\n  ".join(notes))


if __name__ == "__main__":
    main()
