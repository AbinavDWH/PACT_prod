package org.humanitarian.fieldapp.core.auth

import kotlinx.coroutines.test.runTest
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class CognitoAndRepositoryTest {
    private val server = MockWebServer()
    private lateinit var cognito: CognitoClient
    private var now = 1_000L

    @Before fun setUp() {
        server.start()
        cognito = CognitoClient(OkHttpClient()) { CognitoClient.Config("ap-south-1", "client123", server.url("/").toString()) }
    }

    @After fun tearDown() = server.shutdown()

    private fun tokensJson(exp: Long, refresh: Boolean = true) =
        """{"AuthenticationResult":{"IdToken":"${TestJwt.idToken(exp = exp)}","AccessToken":"acc",""" +
            (if (refresh) "\"RefreshToken\":\"ref\"," else "") + "\"ExpiresIn\":3600}}"

    @Test
    fun signInSendsUserPasswordAuthAndStoresTokens() = runTest {
        server.enqueue(MockResponse().setBody(tokensJson(exp = 5_000)))
        val store = InMemoryTokenStore()
        val repo = AuthRepository(cognito, store) { now }

        val result = repo.signIn(" abe ", "pw")

        assertTrue(result is SignInResult.Success)
        val req = server.takeRequest()
        assertEquals("AWSCognitoIdentityProviderService.InitiateAuth", req.getHeader("X-Amz-Target"))
        assertEquals("application/x-amz-json-1.1", req.getHeader("Content-Type")?.substringBefore(';'))
        val body = req.body.readUtf8()
        assertTrue(body, "\"AuthFlow\":\"USER_PASSWORD_AUTH\"" in body && "\"USERNAME\":\"abe\"" in body && "\"ClientId\":\"client123\"" in body)
        assertEquals("ref", store.load()?.refreshToken)
        assertTrue(repo.state.value is AuthState.SignedIn)
    }

    @Test
    fun newPasswordChallengeThenSuccess() = runTest {
        server.enqueue(MockResponse().setBody("""{"ChallengeName":"NEW_PASSWORD_REQUIRED","Session":"sess","ChallengeParameters":{"USER_ID_FOR_SRP":"abe-id"}}"""))
        server.enqueue(MockResponse().setBody(tokensJson(exp = 5_000)))
        val repo = AuthRepository(cognito, InMemoryTokenStore()) { now }

        val challenge = repo.signIn("abe", "temp") as SignInResult.NewPasswordRequired
        assertEquals("abe-id", challenge.username)
        assertTrue(repo.completeNewPassword(challenge, "NewPassw0rd!") is SignInResult.Success)

        server.takeRequest()
        val second = server.takeRequest()
        assertEquals("AWSCognitoIdentityProviderService.RespondToAuthChallenge", second.getHeader("X-Amz-Target"))
        assertTrue(second.body.readUtf8().contains("\"Session\":\"sess\""))
    }

    @Test
    fun wrongPasswordSurfacesCognitoErrorType() = runTest {
        server.enqueue(MockResponse().setResponseCode(400).setBody("""{"__type":"NotAuthorizedException","message":"Incorrect username or password."}"""))
        val repo = AuthRepository(cognito, InMemoryTokenStore()) { now }
        val e = runCatching { repo.signIn("abe", "bad") }.exceptionOrNull() as CognitoException
        assertEquals("NotAuthorizedException", e.type)
        assertTrue(repo.state.value is AuthState.SignedOut)
    }

    @Test
    fun validTokenIsReturnedWithoutRefresh() = runTest {
        val store = InMemoryTokenStore(AuthTokens(TestJwt.idToken(exp = 5_000), "acc", "ref"))
        val repo = AuthRepository(cognito, store) { now }
        assertEquals(store.load()!!.idToken, repo.validIdToken())
        assertEquals(0, server.requestCount)
    }

    @Test
    fun nearExpiryTokenIsRefreshedAndRefreshTokenKept() = runTest {
        server.enqueue(MockResponse().setBody(tokensJson(exp = 9_000, refresh = false)))
        val store = InMemoryTokenStore(AuthTokens(TestJwt.idToken(exp = 1_030), "acc", "ref"))
        val repo = AuthRepository(cognito, store) { now }

        val token = repo.validIdToken()

        assertEquals(9_000, JwtClaims.decode(token!!).expiresAtEpochSec)
        assertEquals("ref", store.load()!!.refreshToken)
        assertTrue(server.takeRequest().body.readUtf8().contains("REFRESH_TOKEN_AUTH"))
    }

    @Test
    fun revokedRefreshTokenSignsOut() = runTest {
        server.enqueue(MockResponse().setResponseCode(400).setBody("""{"__type":"NotAuthorizedException","message":"Refresh Token has expired"}"""))
        val store = InMemoryTokenStore(AuthTokens(TestJwt.idToken(exp = 900), "acc", "ref"))
        val repo = AuthRepository(cognito, store) { now }

        assertNull(repo.validIdToken())
        assertNull(store.load())
        assertTrue(repo.state.value is AuthState.SignedOut)
    }

    @Test
    fun offlineKeepsStillValidToken() = runTest {
        server.shutdown() // connection refused -> IOException
        val token = TestJwt.idToken(exp = 1_030) // inside refresh skew but not expired
        val repo = AuthRepository(cognito, InMemoryTokenStore(AuthTokens(token, "acc", "ref"))) { now }
        assertEquals(token, repo.validIdToken())
    }

    @Test
    fun missingClientIdIsReportedNotSent() {
        val unconfigured = CognitoClient(OkHttpClient()) { CognitoClient.Config("ap-south-1", "", server.url("/").toString()) }
        val e = assertThrows(CognitoException::class.java) { kotlinx.coroutines.runBlocking { unconfigured.signIn("a", "b") } }
        assertEquals("NotConfigured", e.type)
        assertEquals(0, server.requestCount)
    }
}
