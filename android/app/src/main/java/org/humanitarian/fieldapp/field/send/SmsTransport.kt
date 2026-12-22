package org.humanitarian.fieldapp.field.send

/** Result of handing one SMS to the radio. */
sealed interface SmsResult {
    /** Accepted by the network (or outcome unknown after a timeout; treated as possibly delivered). */
    data object Sent : SmsResult

    /** No signal / airplane mode: every volunteer would fail the same way, so wait and retry. */
    data object NoService : SmsResult

    /** SEND_SMS not granted. */
    data object NoPermission : SmsResult

    /** This send failed; the next volunteer may still work. */
    data class Failed(val reason: String) : SmsResult
}

fun interface SmsTransport {
    suspend fun send(phoneE164: String, text: String): SmsResult
}
