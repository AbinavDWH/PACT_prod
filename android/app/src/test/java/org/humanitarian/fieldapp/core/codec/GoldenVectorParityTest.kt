package org.humanitarian.fieldapp.core.codec

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.humanitarian.fieldapp.core.codec.SharedContracts.canon
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test

/**
 * INT-01: the Kotlin codec must agree with shared/golden_vectors.json exactly as the
 * Python codec does (services/pipeline/tests/test_codec.py::test_golden_vector).
 */
class GoldenVectorParityTest {
    private val gold = SharedContracts.golden
    private val key = gold.getValue("test_hmac_key").jsonPrimitive.content
    private val vectors = gold.getValue("vectors").jsonArray.map { it.jsonObject }
    private val codec = SharedContracts.codec

    private val JsonObject.id get() = getValue("id").jsonPrimitive.content
    private val JsonObject.frame get() = getValue("frame").jsonPrimitive.content

    @Test
    fun taxonomyVersionMatchesGoldenVectors() {
        assertEquals(gold.getValue("taxonomy_version").jsonPrimitive.content, SharedContracts.taxonomy.version)
    }

    @Test
    fun everyValidVectorDecodesExactly() {
        val failures = mutableListOf<String>()
        for (v in vectors.filter { it.getValue("valid").jsonPrimitive.boolean }) {
            try {
                val decoded = codec.parse(v.frame, key)
                if (canon(decoded) != canon(v.getValue("decoded"))) {
                    failures += "${v.id}: got ${canon(decoded)}\n   want ${canon(v.getValue("decoded"))}"
                }
                val septets = Primitives.gsm7Septets(v.frame)
                if (septets != v.getValue("septets").jsonPrimitive.int) failures += "${v.id}: septets $septets"
            } catch (e: FrameError) {
                failures += "${v.id}: unexpected ${e.message}"
            }
        }
        assertTrue(failures.joinToString("\n"), failures.isEmpty())
    }

    @Test
    fun everyInvalidVectorFailsWithTheStatedError() {
        val failures = mutableListOf<String>()
        for (v in vectors.filterNot { it.getValue("valid").jsonPrimitive.boolean }) {
            val want = v.getValue("error").jsonPrimitive.content to v["field"]?.jsonPrimitive?.content
            try {
                codec.parse(v.frame, key)
                failures += "${v.id}: parsed but expected $want"
            } catch (e: FrameError) {
                if (e.code to e.field != want) failures += "${v.id}: got ${e.code}/${e.field}, want $want"
            }
        }
        assertTrue(failures.joinToString("\n"), failures.isEmpty())
    }

    @Test
    fun validVectorsRebuildByteForByte() {
        // Rebuilding from the raw wire fields must reproduce the CRC (and HMAC tag) exactly.
        for (v in vectors.filter { it.getValue("valid").jsonPrimitive.boolean }) {
            val parts = v.frame.split("|")
            val signed = v.getValue("decoded").jsonObject.containsKey("hmac")
            val fields = parts.subList(1, parts.size - if (signed) 2 else 1).toTypedArray()
            val rebuilt = codec.build(parts[0], *fields, hmacKey = if (signed) key else null)
            assertEquals(v.id, v.frame, rebuilt)
        }
    }

    @Test
    fun hmacIsOnlyEnforcedWhenAKeyIsGiven() {
        val forged = vectors.first { it.id == "bad-hmac-forged" }.frame
        assertEquals("AAAAAA", codec.parse(forged)["hmac"])
        try {
            codec.parse(forged, key); fail("forged HMAC accepted")
        } catch (e: FrameError) {
            assertEquals("BAD_HMAC", e.code)
        }
    }

    @Test
    fun constantsMatchSpec() {
        val spec = gold.getValue("spec").jsonObject
        val layouts = spec.getValue("layouts").jsonObject.mapValues { (_, l) -> l.jsonArray.map { it.jsonPrimitive.content } }
        assertEquals(layouts, FrameCodec.LAYOUTS)
        assertEquals(spec.getValue("fields").jsonObject.getValue("state").jsonArray.map { it.jsonPrimitive.content }, FrameCodec.ACK_STATES)
        assertEquals(spec.getValue("max_septets").jsonPrimitive.int, FrameCodec.MAX_SEPTETS)
    }
}
