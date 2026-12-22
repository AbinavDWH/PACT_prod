package org.humanitarian.fieldapp.core.sync

import kotlinx.coroutines.sync.Mutex

/**
 * One writer at a time for field_outbox_queue state changes. The HTTPS worker and the SMS
 * failover chain both take this lock, so a report can never be sent on both channels at once
 * (intake dedupe cannot match the same report across HTTP and SMS).
 */
object OutboxLock {
    val mutex = Mutex()
}
