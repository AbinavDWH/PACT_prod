package org.humanitarian.fieldapp.field

import android.app.Application
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.stateIn
import org.humanitarian.fieldapp.core.ContainerOwner
import org.humanitarian.fieldapp.core.db.CachedGateway

data class FieldHomeState(
    val volunteers: List<CachedGateway> = emptyList(),
    val pending: Int = 0,
)

class FieldHomeViewModel(app: Application) : AndroidViewModel(app) {
    private val container = (app as ContainerOwner).container

    val state: StateFlow<FieldHomeState> = combine(
        container.db.gateways().observe(),
        container.db.outbox().observePendingCount(),
    ) { volunteers, pending -> FieldHomeState(volunteers, pending) }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), FieldHomeState())

    fun syncVolunteersNow() {
        container.scheduler.syncGatewaysNow()
    }
}
