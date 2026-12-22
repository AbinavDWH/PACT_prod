package org.humanitarian.fieldapp.core.sync

import android.content.Context
import android.util.Log
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import org.humanitarian.fieldapp.core.ContainerOwner
import java.util.concurrent.TimeUnit

private const val TAG = "PactSync"
private const val MAX_RUNS = 25

private val Context.container get() = (applicationContext as ContainerOwner).container

/** Sends QUEUED field reports/status updates over HTTPS when the network is back. */
class OutboxWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val r = applicationContext.container.outboxSender.drain()
        Log.i(TAG, "outbox sent=${r.sent} failed=${r.failed} pending=${r.pending} auth=${r.authRequired}")
        return if (r.shouldRetry && runAttemptCount < MAX_RUNS) Result.retry() else Result.success()
    }
}

/** Refreshes the top-5 volunteer directory. */
class GatewaySyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val c = applicationContext.container
        val r = c.gatewayDirectory.sync(c.ownPhoneE164())
        Log.i(TAG, "gateways $r")
        return if (r is GatewayDirectory.Result.Failed && r.retry && runAttemptCount < MAX_RUNS) Result.retry() else Result.success()
    }
}

/** Volunteer relay: forwards queued inbound SMS frames to /sms/inbound. */
class RelayInboundWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val c = applicationContext.container
        val r = c.relayForwarder.drain()
        r.acks.forEach { c.relayAckSink?.invoke(it) }
        Log.i(TAG, "relay forwarded=${r.forwarded} dropped=${r.dropped} pending=${r.pending} stop=${r.stopReason}")
        return if (r.shouldRetry && runAttemptCount < MAX_RUNS) Result.retry() else Result.success()
    }
}

/** Enqueues the network-constrained jobs. Safe to call often; work is unique per queue. */
class SyncScheduler(private val context: Context) {
    private val online = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()
    private val wm get() = WorkManager.getInstance(context)

    fun kickOutbox() = wm.enqueueUniqueWork(OUTBOX, ExistingWorkPolicy.APPEND_OR_REPLACE, oneTime<OutboxWorker>())

    fun kickRelayInbound() = wm.enqueueUniqueWork(RELAY, ExistingWorkPolicy.APPEND_OR_REPLACE, oneTime<RelayInboundWorker>())

    fun syncGatewaysNow() = wm.enqueueUniqueWork(GATEWAYS_NOW, ExistingWorkPolicy.KEEP, oneTime<GatewaySyncWorker>())

    /** Background refresh so the volunteer list is fresh before the network goes down. */
    fun schedulePeriodicGatewaySync() = wm.enqueueUniquePeriodicWork(
        GATEWAYS_PERIODIC,
        ExistingPeriodicWorkPolicy.KEEP,
        PeriodicWorkRequestBuilder<GatewaySyncWorker>(6, TimeUnit.HOURS).setConstraints(online).build(),
    )

    fun cancelAll() = wm.cancelAllWork()

    private inline fun <reified W : CoroutineWorker> oneTime() = OneTimeWorkRequestBuilder<W>()
        .setConstraints(online)
        .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
        .build()

    companion object {
        const val OUTBOX = "pact-outbox"
        const val RELAY = "pact-relay-inbound"
        const val GATEWAYS_NOW = "pact-gateways-now"
        const val GATEWAYS_PERIODIC = "pact-gateways-periodic"
    }
}
