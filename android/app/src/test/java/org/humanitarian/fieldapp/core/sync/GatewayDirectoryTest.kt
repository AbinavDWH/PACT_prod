package org.humanitarian.fieldapp.core.sync

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.humanitarian.fieldapp.core.db.DbTestBase
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class GatewayDirectoryTest : DbTestBase() {
    private val server = MockWebServer()
    private lateinit var dir: GatewayDirectory

    @Before fun start() { server.start(); dir = GatewayDirectory(db, { server.pactApi() }) { 42L } }
    @After fun stop() = server.shutdown()

    private fun body(vararg phones: String) = """{"gateways":[""" + phones.mapIndexed { i, p ->
        """{"gateway_id":"GW${i + 1}","region":"tamil_nadu","phone_e164":"$p","connection_state":"online","battery_pct":70,"uptime_score":0.8,"rank":${i + 1}}"""
    }.joinToString(",") + """],"generated_at":"2026-12-22T10:00:00Z"}"""

    @Test
    fun firstSyncStoresRowsAndEtagWithoutSendingOne() = runBlocking {
        server.enqueue(MockResponse().setHeader("ETag", "\"v1\"").setBody(body("+919000000001", "+919000000002")))
        assertEquals(GatewayDirectory.Result.Updated(2), dir.sync())
        assertNull(server.takeRequest().getHeader("If-None-Match"))
        assertEquals(listOf("GW1", "GW2"), db.gateways().all().map { it.gatewayId })
        assertEquals("\"v1\"", db.syncMeta().get(GatewayDirectory.KEY_ETAG))
        assertEquals(42L, dir.lastSyncAt())
    }

    @Test
    fun notModifiedKeepsRows() = runBlocking {
        server.enqueue(MockResponse().setHeader("ETag", "\"v1\"").setBody(body("+919000000001")))
        server.enqueue(MockResponse().setResponseCode(304))
        dir.sync()
        assertEquals(GatewayDirectory.Result.NotModified, dir.sync())
        server.takeRequest()
        assertEquals("\"v1\"", server.takeRequest().getHeader("If-None-Match"))
        assertEquals(1, db.gateways().all().size)
    }

    @Test
    fun ownNumberIsNeverCached() = runBlocking {
        server.enqueue(MockResponse().setBody(body("+919000000001", "+919000000002")))
        dir.sync(ownPhoneE164 = "+91 90000 00001")
        assertEquals(listOf("+919000000002"), db.gateways().all().map { it.phoneE164 })
    }

    @Test
    fun failureKeepsOldCache() = runBlocking {
        server.enqueue(MockResponse().setBody(body("+919000000001")))
        server.enqueue(MockResponse().setResponseCode(503))
        server.enqueue(MockResponse().setResponseCode(403))
        dir.sync()
        val r = dir.sync()
        assertTrue(r is GatewayDirectory.Result.Failed && r.retry)
        val forbidden = dir.sync()
        assertTrue(forbidden is GatewayDirectory.Result.Failed && !forbidden.retry)
        assertEquals(1, db.gateways().all().size)
    }
}
