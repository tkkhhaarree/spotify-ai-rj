package com.example.spotifyrj.rj

/**
 * The fictional radio station the RJ hosts, and how often he brings it up.
 * Developer-side choices on purpose (not on the Settings screen). Mirrors rj/station.py.
 */
object Station {
    const val NAME = "Midnight Amp"
    const val FREQUENCY = "98.8 FM"
    const val FREQUENCY_SPOKEN = "ninety-eight point eight" // how the voice should say it
    const val FORMAT = "classic rock and rock 'n' roll from the 70s, 80s and 90s"
    val TAGLINES = listOf(
        "Loud after dark.",
        "The amps stay warm all night.",
        "Rock 'n' roll, after hours.",
    )

    /** Mention the station on about one line in this many. */
    const val STATION_ID_EVERY = 3

    /** Of those station mentions, use a tagline on one in this many. */
    const val TAGLINE_EVERY = 2

    /** Give the exact time on one line in this many (other lines only get the part of day). */
    const val TIME_CHECK_EVERY = 6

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
     * Station idents, voiced once and kept on the phone (see [RJVoice.synthCached]), then rotated.
     * Each is a short "you're listening to" style line plus the name, frequency and (usually) a
     * tagline: about 4-6 seconds spoken.
     */
    val IDENTS = listOf(
        "You're tuned in to $NAME, $FREQUENCY_SPOKEN. ${TAGLINES[0]}",
        "You're listening to $NAME, $FREQUENCY_SPOKEN FM. ${TAGLINES[1]}",
        "Stay right where you are. This is $NAME, $FREQUENCY_SPOKEN.",
        "$NAME, $FREQUENCY_SPOKEN. ${TAGLINES[2]} Keep it right here.",
        "Still with us? Good. You're on $NAME, $FREQUENCY_SPOKEN. ${TAGLINES[0]}",
        "It's Mike, and you're on $NAME, $FREQUENCY_SPOKEN, keeping the night loud, one song at a time.",
    )
}
