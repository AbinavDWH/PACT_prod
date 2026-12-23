package org.humanitarian.fieldapp.relay

import kotlinx.coroutines.CancellationException
import org.humanitarian.fieldapp.core.DeviceSettings
import org.humanitarian.fieldapp.core.network.GatewayMe
import retrofit2.HttpException
import java.io.IOException

/** Where this user stands with the volunteer relay. Only [Active] may turn Relay Mode on. */
sealed interface RelayAccess {
    data object Checking : RelayAccess

    /** Not in the Cognito volunteer_gw group. */
    data object NotVolunteer : RelayAccess

    /** The server refused GET /gateways/me (403): this account may not host a relay. */
    data object NotEligible : RelayAccess

    /** No gateway yet: show the registration form. */
    data object Unregistered : RelayAccess

    /** Registered, waiting for an admin to approve it. */
    data object Pending : RelayAccess

    /** Suspended by an admin, or any status other than pending/active. Cannot relay. */
    data class Blocked(val status: String, val reason: String?) : RelayAccess

    data class Active(val gateway: GatewayMe) : RelayAccess

    /** The status could not be checked (no data, server error, expired session). */
    data class Unreachable(val message: String) : RelayAccess
}

/**
 * The ABE-09 gate: a relay needs BOTH the volunteer_gw Cognito group AND a fresh
 * GET /gateways/me with gateway_status == "active". Nothing here is cached: an
 * unreachable server never counts as approval.
 */
object RelayGate {
    suspend fun check(hasVolunteerRole: Boolean, fetchMe: suspend () -> GatewayMe): RelayAccess {
        if (!hasVolunteerRole) return RelayAccess.NotVolunteer
        val me = try {
            fetchMe()
        } catch (e: CancellationException) {
            throw e
        } catch (e: HttpException) {
            return when (e.code()) {
                403 -> RelayAccess.NotEligible
                401 -> RelayAccess.Unreachable("Your session has expired. Sign out and sign in again.")
                else -> RelayAccess.Unreachable("The server could not be reached (HTTP ${e.code()}). Try again shortly.")
            }
        } catch (e: IOException) {
            return RelayAccess.Unreachable("No internet connection. A relay needs mobile data to check its approval.")
        } catch (e: Exception) {
            return RelayAccess.Unreachable("Unexpected reply from the server. Try again shortly.")
        }
        return fromMe(me)
    }

    fun fromMe(me: GatewayMe): RelayAccess {
        if (!me.isRegistered) return RelayAccess.Unregistered
        return when (val status = me.gatewayStatus ?: me.status) {
            "active" -> RelayAccess.Active(me)
            "pending" -> RelayAccess.Pending
            else -> RelayAccess.Blocked(status ?: "unknown", me.reason)
        }
    }

    /** Regions accepted by POST /gateways/register (RegionKey in shared/openapi_gateway.yaml). */
    val REGIONS = listOf("tamil_nadu" to "Tamil Nadu", "bhopal" to "Bhopal")

    private val INDIAN_MOBILE = Regex("[6-9][0-9]{9}")

    /**
     * The relay's own number for registration. A bare 10-digit Indian mobile number gets +91,
     * since both pilot regions are in India; anything else must already be E.164.
     */
    fun normalizeRelayPhone(input: String): String {
        val digits = input.filter { it == '+' || it.isDigit() }
        val withCountry = when {
            INDIAN_MOBILE.matches(digits) -> "+91$digits"
            digits.length == 11 && digits.startsWith("0") && INDIAN_MOBILE.matches(digits.drop(1)) -> "+91${digits.drop(1)}"
            else -> digits
        }
        return DeviceSettings.normalizePhone(withCountry)
            ?: throw IllegalArgumentException("Enter this phone's number")
    }
}
