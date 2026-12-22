package org.humanitarian.fieldapp.core.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class JwtClaimsTest {
    @Test
    fun decodesGroupsOrgAndExpiry() {
        val c = JwtClaims.decode(TestJwt.idToken(exp = 2000, groups = """["field","volunteer_gw","unknown"]"""))
        assertEquals("u-1", c.sub)
        assertEquals("abe", c.username)
        assertEquals("NGO01", c.orgId)
        assertEquals(setOf(Role.FIELD, Role.VOLUNTEER_GW), c.roles)
        assertFalse(c.isExpired(1000))
        assertTrue(c.isExpired(1950, skewSec = 60))
    }

    @Test
    fun acceptsApiGatewayBracketedGroupString() {
        // Same normalisation as services/gateway/lib/cognito_auth.py normalize_groups.
        val c = JwtClaims.decode(TestJwt.idToken(exp = 1, groups = "\"[admin Dispatcher]\""))
        assertEquals(setOf(Role.ADMIN, Role.DISPATCHER), c.roles)
    }

    @Test
    fun missingOrgIsNull() {
        assertNull(JwtClaims.decode(TestJwt.idToken(exp = 1, org = null)).orgId)
    }

    @Test
    fun rejectsGarbage() {
        assertThrows(IllegalArgumentException::class.java) { JwtClaims.decode("not-a-jwt") }
    }
}
