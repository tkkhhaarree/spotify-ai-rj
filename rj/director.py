"""Program director mode: Claude decides what each song ending gets (straight, station ID, talk break,
drop-in) from the songs themselves, in place of the shuffled format clock, and when the host talks, how long
(station.LENGTHS: one-liner to long) and about what (an "angle" the host turns into the line).

Rules that keep it honest (tested with simulate_director.py):
- The format clock's round of 10 still sets the mix; the director only picks which song gets what.
- Options that can't be delivered in time are removed in code first (Claude is poor at timing): no talk
  break if the song is too short to prepare one, no drop-in without timed lyrics or time to plan it.
  If nothing left in the round is possible, it borrows from the next round.
- It sees the next few handovers from Spotify's queue, to save a moment for a song that suits it better.
- Lengths are filtered in code too (format_clock.Lengths: drop-ins at most short, one long break in
  station.LONG_EVERY); a length that isn't allowed is brought down to the nearest one that is.
- It sees what the host said recently, to vary the angles and set up callbacks.
- Where the host speaks is its pick too, from the song's shape (lyrics.shape) and code-checked options: a
  drop-in anywhere in the song from when it can be ready (writer.drop_in_window), and a talk break's entry:
  over the end (as before), from the start of the instrumental outro, or cold after the song ends.
- If Claude fails or is slow, that song falls back to the plain format clock (and a random length).
"""

import concurrent.futures
import html

from rj import lyrics
from rj.format_clock import FormatClock, Lengths
from rj.writer import RJWriter, drop_in_window

LABELS = {"straight": "straight", "station_id": "station ID", "talk_break": "talk break", "drop_in": "drop-in"}
LOOK_AHEAD = 4  # handovers after this one shown to the director (Spotify's queue is reliable that far)
TIMEOUT_S = 20  # longer than this and the song gets the format clock's pick instead

# A talk break can come in as the singing ends ("outro") when the instrumental outro is this long: shorter is
# just the usual "over the end", and a much longer one is likely a solo or a jam, not something to talk over.
OUTRO_MIN_S, OUTRO_MAX_S = 6, 30
OUTRO_AFTER_VOCALS_S = 0.5  # come in this long after the last sung line ends
ANGLE_TYPES = ["fact", "story", "listener", "life", "era", "tease", "callback", "title_play"]
TITLE_PLAY_EVERY = 5  # a play on the song's title at most once in this many angles

_prefetcher = concurrent.futures.ThreadPoolExecutor(max_workers=1)


def outro_tail(track: dict, lines) -> float | None:
    """How long the song plays after the RJ would come in for an "outro" entry (None if it can't have one)."""
    end = lyrics.vocals_end(lines, track["name"], track["artists"][0]["name"]) if lines else None
    if end is None:
        return None
    tail = track["duration_ms"] / 1000 - end - OUTRO_AFTER_VOCALS_S
    return tail if OUTRO_MIN_S <= tail <= OUTRO_MAX_S else None


def _fetch(track: dict):
    return lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"],
                        track["duration_ms"] / 1000, track["id"])


def _intro(track: dict, lines) -> float | None:
    return lyrics.first_vocal(lines, track["name"], track["artists"][0]["name"]) if lines else None


class Director:
    def __init__(self, writer: RJWriter, clock: FormatClock, lengths: Lengths, min_talk_break_s: float,
                 min_drop_in_s: float):
        """[min_talk_break_s]: a talk break needs at least this much of the song left to be prepared in time.
        [min_drop_in_s]: a drop-in needs this long before the end of its window to be planned and voiced."""
        self.writer = writer
        self.clock = clock
        self.lengths = lengths
        self.min_talk_break_s = min_talk_break_s
        self.min_drop_in_s = min_drop_in_s
        self.history: list[str] = []
        self.last_extra = False  # the last song had two moments (no two such songs in a row)
        self.angle_types: list[str] = []  # the kinds of angle used recently, newest last
        self.played: list[str] = []  # ids of the songs decided before this one, newest last (for guessing instrumentals)
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

    def decide(self, track: dict, queue: list[dict], progress_s: float) -> dict:
        """What this song gets: {"kind", "length" (None = no talk), "angle" (None = the host's own idea),
        "entry" (talk breaks: "over_end" | "outro" | "cold", else None), "outro_s" (for "outro": how long the
        song plays after he comes in), "why"}. Never raises: falls back to the format clock."""
        try:
            future = self._pool.submit(self._decide, track, queue, progress_s)
            brief = future.result(timeout=TIMEOUT_S)
            self.clock.take(brief["kind"])
        except Exception as e:
            kind = self.clock.next()
            brief = self._brief(kind, f"format clock (director unavailable: {type(e).__name__})")
        self.lengths.note(brief["length"], brief["kind"])
        self.played = (self.played + [track["id"]])[-lyrics.NEIGHBOURS:]
        self.last_extra = bool(brief.get("extra"))
        self.angle_types = (self.angle_types + brief.get("angle_types", []))[-TITLE_PLAY_EVERY:]
        self._remember(track, queue[0] if queue else None, brief)
        return brief

    def _allowed_angle_types(self) -> list[str]:
        """No kind of angle twice in a row, and a play on the title at most once in TITLE_PLAY_EVERY angles (left
        free, the director kept building lines on the song's hook)."""
        last = self.angle_types[-1] if self.angle_types else None
        return [t for t in ANGLE_TYPES if t != last and not (t == "title_play" and "title_play" in self.angle_types)]

    def forget_last(self) -> None:
        """The last decision was for a song that didn't play after all (decided ahead, then another came on)."""
        if self.history:
            self.history.pop()

    def _remember(self, track: dict, upcoming: dict | None, brief: dict) -> None:
        length = f" ({brief['length'].replace('_', '-')})" if brief["length"] else ""
        if brief.get("entry") and brief["entry"] != "over_end":
            length += f", {brief['entry']} entry"
        if brief.get("extra"):
            length += f" + a drop-in ({brief['extra']['length'].replace('_', '-')}) earlier in the song"
        # Spelled out which song got what: "- A -> B: drop-in" read as B having had the drop-in (the director said
        # "the host just dropped in over this song" five times in one run).
        then = f" (then {upcoming['name']})" if upcoming else ""
        self.history = (self.history + [f"- {track['name']}: {LABELS[brief['kind']]}{length}{then}"])[-6:]

    def _brief(self, kind: str, why: str) -> dict:
        return {"kind": kind, "length": self.lengths.pick(kind), "angle": None,
                "entry": "over_end" if kind == "talk_break" else None, "outro_s": None, "extra": None, "why": why}

    def _decide(self, track: dict, queue: list[dict], progress_s: float) -> dict:
        duration = track["duration_ms"] / 1000
        upcoming = queue[0] if queue else None
        lines, _ = _fetch(track)
        up_lines = None
        if upcoming:
            up_lines, _ = _fetch(upcoming)
        # Warm the lyrics cache for the songs after next, for this decision's look-ahead and the next ones.
        for t in queue[1:LOOK_AHEAD + 1]:
            _prefetcher.submit(_fetch, t)

        # What can actually be delivered for this song (code decides; Claude is poor at timing).
        feasible = ["straight", "station_id"]
        if upcoming and duration - progress_s >= self.min_talk_break_s:
            feasible.append("talk_break")
        window = drop_in_window(duration, progress_s, self.min_drop_in_s)
        after = [t["id"] for t in queue]
        instr = lyrics.instrumental(track["id"], self.played, after)  # no vocals: a drop-in can go anywhere
        next_instr = lyrics.instrumental(upcoming["id"], self.played + [track["id"]], after[1:]) if upcoming else None
        if (lines or instr) and window[1] - window[0] >= 8:
            feasible.append("drop_in")
        entries = ["over_end", "cold"]
        tail = outro_tail(track, lines)
        if tail is not None and duration - progress_s >= self.min_talk_break_s + tail:
            entries.insert(1, "outro")
        bag = self.clock.remaining()
        options = [k for k in feasible if bag.get(k, 0) > 0]
        borrowed = not options
        if borrowed:
            options = feasible  # nothing left in this round fits: borrow from the next one
        if len(options) == 1:
            return self._brief(options[0], "the only option that fits" + (" (borrowed from the next round)" if borrowed else ""))
        if not upcoming:
            return self._brief("station_id" if "station_id" in options else options[0], "nothing queued after this song")

        ahead = []
        for a, b in zip(queue[:LOOK_AHEAD], queue[1:LOOK_AHEAD + 1]):
            a_lines, b_lines = lyrics.peek(a["id"]), lyrics.peek(b["id"])
            b_intro = _intro(b, b_lines) if b_lines else None
            intro = "?" if b_lines is None else ("none" if b_intro is None or b_intro < 1.5 else f"{b_intro:.0f}s")
            has = "?" if a_lines is None else ("yes" if a_lines else "no")
            ahead.append(html.unescape(f"- {a['name']} ({a['artists'][0]['name']}) -> {b['name']} ({b['artists'][0]['name']}): "
                                       f"timed lyrics for the first song: {has}; intro before the second's vocals: {intro}"))
        # Two moments (a drop-in as well as a talk break / station ID): if there's room before the ending.
        before = drop_in_window(duration, progress_s, self.min_drop_in_s, before_break=True)
        # (the extra drop-in's window, when it's possible: the director is told where it must end)
        extra_ok = before if (bool(lines or instr) and before[1] - before[0] >= 8 and not self.last_extra
                    and bool({"talk_break", "station_id"} & set(options))) else None
        start = max(window[0] - 20, 0)  # a little before the earliest drop-in, to show a hook coming round
        excerpt = lyrics.excerpt_from(lines, duration, start) if lines else None
        shape = lyrics.shape(lines, duration, track["name"], track["artists"][0]["name"]) if lines else None
        if instr:
            shape = f"instrumental, no vocals ({instr})"
        d = self.writer.choose_moment(track, upcoming, excerpt, _intro(upcoming, up_lines), up_lines is not None,
                                      self.history, bag=bag, options=options, ahead=ahead, borrowed=borrowed,
                                      lengths={k: self.lengths.allowed(k) for k in ("talk_break", "drop_in")},
                                      song_shape=shape, lyrics_from=start, entries=entries, extra_ok=extra_ok,
                                      angle_types=self._allowed_angle_types(), instrumental=instr,
                                      next_instrumental=next_instr)
        kind = d["choice"]
        length = self.lengths.fit(kind, d["length"])  # None for straight / station ID
        why = d["reason"]
        if length and d["length"] != length:
            why += f" (asked for {d['length'].replace('_', '-')}, made it {length.replace('_', '-')})"
        entry = None
        if kind == "talk_break":
            entry = d["entry"] if d["entry"] in entries else "over_end"
        extra = None
        if extra_ok and kind in ("talk_break", "station_id") and d["also_drop_in"]:
            extra = {"length": d["drop_in_length"] if d["drop_in_length"] in ("one_liner", "short") else "short",
                     "angle": d["drop_in_angle"].strip() or None}
        used = [t for t, ok in ((d["angle_type"], length), (d["drop_in_angle_type"], extra)) if ok and t != "none"]
        return {"kind": kind, "length": length, "angle": (d["angle"].strip() or None) if length else None,
                "entry": entry, "outro_s": tail if entry == "outro" else None, "extra": extra, "why": why,
                "angle_types": used}
