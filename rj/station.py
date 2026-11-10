"""How often the RJ brings things up, shared by every host (developer-side, not user settings).

Each host's own identity (name, station, frequency, taglines, idents) is in rj/hosts.py.
Mirrors the rates in android/.../rj/Station.kt.
"""

STATION_ID_EVERY = 5  # mention the station on about one link in this many (3 was too often with idents too)
# (one-liners never get one: no room)
TAGLINE_EVERY = 2  # of those station mentions, use a tagline on one in this many
TIME_CHECK_EVERY = 6  # give the exact time on one link in this many
SWEAR_EVERY = 5  # one line in this many may have a (mild-to-moderate) swear word; the rest are told not to

# What happens at the end of each song (the "format clock"), as counts out of 10. Dealt from a
# shuffled bag, so every 10 songs get exactly this mix without long streaks of one kind.
# Of the station IDs, one in this many is a full jingle (audio/jingles/, made by jingle.py) instead of
# a spoken ident, if the station has jingles.
JINGLE_EVERY = 2

FORMAT_MIX = {
    "straight": 2,  # straight into the next song, no talk
    "station_id": 2,  # a short pre-voiced station ident as one song hands over to the next
    "talk_break": 3,  # RJ talks over the ending and the next song's intro, ending as its vocals start
    "drop_in": 3,  # RJ talks over a closing hook (falls back to a talk break if there's no good spot)
}

# How long the RJ talks, in seconds when spoken (min, max). The program director picks one per break;
# without the director, it's a weighted random pick (LENGTH_WEIGHTS). 25 s is the ceiling (user: longer
# breaks drag).
LENGTHS = {
    "one_liner": (3, 6),  # a single quip or punchline
    "short": (7, 12),
    "standard": (13, 19),
    "long": (20, 25),  # a little story or rant with a payoff
}
WORDS_PER_SECOND = 3  # roughly, for the voices we use
# A drop-in talks over a hook near the end of a song, so it's never more than short.
DROP_IN_LENGTHS = ("one_liner", "short")
# At most one long break in this many handovers (left free, the director talks long and often).
LONG_EVERY = 8
# After this many talk breaks in a row that are one-liners or short, the next one is standard or long (left
# free, the director picked 12 short ones in a row).
SHORT_RUN_MAX = 3
# Without the director: how often each length comes up.
LENGTH_WEIGHTS = {
    "talk_break": {"one_liner": 2, "short": 3, "standard": 3, "long": 1},
    "drop_in": {"one_liner": 1, "short": 2},
}
