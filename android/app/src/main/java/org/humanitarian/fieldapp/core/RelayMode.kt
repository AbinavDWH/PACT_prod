package org.humanitarian.fieldapp.core

import android.content.Context
import androidx.core.content.edit
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * Volunteer "Relay Mode" ON/OFF switch. Set from the relay dashboard (ABE-09); the relay
 * foreground service (ABE-10) and SMS receiver (ABE-11) follow it. Lives in core/ so
 * sign-out can turn it off without core/ importing relay/.
 */
interface RelayModeStore {
    val enabled: StateFlow<Boolean>
    fun setEnabled(on: Boolean)
}

class PrefsRelayModeStore(context: Context) : RelayModeStore {
    private val prefs = context.applicationContext.getSharedPreferences("pact_relay", Context.MODE_PRIVATE)
    private val state = MutableStateFlow(prefs.getBoolean(KEY_ENABLED, false))
    override val enabled: StateFlow<Boolean> = state.asStateFlow()

    override fun setEnabled(on: Boolean) {
        prefs.edit { putBoolean(KEY_ENABLED, on) }
        state.value = on
    }

    private companion object {
        const val KEY_ENABLED = "relay_mode_enabled"
    }
}

/** For tests and previews. */
class InMemoryRelayModeStore(initial: Boolean = false) : RelayModeStore {
    private val state = MutableStateFlow(initial)
    override val enabled: StateFlow<Boolean> = state.asStateFlow()
    override fun setEnabled(on: Boolean) { state.value = on }
}
