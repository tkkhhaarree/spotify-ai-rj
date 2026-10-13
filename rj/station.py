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
