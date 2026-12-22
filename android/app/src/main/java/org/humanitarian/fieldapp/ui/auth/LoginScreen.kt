package org.humanitarian.fieldapp.ui.auth

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp

@Composable
fun LoginScreen(vm: LoginViewModel, onOpenSettings: () -> Unit) {
    val ui by vm.ui.collectAsState()
    var username by rememberSaveable { mutableStateOf("") }
    var password by rememberSaveable { mutableStateOf("") }
    var newPassword by rememberSaveable { mutableStateOf("") }

    Column(
        Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text("PACT Field", style = MaterialTheme.typography.headlineMedium)
        if (ui.challenge == null) {
            Text("Sign in with your PACT account.")
            OutlinedTextField(username, { username = it }, label = { Text("Username or email") }, singleLine = true,
                modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email))
            OutlinedTextField(password, { password = it }, label = { Text("Password") }, singleLine = true,
                visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
            Button({ vm.signIn(username, password) }, enabled = !ui.busy && username.isNotBlank() && password.isNotEmpty(),
                modifier = Modifier.fillMaxWidth()) { Text(if (ui.busy) "Signing in…" else "Sign in") }
        } else {
            Text("First sign-in: choose a new password.")
            OutlinedTextField(newPassword, { newPassword = it }, label = { Text("New password") }, singleLine = true,
                visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth(),
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password))
            Button({ vm.setNewPassword(newPassword) }, enabled = !ui.busy && newPassword.length >= 8,
                modifier = Modifier.fillMaxWidth()) { Text(if (ui.busy) "Saving…" else "Set password") }
        }
        ui.error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        TextButton(onClick = onOpenSettings) { Text("Server settings") }
    }
}
