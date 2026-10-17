package com.example.spotifyrj.rj

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioTrack
import android.media.audiofx.LoudnessEnhancer
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import com.k2fsa.sherpa.onnx.GeneratedAudio
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsKokoroModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

/**
 * The RJ's voice on the phone: Kokoro v1.0 running on-device through sherpa-onnx.
 *
 * The model files (~360 MB) live in the app's external files folder, copied there over USB:
 *   /sdcard/Android/data/com.example.spotifyrj/files/kokoro/
 *
 * One instance is shared app-wide (see [RJ]), so the big model is only ever loaded once.
 */
class RJVoice(private val context: Context, private val settings: RJSettings) {
    private val dir = File(context.getExternalFilesDir(null), "kokoro")
    private var tts: OfflineTts? = null
    private var loadedModel: String? = null // which model file [tts] was loaded from
    private val lock = Mutex() // one load/generation at a time; the native model isn't shared safely

    val isInstalled: Boolean get() = File(dir, "model.onnx").exists()
    val isLoaded: Boolean get() = tts != null

    /** The model file to use: the lighter int8 one if chosen in Settings and on the phone, else the full one. */
    private fun wantedModel(): String =
        if (settings.lightVoiceModel && File(dir, LIGHT_MODEL).exists()) LIGHT_MODEL else FULL_MODEL

    /** Loads the model into memory (takes a few seconds; done once, again if Settings switch models). */
    suspend fun load() = lock.withLock { loadLocked() }

    private suspend fun loadLocked() = withContext(Dispatchers.Default) {
        val model = wantedModel()
        if (tts != null && loadedModel == model) return@withContext
        check(isInstalled) { "Voice model not found in $dir" }
        tts?.release() // switching models: free the old one first (they're big)
        tts = null
        val t0 = SystemClock.elapsedRealtime()
        val kokoro = OfflineTtsKokoroModelConfig(
            model = "$dir/$model",
            voices = "$dir/voices.bin",
            tokens = "$dir/tokens.txt",
            dataDir = "$dir/espeak-ng-data",
            lexicon = "$dir/lexicon-us-en.txt",
            lang = "en-us",
        )
        tts = OfflineTts(
            assetManager = null, // load from the file paths above, not from the APK
            config = OfflineTtsConfig(
                model = OfflineTtsModelConfig(kokoro = kokoro, numThreads = NUM_THREADS, provider = "cpu"),
            ),
        )
        loadedModel = model
        android.util.Log.i("SpotifyRJ", "voice model loaded: $model (${SystemClock.elapsedRealtime() - t0}ms)")
    }

    /**
     * Renders the whole line to audio before it's played, so playback never stalls. In [host]'s voice
     * (speaker and pitch) at [speed].
     *
     * Pitch, as on the PC: Kokoro has no pitch control, so we resample. Squeezing the waveform by
     * [Host.pitch] raises the pitch and speeds it up, so Kokoro speaks slower by the same factor first.
     */
    suspend fun synth(text: String, host: Host, speed: Float = settings.voiceSpeedFor(host)): GeneratedAudio = lock.withLock {
        loadLocked()
        withContext(Dispatchers.Default) {
            val kokoroSpeed = (speed / host.pitch).coerceIn(0.5f, 2.0f)
            val t0 = SystemClock.elapsedRealtime()
            val audio = tts!!.generate(text, sid = host.speaker, speed = kokoroSpeed)
            val tookS = (SystemClock.elapsedRealtime() - t0) / 1000.0
            val clipS = audio.samples.size.toDouble() / audio.sampleRate
            android.util.Log.i("SpotifyRJ", "voiced %.1fs in %.1fs (%.2fx real time, %s)"
                .format(java.util.Locale.US, clipS, tookS, clipS / tookS, loadedModel))
            val samples = if (host.pitch == 1f) audio.samples else resample(audio.samples, host.pitch)
            GeneratedAudio(normalize(samples), audio.sampleRate)
        }
    }

    /** Linear-interpolation resample to 1/[pitch] of the length (pitch > 1 = higher and shorter). */
    private fun resample(samples: FloatArray, pitch: Float): FloatArray {
        val n = (samples.size / pitch).toInt()
        if (n < 2 || samples.size < 2) return samples
        val step = (samples.size - 1).toDouble() / (n - 1)
        return FloatArray(n) { i ->
            val pos = i * step
            val j = pos.toInt().coerceAtMost(samples.size - 2)
            val frac = (pos - j).toFloat()
            samples[j] + (samples[j + 1] - samples[j]) * frac
        }
    }

    /**
     * Like [synth], but kept on the phone, so a line that never changes (a station ident) is
     * only voiced once, ever. The file name covers the text, the host's voice and the speed, so
     * changing the voice speed in Settings voices it again.
     */
    suspend fun synthCached(text: String, host: Host): GeneratedAudio {
        val speed = settings.voiceSpeedFor(host)
        val key = "%08x".format("$text|${host.speaker}|${host.pitch}|$speed".hashCode())
        val file = File(cacheDir, "$key.pcm")
        withContext(Dispatchers.IO) { runCatching { readClip(file) }.getOrNull() }?.let { return it }
        val audio = synth(text, host, speed)
        withContext(Dispatchers.IO) { runCatching { writeClip(file, audio) } }
        return audio
    }

    private val cacheDir = File(context.filesDir, "voice-cache")

    /**
     * The station's jingles (assets/jingles/<station>_*.wav, 16-bit, usually stereo), as
     * (name, interleaved samples, channels). Made on the PC by jingle.py and shared with it.
     */
    fun jingles(station: StationInfo): List<Triple<String, GeneratedAudio, Int>> {
        val slug = station.name.lowercase().replace(" ", "_")
        val names = context.assets.list("jingles").orEmpty().filter { it.startsWith("${slug}_") && it.endsWith(".wav") }.sorted()
        return names.mapNotNull { name ->
            runCatching {
                val (audio, channels) = readWav(context.assets.open("jingles/$name").use { it.readBytes() })
                Triple(name.removeSuffix(".wav"), audio, channels)
            }.onFailure { android.util.Log.e("SpotifyRJ", "Couldn't read jingle $name", it) }.getOrNull()
        }
    }

    /**
     * The station's news bulletin jingles (assets/news/<station>_{intro,separator,outro}.wav, made by
     * `jingle.py --news --use`) as name -> (audio, channels); null if any is missing.
     */
    fun newsPieces(station: StationInfo): Map<String, Pair<GeneratedAudio, Int>>? {
        val slug = station.name.lowercase().replace(" ", "_")
        return listOf("intro", "separator", "outro").associateWith { name ->
            try {
                readWav(context.assets.open("news/${slug}_$name.wav").use { it.readBytes() })
            } catch (e: Exception) {
                return null
            }
        }
    }

    /** A 16-bit PCM WAV file: walks the chunks for "fmt " (channels, rate) and "data". */
    private fun readWav(bytes: ByteArray): Pair<GeneratedAudio, Int> {
        val buf = java.nio.ByteBuffer.wrap(bytes).order(java.nio.ByteOrder.LITTLE_ENDIAN)
        var pos = 12 // after "RIFF", size, "WAVE"
        var channels = 1
        var rate = 44100
        while (pos + 8 <= bytes.size) {
            val id = String(bytes, pos, 4, Charsets.US_ASCII)
            val size = buf.getInt(pos + 4)
            if (id == "fmt ") {
                channels = buf.getShort(pos + 10).toInt()
                rate = buf.getInt(pos + 12)
                require(buf.getShort(pos + 22).toInt() == 16) { "only 16-bit WAV is supported" }
            } else if (id == "data") {
                val n = minOf(size, bytes.size - pos - 8) / 2
                val samples = FloatArray(n) { buf.getShort(pos + 8 + it * 2) / 32768f }
                return GeneratedAudio(samples, rate) to channels
            }
            pos += 8 + size + (size and 1)
        }
        error("no audio data in WAV")
    }

    /** Sample rate, sample count, then the float samples. */
    private fun writeClip(file: File, audio: GeneratedAudio) {
        cacheDir.mkdirs()
        val buf = java.nio.ByteBuffer.allocate(8 + audio.samples.size * 4)
        buf.putInt(audio.sampleRate).putInt(audio.samples.size)
        buf.asFloatBuffer().put(audio.samples)
        file.writeBytes(buf.array())
    }

    private fun readClip(file: File): GeneratedAudio {
        val buf = java.nio.ByteBuffer.wrap(file.readBytes())
        val rate = buf.getInt()
        val samples = FloatArray(buf.getInt())
        buf.asFloatBuffer().get(samples)
        return GeneratedAudio(samples, rate)
    }

    /**
     * Scales the clip so its loudest moment sits just under full scale (free, clean gain).
     * Kokoro's output averages about -24 dBFS while mastered music sits around -8 to -12 dBFS,
     * so the rest of the lift comes from LoudnessEnhancer at playback (see [Playing]).
     */
    private fun normalize(samples: FloatArray): FloatArray {
        val peak = samples.maxOfOrNull { kotlin.math.abs(it) } ?: return samples
        if (peak <= 0f) return samples
        val gain = 0.95f / peak
        return FloatArray(samples.size) { samples[it] * gain }
    }

    /** Presses a media key (e.g. KeyEvent.KEYCODE_MEDIA_NEXT) for whichever media app is active: Spotify. */
    fun mediaKey(code: Int) {
        val am = context.getSystemService(AudioManager::class.java)
        am.dispatchMediaKeyEvent(android.view.KeyEvent(android.view.KeyEvent.ACTION_DOWN, code))
        am.dispatchMediaKeyEvent(android.view.KeyEvent(android.view.KeyEvent.ACTION_UP, code))
    }

    /** Plays the audio and waits until it finishes (used by the test button, with the unsaved boost). */
    suspend fun play(audio: GeneratedAudio, boostDb: Float = settings.voiceBoostDb) {
        val playing = Playing(audio, dip = true, delayMs = 0, boostDb = boostDb)
        try {
            playing.awaitEnd()
        } finally {
            playing.stop()
        }
    }

    /**
     * Starts playing in the background; the caller must [Playing.stop] it when done.
     * [dip]: hold audio focus so Android dips Spotify (off when we lower Spotify's own volume instead).
     * [delayMs]: start the voice this long after the dip begins, so the music is already down.
     */
    fun start(
        audio: GeneratedAudio, dip: Boolean = true, delayMs: Long = 0,
        channels: Int = 1, boostDb: Float = settings.voiceBoostDb,
    ): Playing = Playing(audio, dip, delayMs, boostDb, channels)

    /**
     * One RJ clip playing. While it plays we hold "transient, may duck" audio focus, so Android
     * lowers Spotify. If Spotify takes focus back (it does when it starts the next song), we
     * immediately ask for it again, keeping Spotify ducked under the RJ's last words. Stopping
     * releases focus, and Android brings Spotify back up smoothly: the "swell".
     */
    inner class Playing(audio: GeneratedAudio, private val dip: Boolean, delayMs: Long, boostDb: Float, channels: Int = 1) {
        private val audioManager = context.getSystemService(AudioManager::class.java)
        private val mainHandler = Handler(Looper.getMainLooper())
        private val attributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_MEDIA)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        @Volatile private var stopped = false
        private val focus: AudioFocusRequest = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK)
            .setAudioAttributes(attributes)
            .setWillPauseWhenDucked(false)
            .setOnAudioFocusChangeListener({ change ->
                if (!stopped && (change == AudioManager.AUDIOFOCUS_LOSS || change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT)) {
                    android.util.Log.i("SpotifyRJ", "  Spotify took audio focus (change=$change); re-requesting to keep it dipped")
                    mainHandler.post { if (!stopped) audioManager.requestAudioFocus(focus) }
                }
            }, mainHandler)
            .build()
        private val track: AudioTrack
        private val enhancer: LoudnessEnhancer?
        private var endsAt: Long // SystemClock.elapsedRealtime()

        init {
            val samples = audio.samples
            if (dip) audioManager.requestAudioFocus(focus)
            track = AudioTrack.Builder()
                .setAudioAttributes(attributes)
                .setAudioFormat(
                    AudioFormat.Builder()
                        .setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
                        .setSampleRate(audio.sampleRate)
                        .setChannelMask(if (channels == 2) AudioFormat.CHANNEL_OUT_STEREO else AudioFormat.CHANNEL_OUT_MONO)
                        .build()
                )
                .setTransferMode(AudioTrack.MODE_STATIC)
                .setBufferSizeInBytes(samples.size * 4)
                .build()
            track.write(samples, 0, samples.size, AudioTrack.WRITE_BLOCKING)
            // Radio-style loudness: boost by the chosen dB with built-in compression/limiting, so it
            // gets louder without clipping. (Some devices may not support it; then we play as-is.)
            enhancer = runCatching {
                LoudnessEnhancer(track.audioSessionId).apply {
                    setTargetGain((boostDb * 100).toInt()) // millibels
                    enabled = true
                }
            }.getOrNull()
            if (delayMs > 0) mainHandler.postDelayed({ if (!stopped) track.play() }, delayMs) else track.play()
            endsAt = SystemClock.elapsedRealtime() + delayMs + samples.size / channels * 1000L / audio.sampleRate
        }

        /** Milliseconds of speech left. */
        fun remainingMs(): Long = endsAt - SystemClock.elapsedRealtime()

        suspend fun awaitEnd() = delay(maxOf(remainingMs(), 0) + 200)

        fun stop() {
            if (stopped) return
            endsAt = SystemClock.elapsedRealtime()
            stopped = true
            track.stop()
            enhancer?.release()
            track.release()
            if (dip) audioManager.abandonAudioFocusRequest(focus)
        }
    }

    fun release() {
        tts?.release()
        tts = null
    }

    companion object {
        // The Dimensity 810 has 2 fast cores + 6 slow ones; on-device tests showed 2/4/6 threads
        // run at the same speed (~2.2x real time), so 2 leaves the other cores free.
        const val NUM_THREADS = 2
        const val FULL_MODEL = "model.onnx" // kokoro-multi-lang-v1_0, 310 MB
        const val LIGHT_MODEL = "model.int8.onnx" // kokoro-int8-multi-lang-v1_0, 114 MB (same voices and tokens)
    }
}
