package org.humanitarian.fieldapp.field.status

import org.humanitarian.fieldapp.core.codec.SharedContracts
import org.humanitarian.fieldapp.core.db.OutboxItem
import org.humanitarian.fieldapp.core.db.OutboxKind
import org.humanitarian.fieldapp.core.db.OutboxStatus
import org.humanitarian.fieldapp.core.db.SubmittedReport
import org.humanitarian.fieldapp.field.status.StatusViews.Delivery
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class StatusViewsTest {
    private val key = { code: String -> SharedContracts.taxonomy.byCode("statuses")[code]?.key }

    private fun update(seq: Int, code: String, status: OutboxStatus, created: Long = seq.toLong(), smsAttempts: Int = 0) = OutboxItem(
        clientId = "c$seq", kind = OutboxKind.STATUS, seq = seq, uid = "ORG1",
        frame = SharedContracts.codec.buildSFrame(seq, "M1", code), httpBody = "{}", matchId = "M1",
        status = status, smsAttempts = smsAttempts, createdAt = created, updatedAt = created,
    )

    @Test
    fun noLocalUpdateShowsTheServerStatus() {
        assertEquals(StatusView("assigned"), StatusViews.overlay("assigned", null, emptyList(), key))
    }

    @Test
    fun newestLocalUpdateWinsAndShowsWhetherItIsStillSending() {
        val sent = update(5, "2", OutboxStatus.SENT_HTTP)
        val sending = update(6, "3", OutboxStatus.SMS_SENT)
        assertEquals(StatusView("in_transit"), StatusViews.overlay("assigned", 1, listOf(sent), key))
        assertEquals(StatusView("delivered", sending = true), StatusViews.overlay("assigned", 1, listOf(sent, sending), key))
    }

    @Test
    fun serverAlreadyAheadIgnoresOlderLocalUpdates() {
        assertEquals(StatusView("blocked"), StatusViews.overlay("blocked", 9, listOf(update(5, "2", OutboxStatus.SMS_SENT)), key))
    }

    @Test
    fun failedUpdateFallsBackToServerAndExposesTheItem() {
        val failed = update(5, "3", OutboxStatus.FAILED, smsAttempts = 3)
        val v = StatusViews.overlay("in_transit", 4, listOf(failed), key)
        assertEquals("in_transit", v.statusKey)
        assertEquals(failed, v.failed)
        assertTrue(StatusViews.canRetrySms(failed))
        assertFalse(StatusViews.canRetrySms(update(6, "3", OutboxStatus.FAILED))) // rejected over HTTPS: final
    }

    @Test
    fun deliveryStates() {
        val r = SubmittedReport("c1", "U1", 1, "1", "C", "2", "W", createdAt = 1, updatedAt = 1)
        val need = OutboxItem(clientId = "c1", kind = OutboxKind.NEED, seq = 1, uid = "U1", frame = "Q", httpBody = "{}", createdAt = 1, updatedAt = 1)
        assertEquals(Delivery.WAITING, StatusViews.delivery(r, need))
        assertEquals(Delivery.SENDING_SMS, StatusViews.delivery(r, need.copy(status = OutboxStatus.SMS_SENT)))
        assertEquals(Delivery.FAILED, StatusViews.delivery(r, need.copy(status = OutboxStatus.FAILED)))
        assertEquals(Delivery.SENT_HTTP, StatusViews.delivery(r.copy(channel = "http", serverState = "accepted"), null))
        assertEquals(Delivery.RECEIVED, StatusViews.delivery(r.copy(serverState = "ACK"), need.copy(status = OutboxStatus.ACKED)))
        assertEquals(Delivery.MATCHED, StatusViews.delivery(r.copy(serverState = "OK", matchId = "M1"), null))
        assertEquals(Delivery.DUPLICATE, StatusViews.delivery(r.copy(serverState = "DUP"), null))
        assertEquals(Delivery.REJECTED, StatusViews.delivery(r.copy(serverState = "SPAM"), null))
    }
}
