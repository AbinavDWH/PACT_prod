package org.humanitarian.fieldapp.core.auth

import kotlinx.serialization.Serializable

/** Persisted Cognito session. Stored only in EncryptedSharedPreferences. */
@Serializable
data class AuthTokens(
    val idToken: String,
    val accessToken: String,
    val refreshToken: String,
) {
    val claims: JwtClaims get() = JwtClaims.decode(idToken)
}
