package org.humanitarian.fieldapp

import android.app.Application
import android.content.Context
import org.humanitarian.fieldapp.core.AppContainer
import org.humanitarian.fieldapp.core.ContainerOwner
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import org.humanitarian.fieldapp.field.send.FieldModule
import org.humanitarian.fieldapp.relay.RelaySmsReceiver

class PactApplication : Application(), ContainerOwner {
    override lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
        // Network-constrained: nothing runs (or costs anything) until there is connectivity.
        container.scheduler.schedulePeriodicGatewaySync()
        container.scheduler.kickOutbox()
        FieldModule.scheduleOverdueSweep(this)
        // ABE-11: the relay SMS receiver is enabled only while Relay Mode is ON. This follows every
        // change (dashboard switch, suspension, sign-out) and resets it on each app start.
        appScope.launch {
            container.relayMode.enabled.collect { on -> RelaySmsReceiver.setEnabled(this@PactApplication, on) }
        }
    }

    private val appScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
}

val Context.appContainer: AppContainer get() = (applicationContext as PactApplication).container
