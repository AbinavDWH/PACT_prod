package org.humanitarian.fieldapp

import android.app.Application
import android.content.Context
import org.humanitarian.fieldapp.core.AppContainer
import org.humanitarian.fieldapp.core.ContainerOwner
import org.humanitarian.fieldapp.field.send.FieldModule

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
    }
}

val Context.appContainer: AppContainer get() = (applicationContext as PactApplication).container
