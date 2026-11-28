package com.cityexplorer.recorder

import android.app.job.JobInfo
import android.app.job.JobParameters
import android.app.job.JobScheduler
import android.app.job.JobService
import android.content.ComponentName
import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.util.Log
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.TimeUnit

/**
 * Pushes the buffer to City Explorer.
 *
 * While the app process is alive, one background thread runs [UploadPass] every few seconds while
 * recording or while work is pending, backs off while the server is unreachable, and is woken by
 * new fixes, a network change, the app opening and "Upload now". When work is left over and the
 * phone is not recording (a stop while offline, say), a JobScheduler job with a network constraint
 * finishes it even if Android has killed the process in the meantime.
 *
 * Passes never run concurrently. Never logs coordinates or the token.
 */
object Uploader {
    private const val TAG = "CityExplorerUpload"

    enum class Outcome { DONE, PENDING, FAILED, NO_TARGET }

    private val wake = ArrayBlockingQueue<Unit>(1)
    private var thread: Thread? = null
    private var networkCallbackRegistered = false

    private val passLock = Any()
    private var pass: UploadPass? = null
    private var passTarget: ServerTarget? = null

    /** Asks for an upload pass soon. Cheap; safe to call on every fix and from any thread. */
    fun kick(context: Context) {
        ensureThread(context.applicationContext)
        wake.offer(Unit)
    }

    /**
     * Runs one pass on the calling thread (never the main thread) and records the outcome for the
     * screen. [fromJob] is true when called by [UploadJobService], which reschedules itself.
     */
    fun runOnce(app: Context, fromJob: Boolean = false): Outcome = synchronized(passLock) {
        val store = FixStore.get(app)
        val settings = Settings.get(app)
        val target = settings.target()
        val outcome = when {
            target == null -> Outcome.NO_TARGET
            !store.hasPendingUpload() -> Outcome.DONE
            else -> {
                if (target != passTarget) {
                    pass = UploadPass(store, CityExplorerClient(target))
                    passTarget = target
                }
                try {
                    val result = pass!!.run()
                    if (result.uploaded > 0 || result.closedRides.isNotEmpty()) {
                        settings.lastUploadAtMs = System.currentTimeMillis()
                    }
                    if (result.rejected > 0) {
                        settings.rejectedTotal += result.rejected
                        Log.w(TAG, "City Explorer rejected ${result.rejected} invalid fixes")
                    }
                    result.closedRides.forEach { Log.i(TAG, "Ride $it uploaded and closed") }
                    if (settings.lastError != null) Log.i(TAG, "Upload working again")
                    settings.lastError = null
                    if (store.hasPendingUpload()) Outcome.PENDING else Outcome.DONE
                } catch (e: Exception) {
                    val message = (e as? UploadException)?.message ?: "unexpected ${e.javaClass.simpleName}"
                    if (message != settings.lastError) Log.w(TAG, "Upload failed: $message; fixes stay on the phone")
                    settings.lastError = message
                    Outcome.FAILED
                }
            }
        }
        if (!fromJob) {
            val leftOver = outcome == Outcome.FAILED || outcome == Outcome.PENDING
            if (leftOver && !RecorderService.running) UploadJobService.schedule(app) else if (!leftOver) UploadJobService.cancel(app)
        }
        outcome
    }

    @Synchronized
    private fun ensureThread(app: Context) {
        if (!networkCallbackRegistered) {
            networkCallbackRegistered = true
            try {
                app.getSystemService(ConnectivityManager::class.java)?.registerDefaultNetworkCallback(
                    object : ConnectivityManager.NetworkCallback() {
                        override fun onAvailable(network: Network) { wake.offer(Unit) }
                    },
                )
            } catch (e: Exception) {
                Log.w(TAG, "Network changes not watched (${e.javaClass.simpleName}); uploads retry on a timer")
            }
        }
        if (thread?.isAlive == true) return
        thread = Thread({ loop(app) }, "city-explorer-upload").apply {
            isDaemon = true
            start()
        }
    }

    private fun loop(app: Context) {
        var failures = 0
        var lastPassAt = 0L
        while (true) {
            val sinceLast = System.currentTimeMillis() - lastPassAt
            if (sinceLast < UploadRules.UPLOAD_EVERY_MS) Thread.sleep(UploadRules.UPLOAD_EVERY_MS - sinceLast)
            wake.clear()
            lastPassAt = System.currentTimeMillis()
            val outcome = runOnce(app)
            failures = if (outcome == Outcome.FAILED) failures + 1 else 0
            var delayMs: Long? = when (outcome) { // null: wait for the next kick
                Outcome.FAILED -> UploadRules.backoffMs(failures)
                Outcome.PENDING -> UploadRules.UPLOAD_EVERY_MS
                Outcome.DONE, Outcome.NO_TARGET -> null
            }
            if (delayMs == null && outcome == Outcome.DONE && RecorderService.running) {
                delayMs = UploadRules.MAX_BACKOFF_MS // new fixes kick sooner; this is only a safety net
            }
            if (delayMs == null) wake.take() else wake.poll(delayMs, TimeUnit.MILLISECONDS)
        }
    }
}

/** Finishes uploads left over when the app is not running, as soon as there is a network. */
class UploadJobService : JobService() {
    override fun onStartJob(params: JobParameters): Boolean {
        Thread({
            val outcome = Uploader.runOnce(applicationContext, fromJob = true)
            // FAILED: retry with the job's backoff. PENDING cannot persist without recording, which runs its own loop.
            jobFinished(params, outcome == Uploader.Outcome.FAILED)
        }, "city-explorer-upload-job").start()
        return true
    }

    override fun onStopJob(params: JobParameters): Boolean = true

    companion object {
        private const val JOB_ID = 1

        fun schedule(context: Context) {
            val scheduler = context.getSystemService(JobScheduler::class.java) ?: return
            if (scheduler.getPendingJob(JOB_ID) != null) return
            val job = JobInfo.Builder(JOB_ID, ComponentName(context, UploadJobService::class.java))
                .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                .setBackoffCriteria(30_000L, JobInfo.BACKOFF_POLICY_EXPONENTIAL)
                .setPersisted(true)
                .build()
            scheduler.schedule(job)
        }

        fun cancel(context: Context) {
            context.getSystemService(JobScheduler::class.java)?.cancel(JOB_ID)
        }
    }
}
