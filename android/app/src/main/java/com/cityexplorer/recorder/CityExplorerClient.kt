package com.cityexplorer.recorder

import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import javax.net.ssl.SSLException

/** [RideApi] over HTTP with the bearer token. Plain JVM code; never logs coordinates or the token. */
class CityExplorerClient(private val target: ServerTarget) : RideApi {

    override fun startRide(rideId: String, startedAt: Long) {
        call(
            "POST", "/rides/start",
            JSONObject()
                .put("ride_id", rideId)
                .put("started_at", RecordingRules.iso(startedAt))
                .put("source", UploadRules.RIDE_SOURCE),
        )
    }

    override fun addObservations(rideId: String, fixes: List<Fix>): Int {
        val body = JSONObject().put("observations", JSONArray().apply { fixes.forEach { put(observation(it)) } })
        val response = call("POST", "/rides/$rideId/observations", body)
        return response.optJSONArray("rejected")?.length() ?: 0
    }

    override fun rideStatus(rideId: String): String? = try {
        call("GET", "/rides/$rideId", null).optJSONObject("ride")?.optString("status")
    } catch (e: UploadException) {
        if (e.status == 404) null else throw e
    }

    override fun stopRide(rideId: String, endedAt: Long) {
        call("POST", "/rides/$rideId/stop", JSONObject().put("ended_at", RecordingRules.iso(endedAt)))
    }

    private fun observation(fix: Fix): JSONObject = JSONObject()
        .put("id", fix.id)
        .put("latitude", fix.latitude)
        .put("longitude", fix.longitude)
        .put("recorded_at", RecordingRules.iso(fix.recordedAt))
        .put("accuracy", fix.accuracy.orNull())
        .put("speed", fix.speed.orNull())
        .put("heading", fix.heading.orNull())
        .put("altitude", fix.altitude.orNull())
        .put(
            "device_metadata",
            JSONObject().put("source", UploadRules.DEVICE_SOURCE).put("provider", fix.provider ?: JSONObject.NULL),
        )

    private fun Double?.orNull(): Any = if (this == null || isNaN() || isInfinite()) JSONObject.NULL else this

    private fun call(method: String, path: String, body: JSONObject?): JSONObject {
        val conn = try {
            URL(target.url + path).openConnection() as HttpURLConnection
        } catch (e: Exception) {
            throw UploadException("bad server URL ${target.url}")
        }
        try {
            conn.requestMethod = method
            conn.connectTimeout = 10_000
            conn.readTimeout = 30_000
            conn.setRequestProperty("Authorization", "Bearer ${target.token}")
            conn.setRequestProperty("Accept", "application/json")
            if (body != null) {
                val bytes = body.toString().toByteArray(Charsets.UTF_8)
                conn.doOutput = true
                conn.setRequestProperty("Content-Type", "application/json")
                conn.setFixedLengthStreamingMode(bytes.size)
                conn.outputStream.use { it.write(bytes) }
            }
            val status = conn.responseCode
            val text = (if (status >= 400) conn.errorStream else conn.inputStream)
                ?.use { it.readBytes().toString(Charsets.UTF_8) }.orEmpty()
            val json = try { JSONObject(text) } catch (e: Exception) { JSONObject() }
            if (status == 401) throw UploadException("the server rejected the token (set it again)", status)
            if (status >= 400) {
                val detail = json.opt("detail")?.toString()?.take(200) ?: "HTTP $status"
                throw UploadException("server error: $detail", status)
            }
            return json
        } catch (e: SSLException) {
            throw UploadException("HTTPS failed (${e.javaClass.simpleName}); self-signed certificates are not trusted")
        } catch (e: IOException) {
            throw UploadException("server not reachable at ${target.url} (${e.javaClass.simpleName})")
        } finally {
            conn.disconnect()
        }
    }
}
