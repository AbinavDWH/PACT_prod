package org.humanitarian.fieldapp.core.sync

import org.humanitarian.fieldapp.core.db.CachedGateway
import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.db.SyncMeta
import org.humanitarian.fieldapp.core.network.PactApi
import retrofit2.HttpException
import java.io.IOException

/** Keeps cached_gateways in step with GET /gateways/active (ETag aware). */
class GatewayDirectory(
    private val db: PactDatabase,
    private val api: () -> PactApi,
    private val now: () -> Long = System::currentTimeMillis,
) {
    sealed interface Result {
        data class Updated(val count: Int) : Result
        data object NotModified : Result
        /** Kept the old cache. [retry] is false for auth/permission problems. */
        data class Failed(val reason: String, val retry: Boolean) : Result
    }

    /**
     * [ownPhoneE164] is removed from the list: a phone must never pick itself as its relay.
     */
    suspend fun sync(ownPhoneE164: String? = null): Result {
        val cached = db.gateways().all()
        // Without rows the old ETag is useless (a 304 would leave us with nothing).
        val etag = if (cached.isEmpty()) null else db.syncMeta().get(KEY_ETAG)
        val response = try {
            api().activeGateways(ifNoneMatch = etag)
        } catch (e: IOException) {
            return Result.Failed("network: ${e.javaClass.simpleName}", retry = true)
        } catch (e: HttpException) {
            return Result.Failed("HTTP ${e.code()}", retry = e.code() >= 500 || e.code() == 429)
        }

        val t = now()
        if (response.code() == 304) {
            db.gateways().touch(t)
            db.syncMeta().put(SyncMeta(KEY_LAST_SYNC, t.toString()))
            return Result.NotModified
        }
        val body = response.body()
        if (!response.isSuccessful || body == null) {
            val code = response.code()
            return Result.Failed("HTTP $code", retry = code >= 500 || code == 429)
        }

        val own = ownPhoneE164?.let(::digitsOnly)
        val rows = body.gateways
            .filter { own == null || digitsOnly(it.phoneE164) != own }
            .map {
                CachedGateway(
                    gatewayId = it.gatewayId, region = it.region, phoneE164 = it.phoneE164, carrier = it.carrier,
                    connectionState = it.connectionState, batteryPct = it.batteryPct, uptimeScore = it.uptimeScore,
                    rank = it.rank, lastPingAt = it.lastPingAt, syncedAt = t,
                )
            }
        db.transaction {
            db.gateways().replaceAll(rows)
            val newTag = response.headers()["ETag"]
            if (newTag != null) db.syncMeta().put(SyncMeta(KEY_ETAG, newTag)) else db.syncMeta().remove(KEY_ETAG)
            db.syncMeta().put(SyncMeta(KEY_LAST_SYNC, t.toString()))
        }
        return Result.Updated(rows.size)
    }

    suspend fun lastSyncAt(): Long? = db.syncMeta().get(KEY_LAST_SYNC)?.toLongOrNull()

    private fun digitsOnly(phone: String) = phone.filter(Char::isDigit)

    companion object {
        const val KEY_ETAG = "gateways:etag"
        const val KEY_LAST_SYNC = "gateways:last_sync"
    }
}
