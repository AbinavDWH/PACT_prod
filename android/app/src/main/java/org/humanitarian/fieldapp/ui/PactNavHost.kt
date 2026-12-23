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
import org.humanitarian.fieldapp.core.auth.FieldUid
import org.humanitarian.fieldapp.core.auth.Role
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.map
import org.humanitarian.fieldapp.field.map.MapPins
import org.humanitarian.fieldapp.field.map.MapScreen
import org.humanitarian.fieldapp.field.map.MapViewModel
import org.humanitarian.fieldapp.field.map.OfflineAreas
import org.humanitarian.fieldapp.field.missions.MissionsScreen
import org.humanitarian.fieldapp.field.missions.MissionsViewModel
import org.humanitarian.fieldapp.field.reports.ReportsScreen
import org.humanitarian.fieldapp.field.reports.ReportsViewModel
import org.humanitarian.fieldapp.field.FieldHomeScreen
import org.humanitarian.fieldapp.field.send.FieldModule
import org.humanitarian.fieldapp.field.sos.AndroidLocationSource
import org.humanitarian.fieldapp.field.sos.SosForm
import org.humanitarian.fieldapp.field.sos.SosScreen
import org.humanitarian.fieldapp.field.sos.SosViewModel
import android.os.Build
import android.telephony.TelephonyManager
import org.humanitarian.fieldapp.core.db.SyncMeta
import org.humanitarian.fieldapp.core.sync.RelayForwarder
import org.humanitarian.fieldapp.relay.RegisterForm
import org.humanitarian.fieldapp.relay.RelayForegroundService
import org.humanitarian.fieldapp.relay.RelayHomeScreen
import org.humanitarian.fieldapp.relay.RelayStatus
import org.humanitarian.fieldapp.relay.RelayViewModel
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
    const val SOS = "field/sos"
    const val SOS_SENT = "sos_sent"
    const val REPORTS = "field/reports"
    const val MISSIONS = "field/missions"
    const val MAP = "field/map"
}

@Composable
fun PactNavHost() {
    val container = LocalContext.current.appContainer
    val authState by container.auth.state.collectAsState()
    val nav = rememberNavController()
    val scope = rememberCoroutineScope()
    val context = LocalContext.current

    // Session ended (sign-out or revoked refresh token): drop back to the login screen.
    LaunchedEffect(authState) {
        if (authState is AuthState.SignedOut) nav.popBackStack(Routes.HOME, inclusive = false)
        if (authState is AuthState.SignedIn) {
            // Reports queued while signed out or offline go out now; refresh the volunteer list.
            container.scheduler.kickOutbox()
            container.scheduler.syncGatewaysNow()
            // Relay Mode survives restarts: bring the relay back while the app is in the foreground.
            if (container.relayMode.enabled.value) RelayForegroundService.sync(context, true)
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
        composable(Routes.FIELD) { entry ->
            val justSent by entry.savedStateHandle.getStateFlow(Routes.SOS_SENT, false).collectAsState()
            val s = authState as? AuthState.SignedIn ?: return@composable
            val isProvider = s.claims.hasRole(Role.PROVIDER) && s.claims.orgId != null
            FieldHomeScreen(
                onNewSos = { nav.navigate(Routes.SOS) },
                onReports = { nav.navigate(Routes.REPORTS) },
                onMissions = if (isProvider) { { nav.navigate(Routes.MISSIONS) } } else null,
                onMap = { nav.navigate(Routes.MAP) },
                justSent = justSent,
            )
        }
        composable(Routes.SOS) {
            val s = authState as? AuthState.SignedIn ?: return@composable
            val context = LocalContext.current
            val uid = FieldUid.fromSub(s.claims.sub)
            val vm: SosViewModel = viewModel(factory = viewModelFactory {
                initializer {
                    val chain = FieldModule.chain(context)
                    SosViewModel(SosForm(container.codec.taxonomy), AndroidLocationSource(context)) { report, need ->
                        chain.submitNeed(uid, report, need)
                    }
                }
            })
            SosScreen(
                vm, container.codec.taxonomy,
                onSent = {
                    nav.previousBackStackEntry?.savedStateHandle?.set(Routes.SOS_SENT, true)
                    nav.popBackStack()
                },
                onCancel = { nav.popBackStack() },
            )
        }
        composable(Routes.REPORTS) {
            val s = authState as? AuthState.SignedIn ?: return@composable
            val context = LocalContext.current
            val uid = FieldUid.fromSub(s.claims.sub)
            val taxonomy = container.codec.taxonomy
            val vm: ReportsViewModel = viewModel(factory = viewModelFactory {
                initializer {
                    val chain = FieldModule.chain(context)
                    ReportsViewModel(
                        uid = uid,
                        reports = container.db.reports().observeAll(),
                        needs = container.db.outbox().observeNeeds(),
                        statuses = container.db.outbox().observeStatuses(),
                        statusKey = { code -> taxonomy.byCode("statuses")[code]?.key },
                        sync = { container.matchSync.sync(orgId = null, fieldUid = uid) },
                        submitStatus = { matchId, code -> chain.submitStatus(uid, matchId, code) },
                        retrySms = { chain.retrySms(it) },
                    )
                }
            })
            ReportsScreen(vm, taxonomy, onBack = { nav.popBackStack() })
        }
        composable(Routes.MISSIONS) {
            val s = authState as? AuthState.SignedIn ?: return@composable
            val orgId = s.claims.orgId ?: return@composable
            val context = LocalContext.current
            val taxonomy = container.codec.taxonomy
            val vm: MissionsViewModel = viewModel(factory = viewModelFactory {
                initializer {
                    val chain = FieldModule.chain(context)
                    MissionsViewModel(
                        orgId = orgId,
                        missions = container.db.missions().observe(orgId),
                        statuses = container.db.outbox().observeStatuses(),
                        statusKey = { code -> taxonomy.byCode("statuses")[code]?.key },
                        sync = { container.matchSync.sync(orgId = orgId, fieldUid = null) },
                        submitStatus = { matchId, code, serverSeq -> chain.submitStatus(orgId, matchId, code, serverSeq) },
                        retrySms = { chain.retrySms(it) },
                    )
                }
            })
            MissionsScreen(vm, taxonomy, onBack = { nav.popBackStack() })
        }
        composable(Routes.MAP) {
            val s = authState as? AuthState.SignedIn ?: return@composable
            val context = LocalContext.current
            val uid = FieldUid.fromSub(s.claims.sub)
            val orgId = s.claims.orgId?.takeIf { s.claims.hasRole(Role.PROVIDER) }
            val taxonomy = container.codec.taxonomy
            val vm: MapViewModel = viewModel(factory = viewModelFactory {
                initializer {
                    val reports = container.db.reports().observeAll().map { all -> all.filter { it.uid == uid } }
                    val missions = orgId?.let { container.db.missions().observe(it) } ?: flowOf(emptyList())
                    MapViewModel(
                        pins = combine(reports, missions) { r, m -> MapPins.build(taxonomy, r, m) },
                        styleUrl = container.deviceSettings.mapStyleUrl,
                        store = OfflineAreas(context),
                    )
                }
            })
            MapScreen(vm, onBack = { nav.popBackStack() })
        }
        composable(Routes.RELAY) {
            val s = authState as? AuthState.SignedIn ?: return@composable
            val context = LocalContext.current
            val vm: RelayViewModel = viewModel(factory = viewModelFactory {
                initializer {
                    RelayViewModel(
                        hasVolunteerRole = RoleAccess.canUseRelay(s.claims),
                        fetchMe = { container.api().gatewayMe() },
                        register = { container.api().registerGateway(it) },
                        mode = container.relayMode,
                        connection = RelayStatus.connection,
                        queuedInbound = container.db.relayInbound().observePendingCount(),
                        rememberGatewayId = { id ->
                            if (id == null) container.db.syncMeta().remove(RelayForwarder.KEY_GATEWAY_ID)
                            else container.db.syncMeta().put(SyncMeta(RelayForwarder.KEY_GATEWAY_ID, id))
                        },
                        rememberOwnPhone = { phone ->
                            if (container.deviceSettings.ownPhoneE164.isNullOrBlank()) container.deviceSettings.ownPhoneE164 = phone
                        },
                        defaults = RegisterForm(
                            phone = container.deviceSettings.ownPhoneE164.orEmpty(),
                            deviceLabel = "${Build.MANUFACTURER} ${Build.MODEL}".trim().take(80),
                            carrier = context.getSystemService(TelephonyManager::class.java)?.networkOperatorName.orEmpty().take(40),
                        ),
                    )
                }
            })
            RelayHomeScreen(vm, onBack = { nav.popBackStack() })
        }
        composable(Routes.SETTINGS) { ServerSettingsScreen(container.serverConfig, container.deviceSettings, onDone = { nav.popBackStack() }) }
    }
}
