package org.humanitarian.fieldapp.field.send

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import org.humanitarian.fieldapp.core.sync.SyncScheduler
import java.util.concurrent.TimeUnit

private const val KEY_CLIENT_ID = "client_id"

/** Fires when a volunteer had [FieldSendChain.ACK_TIMEOUT_MS] to confirm. No network constraint: SMS needs none. */
class AckTimeoutWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val chain = FieldModule.chain(applicationContext)
        inputData.getString(KEY_CLIENT_ID)?.let { chain.onAckTimeout(it) } ?: chain.sweepOverdue()
        return Result.success()
    }
}

/** Re-runs the send chain for an item that hit "no SMS service". */
class SmsRetryWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val chain = FieldModule.chain(applicationContext)
        val id = inputData.getString(KEY_CLIENT_ID) ?: return Result.success()
        chain.process(id)   // QUEUED items
        chain.onAckTimeout(id) // SMS_SENT items waiting on a volunteer
        return Result.success()
    }
}

class WorkManagerFieldScheduler(private val context: Context, private val sync: SyncScheduler) : FieldScheduler {
    private val wm get() = WorkManager.getInstance(context)

    override fun scheduleAckTimeout(clientId: String, delayMs: Long) {
        wm.enqueueUniqueWork(
            "pact-ack-$clientId", ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<AckTimeoutWorker>()
                .setInitialDelay(delayMs, TimeUnit.MILLISECONDS)
                .setInputData(workDataOf(KEY_CLIENT_ID to clientId))
                .build(),
        )
    }

    override fun scheduleSmsRetry(clientId: String, delayMs: Long) {
        wm.enqueueUniqueWork(
            "pact-smsretry-$clientId", ExistingWorkPolicy.REPLACE,
            OneTimeWorkRequestBuilder<SmsRetryWorker>()
                .setInitialDelay(delayMs, TimeUnit.MILLISECONDS)
                .setInputData(workDataOf(KEY_CLIENT_ID to clientId))
                .build(),
        )
    }

    override fun kickHttp() { sync.kickOutbox() }
}
