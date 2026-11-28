package com.cityexplorer.recorder

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assume.assumeTrue
import org.junit.Before
import org.junit.Test
import java.net.HttpURLConnection
import java.net.URL

/**
 * End-to-end: the phone's upload code (UploadPass + CityExplorerClient, unchanged) against a real
 * `city-explorer serve`. Runs only when CITY_EXPLORER_E2E_URL and CITY_EXPLORER_E2E_TOKEN are set;
 * `scripts/e2e.sh` starts a throwaway server and sets them.
 */
class CityExplorerE2ETest {
    private val url = System.getenv("CITY_EXPLORER_E2E_URL").orEmpty()
    private val token = System.getenv("CITY_EXPLORER_E2E_TOKEN").orEmpty()

    @Before
    fun needsServer() {
        assumeTrue("CITY_EXPLORER_E2E_URL not set; run scripts/e2e.sh", url.isNotBlank() && token.isNotBlank())
    }

    /** The real client, behind a switch that makes every call fail like a phone with no network. */
    private class Network(private val real: RideApi) : RideApi {
        var offline = false
        private fun check() { if (offline) throw UploadException("server not reachable (ConnectException)") }
        override fun startRide(rideId: String, startedAt: Long) { check(); real.startRide(rideId, startedAt) }
        override fun addObservations(rideId: String, fixes: List<Fix>): Int { check(); return real.addObservations(rideId, fixes) }
        override fun rideStatus(rideId: String): String? { check(); return real.rideStatus(rideId) }
        override fun stopRide(rideId: String, endedAt: Long) { check(); real.stopRide(rideId, endedAt) }
    }

    /** A ride east along 100 Feet Road, Indiranagar, one fix a second at about 8 m/s. */
    private fun MemoryBuffer.ride(sessionId: String, startMs: Long, from: Int, count: Int) {
        for (i in from until from + count) {
            record(sessionId, 12.9719, 77.6380 + i * 0.00007, startMs + i * 1_000L)
        }
    }

    private fun get(path: String): JSONObject {
        val conn = URL(url + path).openConnection() as HttpURLConnection
        conn.setRequestProperty("Authorization", "Bearer $token")
        return conn.inputStream.use { JSONObject(it.readBytes().toString(Charsets.UTF_8)) }
    }

    @Test
    fun offlineStretchCatchesUpWithEveryFixStoredOnce() {
        val mem = MemoryBuffer()
        val network = Network(CityExplorerClient(ServerTarget(url, token)))
        val pass = UploadPass(mem.buffer, network)
        val start = System.currentTimeMillis() - 10 * 60_000L
        val session = mem.start(at = start)
        val rideId = UploadRules.rideId(session)

        // Live: upload every few fixes, as the phone does every 3 s.
        for (step in 0 until 10) {
            mem.ride(session, start, from = step * 3, count = 3)
            pass.run()
        }
        assertEquals(0, mem.pending())
        assertEquals("RECORDING", get("/rides/$rideId").getJSONObject("ride").getString("status"))

        // Offline stretch: fixes pile up on the phone; every pass fails and deletes nothing.
        network.offline = true
        mem.ride(session, start, from = 30, count = 240)
        repeat(3) { try { pass.run() } catch (e: UploadException) { } }
        assertEquals(240, mem.pending())
        mem.stop(session, at = start + 270_000L)

        // Back online: one pass uploads the backlog and closes the ride.
        network.offline = false
        val result = pass.run()
        assertEquals(240, result.uploaded)
        assertEquals(listOf(rideId), result.closedRides)
        assertEquals(0, mem.pending())

        // Resending fixes the server already has (a lost response) stores nothing new.
        assertEquals(0, CityExplorerClient(ServerTarget(url, token)).addObservations(rideId, mem.recorded.take(50)))

        val ride = get("/rides/$rideId").getJSONObject("ride")
        assertEquals("COMPLETED", ride.getString("status"))
        val stored = get("/rides/$rideId/path").getJSONArray("observations")
        val ids = (0 until stored.length()).map { stored.getJSONObject(it).getString("id") }
        assertEquals(270, ids.size)
        assertEquals(ids.size, ids.toSet().size)
        assertEquals(mem.recorded.map { it.id }.toSet(), ids.toSet())
    }
}
