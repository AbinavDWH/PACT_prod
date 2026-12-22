package org.humanitarian.fieldapp.core.db

import androidx.room.ColumnInfo
import androidx.room.Entity
import androidx.room.Index
import androidx.room.PrimaryKey

/**
 * Top volunteer SMS hosts from GET /gateways/active (ABE-05 failover order = [rank]).
 * Replaced as a whole on every successful sync.
 */
@Entity(tableName = "cached_gateways")
data class CachedGateway(
    @PrimaryKey @ColumnInfo(name = "gateway_id") val gatewayId: String,
    val region: String,
    @ColumnInfo(name = "phone_e164") val phoneE164: String,
    val carrier: String?,
    @ColumnInfo(name = "connection_state") val connectionState: String,
    @ColumnInfo(name = "battery_pct") val batteryPct: Int?,
    @ColumnInfo(name = "uptime_score") val uptimeScore: Double,
    val rank: Int,
    @ColumnInfo(name = "last_ping_at") val lastPingAt: String?,
    @ColumnInfo(name = "synced_at") val syncedAt: Long,
)

/** What an outbox item carries to the server. */
enum class OutboxKind { NEED, STATUS }

/**
 * Lifecycle of a field report or status update. HTTP is always tried first; the SMS chain
 * (ABE-05) moves an item through SMS_SENT until a C| ACK arrives or it fails over.
 */
enum class OutboxStatus {
    /** Waiting for a send attempt (HTTP when online). */
    QUEUED,

    /** Accepted by the server over HTTPS. Terminal. */
    SENT_HTTP,

    /** Handed to SmsManager for a volunteer; waiting for the C| ACK. */
    SMS_SENT,

    /** C| ACK received over SMS. Terminal. */
    ACKED,

    /** Rejected for good (bad request, forbidden, all volunteers exhausted). Terminal. */
    FAILED,
}

/**
 * Outgoing field traffic. The same [seq] and [frame] are reused for every channel and every
 * volunteer so the backend's (sender_hash, seq) dedupe (A1) collapses retries.
 */
@Entity(
    tableName = "field_outbox_queue",
    indices = [Index(value = ["client_id"], unique = true), Index(value = ["status"])],
)
data class OutboxItem(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    /** Stable UUID for this report; also the key of the matching submitted_reports row. */
    @ColumnInfo(name = "client_id") val clientId: String,
    val kind: OutboxKind,
    val seq: Int,
    val uid: String,
    /** CRC-16 Q| or S| frame used for the SMS path. */
    val frame: String,
    /** JSON body for the HTTPS path (CreateNeedRequest or UpdateMatchStatusRequest). */
    @ColumnInfo(name = "http_body") val httpBody: String,
    /** Set for STATUS items (POST /matches/{id}/status). */
    @ColumnInfo(name = "match_id") val matchId: String? = null,
    val status: OutboxStatus = OutboxStatus.QUEUED,
    @ColumnInfo(name = "http_attempts") val httpAttempts: Int = 0,
    /**
     * True once an HTTPS attempt may have reached the server (timeout after sending, 5xx).
     * The backend cannot dedupe across channels (HTTP keys on the Cognito sub + JSON, SMS on
     * the phone + frame), so ABE-05 must not fall back to SMS while this is uncertain.
     */
    @ColumnInfo(name = "http_maybe_delivered") val httpMaybeDelivered: Boolean = false,
    /** How many volunteers have been tried over SMS (0 = none yet). */
    @ColumnInfo(name = "sms_attempts") val smsAttempts: Int = 0,
    @ColumnInfo(name = "sms_gateway_id") val smsGatewayId: String? = null,
    /** Comma-separated gateway_ids already tried for this item (v2). Failover never repeats one. */
    @ColumnInfo(name = "sms_tried", defaultValue = "") val smsTried: String = "",
    /** Epoch millis after which a missing C| ACK triggers failover to the next volunteer. */
    @ColumnInfo(name = "ack_deadline_at") val ackDeadlineAt: Long? = null,
    @ColumnInfo(name = "last_error") val lastError: String? = null,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)

/**
 * The user's own SOS history ("My reports"). Kept after the outbox item is done so inbound
 * C| frames can be matched by (uid, seq) and shown to the user.
 */
@Entity(tableName = "submitted_reports", indices = [Index(value = ["uid", "seq"])])
data class SubmittedReport(
    @PrimaryKey @ColumnInfo(name = "client_id") val clientId: String,
    val uid: String,
    val seq: Int,
    val situation: String,
    val urgency: String,
    @ColumnInfo(name = "headcount_code") val headcountCode: String,
    /** Comma-separated resource codes, e.g. "W,M". */
    val needs: String,
    /** "http" or "sms" once sent; null while queued. */
    val channel: String? = null,
    @ColumnInfo(name = "run_id") val runId: String? = null,
    @ColumnInfo(name = "request_id") val requestId: String? = null,
    /** accepted / duplicate (HTTP) or OK / DUP / SPAM (C| ACK). */
    @ColumnInfo(name = "server_state") val serverState: String? = null,
    @ColumnInfo(name = "match_id") val matchId: String? = null,
    @ColumnInfo(name = "eta_min") val etaMin: Int? = null,
    @ColumnInfo(name = "created_at") val createdAt: Long,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
    /** Where the report was sent from (v4, for the offline map). Stays on this phone. */
    val lat: Double? = null,
    val lon: Double? = null,
)

enum class RelayInboundStatus { PENDING, FAILED }

/**
 * Volunteer relay: SMS frames caught by RelaySmsReceiver (ABE-11) waiting to be forwarded to
 * POST /sms/inbound. [senderPhone] is needed by the backend (it hashes it immediately), so
 * rows are DELETED as soon as the forward succeeds or is rejected; nothing is kept.
 */
@Entity(tableName = "relay_inbound_queue", indices = [Index(value = ["frame", "sender_phone"], unique = true)])
data class RelayInboundItem(
    @PrimaryKey(autoGenerate = true) val id: Long = 0,
    val frame: String,
    @ColumnInfo(name = "sender_phone") val senderPhone: String,
    /** ISO-8601 UTC, as the API expects. */
    @ColumnInfo(name = "received_at") val receivedAt: String,
    val status: RelayInboundStatus = RelayInboundStatus.PENDING,
    val attempts: Int = 0,
    @ColumnInfo(name = "last_error") val lastError: String? = null,
    @ColumnInfo(name = "created_at") val createdAt: Long,
)

/** Small key/value store: ETag of the gateway directory, sequence counter, last sync time. */
@Entity(tableName = "sync_meta")
data class SyncMeta(
    @PrimaryKey val key: String,
    val value: String,
)

/**
 * A delivery this phone is involved in (ABE-07). Providers get them from A| SMS frames or
 * GET /matches; [items] merges every allocation of the match ("W:12;M:3").
 * Coordinates are the masked (2-decimal) ones until a two-party reveal.
 */
@Entity(tableName = "missions")
data class Mission(
    @PrimaryKey @ColumnInfo(name = "match_id") val matchId: String,
    @ColumnInfo(name = "org_id") val orgId: String,
    val items: String,
    val lat: Double?,
    val lon: Double?,
    @ColumnInfo(name = "eta_min") val etaMin: Int?,
    /** Status key as last confirmed by the server (assigned, in_transit, delivered, ...). */
    val status: String,
    /** Highest status seq the server is known to hold; new updates must go above it. */
    @ColumnInfo(name = "status_seq") val statusSeq: Int?,
    /** "sms" (A| frame) or "http" (GET /matches). */
    val source: String,
    @ColumnInfo(name = "updated_at") val updatedAt: Long,
)
