package org.humanitarian.fieldapp.field.sos

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import org.humanitarian.fieldapp.core.codec.SharedContracts
import org.humanitarian.fieldapp.core.codec.SosReport
import org.humanitarian.fieldapp.core.network.CreateNeedRequest
import org.humanitarian.fieldapp.field.sos.SosForm.Missing
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

@OptIn(ExperimentalCoroutinesApi::class)
class SosViewModelTest {
    private var fix: SosLocation.Gps? = null
    private val submitted = mutableListOf<Pair<SosReport, CreateNeedRequest>>()
    private var failSubmit = false

    private lateinit var vm: SosViewModel

    @Before fun setUp() {
        Dispatchers.setMain(UnconfinedTestDispatcher())
        vm = SosViewModel(SosForm(SharedContracts.taxonomy), { fix }) { r, n ->
            if (failSubmit) error("disk full")
            submitted += r to n
            "client-${submitted.size}"
        }
    }

    @After fun tearDown() = Dispatchers.resetMain()

    private fun fillAllButLocation() {
        vm.edit { it.copy(situation = "1", headcount = "3", injury = "0", mobility = "4", urgency = "H") }
        vm.toggleNeed("W")
        vm.toggleNeed("F")
    }

    @Test
    fun sendingAnIncompleteFormOnlyHighlightsWhatIsMissing() {
        fillAllButLocation()
        assertFalse(vm.state.value.showMissing)
        vm.send()
        assertTrue(vm.state.value.showMissing)
        assertEquals(listOf(Missing.LOCATION), vm.state.value.missing)
        assertTrue(submitted.isEmpty())
    }

    @Test
    fun completeFormIsSubmittedExactlyOnce() {
        fillAllButLocation()
        fix = SosLocation.Gps(13.0827, 80.2707, 12.0)
        vm.locate()
        vm.send()
        vm.send() // double tap
        assertEquals(1, submitted.size)
        assertEquals("client-1", vm.state.value.sentClientId)
        val (report, need) = submitted.single()
        assertEquals(setOf("F", "W"), report.needs)
        assertEquals("4", report.accuracyCode) // 25 m bucket covers 12 m
        assertEquals(listOf(6, 12), need.resources.map { it.quantity }) // F, W estimates for 5-8 people
    }

    @Test
    fun noGpsFixExplainsAndKeepsAreaAsTheWayOut() {
        vm.locate()
        assertNotNull(vm.state.value.locationMessage)
        assertFalse(vm.state.value.locating)
        assertNull(vm.state.value.draft.location)
        vm.chooseArea("RA")
        assertEquals(SosLocation.Area("RA"), vm.state.value.draft.location)
    }

    @Test
    fun quantityTextIsParsedAndBlankFallsBackToTheEstimate() {
        fillAllButLocation()
        vm.setQuantity("W", "4 0")
        assertEquals(40, vm.quantityOf("W"))
        vm.setQuantity("W", "")
        assertEquals(12, vm.quantityOf("W"))
        vm.toggleNeed("W") // unticking drops the typed amount too
        assertFalse("W" in vm.state.value.draft.quantities)
    }

    @Test
    fun queueFailureIsShownAndCanBeRetried() {
        fillAllButLocation()
        vm.chooseArea("RB")
        failSubmit = true
        vm.send()
        assertNotNull(vm.state.value.error)
        assertNull(vm.state.value.sentClientId)
        failSubmit = false
        vm.send()
        assertEquals("client-1", vm.state.value.sentClientId)
    }
}
