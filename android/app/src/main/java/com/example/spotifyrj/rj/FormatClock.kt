package com.example.spotifyrj.rj

/** What a song's ending gets. */
enum class Moment(val label: String) {
    STRAIGHT("straight into the next song"),
    STATION_ID("station ID"),
    TALK_BREAK("talk break"),
    DROP_IN("drop-in"),
}

/**
 * Decides what kind of moment each song ending gets, following [Station.FORMAT_MIX]. Port of
 * rj/format_clock.py: a shuffle bag (fill it with the mix, draw in random order, refill when
 * empty), so every 10 songs get exactly the mix with no long streaks.
 */
class FormatClock(private val mix: Map<Moment, Int> = Station.FORMAT_MIX) {
    private val bag = ArrayDeque<Moment>()

    fun next(): Moment {
        if (bag.isEmpty()) {
            bag.addAll(mix.flatMap { (moment, count) -> List(count) { moment } }.shuffled())
        }
        return bag.removeLast()
    }
}
