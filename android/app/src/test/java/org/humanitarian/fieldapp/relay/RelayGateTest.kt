package org.humanitarian.fieldapp.relay

import kotlinx.coroutines.test.runTest
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.humanitarian.fieldapp.core.network.GatewayMe
import org.humanitarian.fieldapp.core.sync.pactApi
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class RelayGateTest {
    private val server = MockWebServer()

    @Before fun setUp() = server.start()
    @After fun tearDown() = runCatching { server.shutdown() }.let { }

    private suspend fun checkWith(response: MockResponse, role: Boolean = true): RelayAccess {
        server.enqueue(response)
        val api = server.pactApi()
        return RelayGate.check(role) { api.gatewayMe() }
    }

    private fun json(code: Int, body: String) = MockResponse().setResponseCode(code).setBody(body)

    @Test
    fun withoutVolunteerGroupTheServerIsNotAsked() = runTest {
        var called = false
        val access = RelayGate.check(hasVolunteerRole = false) { called = true; GatewayMe() }
        assertEquals(RelayAccess.NotVolunteer, access)
        assertTrue(!called)
    }

    @Test
    fun unregisteredReplyShowsTheForm() = runTest {
        assertEquals(RelayAccess.Unregistered, checkWith(json(200, """{"registered":false,"status":"unregistered"}""")))
    }

    @Test
    fun activeGatewayOpensTheDashboard() = runTest {
        val access = checkWith(json(200, ACTIVE))
        assertTrue(access is RelayAccess.Active)
        val gw = (access as RelayAccess.Active).gateway
        assertEquals("GW_1", gw.gatewayId)
        assertEquals(7, gw.inboundCount)
        assertEquals(2, gw.failedCount)
    }

    @Test
    fun pendingAndSuspendedAreNotActive() = runTest {
        assertEquals(RelayAccess.Pending, checkWith(json(200, ACTIVE.replace("\"active\"", "\"pending\""))))
        val blocked = checkWith(json(200, ACTIVE.replace("\"active\"", "\"suspended\"").replace("\"reason\":null", "\"reason\":\"spam\"")))
        assertEquals(RelayAccess.Blocked("suspended", "spam"), blocked)
    }

    @Test
    fun forbiddenMeansNotEligible() = runTest {
        assertEquals(RelayAccess.NotEligible, checkWith(json(403, """{"code":"FORBIDDEN","message":"no"}""")))
    }

    @Test
    fun serverErrorsAndNoNetworkAreUnreachableNeverApproval() = runTest {
        assertTrue(checkWith(json(503, "{}")) is RelayAccess.Unreachable)
        assertTrue(checkWith(json(401, "{}")) is RelayAccess.Unreachable)
        val api = server.pactApi()
        server.shutdown()
        assertTrue(RelayGate.check(true) { api.gatewayMe() } is RelayAccess.Unreachable)
    }

    @Test
    fun relayPhoneIsNormalizedToE164() {
        assertEquals("+919876543210", RelayGate.normalizeRelayPhone("98765 43210"))
        assertEquals("+919876543210", RelayGate.normalizeRelayPhone("098765-43210"))
        assertEquals("+919876543210", RelayGate.normalizeRelayPhone("+91 98765 43210"))
        assertEquals("+14155550123", RelayGate.normalizeRelayPhone("+1 415 555 0123"))
        assertThrows(IllegalArgumentException::class.java) { RelayGate.normalizeRelayPhone("") }
        assertThrows(IllegalArgumentException::class.java) { RelayGate.normalizeRelayPhone("12345") }
    }

    companion object {
        /** Shape of services/gateway/handlers/gateway_me.py for a registered gateway. */
        val ACTIVE = """
            {"registered":true,"gateway_id":"GW_1","uid":"u1","region":"tamil_nadu","phone_e164":"+919876543210",
             "device_label":"Pixel","gateway_status":"active","status":"active","connection_state":"offline",
             "online":false,"battery_pct":80,"inbound_count":7,"outbound_count":3,"failed_count":2,
             "last_ping_at":null,"last_seen":null,"stats":{"inbound_count":7,"outbound_count":3,"failed_count":2},
             "reason":null,"created_at":"2026-12-01T00:00:00Z","updated_at":"2026-12-01T00:00:00Z"}
        """.trimIndent()
    }
}
