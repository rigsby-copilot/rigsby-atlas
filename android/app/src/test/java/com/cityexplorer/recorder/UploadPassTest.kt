package com.cityexplorer.recorder

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/** A fake City Explorer with the real server's idempotency rules, plus ways to fail. */
private class FakeServer : RideApi {
    val rides = linkedMapOf<String, String>() // ride id -> status
    val stored = linkedMapOf<String, String>() // fix id -> ride id
    var duplicatesSeen = 0
    var stopCalls = 0

    /** Every call fails as if the phone had no network. */
    var offline = false
    /** The next observations request is stored, but its response never reaches the phone. */
    var loseNextResponse = false
    /** Fix ids the server refuses as invalid. */
    val invalid = mutableSetOf<String>()

    private fun net() { if (offline) throw UploadException("server not reachable (ConnectException)") }

    override fun startRide(rideId: String, startedAt: Long) {
        net()
        rides.putIfAbsent(rideId, "RECORDING")
    }

    override fun addObservations(rideId: String, fixes: List<Fix>): Int {
        net()
        if (rideId !in rides) throw UploadException("server error: ride not found", 404)
        var rejected = 0
        for (f in fixes) {
            when {
                f.id in invalid -> rejected++
                f.id in stored -> duplicatesSeen++
                else -> stored[f.id] = rideId
            }
        }
        if (loseNextResponse) {
            loseNextResponse = false
            throw UploadException("server not reachable (SocketTimeoutException)")
        }
        return rejected
    }

    override fun rideStatus(rideId: String): String? { net(); return rides[rideId] }

    override fun stopRide(rideId: String, endedAt: Long) {
        net()
        stopCalls++
        rides[rideId] = "COMPLETED"
    }

    fun storedFor(rideId: String) = stored.filterValues { it == rideId }.keys
}

class UploadPassTest {
    private val mem = MemoryBuffer()
    private val server = FakeServer()
    private val pass = UploadPass(mem.buffer, server, now = { 1_000_000L })

    private fun ride(sessionId: String, fixes: Int, from: Int = 0) {
        repeat(fixes) { mem.record(sessionId, 12.97 + (from + it) * 1e-4, 77.64, (from + it) * 1_000L) }
    }

    private fun assertFails(block: () -> Unit) {
        try { block(); fail("expected UploadException") } catch (e: UploadException) { }
    }

    @Test
    fun liveRideUploadsAndStopClosesIt() {
        val s = mem.start(at = 0)
        ride(s, 10)
        assertEquals(10, pass.run().uploaded)
        assertEquals(0, mem.pending())
        assertEquals("RECORDING", server.rides["phone-$s"]) // still recording: not closed

        ride(s, 5, from = 10)
        mem.stop(s, at = 15_000)
        val result = pass.run()
        assertEquals(5, result.uploaded)
        assertEquals(listOf("phone-$s"), result.closedRides)
        assertEquals("COMPLETED", server.rides["phone-$s"])
        assertEquals(15, server.storedFor("phone-$s").size)
        assertTrue(mem.isClosed(s))
        assertEquals(0, server.duplicatesSeen)
    }

    @Test
    fun offlineMidRideKeepsFixesThenCatchesUpWithNoDuplicates() {
        val s = mem.start(at = 0)
        ride(s, 20)
        pass.run()

        server.offline = true
        ride(s, 1_500, from = 20) // more than one page and several batches while offline
        repeat(3) { assertFails { pass.run() } }
        assertEquals(1_500, mem.pending())
        mem.stop(s, at = 1_520_000)
        assertFails { pass.run() }
        assertFalse(mem.isClosed(s))

        server.offline = false
        val result = pass.run()
        assertEquals(1_500, result.uploaded)
        assertEquals(listOf("phone-$s"), result.closedRides)
        assertEquals(mem.recorded.map { it.id }.toSet(), server.storedFor("phone-$s"))
        assertEquals(0, mem.pending())
        assertEquals(1, server.stopCalls)
    }

    @Test
    fun lostResponseIsRetriedHarmlessly() {
        val s = mem.start(at = 0)
        ride(s, 600) // two batches: the first is stored but its response is lost
        server.loseNextResponse = true
        assertFails { pass.run() }
        assertEquals(600, mem.pending()) // nothing deleted from the phone
        pass.run()
        assertEquals(600, server.storedFor("phone-$s").size)
        assertEquals(500, server.duplicatesSeen) // resent, and ignored by the server
        assertEquals(0, mem.pending())
    }

    @Test
    fun fixesAreDeletedOnlyAfterTheServerStoredThem() {
        val s = mem.start(at = 0)
        ride(s, 1_200)
        server.loseNextResponse = true
        assertFails { pass.run() }
        // A page is deleted only once all of its requests succeed.
        assertEquals(1_200, mem.pending())
        pass.run()
        assertEquals(0, mem.pending())
    }

    @Test
    fun rideDeletedOnServerIsCreatedAgain() {
        val s = mem.start(at = 0)
        ride(s, 3)
        pass.run()
        server.rides.clear() // deleted from the map
        ride(s, 3, from = 3)
        assertFails { pass.run() } // 404: the pass forgets the ride
        pass.run()
        assertEquals("RECORDING", server.rides["phone-$s"])
        assertEquals(0, mem.pending())
    }

    @Test
    fun severalRidesUploadInOrderAndCloseIndependently() {
        val a = mem.start("a", at = 0)
        ride(a, 4)
        mem.stop(a, at = 4_000)
        val b = mem.start("b", at = 5_000)
        ride(b, 4, from = 5)
        val result = pass.run()
        assertEquals(listOf("phone-a", "phone-b"), server.rides.keys.toList())
        assertEquals(listOf("phone-a"), result.closedRides)
        assertEquals("RECORDING", server.rides["phone-b"])
    }

    @Test
    fun alreadyClosedRideIsNotStoppedAgain() {
        val s = mem.start(at = 0)
        ride(s, 2)
        pass.run()
        server.rides["phone-$s"] = "COMPLETED" // closed from the map, say
        mem.stop(s, at = 2_000)
        assertEquals(emptyList<String>(), pass.run().closedRides)
        assertEquals(0, server.stopCalls)
        assertTrue(mem.isClosed(s))
    }

    @Test
    fun invalidFixesAreCountedAndNotRetried() {
        val s = mem.start(at = 0)
        ride(s, 3)
        server.invalid += mem.recorded[1].id
        assertEquals(1, pass.run().rejected)
        assertEquals(0, mem.pending())
    }

    @Test
    fun nothingToDoIsANoOp() {
        assertEquals(UploadPass.Result(0, 0, emptyList()), pass.run())
        assertTrue(server.rides.isEmpty())
    }
}
