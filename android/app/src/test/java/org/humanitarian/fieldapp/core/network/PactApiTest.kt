package org.humanitarian.fieldapp.core.network

import kotlinx.coroutines.test.runTest
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory

class PactApiTest {
    private val server = MockWebServer()
    private var token = "tok-1"
    private var refreshed = 0
    private lateinit var api: PactApi

    @Before fun setUp() {
        server.start()
        val net = NetworkModule(TokenProvider { force -> if (force) { refreshed++; token = "tok-2" }; token }, debug = false)
        api = Retrofit.Builder().baseUrl(server.url("/")).client(net.authedClient)
            .addConverterFactory(NetworkModule.json.asConverterFactory("application/json".toMediaType()))
            .build().create(PactApi::class.java)
    }

    @After fun tearDown() = server.shutdown()

    @Test
    fun sendsBearerIdTokenAndOmitsNulls() = runTest {
        server.enqueue(MockResponse().setResponseCode(202).setBody("""{"run_id":"run_01J","request_id":"R1","status":"accepted"}"""))
        val res = api.createNeed(
            CreateNeedRequest(uid = "U1", situation = "1", headcount = "2", injury = "0", mobility = "0", urgency = "H",
                resources = listOf(ResourceQuantityItem("W", 10))),
        )
        assertEquals("accepted", res.status)
        val req = server.takeRequest()
        assertEquals("/api/v1/needs", req.path)
        assertEquals("Bearer tok-1", req.getHeader("Authorization"))
        val body = req.body.readUtf8()
        assertFalse("nulls must be omitted (additionalProperties: false): $body", "null" in body || "lat" in body)
    }

    @Test
    fun refreshesOnceOn401ThenRetries() = runTest {
        server.enqueue(MockResponse().setResponseCode(401).setBody("""{"code":"UNAUTHORIZED","message":"expired"}"""))
        server.enqueue(MockResponse().setBody("""{"registered":false,"status":"unregistered"}"""))
        val me = api.gatewayMe()
        assertFalse(me.isRegistered)
        assertEquals(1, refreshed)
        server.takeRequest()
        assertEquals("Bearer tok-2", server.takeRequest().getHeader("Authorization"))
    }

    @Test
    fun activeGatewaysUsesEtagAnd304() = runTest {
        server.enqueue(MockResponse().setHeader("ETag", "\"v1\"").setBody(
            """{"gateways":[{"gateway_id":"GW1","region":"tamil_nadu","phone_e164":"+919876543210","connection_state":"online","battery_pct":80,"uptime_score":0.9,"rank":1}],"generated_at":"2026-12-22T10:00:00Z"}""",
        ))
        server.enqueue(MockResponse().setResponseCode(304).setHeader("ETag", "\"v1\""))

        val first = api.activeGateways()
        assertEquals("GW1", first.body()!!.gateways.single().gatewayId)
        val etag = first.headers()["ETag"]
        val second = api.activeGateways(ifNoneMatch = etag)

        assertEquals(304, second.code())
        assertNull(second.body())
        server.takeRequest()
        assertEquals("\"v1\"", server.takeRequest().getHeader("If-None-Match"))
    }

    @Test
    fun gatewayMeDecodesRegistration() = runTest {
        server.enqueue(MockResponse().setBody(
            """{"gateway_id":"GW1","uid":"U1","region":"bhopal","device_label":"Pixel","gateway_status":"active","connection_state":"offline","battery_pct":null,"inbound_count":0,"outbound_count":0,"created_at":"2026-12-22T10:00:00Z"}""",
        ))
        val me = api.gatewayMe()
        assertTrue(me.isRegistered && me.isActive)
    }

    @Test
    fun errorBodyIsParsed() = runTest {
        server.enqueue(MockResponse().setResponseCode(403).setBody("""{"code":"FORBIDDEN","message":"Active volunteer gateway required"}"""))
        val e = runCatching { api.gatewayMe() }.exceptionOrNull() as HttpException
        assertEquals("FORBIDDEN", e.apiError()?.code)
    }

    @Test
    fun gatewaySocketUrlCarriesTokenAndChannel() {
        val cfg = ServerConfig.normalized("https://api.example.com", "wss://ws.example.com/staging/", "ap-south-1", "c")
        val url = NetworkModule.gatewaySocketRequest(cfg, "a.b.c").url
        assertEquals("ws.example.com", url.host)
        assertEquals("/staging", url.encodedPath)
        assertEquals("a.b.c", url.queryParameter("token"))
        assertEquals("gateway", url.queryParameter("channel"))
    }

    @Test
    fun serverConfigRejectsCleartext() {
        assertThrows(IllegalArgumentException::class.java) { ServerConfig.normalized("http://x", "wss://y", "ap-south-1", "c") }
        assertThrows(IllegalArgumentException::class.java) { ServerConfig.normalized("https://x", "ws://y", "ap-south-1", "c") }
        assertEquals("https://x/", ServerConfig.normalized(" https://x// ", "wss://y", "ap-south-1", "c").apiBaseUrl)
    }
}
