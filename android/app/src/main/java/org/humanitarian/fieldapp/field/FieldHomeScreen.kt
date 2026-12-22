package org.humanitarian.fieldapp.field

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/** Field client entry point. SOS form, volunteer failover and ACK inbox arrive in PR 2. */
@Composable
fun FieldHomeScreen() {
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp)) {
        Text("Field reporting", style = MaterialTheme.typography.headlineSmall)
        Text("SOS form coming in ABE-06.")
    }
}
