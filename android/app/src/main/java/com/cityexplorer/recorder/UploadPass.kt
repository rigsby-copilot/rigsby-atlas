package com.cityexplorer.recorder

/** The on-phone buffer, as the upload pass sees it ([FixStore] on the phone, a fake in tests). */
interface UploadBuffer {
    /** The oldest buffered fixes, in recording (seq) order, at most [limit]. */
    fun oldestFixes(limit: Int): List<Fix>
    fun session(sessionId: String): RecordingSession?
    /** Deletes fixes with seq <= [upToSeq]; called only after City Explorer has stored them. */
    fun deleteUploaded(upToSeq: Long, now: Long)
    /** Stopped sessions with no fixes left whose ride is not closed yet. */
    fun sessionsAwaitingClose(): List<RecordingSession>
    fun markRideClosed(sessionId: String)
}

/** City Explorer's ride API ([CityExplorerClient] over HTTP). Every call throws [UploadException] on failure. */
interface RideApi {
    fun startRide(rideId: String, startedAt: Long)
    /** Returns how many fixes City Explorer rejected as invalid (they will never be accepted). */
    fun addObservations(rideId: String, fixes: List<Fix>): Int
    /** The ride's status, or null when City Explorer has no such ride. */
    fun rideStatus(rideId: String): String?
    fun stopRide(rideId: String, endedAt: Long)
}

class UploadException(message: String, val status: Int? = null) : Exception(message)

/**
 * One upload pass, oldest fixes first:
 *   1. create each session's ride (idempotent on ride id)      POST /rides/start
 *   2. upload its fixes (idempotent on fix id)                 POST /rides/{id}/observations
 *   3. delete them from the buffer, only after step 2 succeeded
 *   4. for each stopped session with nothing left to upload, stop its ride if it is still open
 *      (City Explorer then processes it) and remember that it is closed.
 * A failure anywhere throws and leaves the fixes on the phone; the next pass repeats the work
 * harmlessly, so nothing is lost or stored twice. A session that is still active keeps its ride open.
 *
 * Keep one instance per server target: it remembers which rides it has already created.
 * Not thread-safe; the caller runs one pass at a time.
 */
class UploadPass(
    private val buffer: UploadBuffer,
    private val api: RideApi,
    private val now: () -> Long = System::currentTimeMillis,
) {
    data class Result(val uploaded: Int, val rejected: Int, val closedRides: List<String>)

    private val startedRides = HashSet<String>()

    fun run(): Result {
        var uploaded = 0
        var rejected = 0
        while (true) {
            val fixes = buffer.oldestFixes(UploadRules.PAGE)
            if (fixes.isEmpty()) break
            for (batch in UploadRules.batches(fixes)) {
                if (batch.rideId !in startedRides) {
                    val startedAt = buffer.session(batch.sessionId)?.startedAt ?: batch.fixes.first().recordedAt
                    api.startRide(batch.rideId, startedAt)
                    startedRides += batch.rideId
                }
                try {
                    rejected += api.addObservations(batch.rideId, batch.fixes)
                } catch (e: UploadException) {
                    // e.g. the ride was deleted on City Explorer: create it again next pass.
                    if (e.status == 404) startedRides -= batch.rideId
                    throw e
                }
            }
            buffer.deleteUploaded(fixes.last().seq, now())
            uploaded += fixes.size
        }
        val closed = mutableListOf<String>()
        for (session in buffer.sessionsAwaitingClose()) {
            val rideId = UploadRules.rideId(session.sessionId)
            if (UploadRules.isOpen(api.rideStatus(rideId))) {
                api.stopRide(rideId, session.stoppedAt ?: now())
                closed += rideId
            }
            buffer.markRideClosed(session.sessionId)
            startedRides -= rideId
        }
        return Result(uploaded, rejected, closed)
    }
}
