package org.humanitarian.fieldapp.field.map

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

data class DownloadUi(val name: String, val done: Long = 0, val required: Long = 0, val bytes: Long = 0) {
    val percent: Int get() = if (required <= 0) 0 else ((done * 100) / required).toInt().coerceIn(0, 100)
}

data class MapUiState(
    val pins: List<Pin> = emptyList(),
    val styleUrl: String = "",
    val areas: List<OfflineArea> = emptyList(),
    val selected: Pin? = null,
    val download: DownloadUi? = null,
    val message: String? = null,
)

/** ABE-08 offline map: pins from Room plus downloadable map areas. */
class MapViewModel(
    pins: Flow<List<Pin>>,
    private val styleUrl: String,
    private val store: OfflineAreaStore,
    private val now: () -> Long = System::currentTimeMillis,
) : ViewModel() {
    private val ui = MutableStateFlow(MapUiState(styleUrl = styleUrl))
    private var downloadJob: Job? = null

    val state: StateFlow<MapUiState> = combine(pins, ui) { p, u -> u.copy(pins = p) }
        .stateIn(viewModelScope, SharingStarted.Eagerly, MapUiState(styleUrl = styleUrl))

    init { refreshAreas() }

    fun select(pin: Pin?) = ui.update { it.copy(selected = pin) }

    fun dismissMessage() = ui.update { it.copy(message = null) }

    fun refreshAreas() {
        viewModelScope.launch {
            runCatching { store.list() }
                .onSuccess { a -> ui.update { it.copy(areas = a) } }
                .onFailure { e -> ui.update { it.copy(message = "Could not read saved areas: ${e.message}") } }
        }
    }

    /** Save what is on screen for offline use. [visible] and [zoom] come from the map camera. */
    fun downloadVisible(visible: Bounds, zoom: Double, pixelRatio: Float) {
        if (downloadJob?.isActive == true) return
        val plan = OfflinePlanner.plan(visible, zoom)
        if (plan == null) {
            ui.update { it.copy(message = "This area is too large to save. Zoom in further and try again.") }
            return
        }
        val name = "Area %.3f, %.3f".format(java.util.Locale.US, (visible.north + visible.south) / 2, (visible.east + visible.west) / 2)
        ui.update { it.copy(download = DownloadUi(name), message = null) }
        downloadJob = viewModelScope.launch {
            store.download(name, styleUrl, plan, pixelRatio, now()).collect { p ->
                when (p) {
                    is DownloadProgress.Running -> ui.update { it.copy(download = DownloadUi(name, p.done, p.required, p.bytes)) }
                    is DownloadProgress.Done -> ui.update {
                        it.copy(download = null, message = "Saved \"$name\" (${p.bytes / 1_000_000} MB). It works without internet.")
                    }
                    is DownloadProgress.Failed -> ui.update { it.copy(message = "Download problem: ${p.reason}") }
                }
            }
            ui.update { it.copy(download = null) }
            refreshAreas()
        }
    }

    /** Stop the running download; what was fetched so far stays cached. */
    fun cancelDownload() {
        downloadJob?.cancel()
        ui.update { it.copy(download = null, message = "Download paused. Delete the area or start it again later.") }
        refreshAreas()
    }

    fun delete(area: OfflineArea) {
        viewModelScope.launch {
            runCatching { store.delete(area.id) }
                .onFailure { e -> ui.update { it.copy(message = "Could not delete: ${e.message}") } }
            refreshAreas()
        }
    }
}
