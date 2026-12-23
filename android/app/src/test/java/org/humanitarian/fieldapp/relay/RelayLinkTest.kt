package org.humanitarian.fieldapp.relay

import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.ResponseBody.Companion.toResponseBody
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.OutboxAckRequest
import org.humanitarian.fieldapp.core.sms.SmsResult
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException
import java.time.Instant

@OptIn(ExperimentalCoroutinesApi::class)
class RelayLinkTest {
    private class FakeSocket(val events: (SocketEvent) -> Unit) : GatewaySocket {
        val sent = mutableListOf<String>()
        var open = true
        var closed = false
        override fun send(text: String): Boolean { if (open) sent += text; return open }
        override fun close() { open = false; closed = true }
        fun json() = sent.map { NetworkModule.json.parseToJsonElement(it).jsonObject }
        fun acks() = json().filter { it.str("action") == "outbox_ack" }
        fun pings() = json().filter { it.str("action") == "ping" }
    }

    private val sockets = mutableListOf<FakeSocket>()
    private val tokens = mutableListOf<Boolean>()
    private val texts = mutableListOf<Pair<String, String>>()
    private val restAcks = mutableListOf<Pair<String, OutboxAckRequest>>()
    private val statuses = mutableListOf<RelayConnection>()
    private var smsResult: SmsResult = SmsResult.Sent
    private var restFailure: Exception? = null
    private val now = Instant.parse("2026-12-24T10:00:00Z")

    private fun TestScope.link() = RelayLink(
        opener = { _, events -> FakeSocket(events).also { sockets += it } },
        idToken = { force -> tokens += force; "jwt" },
        sms = { phone, text -> texts += phone to text; smsResult },
        restAck = { id, body -> restAcks += id to body; restFailure?.let { throw it } },
        battery = { 77 },
        status = { statuses += it },
        nowMs = { testScheduler.currentTime },
        wallClock = { now },
    )

    private fun push(id: String, frame: String = "C|12|OK|ABCD", type: String = "C", to: String = "+919876543210",
                     expires: String = "2026-12-24T10:05:00Z") =
        """{"type":"outbound_sms","outbox_id":"$id","frame":"$frame","frame_type":"$type","recipient_phone":"$to","expires_at":"$expires"}"""

    private fun TestScope.started(): Pair<RelayLink, FakeSocket> {
        val link = link()
        backgroundScope.launch { link.run() }
        runCurrent()
        val s = sockets.last()
        s.events(SocketEvent.Opened)
        runCurrent()
        return link to s
    }

    @Test
    fun connectsAndPingsWithBatteryOnly() = runTest {
        val (_, s) = started()
        assertEquals(RelayConnection.ONLINE, statuses.last())
        val ping = s.pings().single()
        assertEquals(77, ping.int("battery_pct"))
        assertFalse("server owns the counters", "inbound_count" in ping || "outbound_count" in ping)
    }

    @Test
    fun pushedFrameIsTextedAndAckedOverTheSocket() = runTest {
        val (_, s) = started()
        s.events(SocketEvent.Message(push("OB_1")))
        runCurrent()
        assertEquals(listOf("+919876543210" to "C|12|OK|ABCD"), texts)
        val ack = s.acks().single()
        assertEquals("OB_1", ack.str("outbox_id"))
        assertEquals("sent", ack.str("status"))
        assertEquals(now.toString(), ack.str("sent_at"))
        assertTrue(restAcks.isEmpty())
    }

    @Test
    fun sameAckFromPushAndHttpReplyIsTextedOnce() = runTest {
        val (link, s) = started()
        s.events(SocketEvent.Message(push("ACK_1")))
        runCurrent()
        link.sendLocalAck("+919876543210", "C|12|OK|ABCD")
        runCurrent()
        assertEquals(1, texts.size)

        // Other order: HTTP reply first, then the push. Still one SMS, and the push is acked as sent.
        link.sendLocalAck("+919800000000", "C|13|OK|BEEF")
        runCurrent()
        s.events(SocketEvent.Message(push("ACK_2", frame = "C|13|OK|BEEF", to = "+919800000000")))
        runCurrent()
        assertEquals(2, texts.size)
        assertEquals("sent", s.acks().last { it.str("outbox_id") == "ACK_2" }.str("status"))
    }

    @Test
    fun invalidOrExpiredPushesAreReportedNotTexted() = runTest {
        val (_, s) = started()
        s.events(SocketEvent.Message(push("OB_A", frame = "Q|1|X", type = "C")))
        s.events(SocketEvent.Message(push("OB_B", to = "98765")))
        s.events(SocketEvent.Message(push("OB_C", expires = "2026-12-24T09:59:00Z")))
        s.events(SocketEvent.Message("""{"type":"outbound_sms","outbox_id":"OB_D"}"""))
        runCurrent()
        assertTrue(texts.isEmpty())
        val byId = s.acks().associate { it.str("outbox_id") to (it.str("status") to it.str("error_code")) }
        assertEquals("failed" to "INVALID_PUSH", byId["OB_A"])
        assertEquals("failed" to "INVALID_RECIPIENT", byId["OB_B"])
        assertEquals("failed" to "EXPIRED", byId["OB_C"])
        assertEquals("failed" to "INVALID_PUSH", byId["OB_D"])
    }

    @Test
    fun noSignalIsReportedAsFailedSoTheServerReassigns() = runTest {
        val (_, s) = started()
        smsResult = SmsResult.NoService
        s.events(SocketEvent.Message(push("OB_1", frame = "A|5|X", type = "A")))
        runCurrent()
        assertEquals("NO_SERVICE", s.acks().single().str("error_code"))
    }

    @Test
    fun otherServerMessagesAreIgnored() = runTest {
        val (_, s) = started()
        listOf(
            """{"type":"pong","ts":"x","ttl_seconds":900}""",
            """{"type":"error","code":"BAD_REQUEST","message":"Unsupported WebSocket action"}""",
            """{"code":"FORBIDDEN","message":"no"}""",
            "not json",
        ).forEach { s.events(SocketEvent.Message(it)) }
        runCurrent()
        assertTrue(texts.isEmpty())
        assertEquals(1, sockets.size)
        assertEquals(RelayConnection.ONLINE, statuses.last())
    }

    @Test
    fun pingsEveryFiveMinutesAndReconnectsWhenNoPong() = runTest {
        val (_, s) = started()
        s.events(SocketEvent.Message("""{"type":"pong"}"""))
        advanceTimeBy(RelayLink.PING_INTERVAL_MS + 1)
        runCurrent()
        assertEquals(2, s.pings().size)
        // No pong this time: the socket is considered dead and a new one is opened.
        advanceTimeBy(RelayLink.PONG_TIMEOUT_MS + RelayLink.MIN_BACKOFF_MS + 1)
        runCurrent()
        assertTrue(s.closed)
        assertEquals(2, sockets.size)
    }

    @Test
    fun refusedGatewayStopsTheLink() = runTest {
        val link = link()
        var finished = false
        backgroundScope.launch { link.run(); finished = true }
        runCurrent()
        sockets.last().events(SocketEvent.Ended(httpCode = 403))
        runCurrent()
        assertTrue(finished)
        assertEquals(1, sockets.size)
    }

    @Test
    fun rejectedTokenIsRefreshedOnTheNextAttempt() = runTest {
        val link = link()
        backgroundScope.launch { link.run() }
        runCurrent()
        sockets.last().events(SocketEvent.Ended(httpCode = 401))
        advanceTimeBy(RelayLink.MIN_BACKOFF_MS + 1)
        runCurrent()
        assertEquals(listOf(false, true), tokens)
        assertEquals(2, sockets.size)
    }

    @Test
    fun lostNetworkBacksOffAndWakeReconnectsAtOnce() = runTest {
        val link = link()
        backgroundScope.launch { link.run() }
        runCurrent()
        sockets.last().events(SocketEvent.Ended())
        runCurrent()
        assertEquals(RelayConnection.WAITING_FOR_NETWORK, statuses.last())
        assertEquals(1, sockets.size)
        link.wake()
        runCurrent()
        assertEquals(2, sockets.size)
    }

    @Test
    fun ackFallsBackToRestWhenTheSocketIsDownAnd404IsFinal() = runTest {
        val (link, s) = started()
        s.open = false // socket died between the push and the SMS result
        restFailure = HttpException(Response.error<Any>(404, "{}".toResponseBody()))
        s.events(SocketEvent.Message(push("ACK_9")))
        runCurrent()
        advanceTimeBy(RelayLink.REST_ACK_RETRY_MS * 3)
        runCurrent()
        assertEquals(1, restAcks.size) // 404 is not retried
        assertEquals("ACK_9" to "sent", restAcks.single().first to restAcks.single().second.status)
        assertNull(restAcks.single().second.errorCode)
        link.wake()
    }

    @Test
    fun restAckRetriesNetworkErrors() = runTest {
        val (_, s) = started()
        s.open = false
        restFailure = IOException("offline")
        s.events(SocketEvent.Message(push("OB_7")))
        runCurrent()
        advanceTimeBy(RelayLink.REST_ACK_RETRY_MS * 3)
        runCurrent()
        assertEquals(RelayLink.REST_ACK_ATTEMPTS, restAcks.size)
    }

    @Test
    fun smsTimeoutStaysBelowServerFailover() {
        assertTrue(RelayLink.SMS_SENT_TIMEOUT_MS < 60_000L)
    }

    private companion object {
        fun JsonObject.str(k: String) = this[k]?.jsonPrimitive?.content
        fun JsonObject.int(k: String) = this[k]?.jsonPrimitive?.content?.toInt()
    }
}
