package org.humanitarian.fieldapp.core.sync

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.humanitarian.fieldapp.core.db.DbTestBase
import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.OutboxKind
import org.humanitarian.fieldapp.core.db.OutboxStatus
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.ResourceQuantityItem
import org.humanitarian.fieldapp.core.network.UpdateMatchStatusRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class OutboxSenderTest : DbTestBase() {
    private val server = MockWebServer()
    private lateinit var sender: OutboxSender

    @Before fun start() { server.start(); sender = OutboxSender(db, { server.pactApi(readTimeoutMs = 300) }) { 1_000L } }
    @After fun stop() = server.shutdown()

    private val needJson = NetworkModule.json.encodeToString(
        CreateNeedRequest.serializer(),
        CreateNeedRequest(uid = "U1", seq = 7, situation = "1", headcount = "2", injury = "0", mobility = "0", urgency = "H",
            resources = listOf(ResourceQuantityItem("W", 6))),
    )

    private suspend fun queueNeed(clientId: String = "c1"): Long {
        db.reports().upsert(SubmittedReport(clientId, "U1", 7, "1", "H", "2", "W", createdAt = 1, updatedAt = 1))
        return db.outbox().insert(OutboxItem(clientId = clientId, kind = OutboxKind.NEED, seq = 7, uid = "U1",
            frame = "Q|007|U1|...", httpBody = needJson, createdAt = 1, updatedAt = 1))
    }

    @Test
    fun acceptedNeedIsMarkedSentAndReportUpdated() = runBlocking {
        val id = queueNeed()
        server.enqueue(MockResponse().setResponseCode(202).setBody("""{"run_id":"run_X","request_id":"R1","status":"accepted"}"""))

        val r = sender.drain()

        assertEquals(1, r.sent)
        assertFalse(r.shouldRetry)
        assertEquals(OutboxStatus.SENT_HTTP, db.outbox().byId(id)!!.status)
        val report = db.reports().byClientId("c1")!!
        assertEquals("http" to "R1", report.channel to report.requestId)
        assertTrue(server.takeRequest().body.readUtf8().contains("\"seq\":7"))
    }

    @Test
    fun badRequestFailsPermanently() = runBlocking {
        val id = queueNeed()
        server.enqueue(MockResponse().setResponseCode(400).setBody("""{"code":"BAD_REQUEST","message":"bad urgency"}"""))
        assertEquals(1, sender.drain().failed)
        val item = db.outbox().byId(id)!!
        assertEquals(OutboxStatus.FAILED, item.status)
        assertTrue(item.lastError!!.contains("bad urgency"))
    }

    @Test
    fun serverErrorRetriesAndMarksMaybeDelivered() = runBlocking {
        val id = queueNeed()
        server.enqueue(MockResponse().setResponseCode(503))
        val r = sender.drain()
        assertTrue(r.shouldRetry)
        val item = db.outbox().byId(id)!!
        assertEquals(OutboxStatus.QUEUED, item.status)
        assertTrue(item.httpMaybeDelivered)
        assertEquals(1, item.httpAttempts)
    }

    @Test
    fun readTimeoutAfterSendingCountsAsMaybeDelivered() = runBlocking {
        val id = queueNeed()
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE))
        assertTrue(sender.drain().shouldRetry)
        assertTrue(db.outbox().byId(id)!!.httpMaybeDelivered)
    }

    @Test
    fun connectionRefusedIsDefinitelyNotDelivered() = runBlocking {
        val id = queueNeed()
        server.shutdown()
        assertTrue(sender.drain().shouldRetry)
        val item = db.outbox().byId(id)!!
        assertFalse(item.httpMaybeDelivered)
        assertTrue(item.lastError!!.startsWith("network"))
    }

    @Test
    fun unauthorizedStopsTheDrain() = runBlocking {
        queueNeed("c1"); queueNeed("c2")
        server.enqueue(MockResponse().setResponseCode(401))
        val r = sender.drain()
        assertTrue(r.authRequired)
        assertFalse(r.shouldRetry)
        assertEquals(2, r.pending)
        assertEquals(1, server.requestCount)
    }

    @Test
    fun statusItemPostsToMatchStatus() = runBlocking {
        val body = NetworkModule.json.encodeToString(UpdateMatchStatusRequest.serializer(), UpdateMatchStatusRequest(seq = 3, sFrame = "S|003|M1|2|ABCD"))
        val id = db.outbox().insert(OutboxItem(clientId = "s1", kind = OutboxKind.STATUS, seq = 3, uid = "U1", frame = "S|003|M1|2|ABCD",
            httpBody = body, matchId = "M1", createdAt = 1, updatedAt = 1))
        server.enqueue(MockResponse().setBody("""{"match_id":"M1","status":"in_transit","previous_status":"dispatched","status_code":"2","seq":3,"updated_at":"2026-12-22T10:00:00Z"}"""))
        sender.drain()
        assertEquals("/api/v1/matches/M1/status", server.takeRequest().path)
        assertEquals(OutboxStatus.SENT_HTTP, db.outbox().byId(id)!!.status)
    }
}
