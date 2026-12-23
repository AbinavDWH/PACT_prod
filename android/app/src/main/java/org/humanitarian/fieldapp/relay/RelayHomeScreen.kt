package org.humanitarian.fieldapp.relay

import android.Manifest
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.os.BatteryManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat

private val RELAY_SMS_PERMISSIONS = arrayOf(Manifest.permission.SEND_SMS, Manifest.permission.RECEIVE_SMS)

/** Asked together when Relay Mode is turned on. Notifications are optional; SMS is required. */
private val RELAY_PERMISSIONS: Array<String> =
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) RELAY_SMS_PERMISSIONS + Manifest.permission.POST_NOTIFICATIONS
    else RELAY_SMS_PERMISSIONS

/** ABE-09: role-gated volunteer relay registration and dashboard. */
@Composable
fun RelayHomeScreen(vm: RelayViewModel, onBack: () -> Unit) {
    val state by vm.state.collectAsState()
    val context = LocalContext.current
    fun smsGranted() = RELAY_SMS_PERMISSIONS.all {
        ContextCompat.checkSelfPermission(context, it) == PackageManager.PERMISSION_GRANTED
    }
    val askSms = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        vm.setRelay(true, smsGranted())
    }
    BatteryLevel(vm::onBattery)
    // The foreground service follows Relay Mode (ABE-10). Starting it again while it runs is harmless.
    LaunchedEffect(vm) { vm.relayMode.collect { on -> RelayForegroundService.sync(context, on) } }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Volunteer relay", style = MaterialTheme.typography.headlineSmall)
        state.message?.let { msg ->
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp)) {
                    Text(msg)
                    TextButton(onClick = vm::dismissMessage) { Text("OK") }
                }
            }
        }
        when (val access = state.access) {
            RelayAccess.Checking -> Text("Checking your relay approval…")
            RelayAccess.NotVolunteer -> Text("This account is not a volunteer relay. Ask an admin to add you to the volunteer_gw group.")
            RelayAccess.NotEligible -> Text("The server says this account cannot host a relay. Ask an admin to check your groups.")
            RelayAccess.Unregistered -> RegistrationForm(state.form, vm)
            RelayAccess.Pending -> {
                Text("Registration sent. An admin must approve this phone before it can relay messages.")
                RefreshButton(state.refreshing, "Check again", vm::refresh)
            }
            is RelayAccess.Blocked -> {
                Text(
                    if (access.status == "suspended") "This relay has been suspended by an admin." else "This relay is not active (status: ${access.status}).",
                    color = MaterialTheme.colorScheme.error,
                )
                access.reason?.let { Text("Reason: $it") }
                RefreshButton(state.refreshing, "Check again", vm::refresh)
            }
            is RelayAccess.Unreachable -> {
                Text(access.message, color = MaterialTheme.colorScheme.error)
                if (state.relayOn) {
                    OutlinedButton(onClick = { vm.setRelay(false) }, modifier = Modifier.fillMaxWidth()) { Text("Turn Relay Mode off") }
                }
                RefreshButton(state.refreshing, "Try again", vm::refresh)
            }
            is RelayAccess.Active -> Dashboard(
                state,
                onToggle = { on ->
                    when {
                        !on -> vm.setRelay(false)
                        smsGranted() -> vm.setRelay(true)
                        else -> askSms.launch(RELAY_PERMISSIONS)
                    }
                },
                onRefresh = vm::refresh,
            )
        }
        TextButton(onClick = onBack) { Text("Back") }
    }
}

@Composable
private fun Dashboard(state: RelayUiState, onToggle: (Boolean) -> Unit, onRefresh: () -> Unit) {
    Card(Modifier.fillMaxWidth()) {
        Row(Modifier.padding(16.dp).fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text("Relay Mode", style = MaterialTheme.typography.titleMedium)
                Text(if (state.relayOn) "On: forwarding SMS for people without data" else "Off")
            }
            Switch(checked = state.relayOn, onCheckedChange = onToggle)
        }
    }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            StatRow("Connection", state.connection.label)
            StatRow("Battery", state.batteryPct?.let { "$it%" } ?: "—")
        }
    }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text("Packets", style = MaterialTheme.typography.titleMedium)
            StatRow("Forwarded to server", state.counters.forwarded.toString())
            StatRow("Sent by SMS", state.counters.sent.toString())
            StatRow("Failed", state.counters.failed.toString())
            StatRow("Waiting on this phone", state.counters.waiting.toString())
        }
    }
    Text(
        "This phone only passes messages along. Message contents and phone numbers are never shown here.",
        style = MaterialTheme.typography.bodySmall,
    )
    RefreshButton(state.refreshing, "Refresh", onRefresh)
}

@Composable
private fun StatRow(label: String, value: String) {
    Row(Modifier.fillMaxWidth()) {
        Text(label, Modifier.weight(1f))
        Text(value, style = MaterialTheme.typography.titleSmall)
    }
}

@Composable
private fun RefreshButton(refreshing: Boolean, label: String, onClick: () -> Unit) {
    OutlinedButton(onClick = onClick, enabled = !refreshing, modifier = Modifier.fillMaxWidth()) {
        Text(if (refreshing) "Checking…" else label)
    }
}

@Composable
private fun RegistrationForm(form: RegisterForm, vm: RelayViewModel) {
    Text("Register this phone as a volunteer SMS relay. An admin approves it before it is used.")
    OutlinedTextField(
        value = form.phone,
        onValueChange = { v -> vm.editForm { it.copy(phone = v) } },
        label = { Text("This phone's number") },
        placeholder = { Text("+919876543210") },
        singleLine = true,
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Phone),
        modifier = Modifier.fillMaxWidth(),
    )
    Text("Region", style = MaterialTheme.typography.titleSmall)
    RelayGate.REGIONS.forEach { (key, name) ->
        Row(
            Modifier.fillMaxWidth().selectable(
                selected = form.region == key,
                onClick = { vm.editForm { it.copy(region = key) } },
                role = Role.RadioButton,
            ),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            RadioButton(selected = form.region == key, onClick = null)
            Text(name, Modifier.padding(start = 8.dp))
        }
    }
    OutlinedTextField(
        value = form.deviceLabel,
        onValueChange = { v -> vm.editForm { it.copy(deviceLabel = v.take(80)) } },
        label = { Text("Phone name") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
    )
    OutlinedTextField(
        value = form.carrier,
        onValueChange = { v -> vm.editForm { it.copy(carrier = v.take(40)) } },
        label = { Text("Mobile network (optional)") },
        singleLine = true,
        modifier = Modifier.fillMaxWidth(),
    )
    form.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
    Button(onClick = vm::submitRegistration, enabled = !form.submitting, modifier = Modifier.fillMaxWidth()) {
        Text(if (form.submitting) "Registering…" else "Register as relay")
    }
}

/** Reports the battery level now and on every change while the screen is shown. */
@Composable
private fun BatteryLevel(onLevel: (Int) -> Unit) {
    val context = LocalContext.current
    DisposableEffect(context) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context, intent: Intent) {
                val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
                val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
                if (level >= 0 && scale > 0) onLevel(level * 100 / scale)
            }
        }
        // ACTION_BATTERY_CHANGED is sticky, so registering also delivers the current level.
        ContextCompat.registerReceiver(
            context, receiver, IntentFilter(Intent.ACTION_BATTERY_CHANGED), ContextCompat.RECEIVER_NOT_EXPORTED,
        )
        onDispose { context.unregisterReceiver(receiver) }
    }
}
