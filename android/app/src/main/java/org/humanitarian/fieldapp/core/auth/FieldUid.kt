package org.humanitarian.fieldapp.core.auth

import org.humanitarian.fieldapp.core.codec.Primitives
import java.security.MessageDigest

/**
 * The compact `uid` written into Q frames and POST /needs (CompactId: [A-Z0-9_]{1,26}).
 * A Cognito sub (UUID) does not fit, so it is derived: base36 of the first 7 bytes of
 * SHA-256(sub), always 11 characters. Stable across reinstalls, so C| ACKs still match.
 */
object FieldUid {
    fun fromSub(sub: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(sub.toByteArray(Charsets.UTF_8))
        var v = 0L
        for (i in 0 until 7) v = (v shl 8) or (digest[i].toLong() and 0xFF)
        return Primitives.base36Encode(v, 11)
    }
}
