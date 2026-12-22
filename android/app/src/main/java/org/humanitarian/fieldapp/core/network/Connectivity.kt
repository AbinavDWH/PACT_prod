package org.humanitarian.fieldapp.core.network

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities

/** True when the active network has internet that Android has validated (not just a captive Wi-Fi). */
fun Context.hasValidatedInternet(): Boolean {
    val cm = getSystemService(ConnectivityManager::class.java) ?: return false
    val caps = cm.getNetworkCapabilities(cm.activeNetwork) ?: return false
    return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
        caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
}
