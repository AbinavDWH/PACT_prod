package org.humanitarian.fieldapp.relay

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.humanitarian.fieldapp.core.RelayModeStore
import org.humanitarian.fieldapp.core.network.GatewayMe
import org.humanitarian.fieldapp.core.network.RegisterGatewayRequest
import org.humanitarian.fieldapp.core.network.apiError
import retrofit2.HttpException
import java.io.IOException

data class RegisterForm(
    val phone: String = "",
    val region: String = "",
    val deviceLabel: String = "",
    val carrier: String = "",
    val submitting: Boolean = false,
    val error: String? = null,
)

/** Packet counters shown on the dashboard. Server totals plus what is still queued on this phone. */
data class RelayCounters(val forwarded: Int = 0, val sent: Int = 0, val failed: Int = 0, val waiting: Int = 0)

data class RelayUiState(
    val access: RelayAccess = RelayAccess.Checking,
    val form: RegisterForm = RegisterForm(),
    val relayOn: Boolean = false,
    val connection: RelayConnection = RelayConnection.STOPPED,
    val batteryPct: Int? = null,
    val counters: RelayCounters = RelayCounters(),
    val refreshing: Boolean = false,
    val message: String? = null,
)

/**
 * ABE-09 volunteer relay screen. A blind forwarder: it never shows victim numbers or frame
 * contents, only the switch, link state, battery and counters.
 */
class RelayViewModel(
    private val hasVolunteerRole: Boolean,
    private val fetchMe: suspend () -> GatewayMe,
    private val register: suspend (RegisterGatewayRequest) -> GatewayMe,
    private val mode: RelayModeStore,
    connection: Flow<RelayConnection>,
    queuedInbound: Flow<Int>,
    /** Stores (or clears, with null) the active gateway id that RelayForwarder sends with each frame. */
    private val rememberGatewayId: suspend (String?) -> Unit,
    /** Called with this phone's registered number so the field client never picks it as its own relay. */
    private val rememberOwnPhone: (String) -> Unit,
    defaults: RegisterForm,
) : ViewModel() {
    private val ui = MutableStateFlow(RelayUiState(form = defaults))

    val state: StateFlow<RelayUiState> =
        combine(ui, mode.enabled, connection, queuedInbound) { u, on, conn, queued ->
            u.copy(
                relayOn = on,
                connection = if (on) conn else RelayConnection.STOPPED,
                counters = u.counters.copy(waiting = queued),
            )
        }.stateIn(viewModelScope, SharingStarted.Eagerly, RelayUiState(form = defaults))

    /** Relay Mode as stored; the screen starts or stops the foreground service from it. */
    val relayMode: StateFlow<Boolean> get() = mode.enabled

    init { refresh() }

    /** Re-check the gate with the server and refresh counters. */
    fun refresh() {
        if (ui.value.refreshing) return
        ui.update { it.copy(refreshing = true) }
        viewModelScope.launch {
            val access = RelayGate.check(hasVolunteerRole) { fetchMe() }
            apply(access)
            ui.update { it.copy(refreshing = false) }
        }
    }

    private suspend fun apply(access: RelayAccess) {
        when (access) {
            is RelayAccess.Active -> {
                rememberGatewayId(access.gateway.gatewayId)
                access.gateway.phoneE164?.let(rememberOwnPhone)
            }
            is RelayAccess.Pending -> rememberGatewayId(null)
            // Gate closed by the server: relaying must stop now.
            RelayAccess.NotVolunteer, RelayAccess.NotEligible, RelayAccess.Unregistered, is RelayAccess.Blocked -> {
                rememberGatewayId(null)
                if (mode.enabled.value) {
                    mode.setEnabled(false)
                    ui.update { it.copy(message = "Relay Mode was turned off: this phone is no longer an approved relay.") }
                }
            }
            // Unknown: keep whatever is running; the service re-checks on its own.
            RelayAccess.Checking, is RelayAccess.Unreachable -> Unit
        }
        ui.update { u ->
            u.copy(
                access = access,
                counters = if (access is RelayAccess.Active) {
                    u.counters.copy(
                        forwarded = access.gateway.inboundCount ?: 0,
                        sent = access.gateway.outboundCount ?: 0,
                        failed = access.gateway.failedCount ?: 0,
                    )
                } else u.counters,
            )
        }
    }

    /**
     * Turn Relay Mode on or off. Off always works. On needs a gate check done during this visit
     * (status active) and the SMS permissions, which the screen asks for first ([smsGranted]).
     */
    fun setRelay(on: Boolean, smsGranted: Boolean = true) {
        if (!on) {
            mode.setEnabled(false)
            return
        }
        when {
            ui.value.access !is RelayAccess.Active ->
                ui.update { it.copy(message = "Only an approved, active relay can turn Relay Mode on.") }
            !smsGranted ->
                ui.update { it.copy(message = "A relay needs permission to send and receive SMS.") }
            else -> mode.setEnabled(true)
        }
    }

    fun onBattery(pct: Int) = ui.update { it.copy(batteryPct = pct.coerceIn(0, 100)) }

    fun dismissMessage() = ui.update { it.copy(message = null) }

    fun editForm(change: (RegisterForm) -> RegisterForm) = ui.update { it.copy(form = change(it.form).copy(error = null)) }

    fun submitRegistration() {
        val form = ui.value.form
        if (form.submitting || ui.value.access != RelayAccess.Unregistered) return
        val request = try {
            val phone = RelayGate.normalizeRelayPhone(form.phone)
            require(RelayGate.REGIONS.any { it.first == form.region }) { "Choose your region" }
            val label = form.deviceLabel.trim()
            require(label.isNotEmpty()) { "Give this phone a name" }
            require(label.length <= 80) { "Phone name is too long (80 characters max)" }
            val carrier = form.carrier.trim().takeIf { it.isNotEmpty() }
            require((carrier?.length ?: 0) <= 40) { "Carrier name is too long (40 characters max)" }
            RegisterGatewayRequest(form.region, phone, label, carrier, ui.value.batteryPct)
        } catch (e: IllegalArgumentException) {
            ui.update { it.copy(form = it.form.copy(error = e.message)) }
            return
        }
        ui.update { it.copy(form = it.form.copy(submitting = true, error = null)) }
        viewModelScope.launch {
            val error: String? = try {
                val me = register(request)
                rememberOwnPhone(request.phoneE164)
                apply(RelayGate.fromMe(me.copy(registered = true)))
                null
            } catch (e: CancellationException) {
                throw e
            } catch (e: HttpException) {
                when (e.code()) {
                    // Already registered (e.g. from another phone or a lost reply): show the real status.
                    409 -> { refresh(); null }
                    403 -> { refresh(); e.apiError()?.message ?: "This account cannot register a relay." }
                    400 -> e.apiError()?.message ?: "The server rejected these details."
                    else -> "Registration failed (HTTP ${e.code()}). Try again shortly."
                }
            } catch (e: IOException) {
                "No internet connection. Registration needs mobile data."
            } catch (e: Exception) {
                "Registration failed: unexpected reply from the server."
            }
            ui.update { it.copy(form = it.form.copy(submitting = false, error = error)) }
        }
    }
}
