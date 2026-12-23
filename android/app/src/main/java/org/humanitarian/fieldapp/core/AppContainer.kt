package org.humanitarian.fieldapp.core

import android.content.Context
import org.humanitarian.fieldapp.BuildConfig
import org.humanitarian.fieldapp.core.auth.AuthRepository
import org.humanitarian.fieldapp.core.auth.CognitoClient
import org.humanitarian.fieldapp.core.auth.EncryptedTokenStore
import org.humanitarian.fieldapp.core.codec.CodecProvider
import org.humanitarian.fieldapp.core.codec.FrameCodec
import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.db.SeqAllocator
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.PactApi
import org.humanitarian.fieldapp.core.network.PrefsServerConfigStore
import org.humanitarian.fieldapp.core.network.ServerConfig
import org.humanitarian.fieldapp.core.network.ServerConfigStore
import org.humanitarian.fieldapp.core.network.TokenProvider
import org.humanitarian.fieldapp.core.sync.GatewayDirectory
import org.humanitarian.fieldapp.core.sync.MatchSync
import org.humanitarian.fieldapp.core.sync.OutboxSender
import org.humanitarian.fieldapp.core.sync.RelayForwarder
import org.humanitarian.fieldapp.core.sync.SyncScheduler

/** Implemented by the Application so core/ workers can reach the container without importing the app package. */
interface ContainerOwner {
    val container: AppContainer
}

/** Manual dependency container, created once by PactApplication. Shared by field/ and relay/. */
class AppContainer(context: Context) {
    private val app = context.applicationContext

    val serverConfig: ServerConfigStore = PrefsServerConfigStore(
        app,
        ServerConfig.normalized(
            BuildConfig.API_BASE_URL,
            BuildConfig.WS_GATEWAY_URL,
            BuildConfig.COGNITO_REGION,
            BuildConfig.COGNITO_CLIENT_ID,
        ),
    )

    val network: NetworkModule = NetworkModule(
        tokens = TokenProvider { force -> auth.validIdToken(force) },
        debug = BuildConfig.DEBUG,
    )

    val auth: AuthRepository by lazy {
        AuthRepository(
            cognito = CognitoClient(network.baseClient) {
                serverConfig.get().let { CognitoClient.Config(it.cognitoRegion, it.cognitoClientId) }
            },
            store = EncryptedTokenStore(app),
        )
    }

    val codec: FrameCodec by lazy { CodecProvider.get(app) }

    /** Always reflects the current server settings. */
    fun api(): PactApi = network.api(serverConfig.get())

    val db: PactDatabase by lazy { PactDatabase.create(app) }
    val seq: SeqAllocator by lazy { SeqAllocator(db) }
    val gatewayDirectory: GatewayDirectory by lazy { GatewayDirectory(db, ::api) }
    val outboxSender: OutboxSender by lazy { OutboxSender(db, ::api) }
    val relayForwarder: RelayForwarder by lazy { RelayForwarder(db, ::api) }
    val matchSync: MatchSync by lazy { MatchSync(db, ::api) }
    val scheduler: SyncScheduler by lazy { SyncScheduler(app) }

    /**
     * Set by relay/ (ABE-10/11) to text C| ACKs from /sms/inbound responses back to the sender.
     * Null while relay mode is off.
     */
    @Volatile var relayAckSink: ((RelayForwarder.AckToSend) -> Unit)? = null

    val deviceSettings: DeviceSettings by lazy { DeviceSettings(app) }

    /** Volunteer Relay Mode switch (ABE-09); ABE-10/11 start and stop relaying from it. */
    val relayMode: RelayModeStore by lazy { PrefsRelayModeStore(app) }

    /** This phone's own number, so it is never chosen as its own relay. */
    fun ownPhoneE164(): String? = deviceSettings.ownPhoneE164

    /** Sign out and forget per-user cached state. Queued SOS reports are kept and sent after the next sign-in. */
    suspend fun signOut() {
        relayMode.setEnabled(false) // the next user must pass the volunteer gate again
        auth.signOut()
        db.syncMeta().remove(RelayForwarder.KEY_GATEWAY_ID)
    }
}
