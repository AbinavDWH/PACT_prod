package org.humanitarian.fieldapp.field.reports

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
import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.humanitarian.fieldapp.core.sync.MatchSync
import org.humanitarian.fieldapp.field.status.StatusView
import org.humanitarian.fieldapp.field.status.StatusViews

data class ReportRow(
    val report: SubmittedReport,
    val delivery: StatusViews.Delivery,
    val item: OutboxItem?,
    /** Set once the report has a match: the requester's own follow-up status. */
    val followUp: StatusView?,
)

data class ReportsState(
    val rows: List<ReportRow> = emptyList(),
    val refreshing: Boolean = false,
    val message: String? = null,
)

/** Field "My reports" (ABE-07): delivery state, match/ETA, retry, and safe / still-waiting updates. */
class ReportsViewModel(
    private val uid: String,
    reports: Flow<List<SubmittedReport>>,
    needs: Flow<List<OutboxItem>>,
    statuses: Flow<List<OutboxItem>>,
    private val statusKey: (String) -> String?,
    private val sync: suspend () -> MatchSync.Result,
    private val submitStatus: suspend (matchId: String, code: String) -> String,
    private val retrySms: suspend (clientId: String) -> Unit,
) : ViewModel() {
    private val ui = MutableStateFlow(ReportsState())

    val state: StateFlow<ReportsState> = combine(reports, needs, statuses, ui) { rs, ns, ss, u ->
        val items = ns.associateBy { it.clientId }
        val mine = ss.filter { it.uid == uid }.groupBy { it.matchId }
        u.copy(
            rows = rs.filter { it.uid == uid }.map { r ->
                val item = items[r.clientId]
                ReportRow(
                    report = r, delivery = StatusViews.delivery(r, item), item = item,
                    followUp = r.matchId?.let { StatusViews.overlay("assigned", null, mine[it].orEmpty(), statusKey) },
                )
            },
        )
    }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), ReportsState())

    fun refresh() {
        if (ui.value.refreshing) return
        ui.update { it.copy(refreshing = true, message = null) }
        viewModelScope.launch {
            val r = sync()
            ui.update { it.copy(refreshing = false, message = (r as? MatchSync.Result.Failed)?.let { f -> "Could not refresh (${f.message})." }) }
        }
    }

    fun retry(row: ReportRow) {
        val item = row.item ?: return
        if (StatusViews.canRetrySms(item)) viewModelScope.launch { retrySms(item.clientId) }
    }

    /** "6" self_resolved or "7" still_waiting: the two updates the requester may send. */
    fun followUp(row: ReportRow, code: String) {
        val matchId = row.report.matchId ?: return
        require(code in REQUESTER_CODES)
        viewModelScope.launch {
            runCatching { submitStatus(matchId, code) }
                .onFailure { e -> ui.update { it.copy(message = "Could not queue the update: ${e.message}") } }
        }
    }

    companion object { val REQUESTER_CODES = setOf("6", "7") }
}
