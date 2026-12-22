package org.humanitarian.fieldapp.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import org.humanitarian.fieldapp.core.auth.JwtClaims
import org.humanitarian.fieldapp.core.auth.Role

/** Which areas a signed-in user may open. Relay also needs an active gateway (checked in relay/, ABE-09). */
object RoleAccess {
    private val FIELD_ROLES = setOf(Role.FIELD, Role.PROVIDER, Role.DISPATCHER, Role.ADMIN)

    fun canUseField(claims: JwtClaims) = claims.roles.any { it in FIELD_ROLES }

    fun canUseRelay(claims: JwtClaims) = claims.hasRole(Role.VOLUNTEER_GW)
}

@Composable
fun HomeScreen(claims: JwtClaims, onField: () -> Unit, onRelay: () -> Unit, onSignOut: () -> Unit) {
    Column(
        modifier = Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp),
    ) {
        Text("PACT Field", style = MaterialTheme.typography.headlineMedium)
        Text("Signed in as ${claims.username ?: claims.email ?: "user"}" + (claims.orgId?.let { " · $it" } ?: ""))
        Text("Roles: " + claims.roles.joinToString { it.group }.ifEmpty { "none" }, style = MaterialTheme.typography.bodySmall)
        if (RoleAccess.canUseField(claims)) {
            Button(onClick = onField, modifier = Modifier.fillMaxWidth()) { Text("Field reporting") }
        }
        if (RoleAccess.canUseRelay(claims)) {
            OutlinedButton(onClick = onRelay, modifier = Modifier.fillMaxWidth()) { Text("Volunteer relay") }
        }
        if (!RoleAccess.canUseField(claims) && !RoleAccess.canUseRelay(claims)) {
            Text("Your account has no role for this app yet. Ask an admin to add you to a group.")
        }
        TextButton(onClick = onSignOut) { Text("Sign out") }
    }
}
