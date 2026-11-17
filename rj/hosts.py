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
    model: str  # Claude model that writes this host's lines
    station: Station
    # Pet names for the listener ("babe", "darling"...): allowed on one line in this many (0 = not
    # managed), and even then only if it really adds something. Left to themselves, chatty hosts use
    # one in every line.
    pet_name_every: int = 0
    # Swearing allowed on one line in this many (the rest are told not to); 0 = not rationed: the
    # personality decides (Big Smoke).
    swear_every: int = 5


def _env(host: str, name: str, default: str) -> str:
    """A host's setting from .env, e.g. RJ_POP_VOICE_SPEED."""
    return os.environ.get(f"RJ_{host.upper()}_{name}", default)


def _model(host: str) -> str:
    """RJ_<HOST>_MODEL if set, else RJ_MODEL, else Sonnet."""
    return _env(host, "MODEL", os.environ.get("RJ_MODEL", "claude-sonnet-5-5"))


def _idents(name: str, spoken: str, t: tuple[str, ...], lines: list[str]) -> tuple[str, ...]:
    return tuple(line.format(name=name, freq=spoken, t0=t[0], t1=t[1], t2=t[2]) for line in lines)


_ROCK_TAGLINES = ("Loud after dark.", "The amps stay warm all night.", "Rock 'n' roll, after hours.")
_HIPHOP_TAGLINES = ("Low and slow, all night long.", "West Coast to the bone.", "Keep it locked, keep it low.")
_POP_TAGLINES = ("After-hours pop.", "The night's still young.", "Pop for the after party.")

HOSTS = {
    # Voice, speed, pitch and model come from .env (RJ_ROCK_* / RJ_POP_*, RJ_MODEL); the values here are defaults.
    # Michael's voice: the late-night rock host.
    "rock": Host(
        key="rock",
        rj_name="RJ Mike",
        voice=_env("rock", "VOICE", "am_michael"),
        voice_speed=float(_env("rock", "VOICE_SPEED", "1.20")),
        voice_pitch=float(_env("rock", "VOICE_PITCH", "1.0")),
        model=_model("rock"),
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
                "It's Mike, and you're on {name}, {freq}, keeping the night loud, one song at a time.",
            ]),
        ),
    ),
    # The late-night pop host: bubbly, flirty, funny (inspired by the vibe of GTA V's Non-Stop-Pop
    # host; an original character and voice).
    "pop": Host(
        key="pop",
        rj_name="Roxy",
        # Defaults: bf_isabella (British; carries over music better than af_bella +8%, tried first),
        # 1.08x (1.12 felt rushed), +4% pitch.
        voice=_env("pop", "VOICE", "bf_isabella"),
        voice_speed=float(_env("pop", "VOICE_SPEED", "1.08")),
        voice_pitch=float(_env("pop", "VOICE_PITCH", "1.04")),
        model=_model("pop"),
        station=Station(
            name="Neon",
            frequency="101.5 FM",
            frequency_spoken="one-oh-one point five",
            format="pop hits, from the big 2000s anthems to today's chart-toppers",
            taglines=_POP_TAGLINES,
            idents=_idents("Neon", "one-oh-one point five", _POP_TAGLINES, [
                "You're tuned in to {name}, {freq}. {t0}",
                "It's Roxy, and you're on {name}, {freq}. {t1}",
                "Stay right there. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Don't you dare touch that dial.",
                "Still up? Good. Me too. You're on {name}, {freq}.",
                "This is {name}, {freq}, keeping your night sparkly, one song at a time.",
            ]),
        ),
        pet_name_every=6,  # kept rare on purpose (user): one line in 6 at most
    ),
    # The West Coast hip hop host (user's pick of name; a GTA San Andreas homage, personal use only).
    # Deep Adam, 10% deeper, 1.12x (user's audition pick).
    "hiphop": Host(
        key="hiphop",
        rj_name="Big Smoke",
        voice=_env("hiphop", "VOICE", "am_adam"),
        voice_speed=float(_env("hiphop", "VOICE_SPEED", "1.12")),
        voice_pitch=float(_env("hiphop", "VOICE_PITCH", "0.90")),
        model=_model("hiphop"),
        station=Station(
            name="Lowrider",
            frequency="104.7 FM",
            frequency_spoken="one-oh-four point seven",
            format="West Coast hip hop, from the old-school classics and G-funk to today's West Coast",
            taglines=_HIPHOP_TAGLINES,
            idents=_idents("Lowrider", "one-oh-four point seven", _HIPHOP_TAGLINES, [
                "You're locked in to {name}, {freq}. {t0}",
                "It's your boy Big Smoke, and you're rolling with {name}, {freq}. {t1}",
                "Lean back and ride with it. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Don't touch that dial.",
                "Still cruising? Me too. You're on {name}, {freq}.",
                "This is {name}, {freq}, keeping it West Coast, one classic at a time.",
            ]),
        ),
        swear_every=0,  # no rationing (user): swears as freely as his style calls for
    ),
}


def get(key: str | None = None) -> Host:
    """The host for this show: the given key, else RJ_HOST from .env, else the rock host."""
    key = key or os.environ.get("RJ_HOST", "rock")
    if key not in HOSTS:
        raise SystemExit(f"Unknown host '{key}'. Choose one of: {', '.join(HOSTS)}")
    return HOSTS[key]
