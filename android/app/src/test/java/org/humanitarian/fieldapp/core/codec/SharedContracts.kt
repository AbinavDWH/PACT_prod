package org.humanitarian.fieldapp.core.codec

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.jsonObject
import java.io.File
import java.math.BigDecimal

/** Loads the real contract files from shared/ (path injected by app/build.gradle.kts). */
object SharedContracts {
    val dir: File = File(
        System.getProperty("pact.sharedDir") ?: error("pact.sharedDir not set; run tests through Gradle"),
    )
    val taxonomy: Taxonomy by lazy { Taxonomy.parse(dir.resolve("taxonomy.json").readText()) }
    val golden: JsonObject by lazy { Json.parseToJsonElement(dir.resolve("golden_vectors.json").readText()).jsonObject }
    val codec: FrameCodec by lazy { FrameCodec(taxonomy) }

    /** Canonical form so JSON numbers (2, 2.0, 23.25991) compare by value, not by Kotlin type. */
    fun canon(value: Any?): Any? = when (value) {
        null, JsonNull -> null
        is JsonPrimitive -> when {
            value.isString -> value.content
            value.booleanOrNull != null -> value.booleanOrNull
            else -> BigDecimal(value.content).stripTrailingZeros().toPlainString()
        }
        is JsonArray -> value.map(::canon)
        is JsonObject -> value.mapValues { canon(it.value) }
        is JsonElement -> error("unexpected $value")
        is Number -> BigDecimal(value.toString()).stripTrailingZeros().toPlainString()
        is List<*> -> value.map(::canon)
        is Map<*, *> -> value.entries.associate { it.key.toString() to canon(it.value) }
        else -> value
    }
}
