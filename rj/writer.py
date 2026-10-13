"""Writes the RJ's lines between songs using Claude."""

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

    def write_link(self, ended: dict | None, upcoming: dict) -> str:
        now = datetime.now()
        if self.links_written % station.TIME_CHECK_EVERY == 0:
            parts = [f"Local time: {now:%A %I:%M %p}. You may give a quick time check if it fits naturally."]
        else:
            part_of_day = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening" if now.hour < 21 else "night"
            parts = [f"It's {now:%A} {part_of_day} (background only: don't mention the time, day, or the weekend in this link)."]
        parts.append(self._station_id_instruction())
        self.links_written += 1
        if ended:
            parts.append(f"The song that just finished: {_describe(ended)}.")
        parts.append(f"The song coming up next: {_describe(upcoming)}.")
        if self.history:
            recent = "\n".join(f"- {line}" for line in self.history[-3:])
            parts.append(f"Your last few links (don't repeat their jokes or phrasing):\n{recent}")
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
