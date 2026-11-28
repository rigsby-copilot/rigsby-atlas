package com.atlas.recorder

/** One buffered location fix. Nullable fields are null when the provider did not report them. */
data class Fix(
    val seq: Long,
    val id: String,
    val sessionId: String,
    val latitude: Double,
    val longitude: Double,
    val recordedAt: Long,
    val accuracy: Double?,
    val speed: Double?,
    val heading: Double?,
    val altitude: Double?,
    val provider: String?,
)

/** A recording session: one Start…Stop on the phone, uploaded as one Atlas ride. */
data class RecordingSession(
    val sessionId: String,
    val startedAt: Long,
    val stoppedAt: Long?,
)

/** Where fixes are uploaded: Atlas's base URL and API token. */
data class ServerTarget(val url: String, val token: String)
