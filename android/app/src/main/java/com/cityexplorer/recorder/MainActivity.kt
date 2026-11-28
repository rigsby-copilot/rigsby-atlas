package com.cityexplorer.recorder

import android.Manifest
import android.app.Activity
import android.content.pm.PackageManager
import android.graphics.Typeface
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.InputType
import android.util.TypedValue
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast

/**
 * The only screen: location permission and Start/Stop, the server URL and token, and the upload
 * status (fixes waiting, last upload, last error) with an "Upload now" button.
 */
class MainActivity : Activity() {
    private val handler = Handler(Looper.getMainLooper())
    private lateinit var recordingText: TextView
    private lateinit var permissionButton: Button
    private lateinit var recordButton: Button
    private lateinit var urlField: EditText
    private lateinit var tokenField: EditText
    private lateinit var uploadText: TextView

    private val refresher = object : Runnable {
        override fun run() {
            refresh()
            handler.postDelayed(this, 1_000)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(buildLayout())
        loadServerFields()
    }

    override fun onResume() {
        super.onResume()
        Uploader.kick(this)
        handler.post(refresher)
    }

    override fun onPause() {
        handler.removeCallbacks(refresher)
        super.onPause()
    }

    private fun buildLayout(): ScrollView {
        val pad = dp(20)
        val column = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(pad, pad, pad, pad)
        }
        column.addView(TextView(this).apply {
            text = getString(R.string.app_name)
            setTextSize(TypedValue.COMPLEX_UNIT_SP, 26f)
            typeface = Typeface.DEFAULT_BOLD
        })

        column.addView(heading("Recording"))
        recordingText = body()
        column.addView(recordingText)
        permissionButton = button("Allow location") { requestLocationPermission() }
        column.addView(permissionButton)
        recordButton = button("Start recording") { toggleRecording() }
        column.addView(recordButton)

        column.addView(heading("Server"))
        urlField = EditText(this).apply {
            hint = "http://192.168.1.20:8000"
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            isSingleLine = true
        }
        column.addView(urlField)
        tokenField = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            typeface = Typeface.MONOSPACE
            isSingleLine = true
        }
        column.addView(tokenField)
        column.addView(button("Save server") { saveServer() })

        column.addView(heading("Upload"))
        uploadText = body()
        column.addView(uploadText)
        column.addView(button("Upload now") {
            Uploader.kick(this)
            handler.postDelayed({ refresh() }, 1_000)
        })

        return ScrollView(this).apply {
            addView(column)
            // Android 15+ draws apps edge to edge: keep content clear of the status and navigation bars.
            setOnApplyWindowInsetsListener { view, insets ->
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime())
                    view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                } else {
                    @Suppress("DEPRECATION")
                    view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop, insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
                }
                insets
            }
        }
    }

    private fun refresh() {
        val store = FixStore.get(this)
        val permission = Recorder.permission(this)
        val recording = Recorder.isRecording(this)
        val active = store.activeSession()

        val permissionText = when (permission) {
            Recorder.Permission.GRANTED -> "precise"
            Recorder.Permission.COARSE_ONLY -> "approximate only (allow precise for useful rides)"
            Recorder.Permission.DENIED -> "not allowed"
        }
        val state = when {
            recording -> "recording ride ${active?.let { RecordingRules.shortId(it.sessionId) }.orEmpty()}"
            active != null -> "interrupted (tap Start recording to resume ride ${RecordingRules.shortId(active.sessionId)})"
            else -> "stopped"
        }
        val lastFix = RecorderService.lastFix?.let { fix ->
            ago(fix.recordedAt) + (fix.accuracy?.let { " (±${it.toInt()} m)" } ?: "")
        } ?: "none yet"
        val warnings = buildString {
            if (Recorder.chooseProvider(this@MainActivity) == null) append("\nLocation is OFF in phone settings")
            RecorderService.lastStartError?.let { append("\nCould not start: $it") }
        }
        recordingText.text = "Permission: $permissionText\nState: $state\nLast fix: $lastFix$warnings"
        permissionButton.visibility = if (permission == Recorder.Permission.GRANTED) View.GONE else View.VISIBLE
        recordButton.text = if (recording) "Stop recording" else "Start recording"

        val settings = Settings.get(this)
        val target = settings.target()
        val waiting = store.count()
        val closing = store.sessionsAwaitingClose().size
        uploadText.text = buildString {
            append(if (target == null) "No server set: fixes stay on the phone until one is saved.\n" else "To ${target.url}\n")
            append("Fixes waiting to upload: $waiting")
            if (closing > 0) append("\nRides waiting to be closed: $closing")
            append("\nLast upload: ")
            append(settings.lastUploadAtMs.takeIf { it > 0 }?.let { ago(it) } ?: "never")
            settings.lastError?.let { append("\nLast error: $it") }
            settings.rejectedTotal.takeIf { it > 0 }?.let { append("\nRejected by the server as invalid: $it fixes") }
        }
    }

    private fun toggleRecording() {
        try {
            if (Recorder.isRecording(this)) {
                Thread { Recorder.stop(this) }.start()
            } else {
                requestNotificationPermission()
                Recorder.start(this)
            }
        } catch (e: Recorder.StartException) {
            Toast.makeText(this, e.message, Toast.LENGTH_LONG).show()
        }
        handler.postDelayed({ refresh() }, 500)
    }

    private fun loadServerFields() {
        val target = Settings.get(this).target()
        urlField.setText(target?.url.orEmpty())
        tokenField.setText("")
        tokenField.hint = if (target != null) "token (blank keeps saved)" else "token"
    }

    private fun saveServer() {
        val settings = Settings.get(this)
        val url = urlField.text.toString()
        if (url.isBlank()) {
            settings.clearTarget()
            Toast.makeText(this, "Server removed; fixes stay on the phone", Toast.LENGTH_SHORT).show()
        } else {
            try {
                settings.setTarget(url, tokenField.text.toString().ifBlank { settings.target()?.token })
                Toast.makeText(this, "Server saved", Toast.LENGTH_SHORT).show()
                Uploader.kick(this)
            } catch (e: IllegalArgumentException) {
                Toast.makeText(this, e.message, Toast.LENGTH_LONG).show()
                return
            }
        }
        loadServerFields()
        refresh()
    }

    private fun requestLocationPermission() {
        requestPermissions(
            arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION),
            REQUEST_LOCATION,
        )
    }

    /** The recording notification (with its Stop button) is hidden on Android 13+ without this. */
    private fun requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), REQUEST_NOTIFICATIONS)
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        refresh()
    }

    private fun ago(epochMs: Long): String {
        val s = ((System.currentTimeMillis() - epochMs) / 1000).coerceAtLeast(0)
        return when {
            s < 90 -> "${s}s ago"
            s < 90 * 60 -> "${s / 60} min ago"
            s < 36 * 3600 -> "${s / 3600} h ago"
            else -> "${s / 86400} days ago"
        }
    }

    private fun heading(text: String) = TextView(this).apply {
        this.text = text
        typeface = Typeface.DEFAULT_BOLD
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 18f)
        setPadding(0, dp(20), 0, dp(4))
    }

    private fun body() = TextView(this).apply {
        setTextSize(TypedValue.COMPLEX_UNIT_SP, 16f)
        setPadding(0, 0, 0, dp(8))
    }

    private fun button(label: String, onClick: () -> Unit) = Button(this).apply {
        text = label
        isAllCaps = false
        setOnClickListener { onClick() }
    }

    private fun dp(value: Int): Int =
        TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, value.toFloat(), resources.displayMetrics).toInt()

    companion object {
        private const val REQUEST_LOCATION = 1
        private const val REQUEST_NOTIFICATIONS = 2
    }
}
