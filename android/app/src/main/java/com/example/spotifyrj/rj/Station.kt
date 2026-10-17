package com.example.spotifyrj.rj

/**
 * How often an RJ brings up the station, and the format clock. Shared by every host; each host's
 * own station (name, frequency, taglines, idents) is in [Hosts]. Developer-side choices on purpose
 * (not on the Settings screen). Mirrors rj/station.py.
 */
object Station {
    /** Mention the station on about one line in this many. */
    const val STATION_ID_EVERY = 3

    /** Of those station mentions, use a tagline on one in this many. */
    const val TAGLINE_EVERY = 2

    /** Of the station IDs, one in this many is a full jingle (assets/jingles/) instead of a spoken ident. */
    const val JINGLE_EVERY = 2

    /** Give the exact time on one line in this many (other lines only get the part of day). */
    const val TIME_CHECK_EVERY = 6

    /** One line in this many may have a (mild-to-moderate) swear word; the rest are told not to. */
    const val SWEAR_EVERY = 5

    /** A news bulletin about once every this many songs (prepared a full song ahead; see [News]). */
    const val NEWS_EVERY = 10

    /**
     * What happens at the end of each song (the "format clock"), as counts out of 10. Dealt from a
     * shuffled bag, so every 10 songs get exactly this mix without long streaks of one kind.
     */
    val FORMAT_MIX = mapOf(
        Moment.STRAIGHT to 2, // straight into the next song, no talk
        Moment.STATION_ID to 2, // a short pre-voiced station ident as one song hands over to the next
        Moment.TALK_BREAK to 3, // RJ talks over the ending and the next song's intro, ending as its vocals start
        Moment.DROP_IN to 3, // RJ talks over a closing hook (falls back to a talk break if there's no good spot)
    )

}
