package org.humanitarian.fieldapp.relay

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class RelayInboundTest {
    private val q = "Q|001|U1|15223C03Q0|6QR6VFBQ33|170E"

    @Test
    fun acceptsFieldFramesTheServerTakes() {
        assertEquals(RelayInbound.Accepted(q, "+919876543210"), RelayInbound.accept("+919876543210", q))
        assertEquals("S|003|M1|3|1A2B", RelayInbound.accept("+919876543210", " S|003|M1|3|1A2B\n")?.frame)
        assertEquals("N|001|U1|W|5|BEEF", RelayInbound.accept("+919876543210", "N|001|U1|W|5|BEEF")?.frame)
    }

    @Test
    fun ignoresEverythingElse() {
        listOf(
            "G|001|P1|W|50|ABCD",          // provider offers go through POST /offers
            "C|001|U1|-|OK|0|ABCD",        // replies are for field phones, not relays
            "A|001|P1|x|ABCD",
            "Q|001|U1|payload|abcd",       // CRC must be upper-case hex
            "Q|001|U1|payload|ABC",
            "Hi, are you coming to dinner?",
            "Q|" + "X".repeat(160) + "|ABCD",
            "",
        ).forEach { assertNull(it, RelayInbound.accept("+919876543210", it)) }
        assertNull(RelayInbound.accept("+919876543210", null))
    }

    @Test
    fun senderIsNormalizedToE164() {
        listOf("+919876543210", "9876543210", "09876543210", "919876543210", "+91 98765-43210").forEach {
            assertEquals(it, "+919876543210", RelayInbound.normalizeSender(it))
        }
        assertEquals("+14155550123", RelayInbound.normalizeSender("+14155550123"))
    }

    @Test
    fun unusableSendersAreRejected() {
        listOf(null, "", "VM-BANKIN", "AX-JIOINF", "12345", "+0123").forEach {
            assertNull(it, RelayInbound.normalizeSender(it))
        }
        assertNull(RelayInbound.accept("VM-BANKIN", q))
    }
}
