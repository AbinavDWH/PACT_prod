package org.humanitarian.fieldapp.core.network

import kotlinx.serialization.Serializable
import kotlinx.serialization.SerialName

// Request/response bodies from shared/openapi_gateway.yaml (only what the Android app uses).
// Field names are the wire names, so no @SerialName is needed except where Kotlin style differs.

@Serializable
data class ApiErrorBody(
    val code: String,
    val message: String,
    @SerialName("request_id") val requestId: String? = null,
)

@Serializable
data class ResourceQuantityItem(val resource: String, val quantity: Int)

@Serializable
data class CreateNeedRequest(
    val uid: String,
    val seq: Int? = null,
    val situation: String,
    val headcount: String,
    val injury: String,
    val mobility: String,
    val urgency: String,
    val resources: List<ResourceQuantityItem>,
    val vulnerabilities: List<String>? = null,
    @SerialName("location_code") val locationCode: String? = null,
    val lat: Double? = null,
    val lon: Double? = null,
    @SerialName("accuracy_m") val accuracyM: Double? = null,
    val notes: String? = null,
)

@Serializable
data class CreateNeedResponse(
    @SerialName("run_id") val runId: String,
    @SerialName("request_id") val requestId: String,
    val status: String,
)

@Serializable
data class ActiveGatewaySummary(
    @SerialName("gateway_id") val gatewayId: String,
    val region: String,
    @SerialName("phone_e164") val phoneE164: String,
    val carrier: String? = null,
    @SerialName("connection_state") val connectionState: String,
    @SerialName("battery_pct") val batteryPct: Int? = null,
    @SerialName("uptime_score") val uptimeScore: Double,
    val rank: Int,
    @SerialName("last_ping_at") val lastPingAt: String? = null,
)

@Serializable
data class ActiveGatewaysResponse(
    val gateways: List<ActiveGatewaySummary>,
    @SerialName("generated_at") val generatedAt: String,
)

@Serializable
data class RegisterGatewayRequest(
    val region: String,
    @SerialName("phone_e164") val phoneE164: String,
    @SerialName("device_label") val deviceLabel: String,
    val carrier: String? = null,
    @SerialName("battery_pct") val batteryPct: Int? = null,
)

/**
 * GET /gateways/me returns either a GatewayRegistration or {"registered": false, "status": "unregistered"}.
 * Both decode into this type; check [isRegistered].
 */
@Serializable
data class GatewayMe(
    val registered: Boolean? = null,
    val status: String? = null,
    @SerialName("gateway_id") val gatewayId: String? = null,
    val uid: String? = null,
    val region: String? = null,
    @SerialName("phone_e164") val phoneE164: String? = null,
    @SerialName("device_label") val deviceLabel: String? = null,
    val carrier: String? = null,
    @SerialName("gateway_status") val gatewayStatus: String? = null,
    @SerialName("connection_state") val connectionState: String? = null,
    @SerialName("battery_pct") val batteryPct: Int? = null,
    @SerialName("inbound_count") val inboundCount: Int? = null,
    @SerialName("outbound_count") val outboundCount: Int? = null,
    @SerialName("failed_count") val failedCount: Int? = null,
    @SerialName("last_ping_at") val lastPingAt: String? = null,
    val reason: String? = null,
    @SerialName("created_at") val createdAt: String? = null,
) {
    val isRegistered: Boolean get() = gatewayId != null && registered != false
    val isActive: Boolean get() = isRegistered && gatewayStatus == "active"
}

@Serializable
data class InboundSmsRequest(
    val frame: String,
    @SerialName("sender_phone") val senderPhone: String,
    @SerialName("received_at") val receivedAt: String,
    @SerialName("gateway_id") val gatewayId: String,
)

@Serializable
data class InboundSmsResponse(
    @SerialName("run_id") val runId: String,
    @SerialName("request_id") val requestId: String? = null,
    val status: String,
    @SerialName("ack_frame") val ackFrame: String? = null,
)

@Serializable
data class OutboxAckRequest(
    val status: String,
    @SerialName("error_code") val errorCode: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("sent_at") val sentAt: String? = null,
    @SerialName("delivered_at") val deliveredAt: String? = null,
)

@Serializable
data class OutboxAckResponse(
    @SerialName("outbox_id") val outboxId: String,
    val status: String,
    @SerialName("acknowledged_at") val acknowledgedAt: String,
)

@Serializable
data class UpdateMatchStatusRequest(
    val seq: Int,
    val source: String = "app",
    val status: String? = null,
    @SerialName("s_frame") val sFrame: String? = null,
    val notes: String? = null,
)

@Serializable
data class UpdateMatchStatusResponse(
    @SerialName("match_id") val matchId: String,
    val status: String,
    @SerialName("previous_status") val previousStatus: String,
    @SerialName("status_code") val statusCode: String,
    val seq: Int,
    @SerialName("updated_at") val updatedAt: String,
)

// ---- /ws/gateway messages ----

/**
 * 5-minute keep-alive. The counters are left out (null is not encoded): ws_ping.py would SET
 * them over the totals that sms_inbound/outbox_ack ADD to on the server, so the server stays
 * the only owner of inbound/outbound counts.
 */
@Serializable
data class WsGatewayPing(
    val action: String = "ping",
    @SerialName("battery_pct") val batteryPct: Int? = null,
    @SerialName("inbound_count") val inboundCount: Int? = null,
    @SerialName("outbound_count") val outboundCount: Int? = null,
)

@Serializable
data class WsGatewayOutboxAck(
    val action: String = "outbox_ack",
    @SerialName("outbox_id") val outboxId: String,
    val status: String,
    @SerialName("error_code") val errorCode: String? = null,
    @SerialName("error_message") val errorMessage: String? = null,
    @SerialName("sent_at") val sentAt: String? = null,
    @SerialName("delivered_at") val deliveredAt: String? = null,
)

@Serializable
data class WsOutboundSmsPush(
    val type: String,
    @SerialName("outbox_id") val outboxId: String,
    val frame: String,
    @SerialName("frame_type") val frameType: String,
    @SerialName("recipient_phone") val recipientPhone: String,
    @SerialName("expires_at") val expiresAt: String,
)

// GET /api/v1/matches (ABE-07): provider callers are scoped to their custom:org_id.

@Serializable
data class Allocation(
    @SerialName("provider_id") val providerId: String,
    val resource: String,
    val quantity: Int,
)

@Serializable
data class ProjectedMatch(
    @SerialName("match_id") val matchId: String,
    @SerialName("request_id") val requestId: String,
    @SerialName("run_id") val runId: String? = null,
    val uid: String,
    @SerialName("provider_id") val providerId: String,
    @SerialName("option_id") val optionId: String? = null,
    val status: String,
    @SerialName("status_code") val statusCode: String? = null,
    @SerialName("status_seq") val statusSeq: Int? = null,
    val allocations: List<Allocation>,
    @SerialName("eta_min") val etaMin: Int,
    val lat: Double,
    val lon: Double,
    @SerialName("geo_masked") val geoMasked: Boolean,
    @SerialName("created_at") val createdAt: String,
    @SerialName("updated_at") val updatedAt: String,
)

@Serializable
data class MatchListResponse(
    val items: List<ProjectedMatch>,
    @SerialName("next_cursor") val nextCursor: String? = null,
)
