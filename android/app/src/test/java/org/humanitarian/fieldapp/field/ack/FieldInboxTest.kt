package org.humanitarian.fieldapp.field.ack

import kotlinx.coroutines.runBlocking
import org.humanitarian.fieldapp.core.codec.DecodedFrame
import org.humanitarian.fieldapp.core.codec.Primitives
import org.humanitarian.fieldapp.core.codec.SharedContracts
import org.humanitarian.fieldapp.core.db.DbTestBase
import org.humanitarian.fieldapp.field.ack.FieldInbox.Result
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class FieldInboxTest : DbTestBase() {
    private val codec = SharedContracts.codec
    private val acked = mutableListOf<DecodedFrame>()
    private var ackMatches = true
    private lateinit var inbox: FieldInbox

    private val volunteer = "+919000000001"
    private val me = Recipient(fieldUid = "U1", orgId = "ORG1")

    @Before fun setUp() {
        inbox = FieldInbox(db, codec, onAck = { acked += it; ackMatches }, now = { 5L })
        runBlocking { db.gateways().insertAll(listOf(gateway("GW1", 1, volunteer))) }
    }

    private fun c(uid: String = "U1", state: String = "OK", match: String = "M1") = codec.build("C", "001", uid, match, state, 25)

    private fun a(seq: String = "001", org: String = "ORG1", resource: String = "W", qty: Int = 12) =
        codec.build("A", seq, "M1", org, resource, qty, Primitives.pack10Encode(13.08, 80.27), 30)

    @Test
    fun receiptFromAKnownVolunteerReachesTheSendChain() = runBlocking {
        // Operators deliver the number in many shapes; the last 10 digits decide.
        assertEquals(Result.ACK, inbox.handle("09000000001", c(), me))
        assertEquals("OK", acked.single()["state"])
    }

    @Test
    fun providerStatusReceiptUsesTheOrgId() = runBlocking {
        assertEquals(Result.ACK, inbox.handle(volunteer, c(uid = "ORG1", state = "ACK"), me))
    }

    @Test
    fun receiptsFromStrangersOrForOthersAreIgnored() = runBlocking {
        assertEquals(Result.UNKNOWN_SENDER, inbox.handle("+15550001111", c(), me))
        assertEquals(Result.NOT_FOR_ME, inbox.handle(volunteer, c(uid = "SOMEONE"), me))
        assertTrue(acked.isEmpty())
        ackMatches = false
        assertEquals(Result.ACK_UNMATCHED, inbox.handle(volunteer, c(), me))
    }

    @Test
    fun ordinaryTextsAndBrokenFramesAreLeftAlone() = runBlocking {
        assertEquals(Result.NOT_A_FRAME, inbox.handle(volunteer, "Hi, are you safe?", me))
        assertEquals(Result.NOT_A_FRAME, inbox.handle(volunteer, "Q|001|U1|x|y|ABCD", me)) // relay's business
        assertEquals(Result.BAD_FRAME, inbox.handle(volunteer, c().dropLast(1) + "0", me))
    }

    @Test
    fun allocationsBuildOneMissionPerMatch() = runBlocking {
        assertEquals(Result.MISSION, inbox.handle(volunteer, a(), me))
        assertEquals(Result.MISSION, inbox.handle(volunteer, a(seq = "002", resource = "M", qty = 3), me))
        val m = db.missions().byId("M1")!!
        assertEquals("M:3;W:12", m.items)
        assertEquals("assigned", m.status)
        assertEquals(30, m.etaMin)
        assertEquals(13.08, m.lat!!, 1e-9)
        assertEquals(Missions.SOURCE_SMS, m.source)
    }

    @Test
    fun allocationFromUnknownNumberIsKeptButUnconfirmed() = runBlocking {
        assertEquals(Result.MISSION_UNCONFIRMED, inbox.handle("+15550001111", a(), me))
        assertEquals(Missions.SOURCE_SMS_UNCONFIRMED, db.missions().byId("M1")!!.source)
    }

    @Test
    fun allocationForAnotherOrgOrNonProviderIsIgnored() = runBlocking {
        assertEquals(Result.NOT_FOR_ME, inbox.handle(volunteer, a(org = "ORG2"), me))
        assertEquals(Result.NOT_FOR_ME, inbox.handle(volunteer, a(), me.copy(orgId = null)))
        assertNull(db.missions().byId("M1"))
    }
}
