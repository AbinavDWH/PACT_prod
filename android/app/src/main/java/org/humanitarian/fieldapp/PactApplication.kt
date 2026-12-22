package org.humanitarian.fieldapp

import android.app.Application
import android.content.Context
import org.humanitarian.fieldapp.core.AppContainer

class PactApplication : Application() {
    lateinit var container: AppContainer
        private set

    override fun onCreate() {
        super.onCreate()
        container = AppContainer(this)
    }
}

val Context.appContainer: AppContainer get() = (applicationContext as PactApplication).container
