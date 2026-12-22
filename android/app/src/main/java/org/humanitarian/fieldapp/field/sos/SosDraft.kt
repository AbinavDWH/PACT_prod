package org.humanitarian.fieldapp.field.sos

import org.humanitarian.fieldapp.core.codec.SosReport
import org.humanitarian.fieldapp.core.codec.Taxonomy
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.core.network.ResourceQuantityItem
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.math.ceil

/** Where the report is. A GPS fix wins; a known area is the fallback when there is none. */
sealed interface SosLocation {
    data class Gps(val lat: Double, val lon: Double, val accuracyM: Double?) : SosLocation

    /** A taxonomy `locations` code such as "RA". */
    data class Area(val code: String) : SosLocation
}

/**
 * Everything picked on the SOS screen, as taxonomy codes. Needs are resource codes,
 * vulnerabilities are keys (the same split as [SosReport] and C-04).
 * [quantities] holds only amounts the user changed; the rest use [SosForm.estimate].
 */
data class SosDraft(
    val situation: String? = null,
    val headcount: String? = null,
    val injury: String? = null,
    val mobility: String? = null,
    val urgency: String? = null,
    val needs: Set<String> = emptySet(),
    val vulnerabilities: Set<String> = emptySet(),
    val quantities: Map<String, Int> = emptyMap(),
    val location: SosLocation? = null,
)

/** Turns a [SosDraft] into the Q frame input and the POST /needs body, which must describe the same report. */
class SosForm(private val taxonomy: Taxonomy) {

    enum class Missing { SITUATION, HEADCOUNT, INJURY, MOBILITY, URGENCY, NEEDS, LOCATION, QUANTITY }

    /** Fields still to fill, in screen order. Empty means the report can be sent. */
    fun missing(d: SosDraft): List<Missing> = buildList {
        if (d.situation == null) add(Missing.SITUATION)
        if (d.headcount == null) add(Missing.HEADCOUNT)
        if (d.injury == null) add(Missing.INJURY)
        if (d.mobility == null) add(Missing.MOBILITY)
        if (d.urgency == null) add(Missing.URGENCY)
        // C-04 needs at least one resource line, so an SOS always asks for something.
        if (d.needs.isEmpty()) add(Missing.NEEDS)
        if (d.needs.any { d.quantities[it]?.let { q -> q !in 1..MAX_QUANTITY } == true }) add(Missing.QUANTITY)
        if (d.location == null) add(Missing.LOCATION)
    }

    /**
     * Same estimate the pipeline makes for an SMS (services/pipeline/codec/fanout.py
     * _estimate), so the number shown is what a volunteer-relayed report would ask for.
     */
    fun estimate(resource: String, headcount: String?, vulnerabilities: Set<String>): Int {
        val rule = taxonomy.byCode("resources")[resource]?.raw?.get("fanout") as? JsonObject ?: return 1
        val people = headcount?.let(taxonomy::headcountEstimate) ?: 1
        val extra = rule["if_vulnerable"] as? JsonObject
        val factor = if (extra != null && str(extra, "key") in vulnerabilities) num(extra, "multiplier") else 1.0
        return if (str(rule, "mode") == "fixed") {
            (num(rule, "quantity") * factor).toInt()
        } else {
            maxOf(num(rule, "min").toInt(), ceil(people * num(rule, "ratio") * factor).toInt())
        }
    }

    fun quantity(d: SosDraft, resource: String): Int = d.quantities[resource] ?: estimate(resource, d.headcount, d.vulnerabilities)

    /** Q frame input. With an area and no GPS, the area's centre is sent and accuracy is left unknown. */
    fun toReport(d: SosDraft): SosReport {
        check(missing(d).isEmpty()) { "draft is incomplete: ${missing(d)}" }
        val (lat, lon, accuracyCode) = when (val l = d.location!!) {
            is SosLocation.Gps -> Triple(l.lat, l.lon, l.accuracyM?.let(taxonomy::accuracyBucketFor) ?: "")
            is SosLocation.Area -> taxonomy.locationLatLon(l.code)?.let { Triple(it.first, it.second, "") }
                ?: throw IllegalArgumentException("unknown area ${l.code}")
        }
        return SosReport(
            situation = d.situation!!, headcount = d.headcount!!, injury = d.injury!!, mobility = d.mobility!!,
            urgency = d.urgency!!, needs = d.needs, vulnerabilities = d.vulnerabilities,
            lat = lat, lon = lon, accuracyCode = accuracyCode,
        )
    }

    /** POST /needs body; uid and seq are filled in by FieldSendChain. */
    fun toNeedRequest(d: SosDraft): CreateNeedRequest {
        check(missing(d).isEmpty()) { "draft is incomplete: ${missing(d)}" }
        val order = taxonomy.entries("resources").mapNotNull { it.code }
        val gps = d.location as? SosLocation.Gps
        return CreateNeedRequest(
            uid = "", situation = d.situation!!, headcount = d.headcount!!, injury = d.injury!!,
            mobility = d.mobility!!, urgency = d.urgency!!,
            resources = order.filter { it in d.needs }.map { ResourceQuantityItem(it, quantity(d, it)) },
            vulnerabilities = taxonomy.entries("vulnerabilities").mapNotNull { it.key }.filter { it in d.vulnerabilities },
            locationCode = (d.location as? SosLocation.Area)?.code,
            lat = gps?.lat, lon = gps?.lon, accuracyM = gps?.accuracyM,
        )
    }

    private fun str(o: JsonObject, k: String) =
        (o[k] as? JsonPrimitive)?.content

    private fun num(o: JsonObject, k: String) =
        (o[k] as? JsonPrimitive)?.content?.toDouble() ?: 0.0

    companion object { const val MAX_QUANTITY = 99_999 }
}
