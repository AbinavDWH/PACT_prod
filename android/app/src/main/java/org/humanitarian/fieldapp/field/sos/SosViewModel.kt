package org.humanitarian.fieldapp.field.sos

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.humanitarian.fieldapp.core.codec.SosReport
import org.humanitarian.fieldapp.core.network.CreateNeedRequest

data class SosUiState(
    val draft: SosDraft = SosDraft(),
    val missing: List<SosForm.Missing> = emptyList(),
    /** Set after the first Send tap, so the form does not start out covered in red. */
    val showMissing: Boolean = false,
    val locating: Boolean = false,
    val locationMessage: String? = null,
    val sending: Boolean = false,
    val error: String? = null,
    /** Client id of the queued report; the screen leaves once this is set. */
    val sentClientId: String? = null,
)

/**
 * SOS form. [submit] is FieldSendChain.submitNeed bound to the signed-in uid; it queues the
 * report in Room first, so a tap on Send is never lost even if the phone dies right after.
 */
class SosViewModel(
    private val form: SosForm,
    private val location: LocationSource,
    private val submit: suspend (SosReport, CreateNeedRequest) -> String,
) : ViewModel() {
    private val _state = MutableStateFlow(SosUiState().let { it.copy(missing = form.missing(it.draft)) })
    val state: StateFlow<SosUiState> = _state.asStateFlow()

    fun edit(change: (SosDraft) -> SosDraft) = _state.update {
        val d = change(it.draft)
        it.copy(draft = d, missing = form.missing(d), error = null)
    }

    fun toggleNeed(code: String) = edit { d ->
        if (code in d.needs) d.copy(needs = d.needs - code, quantities = d.quantities - code) else d.copy(needs = d.needs + code)
    }

    fun toggleVulnerability(key: String) = edit { d ->
        d.copy(vulnerabilities = if (key in d.vulnerabilities) d.vulnerabilities - key else d.vulnerabilities + key)
    }

    /** [text] straight from the quantity field; blank goes back to the estimate. */
    fun setQuantity(code: String, text: String) = edit { d ->
        val n = text.filter(Char::isDigit).take(6).toIntOrNull()
        d.copy(quantities = if (n == null) d.quantities - code else d.quantities + (code to n))
    }

    fun quantityOf(code: String): Int = form.quantity(_state.value.draft, code)

    fun estimateOf(code: String): Int = _state.value.draft.let { form.estimate(code, it.headcount, it.vulnerabilities) }

    fun chooseArea(code: String) = edit { it.copy(location = SosLocation.Area(code)) }

    /** Called only after the user tapped "Use my location" and the permission dialog said yes. */
    fun locate() {
        if (_state.value.locating) return
        _state.update { it.copy(locating = true, locationMessage = null) }
        viewModelScope.launch {
            val fix = runCatching { location.currentFix() }.getOrNull()
            if (fix != null) edit { it.copy(location = fix) }
            _state.update {
                it.copy(
                    locating = false,
                    locationMessage = if (fix == null) "Could not get a GPS fix. Turn on location, move into the open, or pick your area below." else null,
                )
            }
        }
    }

    fun locationDenied() = _state.update {
        it.copy(locationMessage = "Location not allowed. Pick your area below instead.")
    }

    fun send() {
        val s = _state.value
        if (s.sending || s.sentClientId != null) return
        if (s.missing.isNotEmpty()) { _state.update { it.copy(showMissing = true) }; return }
        _state.update { it.copy(sending = true, error = null) }
        viewModelScope.launch {
            val result = runCatching { submit(form.toReport(s.draft), form.toNeedRequest(s.draft)) }
            _state.update {
                result.fold(
                    onSuccess = { id -> it.copy(sending = false, sentClientId = id) },
                    onFailure = { e -> it.copy(sending = false, error = "Could not queue the report: ${e.message ?: e.javaClass.simpleName}") },
                )
            }
        }
    }
}
