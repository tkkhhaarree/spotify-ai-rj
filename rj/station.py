"""How often the RJ brings things up, shared by every host (developer-side, not user settings).

Each host's own identity (name, station, frequency, taglines, idents) is in rj/hosts.py.
Mirrors the rates in android/.../rj/Station.kt.
"""

STATION_ID_EVERY = 3  # mention the station on about one link in this many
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
