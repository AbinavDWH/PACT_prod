package org.humanitarian.fieldapp.field.send

import org.humanitarian.fieldapp.core.sms.SmsResult
import org.humanitarian.fieldapp.core.sms.SmsTransport

import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.humanitarian.fieldapp.core.codec.DecodedFrame
import org.humanitarian.fieldapp.core.codec.FrameCodec
import org.humanitarian.fieldapp.core.codec.SosReport
import org.humanitarian.fieldapp.core.db.CachedGateway
import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.OutboxKind
import org.humanitarian.fieldapp.core.db.OutboxStatus
import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.db.SeqAllocator
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.UpdateMatchStatusRequest
import org.humanitarian.fieldapp.core.sync.OutboxLock
import org.humanitarian.fieldapp.core.sync.OutboxSender
import java.util.UUID

/** Timers the chain needs; WorkManager in the app, a recorder in tests. */
interface FieldScheduler {
    /** Re-check [clientId] for a missing C| ACK after [delayMs]. */
    fun scheduleAckTimeout(clientId: String, delayMs: Long)

    /** Try the SMS leg again after [delayMs] (no signal right now). */
    fun scheduleSmsRetry(clientId: String, delayMs: Long)

    /** Let the HTTPS worker take it when the network is back. */
    fun kickHttp()
}

/**
 * ABE-05 field send chain:
 *
 *   HTTPS POST /needs  ->  SMS to volunteer #1  ->  #2 (same seq + frame) on send failure or
 *   no C| ACK within [ackTimeoutMs]  ->  ... until the cached volunteers run out.
 *
 * Rule: a report never reaches the server on two channels. SMS is used only when the HTTPS
 * attempt certainly did not arrive; once any SMS has been handed off, HTTPS is never used.
 * Volunteer-to-volunteer failover is safe because intake dedupes on (phone, seq, frame).
 */
class FieldSendChain(
    private val db: PactDatabase,
    private val codec: FrameCodec,
    private val seq: SeqAllocator,
    private val http: OutboxSender,
    private val sms: SmsTransport,
    private val scheduler: FieldScheduler,
    private val isOnline: () -> Boolean,
    private val ownPhoneE164: () -> String?,
    private val now: () -> Long = System::currentTimeMillis,
    private val ackTimeoutMs: Long = ACK_TIMEOUT_MS,
) {
    /**
     * Queue a new SOS and start sending it. [need] carries the exact quantities typed by the
     * user; its uid/seq are filled in here so HTTPS and SMS describe the same report.
     * Returns the client id used by "My reports".
     */
    suspend fun submitNeed(uid: String, report: SosReport, need: CreateNeedRequest): String {
        val clientId = UUID.randomUUID().toString()
        val t = now()
        db.transaction {
            val n = seq.next(uid)
            val frame = codec.buildQFrame(n, uid, report)
            val body = need.copy(uid = uid, seq = n)
            db.outbox().insert(
                OutboxItem(
                    clientId = clientId, kind = OutboxKind.NEED, seq = n, uid = uid, frame = frame,
                    httpBody = NetworkModule.json.encodeToString(CreateNeedRequest.serializer(), body),
                    createdAt = t, updatedAt = t,
                ),
            )
            db.reports().upsert(
                SubmittedReport(
                    clientId = clientId, uid = uid, seq = n, situation = report.situation, urgency = report.urgency,
                    headcountCode = report.headcount, needs = report.needs.sorted().joinToString(","),
                    createdAt = t, updatedAt = t, lat = report.lat, lon = report.lon,
                ),
            )
        }
        // The report is safely queued. The first attempt must not be cut short by the screen
        // closing: a cancelled HTTPS POST may still have arrived without being recorded, and a
        // later SMS would then duplicate it. Any other failure leaves it QUEUED for the retry.
        withContext(NonCancellable) {
            try {
                process(clientId)
            } catch (_: Exception) {
                scheduler.scheduleSmsRetry(clientId, SMS_RETRY_MS)
                scheduler.kickHttp()
            }
        }
        return clientId
    }

    /**
     * Queue a delivery status update (S frame) for [matchId] and start sending it.
     * [senderId] is the provider's org_id, or the field user's uid for self_resolved /
     * still_waiting. [serverSeq] is the match's last known status_seq: the backend only
     * applies an update numbered above it, on HTTPS and SMS alike, so a duplicate is harmless.
     */
    suspend fun submitStatus(senderId: String, matchId: String, statusCode: String, serverSeq: Int = 0): String {
        val clientId = UUID.randomUUID().toString()
        val t = now()
        db.transaction {
            val n = seq.next(senderId, above = serverSeq)
            val frame = codec.buildSFrame(n, matchId, statusCode)
            val body = UpdateMatchStatusRequest(seq = n, source = "app", status = statusCode, sFrame = frame)
            db.outbox().insert(
                OutboxItem(
                    clientId = clientId, kind = OutboxKind.STATUS, seq = n, uid = senderId, frame = frame,
                    httpBody = NetworkModule.json.encodeToString(UpdateMatchStatusRequest.serializer(), body),
                    matchId = matchId, createdAt = t, updatedAt = t,
                ),
            )
        }
        withContext(NonCancellable) {
            try {
                process(clientId)
            } catch (_: Exception) {
                scheduler.scheduleSmsRetry(clientId, SMS_RETRY_MS)
                scheduler.kickHttp()
            }
        }
        return clientId
    }

    /** Next step for a QUEUED item: HTTPS if possible, otherwise the SMS chain. */
    suspend fun process(clientId: String) = OutboxLock.mutex.withLock {
        val item = db.outbox().byClientId(clientId) ?: return@withLock
        if (item.status != OutboxStatus.QUEUED) return@withLock
        if (item.httpMaybeDelivered) {
            // An earlier HTTPS attempt may have arrived; only HTTPS may finish this one.
            scheduler.kickHttp(); return@withLock
        }
        if (isOnline()) {
            when (http.send(item)) {
                OutboxSender.Outcome.SENT, OutboxSender.Outcome.FAILED -> return@withLock
                OutboxSender.Outcome.RETRY -> {
                    val after = db.outbox().byClientId(clientId)!!
                    if (after.httpMaybeDelivered) { scheduler.kickHttp(); return@withLock }
                }
                OutboxSender.Outcome.AUTH_REQUIRED -> Unit // rejected by the authorizer: never processed
            }
        }
        smsStep(db.outbox().byClientId(clientId)!!)
    }

    /** ACK deadline passed for an SMS send: move on to the next volunteer. */
    suspend fun onAckTimeout(clientId: String) = OutboxLock.mutex.withLock {
        val item = db.outbox().byClientId(clientId) ?: return@withLock
        if (item.status != OutboxStatus.SMS_SENT) return@withLock
        val deadline = item.ackDeadlineAt ?: 0
        if (deadline > now()) { scheduler.scheduleAckTimeout(clientId, deadline - now()); return@withLock }
        smsStep(item)
    }

    /** Safety net after a reboot or process death: re-run every overdue failover. */
    suspend fun sweepOverdue() {
        db.outbox().smsAckOverdue(now()).forEach { onAckTimeout(it.clientId) }
    }

    /** User asked to try the volunteers again after the chain gave up. */
    suspend fun retrySms(clientId: String) = OutboxLock.mutex.withLock {
        val item = db.outbox().byClientId(clientId) ?: return@withLock
        if (item.status != OutboxStatus.FAILED || item.smsAttempts == 0) return@withLock
        smsStep(item.copy(status = OutboxStatus.SMS_SENT, smsTried = "", ackDeadlineAt = now(), lastError = null))
    }

    /**
     * A C| frame for this user arrived (ABE-07 receiver). Marks the report acknowledged and
     * stores the server's answer. Returns false if it matches nothing we sent.
     */
    suspend fun onAck(frame: DecodedFrame): Boolean = OutboxLock.mutex.withLock {
        if (frame["type"] != "C") return@withLock false
        val uid = frame["uid"] as String
        val n = (frame["seq"] as String).toInt()
        val state = frame["state"] as String
        val t = now()
        // An S update is acknowledged with the match id and its own seq (uid = the provider).
        (frame["match_id"] as String?)?.let { db.outbox().statusByMatchSeq(it, n) }?.let { status ->
            if (status.status in setOf(OutboxStatus.QUEUED, OutboxStatus.SMS_SENT)) {
                db.outbox().update(status.copy(status = OutboxStatus.ACKED, ackDeadlineAt = null, lastError = null, updatedAt = t))
            }
            return@withLock true
        }
        val item = db.outbox().byUidSeq(uid, n)?.takeIf { it.kind == OutboxKind.NEED }
        val report = db.reports().byUidSeq(uid, n)
        if (item == null && report == null) return@withLock false
        if (item != null && item.status in setOf(OutboxStatus.QUEUED, OutboxStatus.SMS_SENT)) {
            db.outbox().update(item.copy(status = OutboxStatus.ACKED, ackDeadlineAt = null, lastError = null, updatedAt = t))
        }
        report?.let {
            db.reports().upsert(
                it.copy(
                    channel = it.channel ?: "sms",
                    serverState = mergeState(it.serverState, state),
                    matchId = (frame["match_id"] as String?) ?: it.matchId,
                    etaMin = (frame["eta_min"] as Int?)?.takeIf { eta -> eta > 0 } ?: it.etaMin,
                    updatedAt = t,
                ),
            )
        }
        true
    }

    /** Must be called with the lock held. */
    private suspend fun smsStep(item: OutboxItem) {
        val handedOff = item.smsAttempts > 0
        val tried = item.smsTried.split(',').filter { it.isNotBlank() }.toMutableSet()
        val own = ownPhoneE164()?.filter(Char::isDigit)
        val candidates = db.gateways().all()
            .filter { it.gatewayId !in tried && (own == null || it.phoneE164.filter(Char::isDigit) != own) }

        var current = item
        for (gw in candidates) {
            when (val r = sms.send(gw.phoneE164, item.frame)) {
                SmsResult.Sent -> {
                    tried += gw.gatewayId
                    markSmsSent(current, gw, tried)
                    return
                }
                SmsResult.NoService -> {
                    // Keep the status: QUEUED may still go out over HTTPS later; SMS_SENT must not.
                    current = current.copy(lastError = "No SMS service", updatedAt = now())
                    db.outbox().update(current)
                    scheduler.scheduleSmsRetry(item.clientId, SMS_RETRY_MS)
                    if (!handedOff) scheduler.kickHttp()
                    return
                }
                SmsResult.NoPermission -> {
                    current = current.copy(lastError = "SMS permission not granted", updatedAt = now())
                    db.outbox().update(current)
                    if (!handedOff) scheduler.kickHttp()
                    return
                }
                is SmsResult.Failed -> {
                    tried += gw.gatewayId
                    current = current.copy(smsTried = tried.joinToString(","), lastError = "${gw.gatewayId}: ${r.reason}", updatedAt = now())
                }
            }
        }

        if (handedOff) {
            // Every volunteer had its chance and none confirmed. The user can retry from My reports.
            db.outbox().update(current.copy(status = OutboxStatus.FAILED, ackDeadlineAt = null,
                lastError = "No confirmation from any volunteer", updatedAt = now()))
        } else {
            // Nothing left the phone yet: HTTPS is still safe once the network returns, and every
            // volunteer gets a fresh chance on the next SMS attempt.
            db.outbox().update(current.copy(status = OutboxStatus.QUEUED, smsTried = "",
                lastError = if (candidates.isEmpty() && tried.isEmpty()) "No volunteer numbers cached" else "All volunteer sends failed",
                updatedAt = now()))
            scheduler.kickHttp()
        }
    }

    private suspend fun markSmsSent(item: OutboxItem, gw: CachedGateway, tried: Set<String>) {
        val t = now()
        db.outbox().update(
            item.copy(
                status = OutboxStatus.SMS_SENT, smsAttempts = item.smsAttempts + 1, smsGatewayId = gw.gatewayId,
                smsTried = tried.joinToString(","), ackDeadlineAt = t + ackTimeoutMs, lastError = null, updatedAt = t,
            ),
        )
        db.reports().byClientId(item.clientId)?.let { db.reports().upsert(it.copy(channel = "sms", updatedAt = t)) }
        scheduler.scheduleAckTimeout(item.clientId, ackTimeoutMs)
    }

    /** A later OK (match committed) must not be overwritten by a late receipt ACK. */
    private fun mergeState(old: String?, new: String): String = if (old == "OK" && new == "ACK") old else new

    companion object {
        const val ACK_TIMEOUT_MS = 90_000L
        const val SMS_RETRY_MS = 2 * 60_000L
    }
}
