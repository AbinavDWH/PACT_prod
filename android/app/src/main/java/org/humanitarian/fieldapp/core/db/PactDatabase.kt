package org.humanitarian.fieldapp.core.db

import android.content.Context
import androidx.room.AutoMigration
import androidx.room.Database
import androidx.room.Room
import androidx.room.RoomDatabase
import androidx.room.TypeConverter
import androidx.room.TypeConverters
import androidx.room.withTransaction

class Converters {
    @TypeConverter fun outboxKind(v: OutboxKind): String = v.name
    @TypeConverter fun outboxKind(v: String): OutboxKind = OutboxKind.valueOf(v)
    @TypeConverter fun outboxStatus(v: OutboxStatus): String = v.name
    @TypeConverter fun outboxStatus(v: String): OutboxStatus = OutboxStatus.valueOf(v)
    @TypeConverter fun relayStatus(v: RelayInboundStatus): String = v.name
    @TypeConverter fun relayStatus(v: String): RelayInboundStatus = RelayInboundStatus.valueOf(v)
}

/**
 * Local store (ABE-04). Field and relay data live in separate tables and DAOs, so the
 * field/ and relay/ packages never share rows.
 */
@Database(
    entities = [CachedGateway::class, OutboxItem::class, SubmittedReport::class, RelayInboundItem::class, SyncMeta::class, Mission::class],
    version = 4,
    exportSchema = true,
    autoMigrations = [
        // v2: field_outbox_queue.sms_tried (ABE-05 failover history).
        AutoMigration(from = 1, to = 2),
        // v3: missions (ABE-07 provider deliveries).
        AutoMigration(from = 2, to = 3),
        // v4: submitted_reports.lat/lon (ABE-08 map pins).
        AutoMigration(from = 3, to = 4),
    ],
)
@TypeConverters(Converters::class)
abstract class PactDatabase : RoomDatabase() {
    abstract fun gateways(): GatewayDao
    abstract fun outbox(): OutboxDao
    abstract fun reports(): ReportDao
    abstract fun relayInbound(): RelayInboundDao
    abstract fun syncMeta(): SyncMetaDao
    abstract fun missions(): MissionDao

    suspend fun <R> transaction(block: suspend () -> R): R = withTransaction(block)

    companion object {
        fun create(context: Context): PactDatabase =
            Room.databaseBuilder(context.applicationContext, PactDatabase::class.java, "pact.db").build()
    }
}
