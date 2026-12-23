package org.humanitarian.fieldapp.relay

/**
 * ABE-11 filter for SMS reaching a relay phone. Only field frames the server accepts on
 * POST /sms/inbound are kept: Q| (SOS), S| (status) and N| (need), ending in a 4-hex CRC-16
 * (InboundSmsRequest.frame in shared/openapi_gateway.yaml). G| offers are rejected by the
 * server (providers use POST /offers), and every other SMS is personal and is left alone.
 */
object RelayInbound {
    data class Accepted(val frame: String, val senderE164: String)

    private val FRAME = Regex("^[QSN]\\|.+\\|[0-9A-F]{4}$")
    private const val MAX_FRAME_CHARS = 160
    private val INDIA_WITH_COUNTRY = Regex("91[6-9][0-9]{9}")

    fun accept(sender: String?, body: String?): Accepted? {
        val frame = body?.trim() ?: return null
        if (frame.length > MAX_FRAME_CHARS || !FRAME.matches(frame)) return null
        val phone = normalizeSender(sender) ?: return null
        return Accepted(frame, phone)
    }

    /**
     * The sender as E.164, so the server's salted sender_hash (and its dedupe) is the same
     * whatever format the network delivered. Alphanumeric senders (e.g. "VM-BANK") give null.
     */
    fun normalizeSender(sender: String?): String? {
        val raw = sender?.trim().orEmpty()
        if (raw.isEmpty() || raw.any { it.isLetter() }) return null
        val digits = raw.filter { it == '+' || it.isDigit() }
        val candidate = if (INDIA_WITH_COUNTRY.matches(digits)) "+$digits" else digits
        return runCatching { RelayGate.normalizeRelayPhone(candidate) }.getOrNull()
    }
}
