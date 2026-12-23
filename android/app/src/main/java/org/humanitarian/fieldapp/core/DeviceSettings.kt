package org.humanitarian.fieldapp.core

import android.content.Context
import org.humanitarian.fieldapp.BuildConfig

/** Per-device settings that are not tied to a server. */
class DeviceSettings(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences("pact_device", Context.MODE_PRIVATE)

    /**
     * This phone's own number (E.164), entered by the user. Android cannot reliably read it,
     * and it is only used locally: to never pick this phone as its own SMS relay.
     */
    var ownPhoneE164: String?
        get() = prefs.getString(KEY_OWN_PHONE, null)
        set(value) {
            prefs.edit().apply { if (value.isNullOrBlank()) remove(KEY_OWN_PHONE) else putString(KEY_OWN_PHONE, value) }.apply()
        }

    /**
     * MapLibre style used by the offline map (ABE-08). Offline areas are downloaded from the
     * tile server this style points at, so it must be one the team may use for offline caching.
     */
    var mapStyleUrl: String
        get() = prefs.getString(KEY_MAP_STYLE, null) ?: BuildConfig.MAP_STYLE_URL
        set(value) {
            prefs.edit().apply { if (value.isBlank() || value == BuildConfig.MAP_STYLE_URL) remove(KEY_MAP_STYLE) else putString(KEY_MAP_STYLE, value) }.apply()
        }

    companion object {
        private const val KEY_OWN_PHONE = "own_phone_e164"
        private const val KEY_MAP_STYLE = "map_style_url"

        /** Blank keeps the default; otherwise it must be an https style URL. */
        fun normalizeStyleUrl(input: String): String {
            val url = input.trim()
            if (url.isEmpty()) return ""
            require(url.startsWith("https://") && url.length > "https://x".length) { "Map style URL must use https://" }
            return url
        }
        private val E164 = Regex("\\+[1-9][0-9]{7,14}")

        /** "+91 98765 43210" -> "+919876543210"; null if blank; throws if it is not E.164. */
        fun normalizePhone(input: String): String? {
            val compact = input.filter { it == '+' || it.isDigit() }
            if (compact.isEmpty()) return null
            require(E164.matches(compact)) { "Phone number must be in international format, e.g. +919876543210" }
            return compact
        }
    }
}
