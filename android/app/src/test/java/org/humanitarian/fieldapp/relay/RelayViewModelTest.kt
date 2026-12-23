package org.humanitarian.fieldapp.relay

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import okhttp3.ResponseBody.Companion.toResponseBody
import org.humanitarian.fieldapp.core.InMemoryRelayModeStore
import org.humanitarian.fieldapp.core.network.GatewayMe
import org.humanitarian.fieldapp.core.network.RegisterGatewayRequest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import retrofit2.HttpException
import retrofit2.Response
import java.io.IOException

@OptIn(ExperimentalCoroutinesApi::class)
class RelayViewModelTest {
    private val active = GatewayMe(
        registered = true, gatewayId = "GW_1", phoneE164 = "+919876543210", gatewayStatus = "active",
        inboundCount = 7, outboundCount = 3, failedCount = 1,
    )
    private val unregistered = GatewayMe(registered = false, status = "unregistered")

    private var me: () -> GatewayMe = { active }
    private var registerReply: (RegisterGatewayRequest) -> GatewayMe = { GatewayMe(gatewayId = "GW_NEW", gatewayStatus = "pending") }
    private val registered = mutableListOf<RegisterGatewayRequest>()
    private val mode = InMemoryRelayModeStore()
    private val connection = MutableStateFlow(RelayConnection.STOPPED)
    private val queued = MutableStateFlow(0)
    private var gatewayId: String? = "unset"
    private var ownPhone: String? = null

    private fun vm(role: Boolean = true) = RelayViewModel(
        hasVolunteerRole = role,
        fetchMe = { me() },
        register = { registered += it; registerReply(it) },
        mode = mode,
        connection = connection,
        queuedInbound = queued,
        rememberGatewayId = { gatewayId = it },
        rememberOwnPhone = { ownPhone = it },
        defaults = RegisterForm(deviceLabel = "Pixel 8"),
    )

    private fun http(code: Int, body: String = "{}") =
        HttpException(Response.error<Any>(code, body.toResponseBody()))

    @Before fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @After fun tearDown() = Dispatchers.resetMain()

    @Test
    fun activeGatewayShowsCountersAndRemembersIds() {
        queued.value = 4
        val s = vm().state.value
        assertTrue(s.access is RelayAccess.Active)
        assertEquals(RelayCounters(forwarded = 7, sent = 3, failed = 1, waiting = 4), s.counters)
        assertEquals("GW_1", gatewayId)
        assertEquals("+919876543210", ownPhone)
    }

    @Test
    fun relayModeTurnsOnOnlyWhenActiveAndPermitted() {
        val v = vm()
        v.setRelay(true, smsGranted = false)
        assertFalse(mode.enabled.value)
        assertNotNull(v.state.value.message)
        v.setRelay(true)
        assertTrue(mode.enabled.value)
        assertTrue(v.state.value.relayOn)
        v.setRelay(false)
        assertFalse(mode.enabled.value)
    }

    @Test
    fun pendingVolunteerCannotTurnRelayOn() {
        me = { active.copy(gatewayStatus = "pending") }
        val v = vm()
        assertEquals(RelayAccess.Pending, v.state.value.access)
        v.setRelay(true)
        assertFalse(mode.enabled.value)
        assertNull(gatewayId)
    }

    @Test
    fun suspensionForcesRelayModeOff() {
        mode.setEnabled(true)
        me = { active.copy(gatewayStatus = "suspended", reason = "abuse") }
        val v = vm()
        assertEquals(RelayAccess.Blocked("suspended", "abuse"), v.state.value.access)
        assertFalse(mode.enabled.value)
        assertNull(gatewayId)
        assertNotNull(v.state.value.message)
    }

    @Test
    fun lostRoleForcesRelayModeOffWithoutAskingServer() {
        mode.setEnabled(true)
        var asked = false
        me = { asked = true; active }
        val v = vm(role = false)
        assertEquals(RelayAccess.NotVolunteer, v.state.value.access)
        assertFalse(asked)
        assertFalse(mode.enabled.value)
    }

    @Test
    fun unreachableServerKeepsCurrentModeButBlocksTurningOn() {
        mode.setEnabled(true)
        me = { throw IOException("offline") }
        val v = vm()
        assertTrue(v.state.value.access is RelayAccess.Unreachable)
        assertTrue(mode.enabled.value) // the running relay is not killed by a dropped connection
        v.setRelay(false)
        v.setRelay(true)
        assertFalse(mode.enabled.value)
    }

    @Test
    fun connectionStateIsStoppedWhileRelayIsOff() {
        connection.value = RelayConnection.ONLINE
        val v = vm()
        assertEquals(RelayConnection.STOPPED, v.state.value.connection)
        v.setRelay(true)
        assertEquals(RelayConnection.ONLINE, v.state.value.connection)
    }

    @Test
    fun registrationValidatesThenSubmitsAndShowsPending() {
        me = { unregistered }
        val v = vm()
        assertEquals(RelayAccess.Unregistered, v.state.value.access)

        v.submitRegistration()
        assertNotNull(v.state.value.form.error) // no phone yet
        assertTrue(registered.isEmpty())

        v.onBattery(64)
        v.editForm { it.copy(phone = "98765 43210", region = "bhopal", carrier = " Jio ") }
        v.submitRegistration()
        assertEquals(
            RegisterGatewayRequest("bhopal", "+919876543210", "Pixel 8", "Jio", 64),
            registered.single(),
        )
        assertEquals(RelayAccess.Pending, v.state.value.access)
        assertFalse(v.state.value.form.submitting)
        assertEquals("+919876543210", ownPhone)
    }

    @Test
    fun registrationNeedsARegion() {
        me = { unregistered }
        val v = vm()
        v.editForm { it.copy(phone = "+919876543210") }
        v.submitRegistration()
        assertEquals("Choose your region", v.state.value.form.error)
        assertTrue(registered.isEmpty())
    }

    @Test
    fun alreadyRegisteredConflictReloadsTheRealStatus() {
        me = { unregistered }
        val v = vm()
        registerReply = { throw http(409) }
        me = { active.copy(gatewayStatus = "pending") }
        v.editForm { it.copy(phone = "+919876543210", region = "tamil_nadu") }
        v.submitRegistration()
        assertEquals(RelayAccess.Pending, v.state.value.access)
        assertNull(v.state.value.form.error)
    }

    @Test
    fun badRequestShowsServerMessage() {
        me = { unregistered }
        val v = vm()
        registerReply = { throw http(400, """{"code":"BAD_REQUEST","message":"Field 'region' must be one of x"}""") }
        v.editForm { it.copy(phone = "+919876543210", region = "tamil_nadu") }
        v.submitRegistration()
        assertEquals("Field 'region' must be one of x", v.state.value.form.error)
        assertEquals(RelayAccess.Unregistered, v.state.value.access)
    }
}
