package org.humanitarian.fieldapp.relay

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.Network
import android.os.BatteryManager
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import org.humanitarian.fieldapp.R
import org.humanitarian.fieldapp.core.ContainerOwner
import org.humanitarian.fieldapp.core.auth.AuthState
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.sms.AndroidSmsTransport
import org.humanitarian.fieldapp.core.sync.RelayForwarder

/**
 * ABE-10: keeps this volunteer phone connected to WSS /ws/gateway while Relay Mode is ON,
 * texts the C|/A| frames the server pushes and reports outbox_ack. Runs as a
 * remoteMessaging foreground service (no daily time limit, unlike dataSync on Android 15+).
 * The engine is [RelayLink]; this class only wires it to Android.
 */
class RelayForegroundService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    private var job: Job? = null
    private var link: RelayLink? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // Always enter the foreground first: startForegroundService() requires it even if we stop at once.
        goForeground(RelayStatus.connection.value)
        val container = (application as ContainerOwner).container
        if (!container.relayMode.enabled.value || container.auth.state.value !is AuthState.SignedIn) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (job?.isActive != true) job = scope.launch { runRelay() }
        return START_STICKY
    }

    private suspend fun runRelay() {
        val container = (application as ContainerOwner).container
        val relayLink = RelayLink(
            opener = OkHttpGatewaySocketOpener(container.network.socketClient) { token ->
                NetworkModule.gatewaySocketRequest(container.serverConfig.get(), token)
            },
            idToken = { force -> container.auth.validIdToken(force) },
            sms = AndroidSmsTransport(this, RelayLink.SMS_SENT_TIMEOUT_MS),
            restAck = { id, body -> container.api().outboxAck(id, body) },
            battery = ::batteryPct,
            status = { c ->
                RelayStatus.publish(c)
                runCatching { getSystemService(NotificationManager::class.java)?.notify(NOTIFICATION_ID, notification(c)) }
            },
            nowMs = SystemClock::elapsedRealtime,
        )
        link = relayLink
        // C| frames from /sms/inbound HTTP replies (ABE-11) go through the same de-duplicated sender.
        container.relayAckSink = { ack -> relayLink.sendLocalAck(ack.recipientPhone, ack.frame) }
        watchNetwork(relayLink)

        // Relay Mode switched off, or the user signed out: stop.
        scope.launch { container.relayMode.enabled.first { !it }; stopSelf() }
        scope.launch { container.auth.state.first { it !is AuthState.SignedIn }; stopSelf() }

        relayLink.run()
        // Returned: the server refused this gateway (suspended / no longer active).
        container.relayMode.setEnabled(false)
        container.db.syncMeta().remove(RelayForwarder.KEY_GATEWAY_ID)
        stopSelf()
    }

    private fun watchNetwork(relayLink: RelayLink) {
        val cm = getSystemService(ConnectivityManager::class.java) ?: return
        val callback = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) = relayLink.wake()
        }
        runCatching { cm.registerDefaultNetworkCallback(callback) }.onSuccess { networkCallback = callback }
    }

    private fun batteryPct(): Int? =
        getSystemService(BatteryManager::class.java)
            ?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
            ?.takeIf { it in 0..100 }

    private fun goForeground(connection: RelayConnection) {
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING
        } else 0
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification(connection), type)
    }

    private fun notification(connection: RelayConnection): Notification {
        val nm = getSystemService(NotificationManager::class.java)
        if (nm?.getNotificationChannel(CHANNEL_ID) == null) {
            nm?.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "Volunteer relay", NotificationManager.IMPORTANCE_LOW).apply {
                    description = "Shown while this phone relays SMS for people without data"
                },
            )
        }
        val open = packageManager.getLaunchIntentForPackage(packageName)?.let {
            PendingIntent.getActivity(this, 0, it, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        }
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_stat_relay)
            .setContentTitle("Relay Mode is on")
            .setContentText(connection.label)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setSilent(true)
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .setContentIntent(open)
            .build()
    }

    override fun onDestroy() {
        scope.cancel()
        networkCallback?.let { cb -> runCatching { getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(cb) } }
        (application as ContainerOwner).container.relayAckSink = null
        link = null
        RelayStatus.publish(RelayConnection.STOPPED)
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL_ID = "relay"
        private const val NOTIFICATION_ID = 4210

        /** Start or stop the service to match Relay Mode. Call from the foreground (UI) only. */
        fun sync(context: Context, relayOn: Boolean) {
            val intent = Intent(context, RelayForegroundService::class.java)
            if (relayOn) ContextCompat.startForegroundService(context, intent) else context.stopService(intent)
        }
    }
}
