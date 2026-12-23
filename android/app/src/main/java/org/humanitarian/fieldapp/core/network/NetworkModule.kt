package org.humanitarian.fieldapp.core.network

import kotlinx.serialization.json.Json
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.logging.HttpLoggingInterceptor
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import java.util.concurrent.TimeUnit

/** Builds the HTTP stack. Logging is header-level in debug and never logs bodies or tokens. */
class NetworkModule(
    private val tokens: TokenProvider,
    private val debug: Boolean,
) {
    /** Plain client (no auth) shared by Cognito and as the base for the authed client. */
    val baseClient: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(20, TimeUnit.SECONDS)
        .writeTimeout(20, TimeUnit.SECONDS)
        .build()

    val authedClient: OkHttpClient = baseClient.newBuilder()
        .addInterceptor(AuthInterceptor(tokens))
        .authenticator(TokenRefreshAuthenticator(tokens))
        .apply {
            if (debug) {
                addInterceptor(
                    HttpLoggingInterceptor().apply {
                        level = HttpLoggingInterceptor.Level.BASIC
                        redactHeader("Authorization")
                    },
                )
            }
        }
        .build()

    /**
     * WebSocket client for /ws/gateway. No OkHttp protocol pings: waking the radio every 30 s
     * would drain a relay phone. The relay's 5-minute JSON ping (answered with a pong) keeps
     * the API Gateway connection alive (10-minute idle limit) and detects dead sockets.
     */
    val socketClient: OkHttpClient = baseClient.newBuilder()
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .build()

    @Volatile private var cached: Pair<String, PactApi>? = null

    /** Retrofit API for the current server; rebuilt only when the URL changes. */
    fun api(config: ServerConfig): PactApi {
        val url = config.apiHttpUrl.toString()
        cached?.let { (u, api) -> if (u == url) return api }
        val api = Retrofit.Builder()
            .baseUrl(url)
            .client(authedClient)
            .addConverterFactory(json.asConverterFactory("application/json".toMediaType()))
            .build()
            .create(PactApi::class.java)
        cached = url to api
        return api
    }

    companion object {
        val json = Json {
            ignoreUnknownKeys = true
            explicitNulls = false
            encodeDefaults = true
        }

        /** /ws/gateway upgrade request: API Gateway WebSockets read the JWT from ?token=. */
        fun gatewaySocketRequest(config: ServerConfig, idToken: String): Request {
            val https = config.wsGatewayUrl.replaceFirst("wss://", "https://").toHttpUrl()
            val url = https.newBuilder()
                .addQueryParameter("channel", "gateway")
                .addQueryParameter("token", idToken)
                .build()
            return Request.Builder().url(url.toString().replaceFirst("https://", "wss://")).build()
        }
    }
}
