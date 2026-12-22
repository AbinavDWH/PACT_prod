package org.humanitarian.fieldapp.core.auth

import kotlinx.serialization.decodeFromString
import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import kotlinx.serialization.json.Json

interface TokenStore {
    fun load(): AuthTokens?
    fun save(tokens: AuthTokens)
    fun clear()
}

class InMemoryTokenStore(private var tokens: AuthTokens? = null) : TokenStore {
    override fun load() = tokens
    override fun save(tokens: AuthTokens) { this.tokens = tokens }
    override fun clear() { tokens = null }
}

/** Tokens encrypted at rest with an Android Keystore key (backups are disabled in the manifest). */
class EncryptedTokenStore(context: Context) : TokenStore {
    private val prefs: SharedPreferences = EncryptedSharedPreferences.create(
        context,
        "pact_auth",
        MasterKey.Builder(context).setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build(),
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
    )

    override fun load(): AuthTokens? = prefs.getString(KEY, null)?.let { runCatching { Json.decodeFromString<AuthTokens>(it) }.getOrNull() }

    override fun save(tokens: AuthTokens) { prefs.edit().putString(KEY, Json.encodeToString(AuthTokens.serializer(), tokens)).apply() }

    override fun clear() { prefs.edit().remove(KEY).apply() }

    private companion object { const val KEY = "tokens" }
}
