package org.humanitarian.fieldapp.core.sync

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.db.RelayInboundItem
import org.humanitarian.fieldapp.core.db.SyncMeta
import org.humanitarian.fieldapp.core.network.InboundSmsRequest
import org.humanitarian.fieldapp.core.network.PactApi
import retrofit2.HttpException
import java.io.IOException

/**
 * Volunteer relay: forwards queued inbound field frames (filled by RelaySmsReceiver, ABE-11)
 * to POST /sms/inbound. Rows are deleted as soon as the server answers, or when they are
 * given up on, so victims' phone numbers never linger on the volunteer's phone.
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
        /** Rows remain and the reason is temporary (no data, server busy): try again later. */
        val shouldRetry: Boolean get() = pending > 0 && stopReason == null
    }

    /** The receiver and the worker may drain at the same time; one at a time avoids double sends. */
    private val lock = Mutex()

    private sealed interface GatewayLookup {
        data class Active(val id: String) : GatewayLookup
        data object NotActive : GatewayLookup
        data object Offline : GatewayLookup
    }

    suspend fun drain(): DrainResult = lock.withLock {
        db.relayInbound().pruneOlderThan(now() - MAX_AGE_MS)
        val gatewayId = when (val g = gatewayId()) {
            is GatewayLookup.Active -> g.id
            // Offline before the id was cached: temporary, so the worker retries when data is back.
            GatewayLookup.Offline -> return@withLock DrainResult(0, 0, pendingCount(), null, emptyList())
            GatewayLookup.NotActive -> return@withLock DrainResult(0, 0, pendingCount(), "gateway not active", emptyList())
        }
        var forwarded = 0
        var dropped = 0
        val acks = mutableListOf<AckToSend>()
        val tried = HashSet<Long>()
        while (true) {
            // Rows that failed this run stay PENDING; skip past them instead of retrying in a loop.
            val batch = db.relayInbound().pending(tried.size + BATCH).filter { it.id !in tried }
            if (batch.isEmpty()) break
            for (item in batch) {
                tried += item.id
                try {
                    val res = api().smsInbound(InboundSmsRequest(item.frame, item.senderPhone, item.receivedAt, gatewayId))
                    res.ackFrame?.let { acks += AckToSend(item.senderPhone, it) }
                    db.relayInbound().delete(item.id)
                    forwarded++
                } catch (e: CancellationException) {
                    throw e
                } catch (e: HttpException) {
                    when (val code = e.code()) {
                        401, 403 -> {
                            if (code == 403) db.syncMeta().remove(KEY_GATEWAY_ID) // suspended: re-check /gateways/me next time
                            db.relayInbound().update(item.copy(attempts = item.attempts + 1, lastError = "HTTP $code"))
                            return@withLock DrainResult(forwarded, dropped, pendingCount(), "HTTP $code", acks)
                        }
                        408, 429, in 500..599 -> if (!retryLater(item, "HTTP $code")) dropped++
                        else -> { db.relayInbound().delete(item.id); dropped++ } // malformed frame: never retry
                    }
                } catch (e: IOException) {
                    // Data dropped mid-run: everything else would fail the same way.
                    if (!retryLater(item, "network: ${e.javaClass.simpleName}")) dropped++
                    return@withLock DrainResult(forwarded, dropped, pendingCount(), null, acks)
                }
            }
        }
        DrainResult(forwarded, dropped, pendingCount(), null, acks)
    }

    private suspend fun pendingCount() = db.relayInbound().pendingCount()

    /** Counts a failed attempt. Returns false (and deletes the row) once it has failed too often. */
    private suspend fun retryLater(item: RelayInboundItem, error: String): Boolean {
        val attempts = item.attempts + 1
        if (attempts >= MAX_ATTEMPTS) {
            db.relayInbound().delete(item.id)
            return false
        }
        db.relayInbound().update(item.copy(attempts = attempts, lastError = error))
        return true
    }

    /** Cached gateway_id of this volunteer, fetched from GET /gateways/me when missing. */
    private suspend fun gatewayId(): GatewayLookup {
        db.syncMeta().get(KEY_GATEWAY_ID)?.let { return GatewayLookup.Active(it) }
        val me = try {
            api().gatewayMe()
        } catch (e: CancellationException) {
            throw e
        } catch (_: IOException) {
            return GatewayLookup.Offline
        } catch (e: HttpException) {
            return if (e.code() == 408 || e.code() == 429 || e.code() >= 500) GatewayLookup.Offline else GatewayLookup.NotActive
        } catch (_: Exception) {
            return GatewayLookup.NotActive
        }
        val id = me.gatewayId
        if (!me.isActive || id == null) return GatewayLookup.NotActive
        db.syncMeta().put(SyncMeta(KEY_GATEWAY_ID, id))
        return GatewayLookup.Active(id)
    }

    companion object {
        const val KEY_GATEWAY_ID = "relay:gateway_id"
        const val MAX_ATTEMPTS = 50
        const val MAX_AGE_MS = 24 * 60 * 60 * 1000L
        private const val BATCH = 50
    }
}
