package org.humanitarian.fieldapp.core.db

import androidx.room.Dao
import androidx.room.Insert
import androidx.room.OnConflictStrategy
import androidx.room.Query
import androidx.room.Transaction
import androidx.room.Upsert
import kotlinx.coroutines.flow.Flow

@Dao
interface GatewayDao {
    @Query("SELECT * FROM cached_gateways ORDER BY rank ASC")
    suspend fun all(): List<CachedGateway>

    @Query("SELECT * FROM cached_gateways ORDER BY rank ASC")
    fun observe(): Flow<List<CachedGateway>>

    @Query("DELETE FROM cached_gateways")
    suspend fun clear()

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun insertAll(items: List<CachedGateway>)

    @Query("UPDATE cached_gateways SET synced_at = :now")
    suspend fun touch(now: Long)

    @Transaction
    suspend fun replaceAll(items: List<CachedGateway>) {
        clear()
        insertAll(items)
    }
}

@Dao
interface OutboxDao {
    @Insert(onConflict = OnConflictStrategy.ABORT)
    suspend fun insert(item: OutboxItem): Long

    @Query("SELECT * FROM field_outbox_queue WHERE id = :id")
    suspend fun byId(id: Long): OutboxItem?

    @Query("SELECT * FROM field_outbox_queue WHERE client_id = :clientId")
    suspend fun byClientId(clientId: String): OutboxItem?

    /** Oldest first, so reports go out in the order they were written. */
    @Query("SELECT * FROM field_outbox_queue WHERE status = 'QUEUED' ORDER BY created_at ASC, id ASC")
    suspend fun queued(): List<OutboxItem>

    /** SMS sends whose C| ACK deadline has passed (ABE-05 failover). */
    @Query("SELECT * FROM field_outbox_queue WHERE status = 'SMS_SENT' AND ack_deadline_at <= :now ORDER BY ack_deadline_at ASC")
    suspend fun smsAckOverdue(now: Long): List<OutboxItem>

    @Query("SELECT * FROM field_outbox_queue WHERE uid = :uid AND seq = :seq ORDER BY created_at DESC LIMIT 1")
    suspend fun byUidSeq(uid: String, seq: Int): OutboxItem?

    /** The status update for [matchId] numbered [seq]; its C| ACK carries both. */
    @Query("SELECT * FROM field_outbox_queue WHERE kind = 'STATUS' AND match_id = :matchId AND seq = :seq ORDER BY created_at DESC LIMIT 1")
    suspend fun statusByMatchSeq(matchId: String, seq: Int): OutboxItem?

    /** Every status update still in the outbox; screens show the newest one per match. */
    @Query("SELECT * FROM field_outbox_queue WHERE kind = 'STATUS' ORDER BY created_at ASC, id ASC")
    fun observeStatuses(): Flow<List<OutboxItem>>

    /** SOS outbox rows, to show "sending / sent / failed" next to each report. */
    @Query("SELECT * FROM field_outbox_queue WHERE kind = 'NEED'")
    fun observeNeeds(): Flow<List<OutboxItem>>

    @Query("SELECT COUNT(*) FROM field_outbox_queue WHERE status IN ('QUEUED', 'SMS_SENT')")
    fun observePendingCount(): Flow<Int>

    @Upsert
    suspend fun update(item: OutboxItem)

    /** Housekeeping: drop finished items older than [before]; the report history stays. */
    @Query("DELETE FROM field_outbox_queue WHERE status IN ('SENT_HTTP', 'ACKED', 'FAILED') AND updated_at < :before")
    suspend fun pruneFinished(before: Long): Int
}

@Dao
interface ReportDao {
    @Upsert
    suspend fun upsert(report: SubmittedReport)

    @Query("SELECT * FROM submitted_reports WHERE client_id = :clientId")
    suspend fun byClientId(clientId: String): SubmittedReport?

    @Query("SELECT * FROM submitted_reports WHERE uid = :uid AND seq = :seq ORDER BY created_at DESC LIMIT 1")
    suspend fun byUidSeq(uid: String, seq: Int): SubmittedReport?

    @Query("SELECT * FROM submitted_reports WHERE request_id = :requestId LIMIT 1")
    suspend fun byRequestId(requestId: String): SubmittedReport?

    @Query("SELECT * FROM submitted_reports ORDER BY created_at DESC")
    fun observeAll(): Flow<List<SubmittedReport>>
}

@Dao
interface RelayInboundDao {
    /** IGNORE: the same SMS delivered twice by the OS is queued once. */
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insert(item: RelayInboundItem): Long

    @Query("SELECT * FROM relay_inbound_queue WHERE status = 'PENDING' ORDER BY created_at ASC, id ASC LIMIT :limit")
    suspend fun pending(limit: Int = 50): List<RelayInboundItem>

    @Query("DELETE FROM relay_inbound_queue WHERE id = :id")
    suspend fun delete(id: Long)

    @Upsert
    suspend fun update(item: RelayInboundItem)

    @Query("SELECT COUNT(*) FROM relay_inbound_queue WHERE status = 'PENDING'")
    fun observePendingCount(): Flow<Int>

    @Query("SELECT COUNT(*) FROM relay_inbound_queue WHERE status = 'PENDING'")
    suspend fun pendingCount(): Int

    /** Give up on frames older than [before] (the backend dedupe window is 24 h). */
    @Query("DELETE FROM relay_inbound_queue WHERE created_at < :before")
    suspend fun pruneOlderThan(before: Long): Int
}

@Dao
interface SyncMetaDao {
    @Query("SELECT value FROM sync_meta WHERE `key` = :key")
    suspend fun get(key: String): String?

    @Upsert
    suspend fun put(meta: SyncMeta)

    @Query("DELETE FROM sync_meta WHERE `key` = :key")
    suspend fun remove(key: String)
}

@Dao
interface MissionDao {
    @Upsert
    suspend fun upsert(mission: Mission)

    @Query("SELECT * FROM missions WHERE match_id = :matchId")
    suspend fun byId(matchId: String): Mission?

    @Query("SELECT * FROM missions WHERE org_id = :orgId ORDER BY updated_at DESC")
    fun observe(orgId: String): Flow<List<Mission>>

    @Query("SELECT * FROM missions WHERE org_id = :orgId")
    suspend fun all(orgId: String): List<Mission>
}
