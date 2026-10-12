package com.example.spotifyrj

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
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
import com.example.spotifyrj.rj.RJSettings
import com.example.spotifyrj.rj.RJVoice
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

/** All the RJ's tunable settings. Changes are saved immediately and apply to the next link. */
@Composable
fun SettingsScreen(settings: RJSettings, voice: RJVoice) {
    val scope = rememberCoroutineScope()
    // Bumped by "Reset to defaults" so every control re-reads its saved value.
    var generation by remember { mutableIntStateOf(0) }
    var testStatus by remember { mutableStateOf("") }
    var testing by remember { mutableStateOf(false) }

    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Settings", style = MaterialTheme.typography.headlineSmall)

        Section("Voice")
        key(generation) {
            SliderSetting(
                label = "RJ voice volume", unit = "dB boost", initial = settings.voiceBoostDb,
                range = 0f..15f, step = 1f, decimals = 0,
                help = "Louder RJ, with compression so it never distorts.",
            ) { settings.voiceBoostDb = it }
            SliderSetting(
                label = "Voice speed", unit = "×", initial = settings.voiceSpeed,
                range = 0.8f..1.6f, step = 0.02f, decimals = 2,
                help = "Applies to newly voiced links.",
            ) { settings.voiceSpeed = it }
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
                            val audio = voice.synth(TEST_LINE)
                            testStatus = "Playing..."
                            voice.play(audio)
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

        Section("Transitions")
        key(generation) {
            SliderSetting(
                label = "RJ starts talking", unit = "s before the song ends", initial = settings.talkOverSeconds,
                range = 0f..25f, step = 1f, decimals = 0,
                help = "How much of the ending the RJ talks over (the music dips while he talks).",
            ) { settings.talkOverSeconds = it }
            SliderSetting(
                label = "Next song starts", unit = "s before the RJ finishes", initial = settings.overlapSeconds,
                range = 0f..10f, step = 0.5f, decimals = 1,
                help = "The next song comes in quietly under the RJ's closing words.",
            ) { settings.overlapSeconds = it }
            SliderSetting(
                label = "Next song back to full volume", unit = "s after the RJ finishes", initial = settings.holdDipSeconds,
                range = 0f..5f, step = 0.5f, decimals = 1,
                help = "How long the next song stays dipped after the RJ's last word.",
            ) { settings.holdDipSeconds = it }
            SliderSetting(
                label = "Prepare the link", unit = "s ahead", initial = settings.leadSeconds,
                range = 45f..150f, step = 5f, decimals = 0,
                help = "Writing + voicing takes ~40 s on this phone; keep this comfortably higher.",
            ) { settings.leadSeconds = it }
        }

        Section("Writing")
        key(generation) {
            SliderSetting(
                label = "Time check", unit = "every Nth link", initial = settings.timeCheckEvery.toFloat(),
                range = 1f..10f, step = 1f, decimals = 0,
                help = "1 = every link mentions the time.",
            ) { settings.timeCheckEvery = it.roundToInt() }
            ModelPicker(settings)
        }

        HorizontalDivider()
        OutlinedButton(onClick = {
            settings.resetToDefaults()
            generation++
        }) { Text("Reset to defaults") }
        Text(
            "The dip depth and fade speed themselves are set by Android (audio focus ducking); " +
                "these settings control when each part of the transition happens.",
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

private const val TEST_LINE =
    "This is RJ Nova, checking the levels. If you can hear me clearly over the music, we're in business."
