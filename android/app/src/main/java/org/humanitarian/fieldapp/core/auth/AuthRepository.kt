package org.humanitarian.fieldapp.core.auth

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

sealed interface AuthState {
    data object SignedOut : AuthState
    data class SignedIn(val claims: JwtClaims) : AuthState
}

/** Owns the Cognito session: sign-in, silent refresh and sign-out. */
class AuthRepository(
    private val cognito: CognitoClient,
    private val store: TokenStore,
    private val nowEpochSec: () -> Long = { System.currentTimeMillis() / 1000 },
) {
    private val refreshLock = Mutex()
    private val _state = MutableStateFlow(initialState())
    val state: StateFlow<AuthState> = _state.asStateFlow()

    private fun initialState(): AuthState =
        store.load()?.let { t -> runCatching { AuthState.SignedIn(t.claims) }.getOrNull() } ?: AuthState.SignedOut

    suspend fun signIn(username: String, password: String): SignInResult =
        cognito.signIn(username.trim(), password).also(::persistIfSuccess)

    suspend fun completeNewPassword(challenge: SignInResult.NewPasswordRequired, newPassword: String): SignInResult =
        cognito.completeNewPassword(challenge.username, newPassword, challenge.session).also(::persistIfSuccess)

    /**
     * A non-expired ID token, refreshing first if it expires within [SKEW_SEC].
     * Returns null when signed out or when the refresh token was rejected.
     */
    suspend fun validIdToken(forceRefresh: Boolean = false): String? = refreshLock.withLock {
        val current = store.load() ?: return null
        if (!forceRefresh && !current.claims.isExpired(nowEpochSec(), SKEW_SEC)) return current.idToken
        try {
            val refreshed = cognito.refresh(current.refreshToken)
            save(refreshed)
            refreshed.idToken
        } catch (e: CognitoException) {
            if (e.type == "NotAuthorizedException") signOut()
            null
        } catch (_: java.io.IOException) {
            // Offline: keep using the current token while it is still strictly valid.
            if (!current.claims.isExpired(nowEpochSec())) current.idToken else null
        }
    }

    fun signOut() {
        store.clear()
        _state.value = AuthState.SignedOut
    }

    private fun persistIfSuccess(result: SignInResult) {
        if (result is SignInResult.Success) save(result.tokens)
    }

    private fun save(tokens: AuthTokens) {
        store.save(tokens)
        _state.value = AuthState.SignedIn(tokens.claims)
    }

    private companion object { const val SKEW_SEC = 60L }
}
