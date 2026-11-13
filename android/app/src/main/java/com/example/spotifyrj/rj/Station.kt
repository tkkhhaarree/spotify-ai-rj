package com.example.spotifyrj.rj

/**
 * How often an RJ brings up the station, and the format clock. Shared by every host; each host's
 * own station (name, frequency, taglines, idents) is in [Hosts]. Developer-side choices on purpose
 * (not on the Settings screen). Mirrors rj/station.py.
 */
object Station {
    /** Mention the station on about one line in this many (3 was too often with idents too; never in a one-liner). */
    const val STATION_ID_EVERY = 5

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

    /**
     * How long the RJ talks, in seconds when spoken (min to max). The program director picks one per break;
     * without it, a weighted random pick ([LENGTH_WEIGHTS]). 25 s is the ceiling (longer breaks drag).
     */
    val LENGTHS = linkedMapOf(
        "one_liner" to (3 to 6), // a single quip or punchline
        "short" to (7 to 12),
        "standard" to (13 to 19),
        "long" to (20 to 25), // a little story or rant with a payoff
    )
    const val WORDS_PER_SECOND = 3 // roughly, for the voices we use

    /** A drop-in talks over a hook, so it's never more than short. */
    val DROP_IN_LENGTHS = listOf("one_liner", "short")

    /** At most one long break in this many handovers (left free, the director talks long and often). */
    const val LONG_EVERY = 8

    /** After this many talk breaks in a row that are one-liners or short, the next is standard or long. */
    const val SHORT_RUN_MAX = 3

    /** Without the director: how often each length comes up. */
    val LENGTH_WEIGHTS = mapOf(
        Moment.TALK_BREAK to mapOf("one_liner" to 2, "short" to 3, "standard" to 3, "long" to 1),
        Moment.DROP_IN to mapOf("one_liner" to 1, "short" to 2),
    )
}
