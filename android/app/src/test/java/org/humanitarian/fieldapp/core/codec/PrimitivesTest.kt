package org.humanitarian.fieldapp.core.codec

import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class PrimitivesTest {
    private val p = SharedContracts.golden.getValue("primitives").jsonObject
    private fun cases(name: String) = p.getValue(name).jsonArray.map { it.jsonObject }

    @Test
    fun base36() = cases("base36").forEach {
        val encoded = it.getValue("encoded").jsonPrimitive.content
        val value = it.getValue("value").jsonPrimitive.long
        assertEquals(encoded, Primitives.base36Encode(value, it.getValue("width").jsonPrimitive.int))
        assertEquals(value, Primitives.base36Decode(encoded))
    }

    @Test
    fun base36DecodeIsStrict() = listOf("", "a", " 1", "+1", "1_0", "-1").forEach {
        assertThrows(IllegalArgumentException::class.java) { Primitives.base36Decode(it) }
    }

    @Test
    fun crc16() = cases("crc16").forEach {
        assertEquals(it.getValue("crc").jsonPrimitive.content, Primitives.crc16(it.getValue("text").jsonPrimitive.content))
    }

    @Test
    fun pack10() = cases("pack10").forEach {
        val lat = it.getValue("lat").jsonPrimitive.double
        val lon = it.getValue("lon").jsonPrimitive.double
        val encoded = it.getValue("encoded").jsonPrimitive.content
        assertEquals(encoded, Primitives.pack10Encode(lat, lon))
        val decoded = Primitives.pack10Decode(encoded)
        assertEquals(lat, decoded.lat, 0.0)
        assertEquals(lon, decoded.lon, 0.0)
        assertNull(decoded.accuracyCode)
    }

    @Test
    fun pack10RejectsBadCoordinates() = listOf(90.1 to 0.0, 0.0 to -180.1, Double.NaN to 0.0).forEach { (lat, lon) ->
        assertThrows(IllegalArgumentException::class.java) { Primitives.pack10Encode(lat, lon) }
    }

    @Test
    fun gsm7() = cases("gsm7").forEach {
        assertEquals(it.getValue("septets").jsonPrimitive.int, Primitives.gsm7Septets(it.getValue("text").jsonPrimitive.content))
    }

    @Test
    fun gsm7RejectsDevanagariAndEmoji() {
        assertFalse(Primitives.isGsm7("३००"))
        assertFalse(Primitives.isGsm7("SOS 🆘"))
    }
}
