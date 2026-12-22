package org.humanitarian.fieldapp.core.db

import android.app.Application
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.test.runTest
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config

/** Base for Robolectric tests that need a real (in-memory) Room database. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
abstract class DbTestBase {
    protected lateinit var db: PactDatabase

    @Before fun openDb() {
        db = Room.inMemoryDatabaseBuilder(ApplicationProvider.getApplicationContext(), PactDatabase::class.java)
            .allowMainThreadQueries()
            .build()
    }

    @After fun closeDb() = db.close()

    protected fun outbox(clientId: String, seq: Int, created: Long, status: OutboxStatus = OutboxStatus.QUEUED, deadline: Long? = null) = OutboxItem(
        clientId = clientId, kind = OutboxKind.NEED, seq = seq, uid = "U1", frame = "Q|...", httpBody = "{}",
        status = status, ackDeadlineAt = deadline, createdAt = created, updatedAt = created,
    )

    protected fun gateway(id: String, rank: Int, phone: String = "+9198765432$rank$rank") = CachedGateway(
        gatewayId = id, region = "tamil_nadu", phoneE164 = phone, carrier = null, connectionState = "online",
        batteryPct = 80, uptimeScore = 0.9, rank = rank, lastPingAt = null, syncedAt = 0,
    )
}

class DaoTest : DbTestBase() {
    @Test
    fun outboxQueuedIsOldestFirstAndExcludesOtherStates() = runTest {
        db.outbox().insert(outbox("b", 2, created = 200))
        db.outbox().insert(outbox("a", 1, created = 100))
        db.outbox().insert(outbox("c", 3, created = 50, status = OutboxStatus.SENT_HTTP))
        assertEquals(listOf("a", "b"), db.outbox().queued().map { it.clientId })
    }

    @Test(expected = android.database.sqlite.SQLiteConstraintException::class)
    fun outboxClientIdIsUnique() = runTest {
        db.outbox().insert(outbox("a", 1, created = 1))
        db.outbox().insert(outbox("a", 2, created = 2))
    }

    @Test
    fun smsAckOverdueOnlyReturnsPastDeadlines() = runTest {
        db.outbox().insert(outbox("late", 1, 1, OutboxStatus.SMS_SENT, deadline = 1_000))
        db.outbox().insert(outbox("early", 2, 2, OutboxStatus.SMS_SENT, deadline = 9_000))
        db.outbox().insert(outbox("queued", 3, 3, OutboxStatus.QUEUED, deadline = 10))
        assertEquals(listOf("late"), db.outbox().smsAckOverdue(now = 5_000).map { it.clientId })
    }

    @Test
    fun pruneKeepsOpenItems() = runTest {
        db.outbox().insert(outbox("done", 1, 1, OutboxStatus.ACKED))
        db.outbox().insert(outbox("open", 2, 1, OutboxStatus.QUEUED))
        assertEquals(1, db.outbox().pruneFinished(before = 10))
        assertEquals(listOf("open"), db.outbox().queued().map { it.clientId })
    }

    @Test
    fun gatewayReplaceAllIsOrderedByRank() = runTest {
        db.gateways().insertAll(listOf(gateway("OLD", 1)))
        db.gateways().replaceAll(listOf(gateway("B", 2), gateway("A", 1)))
        assertEquals(listOf("A", "B"), db.gateways().all().map { it.gatewayId })
    }

    @Test
    fun relayInboundIgnoresDuplicateDelivery() = runTest {
        val item = RelayInboundItem(frame = "Q|001|U1|x|y|ABCD", senderPhone = "+919876543210", receivedAt = "2026-12-22T10:00:00Z", createdAt = 1)
        assertTrue(db.relayInbound().insert(item) > 0)
        assertEquals(-1L, db.relayInbound().insert(item))
        assertEquals(1, db.relayInbound().pending().size)
    }

    @Test
    fun seqIsMonotonicPerUidAndWraps() = runTest {
        val seq = SeqAllocator(db)
        assertEquals(1, seq.next("U1"))
        assertEquals(2, seq.next("U1"))
        assertEquals(1, seq.next("U2"))
        db.syncMeta().put(SyncMeta("seq:U1", "9999"))
        assertEquals(1, seq.next("U1"))
    }

    @Test
    fun reportLookupByUidSeq() = runTest {
        db.reports().upsert(SubmittedReport("c1", "U1", 7, "1", "H", "2", "W", createdAt = 1, updatedAt = 1))
        assertEquals("c1", db.reports().byUidSeq("U1", 7)?.clientId)
        assertNull(db.reports().byUidSeq("U1", 8))
    }
}
