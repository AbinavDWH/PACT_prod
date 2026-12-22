package org.humanitarian.fieldapp.field.missions

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.sync.MatchSync
import org.humanitarian.fieldapp.field.status.StatusView
import org.humanitarian.fieldapp.field.status.StatusViews

data class MissionRow(val mission: Mission, val view: StatusView)

data class MissionsState(
    val rows: List<MissionRow> = emptyList(),
    val refreshing: Boolean = false,
    val message: String? = null,
)

/**
 * Provider "Assigned missions" (ABE-07). Status buttons queue an S frame through the field
 * send chain: HTTPS first, then a volunteer by SMS, with a seq above the server's.
 */
class MissionsViewModel(
    private val orgId: String,
    missions: Flow<List<Mission>>,
    statuses: Flow<List<OutboxItem>>,
    private val statusKey: (String) -> String?,
    private val sync: suspend () -> MatchSync.Result,
    private val submitStatus: suspend (matchId: String, code: String, serverSeq: Int) -> String,
    private val retrySms: suspend (clientId: String) -> Unit,
) : ViewModel() {
    private val ui = MutableStateFlow(MissionsState())

    val state: StateFlow<MissionsState> = combine(missions, statuses, ui) { ms, updates, u ->
        val byMatch = updates.filter { it.uid == orgId }.groupBy { it.matchId }
        u.copy(rows = ms.map { m -> MissionRow(m, StatusViews.overlay(m.status, m.statusSeq, byMatch[m.matchId].orEmpty(), statusKey)) })
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), MissionsState())

    fun refresh() {
        if (ui.value.refreshing) return
        ui.update { it.copy(refreshing = true, message = null) }
        viewModelScope.launch {
            val msg = when (val r = sync()) {
                is MatchSync.Result.Ok -> null
                MatchSync.Result.AuthRequired -> "Sign in again to refresh missions."
                is MatchSync.Result.Failed -> "Could not refresh (${r.message}). Missions received by SMS are still shown."
            }
            ui.update { it.copy(refreshing = false, message = msg) }
        }
    }

    fun setStatus(mission: Mission, code: String) {
        viewModelScope.launch {
            runCatching { submitStatus(mission.matchId, code, mission.statusSeq ?: 0) }
                .onFailure { e -> ui.update { it.copy(message = "Could not queue the update: ${e.message}") } }
        }
    }

    fun retry(item: OutboxItem) {
        viewModelScope.launch { retrySms(item.clientId) }
    }

    companion object {
        /** Provider actions offered on a mission, as taxonomy status codes. */
        val ACTIONS = listOf("2" to "In transit", "3" to "Delivered", "4" to "Blocked")
    }
}
