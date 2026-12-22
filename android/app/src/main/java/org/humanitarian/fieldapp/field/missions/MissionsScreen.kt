package org.humanitarian.fieldapp.field.missions

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonPrimitive
import org.humanitarian.fieldapp.core.codec.Taxonomy
import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.field.ack.Missions
import java.util.Locale

/** ABE-07: provider deliveries with In transit / Delivered / Blocked updates. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MissionsScreen(vm: MissionsViewModel, taxonomy: Taxonomy, onBack: () -> Unit) {
    val state by vm.state.collectAsState()
    var confirm by remember { mutableStateOf<Pair<Mission, Pair<String, String>>?>(null) }
    LaunchedEffect(Unit) { vm.refresh() }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Assigned missions", style = MaterialTheme.typography.headlineSmall)
        OutlinedButton(onClick = vm::refresh, enabled = !state.refreshing) {
            Text(if (state.refreshing) "Refreshing…" else "Refresh")
        }
        state.message?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        if (state.rows.isEmpty()) Text("No missions yet. New allocations arrive here online or by SMS.")

        state.rows.forEach { row ->
            val m = row.mission
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Mission ${m.matchId}", style = MaterialTheme.typography.titleMedium)
                    Missions.parseItems(m.items).forEach { (code, qty) ->
                        val r = taxonomy.byCode("resources")[code]
                        Text("• $qty ${(r?.raw?.get("unit") as? JsonPrimitive)?.content ?: ""} ${r?.label ?: code}")
                    }
                    if (m.lat != null && m.lon != null) {
                        Text("Near %.2f, %.2f (exact place shared on reveal)".format(Locale.US, m.lat, m.lon),
                            style = MaterialTheme.typography.bodySmall)
                    }
                    m.etaMin?.takeIf { it > 0 }?.let { Text("ETA $it min") }
                    val label = taxonomy.entries("statuses").firstOrNull { it.key == row.view.statusKey }?.label ?: row.view.statusKey
                    Text("Status: $label" + if (row.view.sending) " (sending…)" else "", style = MaterialTheme.typography.bodyLarge)
                    if (m.source == Missions.SOURCE_SMS_UNCONFIRMED) {
                        Text("Received by SMS from an unknown number. Refresh online to confirm.",
                            color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodySmall)
                    }
                    row.view.failed?.let { f ->
                        Text("Last update not delivered: ${f.lastError ?: "unknown error"}", color = MaterialTheme.colorScheme.error)
                        if (f.smsAttempts > 0) OutlinedButton(onClick = { vm.retry(f) }) { Text("Try volunteers again") }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        MissionsViewModel.ACTIONS.forEach { action ->
                            OutlinedButton(
                                onClick = { confirm = m to action },
                                enabled = !row.view.sending && row.view.statusKey !in FINAL,
                            ) { Text(action.second) }
                        }
                    }
                }
            }
        }
        OutlinedButton(onClick = onBack, modifier = Modifier.fillMaxWidth()) { Text("Back") }
    }

    confirm?.let { (mission, action) ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text("Mark as ${action.second}?") },
            text = { Text("Mission ${mission.matchId}. Sent online, or by SMS through a volunteer when offline.") },
            confirmButton = { TextButton(onClick = { vm.setStatus(mission, action.first); confirm = null }) { Text("Send") } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text("Cancel") } },
        )
    }
}

private val FINAL = setOf("delivered", "cancelled", "self_resolved")
