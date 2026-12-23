package org.humanitarian.fieldapp.relay

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** State of the WSS /ws/gateway link, as shown on the relay dashboard. */
enum class RelayConnection(val label: String) {
    /** No relay service is running. */
    STOPPED("Not connected"),
    CONNECTING("Connecting…"),
    ONLINE("Online"),

    /** The service is running but has no data connection; it keeps retrying. */
    WAITING_FOR_NETWORK("Waiting for mobile data"),
}

/**
 * In-process status of the relay. RelayForegroundService (ABE-10) publishes here;
 * the dashboard only reads it.
 */
object RelayStatus {
    private val state = MutableStateFlow(RelayConnection.STOPPED)
    val connection: StateFlow<RelayConnection> = state.asStateFlow()

    fun publish(connection: RelayConnection) { state.value = connection }
}
