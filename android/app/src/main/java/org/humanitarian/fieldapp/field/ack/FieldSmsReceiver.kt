package org.humanitarian.fieldapp.field.ack

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.humanitarian.fieldapp.core.ContainerOwner
import org.humanitarian.fieldapp.core.auth.AuthState
import org.humanitarian.fieldapp.core.auth.FieldUid
import org.humanitarian.fieldapp.field.send.FieldModule

/**
 * Catches C| and A| frames texted back by a volunteer (ABE-07). Every other SMS is left
 * alone: the receiver does not abort the broadcast, so the normal SMS app still shows it.
 * Needs RECEIVE_SMS, asked together with SEND_SMS on the field screen.
 */
class FieldSmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val parts = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
        if (parts.isEmpty()) return
        // A long SMS arrives as several parts from the same sender; frames fit in one, but join anyway.
        val sender = parts[0].originatingAddress ?: return
        val text = parts.joinToString("") { it.messageBody ?: "" }
        if (!text.startsWith("C|") && !text.startsWith("A|")) return

        val app = context.applicationContext
        val container = (app as ContainerOwner).container
        val claims = (container.auth.state.value as? AuthState.SignedIn)?.claims ?: return
        val me = Recipient(FieldUid.fromSub(claims.sub), claims.orgId)

        val pending = goAsync()
        scope.launch {
            try {
                withTimeoutOrNull(HANDLE_TIMEOUT_MS) { FieldModule.inbox(app).handle(sender, text, me) }
            } finally {
                pending.finish()
            }
        }
    }

    private companion object {
        const val HANDLE_TIMEOUT_MS = 8_000L // goAsync allows ~10 s
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
}
