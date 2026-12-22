package org.humanitarian.fieldapp.field.reports

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.humanitarian.fieldapp.core.codec.Taxonomy
import org.humanitarian.fieldapp.field.status.StatusViews
import org.humanitarian.fieldapp.field.status.StatusViews.Delivery
import java.text.DateFormat
import java.util.Date

/** ABE-07: the user's own SOS reports and what happened to each. */
@Composable
fun ReportsScreen(vm: ReportsViewModel, taxonomy: Taxonomy, onBack: () -> Unit) {
    val state by vm.state.collectAsState()
    LaunchedEffect(Unit) { vm.refresh() }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("My reports", style = MaterialTheme.typography.headlineSmall)
        state.message?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        if (state.rows.isEmpty()) Text("No reports sent from this phone yet.")

        state.rows.forEach { row ->
            val r = row.report
            Card(Modifier.fillMaxWidth()) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val situation = taxonomy.byCode("situations")[r.situation]?.label ?: r.situation
                    val urgency = taxonomy.byCode("urgencies")[r.urgency]?.label ?: r.urgency
                    Text("$situation · $urgency", style = MaterialTheme.typography.titleMedium)
                    Text(DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT).format(Date(r.createdAt)) + " · #${r.seq}",
                        style = MaterialTheme.typography.bodySmall)
                    val failed = row.delivery == Delivery.FAILED || row.delivery == Delivery.REJECTED
                    Text(deliveryText(row), color = if (failed) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary)
                    if (row.delivery == Delivery.FAILED) {
                        row.item?.lastError?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                        if (StatusViews.canRetrySms(row.item)) {
                            OutlinedButton(onClick = { vm.retry(row) }) { Text("Try volunteers again") }
                        }
                    }
                    row.followUp?.let { f ->
                        val label = taxonomy.entries("statuses").firstOrNull { it.key == f.statusKey }?.label
                        if (f.statusKey != "assigned") Text("Your update: $label" + if (f.sending) " (sending…)" else "")
                        f.failed?.let { Text("Your last update was not delivered.", color = MaterialTheme.colorScheme.error) }
                        if (f.statusKey != "self_resolved" && !f.sending) {
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedButton(onClick = { vm.followUp(row, "6") }) { Text("We are safe now") }
                                OutlinedButton(onClick = { vm.followUp(row, "7") }) { Text("Still waiting") }
                            }
                        }
                    }
                }
            }
        }
        OutlinedButton(onClick = vm::refresh, enabled = !state.refreshing, modifier = Modifier.fillMaxWidth()) {
            Text(if (state.refreshing) "Refreshing…" else "Refresh")
        }
        OutlinedButton(onClick = onBack, modifier = Modifier.fillMaxWidth()) { Text("Back") }
    }
}

private fun deliveryText(row: ReportRow): String = when (row.delivery) {
    Delivery.WAITING -> "Saved on this phone, waiting to send."
    Delivery.SENDING_SMS -> "Sent by SMS to a volunteer, waiting for a receipt."
    Delivery.SENT_HTTP -> "Delivered over the internet."
    Delivery.RECEIVED -> "Received by the response team."
    Delivery.MATCHED -> "Help assigned" + (row.report.etaMin?.takeIf { it > 0 }?.let { ", about $it min away." } ?: ".")
    Delivery.DUPLICATE -> "Already received earlier (duplicate)."
    Delivery.REJECTED -> "Rejected by the server as spam. Contact your coordinator."
    Delivery.FAILED -> "Not delivered."
}
