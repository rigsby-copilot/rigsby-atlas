package com.cityexplorer.recorder

import android.content.Context

/**
 * App-private preferences: the server target, and the upload status shown on the screen (kept
 * across restarts so "last upload" still means something after Android kills the app).
 */
class Settings private constructor(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("city_explorer", Context.MODE_PRIVATE)

    fun target(): ServerTarget? {
        val url = prefs.getString(URL, null) ?: return null
        val token = prefs.getString(TOKEN, null) ?: return null
        return ServerTarget(url, token)
    }

    /** Saves the target, or throws IllegalArgumentException if the URL or token is unusable. */
    fun setTarget(url: String?, token: String?) {
        val cleanUrl = UploadRules.normalizeUrl(url)
            ?: throw IllegalArgumentException("Server URL must look like http://192.168.1.20:8000")
        val cleanToken = UploadRules.normalizeToken(token)
            ?: throw IllegalArgumentException("Token is empty or has spaces")
        prefs.edit().putString(URL, cleanUrl).putString(TOKEN, cleanToken).remove(LAST_ERROR).commit()
    }

    fun clearTarget() {
        prefs.edit().remove(URL).remove(TOKEN).remove(LAST_ERROR).commit()
    }

    var lastUploadAtMs: Long
        get() = prefs.getLong(LAST_UPLOAD, 0L)
        set(value) { prefs.edit().putLong(LAST_UPLOAD, value).apply() }

    var lastError: String?
        get() = prefs.getString(LAST_ERROR, null)
        set(value) { prefs.edit().putString(LAST_ERROR, value).apply() }

    /** Fixes City Explorer refused as invalid (they are dropped, since a retry can never succeed). */
    var rejectedTotal: Long
        get() = prefs.getLong(REJECTED, 0L)
        set(value) { prefs.edit().putLong(REJECTED, value).apply() }

    companion object {
        private const val URL = "url"
        private const val TOKEN = "token"
        private const val LAST_UPLOAD = "last_upload_at"
        private const val LAST_ERROR = "last_error"
        private const val REJECTED = "rejected_total"

        @Volatile
        private var instance: Settings? = null

        fun get(context: Context): Settings =
            instance ?: synchronized(this) { instance ?: Settings(context).also { instance = it } }
    }
}
