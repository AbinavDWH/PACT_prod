package org.humanitarian.fieldapp.core.codec

/**
 * Decoded frame: the same keys and values as services/pipeline/codec parse_sms()
 * (strings, Int / Double numbers, List<String>, Map<String, Int>, or null).
 */
typealias DecodedFrame = Map<String, Any?>

/**
 * Parses and builds Q, G, N, A, S, C and M frames. A line-for-line port of
 * services/pipeline/codec/frames.py; shared/golden_vectors.json is the referee.
 */
class FrameCodec(val taxonomy: Taxonomy) {

    companion object {
        const val MAX_SEPTETS = 160

        val LAYOUTS: Map<String, List<String>> = linkedMapOf(
            "Q" to listOf("seq", "uid", "payload", "geo"),
            "G" to listOf("seq", "org_id", "payload", "geo"),
            "N" to listOf("seq", "org_id", "location", "resource", "quantity", "urgency"),
            "A" to listOf("seq", "match_id", "org_id", "resource", "quantity", "location", "eta_min"),
            "S" to listOf("seq", "match_id", "status"),
            "C" to listOf("seq", "uid", "match_id", "state", "eta_min"),
            "M" to listOf("seq", "location", "marker_type", "severity", "data"),
        )
        val ACK_STATES = listOf("OK", "DUP", "SPAM", "ACK")

        private val SEQ = Regex("(?!000\$)[0-9]{3}|[1-9][0-9]{3}")
        private val ID = Regex("[A-Z0-9_]{1,26}")
        private const val COORD = "-?[0-9]{1,3}(?:\\.[0-9]{1,6})?"
        private val COORD_PAIR = Regex("$COORD,$COORD")
        private val QUANTITY = Regex("[1-9][0-9]{0,4}")
        private val ETA_MIN = Regex("0|[1-9][0-9]{0,3}")
        private val SEVERITY = Regex("[1-9]|10")
        private val DATA_ITEM = Regex("[A-Z][1-9][0-9]{0,4}")
        private val HMAC = Regex("[0-9A-Z]{6}")

        /** Wire form of a sequence number: 001-999, then 1000-9999. */
        fun formatSeq(seq: Int): String {
            require(seq in 1..9999) { "seq must be 1-9999" }
            return if (seq < 1000) seq.toString().padStart(3, '0') else seq.toString()
        }

        fun isValidId(id: String): Boolean = ID.matches(id)
    }

    /** Any bad value inside a field. Caught and reported as BAD_FIELD(name). */
    private class Bad : RuntimeException(null, null, false, false)

    private fun check(ok: Boolean) {
        if (!ok) throw Bad()
    }

    private fun match(re: Regex, raw: String): String = raw.also { check(re.matches(it)) }

    private fun lookup(table: String, code: String): TaxonomyEntry = taxonomy.byCode(table)[code] ?: throw Bad()

    private fun key(table: String, code: String): String = lookup(table, code).key ?: throw Bad()

    private fun bits(token: String, table: String): List<String> {
        val value = runCatching { Primitives.base36Decode(token) }.getOrElse { throw Bad() }
        val entries = taxonomy.entries(table)
        check(value < (1L shl entries.size))
        return entries.filter { (value shr it.bit!!) and 1L == 1L }.map { it.code ?: it.key!! }
    }

    private fun geo(raw: String): Map<String, Any?> {
        val p = runCatching { Primitives.pack10Decode(raw) }.getOrElse { throw Bad() }
        val accuracy = p.accuracyCode?.let { taxonomy.accuracyMeters(it) ?: throw Bad() }
        return mapOf("lat" to p.lat, "lon" to p.lon, "accuracy_m" to accuracy)
    }

    private fun location(raw: String): Map<String, Any?> {
        taxonomy.locationLatLon(raw)?.let { (lat, lon) ->
            return mapOf("location_code" to raw, "lat" to lat, "lon" to lon, "accuracy_m" to null)
        }
        if (',' in raw) {
            val (lat, lon) = match(COORD_PAIR, raw).split(",").map { it.toDouble() }
            check(kotlin.math.abs(lat) <= 90 && kotlin.math.abs(lon) <= 180)
            return mapOf("location_code" to null, "lat" to lat, "lon" to lon, "accuracy_m" to null)
        }
        return mapOf("location_code" to null) + geo(raw)
    }

    private fun payloadQ(raw: String): Map<String, Any?> {
        check(raw.length == 10 && raw.substring(0, 1) == taxonomy.schemaChar("Q"))
        return mapOf(
            "situation" to key("situations", raw.substring(1, 2)),
            "headcount_estimate" to (taxonomy.headcountEstimate(raw.substring(2, 3)) ?: throw Bad()),
            "injury" to key("injuries", raw.substring(3, 4)),
            "mobility" to key("mobilities", raw.substring(4, 5)),
            "urgency" to key("urgencies", raw.substring(5, 6)),
            "needs" to bits(raw.substring(6, 9), "resources"),
            "vulnerabilities" to bits(raw.substring(9, 10), "vulnerabilities"),
        )
    }

    private fun payloadG(raw: String): Map<String, Any?> {
        check(raw.length == 9 && raw.substring(0, 1) == taxonomy.schemaChar("G"))
        return mapOf(
            "org_type" to key("org_types", raw.substring(1, 2)),
            "resources" to bits(raw.substring(2, 5), "resources"),
            "capacity" to (taxonomy.bucket("capacity_buckets", raw.substring(5, 6)) ?: throw Bad()),
            "radius_km" to (taxonomy.bucket("radius_km_buckets", raw.substring(6, 7)) ?: throw Bad()),
            "eta_hours" to (taxonomy.bucket("eta_hours_buckets", raw.substring(7, 8)) ?: throw Bad()),
            "availability" to key("availabilities", raw.substring(8, 9)),
        )
    }

    private fun data(raw: String): Map<String, Int> {
        val out = LinkedHashMap<String, Int>()
        if (raw == "-") return out
        for (item in raw.split(";")) {
            match(DATA_ITEM, item)
            val code = item.substring(0, 1)
            check(taxonomy.byCode("resources").containsKey(code) && code !in out)
            out[code] = item.substring(1).toInt()
        }
        return out
    }

    private fun field(name: String, raw: String): Any = when (name) {
        "seq" -> match(SEQ, raw)
        "uid", "org_id", "match_id" -> match(ID, raw)
        "resource" -> lookup("resources", raw).code!!
        "quantity" -> match(QUANTITY, raw).toInt()
        "eta_min" -> match(ETA_MIN, raw).toInt()
        "severity" -> match(SEVERITY, raw).toInt()
        "urgency" -> key("urgencies", raw)
        "status" -> key("statuses", raw)
        "marker_type" -> key("marker_types", raw)
        "state" -> raw.also { check(it in ACK_STATES) }
        "data" -> data(raw)
        else -> throw Bad()
    }

    private fun decodeField(kind: String, name: String, raw: String): Map<String, Any?> = when {
        name == "payload" -> if (kind == "Q") payloadQ(raw) else payloadG(raw)
        name == "geo" -> geo(raw)
        name == "location" -> location(raw)
        kind == "C" && name == "match_id" && raw == "-" -> mapOf(name to null)
        else -> mapOf(name to field(name, raw))
    }

    /**
     * Decode a frame or throw [FrameError] with the first error in the spec's order.
     *
     * Without [hmacKey], a signed frame decodes but its "hmac" value is NOT verified, so
     * callers must not treat its presence as proof of the sender.
     */
    fun parse(frame: String, hmacKey: String? = null): DecodedFrame {
        if (frame.isEmpty()) throw FrameError("EMPTY")
        val septets = runCatching { Primitives.gsm7Septets(frame) }.getOrElse { throw FrameError("NOT_GSM7") }
        if (septets > MAX_SEPTETS) throw FrameError("TOO_LONG")
        val parts = frame.split("|")
        val kind = parts[0]
        val fields = parts.drop(1)
        val layout = LAYOUTS[kind] ?: throw FrameError("UNKNOWN_TYPE")
        if (fields.size - 1 != layout.size && fields.size - 1 != layout.size + 1) throw FrameError("FIELD_COUNT")
        val cut = frame.lastIndexOf('|')
        val body = frame.substring(0, cut)
        if (frame.substring(cut + 1) != Primitives.crc16(body)) throw FrameError("BAD_CRC")

        val decoded = LinkedHashMap<String, Any?>()
        decoded["type"] = kind
        for ((name, raw) in layout.zip(fields)) {
            try {
                decoded.putAll(decodeField(kind, name, raw))
            } catch (_: Bad) {
                throw FrameError("BAD_FIELD", name)
            } catch (_: IllegalArgumentException) {
                throw FrameError("BAD_FIELD", name)
            }
        }

        if (fields.size - 1 > layout.size) {
            val signedCut = body.lastIndexOf('|')
            val signed = body.substring(0, signedCut)
            val tag = body.substring(signedCut + 1)
            if (!HMAC.matches(tag) || (hmacKey != null && !constantTimeEquals(tag, Primitives.hmacTag(signed, hmacKey)))) {
                throw FrameError("BAD_HMAC", "hmac")
            }
            decoded["hmac"] = tag
        }
        return decoded
    }

    /** Join raw wire fields, sign if a key is given, add the CRC and check the result. */
    fun build(kind: String, vararg fields: Any, hmacKey: String? = null): String {
        var body = (listOf(kind) + fields.map { it.toString() }).joinToString("|")
        if (hmacKey != null) body += "|" + Primitives.hmacTag(body, hmacKey)
        val frame = "$body|${Primitives.crc16(body)}"
        parse(frame, hmacKey)
        return frame
    }

    /**
     * Citizen SOS. Codes are taxonomy codes (situation "5", urgency "C", ...),
     * [needs] are resource codes ("W", "M") and [vulnerabilities] are vulnerability keys.
     */
    fun buildQFrame(seq: Int, uid: String, report: SosReport, hmacKey: String? = null): String {
        val needBits = report.needs.fold(0L) { acc, code ->
            val bit = taxonomy.byCode("resources")[code]?.bit ?: throw FrameError("BAD_FIELD", "payload")
            acc or (1L shl bit)
        }
        val vulnBits = report.vulnerabilities.fold(0L) { acc, k ->
            val bit = taxonomy.entries("vulnerabilities").firstOrNull { it.key == k }?.bit
                ?: throw FrameError("BAD_FIELD", "payload")
            acc or (1L shl bit)
        }
        val payload = taxonomy.schemaChar("Q") + report.situation + report.headcount + report.injury +
            report.mobility + report.urgency + Primitives.base36Encode(needBits, 3) +
            Primitives.base36Encode(vulnBits, 1)
        val geo = try {
            Primitives.pack10Encode(report.lat, report.lon, report.accuracyCode, taxonomy)
        } catch (_: IllegalArgumentException) {
            throw FrameError("BAD_FIELD", "geo")
        }
        return build("Q", formatSeq(seq), uid, payload, geo, hmacKey = hmacKey)
    }

    /** Delivery status update for a match. [statusCode] is a taxonomy statuses code ("2" = in_transit). */
    fun buildSFrame(seq: Int, matchId: String, statusCode: String, hmacKey: String? = null): String =
        build("S", formatSeq(seq), matchId, statusCode, hmacKey = hmacKey)

    private fun constantTimeEquals(a: String, b: String): Boolean =
        java.security.MessageDigest.isEqual(a.toByteArray(Charsets.UTF_8), b.toByteArray(Charsets.UTF_8))
}

/** Everything a field user picks on the SOS screen, as taxonomy codes. */
data class SosReport(
    val situation: String,
    val headcount: String,
    val injury: String,
    val mobility: String,
    val urgency: String,
    val needs: Set<String>,
    val vulnerabilities: Set<String>,
    val lat: Double,
    val lon: Double,
    /** Optional accuracy_m_buckets code; empty when GPS accuracy is unknown. */
    val accuracyCode: String = "",
)
