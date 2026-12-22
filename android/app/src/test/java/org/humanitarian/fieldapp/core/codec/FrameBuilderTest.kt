package org.humanitarian.fieldapp.core.codec

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class FrameBuilderTest {
    private val codec = SharedContracts.codec

    @Test
    fun sosReportBuildsTheGoldenLandslideFrame() {
        // q-landslide-v1-example: landslide, 3-4 people, serious, waterbound, critical, needs W+M+V.
        val report = SosReport(
            situation = "5", headcount = "2", injury = "2", mobility = "3", urgency = "C",
            needs = setOf("W", "M", "V"), vulnerabilities = emptySet(),
            lat = 23.25991, lon = 77.41263,
        )
        assertEquals("Q|001|7F3K|15223C03Q0|6QR6VFBQ33|170E", codec.buildQFrame(1, "7F3K", report))
    }

    @Test
    fun sosReportWithAccuracyBucket() {
        // q-flood-with-accuracy: same picks must give the same bytes, including the 11th PACK10 char.
        val report = SosReport("1", "3", "1", "0", "H", setOf("F", "W"), emptySet(), 13.0827, 80.2707, "3")
        val frame = codec.buildQFrame(2, "U1", report)
        assertEquals("Q|002|U1|11310H0030|64XWUFHUM63|D561", frame)
        assertEquals(10, codec.parse(frame)["accuracy_m"])
    }

    @Test
    fun statusFrameMatchesGolden() {
        assertEquals("S|004|PLAN101|3|0C46", codec.buildSFrame(4, "PLAN101", "3"))
    }

    @Test
    fun seqFormatting() {
        assertEquals("001", FrameCodec.formatSeq(1))
        assertEquals("999", FrameCodec.formatSeq(999))
        assertEquals("1000", FrameCodec.formatSeq(1000))
        assertThrows(IllegalArgumentException::class.java) { FrameCodec.formatSeq(0) }
        assertThrows(IllegalArgumentException::class.java) { FrameCodec.formatSeq(10_000) }
    }

    @Test
    fun builderRejectsUnknownCodes() {
        val bad = SosReport("Z", "2", "2", "3", "C", emptySet(), emptySet(), 0.0, 0.0)
        val e = assertThrows(FrameError::class.java) { codec.buildQFrame(1, "U1", bad) }
        assertEquals("BAD_FIELD" to "payload", e.code to e.field)
    }

    @Test
    fun accuracyBucketChoosesSmallestCoveringBucket() {
        val t = SharedContracts.taxonomy
        assertEquals("3", t.accuracyBucketFor(8.0))   // 10 m
        assertEquals("0", t.accuracyBucketFor(0.5))   // 1 m
        assertEquals("9", t.accuracyBucketFor(5000.0)) // coarsest
    }
}
