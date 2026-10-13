package com.example.spotifyrj.rj

/**
 * The fictional radio station the RJ hosts, and how often he brings it up.
 * Developer-side choices on purpose (not on the Settings screen). Mirrors rj/station.py.
 */
object Station {
    const val NAME = "Midnight Amp"
    const val FREQUENCY = "88.8 FM"
    const val FREQUENCY_SPOKEN = "eighty-eight point eight" // how the voice should say it
    const val FORMAT = "classic rock and rock 'n' roll from the 70s, 80s and 90s"
    val TAGLINES = listOf(
        "Loud after dark.",
        "The amps stay warm all night.",
        "Rock 'n' roll, after hours.",
    )

    /** Mention the station on about one link in this many. */
    const val STATION_ID_EVERY = 3

    /** Of those station mentions, use a tagline on one in this many. */
    const val TAGLINE_EVERY = 2

    /** Give the exact time on one link in this many (other links only get the part of day). */
    const val TIME_CHECK_EVERY = 6
}
