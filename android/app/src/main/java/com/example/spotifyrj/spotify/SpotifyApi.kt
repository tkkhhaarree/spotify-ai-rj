package com.example.spotifyrj.spotify

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

data class Track(
    val id: String,
    val name: String,
    val artists: String,
    val mainArtist: String, // the first-listed artist (for lyrics lookups)
    val album: String,
    val year: String,
    val durationMs: Long,
)

data class Playback(
    val track: Track?,
    val progressMs: Long,
    val isPlaying: Boolean,
    val deviceName: String,
    val deviceId: String?,
    val volumePercent: Int?,
)

/** Small wrapper over the Spotify Web API endpoints we use (same ones as the Python app). */
class SpotifyApi(private val auth: SpotifyAuth) {

    suspend fun me(): JSONObject = request("GET", "/me")!!

    /** Current playback, or null when nothing is active. */
    suspend fun playback(): Playback? {
        val json = request("GET", "/me/player") ?: return null
        val device = json.optJSONObject("device")
        return Playback(
            track = json.optJSONObject("item")?.let(::parseTrack),
            progressMs = json.optLong("progress_ms"),
            isPlaying = json.optBoolean("is_playing"),
            deviceName = device?.optString("name") ?: "?",
            deviceId = device?.str("id"),
            volumePercent = device?.takeIf { !it.isNull("volume_percent") }?.optInt("volume_percent"),
        )
    }

    /** Songs queued after the current one. */
    suspend fun queue(): List<Track> {
        val items = request("GET", "/me/player/queue")?.optJSONArray("queue") ?: return emptyList()
        return (0 until items.length()).mapNotNull { i ->
            items.getJSONObject(i).takeIf { it.optString("type") == "track" }?.let(::parseTrack)
        }
    }

    /**
     * IDs of the currently-playing song plus the first 2 queued. Spotify can move its queue view
     * forward a few seconds before the song actually changes, so we check "near the front".
     */
    suspend fun nearFrontIds(): List<String> {
        val json = request("GET", "/me/player/queue") ?: return emptyList()
        val ids = mutableListOf<String>()
        json.optJSONObject("currently_playing")?.str("id")?.let(ids::add)
        val items = json.optJSONArray("queue")
        if (items != null) for (i in 0 until minOf(2, items.length())) {
            items.getJSONObject(i).str("id")?.let(ids::add)
        }
        return ids
    }

    // Playback commands. Passing a deviceId targets that device even if Spotify no longer
    // considers it "active" (which happens to a paused phone after a moment).
    suspend fun seekToStart(deviceId: String? = null) { request("PUT", "/me/player/seek?position_ms=0" + device("&", deviceId)) }
    suspend fun play(deviceId: String? = null) { request("PUT", "/me/player/play" + device("?", deviceId)) }
    suspend fun pause() { request("PUT", "/me/player/pause") }
    suspend fun next(deviceId: String? = null) { request("POST", "/me/player/next" + device("?", deviceId)) }
    suspend fun previous() { request("POST", "/me/player/previous") }
    suspend fun seek(positionMs: Long) { request("PUT", "/me/player/seek?position_ms=$positionMs") }

    /** Spotify's own volume for the device (0-100). Some devices refuse remote volume control. */
    suspend fun setVolume(percent: Int, deviceId: String? = null) {
        request("PUT", "/me/player/volume?volume_percent=${percent.coerceIn(0, 100)}" + device("&", deviceId))
    }

    /** Makes [deviceId] the active Spotify player again (without starting playback). */
    suspend fun transferTo(deviceId: String) {
        request("PUT", "/me/player", body = JSONObject().put("device_ids", org.json.JSONArray().put(deviceId)).put("play", false))
    }

    private fun device(sep: String, deviceId: String?) = if (deviceId == null) "" else "${sep}device_id=$deviceId"

    private fun parseTrack(json: JSONObject): Track {
        val artists = json.getJSONArray("artists")
        val album = json.getJSONObject("album")
        return Track(
            id = json.getString("id"),
            name = json.getString("name"),
            artists = (0 until artists.length()).joinToString(", ") { artists.getJSONObject(it).getString("name") },
            mainArtist = if (artists.length() > 0) artists.getJSONObject(0).getString("name") else "",
            album = album.getString("name"),
            year = album.optString("release_date").take(4),
            durationMs = json.getLong("duration_ms"),
        )
    }

    /**
     * Returns the JSON body, or null for empty responses (e.g. 204 No Content).
     * If Spotify says our token is no good (401), refresh it once and retry.
     */
    private suspend fun request(method: String, path: String, body: JSONObject? = null): JSONObject? = try {
        send(method, path, auth.accessToken(), body)
    } catch (e: SpotifyException) {
        if (e.code != 401) throw e
        send(method, path, auth.accessToken(forceRefresh = true), body)
    }

    private suspend fun send(method: String, path: String, token: String, body: JSONObject?): JSONObject? {
        return withContext(Dispatchers.IO) {
            val conn = URL("https://api.spotify.com/v1$path").openConnection() as HttpURLConnection
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 10_000
            conn.setRequestProperty("Authorization", "Bearer $token")
            if (method != "GET") {
                val bytes = body?.toString()?.toByteArray() ?: ByteArray(0)
                conn.doOutput = true
                if (body != null) conn.setRequestProperty("Content-Type", "application/json")
                conn.setFixedLengthStreamingMode(bytes.size)
                conn.outputStream.use { it.write(bytes) }
            }
            val code = conn.responseCode
            if (code !in 200..299) {
                val err = conn.errorStream?.bufferedReader()?.readText() ?: ""
                throw SpotifyException(code, err)
            }
            val text = conn.inputStream.bufferedReader().readText().trim()
            // Playback commands (play/pause/next...) may reply with an empty or non-JSON body.
            if (text.startsWith("{")) JSONObject(text) else null
        }
    }
}

class SpotifyException(val code: Int, val body: String) : Exception("Spotify API error $code: $body") {
    /** Spotify lost track of which device is playing (e.g. a paused phone dropped out). */
    val isNoActiveDevice: Boolean get() = code == 404 && "NO_ACTIVE_DEVICE" in body
}

/**
 * A string field, or null if it's missing, empty or JSON null. (Android's org.json turns JSON null
 * into the string "null" with optString(); desktop org.json doesn't, so tests on the PC can't catch it.)
 */
fun JSONObject.str(name: String): String? = if (isNull(name)) null else optString(name).takeIf { it.isNotEmpty() }
