package org.humanitarian.fieldapp.field

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.viewmodel.compose.viewModel

/** Field client entry point: SOS button, volunteer relay status and SMS fallback. */
@Composable
fun FieldHomeScreen(
    onNewSos: () -> Unit,
    onReports: () -> Unit,
    /** Null unless the user is a provider with an org (A| allocations are addressed to it). */
    onMissions: (() -> Unit)?,
    onMap: () -> Unit,
    justSent: Boolean = false,
    vm: FieldHomeViewModel = viewModel(),
) {
    val state by vm.state.collectAsState()
    val context = LocalContext.current
    fun granted(p: String) = ContextCompat.checkSelfPermission(context, p) == PackageManager.PERMISSION_GRANTED
    // SEND_SMS for the SOS fallback, RECEIVE_SMS for the volunteer's C|/A| replies (ABE-07).
    var smsGranted by remember { mutableStateOf(SMS_PERMISSIONS.all(::granted)) }
    val askSms = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { smsGranted = SMS_PERMISSIONS.all(::granted) }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Field reporting", style = MaterialTheme.typography.headlineSmall)
        Button(
            onClick = onNewSos,
            colors = ButtonDefaults.buttonColors(containerColor = MaterialTheme.colorScheme.error),
            modifier = Modifier.fillMaxWidth().height(64.dp),
        ) { Text("Send SOS", style = MaterialTheme.typography.titleLarge) }
        if (justSent) {
            Text("SOS saved on this phone and being sent. Keep the app installed until it is confirmed.",
                color = MaterialTheme.colorScheme.primary)
        }
        OutlinedButton(onClick = onReports, modifier = Modifier.fillMaxWidth()) { Text("My reports") }
        onMissions?.let { OutlinedButton(onClick = it, modifier = Modifier.fillMaxWidth()) { Text("Assigned missions") } }
        OutlinedButton(onClick = onMap, modifier = Modifier.fillMaxWidth()) { Text("Offline map") }
        if (state.pending > 0) Text("${state.pending} report(s) waiting to be delivered", color = MaterialTheme.colorScheme.primary)

        Card(Modifier.fillMaxWidth()) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                Text("Offline SMS relays", style = MaterialTheme.typography.titleMedium)
                if (state.volunteers.isEmpty()) {
                    Text("No volunteer numbers saved yet. Connect to the internet once so the app can download them.")
                } else {
                    state.volunteers.forEach { v ->
                        Text("#${v.rank} · ${v.region.replace('_', ' ')} · ${v.connectionState}" + (v.batteryPct?.let { " · $it%" } ?: ""))
                    }
                }
                OutlinedButton(onClick = vm::syncVolunteersNow) { Text("Refresh volunteers") }
            }
        }

        if (!smsGranted) {
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Allow SMS fallback", style = MaterialTheme.typography.titleMedium)
                    Text("Without internet, your SOS is sent as a short coded SMS to a volunteer, who forwards it. " +
                        "The app only sends SMS for your own reports, and only reads replies that come from a volunteer.")
                    OutlinedButton(onClick = { askSms.launch(SMS_PERMISSIONS) }) { Text("Allow SMS") }
                }
            }
        }
    }
}

private val SMS_PERMISSIONS = arrayOf(Manifest.permission.SEND_SMS, Manifest.permission.RECEIVE_SMS)
