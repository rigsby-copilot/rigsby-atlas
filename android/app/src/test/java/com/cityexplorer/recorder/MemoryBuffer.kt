package com.cityexplorer.recorder

import java.util.UUID

/** An in-memory [UploadBuffer] with the same rules as [FixStore], for JVM tests. */
class MemoryBuffer {
    private val fixes = mutableListOf<Fix>()
    private val sessions = linkedMapOf<String, RecordingSession>()
    private val closed = mutableSetOf<String>()
    private var nextSeq = 1L

    /** Every fix ever recorded, uploaded or not (what City Explorer should end up with). */
    val recorded = mutableListOf<Fix>()

    val buffer: UploadBuffer = object : UploadBuffer {
        override fun oldestFixes(limit: Int) = fixes.sortedBy { it.seq }.take(limit)
        override fun session(sessionId: String) = sessions[sessionId]
        override fun deleteUploaded(upToSeq: Long, now: Long) { fixes.removeAll { it.seq <= upToSeq } }
        override fun sessionsAwaitingClose() = sessions.values.filter { s ->
            s.stoppedAt != null && s.sessionId !in closed && fixes.none { it.sessionId == s.sessionId }
        }
        override fun markRideClosed(sessionId: String) { closed += sessionId }
    }

    fun start(sessionId: String = UUID.randomUUID().toString(), at: Long): String {
        sessions[sessionId] = RecordingSession(sessionId, at, null)
        return sessionId
    }

    fun stop(sessionId: String, at: Long) {
        sessions[sessionId] = sessions.getValue(sessionId).copy(stoppedAt = at)
    }

    fun record(sessionId: String, lat: Double, lon: Double, at: Long): Fix {
        val fix = Fix(
            nextSeq++, UUID.randomUUID().toString(), sessionId, lat, lon, at,
            accuracy = 5.0, speed = 8.0, heading = 90.0, altitude = 920.0, provider = "gps",
        )
        fixes += fix
        recorded += fix
        return fix
    }

    fun pending(): Int = fixes.size
    fun isClosed(sessionId: String) = sessionId in closed
}
