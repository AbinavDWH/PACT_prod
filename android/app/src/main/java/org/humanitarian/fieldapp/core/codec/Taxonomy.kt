package org.humanitarian.fieldapp.core.codec

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.util.concurrent.ConcurrentHashMap

/** One row of a coded taxonomy table (situations, urgencies, resources, ...). */
data class TaxonomyEntry(
    val code: String?,
    val key: String?,
    val label: String,
    val bit: Int?,
    val raw: JsonObject,
)

/**
 * Read-only view of shared/taxonomy.json. The app loads it from generated assets
 * (see app/build.gradle.kts copySharedContracts); JVM tests load it straight from shared/.
 */
class Taxonomy(private val root: JsonObject) {

    val version: String = root.getValue("version").jsonPrimitive.content

    fun schemaChar(kind: String): String = root.getValue("schema_char").jsonObject.getValue(kind).jsonPrimitive.content

    /** Rows in file order. */
    fun entries(table: String): List<TaxonomyEntry> = tables.getOrPut(table) {
        root.getValue(table).jsonArray.map { el ->
            val o = el.jsonObject
            TaxonomyEntry(
                code = o["code"]?.jsonPrimitive?.content,
                key = o["key"]?.jsonPrimitive?.content,
                label = o["label"]?.jsonPrimitive?.content ?: "",
                bit = o["bit"]?.jsonPrimitive?.intOrNull,
                raw = o,
            )
        }
    }

    fun byCode(table: String): Map<String, TaxonomyEntry> = codeIndex.getOrPut(table) {
        entries(table).filter { it.code != null }.associateBy { it.code!! }
    }

    /** A code -> number bucket table such as capacity_buckets. Ints stay Int, fractions are Double. */
    fun bucket(table: String, code: String): Number? =
        root.getValue(table).jsonObject[code]?.jsonPrimitive?.let(::number)

    fun accuracyMeters(code: String): Int? = bucket("accuracy_m_buckets", code)?.toInt()

    /** Smallest accuracy bucket that covers [meters], or the coarsest bucket if none does. */
    fun accuracyBucketFor(meters: Double): String {
        val buckets = root.getValue("accuracy_m_buckets").jsonObject
            .map { (code, v) -> code to v.jsonPrimitive.double }
            .sortedBy { it.second }
        return (buckets.firstOrNull { meters <= it.second } ?: buckets.last()).first
    }

    fun locationLatLon(code: String): Pair<Double, Double>? = byCode("locations")[code]?.raw?.let {
        it.getValue("lat").jsonPrimitive.double to it.getValue("lon").jsonPrimitive.double
    }

    /** Value of `estimate` for a headcount bucket. */
    fun headcountEstimate(code: String): Int? = byCode("headcounts")[code]?.raw?.get("estimate")?.jsonPrimitive?.int

    private val tables = ConcurrentHashMap<String, List<TaxonomyEntry>>()
    private val codeIndex = ConcurrentHashMap<String, Map<String, TaxonomyEntry>>()

    companion object {
        fun parse(json: String): Taxonomy = Taxonomy(Json.parseToJsonElement(json).jsonObject)

        internal fun number(p: JsonPrimitive): Number = p.intOrNull ?: p.double
    }
}
