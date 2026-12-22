package org.humanitarian.fieldapp.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.launch
import androidx.compose.ui.platform.LocalContext
import androidx.lifecycle.viewmodel.compose.viewModel
import androidx.lifecycle.viewmodel.initializer
import androidx.lifecycle.viewmodel.viewModelFactory
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import org.humanitarian.fieldapp.appContainer
import org.humanitarian.fieldapp.core.auth.AuthState
import org.humanitarian.fieldapp.field.FieldHomeScreen
import org.humanitarian.fieldapp.relay.RelayHomeScreen
import org.humanitarian.fieldapp.ui.auth.LoginScreen
import org.humanitarian.fieldapp.ui.auth.LoginViewModel
import org.humanitarian.fieldapp.ui.settings.ServerSettingsScreen

/**
 * App-level routing. This is the only place that knows about both field/ and relay/;
 * those two packages must never import each other (enforced by PackageIsolationTest).
 */
object Routes {
    const val HOME = "home"
    const val FIELD = "field"
    const val RELAY = "relay"
    const val SETTINGS = "settings"
}

@Composable
fun PactNavHost() {
    val container = LocalContext.current.appContainer
    val authState by container.auth.state.collectAsState()
    val nav = rememberNavController()
    val scope = rememberCoroutineScope()

    // Session ended (sign-out or revoked refresh token): drop back to the login screen.
    LaunchedEffect(authState) {
        if (authState is AuthState.SignedOut) nav.popBackStack(Routes.HOME, inclusive = false)
        if (authState is AuthState.SignedIn) {
            // Reports queued while signed out or offline go out now; refresh the volunteer list.
            container.scheduler.kickOutbox()
            container.scheduler.syncGatewaysNow()
        }
    }

    NavHost(navController = nav, startDestination = Routes.HOME) {
        composable(Routes.HOME) {
            when (val s = authState) {
                AuthState.SignedOut -> {
                    val vm: LoginViewModel = viewModel(factory = viewModelFactory { initializer { LoginViewModel(container.auth) } })
                    LoginScreen(vm, onOpenSettings = { nav.navigate(Routes.SETTINGS) })
                }
                is AuthState.SignedIn -> HomeScreen(
                    claims = s.claims,
                    onField = { nav.navigate(Routes.FIELD) },
                    onRelay = { nav.navigate(Routes.RELAY) },
                    onSignOut = { scope.launch { container.signOut() } },
                )
            }
        }
        composable(Routes.FIELD) { if (authState is AuthState.SignedIn) FieldHomeScreen() }
        composable(Routes.RELAY) { if (authState is AuthState.SignedIn) RelayHomeScreen() }
        composable(Routes.SETTINGS) { ServerSettingsScreen(container.serverConfig, container.deviceSettings, onDone = { nav.popBackStack() }) }
    }
}
