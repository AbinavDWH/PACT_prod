package org.humanitarian.fieldapp.field.map

import android.os.Bundle
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import org.maplibre.android.MapLibre
import org.maplibre.android.camera.CameraUpdateFactory
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.maps.MapLibreMap
import org.maplibre.android.maps.MapView
import org.maplibre.android.maps.Style
import org.maplibre.android.style.layers.CircleLayer
import org.maplibre.android.style.layers.PropertyFactory.circleColor
import org.maplibre.android.style.layers.PropertyFactory.circleRadius
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeColor
import org.maplibre.android.style.layers.PropertyFactory.circleStrokeWidth
import org.maplibre.android.style.sources.GeoJsonSource
import org.maplibre.geojson.Feature
import org.maplibre.geojson.FeatureCollection
import org.maplibre.geojson.Point

/** ABE-08: map of own reports, missions and known areas, with areas saved for offline use. */
@Composable
fun MapScreen(vm: MapViewModel, onBack: () -> Unit) {
    val state by vm.state.collectAsState()
    val context = LocalContext.current
    val lifecycle = LocalLifecycleOwner.current.lifecycle
    var map by remember { mutableStateOf<MapLibreMap?>(null) }
    var style by remember { mutableStateOf<Style?>(null) }
    var centred by remember { mutableStateOf(false) }

    val mapView = remember {
        MapLibre.getInstance(context.applicationContext)
        MapView(context).apply { onCreate(Bundle()) }
    }

    // MapView needs the Activity lifecycle forwarded, and must be destroyed with the screen.
    DisposableEffect(lifecycle) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_START -> mapView.onStart()
                Lifecycle.Event.ON_RESUME -> mapView.onResume()
                Lifecycle.Event.ON_PAUSE -> mapView.onPause()
                Lifecycle.Event.ON_STOP -> mapView.onStop()
                else -> Unit
            }
        }
        lifecycle.addObserver(observer)
        onDispose {
            lifecycle.removeObserver(observer)
            mapView.onPause()
            mapView.onStop()
            mapView.onDestroy()
        }
    }

    LaunchedEffect(state.styleUrl) {
        mapView.getMapAsync { m ->
            map = m
            m.setMaxZoomPreference(18.0)
            m.setStyle(Style.Builder().fromUri(state.styleUrl)) { s ->
                PinLayers.install(s)
                style = s
            }
            m.addOnMapClickListener { point ->
                val hit = m.queryRenderedFeatures(m.projection.toScreenLocation(point), *PinLayers.LAYER_IDS).firstOrNull()
                vm.select(hit?.getStringProperty(PinLayers.PROP_ID)?.let { id -> vm.state.value.pins.firstOrNull { it.id == id } })
                hit != null
            }
        }
    }

    // Redraw pins whenever Room changes; centre once on the first load.
    LaunchedEffect(style, state.pins) {
        val s = style ?: return@LaunchedEffect
        PinLayers.update(s, state.pins)
        if (!centred && state.pins.isNotEmpty()) {
            MapPins.initialFocus(state.pins)?.let { b ->
                map?.moveCamera(CameraUpdateFactory.newLatLngBounds(LatLngBounds.from(b.north, b.east, b.south, b.west), 80))
            }
            centred = true
        }
    }

    Column(Modifier.fillMaxSize().safeDrawingPadding()) {
        Box(Modifier.fillMaxWidth().weight(1f)) {
            AndroidView(factory = { mapView }, modifier = Modifier.fillMaxSize())
        }
        Column(
            Modifier.fillMaxWidth().heightIn(max = 300.dp).verticalScroll(rememberScrollState()).padding(12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Legend()
            state.selected?.let { p ->
                Card(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(12.dp)) {
                        Text(p.title, style = MaterialTheme.typography.titleSmall)
                        Text(p.detail, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
            state.message?.let {
                Row {
                    Text(it, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
                    TextButton(onClick = vm::dismissMessage) { Text("OK") }
                }
            }
            val d = state.download
            if (d != null) {
                Text("Saving ${d.name}: ${d.percent}% (${d.bytes / 1_000_000} MB)")
                LinearProgressIndicator(progress = { d.percent / 100f }, modifier = Modifier.fillMaxWidth())
                OutlinedButton(onClick = vm::cancelDownload) { Text("Stop") }
            } else {
                Button(
                    enabled = map != null && style != null,
                    onClick = {
                        val m = map ?: return@Button
                        val v = m.projection.visibleRegion.latLngBounds
                        vm.downloadVisible(
                            Bounds(v.latitudeNorth, v.longitudeEast, v.latitudeSouth, v.longitudeWest),
                            m.cameraPosition.zoom, context.resources.displayMetrics.density,
                        )
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) { Text("Save this area for offline use") }
            }
            if (state.areas.isNotEmpty()) Text("Saved areas", style = MaterialTheme.typography.titleSmall)
            state.areas.forEach { a ->
                Row {
                    Text(a.name, Modifier.weight(1f).padding(top = 12.dp))
                    TextButton(onClick = { vm.delete(a) }) { Text("Delete") }
                }
            }
            OutlinedButton(onClick = onBack, modifier = Modifier.fillMaxWidth()) { Text("Back") }
        }
    }
}

@Composable
private fun Legend() {
    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
        listOf(Pin.Kind.REPORT to "Your SOS", Pin.Kind.MISSION to "Missions (approx.)", Pin.Kind.AREA to "Known areas").forEach { (kind, label) ->
            Row {
                Text("● ", color = Color(android.graphics.Color.parseColor(PinLayers.colorOf(kind))))
                Text(label, style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

/** One GeoJSON source + circle layer per pin kind. */
private object PinLayers {
    const val PROP_ID = "id"
    private val KINDS = mapOf(
        Pin.Kind.AREA to ("#2563EB" to 6f),
        Pin.Kind.MISSION to ("#F97316" to 8f),
        Pin.Kind.REPORT to ("#EF4444" to 9f),
    )
    fun colorOf(kind: Pin.Kind): String = KINDS.getValue(kind).first

    val LAYER_IDS: Array<String> = KINDS.keys.map { "pact-layer-${it.name}" }.toTypedArray()

    fun install(style: Style) {
        // Areas first so reports draw on top.
        KINDS.forEach { (kind, look) ->
            style.addSource(GeoJsonSource("pact-src-${kind.name}", FeatureCollection.fromFeatures(emptyList())))
            style.addLayer(
                CircleLayer("pact-layer-${kind.name}", "pact-src-${kind.name}").withProperties(
                    circleColor(look.first), circleRadius(look.second),
                    circleStrokeColor("#FFFFFF"), circleStrokeWidth(1.5f),
                ),
            )
        }
    }

    fun update(style: Style, pins: List<Pin>) {
        KINDS.keys.forEach { kind ->
            val features = pins.filter { it.kind == kind }.map { p ->
                Feature.fromGeometry(Point.fromLngLat(p.lon, p.lat)).apply { addStringProperty(PROP_ID, p.id) }
            }
            style.getSourceAs<GeoJsonSource>("pact-src-${kind.name}")?.setGeoJson(FeatureCollection.fromFeatures(features))
        }
    }
}
