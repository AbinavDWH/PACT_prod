package org.humanitarian.fieldapp.field.map

import org.humanitarian.fieldapp.core.codec.SharedContracts
import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MapModelTest {
    private val taxonomy = SharedContracts.taxonomy

    private fun report(id: String, lat: Double?, lon: Double?) =
        SubmittedReport(id, "U1", 4, "1", "C", "2", "W", createdAt = 1, updatedAt = 1, lat = lat, lon = lon)

    @Test
    fun pinsCoverReportsMissionsAndKnownAreas() {
        val pins = MapPins.build(
            taxonomy,
            listOf(report("c1", 13.0827, 80.2707), report("old", null, null)),
            listOf(Mission("M1", "ORG1", "M:3;W:12", 13.08, 80.27, 30, "assigned", null, "sms", 1),
                Mission("M2", "ORG1", "W:1", null, null, null, "assigned", null, "sms", 1)),
        )
        val byKind = pins.groupBy { it.kind }
        assertEquals(listOf("c1"), byKind[Pin.Kind.REPORT]!!.map { it.id }) // no coordinates, no pin
        assertEquals("Your SOS: Flood / Rising Water", byKind[Pin.Kind.REPORT]!!.single().title)
        assertEquals("3 Medical Kits, 12 Water Kits · approximate location", byKind[Pin.Kind.MISSION]!!.single().detail)
        assertEquals(taxonomy.entries("locations").size, byKind[Pin.Kind.AREA]!!.size)
    }

    @Test
    fun focusesOnOwnActivityFirstThenAllAreas() {
        val withReport = MapPins.build(taxonomy, listOf(report("c1", 13.0, 80.0)), emptyList())
        val b = MapPins.initialFocus(withReport)!!
        assertTrue(b.south < 13.0 && b.north > 13.0 && b.west < 80.0 && b.east > 80.0)

        val areasOnly = MapPins.initialFocus(MapPins.build(taxonomy, emptyList(), emptyList()))!!
        assertEquals(23.28, areasOnly.north, 1e-9) // Bhopal East Flood Plain
        assertEquals(9.9252, areasOnly.south, 1e-9) // Madurai
        assertNull(MapPins.initialFocus(emptyList()))
    }

    @Test
    fun tileCountsMatchWebMercator() {
        val world = Bounds(85.0, 179.999, -85.0, -180.0)
        assertEquals(1L, OfflinePlanner.tileCount(world, 0, 0))
        assertEquals(1L + 4 + 16, OfflinePlanner.tileCount(world, 0, 2))
        // A point-sized box is one tile per zoom level.
        assertEquals(15L, OfflinePlanner.tileCount(Bounds(13.08, 80.27, 13.08, 80.27), 0, 14))
        // Across the antimeridian at zoom 1: one tile on each side.
        assertEquals(2L, OfflinePlanner.tileCount(Bounds(10.0, -170.0, 5.0, 170.0), 1, 1))
    }

    @Test
    fun aCityFitsButAStateDoesNot() {
        val chennai = Bounds(13.15, 80.30, 13.00, 80.15) // ~16 x 17 km at zoom 12
        val plan = OfflinePlanner.plan(chennai, 12.0)
        assertNotNull(plan)
        assertEquals(10 to OfflinePlanner.MAX_ZOOM, plan!!.minZoom to plan.maxZoom)
        assertTrue(plan.tiles in 1..OfflinePlanner.MAX_TILES)
        assertNull(OfflinePlanner.plan(Bounds(13.5, 80.3, 8.0, 76.2), 7.0)) // all of Tamil Nadu
    }

    @Test
    fun areaMetadataRoundTrips() {
        val meta = AreaMeta("Area 13.080, 80.270", 42, 900)
        assertEquals(meta, AreaMeta.decode(meta.encode()))
        assertNull(AreaMeta.decode("not json".toByteArray()))
        assertNull(AreaMeta.decode(null))
    }
}
