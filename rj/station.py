"""The fictional radio station the RJ hosts, and how often he brings it up.

Developer-side choices on purpose (not user settings). Mirrors android/.../rj/Station.kt.
"""

NAME = "Midnight Amp"
FREQUENCY = "98.8 FM"
FREQUENCY_SPOKEN = "ninety-eight point eight"  # how the voice should say it
FORMAT = "classic rock and rock 'n' roll from the 70s, 80s and 90s"
TAGLINES = [
    "Loud after dark.",
    "The amps stay warm all night.",
    "Rock 'n' roll, after hours.",
]

STATION_ID_EVERY = 3  # mention the station on about one link in this many
TAGLINE_EVERY = 2  # of those station mentions, use a tagline on one in this many
TIME_CHECK_EVERY = 6  # give the exact time on one link in this many

# What happens at the end of each song (the "format clock"), as counts out of 10. Dealt from a
# shuffled bag, so every 10 songs get exactly this mix without long streaks of one kind.
FORMAT_MIX = {
    "straight": 2,  # straight into the next song, no talk
    "station_id": 2,  # a short pre-voiced station ident as one song hands over to the next
    "talk_break": 3,  # RJ talks over the ending and the next song's intro, ending as its vocals start
    "drop_in": 3,  # RJ talks over a closing hook (falls back to a talk break if there's no good spot)
}

# Station idents, voiced once at startup and rotated. Each is a short "you're listening to"
# style line plus the name, frequency and (usually) a tagline: about 4-6 seconds spoken.
IDENTS = [
    f"You're tuned in to {NAME}, {FREQUENCY_SPOKEN}. {TAGLINES[0]}",
    f"You're listening to {NAME}, {FREQUENCY_SPOKEN} FM. {TAGLINES[1]}",
    f"Stay right where you are. This is {NAME}, {FREQUENCY_SPOKEN}.",
    f"{NAME}, {FREQUENCY_SPOKEN}. {TAGLINES[2]} Keep it right here.",
    f"Still with us? Good. You're on {NAME}, {FREQUENCY_SPOKEN}. {TAGLINES[0]}",
    f"This is {NAME}, {FREQUENCY_SPOKEN}, keeping the night loud, one song at a time.",
]
