package org.humanitarian.fieldapp.field.map

import kotlinx.serialization.Serializable
import org.humanitarian.fieldapp.core.codec.Taxonomy
import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.field.ack.Missions
import kotlin.math.PI
import kotlin.math.floor
import kotlin.math.ln
import kotlin.math.tan

/** One dot on the offline map. Everything comes from Room, so the map works with no signal. */
data class Pin(val kind: Kind, val id: String, val lat: Double, val lon: Double, val title: String, val detail: String) {
    enum class Kind { REPORT, MISSION, AREA }
}

/** Plain bounds, so the planning code needs no MapLibre classes (and runs in JVM tests). */
data class Bounds(val north: Double, val east: Double, val south: Double, val west: Double) {
    init {
        require(north >= south) { "north below south" }
    }
}

object MapPins {
    /**
     * Own reports (where they were sent from), provider missions (the server's rounded
     * location, never the exact one) and the taxonomy's known areas.
     */
    fun build(taxonomy: Taxonomy, reports: List<SubmittedReport>, missions: List<Mission>): List<Pin> = buildList {
        reports.forEach { r ->
            if (r.lat == null || r.lon == null) return@forEach
            val situation = taxonomy.byCode("situations")[r.situation]?.label ?: r.situation
            val urgency = taxonomy.byCode("urgencies")[r.urgency]?.label ?: r.urgency
            add(Pin(Pin.Kind.REPORT, r.clientId, r.lat, r.lon, "Your SOS: $situation", "Urgency $urgency · report #${r.seq}"))
        }
        missions.forEach { m ->
            if (m.lat == null || m.lon == null) return@forEach
            val items = Missions.parseItems(m.items).entries.joinToString(", ") { (code, qty) ->
                "$qty ${taxonomy.byCode("resources")[code]?.label ?: code}"
            }
            add(Pin(Pin.Kind.MISSION, m.matchId, m.lat, m.lon, "Mission ${m.matchId}", "$items · approximate location"))
        }
        taxonomy.entries("locations").forEach { a ->
            val (lat, lon) = taxonomy.locationLatLon(a.code ?: return@forEach) ?: return@forEach
            add(Pin(Pin.Kind.AREA, a.code, lat, lon, a.label, "Known area ${a.code}"))
        }
    }

    /** Where to look first: the newest own report or mission, else all known areas. */
    fun initialFocus(pins: List<Pin>): Bounds? {
        val first = pins.firstOrNull { it.kind != Pin.Kind.AREA }
        if (first != null) return Bounds(first.lat + 0.05, first.lon + 0.05, first.lat - 0.05, first.lon - 0.05)
        val areas = pins.filter { it.kind == Pin.Kind.AREA }.ifEmpty { return null }
        return Bounds(areas.maxOf { it.lat }, areas.maxOf { it.lon }, areas.minOf { it.lat }, areas.minOf { it.lon })
    }
}

/** What "Download this area" will fetch. */
data class DownloadPlan(val bounds: Bounds, val minZoom: Int, val maxZoom: Int, val tiles: Long)

object OfflinePlanner {
    /** Street level for typical vector tiles (they overzoom fine past this). */
    const val MAX_ZOOM = 14

    /** About 100-300 MB of vector tiles; more needs the user to zoom in first. */
    const val MAX_TILES = 12_000L

    /**
     * Plan a download of what is on screen: from a little wider than the current zoom down to
     * street level. Returns null when the area is too big, so the user is asked to zoom in.
     */
    fun plan(visible: Bounds, currentZoom: Double): DownloadPlan? {
        val minZoom = (floor(currentZoom).toInt() - 2).coerceIn(0, MAX_ZOOM)
        val tiles = tileCount(visible, minZoom, MAX_ZOOM)
        return if (tiles > MAX_TILES) null else DownloadPlan(visible, minZoom, MAX_ZOOM, tiles)
    }

    /** Web-Mercator tiles covering [b] from [minZoom] to [maxZoom] inclusive. */
    fun tileCount(b: Bounds, minZoom: Int, maxZoom: Int): Long = (minZoom..maxZoom).sumOf { z ->
        val n = 1L shl z
        fun x(lon: Double) = floor((lon + 180.0) / 360.0 * n).toLong().coerceIn(0, n - 1)
        fun y(lat: Double): Long {
            val l = Math.toRadians(lat.coerceIn(-MAX_LAT, MAX_LAT))
            return floor((1.0 - ln(tan(l) + 1.0 / kotlin.math.cos(l)) / PI) / 2.0 * n).toLong().coerceIn(0, n - 1)
        }
        // A box crossing the antimeridian (west > east) wraps around.
        val xs = if (b.west <= b.east) x(b.east) - x(b.west) + 1 else (n - x(b.west)) + x(b.east) + 1
        val ys = y(b.south) - y(b.north) + 1
        xs * ys
    }

    private const val MAX_LAT = 85.05112878
}

/** Stored with each MapLibre offline region so the list can show a name and date. */
@Serializable
data class AreaMeta(val name: String, val createdAt: Long, val tiles: Long) {
    fun encode(): ByteArray = NetworkModule.json.encodeToString(serializer(), this).toByteArray(Charsets.UTF_8)

    companion object {
        fun decode(bytes: ByteArray?): AreaMeta? = bytes?.let {
            runCatching { NetworkModule.json.decodeFromString(serializer(), it.toString(Charsets.UTF_8)) }.getOrNull()
        }
    }
}
