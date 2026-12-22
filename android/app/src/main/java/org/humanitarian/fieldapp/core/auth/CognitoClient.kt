package org.humanitarian.fieldapp.core.auth

import kotlinx.serialization.encodeToString
import kotlinx.serialization.decodeFromString
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException

/** Outcome of a sign-in step. */
sealed interface SignInResult {
    data class Success(val tokens: AuthTokens) : SignInResult

    /** Admin-created users must set a new password on first sign-in. */
    data class NewPasswordRequired(val username: String, val session: String) : SignInResult
}

/** A Cognito error such as NotAuthorizedException, with Cognito's message. */
class CognitoException(val type: String, message: String) : IOException("$type: $message")

/**
 * Minimal Cognito User Pools client over plain HTTPS (USER_PASSWORD_AUTH, NEW_PASSWORD_REQUIRED,
 * REFRESH_TOKEN_AUTH). The pool client has no secret, so no AWS credentials or SDK are needed.
 */
class CognitoClient(
    private val http: OkHttpClient,
    private val config: () -> Config,
) {
    /** [endpoint] is overridable for tests; normally derived from the region. */
    data class Config(val region: String, val clientId: String, val endpoint: String = "https://cognito-idp.$region.amazonaws.com/")

    private val json = Json { ignoreUnknownKeys = true; explicitNulls = false }

    suspend fun signIn(username: String, password: String): SignInResult {
        val res = call(
            "InitiateAuth",
            InitiateAuthRequest("USER_PASSWORD_AUTH", config().clientId, mapOf("USERNAME" to username, "PASSWORD" to password)),
        )
        return toResult(username, res)
    }

    suspend fun completeNewPassword(username: String, newPassword: String, session: String): SignInResult {
        val res = call(
            "RespondToAuthChallenge",
            ChallengeRequest("NEW_PASSWORD_REQUIRED", config().clientId, session, mapOf("USERNAME" to username, "NEW_PASSWORD" to newPassword)),
        )
        return toResult(username, res)
    }

    /** Cognito does not rotate the refresh token here, so the old one is kept. */
    suspend fun refresh(refreshToken: String): AuthTokens {
        val res = call("InitiateAuth", InitiateAuthRequest("REFRESH_TOKEN_AUTH", config().clientId, mapOf("REFRESH_TOKEN" to refreshToken)))
        val r = res.result ?: throw CognitoException("InvalidResponse", "no AuthenticationResult on refresh")
        return AuthTokens(
            idToken = r.idToken ?: throw CognitoException("InvalidResponse", "no IdToken"),
            accessToken = r.accessToken ?: throw CognitoException("InvalidResponse", "no AccessToken"),
            refreshToken = r.refreshToken ?: refreshToken,
        )
    }

    private fun toResult(username: String, res: AuthResponse): SignInResult {
        res.result?.let { r ->
            return SignInResult.Success(
                AuthTokens(
                    idToken = r.idToken ?: throw CognitoException("InvalidResponse", "no IdToken"),
                    accessToken = r.accessToken ?: throw CognitoException("InvalidResponse", "no AccessToken"),
                    refreshToken = r.refreshToken ?: throw CognitoException("InvalidResponse", "no RefreshToken"),
                ),
            )
        }
        if (res.challengeName == "NEW_PASSWORD_REQUIRED" && res.session != null) {
            return SignInResult.NewPasswordRequired(res.challengeParameters?.get("USER_ID_FOR_SRP") ?: username, res.session)
        }
        throw CognitoException("UnsupportedChallenge", res.challengeName ?: "no result")
    }

    private suspend inline fun <reified T> call(target: String, body: T): AuthResponse = withContext(Dispatchers.IO) {
        val cfg = config()
        if (cfg.clientId.isBlank()) throw CognitoException("NotConfigured", "Cognito client ID is not set (Server settings)")
        val request = Request.Builder()
            .url(cfg.endpoint)
            .header("X-Amz-Target", "AWSCognitoIdentityProviderService.$target")
            .post(json.encodeToString(body).toRequestBody(AMZ_JSON))
            .build()
        http.newCall(request).execute().use { resp ->
            val text = resp.body?.string().orEmpty()
            if (!resp.isSuccessful) {
                val err = runCatching { json.decodeFromString<CognitoError>(text) }.getOrNull()
                throw CognitoException(err?.type?.substringAfterLast('#') ?: "HTTP${resp.code}", err?.message ?: "sign-in failed")
            }
            json.decodeFromString<AuthResponse>(text)
        }
    }

    @Serializable
    private data class InitiateAuthRequest(
        @SerialName("AuthFlow") val authFlow: String,
        @SerialName("ClientId") val clientId: String,
        @SerialName("AuthParameters") val params: Map<String, String>,
    )

    @Serializable
    private data class ChallengeRequest(
        @SerialName("ChallengeName") val challengeName: String,
        @SerialName("ClientId") val clientId: String,
        @SerialName("Session") val session: String,
        @SerialName("ChallengeResponses") val responses: Map<String, String>,
    )

    @Serializable
    private data class AuthResponse(
        @SerialName("AuthenticationResult") val result: AuthResult? = null,
        @SerialName("ChallengeName") val challengeName: String? = null,
        @SerialName("Session") val session: String? = null,
        @SerialName("ChallengeParameters") val challengeParameters: Map<String, String>? = null,
    )

    @Serializable
    private data class AuthResult(
        @SerialName("IdToken") val idToken: String? = null,
        @SerialName("AccessToken") val accessToken: String? = null,
        @SerialName("RefreshToken") val refreshToken: String? = null,
    )

    @Serializable
    private data class CognitoError(
        @SerialName("__type") val type: String? = null,
        @SerialName("message") val message: String? = null,
    )

    private companion object {
        val AMZ_JSON = "application/x-amz-json-1.1".toMediaType()
    }
}
