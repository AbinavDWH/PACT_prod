package org.humanitarian.fieldapp.field.send

import org.humanitarian.fieldapp.core.sms.SmsResult
import org.humanitarian.fieldapp.core.sms.SmsTransport

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.humanitarian.fieldapp.core.codec.SharedContracts
import org.humanitarian.fieldapp.core.codec.SosReport
import org.humanitarian.fieldapp.core.db.DbTestBase
import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.OutboxStatus
import org.humanitarian.fieldapp.core.db.SeqAllocator
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.core.network.ResourceQuantityItem
import org.humanitarian.fieldapp.core.sync.OutboxSender
import org.humanitarian.fieldapp.core.sync.pactApi
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class FieldSendChainTest : DbTestBase() {
    private val server = MockWebServer()
    private var clock = 1_000_000L
    private var online = true
    private var ownPhone: String? = null

    /** Scripted radio: each call pops the next result (default Sent) and is recorded. */
    private val smsResults = ArrayDeque<SmsResult>()
    private val smsSent = mutableListOf<Pair<String, String>>()
    private var smsThrows = false
    private val sms = SmsTransport { phone, text ->
        if (smsThrows) error("radio crashed")
        smsSent += phone to text; smsResults.removeFirstOrNull() ?: SmsResult.Sent
    }

    private val ackTimeouts = mutableListOf<Pair<String, Long>>()
    private val smsRetries = mutableListOf<String>()
    private var httpKicks = 0
    private val scheduler = object : FieldScheduler {
        override fun scheduleAckTimeout(clientId: String, delayMs: Long) { ackTimeouts += clientId to delayMs }
        override fun scheduleSmsRetry(clientId: String, delayMs: Long) { smsRetries += clientId }
        override fun kickHttp() { httpKicks++ }
    }

    private lateinit var chain: FieldSendChain
    private lateinit var http: OutboxSender

    private val report = SosReport("5", "2", "2", "3", "C", setOf("W", "M", "V"), emptySet(), 23.25991, 77.41263)
    private val need = CreateNeedRequest(uid = "", situation = "5", headcount = "2", injury = "2", mobility = "3", urgency = "C",
        resources = listOf(ResourceQuantityItem("W", 6)), lat = 23.25991, lon = 77.41263)

    @Before fun start() {
        server.start()
        http = OutboxSender(db, { server.pactApi(readTimeoutMs = 300) }) { clock }
        chain = FieldSendChain(
            db = db, codec = SharedContracts.codec, seq = SeqAllocator(db),
            http = http,
            sms = sms, scheduler = scheduler, isOnline = { online }, ownPhoneE164 = { ownPhone }, now = { clock },
        )
        runBlocking { db.gateways().insertAll(listOf(gateway("GW1", 1, "+919000000001"), gateway("GW2", 2, "+919000000002"), gateway("GW3", 3, "+919000000003"))) }
    }

    @After fun stop() = runCatching { server.shutdown() }.let { }

    private suspend fun item(id: String): OutboxItem = db.outbox().byClientId(id)!!

    @Test
    fun onlineAcceptedGoesOverHttpsOnly() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(202).setBody("""{"run_id":"run_X","request_id":"R1","status":"accepted"}"""))
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.SENT_HTTP, item(id).status)
        assertTrue(smsSent.isEmpty())
        val body = server.takeRequest().body.readUtf8()
        assertTrue(body, "\"uid\":\"U1\"" in body && "\"seq\":1" in body)
        assertEquals("http", db.reports().byClientId(id)!!.channel)
    }

    @Test
    fun offlineSendsQFrameToVolunteerOneAndWaitsForAck() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        val it = item(id)
        assertEquals(OutboxStatus.SMS_SENT, it.status)
        assertEquals(listOf("+919000000001" to it.frame), smsSent)
        assertTrue(it.frame.startsWith("Q|001|U1|15223C03Q0|"))
        assertEquals(clock + FieldSendChain.ACK_TIMEOUT_MS, it.ackDeadlineAt)
        assertEquals(listOf(id to FieldSendChain.ACK_TIMEOUT_MS), ackTimeouts)
        assertEquals(0, server.requestCount)
        assertEquals("sms", db.reports().byClientId(id)!!.channel)
    }

    @Test
    fun noAckFailsOverToVolunteerTwoWithSameFrame() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        val first = item(id).frame
        clock += FieldSendChain.ACK_TIMEOUT_MS
        chain.onAckTimeout(id)
        assertEquals(listOf("+919000000001", "+919000000002"), smsSent.map { it.first })
        assertEquals(setOf(first), smsSent.map { it.second }.toSet())
        val it = item(id)
        assertEquals("GW2", it.smsGatewayId)
        assertEquals(2, it.smsAttempts)
        assertEquals("GW1,GW2", it.smsTried)
    }

    @Test
    fun earlyTimeoutJustReschedules() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        clock += 10_000
        chain.onAckTimeout(id)
        assertEquals(1, smsSent.size)
        assertEquals(id to FieldSendChain.ACK_TIMEOUT_MS - 10_000, ackTimeouts.last())
    }

    @Test
    fun sendFailureMovesStraightToNextVolunteer() = runBlocking {
        online = false
        smsResults += SmsResult.Failed("generic")
        val id = chain.submitNeed("U1", report, need)
        assertEquals(listOf("+919000000001", "+919000000002"), smsSent.map { it.first })
        assertEquals("GW2", item(id).smsGatewayId)
    }

    @Test
    fun allVolunteersSilentEndsFailedAndRetryStartsOver() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        repeat(3) { clock += FieldSendChain.ACK_TIMEOUT_MS; chain.onAckTimeout(id) }
        val failed = item(id)
        assertEquals(OutboxStatus.FAILED, failed.status)
        assertEquals("No confirmation from any volunteer", failed.lastError)
        assertEquals(3, smsSent.size)

        chain.retrySms(id)
        assertEquals(OutboxStatus.SMS_SENT, item(id).status)
        assertEquals("+919000000001", smsSent.last().first)
    }

    @Test
    fun ackMarksAcknowledgedAndLateTimeoutIsIgnored() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        val ack = SharedContracts.codec.parse(SharedContracts.codec.build("C", "001", "U1", "-", "ACK", 0))
        assertTrue(chain.onAck(ack))
        assertEquals(OutboxStatus.ACKED, item(id).status)
        clock += FieldSendChain.ACK_TIMEOUT_MS
        chain.onAckTimeout(id)
        assertEquals(1, smsSent.size)

        // Later commit confirmation carries the match and ETA; a stray receipt must not undo it.
        chain.onAck(SharedContracts.codec.parse(SharedContracts.codec.build("C", "001", "U1", "01JFQ8Z6M3K9T2V7X4B5N6P8RD", "OK", 36)))
        chain.onAck(ack)
        val r = db.reports().byClientId(id)!!
        assertEquals("OK" to 36, r.serverState to r.etaMin)
        assertEquals("01JFQ8Z6M3K9T2V7X4B5N6P8RD", r.matchId)
    }

    @Test
    fun unknownAckIsRejected() = runBlocking {
        assertFalse(chain.onAck(SharedContracts.codec.parse(SharedContracts.codec.build("C", "042", "OTHER", "-", "ACK", 0))))
    }

    @Test
    fun connectionRefusedFallsBackToSms() = runBlocking {
        server.shutdown()
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.SMS_SENT, item(id).status)
        assertEquals(1, item(id).httpAttempts)
    }

    @Test
    fun maybeDeliveredHttpNeverFallsBackToSms() = runBlocking {
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.NO_RESPONSE))
        val id = chain.submitNeed("U1", report, need)
        val it = item(id)
        assertEquals(OutboxStatus.QUEUED, it.status)
        assertTrue(it.httpMaybeDelivered)
        assertTrue(smsSent.isEmpty())
        assertEquals(1, httpKicks)

        online = false // even offline later, it must wait for HTTPS
        chain.process(id)
        assertTrue(smsSent.isEmpty())
    }

    @Test
    fun serverErrorAlsoBlocksSmsFallback() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(502))
        val id = chain.submitNeed("U1", report, need)
        assertTrue(item(id).httpMaybeDelivered)
        assertTrue(smsSent.isEmpty())
    }

    @Test
    fun unauthorizedFallsBackToSms() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(401))
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.SMS_SENT, item(id).status)
    }

    @Test
    fun badRequestIsFinalAndNotRetriedBySms() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(400).setBody("""{"code":"BAD_REQUEST","message":"x"}"""))
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.FAILED, item(id).status)
        assertTrue(smsSent.isEmpty())
    }

    @Test
    fun noServiceKeepsQueuedForHttpsAndRetriesSmsLater() = runBlocking {
        online = false
        smsResults += SmsResult.NoService
        val id = chain.submitNeed("U1", report, need)
        val it = item(id)
        assertEquals(OutboxStatus.QUEUED, it.status)
        assertEquals("No SMS service", it.lastError)
        assertEquals(listOf(id), smsRetries)
        assertEquals(1, httpKicks)
        assertEquals(1, smsSent.size) // did not burn through the other volunteers
    }

    @Test
    fun noServiceAfterHandOffNeverReturnsToHttps() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        smsResults += SmsResult.NoService
        clock += FieldSendChain.ACK_TIMEOUT_MS
        chain.onAckTimeout(id)
        assertEquals(OutboxStatus.SMS_SENT, item(id).status)
        assertEquals(0, httpKicks)
    }

    @Test
    fun missingPermissionWaitsForHttps() = runBlocking {
        online = false
        smsResults += SmsResult.NoPermission
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.QUEUED, item(id).status)
        assertEquals("SMS permission not granted", item(id).lastError)
        assertEquals(1, httpKicks)
    }

    @Test
    fun noVolunteersCachedStaysQueued() = runBlocking {
        db.gateways().clear()
        online = false
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.QUEUED, item(id).status)
        assertEquals("No volunteer numbers cached", item(id).lastError)
    }

    @Test
    fun ownNumberIsSkipped() = runBlocking {
        online = false
        ownPhone = "+919000000001"
        chain.submitNeed("U1", report, need)
        assertEquals("+919000000002", smsSent.single().first)
    }

    @Test
    fun sweepFailsOverOverdueSends() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        clock += FieldSendChain.ACK_TIMEOUT_MS + 1
        chain.sweepOverdue()
        assertEquals("GW2", item(id).smsGatewayId)
    }

    @Test
    fun eachReportGetsTheNextSeq() = runBlocking {
        online = false
        val a = chain.submitNeed("U1", report, need)
        val b = chain.submitNeed("U1", report, need)
        assertEquals(listOf(1, 2), listOf(item(a).seq, item(b).seq))
        assertTrue(item(b).frame.startsWith("Q|002|"))
        assertNull(db.outbox().byClientId("nope"))
    }

    @Test
    fun crashDuringFirstAttemptStillReturnsTheQueuedReport() = runBlocking {
        online = false
        smsThrows = true
        val id = chain.submitNeed("U1", report, need)
        assertEquals(OutboxStatus.QUEUED, item(id).status)
        assertEquals(listOf(id), smsRetries)
        assertEquals(1, httpKicks)
    }

    // ABE-07: S frames for mission / follow-up status updates

    private val statusOk = """{"match_id":"M1","status":"delivered","previous_status":"in_transit","status_code":"3","seq":42,"updated_at":"2026-12-22T10:00:00Z"}"""

    @Test
    fun statusUpdateGoesOverHttpsNumberedAboveTheServer() = runBlocking {
        server.enqueue(MockResponse().setBody(statusOk))
        val id = chain.submitStatus("ORG1", "M1", "3", serverSeq = 41)
        val it = item(id)
        assertEquals(OutboxStatus.SENT_HTTP, it.status)
        assertEquals(42, it.seq)
        val req = server.takeRequest()
        assertEquals("/api/v1/matches/M1/status", req.path)
        val body = req.body.readUtf8()
        assertTrue(body, "\"seq\":42" in body && "\"s_frame\":\"${it.frame}\"" in body && it.frame.startsWith("S|042|M1|3|"))
    }

    @Test
    fun offlineStatusUpdateGoesToAVolunteerAndIsAckedByMatchAndSeq() = runBlocking {
        online = false
        val id = chain.submitStatus("ORG1", "M1", "2")
        assertEquals(OutboxStatus.SMS_SENT, item(id).status)
        assertTrue(smsSent.single().second.startsWith("S|001|M1|2|"))
        // The backend acknowledges an S frame with uid = provider, the match id and the same seq.
        assertTrue(chain.onAck(SharedContracts.codec.parse(SharedContracts.codec.build("C", "001", "ORG1", "M1", "ACK", 0))))
        assertEquals(OutboxStatus.ACKED, item(id).status)
    }

    @Test
    fun replayOfAStatusThatMayHaveArrivedCountsAsSentOnConflict() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(503))
        val id = chain.submitStatus("ORG1", "M1", "3")
        assertTrue(item(id).httpMaybeDelivered)
        assertTrue(smsSent.isEmpty()) // never both channels while uncertain
        server.enqueue(MockResponse().setResponseCode(409).setBody("""{"code":"CONFLICT","message":"Stale"}"""))
        http.drain()
        assertEquals(OutboxStatus.SENT_HTTP, item(id).status)
        assertEquals(0, smsSent.size)
    }

    @Test
    fun reportKeepsWhereItWasSentFromForTheMap() = runBlocking {
        online = false
        val id = chain.submitNeed("U1", report, need)
        val r = db.reports().byClientId(id)!!
        assertEquals(23.25991 to 77.41263, r.lat to r.lon)
    }
}
