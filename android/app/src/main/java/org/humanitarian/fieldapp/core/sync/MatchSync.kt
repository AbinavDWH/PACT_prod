package org.humanitarian.fieldapp.core.sync

import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.core.db.PactDatabase
import org.humanitarian.fieldapp.core.network.PactApi
import org.humanitarian.fieldapp.core.network.ProjectedMatch
import org.humanitarian.fieldapp.core.network.apiError
import retrofit2.HttpException
import java.io.IOException

/**
 * Pulls GET /matches (ABE-07). Providers get their missions (scoped by custom:org_id on the
 * server); field users get match results for their own reports. SMS frames fill the same
 * rows while offline, so this only ever adds or corrects.
 */
class MatchSync(
    private val db: PactDatabase,
    private val api: () -> PactApi,
    private val now: () -> Long = System::currentTimeMillis,
) {
    sealed interface Result {
        data class Ok(val count: Int) : Result
        data object AuthRequired : Result
        data class Failed(val message: String) : Result
    }

    suspend fun sync(orgId: String?, fieldUid: String?): Result = try {
        var cursor: String? = null
        var count = 0
        var pages = 0
        do {
            val page = api().listMatches(limit = PAGE, cursor = cursor)
            page.items.forEach { m ->
                if (orgId != null && m.providerId == orgId) saveMission(m, orgId)
                if (fieldUid != null && m.uid == fieldUid) saveReportMatch(m)
            }
            count += page.items.size
            cursor = page.nextCursor
        } while (cursor != null && ++pages < MAX_PAGES)
        Result.Ok(count)
    } catch (e: HttpException) {
        if (e.code() == 401) Result.AuthRequired else Result.Failed("HTTP ${e.code()} ${e.apiError()?.code ?: ""}".trim())
    } catch (e: IOException) {
        Result.Failed(e.javaClass.simpleName)
    }

    private suspend fun saveMission(m: ProjectedMatch, orgId: String) = db.transaction {
        val old = db.missions().byId(m.matchId)
        val serverSeq = m.statusSeq ?: 0
        // A status we already know with a higher seq (e.g. from an ACKed SMS) is not rolled back.
        val keepOld = old != null && (old.statusSeq ?: 0) > serverSeq
        db.missions().upsert(
            Mission(
                matchId = m.matchId, orgId = orgId,
                items = m.allocations.filter { it.providerId == orgId }
                    .groupBy { it.resource }.entries.sortedBy { it.key }
                    .joinToString(";") { (code, list) -> "$code:${list.sumOf { it.quantity }}" },
                lat = m.lat, lon = m.lon, etaMin = m.etaMin,
                status = if (keepOld) old!!.status else m.status,
                statusSeq = if (keepOld) old!!.statusSeq else m.statusSeq,
                source = "http", updatedAt = now(),
            ),
        )
    }

    private suspend fun saveReportMatch(m: ProjectedMatch) {
        val report = db.reports().byRequestId(m.requestId) ?: return
        db.reports().upsert(report.copy(matchId = m.matchId, etaMin = m.etaMin, serverState = "OK", updatedAt = now()))
    }

    private companion object {
        const val PAGE = 200
        const val MAX_PAGES = 10
    }
}
