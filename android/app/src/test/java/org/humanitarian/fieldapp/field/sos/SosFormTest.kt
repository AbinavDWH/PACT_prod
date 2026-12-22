package org.humanitarian.fieldapp.field.sos

import org.humanitarian.fieldapp.core.codec.SharedContracts
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.ResourceQuantityItem
import org.humanitarian.fieldapp.field.sos.SosForm.Missing
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SosFormTest {
    private val form = SosForm(SharedContracts.taxonomy)
    private val codec = SharedContracts.codec

    /** The q-landslide-v1-example golden vector, as picked on screen. */
    private val landslide = SosDraft(
        situation = "5", headcount = "2", injury = "2", mobility = "3", urgency = "C",
        needs = setOf("W", "M", "V"), location = SosLocation.Gps(23.25991, 77.41263, null),
    )

    @Test
    fun emptyDraftListsEveryRequiredFieldInScreenOrder() {
        assertEquals(
            listOf(Missing.SITUATION, Missing.HEADCOUNT, Missing.INJURY, Missing.MOBILITY, Missing.URGENCY, Missing.NEEDS, Missing.LOCATION),
            form.missing(SosDraft()),
        )
        assertTrue(form.missing(landslide).isEmpty())
    }

    @Test
    fun screenPicksBuildTheGoldenFrame() {
        assertEquals("Q|001|7F3K|15223C03Q0|6QR6VFBQ33|170E", codec.buildQFrame(1, "7F3K", form.toReport(landslide)))
    }

    @Test
    fun gpsAccuracyGoesIntoTheFrameBucketAndTheExactValueOverHttps() {
        val d = landslide.copy(location = SosLocation.Gps(13.0827, 80.2707, 8.0))
        val report = form.toReport(d)
        assertEquals("3", report.accuracyCode) // 10 m bucket covers 8 m
        assertEquals(10, codec.parse(codec.buildQFrame(1, "U1", report))["accuracy_m"])
        val need = form.toNeedRequest(d)
        assertEquals(Triple(13.0827, 80.2707, 8.0), Triple(need.lat, need.lon, need.accuracyM))
        assertNull(need.locationCode)
    }

    @Test
    fun areaWithoutGpsSendsTheCodeOverHttpsAndTheCentreBySms() {
        val d = landslide.copy(location = SosLocation.Area("BA"))
        val need = form.toNeedRequest(d)
        assertEquals("BA", need.locationCode)
        assertNull(need.lat)
        val decoded = codec.parse(codec.buildQFrame(1, "U1", form.toReport(d)))
        assertEquals(23.2599 to 77.4126, decoded["lat"] to decoded["lon"])
        assertNull(decoded["accuracy_m"]) // honest: an area centre has no GPS accuracy
    }

    @Test
    fun estimatesMatchThePipelineFanOut() {
        // Expected values printed by services/pipeline/codec fan_out() for the same inputs.
        val all = listOf("F", "W", "M", "T", "B", "H", "X", "V", "P", "I", "D", "E")
        fun est(head: String, vuln: Set<String>) = all.associateWith { form.estimate(it, head, vuln) }
        assertEquals(
            mapOf("F" to 6, "W" to 12, "M" to 3, "T" to 2, "B" to 9, "H" to 3, "X" to 1, "V" to 2, "P" to 1, "I" to 2, "D" to 1, "E" to 1),
            est("3", setOf("elderly", "infants")),
        )
        assertEquals(all.associateWith { if (it == "W") 2 else 1 }, est("0", emptySet()))
        assertEquals(
            mapOf("F" to 600, "W" to 1200, "M" to 300, "T" to 150, "B" to 600, "H" to 300, "X" to 1, "V" to 150, "P" to 1, "I" to 1, "D" to 1, "E" to 1),
            est("A", emptySet()),
        )
    }

    @Test
    fun needRequestKeepsTypedAmountsAndTaxonomyOrder() {
        val d = landslide.copy(
            needs = setOf("V", "M", "W"), quantities = mapOf("M" to 40), vulnerabilities = setOf("chronic", "infants"),
        )
        val need = form.toNeedRequest(d)
        assertEquals(listOf(ResourceQuantityItem("W", 6), ResourceQuantityItem("M", 40), ResourceQuantityItem("V", 1)), need.resources)
        assertEquals(listOf("infants", "chronic"), need.vulnerabilities)
        assertEquals(listOf("5", "2", "2", "3", "C"), listOf(need.situation, need.headcount, need.injury, need.mobility, need.urgency))
    }

    @Test
    fun outOfRangeAmountBlocksSending() {
        assertEquals(listOf(Missing.QUANTITY), form.missing(landslide.copy(quantities = mapOf("W" to 0))))
        assertEquals(listOf(Missing.QUANTITY), form.missing(landslide.copy(quantities = mapOf("W" to 100_000))))
        // An amount for a need that was unticked does not count.
        assertTrue(form.missing(landslide.copy(quantities = mapOf("F" to 0))).isEmpty())
    }

    @Test
    fun httpBodyHasOnlyC04Fields() {
        val body = NetworkModule.json.encodeToString(CreateNeedRequest.serializer(), form.toNeedRequest(landslide).copy(uid = "U1", seq = 7))
        val keys = Regex("\"([a-z_]+)\":").findAll(body).map { it.groupValues[1] }.toSet()
        val allowed = setOf("uid", "seq", "situation", "headcount", "injury", "mobility", "urgency", "resources", "resource",
            "quantity", "vulnerabilities", "location_code", "lat", "lon", "accuracy_m", "notes")
        assertTrue(body, allowed.containsAll(keys))
    }
}
