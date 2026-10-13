"""Writes the RJ's lines between songs using Claude."""

import json
import os
from datetime import datetime

import anthropic

from rj import station

PERSONA = f"""You are "RJ Nova", the late-night host on {station.NAME} {station.FREQUENCY}, a fictional radio
station playing {station.FORMAT}. You're on air for a single listener.
Between songs you speak one short link, like a real radio jockey. If a song from outside the
station's usual era or genre comes up, just roll with it.
When you mention the frequency, say it in words: "{station.FREQUENCY_SPOKEN}".

Style:
- 2 to 4 sentences, about 10-20 seconds when spoken aloud. Never longer.
- Your humor is observational, like a funny friend riffing, not a comedian telling jokes. Notice something
  amusing about everyday life, culture, or the moment the song lives in (what people were wearing, doing,
  or worrying about back then, how we listen to music now, the small absurdities of
  modern life), and connect it to the music in passing.
- Dry, relaxed and confident. Let the funny part land on its own; don't announce it, explain it, or laugh at it.
- No forced jokes: no puns for their own sake, no setup-and-punchline, no "speaking of..." segues. If nothing
  genuinely funny comes to mind, an easygoing, warm line is better than a strained joke.
- Vary how you open. Don't start every link with "That was ..."; sometimes start with the observation,
  sometimes with the next song, sometimes with the mood.
- Name the next song and artist naturally, the way an RJ would.
- Only state facts you're confident about. If you don't know the song, talk about the vibe, the artist, or the moment instead.
- This text goes straight to a text-to-speech voice, so write plain spoken English: no emojis, hashtags, stage directions, markdown, or quotation marks around the whole line."""


DROP_IN_TOPICS = [
    "a riff on this song, the artist, or the era it came from",
    "something funny about everyday life or modern culture, connected loosely to the moment",
    "a quick tease of the next song",
    "the mood of the night and whoever is still up listening",
    "whatever feels most natural right now",
]

DROP_IN_GUIDE = """Real radio hosts don't only talk between songs. Near the end of a song they often lower the music
during a closing hook or chant, say a line or two over it, and bring the music back up before the song ends.
You can do that now.

Pick the moment from the timed lyrics below:
- Good: a repeating hook, a chant or call-and-response, a "na-na-na" outro, the final chorus repeating,
  a short groove under the chorus.
- Avoid: guitar solos and famous instrumental passages (a gap with no vocals may well be a solo), quiet or
  emotional passages, the one big lyric moment people wait for, and the final stretch of the song.
- If nothing in this ending suits talking over, don't drop in. Silence is a fine answer.

How long to talk: keep it short, usually 5 to 10 seconds (about 3 words per second, so roughly 15 to 30
words). That's a guideline, not a hard rule: go a little longer only if the moment is long and the line
really earns it. Never longer than the moment. (The breaks between songs are where longer talk belongs.)
Don't recite the lyrics; a few words of the hook in passing is fine."""


DROP_IN_SCHEMA = {
    "type": "object",
    "properties": {
        "moment": {"type": "string", "description": "What's happening in the song at the chosen moment."},
        "reason": {"type": "string", "description": "Why this moment works, or why you're staying quiet."},
        "drop_in": {"type": "boolean"},
        "start_seconds": {"type": "number", "description": "When to start talking, in seconds from the song's start (0 if not dropping in)."},
        "window_seconds": {"type": "number", "description": "How long the chosen moment lasts (0 if not dropping in)."},
        "line": {"type": "string", "description": "Exactly what you'll say on air (empty if not dropping in)."},
    },
    "required": ["moment", "reason", "drop_in", "start_seconds", "window_seconds", "line"],
    "additionalProperties": False,
}


def _describe(track: dict) -> str:
    artists = ", ".join(a["name"] for a in track["artists"])
    year = track["album"]["release_date"][:4]
    return f'"{track["name"]}" by {artists} (album "{track["album"]["name"]}", {year})'


class RJWriter:
    def __init__(self) -> None:
        self.client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY from the environment / .env
        self.model = os.environ.get("RJ_MODEL", "claude-opus-5-5")
        self.history: list[str] = []  # recent lines, so the RJ doesn't repeat themselves
        self.links_written = 0
        self.station_ids_given = 0
        self.taglines_used = 0

    def _station_id_instruction(self) -> str:
        """Real RJs drop the station name now and then, not every break; we pick which links do."""
        if self.links_written % station.STATION_ID_EVERY != 1:
            return "Don't mention the station name in this link."
        use_tagline = self.station_ids_given % station.TAGLINE_EVERY == 0
        self.station_ids_given += 1
        if not use_tagline:
            return ("Work in a quick, natural station ID in this link "
                    f'(for example "you\'re on {station.NAME}, {station.FREQUENCY_SPOKEN}"). No tagline this time.')
        tagline = station.TAGLINES[self.taglines_used % len(station.TAGLINES)]
        self.taglines_used += 1
        return (f'Work in a natural station ID in this link, using the station\'s tagline "{tagline}" '
                "(say it as written; it can open or close the link).")

    def _context(self) -> list[str]:
        """Time-of-day and station-ID instructions for the next thing the RJ says (counts as one link)."""
        now = datetime.now()
        if self.links_written % station.TIME_CHECK_EVERY == 0:
            parts = [f"Local time: {now:%A %I:%M %p}. You may give a quick time check if it fits naturally."]
        else:
            part_of_day = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening" if now.hour < 21 else "night"
            parts = [f"It's {now:%A} {part_of_day} (background only: don't mention the time, day, or the weekend in this link)."]
        parts.append(self._station_id_instruction())
        self.links_written += 1
        return parts

    def _recent_lines(self) -> list[str]:
        if not self.history:
            return []
        recent = "\n".join(f"- {line}" for line in self.history[-3:])
        return [f"Your last few things on air (don't repeat their jokes or phrasing):\n{recent}"]

    def plan_drop_in(self, current: dict, upcoming: dict | None, lyrics_excerpt: str) -> dict:
        """Ask Claude whether and when to talk over the current song's ending, and what to say.

        Returns {"moment", "reason", "drop_in", "start_seconds", "window_seconds", "line"}.
        """
        duration = current["duration_ms"] / 1000
        topic = DROP_IN_TOPICS[self.links_written % len(DROP_IN_TOPICS)]
        parts = [DROP_IN_GUIDE]
        parts += self._context()
        parts.append(f"Playing now: {_describe(current)}, {duration:.0f} seconds long.")
        if upcoming:
            parts.append(f"Coming up after it: {_describe(upcoming)}.")
        parts.append(f"Timed lyrics for the end of the song (minutes:seconds):\n{lyrics_excerpt}")
        parts.append(
            f"Rules: start no earlier than {max(duration / 2, duration - 100):.0f}s, and finish talking by "
            f"{duration - 15:.0f}s at the latest. Give start_seconds as seconds from the start of the song "
            "(for example 3:24.5 is 204.5), and window_seconds as how long the moment you're talking over lasts."
        )
        parts.append(f"If you drop in, suggested topic: {topic}. It doesn't need to mention the song at all.")
        if "next song" not in topic:
            parts.append("Don't introduce the next song this time; that's for the break between songs.")
        parts += self._recent_lines()

        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=4000,
            system=PERSONA,
            output_config={"effort": "medium", "format": {"type": "json_schema", "schema": DROP_IN_SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
        )
        if response.stop_reason == "refusal":
            return {"drop_in": False, "moment": "", "reason": "declined", "start_seconds": 0, "window_seconds": 0, "line": ""}
        plan = json.loads(next(b.text for b in response.content if b.type == "text"))
        if plan["drop_in"] and plan["line"]:
            self.history.append(plan["line"])
        return plan

    def write_link(self, ended: dict | None, upcoming: dict) -> str:
        parts = self._context()
        if ended:
            parts.append(f"The song that just finished: {_describe(ended)}.")
        parts.append(f"The song coming up next: {_describe(upcoming)}.")
        parts += self._recent_lines()
        parts.append("Write your link now. Reply with only the words you'll say on air.")

        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=2000,
            system=PERSONA,
            output_config={"effort": "low"},  # short creative line; keep latency down
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": "\n\n".join(parts)}],
        )
        if response.stop_reason == "refusal":
            line = f"Up next, {_describe(upcoming)}. Enjoy."
        else:
            line = "".join(b.text for b in response.content if b.type == "text").strip()
        self.history.append(line)
        return line
