package com.example.spotifyrj.rj

import com.example.spotifyrj.spotify.Track
import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

/**
 * The phone's show logic, checked on the PC (no phone needed).
 *
 * Parity with the PC code: set PARITY_JSON to the output of a script that runs rj/lyrics.py and
 * rj/writer.fit_drop_in over the PC's lyrics cache, and LYRICS_DIR to that cache (cache/lyrics).
 * Live calls to LRCLIB and Claude: set RJ_LIVE_TEST=1 (uses the API key from .env, costs a few cents).
 */
class ShowLogicTest {
    @Test
    fun formatClockDealsTheExactMixEveryTenSongs() {
        val clock = FormatClock()
        repeat(3) {
            val ten = List(10) { clock.next() }
            assertEquals(Station.FORMAT_MIX, ten.groupingBy { it }.eachCount())
        }
    }

    @Test
    fun lyricsMatchThePcVersion() {
        val parity = System.getenv("PARITY_JSON")
        val dir = System.getenv("LYRICS_DIR")
        assumeTrue("PARITY_JSON / LYRICS_DIR not set", parity != null && dir != null)
        val expected = JSONObject(File(parity!!).readText()).getJSONObject("lyrics")
        for (name in expected.keys()) {
            val want = expected.getJSONObject(name)
            val json = JSONArray(File(dir, name).readText())
            val lines = (0 until json.length()).map { json.getJSONArray(it).let { l -> Lyrics.Line(l.getDouble(0), l.getString(1)) } }
            val duration = want.getDouble("duration")
            assertEquals("excerpt of $name", want.getString("excerpt"), Lyrics.endingExcerpt(lines, duration))
            val firstVocal = if (want.isNull("first_vocal")) null else want.getDouble("first_vocal")
            assertEquals("first vocal of $name", firstVocal, Lyrics.firstVocal(lines))
            if (want.has("shape")) {
                assertEquals("excerpt from 60s of $name", want.getString("excerpt_from_60"), Lyrics.excerptFrom(lines, duration, 60.0))
                assertEquals("shape of $name", want.getString("shape"), Lyrics.shape(lines, duration))
                val end = if (want.isNull("vocals_end")) null else want.getDouble("vocals_end")
                assertEquals("vocals end of $name", end, Lyrics.vocalsEnd(lines))
            }
            if (want.has("singing")) {
                val cases = want.getJSONArray("singing")
                for (i in 0 until cases.length()) {
                    val c = cases.getJSONArray(i)
                    assertEquals("singing ${c} in $name", c.getBoolean(2), Lyrics.singingBetween(lines, c.getDouble(0), c.getDouble(1)))
                }
            }
        }
        println("Lyrics parity: ${expected.length()} songs match the PC")
    }

    /** Talk-break sizing, outro entries, drop-in windows and line cleanup match rj/writer.py. */
    @Test
    fun timingAndCleanupMatchThePcVersion() {
        val parity = System.getenv("PARITY_JSON")
        assumeTrue("PARITY_JSON not set", parity != null)
        val json = JSONObject(File(parity!!).readText())
        assumeTrue("no timing cases in PARITY_JSON", json.has("timing"))
        val timing = json.getJSONObject("timing")
        val post = timing.getJSONArray("post")
        for (i in 0 until post.length()) {
            val c = post.getJSONObject(i)
            val want = if (c.isNull("total")) null else c.getDouble("total")
            assertEquals("post ${c}", want, RJWriter.postTotal(c.getString("length"), c.getDouble("intro")))
        }
        val outro = timing.getJSONArray("outro")
        for (i in 0 until outro.length()) {
            val c = outro.getJSONObject(i)
            val intro = if (c.isNull("intro")) null else c.getDouble("intro")
            val (length, total) = RJWriter.outroPlan(c.getString("length"), c.getDouble("tail"), intro)
            assertEquals("outro length $c", c.getString("out_length"), length)
            assertEquals("outro total $c", c.getDouble("total"), total, 1e-9)
        }
        val windows = timing.getJSONArray("window")
        for (i in 0 until windows.length()) {
            val c = windows.getJSONObject(i)
            val input = c.getJSONArray("in")
            val (earliest, latest) = RJWriter.dropInWindow(input.getDouble(0), input.getDouble(1), input.getDouble(2), input.getBoolean(3))
            assertEquals("window earliest $c", c.getDouble("earliest"), earliest, 1e-9)
            assertEquals("window latest $c", c.getDouble("latest"), latest, 1e-9)
        }
        val clean = json.getJSONArray("clean")
        for (i in 0 until clean.length()) {
            val c = clean.getJSONObject(i)
            assertEquals("clean ${c.getString("in")}", c.getString("out"), RJWriter.clean(c.getString("in")))
        }
        val quotes = json.optJSONArray("quotes")
        for (i in 0 until (quotes?.length() ?: 0)) {
            val c = quotes!!.getJSONObject(i)
            assertEquals("quotes ${c.getString("line")}", c.getBoolean("quotes"), RJWriter.quotesLyrics(c.getString("line"), c.getString("excerpt")))
        }
        json.optJSONObject("phrases")?.let { p ->
            val lines = p.getJSONArray("lines").let { a -> (0 until a.length()).map { a.getString(it) } }
            val found = p.getJSONArray("found").let { a -> (0 until a.length()).map { a.getString(it) } }
            assertEquals("repeated phrases", found, RJWriter.repeatedPhrases(lines, p.getString("skip")))
        }
        println("Timing parity: ${post.length()} post, ${outro.length()} outro, ${windows.length()} windows, ${clean.length()} cleanups")
    }

    /** Instrumental tracks: LRCLIB's mark, or a guess from 3 songs before and 3 after (as on the PC). */
    @Test
    fun instrumentalGuessFromNeighbours() {
        val dir = java.nio.file.Files.createTempDirectory("lyrics").toFile()
        val lyrics = Lyrics(dir)
        fun kind(id: String, what: String) = File(dir, "$id.kind").writeText(what)
        kind("marked", "instrumental"); kind("vocal", "synced"); kind("plain", "plain")
        listOf("i1", "i2", "i3", "i4").forEach { kind(it, "instrumental") }
        listOf("v1", "v2").forEach { kind(it, "synced") }
        kind("unknown", "none")
        assertEquals("marked instrumental", lyrics.instrumental("marked", emptyList(), emptyList()))
        assertEquals(null, lyrics.instrumental("vocal", listOf("i1", "i2", "i3"), listOf("i4")))
        assertEquals(null, lyrics.instrumental("plain", listOf("i1", "i2", "i3"), listOf("i4")))
        // 4 of 5 known neighbours instrumental: a guess (the not-looked-up one doesn't count)
        assertEquals("probably instrumental: 4 of the 5 known songs around it are",
            lyrics.instrumental("unknown", listOf("i1", "i2", "v1"), listOf("i3", "i4", "nothing-cached")))
        // 3 of 5: not enough (needs two thirds)
        assertEquals(null, lyrics.instrumental("unknown", listOf("i1", "v1", "v2"), listOf("i3", "i4")))
        // only 2 known neighbours: can't tell
        assertEquals(null, lyrics.instrumental("unknown", listOf("i1"), listOf("i2", "nothing-cached")))
        // only the nearest 3 on each side count
        assertEquals(null, lyrics.instrumental("unknown", listOf("i1", "i2", "i3", "v1", "v2", "v1"), emptyList()))
        dir.deleteRecursively()
    }

    /** The length rules: drop-ins at most short, one long in 8, a longer break after 3 quick ones. */
    @Test
    fun lengthRules() {
        val l = Lengths()
        assertEquals(listOf("one_liner", "short"), l.allowed(Moment.DROP_IN))
        assertEquals(emptyList<String>(), l.allowed(Moment.STATION_ID))
        l.note("long", Moment.TALK_BREAK)
        assertEquals(listOf("one_liner", "short", "standard"), l.allowed(Moment.TALK_BREAK))
        assertEquals("standard", l.fit(Moment.TALK_BREAK, "long"))
        assertEquals("short", l.fit(Moment.DROP_IN, "long"))
        repeat(3) { l.note("short", Moment.TALK_BREAK) }
        assertEquals(listOf("standard"), l.allowed(Moment.TALK_BREAK)) // longer one due, long not yet allowed again
        assertEquals("standard", l.fit(Moment.TALK_BREAK, "one_liner"))
        repeat(8) { l.note(null, Moment.STRAIGHT) }
        assertEquals(listOf("standard", "long"), l.allowed(Moment.TALK_BREAK))
        l.note("standard", Moment.TALK_BREAK)
        assertEquals(listOf("one_liner", "short", "standard", "long"), l.allowed(Moment.TALK_BREAK)) // the run of quick ones is over
    }

    @Test
    fun fitDropInMatchesThePcVersion() {
        val parity = System.getenv("PARITY_JSON")
        assumeTrue("PARITY_JSON not set", parity != null)
        val cases = JSONObject(File(parity!!).readText()).getJSONArray("fit")
        for (i in 0 until cases.length()) {
            val case = cases.getJSONObject(i)
            val input = case.getJSONArray("in")
            val pick = RJWriter.DropInPick(true, "", "", input.getDouble(0), input.getDouble(1), input.getDouble(2), "")
            val (start, note) = RJWriter.fitDropIn(pick, input.getDouble(3))
            assertEquals(case.getDouble("start"), start, 1e-9)
            assertEquals(case.getString("note"), note)
        }
    }

    @Test
    fun liveLyricsAndClaude() = runBlocking {
        assumeTrue("RJ_LIVE_TEST not set", System.getenv("RJ_LIVE_TEST") == "1")
        val lyrics = Lyrics(Files.createTempDirectory("lyrics").toFile())
        val rebelYell = Track("live-test-1", "Rebel Yell", "Billy Idol", "Billy Idol", "Rebel Yell", "1983", 288_000)
        val blitzkrieg = Track("live-test-2", "Blitzkrieg Bop", "Ramones", "Ramones", "Ramones", "1976", 132_000)

        val found = lyrics.fetch(rebelYell)
        println("Rebel Yell lyrics: ${found.status}, ${found.lines?.size} lines, vocals at ${Lyrics.firstVocal(found.lines)}")
        val cached = lyrics.fetch(rebelYell)
        println("Second fetch (cache): ${cached.status}, ${cached.lines?.size} lines")

        val writer = RJWriter { "claude-opus-5-5" }
        val lines = found.lines
        if (lines != null) {
            val t0 = System.currentTimeMillis()
            val window = RJWriter.dropInWindow(288.0, 0.0, Director.MIN_DROP_IN_S)
            val pick = writer.planDropIn(rebelYell, blitzkrieg, Lyrics.excerptFrom(lines, 288.0, window.first - 20), 0.0, window)
            println("Drop-in (${System.currentTimeMillis() - t0} ms): $pick")
        }
        val t0 = System.currentTimeMillis()
        val link = writer.writeLink(blitzkrieg, rebelYell, introS = 23.9, length = "long")
        println("Talk break hitting the post (${System.currentTimeMillis() - t0} ms, ${link.split(" ").size} words): $link")
    }
}
