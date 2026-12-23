package org.humanitarian.fieldapp.field.map

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class MapViewModelTest {
    private class FakeStore : OfflineAreaStore {
        val areas = mutableListOf<OfflineArea>()
        val progress = Channel<DownloadProgress>(Channel.UNLIMITED)
        var lastPlan: DownloadPlan? = null
        var lastStyle: String? = null

        override suspend fun list() = areas.toList()
        override fun download(name: String, styleUrl: String, plan: DownloadPlan, pixelRatio: Float, now: Long): Flow<DownloadProgress> {
            lastPlan = plan; lastStyle = styleUrl
            areas += OfflineArea(1, name, now, plan.tiles)
            return progress.receiveAsFlow()
        }
        override suspend fun delete(id: Long) { areas.removeAll { it.id == id } }
    }

    private val store = FakeStore()
    private val pins = MutableStateFlow(emptyList<Pin>())
    private lateinit var vm: MapViewModel
    private val chennai = Bounds(13.15, 80.30, 13.00, 80.15)

    @Before fun setUp() {
        Dispatchers.setMain(UnconfinedTestDispatcher())
        vm = MapViewModel(pins, "https://tiles.example.org/style.json", store, now = { 7L })
    }

    @After fun tearDown() = Dispatchers.resetMain()

    @Test
    fun downloadShowsProgressThenListsTheSavedArea() {
        vm.downloadVisible(chennai, 12.0, 2f)
        assertEquals("https://tiles.example.org/style.json", store.lastStyle)
        store.progress.trySend(DownloadProgress.Running(50, 200, 3_000_000))
        assertEquals(25, vm.state.value.download!!.percent)
        store.progress.trySend(DownloadProgress.Done(12_000_000))
        store.progress.close()
        assertNull(vm.state.value.download)
        assertTrue(vm.state.value.message!!.contains("12 MB"))
        assertEquals(1, vm.state.value.areas.size)
    }

    @Test
    fun tooLargeAreaAsksToZoomIn() {
        vm.downloadVisible(Bounds(13.5, 80.3, 8.0, 76.2), 7.0, 2f)
        assertNull(store.lastPlan)
        assertTrue(vm.state.value.message!!.contains("Zoom in"))
    }

    @Test
    fun secondTapWhileDownloadingIsIgnoredAndStopWorks() {
        vm.downloadVisible(chennai, 12.0, 2f)
        val first = store.lastPlan
        vm.downloadVisible(Bounds(13.1, 80.25, 13.05, 80.2), 13.0, 2f)
        assertEquals(first, store.lastPlan)
        vm.cancelDownload()
        assertNull(vm.state.value.download)
        assertNotNull(vm.state.value.message)
    }

    @Test
    fun deleteRemovesTheArea() {
        store.areas += OfflineArea(9, "Old", 1, 10)
        vm.refreshAreas()
        vm.delete(vm.state.value.areas.single())
        assertTrue(vm.state.value.areas.isEmpty())
    }

    @Test
    fun selectingAPinShowsIt() {
        val p = Pin(Pin.Kind.AREA, "RA", 13.0, 80.0, "Region A", "Known area RA")
        pins.value = listOf(p)
        vm.select(p)
        assertEquals(p, vm.state.value.selected)
    }
}
