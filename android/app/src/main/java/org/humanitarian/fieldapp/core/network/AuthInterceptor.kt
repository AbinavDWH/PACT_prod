package org.humanitarian.fieldapp.core.network

import kotlinx.coroutines.runBlocking
import okhttp3.Authenticator
import okhttp3.Interceptor
import okhttp3.Request
import okhttp3.Response
import okhttp3.Route

/** Supplies a Cognito ID token; implemented by AuthRepository.validIdToken. */
fun interface TokenProvider {
    suspend fun idToken(forceRefresh: Boolean): String?
}

/** Adds "Authorization: Bearer <id token>" to every API call. */
class AuthInterceptor(private val tokens: TokenProvider) : Interceptor {
    override fun intercept(chain: Interceptor.Chain): Response {
        val token = runBlocking { tokens.idToken(false) }
        val request = if (token != null) chain.request().withBearer(token) else chain.request()
        return chain.proceed(request)
    }
}

/** On 401, refresh once and retry; give up if the retry is also rejected. */
class TokenRefreshAuthenticator(private val tokens: TokenProvider) : Authenticator {
    override fun authenticate(route: Route?, response: Response): Request? {
        if (response.priorResponse != null) return null
        val fresh = runBlocking { tokens.idToken(true) } ?: return null
        return response.request.withBearer(fresh)
    }
}

internal fun Request.withBearer(token: String): Request =
    newBuilder().header("Authorization", "Bearer $token").build()
