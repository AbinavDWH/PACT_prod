package org.humanitarian.fieldapp.ui.settings

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.humanitarian.fieldapp.core.network.ServerConfig
import org.humanitarian.fieldapp.core.network.ServerConfigStore

/** Lets testers point the app at a staging stack without a rebuild (ABE-03 "configurable server URL"). */
@Composable
fun ServerSettingsScreen(store: ServerConfigStore, onDone: () -> Unit) {
    val current = store.get()
    var api by rememberSaveable { mutableStateOf(current.apiBaseUrl) }
    var ws by rememberSaveable { mutableStateOf(current.wsGatewayUrl) }
    var region by rememberSaveable { mutableStateOf(current.cognitoRegion) }
    var clientId by rememberSaveable { mutableStateOf(current.cognitoClientId) }
    var error by rememberSaveable { mutableStateOf<String?>(null) }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("Server settings", style = MaterialTheme.typography.headlineSmall)
        OutlinedTextField(api, { api = it }, label = { Text("API base URL (https://…)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(ws, { ws = it }, label = { Text("Gateway WebSocket URL (wss://…)") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(region, { region = it }, label = { Text("Cognito region") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(clientId, { clientId = it }, label = { Text("Cognito app client ID") }, singleLine = true, modifier = Modifier.fillMaxWidth())
        error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        Button(
            onClick = {
                runCatching { ServerConfig.normalized(api, ws, region, clientId) }
                    .onSuccess { store.set(it); onDone() }
                    .onFailure { error = it.message }
            },
            modifier = Modifier.fillMaxWidth(),
        ) { Text("Save") }
    }
}
