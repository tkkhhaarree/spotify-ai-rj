package com.example.spotifyrj.rj

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.util.Log
import com.example.spotifyrj.MainActivity
import com.example.spotifyrj.spotify.SpotifyApi
import com.example.spotifyrj.spotify.SpotifyAuth
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch

/**
 * Keeps the RJ on air in the background: a foreground service with an "RJ on air"
 * notification (with a Stop button), holding a partial wake lock so polling and voice
 * generation keep running with the screen off.
 */
class RJService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private var show: Job? = null
    private var wakeLock: PowerManager.WakeLock? = null
    private var onAir: OnAir? = null

    /**
     * Debug builds only: lets the PC trigger a test drop-in over USB, at a spot in a song we choose:
     *   adb shell am broadcast -a com.example.spotifyrj.TEST_DROPIN
     */
    private val testReceiver = object : android.content.BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == ACTION_TEST_NEWS) onAir?.newsSoon() else scope.launch { onAir?.testDropIn() }
        }
    }

    override fun onCreate() {
        super.onCreate()
        if (com.example.spotifyrj.BuildConfig.DEBUG) {
            registerReceiver(testReceiver, android.content.IntentFilter(ACTION_TEST_DROPIN).apply { addAction(ACTION_TEST_NEWS) })
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_SKIP) {
            RJ.requestSkip()
            return START_NOT_STICKY
        }
        if (intent?.action == ACTION_STOP) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (show != null) return START_NOT_STICKY // already on air

        createChannel()
        val notification = buildNotification("Starting...")
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK)
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "SpotifyRJ:onAir")
            .apply { acquire() }

        RJ.onAir.value = true
        // Loudness meter for loudness-aware dips (only if the permission was granted on the main screen).
        if (checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) == android.content.pm.PackageManager.PERMISSION_GRANTED) {
            RJ.meter.start()
        }
        scope.launch { RJ.status.collectLatest { updateNotification(it) } }
        show = scope.launch {
            val api = SpotifyApi(SpotifyAuth.get(this@RJService))
            val onAir = OnAir(
                api, RJ.writer(this@RJService), RJ.voice(this@RJService), RJ.settings(this@RJService),
                Lyrics(java.io.File(filesDir, "lyrics")),
            ) { RJ.status.value = it }
            this@RJService.onAir = onAir
            try {
                onAir.run()
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                Log.e("SpotifyRJ", "RJ show stopped", e)
                RJ.status.value = "Stopped: ${e.message}"
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        if (com.example.spotifyrj.BuildConfig.DEBUG) runCatching { unregisterReceiver(testReceiver) }
        scope.cancel()
        wakeLock?.takeIf { it.isHeld }?.release()
        RJ.onAir.value = false
        if (!RJ.status.value.startsWith("Stopped")) RJ.status.value = "Off air" // keep the reason visible
        super.onDestroy()
    }

    private fun createChannel() {
        val channel = NotificationChannel(CHANNEL_ID, "RJ on air", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
    }

    private fun buildNotification(text: String): Notification {
        val openApp = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val stop = PendingIntent.getService(
            this, 1, Intent(this, RJService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("${onAir?.host?.rjName ?: RJ.settings(this).currentHost.rjName} is on air")
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(openApp)
            .setOngoing(true)
            .addAction(Notification.Action.Builder(null, "Skip", PendingIntent.getService(
                this, 2, Intent(this, RJService::class.java).setAction(ACTION_SKIP), PendingIntent.FLAG_IMMUTABLE,
            )).build())
            .addAction(Notification.Action.Builder(null, "Stop", stop).build())
            .build()
    }

    private fun updateNotification(text: String) {
        getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, buildNotification(text))
    }

    companion object {
        private const val CHANNEL_ID = "rj_on_air"
        private const val NOTIFICATION_ID = 1
        private const val ACTION_STOP = "com.example.spotifyrj.STOP"
        private const val ACTION_SKIP = "com.example.spotifyrj.SKIP"
        private const val ACTION_TEST_DROPIN = "com.example.spotifyrj.TEST_DROPIN"
        private const val ACTION_TEST_NEWS = "com.example.spotifyrj.TEST_NEWS"

        fun start(context: Context) {
            context.startForegroundService(Intent(context, RJService::class.java))
        }

        fun stop(context: Context) {
            context.startService(Intent(context, RJService::class.java).setAction(ACTION_STOP))
        }
    }
}
