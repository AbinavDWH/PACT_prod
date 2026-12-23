package org.humanitarian.fieldapp.relay

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.selects.onTimeout
import kotlinx.coroutines.selects.select
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.decodeFromJsonElement
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.OutboxAckRequest
import org.humanitarian.fieldapp.core.network.WsGatewayOutboxAck
import org.humanitarian.fieldapp.core.network.WsGatewayPing
import org.humanitarian.fieldapp.core.network.WsOutboundSmsPush
import org.humanitarian.fieldapp.core.sms.SmsResult
import org.humanitarian.fieldapp.core.sms.SmsTransport
import retrofit2.HttpException
import java.io.IOException
import java.time.Instant

/** What the socket reports back to [RelayLink]. */
sealed interface SocketEvent {
    data object Opened : SocketEvent
    data class Message(val text: String) : SocketEvent

    /** Closed or failed. [httpCode] is set when the upgrade itself was refused (401/403). */
    data class Ended(val httpCode: Int? = null) : SocketEvent
}

interface GatewaySocket {
    /** False if the socket is no longer open. */
    fun send(text: String): Boolean
    fun close()
}

/** Opens WSS /ws/gateway with [idToken]; every event is delivered to [events]. */
fun interface GatewaySocketOpener {
    fun open(idToken: String, events: (SocketEvent) -> Unit): GatewaySocket
}

/** REST fallback for POST /gateways/me/outbox/{id}/ack when the socket is down. */
fun interface RestOutboxAck {
    suspend fun ack(outboxId: String, body: OutboxAckRequest)
}

/**
 * ABE-10 relay engine, kept free of Android Service code so it can be unit tested.
 *
 * - Keeps WSS /ws/gateway open, reconnecting with backoff (and at once when [wake] is called).
 * - Sends a JSON ping every 5 minutes (battery only; the server owns the counters) and treats
 *   a missing pong as a dead socket.
 * - Texts pushed C|/A| frames with [sms] one at a time and reports outbox_ack (WebSocket, or
 *   REST when the socket is down). The server re-assigns an un-acked push after 60 s, so the
 *   SMS timeout must stay below that.
 * - The same C| can arrive twice (WebSocket push and the /sms/inbound HTTP reply), so recent
 *   (recipient, frame) pairs are never texted again.
 */
class RelayLink(
    private val opener: GatewaySocketOpener,
    private val idToken: suspend (forceRefresh: Boolean) -> String?,
    private val sms: SmsTransport,
    private val restAck: RestOutboxAck,
    private val battery: () -> Int?,
    private val status: (RelayConnection) -> Unit,
    /** Monotonic milliseconds, for timers. */
    private val nowMs: () -> Long,
    /** Wall clock, for push expiry. */
    private val wallClock: () -> Instant = Instant::now,
) {
    private val outgoing = Channel<Outgoing>(Channel.UNLIMITED)
    private val wakeups = Channel<Unit>(Channel.CONFLATED)
    private val recent = RecentSends(DEDUPE_WINDOW_MS, nowMs)

    @Volatile private var socket: GatewaySocket? = null

    private sealed interface Outgoing {
        /** Text [frame] to [recipient]; [outboxId] is null for C| frames from the HTTP reply. */
        data class Text(val outboxId: String?, val recipient: String, val frame: String) : Outgoing

        /** A push that must not be texted (invalid or expired): only report it. */
        data class Reject(val outboxId: String, val errorCode: String) : Outgoing
    }

    /** Network came back: skip the remaining backoff. */
    fun wake() { wakeups.trySend(Unit) }

    /** A C| from the /sms/inbound HTTP reply (ABE-11 path). Sent unless the push already sent it. */
    fun sendLocalAck(recipientPhone: String, frame: String) {
        outgoing.trySend(Outgoing.Text(null, recipientPhone, frame))
    }

    /**
     * Runs until cancelled, or returns when the server refuses this gateway (403: suspended or
     * no longer active), after which Relay Mode must be turned off. Sign-out is the caller's job.
     */
    suspend fun run(): Unit = coroutineScope {
        val smsWorker = launch { for (item in outgoing) deliver(item) }
        try {
            connectLoop()
        } finally {
            smsWorker.cancel()
            socket?.close()
            socket = null
        }
    }

    private suspend fun connectLoop() {
        var backoff = MIN_BACKOFF_MS
        var forceRefresh = false
        while (true) {
            status(RelayConnection.CONNECTING)
            // Null: signed out, or offline with an expired token. Either way wait and retry.
            val token = try { idToken(forceRefresh) } catch (e: CancellationException) { throw e } catch (_: Exception) { null }
            forceRefresh = false
            if (token != null) {
                when (val end = session(token)) {
                    is SessionEnd.Refused ->
                        if (end.httpCode == 403) return
                        else forceRefresh = true // 401: the token was rejected, refresh it once
                    SessionEnd.WasOnline -> backoff = MIN_BACKOFF_MS
                    SessionEnd.NeverOpened -> Unit
                }
            }
            status(RelayConnection.WAITING_FOR_NETWORK)
            select {
                wakeups.onReceive { }
                onTimeout(backoff) { }
            }
            backoff = (backoff * 2).coerceAtMost(MAX_BACKOFF_MS)
        }
    }

    private sealed interface SessionEnd {
        data object WasOnline : SessionEnd
        data object NeverOpened : SessionEnd
        data class Refused(val httpCode: Int) : SessionEnd
    }

    private suspend fun session(token: String): SessionEnd {
        val events = Channel<SocketEvent>(Channel.UNLIMITED)
        val ws = opener.open(token) { events.trySend(it) }
        try {
            when (val first = withTimeoutOrNull(OPEN_TIMEOUT_MS) { events.receive() }) {
                SocketEvent.Opened -> Unit
                is SocketEvent.Ended -> return first.httpCode?.takeIf { it == 401 || it == 403 }
                    ?.let { SessionEnd.Refused(it) } ?: SessionEnd.NeverOpened
                else -> return SessionEnd.NeverOpened
            }
            socket = ws
            status(RelayConnection.ONLINE)
            sendPing(ws)
            var pongDeadline: Long? = nowMs() + PONG_TIMEOUT_MS
            var nextPing = nowMs() + PING_INTERVAL_MS
            while (true) {
                val wait = ((pongDeadline ?: nextPing) - nowMs()).coerceAtLeast(0)
                val event = withTimeoutOrNull(wait) { events.receive() }
                if (event == null) {
                    if (pongDeadline != null && nowMs() >= pongDeadline) return SessionEnd.WasOnline // dead socket
                    if (nowMs() >= nextPing) {
                        sendPing(ws)
                        pongDeadline = nowMs() + PONG_TIMEOUT_MS
                        nextPing = nowMs() + PING_INTERVAL_MS
                    }
                    continue
                }
                when (event) {
                    is SocketEvent.Message -> if (onMessage(event.text)) pongDeadline = null
                    is SocketEvent.Ended -> return SessionEnd.WasOnline
                    SocketEvent.Opened -> Unit
                }
            }
        } finally {
            if (socket === ws) socket = null
            ws.close()
        }
    }

    private fun sendPing(ws: GatewaySocket) {
        ws.send(NetworkModule.json.encodeToString(WsGatewayPing.serializer(), WsGatewayPing(batteryPct = battery())))
    }

    /** Handles one server message. Returns true for a pong. Anything unknown is ignored. */
    private fun onMessage(text: String): Boolean {
        val obj = runCatching { NetworkModule.json.parseToJsonElement(text).jsonObject }.getOrNull() ?: return false
        return when (obj.type()) {
            "pong" -> true
            "outbound_sms" -> { onPush(obj); false }
            else -> false // {"type":"error"} / {code,message}: a refused gateway is closed by the server
        }
    }

    private fun JsonObject.type(): String? = this["type"]?.jsonPrimitive?.contentOrNull

    private fun onPush(obj: JsonObject) {
        val push = runCatching { NetworkModule.json.decodeFromJsonElement<WsOutboundSmsPush>(obj) }.getOrNull()
        if (push == null) {
            obj["outbox_id"]?.jsonPrimitive?.contentOrNull?.let { id -> outgoing.trySend(Outgoing.Reject(id, "INVALID_PUSH")) }
            return
        }
        val problem = when {
            push.frameType !in setOf("C", "A") || !push.frame.startsWith("${push.frameType}|") -> "INVALID_PUSH"
            push.frame.length > MAX_FRAME_CHARS -> "INVALID_PUSH"
            !E164.matches(push.recipientPhone) -> "INVALID_RECIPIENT"
            isExpired(push.expiresAt) -> "EXPIRED"
            else -> null
        }
        outgoing.trySend(
            if (problem != null) Outgoing.Reject(push.outboxId, problem)
            else Outgoing.Text(push.outboxId, push.recipientPhone, push.frame),
        )
    }

    private fun isExpired(expiresAt: String): Boolean =
        runCatching { Instant.parse(expiresAt).isBefore(wallClock()) }.getOrDefault(false)

    private suspend fun deliver(item: Outgoing) = when (item) {
        is Outgoing.Reject -> ack(item.outboxId, "failed", item.errorCode)
        is Outgoing.Text -> deliverText(item)
    }

    private suspend fun deliverText(item: Outgoing.Text) {
        if (recent.seen(item.recipient, item.frame)) {
            item.outboxId?.let { ack(it, "sent", null) } // already went out on this phone
            return
        }
        val result = try { sms.send(item.recipient, item.frame) } catch (e: CancellationException) { throw e } catch (_: Exception) { SmsResult.Failed("exception") }
        if (result == SmsResult.Sent) recent.remember(item.recipient, item.frame)
        val id = item.outboxId ?: return
        when (result) {
            SmsResult.Sent -> ack(id, "sent", null)
            SmsResult.NoService -> ack(id, "failed", "NO_SERVICE")
            SmsResult.NoPermission -> ack(id, "failed", "NO_SMS_PERMISSION")
            is SmsResult.Failed -> ack(id, "failed", "SMS_FAILED")
        }
    }

    /** WebSocket first (fire-and-forget); REST if the socket is down. 403/404 are final. */
    private suspend fun ack(outboxId: String, status: String, errorCode: String?) {
        val now = wallClock().toString()
        val sentAt = if (status == "sent") now else null
        val ws = socket
        val viaSocket = ws?.send(
            NetworkModule.json.encodeToString(
                WsGatewayOutboxAck.serializer(),
                WsGatewayOutboxAck(outboxId = outboxId, status = status, errorCode = errorCode, sentAt = sentAt),
            ),
        ) == true
        if (viaSocket) return
        repeat(REST_ACK_ATTEMPTS) { attempt ->
            try {
                restAck.ack(outboxId, OutboxAckRequest(status = status, errorCode = errorCode, sentAt = sentAt))
                return
            } catch (e: HttpException) {
                if (e.code() in 400..499 && e.code() != 408 && e.code() != 429) return // e.g. 404 for ACK_ pushes
            } catch (e: CancellationException) {
                throw e
            } catch (_: IOException) {
            } catch (_: Exception) {
                return
            }
            if (attempt < REST_ACK_ATTEMPTS - 1) delay(REST_ACK_RETRY_MS)
        }
    }

    companion object {
        const val PING_INTERVAL_MS = 5 * 60_000L
        const val PONG_TIMEOUT_MS = 30_000L
        const val OPEN_TIMEOUT_MS = 30_000L
        const val MIN_BACKOFF_MS = 2_000L
        const val MAX_BACKOFF_MS = 60_000L
        const val DEDUPE_WINDOW_MS = 15 * 60_000L

        /** Must stay below the server's 60 s outbox failover so a slow radio is not doubled up. */
        const val SMS_SENT_TIMEOUT_MS = 40_000L
        const val MAX_FRAME_CHARS = 160
        const val REST_ACK_ATTEMPTS = 3
        const val REST_ACK_RETRY_MS = 5_000L
        private val E164 = Regex("\\+[1-9][0-9]{7,14}")
    }
}

/** (recipient, frame) pairs texted recently from this phone. */
internal class RecentSends(private val windowMs: Long, private val nowMs: () -> Long) {
    private val sent = LinkedHashMap<String, Long>()

    @Synchronized fun seen(recipient: String, frame: String): Boolean {
        prune()
        return sent.containsKey(key(recipient, frame))
    }

    @Synchronized fun remember(recipient: String, frame: String) {
        prune()
        sent[key(recipient, frame)] = nowMs()
    }

    private fun prune() {
        val cutoff = nowMs() - windowMs
        sent.entries.removeAll { it.value < cutoff }
    }

    private fun key(recipient: String, frame: String) = "$recipient\n$frame"
}
