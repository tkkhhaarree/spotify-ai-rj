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
        }
        println("Lyrics parity: ${expected.length()} songs match the PC")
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
            val pick = writer.planDropIn(rebelYell, blitzkrieg, Lyrics.endingExcerpt(lines, 288.0))
            println("Drop-in (${System.currentTimeMillis() - t0} ms): $pick")
        }
        val t0 = System.currentTimeMillis()
        val link = writer.writeLink(blitzkrieg, rebelYell, introS = 23.9, totalS = 33.9)
        println("Talk break hitting the post (${System.currentTimeMillis() - t0} ms, ${link.split(" ").size} words): $link")
    }
}
