package com.example.spotifyrj

import android.Manifest
import android.os.Build
import android.os.Bundle
import android.util.Log
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.spotifyrj.rj.RJ
import com.example.spotifyrj.rj.RJSettings
import com.example.spotifyrj.rj.RJService
import com.example.spotifyrj.rj.RJVoice
import com.example.spotifyrj.spotify.Playback
import com.example.spotifyrj.spotify.SpotifyApi
import com.example.spotifyrj.spotify.SpotifyAuth
import com.example.spotifyrj.spotify.Track
import com.example.spotifyrj.spotify.str
import com.example.spotifyrj.ui.theme.SpotifyRJTheme
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Log in to Spotify, start/stop the RJ, see what's playing, and tune the RJ in Settings. */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val auth = SpotifyAuth.get(this)
        val api = SpotifyApi(auth)
        val settings = RJ.settings(this)
        val voice = RJ.voice(this)
        if (Build.VERSION.SDK_INT >= 33) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 0) // for the "on air" notification
        }
        setContent {
            SpotifyRJTheme {
                Scaffold(modifier = Modifier.fillMaxSize()) { padding ->
                    // Settings are edited as a draft; Save applies it, Back throws it away.
                    var draft by remember { mutableStateOf<RJSettings?>(null) }
                    val showSettings = draft != null
                    BackHandler(enabled = showSettings) { draft = null }
                    Column(
                        Modifier.padding(padding).padding(20.dp).fillMaxSize().verticalScroll(rememberScrollState()),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text("Spotify RJ", style = MaterialTheme.typography.headlineMedium, modifier = Modifier.weight(1f))
                            val authState by auth.state.collectAsState()
                            if (authState.loggedIn) {
                                TextButton(onClick = {
                                    val edited = draft
                                    if (edited == null) {
                                        draft = settings.draft()
                                    } else {
                                        settings.copyFrom(edited)
                                        if (settings.dynamicDip) RJ.meter.start()
                                        draft = null
                                    }
                                }) {
                                    Text(if (showSettings) "Save" else "Settings")
                                }
                            }
                        }
                        val editing = draft
                        if (editing != null) SettingsScreen(editing, voice)
                        else PlayerScreen(this@MainActivity, auth, api, voice)
                    }
                }
            }
        }
    }
}

@Composable
fun PlayerScreen(activity: ComponentActivity, auth: SpotifyAuth, api: SpotifyApi, voice: RJVoice) {
    val scope = rememberCoroutineScope()
    val authState by auth.state.collectAsState()
    val loggedIn = authState.loggedIn
    var account by remember { mutableStateOf("") }
    var playback by remember { mutableStateOf<Playback?>(null) }
    var queue by remember { mutableStateOf<List<Track>>(emptyList()) }
    var error by remember { mutableStateOf<String?>(null) }

    fun safely(block: suspend () -> Unit) = scope.launch {
        try {
            block()
            error = null
        } catch (e: Exception) {
            Log.e("SpotifyRJ", "Call failed", e)
            error = e.message
        }
    }

    // Poll playback every 2 seconds while the screen is open.
    LaunchedEffect(loggedIn) {
        if (!loggedIn) return@LaunchedEffect
        try {
            val me = api.me()
            account = "${me.str("display_name") ?: me.str("id") ?: "?"} (${me.str("product") ?: "?"} plan)"
        } catch (e: Exception) {
            Log.e("SpotifyRJ", "Loading account failed", e)
            error = e.message
        }
        while (true) {
            try {
                playback = api.playback()
                queue = api.queue().take(5)
                error = null
            } catch (e: CancellationException) {
                throw e // the screen closed; not an error
            } catch (e: Exception) {
                Log.w("SpotifyRJ", "Screen polling failed: ${e.message}")
                error = e.message
            }
            delay(2000)
        }
    }

    if (!loggedIn) {
        authState.message?.let { Text("⚠ $it", color = MaterialTheme.colorScheme.error) }
        Text("Log in to Spotify to get started.")
        Button(onClick = {
            safely {
                val problem = auth.login(activity)
                if (problem != null) error = problem
            }
        }) { Text("Log in with Spotify") }
        error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        return
    }

    Text(
        if (account.isEmpty()) "✓ Logged in to Spotify" else "✓ Logged in to Spotify as $account",
        style = MaterialTheme.typography.bodyMedium,
    )

    val onAir by RJ.onAir.collectAsState()
    val showStatus by RJ.status.collectAsState()
    if (onAir) {
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Button(onClick = { RJService.stop(activity) }) { Text("Stop RJ") }
            OutlinedButton(onClick = { RJ.requestSkip() }) { Text("Skip RJ") }
        }
    } else {
        Button(onClick = {
            if (!voice.isInstalled) error = "Voice model not on the phone yet (copy it over USB)."
            else RJService.start(activity)
        }) { Text("Start RJ") }
    }
    Text(showStatus, style = MaterialTheme.typography.bodyMedium)
    val moment by RJ.moment.collectAsState()
    if (onAir && moment.isNotEmpty()) Text(moment, style = MaterialTheme.typography.bodySmall)

    NowPlaying(playback)

    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton(onClick = { safely { api.previous() } }) { Text("⏮") }
        Button(onClick = { safely { if (playback?.isPlaying == true) api.pause() else api.play() } }) {
            Text(if (playback?.isPlaying == true) "Pause" else "Play")
        }
        OutlinedButton(onClick = { safely { api.next() } }) { Text("⏭") }
    }

    Text("Up next", style = MaterialTheme.typography.titleMedium)
    if (queue.isEmpty()) Text("(queue is empty)")
    queue.forEachIndexed { i, t -> Text("${i + 1}. ${t.name} — ${t.artists}") }

    // The on-air log (what the RJ did and why) is hidden unless asked for.
    var showLog by remember { mutableStateOf(false) }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Switch(checked = showLog, onCheckedChange = { showLog = it })
        Text("Show on-air log", style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        if (showLog) TextButton(onClick = { RJ.events.value = emptyList() }) { Text("Clear") }
    }
    if (showLog) {
        val events by RJ.events.collectAsState()
        if (events.isEmpty()) Text("(nothing yet)", style = MaterialTheme.typography.bodySmall)
        // Newest first, so the latest moment is at the top.
        events.asReversed().forEach { Text(it, style = MaterialTheme.typography.bodySmall) }
    }

    Spacer(Modifier.height(8.dp))
    OutlinedButton(onClick = {
        RJService.stop(activity) // the RJ can't run without Spotify
        auth.logout()
    }) { Text("Log out of Spotify") }

    error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
}

@Composable
fun NowPlaying(playback: Playback?) {
    val track = playback?.track
    if (track == null) {
        Text("Nothing is playing. Start a song in Spotify.")
        return
    }
    Text(track.name, style = MaterialTheme.typography.titleLarge)
    Text("${track.artists} · ${track.album} (${track.year})")
    LinearProgressIndicator(
        progress = { (playback.progressMs.toFloat() / track.durationMs).coerceIn(0f, 1f) },
        modifier = Modifier.fillMaxWidth(),
    )
    Text("${formatTime(playback.progressMs)} / ${formatTime(track.durationMs)} · on ${playback.deviceName}" +
        (playback.volumePercent?.let { " · volume $it%" } ?: ""))
}

private fun formatTime(ms: Long): String = "%d:%02d".format(ms / 60000, (ms / 1000) % 60)
