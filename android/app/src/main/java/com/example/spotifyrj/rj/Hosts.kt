package com.example.spotifyrj.rj

import com.example.spotifyrj.BuildConfig

/** A fictional station: what it's called, how the voice says its frequency, and what it plays. */
data class StationInfo(
    val name: String,
    val frequency: String, // as written, e.g. "98.8 FM"
    val frequencySpoken: String, // how the voice should say it
    val format: String, // what the station plays (for the persona)
    val taglines: List<String>,
    val idents: List<String>, // short pre-voiced station IDs, rotated
)

/**
 * An RJ: name, Kokoro voice and station. Their personalities are prompt text, in
 * [Prompts.PERSONALITIES]. Mirrors rj/hosts.py. Pick one in Settings; it applies from the next show.
 */
data class Host(
    val key: String, // "rock", "pop"
    val rjName: String,
    val speaker: Int, // Kokoro speaker number in kokoro-multi-lang-v1_0 (checked against the PC's voices)
    val defaultSpeed: Float, // the Settings slider starts here (from .env at build time)
    val pitch: Float, // > 1 brighter, < 1 deeper (from .env at build time)
    val station: StationInfo,
    /** Pet names for the listener ("babe", "darling"...) are allowed on one line in this many (0 = not managed). */
    val petNameEvery: Int = 0,
    /** Swearing allowed on one line in this many (the rest are told not to); 0 = not rationed (the personality decides). */
    val swearEvery: Int = Station.SWEAR_EVERY,
)

object Hosts {
    private fun idents(name: String, freq: String, t: List<String>, lines: List<String>) = lines.map {
        it.replace("{name}", name).replace("{freq}", freq)
            .replace("{t0}", t[0]).replace("{t1}", t[1]).replace("{t2}", t[2])
    }

    private val ROCK_TAGLINES = listOf("Loud after dark.", "The amps stay warm all night.", "Rock 'n' roll, after hours.")
    private val POP_TAGLINES = listOf("After-hours pop.", "The night's still young.", "Pop for the after party.")

    /** The late-night rock host (am_michael). */
    val ROCK = Host(
        key = "rock",
        rjName = "RJ Mike",
        speaker = 16, // am_michael
        defaultSpeed = BuildConfig.RJ_ROCK_VOICE_SPEED,
        pitch = BuildConfig.RJ_ROCK_VOICE_PITCH,
        station = StationInfo(
            name = "Midnight Amp",
            frequency = "98.8 FM",
            frequencySpoken = "ninety-eight point eight",
            format = "classic rock and rock 'n' roll from the 70s, 80s and 90s",
            taglines = ROCK_TAGLINES,
            idents = idents("Midnight Amp", "ninety-eight point eight", ROCK_TAGLINES, listOf(
                "You're tuned in to {name}, {freq}. {t0}",
                "You're listening to {name}, {freq} FM. {t1}",
                "Stay right where you are. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Keep it right here.",
                "Still with us? Good. You're on {name}, {freq}. {t0}",
                "It's Mike, and you're on {name}, {freq}, keeping the night loud, one song at a time.",
            )),
        ),
    )

    /** The late-night pop host (bf_isabella, slightly brighter): bubbly, flirty, funny. An original character. */
    val POP = Host(
        key = "pop",
        rjName = "Roxy",
        speaker = 22, // bf_isabella
        defaultSpeed = BuildConfig.RJ_POP_VOICE_SPEED,
        pitch = BuildConfig.RJ_POP_VOICE_PITCH,
        station = StationInfo(
            name = "Neon",
            frequency = "101.5 FM",
            frequencySpoken = "one-oh-one point five",
            format = "pop hits, from the big 2000s anthems to today's chart-toppers",
            taglines = POP_TAGLINES,
            idents = idents("Neon", "one-oh-one point five", POP_TAGLINES, listOf(
                "You're tuned in to {name}, {freq}. {t0}",
                "It's Roxy, and you're on {name}, {freq}. {t1}",
                "Stay right there. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Don't you dare touch that dial.",
                "Still up? Good. Me too. You're on {name}, {freq}.",
                "This is {name}, {freq}, keeping your night sparkly, one song at a time.",
            )),
        ),
        petNameEvery = 6,
    )

    private val HIPHOP_TAGLINES = listOf("Low and slow, all night long.", "West Coast to the bone.", "Keep it locked, keep it low.")

    /** The West Coast hip hop host (am_adam, deeper): Big Smoke, a GTA San Andreas homage (personal use only). */
    val HIPHOP = Host(
        key = "hiphop",
        rjName = "Big Smoke",
        speaker = 11, // am_adam
        defaultSpeed = BuildConfig.RJ_HIPHOP_VOICE_SPEED,
        pitch = BuildConfig.RJ_HIPHOP_VOICE_PITCH,
        station = StationInfo(
            name = "Lowrider",
            frequency = "104.7 FM",
            frequencySpoken = "one-oh-four point seven",
            format = "West Coast hip hop, from the old-school classics and G-funk to today's West Coast",
            taglines = HIPHOP_TAGLINES,
            idents = idents("Lowrider", "one-oh-four point seven", HIPHOP_TAGLINES, listOf(
                "You're locked in to {name}, {freq}. {t0}",
                "It's your boy Big Smoke, and you're rolling with {name}, {freq}. {t1}",
                "Lean back and ride with it. This is {name}, {freq}.",
                "{name}, {freq}. {t2} Don't touch that dial.",
                "Still cruising? Me too. You're on {name}, {freq}.",
                "This is {name}, {freq}, keeping it West Coast, one classic at a time.",
            )),
        ),
        swearEvery = 0, // no rationing (user): swears as freely as his style calls for
    )

    val ALL = listOf(ROCK, POP, HIPHOP)

    fun get(key: String): Host = ALL.firstOrNull { it.key == key } ?: ROCK
}
