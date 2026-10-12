package com.example.spotifyrj.spotify

import android.app.Activity
import android.content.Context
import android.net.Uri
import android.util.Base64
import android.util.Log
import androidx.browser.customtabs.CustomTabsIntent
import com.example.spotifyrj.BuildConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.ServerSocket
import java.net.URL
import java.net.URLEncoder
import java.security.MessageDigest
import java.security.SecureRandom

/** Whether we're logged in to Spotify, plus a message to show when the login expired. */
data class AuthState(val loggedIn: Boolean, val message: String? = null)

/** The login is gone (refresh token rejected): the user must log in again. */
class SpotifySessionExpired : Exception("Spotify login expired. Please log in again.")

/**
 * Spotify login with Authorization Code + PKCE (no client secret), same as the Python app.
 *
 * Spotify only accepts HTTPS or loopback-IP redirect URIs, so during login we run a tiny
 * one-shot HTTP server on the phone at 127.0.0.1:8888. The browser redirects there with
 * the authorization code, which we then swap for tokens.
 *
 * One instance is shared app-wide ([get]) so the screen and the background RJ never refresh
 * the token at the same time: Spotify rotates refresh tokens, and two parallel refreshes
 * with the same token can leave one of them holding a dead one.
 */
class SpotifyAuth private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("spotify_auth", Context.MODE_PRIVATE)
    private val clientId = BuildConfig.SPOTIFY_CLIENT_ID
    private val redirectUri = BuildConfig.SPOTIFY_REDIRECT_URI
    private val refreshLock = Mutex()

    private val _state = MutableStateFlow(AuthState(loggedIn = hasRefreshToken()))
    val state: StateFlow<AuthState> = _state

    val isLoggedIn: Boolean get() = _state.value.loggedIn

    private fun hasRefreshToken() = prefs.getString("refresh_token", null) != null

    /** Opens the Spotify login page and waits for the redirect. Returns null on success, else an error. */
    suspend fun login(activity: Activity): String? = withContext(Dispatchers.IO) {
        val verifier = randomString(64)
        val challenge = base64Url(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray()))
        val state = randomString(16)
        val authUrl = Uri.parse("https://accounts.spotify.com/authorize").buildUpon()
            .appendQueryParameter("client_id", clientId)
            .appendQueryParameter("response_type", "code")
            .appendQueryParameter("redirect_uri", redirectUri)
            .appendQueryParameter("code_challenge_method", "S256")
            .appendQueryParameter("code_challenge", challenge)
            .appendQueryParameter("state", state)
            .appendQueryParameter("scope", SCOPES.joinToString(" "))
            .build()

        val port = Uri.parse(redirectUri).port
        ServerSocket(port, 1, InetAddress.getByName("127.0.0.1")).use { server ->
            server.soTimeout = 5 * 60 * 1000 // give up after 5 minutes
            withContext(Dispatchers.Main) {
                CustomTabsIntent.Builder().build().launchUrl(activity, authUrl)
            }
            server.accept().use { socket ->
                val requestLine = socket.getInputStream().bufferedReader().readLine() ?: ""
                val path = requestLine.split(" ").getOrNull(1) ?: ""
                val callback = Uri.parse("http://127.0.0.1$path")
                val message = "Logged in to Spotify RJ. You can go back to the app."
                socket.getOutputStream().write(
                    ("HTTP/1.1 200 OK\r\nContent-Type: text/html; charset=utf-8\r\nConnection: close\r\n\r\n" +
                        "<html><body style='font-family:sans-serif;padding:2em'><h2>$message</h2></body></html>")
                        .toByteArray()
                )
                callback.getQueryParameter("error")?.let { return@withContext "Spotify said: $it" }
                if (callback.getQueryParameter("state") != state) return@withContext "Login state mismatch"
                val code = callback.getQueryParameter("code") ?: return@withContext "No code in redirect"
                saveTokens(
                    postForm(
                        mapOf(
                            "grant_type" to "authorization_code",
                            "code" to code,
                            "redirect_uri" to redirectUri,
                            "client_id" to clientId,
                            "code_verifier" to verifier,
                        )
                    )
                )
                _state.value = AuthState(loggedIn = true)
                null
            }
        }
    }

    /**
     * A valid access token, refreshing it if it has expired (or if [forceRefresh], e.g. after
     * Spotify answered 401). Network hiccups are retried; a rejected refresh token means the
     * login is gone, which throws [SpotifySessionExpired] and flips [state] to logged out.
     */
    suspend fun accessToken(forceRefresh: Boolean = false): String = refreshLock.withLock {
        withContext(Dispatchers.IO) {
            val token = prefs.getString("access_token", null)
            val expiresAt = prefs.getLong("expires_at", 0)
            if (!forceRefresh && token != null && System.currentTimeMillis() < expiresAt - 60_000) {
                return@withContext token
            }
            val refresh = prefs.getString("refresh_token", null) ?: throw expire()
            var attempt = 0
            while (true) {
                try {
                    saveTokens(postForm(mapOf("grant_type" to "refresh_token", "refresh_token" to refresh, "client_id" to clientId)))
                    return@withContext prefs.getString("access_token", null)!!
                } catch (e: TokenRejected) {
                    Log.w(TAG, "Refresh token rejected: ${e.message}")
                    throw expire()
                } catch (e: IOException) {
                    // No network / dropped connection: wait and try again rather than logging out.
                    if (++attempt >= 4) throw e
                    Log.w(TAG, "Token refresh failed (attempt $attempt), retrying: ${e.message}")
                    delay(1000L * attempt)
                }
            }
            @Suppress("UNREACHABLE_CODE") error("unreachable")
        }
    }

    fun logout() {
        prefs.edit().clear().apply()
        _state.value = AuthState(loggedIn = false)
    }

    private fun expire(): SpotifySessionExpired {
        prefs.edit().clear().apply()
        _state.value = AuthState(loggedIn = false, message = "Spotify login expired. Please log in again.")
        return SpotifySessionExpired()
    }

    private fun saveTokens(json: JSONObject) {
        val editor = prefs.edit()
            .putString("access_token", json.getString("access_token"))
            .putLong("expires_at", System.currentTimeMillis() + json.getLong("expires_in") * 1000)
        // Spotify may or may not rotate the refresh token; keep the old one if it doesn't.
        json.optString("refresh_token").takeIf { it.isNotEmpty() }?.let { editor.putString("refresh_token", it) }
        editor.commit() // commit (not apply): the next caller must see the new tokens immediately
    }

    private class TokenRejected(message: String) : Exception(message)

    private fun postForm(fields: Map<String, String>): JSONObject {
        val body = fields.entries.joinToString("&") { (k, v) -> "$k=${URLEncoder.encode(v, "UTF-8")}" }
        val conn = URL("https://accounts.spotify.com/api/token").openConnection() as HttpURLConnection
        conn.requestMethod = "POST"
        conn.doOutput = true
        conn.connectTimeout = 15_000
        conn.readTimeout = 15_000
        conn.setRequestProperty("Content-Type", "application/x-www-form-urlencoded")
        conn.outputStream.use { it.write(body.toByteArray()) }
        val code = conn.responseCode
        val text = (if (code in 200..299) conn.inputStream else conn.errorStream)?.bufferedReader()?.readText() ?: ""
        return when {
            code in 200..299 -> JSONObject(text)
            code == 400 || code == 401 -> throw TokenRejected("($code) $text") // e.g. invalid_grant
            else -> throw IOException("Token request failed ($code): $text") // 5xx etc.: worth retrying
        }
    }

    private fun randomString(bytes: Int): String = base64Url(ByteArray(bytes).also { SecureRandom().nextBytes(it) })

    private fun base64Url(data: ByteArray): String =
        Base64.encodeToString(data, Base64.URL_SAFE or Base64.NO_PADDING or Base64.NO_WRAP)

    companion object {
        private const val TAG = "SpotifyRJ"
        val SCOPES = listOf(
            "user-read-playback-state",
            "user-modify-playback-state",
            "user-read-currently-playing",
            "user-read-private",
        )

        @Volatile private var instance: SpotifyAuth? = null

        /** The one login for the whole app (screen + background RJ). */
        fun get(context: Context): SpotifyAuth =
            instance ?: synchronized(this) {
                instance ?: SpotifyAuth(context.applicationContext).also { instance = it }
            }
    }
}
