package org.humanitarian.fieldapp.core.db

import android.content.Context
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
    entities = [CachedGateway::class, OutboxItem::class, SubmittedReport::class, RelayInboundItem::class, SyncMeta::class],
    version = 1,
    exportSchema = true,
)
@TypeConverters(Converters::class)
abstract class PactDatabase : RoomDatabase() {
    abstract fun gateways(): GatewayDao
    abstract fun outbox(): OutboxDao
    abstract fun reports(): ReportDao
    abstract fun relayInbound(): RelayInboundDao
    abstract fun syncMeta(): SyncMetaDao

    suspend fun <R> transaction(block: suspend () -> R): R = withTransaction(block)

    companion object {
        fun create(context: Context): PactDatabase =
            Room.databaseBuilder(context.applicationContext, PactDatabase::class.java, "pact.db").build()
    }
}
