package com.example.spotifyrj

import com.example.spotifyrj.rj.RJ
import androidx.compose.ui.platform.LocalContext
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.compose.rememberLauncherForActivityResult
import android.content.pm.PackageManager
import android.Manifest
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.Switch
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.example.spotifyrj.rj.Host
import com.example.spotifyrj.rj.Hosts
import com.example.spotifyrj.rj.RJSettings
import com.example.spotifyrj.rj.RJVoice
import com.example.spotifyrj.rj.Station
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

/**
 * All the RJ's tunable settings. [settings] is a draft copy: nothing here reaches the show until the
 * user taps Save (MainActivity); going back discards the changes.
 */
@Composable
fun SettingsScreen(settings: RJSettings, voice: RJVoice) {
    val scope = rememberCoroutineScope()
    // Bumped by "Reset to defaults" so every control re-reads its saved value.
    var generation by remember { mutableIntStateOf(0) }
    var testStatus by remember { mutableStateOf("") }
    var testing by remember { mutableStateOf(false) }

    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Settings", style = MaterialTheme.typography.headlineSmall)

        Section("Host")
        var host by remember(generation) { mutableStateOf(settings.host) }
        Hosts.ALL.forEach { h ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                RadioButton(selected = host == h.key, onClick = {
                    host = h.key
                    settings.host = h.key
                })
                Text("${h.rjName}, ${h.station.name} ${h.station.frequency}")
            }
        }
        Text(
            "Takes effect the next time you start the RJ. Each host has their own voice speed.",
            style = MaterialTheme.typography.bodySmall,
        )

        Section("Voice")
        key(generation, host) {
            SliderSetting(
                label = "RJ voice volume", unit = "dB boost", initial = settings.voiceBoostDb,
                range = 0f..15f, step = 1f, decimals = 0,
                help = "Louder RJ, with compression so it never distorts.",
            ) { settings.voiceBoostDb = it }
            SliderSetting(
                label = "Voice speed", unit = "×", initial = settings.voiceSpeed,
                range = 0.8f..1.6f, step = 0.02f, decimals = 2,
                help = "Applies to newly voiced links. Test voice uses these settings before you save.",
            ) { settings.voiceSpeed = it }
            var light by remember { mutableStateOf(settings.lightVoiceModel) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Switch(checked = light, onCheckedChange = {
                    light = it
                    settings.lightVoiceModel = it
                })
                Text("Lighter voice model", style = MaterialTheme.typography.bodyLarge)
            }
            Text(
                "Uses the 8-bit voice model (114 MB in place of 310 MB): less memory, so other apps run smoother, " +
                    "and it sounds almost the same. Takes effect the next time the RJ starts.",
                style = MaterialTheme.typography.bodySmall,
            )
        }
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
            Button(
                enabled = !testing,
                onClick = {
                    if (!voice.isInstalled) {
                        testStatus = "Voice model not on the phone yet."
                        return@Button
                    }
                    testing = true
                    scope.launch {
                        try {
                            testStatus = "Voicing a test line (waits if the show is busy)..."
                            val h = settings.currentHost
                            val audio = voice.synth(testLine(h), h, speed = settings.voiceSpeed)
                            testStatus = "Playing..."
                            voice.play(audio, boostDb = settings.voiceBoostDb)
                            testStatus = ""
                        } catch (e: Exception) {
                            testStatus = "Test failed: ${e.message}"
                        } finally {
                            testing = false
                        }
                    }
                },
            ) { Text("Test voice") }
            if (testStatus.isNotEmpty()) Text(testStatus, style = MaterialTheme.typography.bodySmall)
        }

        Text(
            "What each song ending gets is set by the station's format clock: in every 10 songs, " +
                Station.FORMAT_MIX.entries.joinToString(", ") { (moment, count) -> "$count × ${moment.label}" } +
                ". The station and the mix are set in code (Station.kt), not here.",
            style = MaterialTheme.typography.bodySmall,
        )

        key(generation) {
            var director by remember { mutableStateOf(settings.programDirector) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Switch(checked = director, onCheckedChange = {
                    director = it
                    settings.programDirector = it
                })
                Text("Program director", style = MaterialTheme.typography.bodyLarge)
            }
            Text(
                "Claude picks what each song gets from the songs themselves: talk breaks for long intros, drop-ins " +
                    "over chants (anywhere in the song), station IDs at big mood changes, straight when songs flow. " +
                    "It also decides how long the RJ talks (a one-liner up to 25 s), what about, where a talk break " +
                    "comes in (over the end, over the outro, or after the song ends) and now and then a second moment " +
                    "in the same song. Off: the mix above with random lengths. Takes effect the next time the RJ starts.",
                style = MaterialTheme.typography.bodySmall,
            )
        }

        Section("News")
        key(generation) {
            var newsOn by remember { mutableStateOf(settings.news) }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                Switch(checked = newsOn, onCheckedChange = {
                    newsOn = it
                    settings.news = it
                })
                Text("News bulletins", style = MaterialTheme.typography.bodyLarge)
            }
            Text(
                "About once every ${Station.NEWS_EVERY} songs: real music and celebrity news in the host's own words, " +
                    "with the weather now and then. Prepared a song ahead (voicing it keeps the phone busy for a " +
                    "minute or two). Skip any RJ moment from the notification or the main screen.",
                style = MaterialTheme.typography.bodySmall,
            )
            var city by remember { mutableStateOf(settings.weatherCity) }
            OutlinedTextField(
                value = city, onValueChange = { city = it; settings.weatherCity = it },
                label = { Text("Weather city") }, singleLine = true, modifier = Modifier.fillMaxWidth(),
            )
        }

        Section("Talk breaks")
        key(generation) {
            SliderSetting(
                label = "Prepare talk breaks", unit = "s before the song ends", initial = settings.talkBreakLeadSeconds,
                range = 60f..180f, step = 5f, decimals = 0,
                help = "Usually a talk break is ready before its song starts (each song's lines are prepared during " +
                    "the song before). This is the fallback: the first song, after a skip or a news bulletin, or when " +
                    "the queue changed. Writing + voicing takes ~40–80 s on this phone; keep this comfortably higher.",
            ) { settings.talkBreakLeadSeconds = it }
            SliderSetting(
                label = "Next song back to full volume", unit = "s after the RJ finishes", initial = settings.holdDipSeconds,
                range = 0f..5f, step = 0.5f, decimals = 1,
                help = "How long the next song stays dipped after the RJ's last word (talk breaks and station IDs).",
            ) { settings.holdDipSeconds = it }
        }
        Text(
            "When the next song has an intro, the RJ times himself to finish as its vocals start. When it starts " +
                "singing straight away (or we can't tell), he does a normal link (the second setting also applies " +
                "when he talks after a song has ended):",
            style = MaterialTheme.typography.bodySmall,
        )
        key(generation) {
            SliderSetting(
                label = "Normal link: RJ starts", unit = "s before the song ends", initial = settings.talkOverSeconds,
                range = 0f..25f, step = 1f, decimals = 0,
                help = "How much of the ending he talks over (the music dips while he talks).",
            ) { settings.talkOverSeconds = it }
            SliderSetting(
                label = "Normal link: next song starts", unit = "s before the RJ finishes", initial = settings.overlapSeconds,
                range = 0f..10f, step = 0.5f, decimals = 1,
                help = "The next song comes in dipped under his closing words.",
            ) { settings.overlapSeconds = it }
        }

        Section("Drop-ins")
        key(generation) {
            DropInDip(settings)
        }

        Section("Writing")
        key(generation) {
            ModelPicker(settings)
        }

        HorizontalDivider()
        OutlinedButton(onClick = {
            settings.resetToDefaults()
            generation++
        }) { Text("Reset to defaults") }
        Text(
            "With Android's dip, Android sets how deep the music dips and how fast it fades; " +
                "these settings control when each part happens. Nothing changes until you tap Save; " +
                "going back discards your changes.",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

/** How drop-ins lower the music while the song keeps playing. */
@Composable
private fun DropInDip(settings: RJSettings) {
    var mode by remember { mutableStateOf(settings.dropInDip) }
    Column {
        Text("Music under a drop-in", style = MaterialTheme.typography.bodyLarge)
        listOf(
            RJSettings.DIP_ANDROID to "Android's dip (deeper, smooth)",
            RJSettings.DIP_SPOTIFY to "Spotify's volume (gentler, adjustable; experimental)",
        ).forEach { (id, label) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                RadioButton(selected = mode == id, onClick = {
                    mode = id
                    settings.dropInDip = id
                })
                Text(label)
            }
        }
        if (mode == RJSettings.DIP_SPOTIFY) {
            SliderSetting(
                label = "Music level", unit = "% of normal", initial = settings.dropInLevel * 100,
                range = 50f..95f, step = 5f, decimals = 0,
                help = "Falls back to Android's dip if Spotify won't take volume changes. If the RJ gets " +
                    "quieter too, Spotify is changing the phone's media volume: switch back to Android's dip.",
            ) { settings.dropInLevel = it / 100 }
        }
        // Loudness-aware dips need the loudness meter, which needs the microphone permission (an Android
        // rule for measuring the sound output; nothing is recorded). Asked for when the switch is turned on.
        val context = LocalContext.current
        fun hasMic() = context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
        var dynamic by remember { mutableStateOf(settings.dynamicDip && hasMic()) }
        val askMic = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            dynamic = granted
            settings.dynamicDip = granted
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Switch(checked = dynamic, onCheckedChange = { on ->
                if (on && !hasMic()) {
                    askMic.launch(Manifest.permission.RECORD_AUDIO)
                } else {
                    dynamic = on
                    settings.dynamicDip = on
                }
            })
            Text("Loudness-aware dips", style = MaterialTheme.typography.bodyLarge)
        }
        Text(
            "Measures the music just before the RJ talks: loud passages get the usual dip, quiet ones (soft " +
                "intros, fade-outs) little or none. Android asks for the microphone permission to measure the " +
                "sound output; nothing is recorded.",
            style = MaterialTheme.typography.bodySmall,
        )
    }
}

@Composable
private fun Section(title: String) {
    Text(title, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 6.dp))
}

@Composable
private fun SliderSetting(
    label: String,
    unit: String,
    initial: Float,
    range: ClosedFloatingPointRange<Float>,
    step: Float,
    decimals: Int,
    help: String,
    onChange: (Float) -> Unit,
) {
    var value by remember { mutableFloatStateOf(initial) }
    val steps = ((range.endInclusive - range.start) / step).roundToInt() - 1
    Column(Modifier.fillMaxWidth()) {
        Text("$label: ${"%.${decimals}f".format(value)} $unit", style = MaterialTheme.typography.bodyLarge)
        Slider(
            value = value,
            onValueChange = { value = (Math.round(it / step) * step) },
            onValueChangeFinished = { onChange(value) },
            valueRange = range,
            steps = steps.coerceAtLeast(0),
        )
        Text(help, style = MaterialTheme.typography.bodySmall)
    }
}

@Composable
private fun ModelPicker(settings: RJSettings) {
    var selected by remember { mutableStateOf(settings.model) }
    Column {
        Text("Claude model", style = MaterialTheme.typography.bodyLarge)
        RJSettings.MODELS.forEach { (id, label) ->
            Row(verticalAlignment = Alignment.CenterVertically) {
                RadioButton(selected = selected == id, onClick = {
                    selected = id
                    settings.model = id
                })
                Text(label)
            }
        }
    }
}

private fun testLine(host: Host) =
    "This is ${host.rjName}, checking the levels. If you can hear me clearly over the music, we're in business."
