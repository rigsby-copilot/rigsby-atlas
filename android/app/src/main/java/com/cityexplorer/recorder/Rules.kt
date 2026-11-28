package com.cityexplorer.recorder

import java.net.URI
import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

/** Pure recording rules (no Android types, unit-tested on the JVM). */
object RecordingRules {
    /** One fix a second, with no minimum distance: City Explorer's matcher wants dense fixes. */
    const val INTERVAL_MS = 1_000L
    const val MIN_DISTANCE_M = 0f

    /** Stopped sessions whose ride is closed and fixes are uploaded are kept this long, then deleted. */
    const val STOPPED_SESSION_RETENTION_MS = 60 * 60 * 1000L

    private val ISO = DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'").withZone(ZoneOffset.UTC)

    /** ISO-8601 UTC with milliseconds, e.g. `2026-11-28T10:00:00.123Z`. */
    fun iso(epochMs: Long): String = ISO.format(Instant.ofEpochMilli(epochMs))

    /** First 8 characters of a session id, for the screen and logs. */
    fun shortId(sessionId: String): String = sessionId.take(8)
}

/**
 * Pure rules for uploading the buffer to City Explorer (no Android types, unit-tested on the JVM).
 *
 * The wire contract is City Explorer's ride API, unchanged: one ride per recording session with id
 * `phone-<session_id>`, created idempotently by `POST /rides/start`, fixes posted to
 * `POST /rides/{id}/observations` (idempotent on fix id), and `POST /rides/{id}/stop` once the
 * session is stopped and every fix is uploaded. Rides recorded earlier through Rigsby keep their
 * `rigsby-` ids.
 */
object UploadRules {
    const val RIDE_PREFIX = "phone-"
    const val RIDE_SOURCE = "phone"
    const val DEVICE_SOURCE = "city-explorer-android"

    /** Fixes read from the buffer per step, and per observations request (City Explorer accepts 5000). */
    const val PAGE = 1_000
    const val BATCH = 500

    /** Minimum time between upload passes, so fixes recorded every second go up in small batches. */
    const val UPLOAD_EVERY_MS = 3_000L
    const val MAX_BACKOFF_MS = 60_000L

    fun rideId(sessionId: String): String = RIDE_PREFIX + sessionId

    /** A ride still open on City Explorer, which the phone closes once its session has stopped. */
    fun isOpen(rideStatus: String?): Boolean = rideStatus == "RECORDING" || rideStatus == "PAUSED"

    /** 3 s, 6 s, 12 s … capped at 60 s, after [failures] consecutive failed passes (>= 1). */
    fun backoffMs(failures: Int): Long {
        val shift = (failures - 1).coerceIn(0, 10)
        return (UPLOAD_EVERY_MS shl shift).coerceAtMost(MAX_BACKOFF_MS)
    }

    /** One observations request: up to [BATCH] fixes of one session, in recording order. */
    data class Batch(val sessionId: String, val rideId: String, val fixes: List<Fix>)

    /**
     * Splits a page of fixes (oldest first) into requests: grouped by session, sessions in the
     * order they were first recorded, each group chunked to [BATCH].
     */
    fun batches(fixes: List<Fix>, batchSize: Int = BATCH): List<Batch> =
        fixes.groupBy { it.sessionId }.flatMap { (sessionId, items) ->
            items.chunked(batchSize).map { Batch(sessionId, rideId(sessionId), it) }
        }

    /**
     * `http(s)://host[:port][/path]` with no trailing slash, or null when [input] is not such a URL.
     * Query strings, fragments and user info are rejected: the token travels in a header only.
     */
    fun normalizeUrl(input: String?): String? {
        val text = input?.trim()?.trimEnd('/') ?: return null
        if (text.isEmpty()) return null
        val uri = try { URI(text) } catch (e: Exception) { return null }
        val scheme = uri.scheme?.lowercase() ?: return null
        if (scheme != "http" && scheme != "https") return null
        if (uri.host.isNullOrEmpty() || uri.rawQuery != null || uri.rawFragment != null || uri.rawUserInfo != null) return null
        return text
    }

    /** The trimmed token, or null when it is empty or contains whitespace. */
    fun normalizeToken(input: String?): String? =
        input?.trim()?.takeIf { it.isNotEmpty() && it.none(Char::isWhitespace) }
}
