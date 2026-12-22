package org.humanitarian.fieldapp.field.sos

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.location.Location
import android.location.LocationManager
import android.os.SystemClock
import androidx.core.content.ContextCompat
import androidx.core.location.LocationManagerCompat
import androidx.core.os.CancellationSignal
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlin.coroutines.resume

/** One-shot position for the SOS form. Never tracks in the background. */
fun interface LocationSource {
    /** A fresh fix, or null if location is off, not allowed, or nothing arrived in time. */
    suspend fun currentFix(): SosLocation.Gps?
}

/**
 * Plain LocationManager (no Play Services, so it works on de-Googled phones). Only called
 * from the SOS screen after the user tapped "Use my location" and granted permission.
 */
class AndroidLocationSource(context: Context, private val timeoutMs: Long = 30_000) : LocationSource {
    private val app = context.applicationContext
    private val lm = app.getSystemService(LocationManager::class.java)

    private fun granted(permission: String) = ContextCompat.checkSelfPermission(app, permission) == PackageManager.PERMISSION_GRANTED

    @SuppressLint("MissingPermission") // checked just above each call
    override suspend fun currentFix(): SosLocation.Gps? {
        val fine = granted(Manifest.permission.ACCESS_FINE_LOCATION)
        if (lm == null || (!fine && !granted(Manifest.permission.ACCESS_COARSE_LOCATION))) return null
        if (!LocationManagerCompat.isLocationEnabled(lm)) return null
        val providers = buildList {
            if (fine && lm.isProviderEnabled(LocationManager.GPS_PROVIDER)) add(LocationManager.GPS_PROVIDER)
            if (lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) add(LocationManager.NETWORK_PROVIDER)
        }
        // GPS first (most of the budget: a cold start is slow), then the network provider.
        var fix: Location? = null
        for ((i, p) in providers.withIndex()) {
            val budget = when {
                providers.size == 1 -> timeoutMs
                i == 0 -> timeoutMs * 2 / 3
                else -> timeoutMs / 3
            }
            fix = withTimeoutOrNull(budget) { request(p) }
            if (fix != null) break
        }
        fix = fix ?: providers.mapNotNull { runCatching { lm.getLastKnownLocation(it) }.getOrNull() }
            .filter { ageMs(it) <= MAX_STALE_MS }
            .minByOrNull { if (it.hasAccuracy()) it.accuracy else Float.MAX_VALUE }
        return fix?.let { SosLocation.Gps(it.latitude, it.longitude, if (it.hasAccuracy()) it.accuracy.toDouble() else null) }
    }

    @SuppressLint("MissingPermission")
    private suspend fun request(provider: String): Location? = suspendCancellableCoroutine { cont ->
        val cancel = CancellationSignal()
        cont.invokeOnCancellation { cancel.cancel() }
        LocationManagerCompat.getCurrentLocation(lm!!, provider, cancel, ContextCompat.getMainExecutor(app)) { loc ->
            if (cont.isActive) cont.resume(loc)
        }
    }

    private fun ageMs(l: Location) = (SystemClock.elapsedRealtimeNanos() - l.elapsedRealtimeNanos) / 1_000_000

    private companion object { const val MAX_STALE_MS = 5 * 60_000L }
}
