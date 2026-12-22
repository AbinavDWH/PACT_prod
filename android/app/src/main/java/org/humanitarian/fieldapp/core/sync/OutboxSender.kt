package org.humanitarian.fieldapp.core.sync

import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.OutboxKind
import org.humanitarian.fieldapp.core.db.OutboxStatus
import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.network.ApiErrorBody
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.PactApi
import org.humanitarian.fieldapp.core.network.UpdateMatchStatusRequest
import org.humanitarian.fieldapp.core.network.apiError
import retrofit2.HttpException
import kotlinx.coroutines.sync.withLock
import java.io.IOException
import java.net.ConnectException
import java.net.NoRouteToHostException
import java.net.UnknownHostException
import javax.net.ssl.SSLHandshakeException

/**
 * HTTPS leg of the field send chain: drains QUEUED outbox items to POST /needs or
 * POST /matches/{id}/status. HTTP retries are safe (the backend dedupes on sub + seq + body);
 * items already handed to SMS are never sent over HTTP (see OutboxItem.httpMaybeDelivered).
 */
class OutboxSender(
    private val db: PactDatabase,
    private val api: () -> PactApi,
    private val now: () -> Long = System::currentTimeMillis,
) {
    enum class Outcome { SENT, FAILED, RETRY, AUTH_REQUIRED }

    data class DrainResult(val sent: Int, val failed: Int, val pending: Int, val authRequired: Boolean) {
        /** WorkManager should run again later. */
        val shouldRetry: Boolean get() = pending > 0 && !authRequired
    }

    suspend fun drain(): DrainResult = OutboxLock.mutex.withLock { drainLocked() }

    private suspend fun drainLocked(): DrainResult {
        var sent = 0
        var failed = 0
        var pending = 0
        for (item in db.outbox().queued()) {
            when (send(item)) {
                Outcome.SENT -> sent++
                Outcome.FAILED -> failed++
                Outcome.RETRY -> pending++
                Outcome.AUTH_REQUIRED -> {
                    // Every remaining item would fail the same way; wait for sign-in.
                    return DrainResult(sent, failed, db.outbox().queued().size, authRequired = true)
                }
            }
        }
        return DrainResult(sent, failed, pending, authRequired = false)
    }

    /** One HTTPS attempt for [item]. Caller must hold [OutboxLock] (the field send chain does). */
    suspend fun send(item: OutboxItem): Outcome {
        val attempt = item.copy(httpAttempts = item.httpAttempts + 1, updatedAt = now())
        return try {
            when (item.kind) {
                OutboxKind.NEED -> {
                    val res = api().createNeed(NetworkModule.json.decodeFromString(CreateNeedRequest.serializer(), item.httpBody))
                    db.transaction {
                        db.outbox().update(attempt.copy(status = OutboxStatus.SENT_HTTP, lastError = null))
                        db.reports().byClientId(item.clientId)?.let {
                            db.reports().upsert(
                                it.copy(channel = "http", runId = res.runId, requestId = res.requestId, serverState = res.status, updatedAt = now()),
                            )
                        }
                    }
                }
                OutboxKind.STATUS -> {
                    api().updateMatchStatus(
                        item.matchId ?: error("STATUS item without match_id"),
                        NetworkModule.json.decodeFromString(UpdateMatchStatusRequest.serializer(), item.httpBody),
                    )
                    db.outbox().update(attempt.copy(status = OutboxStatus.SENT_HTTP, lastError = null))
                }
            }
            Outcome.SENT
        } catch (e: HttpException) {
            val code = e.code()
            val err: ApiErrorBody? = e.apiError()
            val msg = "HTTP $code ${err?.code ?: ""} ${err?.message ?: ""}".trim()
            when {
                code == 401 -> {
                    db.outbox().update(attempt.copy(lastError = msg))
                    Outcome.AUTH_REQUIRED
                }
                code == 408 || code == 429 || code >= 500 -> {
                    // The request reached API Gateway; it may have been processed.
                    db.outbox().update(attempt.copy(lastError = msg, httpMaybeDelivered = true))
                    Outcome.RETRY
                }
                code == 409 && item.kind == OutboxKind.STATUS && item.httpMaybeDelivered -> {
                    // Our earlier attempt was applied; replaying the same seq is now "stale".
                    db.outbox().update(attempt.copy(status = OutboxStatus.SENT_HTTP, lastError = null))
                    Outcome.SENT
                }
                else -> {
                    db.outbox().update(attempt.copy(status = OutboxStatus.FAILED, lastError = msg))
                    Outcome.FAILED
                }
            }
        } catch (e: IOException) {
            db.outbox().update(
                attempt.copy(
                    lastError = "network: ${e.javaClass.simpleName}",
                    httpMaybeDelivered = item.httpMaybeDelivered || !isDefinitelyNotSent(e),
                ),
            )
            Outcome.RETRY
        }
    }

    companion object {
        /** True when the request cannot have reached the server (no route, DNS, refused, TLS). */
        fun isDefinitelyNotSent(e: IOException): Boolean = when (e) {
            is UnknownHostException, is ConnectException, is NoRouteToHostException, is SSLHandshakeException -> true
            else -> e.cause is UnknownHostException || e.cause is ConnectException
        }
    }
}
