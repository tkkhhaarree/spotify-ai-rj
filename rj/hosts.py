"""The RJs and their stations. Pick one per show (`--host rock|pop`, or RJ_HOST in .env).

Each host has a voice (Kokoro blend, speed, pitch) and a station (name, frequency, format,
taglines, pre-voiced idents). Their personalities are prompt text, so they live in
rj/prompts.py (PERSONALITIES). Shared developer-side rates (how often station IDs and time
checks come up, the format mix) are in rj/station.py.
"""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()  # the rock host's voice settings come from .env


@dataclass(frozen=True)
class Station:
    name: str
    frequency: str  # as written, e.g. "98.8 FM"
    frequency_spoken: str  # how the voice should say it
    format: str  # what the station plays (for the persona)
    taglines: tuple[str, ...]
    idents: tuple[str, ...]  # short pre-voiced station IDs, rotated


@dataclass(frozen=True)
class Host:
    key: str  # "rock", "pop"
    rj_name: str
    voice: str  # Kokoro voice or blend, e.g. "am_michael" or "bf_emma:60,af_bella:40"
    voice_speed: float
    voice_pitch: float  # > 1 brighter, < 1 deeper
    station: Station
    # Pet names for the listener ("babe", "darling"...): allowed on one line in this many (0 = not
    # managed). Left to themselves, chatty hosts use one in every line.
    pet_name_every: int = 0


def _idents(name: str, spoken: str, t: tuple[str, ...], lines: list[str]) -> tuple[str, ...]:
    return tuple(line.format(name=name, freq=spoken, t0=t[0], t1=t[1], t2=t[2]) for line in lines)


_ROCK_TAGLINES = ("Loud after dark.", "The amps stay warm all night.", "Rock 'n' roll, after hours.")
_POP_TAGLINES = ("After-hours pop.", "The night's still young, babe.", "Pop for the after party.")

HOSTS = {
    # Michael's voice: the late-night rock host.
    "rock": Host(
        key="rock",
        rj_name="RJ Nova",
        voice=os.environ.get("RJ_VOICE", "am_michael"),
        voice_speed=float(os.environ.get("RJ_VOICE_SPEED", "1.18")),
        voice_pitch=float(os.environ.get("RJ_VOICE_PITCH", "1.0")),
        station=Station(
            name="Midnight Amp",
            frequency="98.8 FM",
            frequency_spoken="ninety-eight point eight",
            format="classic rock and rock 'n' roll from the 70s, 80s and 90s",
            taglines=_ROCK_TAGLINES,
            idents=_idents("Midnight Amp", "ninety-eight point eight", _ROCK_TAGLINES, [
                "You're tuned in to {name}, {freq}. {t0}",
                "You're listening to {name}, {freq} FM. {t1}",
                "Stay right where you are. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Keep it right here.",
                "Still with us? Good. You're on {name}, {freq}. {t0}",
                "This is {name}, {freq}, keeping the night loud, one song at a time.",
            ]),
        ),
    ),
    # The late-night pop host: bubbly, flirty, funny (inspired by the vibe of GTA V's Non-Stop-Pop
    # host; an original character and voice).
    "pop": Host(
        key="pop",
        rj_name="Roxy",
        voice="bf_isabella",  # British; carries over music better than af_bella (+8%), which was tried first
        voice_speed=1.08,  # 1.12 felt a touch rushed for her
        voice_pitch=1.04,
        station=Station(
            name="Neon",
            frequency="101.5 FM",
            frequency_spoken="one-oh-one point five",
            format="pop hits, from the big 2000s anthems to today's chart-toppers",
            taglines=_POP_TAGLINES,
            idents=_idents("Neon", "one-oh-one point five", _POP_TAGLINES, [
                "You're tuned in to {name}, {freq}. {t0}",
                "It's Roxy, and you're on {name}, {freq}. {t1}",
                "Stay right there, gorgeous. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Don't you dare touch that dial.",
                "Still up? Good. Me too. You're on {name}, {freq}.",
                "This is {name}, {freq}, keeping your night sparkly, one song at a time.",
            ]),
        ),
        pet_name_every=2,
    ),
}


def get(key: str | None = None) -> Host:
    """The host for this show: the given key, else RJ_HOST from .env, else the rock host."""
    key = key or os.environ.get("RJ_HOST", "rock")
    if key not in HOSTS:
        raise SystemExit(f"Unknown host '{key}'. Choose one of: {', '.join(HOSTS)}")
    return HOSTS[key]
