package org.humanitarian.fieldapp.core.sync

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.humanitarian.fieldapp.core.db.DbTestBase
import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Before
import org.junit.Test

class MatchSyncTest : DbTestBase() {
    private val server = MockWebServer()
    private lateinit var sync: MatchSync

    @Before fun start() {
        server.start()
        sync = MatchSync(db, { server.pactApi() }, now = { 99L })
    }

    @After fun stop() = runCatching { server.shutdown() }.let { }

    private fun match(id: String, uid: String = "U9", request: String = "R_$id", status: String = "assigned", seq: Int? = null) = """
        {"match_id":"$id","request_id":"$request","uid":"$uid","provider_id":"ORG1","status":"$status",
         ${seq?.let { "\"status_seq\":$it," } ?: ""}
         "allocations":[{"provider_id":"ORG1","resource":"W","quantity":10},{"provider_id":"ORG1","resource":"W","quantity":2},
                        {"provider_id":"ORG2","resource":"M","quantity":5}],
         "eta_min":40,"lat":13.08,"lon":80.27,"geo_masked":true,"created_at":"2026-12-22T10:00:00Z","updated_at":"2026-12-22T10:00:00Z"}
    """.trimIndent()

    @Test
    fun providerMissionsArePagedAndOnlyOwnAllocationsKept() = runBlocking {
        server.enqueue(MockResponse().setBody("""{"items":[${match("M1")}],"next_cursor":"p2"}"""))
        server.enqueue(MockResponse().setBody("""{"items":[${match("M2", status = "in_transit", seq = 4)}],"next_cursor":null}"""))
        assertEquals(MatchSync.Result.Ok(2), sync.sync(orgId = "ORG1", fieldUid = null))
        assertEquals("W:12", db.missions().byId("M1")!!.items)
        assertEquals("in_transit" to 4, db.missions().byId("M2")!!.let { it.status to it.statusSeq })
        server.takeRequest()
        assertEquals("/api/v1/matches?limit=200&cursor=p2", server.takeRequest().path)
    }

    @Test
    fun aNewerLocalStatusIsNotRolledBack() = runBlocking {
        db.missions().upsert(Mission("M1", "ORG1", "W:12", null, null, null, "delivered", 7, "sms", 1))
        server.enqueue(MockResponse().setBody("""{"items":[${match("M1", status = "in_transit", seq = 5)}],"next_cursor":null}"""))
        sync.sync(orgId = "ORG1", fieldUid = null)
        assertEquals("delivered" to 7, db.missions().byId("M1")!!.let { it.status to it.statusSeq })
    }

    @Test
    fun fieldReportsPickUpTheirMatch() = runBlocking {
        db.reports().upsert(SubmittedReport("c1", "U1", 3, "1", "C", "2", "W", channel = "http", requestId = "REQ1", createdAt = 1, updatedAt = 1))
        server.enqueue(MockResponse().setBody("""{"items":[${match("M7", uid = "U1", request = "REQ1")}],"next_cursor":null}"""))
        sync.sync(orgId = null, fieldUid = "U1")
        val r = db.reports().byClientId("c1")!!
        assertEquals(Triple("M7", 40, "OK"), Triple(r.matchId, r.etaMin, r.serverState))
    }

    @Test
    fun errorsAreReported() = runBlocking {
        server.enqueue(MockResponse().setResponseCode(401))
        assertEquals(MatchSync.Result.AuthRequired, sync.sync("ORG1", null))
        server.enqueue(MockResponse().setResponseCode(503).setBody("""{"code":"UNAVAILABLE","message":"x"}"""))
        assertEquals(MatchSync.Result.Failed("HTTP 503 UNAVAILABLE"), sync.sync("ORG1", null))
    }
}
