"""Decides what the RJ is asked to say, and asks Claude. All prompt text lives in rj/prompts.py."""

import re
import json
import os
from datetime import datetime, timedelta

import anthropic

from rj import hosts, prompts, station
from rj.hosts import Host


def _describe(track: dict) -> str:
    artists = ", ".join(a["name"] for a in track["artists"])
    year = track["album"]["release_date"][:4]
    return f'"{track["name"]}" by {artists} (album "{track["album"]["name"]}", {year})'


def _clean(line: str) -> str:
    """What the voice should read: no stray quote marks, braces or brackets wrapped around (or left
    dangling on) the line, and no HTML-ish tags. (Sonnet once left a JSON "}" at the end of a drop-in
    line, once a "</br>", and once "moment_start_seconds_placeholder".)"""
    line = re.sub(r"</?[A-Za-z][^>]*>", " ", line)
    line = re.sub(r"[A-Za-z0-9]*_[A-Za-z0-9_]*", " ", line)  # leaked field names (spoken English has no underscores)
    line = re.sub(r"\s+", " ", line)
    return line.strip().strip('"“”{}[]').strip()


_HOURS = ["midnight", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
          "eleven", "noon"]


def spoken_time(t: datetime) -> str:
    """The time the way a radio host says it, to the nearest quarter: "just gone eleven", "coming up to
    half past five", "quarter to nine", "midnight". (Left to itself, Claude rounds 5:23 to "gone half five".)"""
    minutes = t.hour * 60 + t.minute
    quarter = round(minutes / 15) * 15
    off = minutes - quarter
    h, m = divmod(quarter % (24 * 60), 60)

    def name(hour: int) -> str:
        return _HOURS[hour] if hour in (0, 12) else _HOURS[hour % 12 or 12]

    if m == 0:
        mark = name(h) if h in (0, 12) else f"{name(h)} o'clock"
    elif m == 15:
        mark = f"quarter past {name(h)}"
    elif m == 30:
        mark = f"half past {name(h)}"
    else:
        mark = f"quarter to {name((h + 1) % 24)}"
    if abs(off) <= 2:
        return mark
    return f"just gone {mark}" if off > 0 else f"coming up to {mark}"


def _part_of_day(hour: int) -> str:
    # Midnight to 5 a.m. is still "late night", not "morning" (otherwise: "before coffee" jokes at 12:30 a.m.).
    if hour < 5:
        return "late night, after midnight"
    return "morning" if hour < 12 else "afternoon" if hour < 17 else "evening" if hour < 21 else "night"


SETTLE_IN_S = 2.5  # let the moment play at least this long before the RJ comes in


def fit_drop_in(plan: dict, speech_s: float) -> tuple[float, str]:
    """Where to actually start talking, given how long the voiced line really is.

    Claude picks the moment and a start; the voiced line's real length is only known later.
    Keep the start a little into the moment (let the hook land), and if the line would run
    past the end of the moment, move it earlier as far as that rule allows.
    Returns (start_seconds, note) where note says what was adjusted, if anything.
    """
    m_start, m_end, start = plan["moment_start_seconds"], plan["moment_end_seconds"], plan["start_seconds"]
    notes = []
    if start < m_start + SETTLE_IN_S:
        start = m_start + SETTLE_IN_S
        notes.append("moved later to let the moment land")
    if start + speech_s > m_end and start > m_start + SETTLE_IN_S:
        start = max(m_start + SETTLE_IN_S, m_end - speech_s)
        notes.append("moved earlier to finish inside the moment")
    if start + speech_s > m_end + 1:
        notes.append(f"runs {start + speech_s - m_end:.1f}s past the moment")
    return start, "; ".join(notes)


# How many of the RJ's recent lines he sees, so he doesn't repeat jokes (3 was too few: a
# favourite joke came back a few songs later).
RECENT_LINES = 10


class RJWriter:
    def __init__(self, host: Host | None = None) -> None:
        self.host = host or hosts.get()
        self.persona = prompts.persona(self.host)
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment / .env
        self.model = self.host.model  # from .env: RJ_<HOST>_MODEL, else RJ_MODEL
        self.history: list[str] = []  # what he said recently, so he doesn't repeat himself
        self.lines_said = 0  # everything he's asked to say counts: switchovers and drop-ins
        self.station_ids_given = 0
        self.taglines_used = 0

    # ── Shared per-request instructions ──────────────────────────────────────

    def _time_instruction(self, on_air_in_s: float = 0.0) -> str:
        """[on_air_in_s]: how far from now the line will be heard, so a time check fits the moment it airs."""
        now = datetime.now() + timedelta(seconds=max(on_air_in_s, 0.0))
        if self.lines_said % station.TIME_CHECK_EVERY == 0:
            return prompts.TIME_CHECK.format(now=now, spoken=spoken_time(now), part_of_day=_part_of_day(now.hour))
        return prompts.PART_OF_DAY.format(now=now, part_of_day=_part_of_day(now.hour))

    def _station_id_instruction(self) -> str:
        """Real RJs drop the station name now and then, not every time; we pick which lines do."""
        if self.lines_said % station.STATION_ID_EVERY != 1:
            return prompts.STATION_ID_NONE
        use_tagline = self.station_ids_given % station.TAGLINE_EVERY == 0
        self.station_ids_given += 1
        if not use_tagline:
            s = self.host.station
            return prompts.STATION_ID_PLAIN.format(station=s.name, frequency_spoken=s.frequency_spoken)
        taglines = self.host.station.taglines
        tagline = taglines[self.taglines_used % len(taglines)]
        self.taglines_used += 1
        return prompts.STATION_ID_TAGLINE.format(tagline=tagline)

    def _shared(self, on_air_in_s: float = 0.0) -> list[str]:
        """Time and station instructions for the next thing he says (and count it)."""
        parts = [self._time_instruction(on_air_in_s), self._station_id_instruction()]
        if self.host.pet_name_every:
            ok = self.lines_said % self.host.pet_name_every == 0
            parts.append(prompts.PET_NAME_OK if ok else prompts.PET_NAME_NONE)
        # Offset from the pet-name lines, so the one cheeky line doesn't get both.
        every = self.host.swear_every
        if every:  # 0 = not rationed: the personality decides
            swear_ok = self.lines_said % every == every // 2
            parts.append(prompts.SWEAR_OK if swear_ok else prompts.SWEAR_NONE)
        self.lines_said += 1
        return parts

    def _recent_lines(self) -> list[str]:
        if not self.history:
            return []
        return [prompts.RECENT_LINES.format(lines="\n".join(f"- {line}" for line in self.history[-RECENT_LINES:]))]

    def _ask(self, parts: list[str], output_config: dict, max_tokens: int):
        return self.client.beta.messages.create(
            model=self.model,
            max_tokens=max_tokens,
            system=self.persona,
            output_config=output_config,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
        )

    # ── Program director (experiment) ────────────────────────────────────────

    def choose_moment(self, current: dict, upcoming: dict, lyrics_excerpt: str | None, intro_s: float | None,
                      intro_known: bool, history: list[str], bag: dict[str, int] | None = None,
                      ahead: list[str] | None = None, options: list[str] | None = None,
                      borrowed: bool = False) -> dict:
        """[bag]: what's left in the format clock's round (shown to Claude). [options]: the choices allowed
        (default: whatever is left in [bag], else all four). [borrowed]: none of [options] is left in the
        round, so this one comes from the next round."""
        """Ask Claude, as the station's program director, what this handover gets:
        {"choice": "straight" | "station_id" | "talk_break" | "drop_in", "reason": ...}."""
        s = self.host.station
        system = prompts.DIRECTOR_SYSTEM.format(station=s.name, frequency=s.frequency, format=s.format,
                                               rj_name=self.host.rj_name)
        duration = current["duration_ms"] / 1000
        parts = [prompts.DIRECTOR_CURRENT.format(current=_describe(current), duration=duration)]
        parts.append(prompts.DIRECTOR_LYRICS.format(excerpt=lyrics_excerpt) if lyrics_excerpt else prompts.DIRECTOR_NO_LYRICS)
        if not intro_known:
            intro = prompts.DIRECTOR_INTRO_UNKNOWN
        elif intro_s is None or intro_s < 1.5:
            intro = prompts.DIRECTOR_INTRO_NONE
        else:
            intro = prompts.DIRECTOR_INTRO.format(intro=intro_s)
        parts.append(prompts.DIRECTOR_NEXT.format(upcoming=_describe(upcoming), intro=intro))
        if ahead:
            parts.append(prompts.DIRECTOR_AHEAD.format(ahead="\n".join(ahead)))
        parts.append(prompts.DIRECTOR_HISTORY.format(history="\n".join(history)) if history else prompts.DIRECTOR_HISTORY_NONE)
        schema = prompts.DIRECTOR_SCHEMA
        if bag is not None:  # hybrid: the format clock's round sets the mix
            left = {k: v for k, v in bag.items() if v > 0}
            counts = ", ".join(f"{v} {k.replace('_', ' ')}" for k, v in left.items()) or "none"
            parts.append(prompts.DIRECTOR_BAG.format(left=sum(left.values()), total=sum(station.FORMAT_MIX.values()),
                                                     counts=counts))
            if options is None:
                options = list(left)
        if borrowed:
            parts.append(prompts.DIRECTOR_BORROWED)
        if options is not None:
            schema = {**schema, "properties": {**schema["properties"],
                                               "choice": {"type": "string", "enum": list(options)}}}
            if len(options) < 4:
                parts.append(prompts.DIRECTOR_OPTIONS.format(options=", ".join(o.replace("_", " ") for o in options)))
        parts.append(prompts.DIRECTOR_DECIDE)
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=2000,
            system=system,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
        )
        text = "".join(b.text for b in response.content if b.type == "text")
        return json.loads(text)

    # ── Mid-song drop-in ─────────────────────────────────────────────────────

    def plan_drop_in(self, current: dict, upcoming: dict | None, lyrics_excerpt: str,
                     progress_s: float = 0.0) -> dict:
        """Ask Claude whether and when to talk over the current song's ending, and what to say.
        [progress_s]: where the song is now, so a time check fits when the drop-in airs.

        Returns {"moment", "reason", "drop_in", "moment_start_seconds", "moment_end_seconds",
        "start_seconds", "line"}.
        """
        duration = current["duration_ms"] / 1000
        topics = prompts.DROP_IN_TOPICS[self.host.key]
        topic = topics[self.lines_said % len(topics)]
        earliest, latest = max(duration / 2, duration - 100), duration - 15
        # The moment isn't picked yet: assume the middle of the window it'll be picked from.
        parts = [prompts.DROP_IN_GUIDE, *self._shared((earliest + latest) / 2 - progress_s)]
        parts.append(prompts.DROP_IN_SONG.format(current=_describe(current), duration=duration))
        if upcoming:
            parts.append(prompts.DROP_IN_UPCOMING.format(upcoming=_describe(upcoming)))
        parts.append(prompts.DROP_IN_LYRICS.format(excerpt=lyrics_excerpt))
        parts.append(prompts.DROP_IN_TIMING_RULES.format(earliest=earliest, latest=latest))
        parts.append(prompts.DROP_IN_TOPIC.format(topic=topic))
        if topic != prompts.TEASE_TOPIC:
            parts.append(prompts.DROP_IN_NO_NEXT_SONG)
        parts += self._recent_lines()

        response = self._ask(
            parts,
            # Medium effort: picking the moment means actually reading the timed lyrics.
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": prompts.DROP_IN_SCHEMA}},
            max_tokens=4000,
        )
        if response.stop_reason == "refusal":
            return {"drop_in": False, "moment": "", "reason": "declined", "moment_start_seconds": 0,
                    "moment_end_seconds": 0, "start_seconds": 0, "line": ""}
        plan = json.loads(next(b.text for b in response.content if b.type == "text"))
        plan["line"] = _clean(plan["line"])
        if plan["drop_in"] and plan["line"]:
            self.history.append(plan["line"])
        return plan

    # ── Switchover link ──────────────────────────────────────────────────────

    def write_link(self, ended: dict | None, upcoming: dict, intro_s: float | None = None,
                   total_s: float | None = None, on_air_in_s: float = 0.0) -> str:
        """A switchover link. With intro_s/total_s, it's sized to finish as the next song's vocals start.
        [on_air_in_s]: how far from now it'll be heard (for the time check)."""
        parts = [prompts.SWITCHOVER_GUIDE, *self._shared(on_air_in_s)]
        if intro_s is not None and total_s is not None:
            parts.append(prompts.SWITCHOVER_HIT_THE_POST.format(intro=intro_s, total=total_s, words=round(total_s * 3)))
        if ended:
            parts.append(prompts.SWITCHOVER_SONGS.format(ended=_describe(ended), upcoming=_describe(upcoming)))
        else:
            parts.append(prompts.SWITCHOVER_UPCOMING_ONLY.format(upcoming=_describe(upcoming)))
        parts += self._recent_lines()
        parts.append(prompts.SWITCHOVER_WRITE_NOW)

        response = self._ask(parts, output_config={"effort": "low"}, max_tokens=2000)  # short creative line; keep latency down
        if response.stop_reason == "refusal":
            line = prompts.SWITCHOVER_FALLBACK.format(upcoming=_describe(upcoming))
        else:
            line = _clean("".join(b.text for b in response.content if b.type == "text"))
        self.history.append(line)
        return line
