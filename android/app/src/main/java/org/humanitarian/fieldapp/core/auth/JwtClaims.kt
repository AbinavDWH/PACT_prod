package org.humanitarian.fieldapp.core.auth

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.longOrNull
import java.util.Base64

/**
 * Claims read from a Cognito ID token, for UI routing only. The client does NOT verify the
 * signature: the gateway does (services/gateway/lib/cognito_auth.py) on every request.
 */
data class JwtClaims(
    val sub: String,
    val username: String?,
    val email: String?,
    val groups: Set<String>,
    val orgId: String?,
    val expiresAtEpochSec: Long,
) {
    val roles: Set<Role> get() = groups.mapNotNull(Role::fromGroup).toSet()

    fun hasRole(role: Role) = role in roles

    fun isExpired(nowEpochSec: Long, skewSec: Long = 0) = nowEpochSec + skewSec >= expiresAtEpochSec

    companion object {
        private val json = Json { ignoreUnknownKeys = true }

        fun decode(token: String): JwtClaims {
            val parts = token.split(".")
            require(parts.size == 3) { "not a JWT" }
            val payload = String(Base64.getUrlDecoder().decode(parts[1].trimEnd('=')), Charsets.UTF_8)
            val o: JsonObject = json.parseToJsonElement(payload).jsonObject
            fun str(name: String) = (o[name] as? JsonPrimitive)?.takeIf { it.isString }?.content
            return JwtClaims(
                sub = str("sub") ?: throw IllegalArgumentException("JWT has no sub"),
                username = str("cognito:username") ?: str("username"),
                email = str("email"),
                groups = parseGroups(o["cognito:groups"]),
                orgId = str("custom:org_id")?.takeIf { it.isNotBlank() },
                expiresAtEpochSec = o["exp"]?.jsonPrimitive?.longOrNull ?: throw IllegalArgumentException("JWT has no exp"),
            )
        }

        /** Same normalisation as the backend's normalize_groups: JSON list or "[a b]" string. */
        private fun parseGroups(raw: Any?): Set<String> = when (raw) {
            is JsonArray -> raw.mapNotNull { (it as? JsonPrimitive)?.content?.trim()?.lowercase() }.filter { it.isNotEmpty() }.toSet()
            is JsonPrimitive -> raw.content.trim().removePrefix("[").removeSuffix("]")
                .split(',', ' ').map { it.trim().trim('"').lowercase() }.filter { it.isNotEmpty() }.toSet()
            else -> emptySet()
        }
    }
}
