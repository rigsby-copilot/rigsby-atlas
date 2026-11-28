package com.cityexplorer.recorder

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class RulesTest {
    @Test
    fun formatsIsoUtcWithMillis() {
        assertEquals("2026-11-28T10:00:00.123Z", RecordingRules.iso(1795860000123L))
        assertEquals("1970-01-01T00:00:00.000Z", RecordingRules.iso(0L))
    }

    @Test
    fun shortensSessionIds() {
        assertEquals("1234abcd", RecordingRules.shortId("1234abcd-0000-4000-8000-000000000000"))
        assertEquals("abc", RecordingRules.shortId("abc"))
    }

    @Test
    fun rideIdsUseThePhonePrefix() {
        assertEquals("phone-1234", UploadRules.rideId("1234"))
        // City Explorer accepts ride ids matching ^[A-Za-z0-9_.:-]+$ up to 128 characters.
        val id = UploadRules.rideId("1234abcd-0000-4000-8000-000000000000")
        assertTrue(Regex("^[A-Za-z0-9_.:-]{1,128}$").matches(id))
    }

    @Test
    fun knowsWhichRidesAreOpen() {
        assertTrue(UploadRules.isOpen("RECORDING"))
        assertTrue(UploadRules.isOpen("PAUSED"))
        assertFalse(UploadRules.isOpen("STOPPED"))
        assertFalse(UploadRules.isOpen("COMPLETED"))
        assertFalse(UploadRules.isOpen(null))
    }

    @Test
    fun backsOffExponentiallyToAMinute() {
        assertEquals(3_000L, UploadRules.backoffMs(1))
        assertEquals(6_000L, UploadRules.backoffMs(2))
        assertEquals(12_000L, UploadRules.backoffMs(3))
        assertEquals(48_000L, UploadRules.backoffMs(5))
        assertEquals(60_000L, UploadRules.backoffMs(6))
        assertEquals(60_000L, UploadRules.backoffMs(1_000))
        assertEquals(3_000L, UploadRules.backoffMs(0))
    }

    @Test
    fun normalizesServerUrls() {
        assertEquals("http://192.168.1.20:8000", UploadRules.normalizeUrl(" http://192.168.1.20:8000/ "))
        assertEquals("https://explorer.example.com", UploadRules.normalizeUrl("https://explorer.example.com"))
        assertEquals("https://example.com/city", UploadRules.normalizeUrl("https://example.com/city/"))
        assertEquals("HTTP://10.0.2.2:8000", UploadRules.normalizeUrl("HTTP://10.0.2.2:8000"))
        assertNull(UploadRules.normalizeUrl(null))
        assertNull(UploadRules.normalizeUrl(""))
        assertNull(UploadRules.normalizeUrl("192.168.1.20:8000"))
        assertNull(UploadRules.normalizeUrl("ftp://host"))
        assertNull(UploadRules.normalizeUrl("http://"))
        assertNull(UploadRules.normalizeUrl("http://host:8000/?token=abc"))
        assertNull(UploadRules.normalizeUrl("http://host#x"))
        assertNull(UploadRules.normalizeUrl("http://user:pw@host"))
        assertNull(UploadRules.normalizeUrl("http://bad host"))
    }

    @Test
    fun normalizesTokens() {
        assertEquals("abc-123_X", UploadRules.normalizeToken("  abc-123_X\n"))
        assertNull(UploadRules.normalizeToken(null))
        assertNull(UploadRules.normalizeToken("   "))
        assertNull(UploadRules.normalizeToken("two words"))
    }

    @Test
    fun batchesBySessionInRecordingOrderAndChunks() {
        val mem = MemoryBuffer()
        val a = mem.start("a", at = 0)
        val b = mem.start("b", at = 0)
        repeat(5) { mem.record(a, 12.9, 77.6, it.toLong()) }
        repeat(3) { mem.record(b, 12.9, 77.6, 10L + it) }
        mem.record(a, 12.9, 77.6, 20)
        val batches = UploadRules.batches(mem.recorded, batchSize = 4)
        assertEquals(listOf("phone-a", "phone-a", "phone-b"), batches.map { it.rideId })
        assertEquals(listOf(4, 2, 3), batches.map { it.fixes.size })
        // Within a ride, fixes keep their recording order.
        assertEquals(mem.recorded.filter { it.sessionId == a }.map { it.seq }, batches.take(2).flatMap { it.fixes }.map { it.seq })
    }
}
