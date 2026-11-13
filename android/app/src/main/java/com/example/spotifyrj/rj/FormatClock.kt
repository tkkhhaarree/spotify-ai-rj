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

/** A second moment in a song: a drop-in earlier in it, as well as its talk break or station ID. */
data class Extra(val length: String, val angle: String?)

/**
 * What a song gets (from the program director, or the format clock): the moment, how long the RJ talks
 * ([Station.LENGTHS]; null = no talk), what about ([angle]; null = the host's own idea), where a talk break
 * comes in ([entry]: "over_end", "outro" or "cold"), how long the song plays after an outro entry comes in
 * ([outroS]), and an optional second moment ([extra]). Port of the PC's brief dict.
 */
data class Brief(
    val kind: Moment,
    val length: String?,
    val angle: String? = null,
    val entry: String? = if (kind == Moment.TALK_BREAK) "over_end" else null,
    val outroS: Double? = null,
    val extra: Extra? = null,
    val why: String? = null,
    val angleTypes: List<String> = emptyList(), // the kinds of angle used (fact, story, title_play...)
)

/**
 * How long each break may be (port of format_clock.Lengths). Code decides what's allowed: drop-ins are never
 * more than short; one long break in [Station.LONG_EVERY] handovers; after [Station.SHORT_RUN_MAX] quick talk
 * breaks, a longer one. The director picks from that, or [pick] does when it's off.
 */
class Lengths {
    private var sinceLong = Station.LONG_EVERY // handovers since the last long break (a long one may come first)
    private var shortRun = 0 // talk breaks in a row that were one-liners or short

    @Synchronized
    fun allowed(kind: Moment): List<String> = when (kind) {
        Moment.DROP_IN -> Station.DROP_IN_LENGTHS
        Moment.TALK_BREAK -> {
            var allowed = Station.LENGTHS.keys.filter { it != "long" || sinceLong >= Station.LONG_EVERY }
            if (shortRun >= Station.SHORT_RUN_MAX) allowed = allowed.filter { it == "standard" || it == "long" }
            allowed
        }
        else -> emptyList()
    }

    /** [length] if it's allowed for [kind], else the nearest allowed one below it (null if [kind] has no talk). */
    fun fit(kind: Moment, length: String?): String? {
        val allowed = allowed(kind)
        if (allowed.isEmpty()) return null
        val order = Station.LENGTHS.keys.toList()
        if (length !in order) return if ("short" in allowed) "short" else allowed[0]
        for (k in order.subList(0, order.indexOf(length) + 1).reversed()) if (k in allowed) return k
        return allowed[0]
    }

    /** A weighted random length for [kind] (format clock mode, no director). */
    fun pick(kind: Moment): String? {
        val allowed = allowed(kind)
        if (allowed.isEmpty()) return null
        val weights = Station.LENGTH_WEIGHTS.getValue(kind)
        var r = Math.random() * allowed.sumOf { weights[it] ?: 0 }
        for (k in allowed) {
            r -= weights[k] ?: 0
            if (r < 0) return k
        }
        return allowed.last()
    }

    /** Count one handover with this length (null = no talk). */
    @Synchronized
    fun note(length: String?, kind: Moment) {
        sinceLong = if (length == "long") 0 else sinceLong + 1
        if (kind == Moment.TALK_BREAK) shortRun = if (length == "standard" || length == "long") 0 else shortRun + 1
    }
}
