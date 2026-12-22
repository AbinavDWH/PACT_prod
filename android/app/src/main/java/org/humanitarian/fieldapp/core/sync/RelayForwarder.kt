package org.humanitarian.fieldapp.core.sync

import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.db.RelayInboundItem
import org.humanitarian.fieldapp.core.db.RelayInboundStatus
import org.humanitarian.fieldapp.core.db.SyncMeta
import org.humanitarian.fieldapp.core.network.InboundSmsRequest
import org.humanitarian.fieldapp.core.network.PactApi
import retrofit2.HttpException
import java.io.IOException

/**
 * Volunteer relay: forwards queued inbound field frames to POST /sms/inbound (ABE-11 fills the
 * queue). Rows are deleted as soon as the server answers, so sender phone numbers never linger.
 */
class RelayForwarder(
    private val db: PactDatabase,
    private val api: () -> PactApi,
    private val now: () -> Long = System::currentTimeMillis,
) {
    /** A C| frame the server wants texted back to [recipientPhone] (fallback for the WS push). */
    data class AckToSend(val recipientPhone: String, val frame: String)

    data class DrainResult(
        val forwarded: Int,
        val dropped: Int,
        val pending: Int,
        val stopReason: String?,
        val acks: List<AckToSend>,
    ) {
        val shouldRetry: Boolean get() = pending > 0 && stopReason == null
    }

    suspend fun drain(): DrainResult {
        val gatewayId = gatewayId() ?: return DrainResult(0, 0, db.relayInbound().pending().size, "gateway not active", emptyList())
        var forwarded = 0
        var dropped = 0
        var pending = 0
        val acks = mutableListOf<AckToSend>()
        for (item in db.relayInbound().pending()) {
            try {
                val res = api().smsInbound(InboundSmsRequest(item.frame, item.senderPhone, item.receivedAt, gatewayId))
                res.ackFrame?.let { acks += AckToSend(item.senderPhone, it) }
                db.relayInbound().delete(item.id)
                forwarded++
            } catch (e: HttpException) {
                when (val code = e.code()) {
                    401, 403 -> {
                        if (code == 403) db.syncMeta().remove(KEY_GATEWAY_ID) // suspended: re-check /gateways/me next time
                        db.relayInbound().update(item.copy(attempts = item.attempts + 1, lastError = "HTTP $code"))
                        return DrainResult(forwarded, dropped, db.relayInbound().pending().size, "HTTP $code", acks)
                    }
                    408, 429 -> { retryLater(item, "HTTP $code"); pending++ }
                    in 500..599 -> { retryLater(item, "HTTP $code"); pending++ }
                    else -> { db.relayInbound().delete(item.id); dropped++ } // malformed frame: never retry
                }
            } catch (e: IOException) {
                retryLater(item, "network: ${e.javaClass.simpleName}")
                pending++
            }
        }
        db.relayInbound().pruneOlderThan(now() - MAX_AGE_MS)
        return DrainResult(forwarded, dropped, pending, null, acks)
    }

    private suspend fun retryLater(item: RelayInboundItem, error: String) {
        val attempts = item.attempts + 1
        db.relayInbound().update(
            item.copy(attempts = attempts, lastError = error, status = if (attempts >= MAX_ATTEMPTS) RelayInboundStatus.FAILED else item.status),
        )
    }

    /** Cached gateway_id of this volunteer, fetched from GET /gateways/me when missing. */
    private suspend fun gatewayId(): String? {
        db.syncMeta().get(KEY_GATEWAY_ID)?.let { return it }
        val me = try { api().gatewayMe() } catch (_: Exception) { return null }
        if (!me.isActive) return null
        db.syncMeta().put(SyncMeta(KEY_GATEWAY_ID, me.gatewayId!!))
        return me.gatewayId
    }

    companion object {
        const val KEY_GATEWAY_ID = "relay:gateway_id"
        const val MAX_ATTEMPTS = 50
        const val MAX_AGE_MS = 24 * 60 * 60 * 1000L
    }
}
