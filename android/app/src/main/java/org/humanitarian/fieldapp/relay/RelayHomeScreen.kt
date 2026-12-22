package org.humanitarian.fieldapp.relay

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp

/** Volunteer SMS host entry point. Role gate and foreground service arrive in PR 3. */
@Composable
fun RelayHomeScreen() {
    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp)) {
        Text("Volunteer relay", style = MaterialTheme.typography.headlineSmall)
        Text("Available to approved volunteer_gw accounts (ABE-09).")
    }
}
