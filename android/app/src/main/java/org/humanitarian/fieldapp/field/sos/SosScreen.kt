package org.humanitarian.fieldapp.field.sos

import android.Manifest
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.JsonPrimitive
import org.humanitarian.fieldapp.core.codec.Taxonomy
import java.util.Locale
import org.humanitarian.fieldapp.field.sos.SosForm.Missing

/** ABE-06: the full SOS report. Every picker maps 1:1 to a Q frame field. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun SosScreen(vm: SosViewModel, taxonomy: Taxonomy, onSent: (String) -> Unit, onCancel: () -> Unit) {
    val state by vm.state.collectAsState()
    val d = state.draft
    LaunchedEffect(state.sentClientId) { state.sentClientId?.let(onSent) }

    // Foreground-only: asked when the user taps the button, never at launch, never in the background.
    val askLocation = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
        if (result.values.any { it }) vm.locate() else vm.locationDenied()
    }

    fun flagged(m: Missing) = state.showMissing && m in state.missing

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(20.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text("Send SOS", style = MaterialTheme.typography.headlineSmall)

        Section("What is happening?", flagged(Missing.SITUATION)) {
            SingleChoice(taxonomy, "situations", d.situation) { c -> vm.edit { it.copy(situation = c) } }
        }
        Section("How many people need help?", flagged(Missing.HEADCOUNT)) {
            SingleChoice(taxonomy, "headcounts", d.headcount) { c -> vm.edit { it.copy(headcount = c) } }
        }
        Section("Injuries", flagged(Missing.INJURY)) {
            SingleChoice(taxonomy, "injuries", d.injury) { c -> vm.edit { it.copy(injury = c) } }
        }
        Section("Can people move?", flagged(Missing.MOBILITY)) {
            SingleChoice(taxonomy, "mobilities", d.mobility) { c -> vm.edit { it.copy(mobility = c) } }
        }
        Section("How urgent?", flagged(Missing.URGENCY)) {
            SingleChoice(taxonomy, "urgencies", d.urgency) { c -> vm.edit { it.copy(urgency = c) } }
        }

        Section("What do you need?", flagged(Missing.NEEDS) || flagged(Missing.QUANTITY)) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                taxonomy.entries("resources").forEach { r ->
                    FilterChip(selected = r.code in d.needs, onClick = { vm.toggleNeed(r.code!!) }, label = { Text(r.label) })
                }
            }
            taxonomy.entries("resources").filter { it.code in d.needs }.forEach { r ->
                val code = r.code!!
                val unit = (r.raw["unit"] as? JsonPrimitive)?.content ?: ""
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(r.label, Modifier.weight(1f))
                    OutlinedTextField(
                        value = d.quantities[code]?.toString() ?: "",
                        onValueChange = { vm.setQuantity(code, it) },
                        placeholder = { Text(vm.estimateOf(code).toString()) },
                        suffix = { Text(unit) },
                        singleLine = true,
                        isError = d.quantities[code]?.let { it !in 1..SosForm.MAX_QUANTITY } == true,
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        modifier = Modifier.width(150.dp),
                    )
                }
            }
            if (d.needs.isNotEmpty()) {
                Text("Leave blank to use the suggested amount. Exact amounts are only sent over the internet; " +
                    "an SMS report uses the suggestion.", style = MaterialTheme.typography.bodySmall)
            }
        }

        Section("Anyone at extra risk? (optional)", false) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                taxonomy.entries("vulnerabilities").forEach { v ->
                    FilterChip(selected = v.key in d.vulnerabilities, onClick = { vm.toggleVulnerability(v.key!!) }, label = { Text(v.label) })
                }
            }
        }

        Section("Where are you?", flagged(Missing.LOCATION)) {
            when (val l = d.location) {
                is SosLocation.Gps -> Text(
                    "GPS: %.5f, %.5f".format(Locale.US, l.lat, l.lon) + (l.accuracyM?.let { " (±%.0f m)".format(Locale.US, it) } ?: ""),
                    fontWeight = FontWeight.Medium,
                )
                is SosLocation.Area -> Text(
                    "Area: " + (taxonomy.byCode("locations")[l.code]?.label ?: l.code),
                    fontWeight = FontWeight.Medium,
                )
                null -> Unit
            }
            OutlinedButton(
                enabled = !state.locating,
                onClick = {
                    askLocation.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
                },
            ) { Text(if (state.locating) "Finding your location…" else "Use my location") }
            Text("Your location is read once, only now, and only for this report.", style = MaterialTheme.typography.bodySmall)
            state.locationMessage?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            Text("Or pick your area:", style = MaterialTheme.typography.bodyMedium)
            FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                taxonomy.entries("locations").forEach { a ->
                    FilterChip(
                        selected = (d.location as? SosLocation.Area)?.code == a.code,
                        onClick = { vm.chooseArea(a.code!!) },
                        label = { Text(a.label) },
                    )
                }
            }
        }

        HorizontalDivider()
        if (state.showMissing && state.missing.isNotEmpty()) {
            Text("Please fill in: " + state.missing.joinToString { it.label }, color = MaterialTheme.colorScheme.error)
        }
        state.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Button(onClick = vm::send, enabled = !state.sending, modifier = Modifier.fillMaxWidth()) {
            Text(if (state.sending) "Sending…" else "Send SOS")
        }
        Text("Sent over the internet when available, otherwise as a coded SMS through a volunteer.",
            style = MaterialTheme.typography.bodySmall)
        OutlinedButton(onClick = onCancel, enabled = !state.sending, modifier = Modifier.fillMaxWidth()) { Text("Cancel") }
    }
}

@Composable
private fun Section(title: String, flagged: Boolean, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            title + if (flagged) "  *" else "",
            style = MaterialTheme.typography.titleMedium,
            color = if (flagged) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
        )
        content()
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun SingleChoice(taxonomy: Taxonomy, table: String, selected: String?, onPick: (String) -> Unit) {
    FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        taxonomy.entries(table).forEach { e ->
            FilterChip(selected = e.code == selected, onClick = { onPick(e.code!!) }, label = { Text(e.label) })
        }
    }
}

private val Missing.label: String
    get() = when (this) {
        Missing.SITUATION -> "what is happening"
        Missing.HEADCOUNT -> "number of people"
        Missing.INJURY -> "injuries"
        Missing.MOBILITY -> "whether people can move"
        Missing.URGENCY -> "urgency"
        Missing.NEEDS -> "at least one need"
        Missing.QUANTITY -> "amounts between 1 and ${SosForm.MAX_QUANTITY}"
        Missing.LOCATION -> "your location"
    }
