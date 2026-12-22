package org.humanitarian.fieldapp.core

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test

class DeviceSettingsTest {
    @Test
    fun normalizesInternationalNumbers() {
        assertEquals("+919876543210", DeviceSettings.normalizePhone(" +91 98765-43210 "))
        assertNull(DeviceSettings.normalizePhone("  "))
        assertThrows(IllegalArgumentException::class.java) { DeviceSettings.normalizePhone("09876543210") }
    }

    @Test
    fun mapStyleUrlMustBeHttps() {
        assertEquals("https://tiles.example.org/style.json", DeviceSettings.normalizeStyleUrl(" https://tiles.example.org/style.json "))
        assertEquals("", DeviceSettings.normalizeStyleUrl(" "))
        assertThrows(IllegalArgumentException::class.java) { DeviceSettings.normalizeStyleUrl("http://tiles.example.org/style.json") }
    }
}
