package org.humanitarian.fieldapp.field.send

import org.humanitarian.fieldapp.core.sms.AndroidSmsTransport

import android.annotation.SuppressLint
import android.content.Context
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import org.humanitarian.fieldapp.core.ContainerOwner
import org.humanitarian.fieldapp.core.network.hasValidatedInternet
import org.humanitarian.fieldapp.field.ack.FieldInbox

/** field/-only singletons built on top of the core container (core/ must not know field/). */
object FieldModule {
    @Volatile private var chain: FieldSendChain? = null
    @Volatile private var inbox: FieldInbox? = null
    // Holds only the Application context (AndroidSmsTransport stores applicationContext), so no leak.
    @SuppressLint("StaticFieldLeak")
    @Volatile private var transport: AndroidSmsTransport? = null

    /** After a reboot or process death, re-check SMS sends whose ACK deadline already passed. */
    fun scheduleOverdueSweep(context: Context) {
        WorkManager.getInstance(context).enqueueUniqueWork(
            "pact-ack-sweep", ExistingWorkPolicy.KEEP, OneTimeWorkRequestBuilder<AckTimeoutWorker>().build(),
        )
    }

    fun smsTransport(context: Context): AndroidSmsTransport =
        transport ?: synchronized(this) { transport ?: AndroidSmsTransport(context).also { transport = it } }

    fun inbox(context: Context): FieldInbox = inbox ?: synchronized(this) {
        inbox ?: run {
            val app = context.applicationContext
            val c = (app as ContainerOwner).container
            val sendChain = chain(app)
            FieldInbox(c.db, c.codec, onAck = { sendChain.onAck(it) })
        }.also { inbox = it }
    }

    fun chain(context: Context): FieldSendChain = chain ?: synchronized(this) {
        chain ?: run {
            val app = context.applicationContext
            val c = (app as ContainerOwner).container
            FieldSendChain(
                db = c.db, codec = c.codec, seq = c.seq, http = c.outboxSender, sms = smsTransport(app),
                scheduler = WorkManagerFieldScheduler(app, c.scheduler),
                isOnline = { app.hasValidatedInternet() },
                ownPhoneE164 = c::ownPhoneE164,
            )
        }.also { chain = it }
    }
}
