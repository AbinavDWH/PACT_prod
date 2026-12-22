package org.humanitarian.fieldapp.core.codec

import java.math.BigDecimal
import java.math.RoundingMode
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.floor

/** Base-36, PACK10, CRC-16, GSM-7 length and HMAC tag. Mirrors services/pipeline/codec/primitives.py. */
object Primitives {
    private const val DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    private const val LAT_MAX = 180L * 100_000
    private const val LON_MAX = 360L * 100_000

    private val GSM7_BASIC: Set<Int> = (
        "@£\$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?" +
            "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
        ).codePoints().toArray().toSet()
    private val GSM7_EXTENSION: Set<Int> = "^{}\\[~]|€".codePoints().toArray().toSet()

    fun base36Encode(value: Long, width: Int = 1): String {
        require(value >= 0) { "base36 values cannot be negative" }
        var v = value
        val out = StringBuilder()
        while (v != 0L) {
            out.insert(0, DIGITS[(v % 36).toInt()])
            v /= 36
        }
        return out.toString().padStart(width, '0')
    }

    /** Strict: uppercase digits only, never signs, spaces or underscores. */
    fun base36Decode(token: String): Long {
        require(token.isNotEmpty() && token.all { it in DIGITS }) { "not base36: $token" }
        require(token.length <= 12) { "base36 token too long" }
        return token.fold(0L) { acc, ch -> acc * 36 + DIGITS.indexOf(ch) }
    }

    /** CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF) over UTF-8 bytes, as 4 uppercase hex chars. */
    fun crc16(text: String): String {
        var crc = 0xFFFF
        for (b in text.toByteArray(Charsets.UTF_8)) {
            crc = crc xor ((b.toInt() and 0xFF) shl 8)
            repeat(8) {
                crc = if (crc and 0x8000 != 0) (crc shl 1) xor 0x1021 else crc shl 1
                crc = crc and 0xFFFF
            }
        }
        return "%04X".format(crc)
    }

    /** Septets needed to send [text]. Throws IllegalArgumentException if it does not fit GSM-7. */
    fun gsm7Septets(text: String): Int {
        var total = 0
        text.codePoints().forEach { cp ->
            total += when (cp) {
                in GSM7_BASIC -> 1
                in GSM7_EXTENSION -> 2
                else -> throw IllegalArgumentException("not a GSM-7 character: U+%04X".format(cp))
            }
        }
        return total
    }

    fun isGsm7(text: String): Boolean = runCatching { gsm7Septets(text) }.isSuccess

    /** 6-character truncated HMAC-SHA256 of the frame before the HMAC field. */
    fun hmacTag(body: String, key: String): String {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(key.toByteArray(Charsets.UTF_8), "HmacSHA256"))
        val digest = mac.doFinal(body.toByteArray(Charsets.UTF_8))
        var head = 0L
        for (i in 0 until 7) head = (head shl 8) or (digest[i].toLong() and 0xFF)
        return base36Encode(head % 2_176_782_336L /* 36^6 */, 6)
    }

    /** [accuracy] is an optional accuracy_m_buckets code, e.g. "3" for 10 m. */
    fun pack10Encode(lat: Double, lon: Double, accuracy: String = "", taxonomy: Taxonomy? = null): String {
        require(lat in -90.0..90.0 && lon in -180.0..180.0) { "coordinates out of range: $lat, $lon" }
        if (accuracy.isNotEmpty()) {
            require(taxonomy == null || taxonomy.accuracyMeters(accuracy) != null) { "unknown accuracy bucket: $accuracy" }
            require(accuracy.length == 1) { "accuracy bucket must be one character" }
        }
        // floor(x + 0.5) matches the Python codec exactly (it avoids banker's rounding on ties).
        val latOffset = floor((lat + 90) * 100_000 + 0.5).toLong()
        val lonOffset = floor((lon + 180) * 100_000 + 0.5).toLong()
        return base36Encode(latOffset, 5) + base36Encode(lonOffset, 5) + accuracy
    }

    data class Pack10(val lat: Double, val lon: Double, val accuracyCode: String?)

    fun pack10Decode(token: String): Pack10 {
        require(token.length == 10 || token.length == 11) { "PACK10 needs 10 or 11 characters" }
        val latOffset = base36Decode(token.substring(0, 5))
        val lonOffset = base36Decode(token.substring(5, 10))
        require(latOffset <= LAT_MAX && lonOffset <= LON_MAX) { "PACK10 coordinates out of range" }
        return Pack10(
            lat = round5(latOffset / 100_000.0 - 90),
            lon = round5(lonOffset / 100_000.0 - 180),
            accuracyCode = if (token.length == 11) token.substring(10) else null,
        )
    }

    /** Same result as Python's round(x, 5): exact decimal value of the double, half-even. */
    internal fun round5(x: Double): Double = BigDecimal(x).setScale(5, RoundingMode.HALF_EVEN).toDouble()
}
