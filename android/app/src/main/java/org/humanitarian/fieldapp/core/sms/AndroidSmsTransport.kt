package org.humanitarian.fieldapp.core.sms

import android.Manifest
import android.app.Activity
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.telephony.SmsManager
import androidx.core.content.ContextCompat
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.coroutines.resume

/**
 * Sends one single-part SMS (frames are always <= 160 GSM-7 septets) and waits for the
 * radio's "sent" result. Shared by the field client (SOS fallback) and the relay (C|/A| out). Delivery reports are not requested: the C| ACK is the real proof.
 */
class AndroidSmsTransport(
    context: Context,
    /** How long to wait for the radio's "sent" result before treating the SMS as sent. */
    private val sentTimeoutMs: Long = DEFAULT_SENT_TIMEOUT_MS,
) : SmsTransport {
    private val app = context.applicationContext

    fun hasPermission(): Boolean =
        ContextCompat.checkSelfPermission(app, Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED

    override suspend fun send(phoneE164: String, text: String): SmsResult {
        if (!hasPermission()) return SmsResult.NoPermission
        val sms = app.getSystemService(SmsManager::class.java) ?: return SmsResult.NoService
        // No answer from the radio in time: it may still go out, so treat it as sent and let
        // the ACK timeout decide. Never "unsent", which would allow an HTTP duplicate.
        return withTimeoutOrNull(sentTimeoutMs) { sendAndAwait(sms, phoneE164, text) } ?: SmsResult.Sent
    }

    private suspend fun sendAndAwait(sms: SmsManager, phone: String, text: String): SmsResult =
        suspendCancellableCoroutine { cont ->
            val action = "${app.packageName}.SMS_SENT.${UUID.randomUUID()}"
            val done = AtomicBoolean(false)
            val receiver = object : BroadcastReceiver() {
                override fun onReceive(context: Context, intent: Intent) {
                    if (!done.compareAndSet(false, true)) return
                    runCatching { app.unregisterReceiver(this) }
                    cont.resume(mapResult(resultCode))
                }
            }
            ContextCompat.registerReceiver(app, receiver, IntentFilter(action), ContextCompat.RECEIVER_NOT_EXPORTED)
            cont.invokeOnCancellation { if (done.compareAndSet(false, true)) runCatching { app.unregisterReceiver(receiver) } }
            val sent = PendingIntent.getBroadcast(
                app, 0, Intent(action).setPackage(app.packageName),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_ONE_SHOT,
            )
            try {
                sms.sendTextMessage(phone, null, text, sent, null)
            } catch (e: SecurityException) {
                if (done.compareAndSet(false, true)) { runCatching { app.unregisterReceiver(receiver) }; cont.resume(SmsResult.NoPermission) }
            } catch (e: IllegalArgumentException) {
                if (done.compareAndSet(false, true)) { runCatching { app.unregisterReceiver(receiver) }; cont.resume(SmsResult.Failed("bad number")) }
            }
        }

    private fun mapResult(code: Int): SmsResult = when (code) {
        Activity.RESULT_OK -> SmsResult.Sent
        SmsManager.RESULT_ERROR_NO_SERVICE, SmsManager.RESULT_ERROR_RADIO_OFF -> SmsResult.NoService
        else -> SmsResult.Failed("sms error $code")
    }

    companion object {
        const val DEFAULT_SENT_TIMEOUT_MS = 60_000L
    }
}
