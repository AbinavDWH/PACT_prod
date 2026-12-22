package org.humanitarian.fieldapp.field.status

import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.OutboxStatus
import org.humanitarian.fieldapp.core.db.SubmittedReport

/** What a match's status looks like on screen once local updates are taken into account. */
data class StatusView(
    /** Status key to show (assigned, in_transit, delivered, ...). */
    val statusKey: String,
    /** The shown status is ours and still on its way to the server. */
    val sending: Boolean = false,
    /** Our newest update could not be delivered; [statusKey] is the server's. */
    val failed: OutboxItem? = null,
)

/** Pure rules for the mission and report screens (ABE-07). */
object StatusViews {
    /** "S|0012|MATCH|3|ABCD" -> "3". */
    fun statusCodeOf(item: OutboxItem): String? = item.frame.split('|').getOrNull(3)

    /**
     * Server status, overlaid with this phone's newest update for the match. An update whose
     * seq is not above [serverSeq] is already reflected (or superseded) on the server.
     */
    fun overlay(serverStatus: String, serverSeq: Int?, updates: List<OutboxItem>, keyOf: (String) -> String?): StatusView {
        val latest = updates.maxByOrNull { it.createdAt * 10_000 + it.seq } ?: return StatusView(serverStatus)
        if (serverSeq != null && latest.seq <= serverSeq) return StatusView(serverStatus)
        val key = statusCodeOf(latest)?.let(keyOf) ?: return StatusView(serverStatus)
        return when (latest.status) {
            OutboxStatus.SENT_HTTP, OutboxStatus.ACKED -> StatusView(key)
            OutboxStatus.QUEUED, OutboxStatus.SMS_SENT -> StatusView(key, sending = true)
            OutboxStatus.FAILED -> StatusView(serverStatus, failed = latest)
        }
    }

    enum class Delivery { WAITING, SENDING_SMS, SENT_HTTP, RECEIVED, MATCHED, DUPLICATE, REJECTED, FAILED }

    /** Where an SOS stands, from its outbox row (null once pruned) and the server's answers. */
    fun delivery(report: SubmittedReport, item: OutboxItem?): Delivery = when {
        report.serverState == "OK" || report.matchId != null -> Delivery.MATCHED
        report.serverState == "DUP" || report.serverState == "duplicate" -> Delivery.DUPLICATE
        report.serverState == "SPAM" -> Delivery.REJECTED
        report.serverState == "ACK" -> Delivery.RECEIVED
        item?.status == OutboxStatus.FAILED -> Delivery.FAILED
        item?.status == OutboxStatus.SMS_SENT -> Delivery.SENDING_SMS
        item?.status == OutboxStatus.ACKED -> Delivery.RECEIVED
        item?.status == OutboxStatus.SENT_HTTP || report.channel == "http" -> Delivery.SENT_HTTP
        else -> Delivery.WAITING
    }

    /** Only an SMS chain that ran out of volunteers can be restarted; HTTP rejections are final. */
    fun canRetrySms(item: OutboxItem?): Boolean = item?.status == OutboxStatus.FAILED && item.smsAttempts > 0
}
