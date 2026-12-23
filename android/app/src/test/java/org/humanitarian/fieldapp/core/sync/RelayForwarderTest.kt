package org.humanitarian.fieldapp.core.sync

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.humanitarian.fieldapp.core.db.DbTestBase
import org.humanitarian.fieldapp.core.db.RelayInboundItem
import org.humanitarian.fieldapp.core.db.SyncMeta
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class RelayForwarderTest : DbTestBase() {
    private val server = MockWebServer()
    private lateinit var fwd: RelayForwarder

    @Before fun start() { server.start(); fwd = RelayForwarder(db, { server.pactApi() }) { 1_000L } }
    @After fun stop() = server.shutdown()

    private val me = """{"gateway_id":"GW7","uid":"U9","region":"bhopal","device_label":"Pixel","gateway_status":"active","connection_state":"online","battery_pct":90,"inbound_count":0,"outbound_count":0,"created_at":"2026-12-22T10:00:00Z"}"""

    private suspend fun queue(frame: String) = db.relayInbound().insert(
        RelayInboundItem(frame = frame, senderPhone = "+919876543210", receivedAt = "2026-12-22T10:00:00Z", createdAt = 1_000),
    )

    @Test
    fun forwardsWithCachedGatewayIdAndDeletesRow() = runBlocking {
        queue("Q|001|U1|15223C03Q0|6QR6VFBQ33|170E")
        server.enqueue(MockResponse().setBody(me))
        server.enqueue(MockResponse().setResponseCode(202).setBody("""{"run_id":"run_X","status":"accepted","ack_frame":"C|001|U1|-|OK|0|ABCD"}"""))

        val r = fwd.drain()

        assertEquals(1, r.forwarded)
        assertEquals(listOf(RelayForwarder.AckToSend("+919876543210", "C|001|U1|-|OK|0|ABCD")), r.acks)
        assertEquals(0, db.relayInbound().pending().size)
        assertEquals("/api/v1/gateways/me", server.takeRequest().path)
        val body = server.takeRequest().body.readUtf8()
        assertTrue(body, "\"gateway_id\":\"GW7\"" in body && "\"sender_phone\":\"+919876543210\"" in body)
        assertEquals("GW7", db.syncMeta().get(RelayForwarder.KEY_GATEWAY_ID))
    }

    @Test
    fun notActiveGatewayForwardsNothing() = runBlocking {
        queue("Q|001|U1|x|y|ABCD")
        server.enqueue(MockResponse().setBody(me.replace("\"active\"", "\"pending\"")))
        val r = fwd.drain()
        assertEquals("gateway not active", r.stopReason)
        assertEquals(1, server.requestCount)
        assertEquals(1, db.relayInbound().pending().size)
    }

    @Test
    fun malformedFrameIsDroppedNotRetried() = runBlocking {
        db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, "GW7"))
        queue("Q|bad")
        server.enqueue(MockResponse().setResponseCode(400).setBody("""{"code":"BAD_REQUEST","message":"BAD_CRC"}"""))
        assertEquals(1, fwd.drain().dropped)
        assertEquals(0, db.relayInbound().pending().size)
    }

    @Test
    fun suspendedGatewayStopsAndForgetsId() = runBlocking {
        db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, "GW7"))
        queue("Q|001|U1|x|y|ABCD")
        server.enqueue(MockResponse().setResponseCode(403))
        val r = fwd.drain()
        assertEquals("HTTP 403", r.stopReason)
        assertNull(db.syncMeta().get(RelayForwarder.KEY_GATEWAY_ID))
        assertEquals(1, db.relayInbound().pending().size)
    }

    @Test
    fun networkErrorKeepsRowForRetry() = runBlocking {
        db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, "GW7"))
        queue("Q|001|U1|x|y|ABCD")
        server.shutdown()
        val r = fwd.drain()
        assertTrue(r.shouldRetry)
        assertEquals(1, db.relayInbound().pending().single().attempts)
    }

    @Test
    fun offlineBeforeGatewayIdIsCachedRetriesLater() = runBlocking {
        queue("Q|001|U1|x|y|ABCD")
        server.shutdown() // no data, no cached gateway_id
        val r = fwd.drain()
        assertNull(r.stopReason)
        assertTrue("worker must retry, not give up", r.shouldRetry)
        assertEquals(1, db.relayInbound().pending().size)
    }

    @Test
    fun drainsMoreThanOneBatch() = runBlocking {
        db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, "GW7"))
        repeat(120) { queue("Q|%03d|U1|x|y|ABCD".format(it)) }
        repeat(120) { server.enqueue(MockResponse().setResponseCode(202).setBody("""{"run_id":"run_$it","status":"accepted"}""")) }
        val r = fwd.drain()
        assertEquals(120, r.forwarded)
        assertEquals(0, r.pending)
    }

    @Test
    fun serverErrorsDoNotLoopWithinOneRun() = runBlocking {
        db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, "GW7"))
        queue("Q|001|U1|x|y|ABCD")
        queue("Q|002|U1|x|y|ABCD")
        repeat(2) { server.enqueue(MockResponse().setResponseCode(503)) }
        val r = fwd.drain()
        assertEquals(2, server.requestCount)
        assertEquals(2, r.pending)
        assertTrue(r.shouldRetry)
    }

    @Test
    fun rowIsDeletedOnceItHasFailedTooOften() = runBlocking {
        db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, "GW7"))
        db.relayInbound().insert(
            RelayInboundItem(frame = "Q|001|U1|x|y|ABCD", senderPhone = "+919876543210", receivedAt = "2026-12-22T10:00:00Z",
                createdAt = 1_000, attempts = RelayForwarder.MAX_ATTEMPTS - 1),
        )
        server.enqueue(MockResponse().setResponseCode(503))
        val r = fwd.drain()
        assertEquals(1, r.dropped)
        assertEquals(0, db.relayInbound().pendingCount())
    }
}
