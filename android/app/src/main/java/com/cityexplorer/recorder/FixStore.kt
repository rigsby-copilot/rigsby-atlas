package com.cityexplorer.recorder

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import android.location.Location
import java.util.UUID

/**
 * Durable on-phone buffer of location fixes (SQLite). A fix stays here until City Explorer has
 * stored it ([UploadPass]). The session with `stopped_at IS NULL` is the active one; it survives
 * process death so the recorder can resume it. Thread-safe (SQLiteDatabase serializes access).
 */
class FixStore private constructor(context: Context) :
    SQLiteOpenHelper(context.applicationContext, DB_NAME, null, DB_VERSION), UploadBuffer {

    init {
        setWriteAheadLoggingEnabled(true)
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE fixes (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                id TEXT UNIQUE NOT NULL,
                session_id TEXT NOT NULL,
                latitude REAL NOT NULL,
                longitude REAL NOT NULL,
                recorded_at INTEGER NOT NULL,
                accuracy REAL,
                speed REAL,
                heading REAL,
                altitude REAL,
                provider TEXT
            )
            """.trimIndent(),
        )
        db.execSQL("CREATE INDEX fixes_session ON fixes(session_id)")
        db.execSQL(
            """
            CREATE TABLE sessions (
                session_id TEXT PRIMARY KEY,
                started_at INTEGER NOT NULL,
                stopped_at INTEGER,
                ride_closed INTEGER NOT NULL DEFAULT 0
            )
            """.trimIndent(),
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    // ---- sessions ----

    /** The unstopped session, if any (the newest one if several were left open). */
    fun activeSession(): RecordingSession? =
        readableDatabase.rawQuery(
            "SELECT * FROM sessions WHERE stopped_at IS NULL ORDER BY started_at DESC LIMIT 1", null,
        ).use { if (it.moveToFirst()) it.toSession() else null }

    override fun session(sessionId: String): RecordingSession? =
        readableDatabase.rawQuery("SELECT * FROM sessions WHERE session_id = ?", arrayOf(sessionId))
            .use { if (it.moveToFirst()) it.toSession() else null }

    /**
     * Makes [sessionId] the only active session: any other unstopped session is closed at its last
     * fix (or its start), and [sessionId] is created, or reopened keeping its original start time.
     */
    @Synchronized
    fun openSession(sessionId: String, now: Long): RecordingSession {
        val db = writableDatabase
        db.beginTransaction()
        try {
            db.execSQL(
                """
                UPDATE sessions SET stopped_at = COALESCE(
                    (SELECT MAX(recorded_at) FROM fixes WHERE fixes.session_id = sessions.session_id), started_at)
                WHERE stopped_at IS NULL AND session_id != ?
                """.trimIndent(),
                arrayOf(sessionId),
            )
            val values = ContentValues().apply {
                putNull("stopped_at")
                put("ride_closed", 0)
            }
            if (db.update("sessions", values, "session_id = ?", arrayOf(sessionId)) == 0) {
                values.put("session_id", sessionId)
                values.put("started_at", now)
                db.insertOrThrow("sessions", null, values)
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return session(sessionId)!!
    }

    fun stopSession(sessionId: String, now: Long) {
        writableDatabase.execSQL(
            "UPDATE sessions SET stopped_at = ? WHERE session_id = ? AND stopped_at IS NULL",
            arrayOf<Any>(now, sessionId),
        )
    }

    override fun sessionsAwaitingClose(): List<RecordingSession> =
        readableDatabase.rawQuery(
            "SELECT * FROM sessions WHERE stopped_at IS NOT NULL AND ride_closed = 0 AND " +
                "NOT EXISTS (SELECT 1 FROM fixes WHERE fixes.session_id = sessions.session_id) ORDER BY started_at ASC",
            null,
        ).use { c -> buildList { while (c.moveToNext()) add(c.toSession()) } }

    override fun markRideClosed(sessionId: String) {
        writableDatabase.execSQL("UPDATE sessions SET ride_closed = 1 WHERE session_id = ?", arrayOf(sessionId))
    }

    /** True while there are fixes to upload or rides to close. */
    fun hasPendingUpload(): Boolean = count() > 0 || sessionsAwaitingClose().isNotEmpty()

    // ---- fixes ----

    fun insert(sessionId: String, location: Location): Fix {
        val values = ContentValues().apply {
            put("id", UUID.randomUUID().toString())
            put("session_id", sessionId)
            put("latitude", location.latitude)
            put("longitude", location.longitude)
            put("recorded_at", location.time)
            // Float -> Double via the shortest decimal form, so 3.9f is stored as 3.9, not 3.9000000953674316.
            if (location.hasAccuracy()) put("accuracy", location.accuracy.clean())
            if (location.hasSpeed()) put("speed", location.speed.clean())
            if (location.hasBearing()) put("heading", location.bearing.clean())
            if (location.hasAltitude()) put("altitude", location.altitude)
            put("provider", location.provider)
        }
        val seq = writableDatabase.insertOrThrow("fixes", null, values)
        return Fix(
            seq, values.getAsString("id"), sessionId, location.latitude, location.longitude, location.time,
            values.getAsDouble("accuracy"), values.getAsDouble("speed"), values.getAsDouble("heading"),
            values.getAsDouble("altitude"), location.provider,
        )
    }

    override fun oldestFixes(limit: Int): List<Fix> =
        readableDatabase.rawQuery("SELECT * FROM fixes ORDER BY seq ASC LIMIT ?", arrayOf(limit.toString()))
            .use { c -> buildList { while (c.moveToNext()) add(c.toFix()) } }

    fun newestFix(): Fix? =
        readableDatabase.rawQuery("SELECT * FROM fixes ORDER BY seq DESC LIMIT 1", null)
            .use { if (it.moveToFirst()) it.toFix() else null }

    fun count(): Int =
        readableDatabase.rawQuery("SELECT COUNT(*) FROM fixes", null).use { it.moveToFirst(); it.getInt(0) }

    /**
     * Deletes fixes with seq <= [upToSeq] (City Explorer has stored them), then sessions that are
     * stopped, have no fixes left, have their ride closed and stopped more than an hour ago.
     * The active session, and a session whose ride is still open, are never deleted.
     */
    @Synchronized
    override fun deleteUploaded(upToSeq: Long, now: Long) {
        val db = writableDatabase
        db.beginTransaction()
        try {
            db.delete("fixes", "seq <= ?", arrayOf(upToSeq.toString()))
            db.delete(
                "sessions",
                "stopped_at IS NOT NULL AND stopped_at < ? AND ride_closed = 1 AND " +
                    "NOT EXISTS (SELECT 1 FROM fixes WHERE fixes.session_id = sessions.session_id)",
                arrayOf((now - RecordingRules.STOPPED_SESSION_RETENTION_MS).toString()),
            )
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
    }

    private fun Cursor.toSession() = RecordingSession(
        sessionId = getString(getColumnIndexOrThrow("session_id")),
        startedAt = getLong(getColumnIndexOrThrow("started_at")),
        stoppedAt = longOrNull(getColumnIndexOrThrow("stopped_at")),
    )

    private fun Cursor.toFix() = Fix(
        seq = getLong(getColumnIndexOrThrow("seq")),
        id = getString(getColumnIndexOrThrow("id")),
        sessionId = getString(getColumnIndexOrThrow("session_id")),
        latitude = getDouble(getColumnIndexOrThrow("latitude")),
        longitude = getDouble(getColumnIndexOrThrow("longitude")),
        recordedAt = getLong(getColumnIndexOrThrow("recorded_at")),
        accuracy = doubleOrNull(getColumnIndexOrThrow("accuracy")),
        speed = doubleOrNull(getColumnIndexOrThrow("speed")),
        heading = doubleOrNull(getColumnIndexOrThrow("heading")),
        altitude = doubleOrNull(getColumnIndexOrThrow("altitude")),
        provider = getColumnIndexOrThrow("provider").let { if (isNull(it)) null else getString(it) },
    )

    private fun Cursor.longOrNull(i: Int): Long? = if (isNull(i)) null else getLong(i)
    private fun Cursor.doubleOrNull(i: Int): Double? = if (isNull(i)) null else getDouble(i)
    private fun Float.clean(): Double = toString().toDouble()

    companion object {
        private const val DB_NAME = "recorder.db"
        private const val DB_VERSION = 1

        @Volatile
        private var instance: FixStore? = null

        fun get(context: Context): FixStore =
            instance ?: synchronized(this) { instance ?: FixStore(context).also { instance = it } }
    }
}
