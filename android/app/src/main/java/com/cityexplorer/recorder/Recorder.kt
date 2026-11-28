package com.cityexplorer.recorder

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.location.LocationManager
import android.os.Build
import android.util.Log
import java.util.UUID

/**
 * Starts and stops recording; used by the screen and the notification's Stop button.
 *
 * The active session is the row in `sessions` with `stopped_at IS NULL` (durable). It is
 * "recording" only while [RecorderService] is running; if the service dies without a stop, the
 * session stays active but interrupted, and the next Start resumes it (same ride).
 */
object Recorder {
    private const val TAG = "CityExplorerRecorder"

    enum class Permission { GRANTED, COARSE_ONLY, DENIED }

    class StartException(message: String) : Exception(message)

    fun permission(context: Context): Permission = when {
        granted(context, Manifest.permission.ACCESS_FINE_LOCATION) -> Permission.GRANTED
        granted(context, Manifest.permission.ACCESS_COARSE_LOCATION) -> Permission.COARSE_ONLY
        else -> Permission.DENIED
    }

    /** The provider to record from: GPS (needs fine), else fused (API 31+), else network; null if none is enabled. */
    fun chooseProvider(context: Context): String? {
        val lm = context.getSystemService(LocationManager::class.java) ?: return null
        val candidates = buildList {
            if (permission(context) == Permission.GRANTED) add(LocationManager.GPS_PROVIDER)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) add(LocationManager.FUSED_PROVIDER)
            add(LocationManager.NETWORK_PROVIDER)
        }
        return candidates.firstOrNull { name -> try { lm.isProviderEnabled(name) } catch (e: Exception) { false } }
    }

    fun isRecording(context: Context): Boolean =
        RecorderService.running && FixStore.get(context).activeSession() != null

    /** Starts recording, or resumes an interrupted session. Call from the foreground app only. */
    @Synchronized
    fun start(context: Context): RecordingSession {
        val app = context.applicationContext
        val store = FixStore.get(app)
        if (permission(app) == Permission.DENIED) throw StartException("Location permission is not granted")
        val active = store.activeSession()
        if (active != null && RecorderService.running) return active
        if (chooseProvider(app) == null) throw StartException("Location is turned off in phone settings")

        val sessionId = active?.sessionId ?: UUID.randomUUID().toString()
        val session = store.openSession(sessionId, System.currentTimeMillis())
        RecorderService.lastStartError = null
        try {
            app.startForegroundService(Intent(app, RecorderService::class.java).setAction(RecorderService.ACTION_START))
        } catch (e: Exception) {
            throw StartException("Android refused to start recording (${e.javaClass.simpleName})")
        }
        Log.i(TAG, "Recording ${if (active != null) "resumed" else "started"} (session ${RecordingRules.shortId(sessionId)})")
        return session
    }

    /** Stops recording and closes the active session. Returns it, or null if nothing was active. */
    @Synchronized
    fun stop(context: Context): RecordingSession? {
        val app = context.applicationContext
        val store = FixStore.get(app)
        app.stopService(Intent(app, RecorderService::class.java))
        val active = store.activeSession() ?: return null
        store.stopSession(active.sessionId, System.currentTimeMillis())
        Log.i(TAG, "Recording stopped (session ${RecordingRules.shortId(active.sessionId)})")
        Uploader.kick(app) // uploads the rest and closes the ride on City Explorer
        return store.session(active.sessionId)
    }

    private fun granted(context: Context, permission: String) =
        context.checkSelfPermission(permission) == PackageManager.PERMISSION_GRANTED
}
