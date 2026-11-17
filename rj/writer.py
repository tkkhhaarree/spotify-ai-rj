"""Decides what the RJ is asked to say, and asks Claude. All prompt text lives in rj/prompts.py."""

import html
import re
import json
import os
from datetime import datetime, timedelta

import anthropic

from rj import hosts, lyrics, prompts, station
from rj.hosts import Host


def _describe(track: dict) -> str:
    artists = ", ".join(a["name"] for a in track["artists"])
    year = track["album"]["release_date"][:4]
    # html.unescape: Spotify sent "Joan Jett &amp; the Blackhearts" (the voice would say "amp").
    return html.unescape(f'"{track["name"]}" by {artists} (album "{track["album"]["name"]}", {year})')


def _clean(line: str) -> str:
    """What the voice should read: no stray quote marks, braces or brackets wrapped around (or left
    dangling on) the line, and no HTML-ish tags. (Sonnet once left a JSON "}" at the end of a drop-in
    line, once a "</br>", and once "moment_start_seconds_placeholder".)"""
    line = html.unescape(line)  # "Hall &amp; Oates" (Spotify's names reach Claude escaped, and it copies them)
    line = re.sub(r"</?[A-Za-z][^>]*>", " ", line)
    line = re.sub(r"[A-Za-z0-9]*_[A-Za-z0-9_]*", " ", line)  # leaked field names (spoken English has no underscores)
    line = re.sub(r"[​-‏⁠﻿]", "", line)  # zero-width characters (Sonnet ended lines with U+200B)
    line = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", line)  # control characters (a line once ended in a NUL)
    line = re.sub(r"\s+", " ", line)
    line = line.strip().strip('"“”{}[]').strip()
    # Leftovers after a closing quote (Sonnet ended a line with `go.”,`): keep the sentence's own punctuation.
    return re.sub(r'(?<=[.!?])["“”{}\[\],;\s]+$', "", line).strip()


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
DIRECTOR_RECENT_LINES = 8  # ...and how many the program director sees, to vary angles and plan callbacks
OVER_A_AIM_S = 4  # hitting the post: talk over at least this much of the ending song, if the length allows


_WORD = re.compile(r"[a-z0-9']+")
QUOTE_WORDS = 4  # a drop-in line repeating this many words in a row from the lyrics is quoting them


def quotes_lyrics(line: str, lyrics_excerpt: str) -> bool:
    """Does [line] repeat [QUOTE_WORDS] or more words in a row from the lyrics in [lyrics_excerpt]?"""
    sung = set()
    for row in lyrics_excerpt.splitlines():
        m = re.match(r"\[\d+:[\d.]+\] (.*)", row.strip())
        if not m:
            continue
        words = _WORD.findall(m[1].lower())
        sung.update(tuple(words[i:i + QUOTE_WORDS]) for i in range(len(words) - QUOTE_WORDS + 1))
    words = _WORD.findall(line.lower())
    return any(tuple(words[i:i + QUOTE_WORDS]) in sung for i in range(len(words) - QUOTE_WORDS + 1))


_COMMON = set("the a an and or of to in on at for with is it it's its that this you your i i'm we so but just be "
              "are was up out all my me he she they his her them our as by from not no".split())


def repeated_phrases(lines: list[str], skip: str = "", n: int = 3, most: int = 6) -> list[str]:
    """Three-word phrases that turn up in two or more of [lines] (a host's verbal tics), leaving out phrases that
    are mostly common words or come from [skip] (the station name and taglines, which code asks for)."""
    skip_words = set(_WORD.findall(skip.lower()))
    seen: dict[tuple, int] = {}
    for line in lines:
        words = _WORD.findall(line.lower())
        for gram in {tuple(words[i:i + n]) for i in range(len(words) - n + 1)}:
            seen[gram] = seen.get(gram, 0) + 1
    out = []
    for gram, count in seen.items():
        if count < 2 or sum(w in _COMMON for w in gram) >= 2 or all(w in skip_words or w in _COMMON for w in gram):
            continue
        out.append(" ".join(gram))
    return sorted(out)[:most]


def length_guide(length: str) -> str:
    lo, hi = station.LENGTHS[length]
    w = station.WORDS_PER_SECOND
    return prompts.LENGTH_GUIDES[length].format(lo=lo, hi=hi, w_lo=lo * w, w_hi=hi * w)


DROP_IN_FIRST_S = 30  # a drop-in comes no earlier than this into the song (let it get going)
DROP_IN_END_S = 15  # ...and finishes at least this long before the end (the end is for talk breaks)
DROP_IN_PREP_S = 25  # default time to plan and voice a drop-in (the phone needs more)
# A drop-in in a song that also has a talk break or station ID at its end finishes at least this long before
# the end, clear of it (a talk break starts up to 25 s before the end, an outro entry up to 30 s).
DROP_IN_BEFORE_BREAK_S = 45


def drop_in_window(duration_s: float, progress_s: float, prep_s: float = DROP_IN_PREP_S,
                   before_break: bool = False) -> tuple[float, float]:
    """Where in the song a drop-in may go: anywhere from when it can be ready (and the song has got going)
    to DROP_IN_END_S before the end ([before_break]: DROP_IN_BEFORE_BREAK_S, clear of the song's ending)."""
    return (max(progress_s + prep_s, DROP_IN_FIRST_S),
            duration_s - (DROP_IN_BEFORE_BREAK_S if before_break else DROP_IN_END_S))


def outro_plan(length: str, tail_s: float, intro_s: float | None) -> tuple[str, float]:
    """A talk break that comes in as the singing ends, over the song's [tail_s] instrumental outro: the
    length to use and how long it should run. It aims to cover the outro and the next song's intro (landing on
    its vocals); a length too long for that comes down to one that fits, and one too short just stops sooner."""
    want = tail_s + (intro_s if intro_s is not None else 3)  # no intro: run a little into the next song
    order = list(station.LENGTHS)
    while station.LENGTHS[length][0] > want and order.index(length) > 0:
        length = order[order.index(length) - 1]
    lo, hi = station.LENGTHS[length]
    return length, min(max(want, lo), hi)


def post_total(length: str, intro_s: float) -> float | None:
    """Hitting the post: how long the whole talk break should run (over the end of this song + the next
    song's [intro_s]), within [length]'s range. None if the intro outlasts the break (he stops before the
    vocals and the intro plays on)."""
    lo, hi = station.LENGTHS[length]
    if intro_s > hi:
        return None
    return min(max(intro_s + OVER_A_AIM_S, lo), hi)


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
        # The listener's local time (the web demo's server runs on UTC; it sets this from the visitor's clock).
        self.now = datetime.now

    # ── Shared per-request instructions ──────────────────────────────────────

    def _time_instruction(self, on_air_in_s: float = 0.0) -> str:
        """[on_air_in_s]: how far from now the line will be heard, so a time check fits the moment it airs."""
        now = self.now() + timedelta(seconds=max(on_air_in_s, 0.0))
        if self.lines_said % station.TIME_CHECK_EVERY == 0:
            return prompts.TIME_CHECK.format(now=now, spoken=spoken_time(now), part_of_day=_part_of_day(now.hour))
        return prompts.PART_OF_DAY.format(now=now, part_of_day=_part_of_day(now.hour))

    def _station_id_instruction(self, length: str | None = None) -> str:
        """Real RJs drop the station name now and then, not every time; we pick which lines do."""
        if self.lines_said % station.STATION_ID_EVERY != 1 or length == "one_liner":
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

    def _shared(self, on_air_in_s: float = 0.0, length: str | None = None) -> list[str]:
        """Time and station instructions for the next thing he says (and count it)."""
        parts = [self._time_instruction(on_air_in_s), self._station_id_instruction(length)]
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
        recent = self.history[-RECENT_LINES:]
        parts = [prompts.RECENT_LINES.format(lines="\n".join(f"- {line}" for line in recent))]
        s = self.host.station
        repeated = repeated_phrases(recent, skip=" ".join([s.name, s.frequency_spoken, *s.taglines, self.host.rj_name]))
        if repeated:
            parts.append(prompts.AVOID_PHRASES.format(phrases=", ".join(f'"{p}"' for p in repeated)))
        return parts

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
                      borrowed: bool = False, lengths: dict[str, list[str]] | None = None,
                      song_shape: str | None = None, lyrics_from: float = 0.0,
                      entries: list[str] | None = None,
                      extra_ok: tuple[float, float] | None = None, angle_types: list[str] | None = None,
                      instrumental: str | None = None, next_instrumental: str | None = None) -> dict:
        """Ask Claude, as the station's program director, what this handover gets:
        {"choice": "straight" | "station_id" | "talk_break" | "drop_in", "length": "none" | "one_liner" | ...,
        "entry": "none" | "over_end" | "outro" | "cold", "angle": what the host talks about, "reason": ...}.

        [lyrics_excerpt]: the song's timed lyrics from [lyrics_from] seconds on (where a drop-in could go).
        [song_shape]: lyrics.shape() of the song. [entries]: the ways into a talk break that can be delivered
        (the caller corrects one that isn't). [extra_ok]: (earliest, latest) seconds when this song may also get
        a drop-in alongside a talk break
        or station ID ("also_drop_in", "drop_in_length", "drop_in_angle" in the reply).

        [bag]: what's left in the format clock's round (shown to Claude). [options]: the choices allowed
        (default: whatever is left in [bag], else all four). [borrowed]: none of [options] is left in the
        round, so this one comes from the next round. [lengths]: the lengths allowed per kind of moment
        (shown to Claude; the caller corrects a length that isn't allowed)."""
        s = self.host.station
        system = prompts.DIRECTOR_SYSTEM.format(station=s.name, frequency=s.frequency, format=s.format,
                                               rj_name=self.host.rj_name)
        duration = current["duration_ms"] / 1000
        now = self.now()
        parts = [prompts.DIRECTOR_NOW.format(now=now, part_of_day=_part_of_day(now.hour)),
                 prompts.DIRECTOR_CURRENT.format(current=_describe(current), duration=duration)]
        if song_shape:
            parts.append(prompts.DIRECTOR_SHAPE.format(shape=song_shape))
        if lyrics_excerpt:
            parts.append(prompts.DIRECTOR_LYRICS.format(start=lyrics.mmss(lyrics_from)[:-2], excerpt=lyrics_excerpt))
        elif instrumental:
            parts.append(prompts.DIRECTOR_INSTRUMENTAL.format(why=instrumental))
        else:
            parts.append(prompts.DIRECTOR_NO_LYRICS)
        if next_instrumental and (intro_s is None or intro_s < 1.5):
            intro = prompts.DIRECTOR_INTRO_INSTRUMENTAL.format(why=next_instrumental)
        elif not intro_known:
            intro = prompts.DIRECTOR_INTRO_UNKNOWN
        elif intro_s is None or intro_s < 1.5:
            intro = prompts.DIRECTOR_INTRO_NONE
        else:
            intro = prompts.DIRECTOR_INTRO.format(intro=intro_s)
        parts.append(prompts.DIRECTOR_NEXT.format(upcoming=_describe(upcoming), intro=intro))
        if ahead:
            parts.append(prompts.DIRECTOR_AHEAD.format(ahead="\n".join(ahead)))
        parts.append(prompts.DIRECTOR_HISTORY.format(history="\n".join(history)) if history else prompts.DIRECTOR_HISTORY_NONE)
        if self.history:
            said = "\n".join(f"- {line}" for line in self.history[-DIRECTOR_RECENT_LINES:])
            parts.append(prompts.DIRECTOR_RECENT_LINES.format(lines=said))
        if lengths:
            shown = []
            for kind in ("talk_break", "drop_in"):
                if lengths.get(kind) and (options is None or kind in options):
                    names = ", ".join(lengths[kind])
                    if kind == "talk_break" and "one_liner" not in lengths[kind]:
                        names += prompts.DIRECTOR_LONGER_DUE
                    elif kind == "talk_break" and "long" not in lengths[kind]:
                        names += prompts.DIRECTOR_NO_LONG
                    shown.append(f"{kind.replace('_', ' ')}: {names}")
            if shown:
                parts.append(prompts.DIRECTOR_LENGTHS.format(lengths="; ".join(shown)))
        schema = prompts.DIRECTOR_SCHEMA
        if angle_types:
            parts.append(prompts.DIRECTOR_ANGLE_TYPES.format(types=", ".join(angle_types)))
            for field in ("angle_type", "drop_in_angle_type"):
                schema = {**schema, "properties": {**schema["properties"],
                                                   field: {**schema["properties"][field], "enum": ["none", *angle_types]}}}
        if extra_ok:
            parts.append(prompts.DIRECTOR_EXTRA_OK.format(earliest=lyrics.mmss(extra_ok[0])[:-2],
                                                          latest=lyrics.mmss(extra_ok[1])[:-2]))
        if entries and (options is None or "talk_break" in options):
            parts.append(prompts.DIRECTOR_ENTRIES.format(entries=", ".join(entries)))
            schema = {**schema, "properties": {**schema["properties"],
                                               "entry": {**schema["properties"]["entry"], "enum": ["none", *entries]}}}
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
                     progress_s: float = 0.0, length: str = "short", angle: str | None = None,
                     window: tuple[float, float] | None = None, instrumental: str | None = None) -> dict:
        """Ask Claude whether and when to talk over the current song, and what to say.
        [lyrics_excerpt]: its timed lyrics, covering [window]. [progress_s]: where the song is now, so a time
        check fits when the drop-in airs. [length]: one of station.DROP_IN_LENGTHS. [angle]: the program
        director's idea for the line (else a topic from the host's rotation). [window]: (earliest, latest)
        seconds for the drop-in (default: drop_in_window).

        Returns {"moment", "reason", "drop_in", "moment_start_seconds", "moment_end_seconds",
        "start_seconds", "line"}.
        """
        duration = current["duration_ms"] / 1000
        topics = prompts.DROP_IN_TOPICS[self.host.key]
        topic = topics[self.lines_said % len(topics)]
        earliest, latest = window or drop_in_window(duration, progress_s)
        # The moment isn't picked yet: assume the middle of the window it'll be picked from.
        parts = [prompts.DROP_IN_GUIDE, *self._shared((earliest + latest) / 2 - progress_s, length)]
        parts.append(prompts.DROP_IN_SONG.format(current=_describe(current), duration=duration))
        if upcoming:
            parts.append(prompts.DROP_IN_UPCOMING.format(upcoming=_describe(upcoming)))
        if instrumental:  # no lyrics: any stretch once it has built up ([instrumental] says why we think so)
            parts.append(prompts.DROP_IN_INSTRUMENTAL.format(why=instrumental))
        else:
            parts.append(prompts.DROP_IN_LYRICS.format(excerpt=lyrics_excerpt))
        parts.append(prompts.DROP_IN_TIMING_RULES.format(earliest=earliest, latest=latest))
        parts.append(length_guide(length))
        if angle:
            parts.append(prompts.BRIEF_ANGLE.format(angle=angle))
        else:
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
        if plan["drop_in"] and quotes_lyrics(plan["line"], lyrics_excerpt):
            # It repeated the song's lyrics ("four scandalous in a row"-style lines): one rewrite.
            retry = self._ask(parts + [prompts.DROP_IN_NO_QUOTE.format(line=plan["line"])],
                              output_config={"effort": "medium",
                                             "format": {"type": "json_schema", "schema": prompts.DROP_IN_SCHEMA}},
                              max_tokens=4000)
            if retry.stop_reason != "refusal":
                plan = json.loads(next(b.text for b in retry.content if b.type == "text"))
                plan["line"] = _clean(plan["line"])
            if plan["drop_in"] and quotes_lyrics(plan["line"], lyrics_excerpt):
                plan.update(drop_in=False, reason="kept quoting the lyrics")
        # Claude once said yes with a moment past the window and the line "x": never voice that.
        if plan["drop_in"] and len(plan["line"].split()) < 3:
            plan.update(drop_in=False, reason=f"no usable line ({plan['line']!r})")
        elif plan["drop_in"] and not earliest - 5 <= plan["start_seconds"] <= latest:
            plan.update(drop_in=False, reason=f"picked {lyrics.mmss(plan['start_seconds'])}, outside the window")
        if plan["drop_in"] and plan["line"]:
            self.history.append(plan["line"])
        return plan

    # ── Switchover link ──────────────────────────────────────────────────────

    def write_link(self, ended: dict | None, upcoming: dict, intro_s: float | None = None,
                   length: str = "standard", angle: str | None = None, on_air_in_s: float = 0.0,
                   entry: str = "over_end", tail_s: float | None = None, next_instrumental: bool = False) -> str:
        """A switchover link, [length] long (station.LENGTHS). With [intro_s] (the next song's instrumental
        intro), it's sized to finish as the next song's vocals start (post_total). [angle]: the program
        director's idea for it. [on_air_in_s]: how far from now it'll be heard (for the time check).
        [entry]: where he comes in: "over_end" (the last few seconds of this song), "outro" (as the singing
        ends, over the [tail_s] instrumental outro; use the length from outro_plan) or "cold" (after the song
        has ended, music paused)."""
        parts = [prompts.SWITCHOVER_GUIDE, *self._shared(on_air_in_s, length), length_guide(length)]
        if entry == "cold":
            parts.append(prompts.SWITCHOVER_COLD)
        elif entry == "outro" and tail_s is not None:
            _, total = outro_plan(length, tail_s, intro_s)
            words = round(total * station.WORDS_PER_SECOND)
            if intro_s is not None and abs(total - (tail_s + intro_s)) < 1:
                parts.append(prompts.SWITCHOVER_OUTRO_POST.format(tail=tail_s, intro=intro_s, total=total, words=words))
            else:
                if total < tail_s:
                    then = prompts.OUTRO_THEN_SONG_PLAYS_ON
                elif intro_s is not None:
                    then = prompts.OUTRO_THEN_INTRO_PLAYS_ON.format(intro=intro_s)
                else:
                    then = prompts.OUTRO_THEN_NEXT_SONG
                parts.append(prompts.SWITCHOVER_OUTRO.format(tail=tail_s, then=then, total=total, words=words))
        elif next_instrumental:
            parts.append(prompts.SWITCHOVER_INTO_INSTRUMENTAL)
        elif intro_s is not None:
            total = post_total(length, intro_s)
            if total is None:
                parts.append(prompts.SWITCHOVER_INTRO_OUTLASTS.format(intro=intro_s))
            else:
                parts.append(prompts.SWITCHOVER_HIT_THE_POST.format(
                    intro=intro_s, total=total, words=round(total * station.WORDS_PER_SECOND)))
        if angle:
            parts.append(prompts.BRIEF_ANGLE.format(angle=angle))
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
