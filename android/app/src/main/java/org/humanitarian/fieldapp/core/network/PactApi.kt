package org.humanitarian.fieldapp.core.network

import retrofit2.Response
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.Header
import retrofit2.http.POST
import retrofit2.http.Path
import retrofit2.http.Query

/** REST endpoints the Android app calls (shared/openapi_gateway.yaml). Auth is added by [AuthInterceptor]. */
interface PactApi {
    @POST("api/v1/needs")
    suspend fun createNeed(@Body body: CreateNeedRequest): CreateNeedResponse

    /** 200 with body, or 304 (body null) when [ifNoneMatch] still matches. */
    @GET("api/v1/gateways/active")
    suspend fun activeGateways(
        @Header("If-None-Match") ifNoneMatch: String? = null,
        @Query("region") region: String? = null,
        @Query("limit") limit: Int? = null,
    ): Response<ActiveGatewaysResponse>

    @POST("api/v1/gateways/register")
    suspend fun registerGateway(@Body body: RegisterGatewayRequest): GatewayMe

    @GET("api/v1/gateways/me")
    suspend fun gatewayMe(): GatewayMe

    @POST("api/v1/sms/inbound")
    suspend fun smsInbound(@Body body: InboundSmsRequest): InboundSmsResponse

    @POST("api/v1/gateways/me/outbox/{id}/ack")
    suspend fun outboxAck(@Path("id") outboxId: String, @Body body: OutboxAckRequest): OutboxAckResponse

    @GET("api/v1/matches")
    suspend fun listMatches(
        @Query("status") status: String? = null,
        @Query("limit") limit: Int? = null,
        @Query("cursor") cursor: String? = null,
    ): MatchListResponse

    @POST("api/v1/matches/{id}/status")
    suspend fun updateMatchStatus(@Path("id") matchId: String, @Body body: UpdateMatchStatusRequest): UpdateMatchStatusResponse
}
