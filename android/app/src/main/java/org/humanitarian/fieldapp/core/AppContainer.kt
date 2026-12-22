package org.humanitarian.fieldapp.core

import android.content.Context
import org.humanitarian.fieldapp.BuildConfig
import org.humanitarian.fieldapp.core.auth.AuthRepository
import org.humanitarian.fieldapp.core.auth.CognitoClient
import org.humanitarian.fieldapp.core.auth.EncryptedTokenStore
import org.humanitarian.fieldapp.core.codec.CodecProvider
import org.humanitarian.fieldapp.core.codec.FrameCodec
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.PactApi
import org.humanitarian.fieldapp.core.network.PrefsServerConfigStore
import org.humanitarian.fieldapp.core.network.ServerConfig
import org.humanitarian.fieldapp.core.network.ServerConfigStore
import org.humanitarian.fieldapp.core.network.TokenProvider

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
}
