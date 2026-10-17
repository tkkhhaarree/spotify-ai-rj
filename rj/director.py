"""Program director mode: Claude decides what each song ending gets (straight, station ID, talk break,
drop-in) from the songs themselves, in place of the shuffled format clock.

Rules that keep it honest (tested with simulate_director.py):
- The format clock's round of 10 still sets the mix; the director only picks which song gets what.
- Options that can't be delivered in time are removed in code first (Claude is poor at timing): no talk
  break if the song is too short to prepare one, no drop-in without timed lyrics or time to plan it.
  If nothing left in the round is possible, it borrows from the next round.
- It sees the next few handovers from Spotify's queue, to save a moment for a song that suits it better.
- If Claude fails or is slow, that song falls back to the plain format clock.
"""

import concurrent.futures

from rj import lyrics
from rj.format_clock import FormatClock
from rj.writer import RJWriter

LABELS = {"straight": "straight", "station_id": "station ID", "talk_break": "talk break", "drop_in": "drop-in"}
LOOK_AHEAD = 4  # handovers after this one shown to the director (Spotify's queue is reliable that far)
TIMEOUT_S = 20  # longer than this and the song gets the format clock's pick instead

_prefetcher = concurrent.futures.ThreadPoolExecutor(max_workers=1)


def _fetch(track: dict):
    return lyrics.fetch(track["name"], track["artists"][0]["name"], track["album"]["name"],
                        track["duration_ms"] / 1000, track["id"])


def _intro(track: dict, lines) -> float | None:
    return lyrics.first_vocal(lines, track["name"], track["artists"][0]["name"]) if lines else None


class Director:
    def __init__(self, writer: RJWriter, clock: FormatClock, min_talk_break_s: float, min_drop_in_s: float):
        """[min_talk_break_s]: a talk break needs at least this much of the song left to be prepared in time.
        [min_drop_in_s]: a drop-in needs this long before the end of its window to be planned and voiced."""
        self.writer = writer
        self.clock = clock
        self.min_talk_break_s = min_talk_break_s
        self.min_drop_in_s = min_drop_in_s
        self.history: list[str] = []
        self._pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)

    def decide(self, track: dict, queue: list[dict], progress_s: float) -> tuple[str, str]:
        """What this song's ending gets, and why. Never raises: falls back to the format clock."""
        try:
            future = self._pool.submit(self._decide, track, queue, progress_s)
            kind, why = future.result(timeout=TIMEOUT_S)
        except Exception as e:
            kind, why = self.clock.next(), f"format clock (director unavailable: {type(e).__name__})"
            self._remember(track, queue[0] if queue else None, kind)
            return kind, why
        self.clock.take(kind)
        self._remember(track, queue[0] if queue else None, kind)
        return kind, why

    def _remember(self, track: dict, upcoming: dict | None, kind: str) -> None:
        to = f" -> {upcoming['name']}" if upcoming else ""
        self.history = (self.history + [f"- {track['name']}{to}: {LABELS[kind]}"])[-6:]

    def _decide(self, track: dict, queue: list[dict], progress_s: float) -> tuple[str, str]:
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
        if lines and (duration - 15) - progress_s >= self.min_drop_in_s:
            feasible.append("drop_in")
        bag = self.clock.remaining()
        options = [k for k in feasible if bag.get(k, 0) > 0]
        borrowed = not options
        if borrowed:
            options = feasible  # nothing left in this round fits: borrow from the next one
        if len(options) == 1:
            return options[0], "the only option that fits" + (" (borrowed from the next round)" if borrowed else "")
        if not upcoming:
            return "station_id" if "station_id" in options else options[0], "nothing queued after this song"

        ahead = []
        for a, b in zip(queue[:LOOK_AHEAD], queue[1:LOOK_AHEAD + 1]):
            a_lines, b_lines = lyrics.peek(a["id"]), lyrics.peek(b["id"])
            b_intro = _intro(b, b_lines) if b_lines else None
            intro = "?" if b_lines is None else ("none" if b_intro is None or b_intro < 1.5 else f"{b_intro:.0f}s")
            has = "?" if a_lines is None else ("yes" if a_lines else "no")
            ahead.append(f"- {a['name']} ({a['artists'][0]['name']}) -> {b['name']} ({b['artists'][0]['name']}): "
                         f"timed lyrics for the first song: {has}; intro before the second's vocals: {intro}")
        excerpt = lyrics.ending_excerpt(lines, duration) if lines else None
        d = self.writer.choose_moment(track, upcoming, excerpt, _intro(upcoming, up_lines), up_lines is not None,
                                      self.history, bag=bag, options=options, ahead=ahead, borrowed=borrowed)
        return d["choice"], d["reason"]
