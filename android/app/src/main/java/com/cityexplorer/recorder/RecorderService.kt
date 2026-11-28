package com.cityexplorer.recorder

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.location.Location
import android.location.LocationListener
import android.location.LocationManager
import android.os.Build
import android.os.Bundle
import android.os.HandlerThread
import android.os.IBinder
import android.util.Log

/**
 * Foreground service (type `location`) that writes every location update into [FixStore] for the
 * active session and kicks the [Uploader]. It keeps running with the screen locked (the location
 * foreground service keeps GPS delivery going; no wakelock). Restarted by Android (START_STICKY),
 * it resumes the active session if it was not stopped. Never logs coordinates.
 */
class RecorderService : Service() {
    private lateinit var store: FixStore
    private var thread: HandlerThread? = null
    private var listening = false
    private var sessionId: String? = null
    private var lastNotifyMs = 0L

    private val listener = object : LocationListener {
        override fun onLocationChanged(location: Location) {
            val id = sessionId ?: return
            try {
                lastFix = store.insert(id, location)
                Uploader.kick(this@RecorderService)
                val now = System.currentTimeMillis()
                if (now - lastNotifyMs >= NOTIFY_EVERY_MS) {
                    lastNotifyMs = now
                    getSystemService(NotificationManager::class.java).notify(NOTIFICATION_ID, notification())
                }
            } catch (e: Exception) {
                Log.w(TAG, "Fix not saved: ${e.javaClass.simpleName}")
            }
        }

        // Overridden explicitly: before API 30 these are abstract and the framework calls them.
        override fun onProviderEnabled(provider: String) = Unit
        override fun onProviderDisabled(provider: String) {
            Log.w(TAG, "Provider $provider turned off; recording paused until it is back")
        }
        @Deprecated("Deprecated in Java")
        override fun onStatusChanged(provider: String?, status: Int, extras: Bundle?) = Unit
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        store = FixStore.get(this)
        thread = HandlerThread("city-explorer-location").also { it.start() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            Thread { Recorder.stop(applicationContext) }.start()
            return START_NOT_STICKY
        }
        // ACTION_START from Recorder, or null when Android restarts the sticky service.
        val error = startRecording(store.activeSession())
        if (error != null) {
            running = false
            if (error != NO_SESSION) {
                lastStartError = error
                Log.w(TAG, "Recording could not start: $error")
            }
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        return START_STICKY
    }

    /** Returns null on success or a message for the screen. Always calls startForeground first when possible. */
    private fun startRecording(session: RecordingSession?): String? {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                startForeground(NOTIFICATION_ID, notification(session), ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION)
            } else {
                startForeground(NOTIFICATION_ID, notification(session))
            }
        } catch (e: Exception) {
            // API 31+: ForegroundServiceStartNotAllowedException; API 34+: SecurityException when the
            // app may not use location right now (e.g. restarted while in the background).
            return "Android did not allow recording to start in the background; tap Start recording"
        }
        if (session == null) return NO_SESSION
        if (Recorder.permission(this) == Recorder.Permission.DENIED) return "Location permission is not granted"
        val provider = Recorder.chooseProvider(this) ?: return "Location is turned off in phone settings"
        val lm = getSystemService(LocationManager::class.java) ?: return "No location service on this phone"
        try {
            if (listening) lm.removeUpdates(listener)
            sessionId = session.sessionId
            lm.requestLocationUpdates(
                provider, RecordingRules.INTERVAL_MS, RecordingRules.MIN_DISTANCE_M, listener, thread!!.looper,
            )
            listening = true
        } catch (e: SecurityException) {
            listening = false
            return "Android did not allow location updates; tap Start recording"
        }
        running = true
        return null
    }

    override fun onDestroy() {
        if (listening) {
            try { getSystemService(LocationManager::class.java)?.removeUpdates(listener) } catch (e: Exception) { }
            listening = false
        }
        thread?.quitSafely()
        thread = null
        running = false
        super.onDestroy()
    }

    private fun notification(session: RecordingSession? = store.activeSession()): Notification {
        val manager = getSystemService(NotificationManager::class.java)
        manager.createNotificationChannel(
            NotificationChannel(CHANNEL_ID, "Recording", NotificationManager.IMPORTANCE_LOW),
        )
        val open = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val stop = PendingIntent.getService(
            this, 1, Intent(this, RecorderService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE,
        )
        val waiting = try { store.count() } catch (e: Exception) { 0 }
        return Notification.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_menu_mylocation)
            .setContentTitle("Recording · $waiting fixes waiting to upload")
            .setContentText(session?.let { "Ride ${RecordingRules.shortId(it.sessionId)}" } ?: "Starting…")
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Stop", stop).build())
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .build()
    }

    companion object {
        private const val TAG = "CityExplorerRecorder"
        const val ACTION_START = "com.cityexplorer.recorder.START"
        const val ACTION_STOP = "com.cityexplorer.recorder.STOP"
        private const val CHANNEL_ID = "recording"
        private const val NOTIFICATION_ID = 1
        private const val NOTIFY_EVERY_MS = 3_000L
        private const val NO_SESSION = "no_session"

        /** True while updates are being requested for the active session. */
        @Volatile
        var running: Boolean = false
            private set

        /** The most recent fix recorded by this process (kept after it is uploaded). */
        @Volatile
        var lastFix: Fix? = null
            private set

        /** Why the last start failed, for the screen; cleared on the next Start. */
        @Volatile
        var lastStartError: String? = null
    }
}
