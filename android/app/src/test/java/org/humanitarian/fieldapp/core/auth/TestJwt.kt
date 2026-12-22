package org.humanitarian.fieldapp.core.auth

import java.util.Base64

/** Unsigned test JWTs: the client never verifies signatures (the gateway does). */
object TestJwt {
    fun make(payloadJson: String): String {
        val enc = Base64.getUrlEncoder().withoutPadding()
        return enc.encodeToString("""{"alg":"none"}""".toByteArray()) + "." +
            enc.encodeToString(payloadJson.toByteArray()) + ".sig"
    }

    fun idToken(sub: String = "u-1", exp: Long, groups: String = """["field"]""", org: String? = "NGO01") = make(
        """{"sub":"$sub","cognito:username":"abe","token_use":"id","exp":$exp,"cognito:groups":$groups""" +
            (org?.let { ""","custom:org_id":"$it"""" } ?: "") + "}",
    )
}
