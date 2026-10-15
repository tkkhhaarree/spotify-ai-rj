package com.example.spotifyrj.rj

import android.media.audiofx.Visualizer
import android.os.SystemClock
import android.util.Log
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlin.math.log10
import kotlin.math.pow

/**
 * How loud the phone's sound output is right now, for loudness-aware dips: the RJ shouldn't dip
 * a quiet passage the way he dips a loud chorus.
 *
 * Uses Android's Visualizer on the global output mix (audio session 0) in peak/RMS measurement
 * mode: it reports levels only, nothing is recorded. Spotify blocks apps from capturing its audio,
 * but the output-mix level still reflects it. Needs the RECORD_AUDIO permission (an Android rule
 * for Visualizer), and some phones restrict session 0: then [available] stays false and the show
 * uses its fixed dip.
 */
class LevelMeter {
    /** One reading: average (RMS) and peak level in dB relative to full scale (0 dB = loudest). */
    data class Reading(val atMs: Long, val rmsDb: Double, val peakDb: Double)

    private var visualizer: Visualizer? = null
    private var job: Job? = null
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private val recent = ArrayDeque<Reading>()

    /** The latest reading, for the on-screen meter (null until it's running). */
    val latest = MutableStateFlow<Reading?>(null)

    /** Why it isn't running, if it isn't (shown on screen). */
    val problem = MutableStateFlow<String?>(null)

    val available: Boolean get() = visualizer != null

    /** Starts measuring. Safe to call again; returns false (and sets [problem]) if the phone won't allow it. */
    @Synchronized
    fun start(): Boolean {
        if (visualizer != null) return true
        return try {
            val v = Visualizer(0)
            v.measurementMode = Visualizer.MEASUREMENT_MODE_PEAK_RMS
            v.scalingMode = Visualizer.SCALING_MODE_AS_PLAYED
            v.enabled = true
            visualizer = v
            problem.value = null
            job = scope.launch { sample(v) }
            true
        } catch (e: Exception) { // SecurityException without permission; RuntimeException if session 0 is restricted
            Log.w(TAG, "Loudness meter unavailable", e)
            problem.value = "Can't measure the output on this phone (${e.javaClass.simpleName}: ${e.message})"
            false
        }
    }

    @Synchronized
    fun stop() {
        job?.cancel()
        job = null
        runCatching { visualizer?.enabled = false; visualizer?.release() }
        visualizer = null
        latest.value = null
    }

    /** What's playing, for the calibration log ("Tubthumping 3:12"). Set by the show. */
    @Volatile var label: String = ""

    private suspend fun sample(v: Visualizer) {
        val m = Visualizer.MeasurementPeakRms()
        var nextLog = 0L
        while (scope.isActive) {
            // Calibration log, once a second (logcat only, tag SpotifyRJLevel): the 2 s level and where we are.
            val now = SystemClock.elapsedRealtime()
            if (now >= nextLog) {
                nextLog = now + 1000
                averageDb(2000)?.let { Log.i(LOG_TAG, "%.1f dB  %s".format(java.util.Locale.US, it, label)) }
            }
            try {
                if (v.getMeasurementPeakRms(m) == Visualizer.SUCCESS) {
                    // Values are in millibels (1/100 dB) relative to full scale; -9600 means silence.
                    val reading = Reading(SystemClock.elapsedRealtime(), m.mRms / 100.0, m.mPeak / 100.0)
                    synchronized(recent) {
                        recent.addLast(reading)
                        while (recent.isNotEmpty() && reading.atMs - recent.first().atMs > KEEP_MS) recent.removeFirst()
                    }
                    latest.value = reading
                }
            } catch (e: Exception) {
                Log.w(TAG, "Loudness reading failed", e)
            }
            delay(SAMPLE_MS)
        }
    }

    /**
     * The music's loudness over the last [windowMs] (an energy average of the RMS readings, in dB),
     * or null if there aren't enough readings. Call it just before the RJ talks, so his voice isn't counted.
     */
    fun averageDb(windowMs: Long = 2000): Double? {
        val now = SystemClock.elapsedRealtime()
        val window = synchronized(recent) { recent.filter { now - it.atMs <= windowMs } }
        if (window.size < MIN_READINGS) return null
        val meanPower = window.map { 10.0.pow(it.rmsDb / 10) }.average()
        return if (meanPower <= 0) SILENCE_DB else 10 * log10(meanPower)
    }

    companion object {
        private const val TAG = "SpotifyRJ"
        private const val LOG_TAG = "SpotifyRJLevel"
        private const val SAMPLE_MS = 100L
        private const val KEEP_MS = 5000L
        private const val MIN_READINGS = 5
        const val SILENCE_DB = -96.0
    }
}
