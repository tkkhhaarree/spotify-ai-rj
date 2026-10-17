package com.example.spotifyrj.rj

/** What a song's ending gets. */
enum class Moment(val label: String) {
    STRAIGHT("straight into the next song"),
    STATION_ID("station ID"),
    TALK_BREAK("talk break"),
    DROP_IN("drop-in"),
    NEWS("news bulletin"), // not in the format clock: scheduled about once every Station.NEWS_EVERY songs
}

/**
 * Decides what kind of moment each song ending gets, following [Station.FORMAT_MIX]. Port of
 * rj/format_clock.py: a shuffle bag (fill it with the mix, draw in random order, refill when
 * empty), so every 10 songs get exactly the mix with no long streaks.
 */
class FormatClock(private val mix: Map<Moment, Int> = Station.FORMAT_MIX) {
    private val bag = ArrayDeque<Moment>()

    private fun refill() {
        if (bag.isEmpty()) bag.addAll(mix.flatMap { (moment, count) -> List(count) { moment } }.shuffled())
    }

    fun next(): Moment {
        refill()
        return bag.removeLast()
    }

    /** What's left in this round (a fresh round if it's used up). */
    fun remaining(): Map<Moment, Int> {
        refill()
        return mix.keys.associateWith { m -> bag.count { it == m } }
    }

    /** Use up one [moment] from this round (program director mode). Not in the round = borrowed: nothing used. */
    fun take(moment: Moment) {
        refill()
        bag.remove(moment)
    }
}
