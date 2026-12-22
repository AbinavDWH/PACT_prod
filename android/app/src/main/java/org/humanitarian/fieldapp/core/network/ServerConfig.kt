package org.humanitarian.fieldapp.core.network

import android.content.Context
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

/**
 * Backend endpoints for one deployment (staging, prod). Defaults come from BuildConfig;
 * the user can override them on the server settings screen without rebuilding.
 */
data class ServerConfig(
    val apiBaseUrl: String,
    val wsGatewayUrl: String,
    val cognitoRegion: String,
    val cognitoClientId: String,
) {
    init {
        require(apiBaseUrl.startsWith("https://")) { "API URL must use https://" }
        require(wsGatewayUrl.startsWith("wss://")) { "WebSocket URL must use wss://" }
        require(REGION.matches(cognitoRegion)) { "Cognito region looks wrong" }
    }

    /** Retrofit needs a trailing slash; the API paths are relative ("api/v1/..."). */
    val apiHttpUrl: HttpUrl
        get() = apiBaseUrl.toHttpUrlOrNull() ?: throw IllegalArgumentException("bad API URL")

    val isConfigured: Boolean
        get() = cognitoClientId.isNotBlank() && !apiBaseUrl.contains(".invalid")

    companion object {
        private val REGION = Regex("[a-z]{2}(-[a-z]+)+-[0-9]")

        /** Accepts what people paste from the deploy output, with or without a trailing slash. */
        fun normalized(api: String, ws: String, region: String, clientId: String) = ServerConfig(
            apiBaseUrl = api.trim().trimEnd('/') + "/",
            wsGatewayUrl = ws.trim().trimEnd('/'),
            cognitoRegion = region.trim(),
            cognitoClientId = clientId.trim(),
        )
    }
}

interface ServerConfigStore {
    fun get(): ServerConfig
    fun set(config: ServerConfig)
}

class InMemoryServerConfigStore(private var config: ServerConfig) : ServerConfigStore {
    override fun get() = config
    override fun set(config: ServerConfig) { this.config = config }
}

/** Not secret (no tokens), so plain SharedPreferences; backups are disabled app-wide anyway. */
class PrefsServerConfigStore(context: Context, private val defaults: ServerConfig) : ServerConfigStore {
    private val prefs = context.applicationContext.getSharedPreferences("pact_server", Context.MODE_PRIVATE)

    override fun get(): ServerConfig = runCatching {
        ServerConfig.normalized(
            prefs.getString("api", null) ?: defaults.apiBaseUrl,
            prefs.getString("ws", null) ?: defaults.wsGatewayUrl,
            prefs.getString("region", null) ?: defaults.cognitoRegion,
            prefs.getString("client_id", null) ?: defaults.cognitoClientId,
        )
    }.getOrDefault(defaults)

    override fun set(config: ServerConfig) {
        prefs.edit()
            .putString("api", config.apiBaseUrl)
            .putString("ws", config.wsGatewayUrl)
            .putString("region", config.cognitoRegion)
            .putString("client_id", config.cognitoClientId)
            .apply()
    }
}
