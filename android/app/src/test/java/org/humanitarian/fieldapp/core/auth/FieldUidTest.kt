package org.humanitarian.fieldapp.core.auth

import org.humanitarian.fieldapp.core.codec.FrameCodec
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class FieldUidTest {
    @Test
    fun derivedUidIsStableCompactAndDistinct() {
        val a = FieldUid.fromSub("3f1c2a7e-1111-4c4c-9e9e-abcdefabcdef")
        assertEquals(a, FieldUid.fromSub("3f1c2a7e-1111-4c4c-9e9e-abcdefabcdef"))
        assertEquals(11, a.length)
        assertTrue(FrameCodec.isValidId(a))
        assertNotEquals(a, FieldUid.fromSub("3f1c2a7e-1111-4c4c-9e9e-abcdefabcdee"))
    }
}
