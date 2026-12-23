package org.humanitarian.fieldapp.relay

import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.provider.Telephony
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.humanitarian.fieldapp.core.ContainerOwner
import org.humanitarian.fieldapp.core.auth.AuthState
import org.humanitarian.fieldapp.core.db.RelayInboundItem
import java.time.Instant

/**
 * ABE-11: catches field frames (Q|/S|/N|) texted to this volunteer phone and forwards them to
 * POST /sms/inbound. Declared android:enabled="false"; [setEnabled] turns it on only while
 * Relay Mode is ON. Each frame is saved to relay_inbound_queue first, so nothing is lost if
 * mobile data drops; it is then sent at once, or by RelayInboundWorker when data is back.
 * The broadcast is never aborted, so the phone's SMS app still shows the message.
 */
class RelaySmsReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        val parts = Telephony.Sms.Intents.getMessagesFromIntent(intent) ?: return
        if (parts.isEmpty()) return
        val text = parts.joinToString("") { it.messageBody ?: "" }
        val accepted = RelayInbound.accept(parts[0].originatingAddress, text) ?: return

        val container = (context.applicationContext as ContainerOwner).container
        // Belt and braces: the component should already be disabled in these cases.
        if (!container.relayMode.enabled.value || container.auth.state.value !is AuthState.SignedIn) return

        val pending = goAsync()
        scope.launch {
            try {
                val now = System.currentTimeMillis()
                container.db.relayInbound().insert(
                    RelayInboundItem(
                        frame = accepted.frame,
                        senderPhone = accepted.senderE164,
                        receivedAt = Instant.ofEpochMilli(now).toString(),
                        createdAt = now,
                    ),
                )
                // Try now while we still have the broadcast's time budget; the worker covers the rest.
                val result = withTimeoutOrNull(FORWARD_TIMEOUT_MS) { container.relayForwarder.drain() }
                result?.acks?.forEach { container.relayAckSink?.invoke(it) }
                if (result == null || result.pending > 0) container.scheduler.kickRelayInbound()
            } catch (_: Exception) {
                // The row is saved (or the insert failed and the OS may redeliver): the worker retries.
                runCatching { container.scheduler.kickRelayInbound() }
            } finally {
                pending.finish()
            }
        }
    }

    companion object {
        private const val FORWARD_TIMEOUT_MS = 8_000L // goAsync allows ~10 s
        private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

        /** Enable or disable this receiver to follow Relay Mode. Disabled = the manifest default. */
        fun setEnabled(context: Context, on: Boolean) {
            val component = ComponentName(context, RelaySmsReceiver::class.java)
            val state = if (on) PackageManager.COMPONENT_ENABLED_STATE_ENABLED else PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
            if (context.packageManager.getComponentEnabledSetting(component) == state) return
            context.packageManager.setComponentEnabledSetting(component, state, PackageManager.DONT_KILL_APP)
        }
    }
}
