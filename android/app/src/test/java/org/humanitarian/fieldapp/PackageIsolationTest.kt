package org.humanitarian.fieldapp

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/** field/ and relay/ must never import each other (CONTEXT.md rule 3). */
class PackageIsolationTest {
    private val root = File(System.getProperty("pact.srcDir") ?: error("pact.srcDir not set")).resolve("org/humanitarian/fieldapp")

    private fun violations(pkg: String, forbidden: String): List<String> =
        root.resolve(pkg).walkTopDown().filter { it.isFile && it.extension in setOf("kt", "java") }
            .flatMap { f -> f.readLines().mapIndexedNotNull { i, l -> if ("org.humanitarian.fieldapp.$forbidden" in l) "${f.name}:${i + 1}: $l" else null } }
            .toList()

    @Test
    fun fieldDoesNotReferenceRelay() {
        val v = violations("field", "relay")
        assertTrue(v.joinToString("\n"), v.isEmpty())
    }

    @Test
    fun relayDoesNotReferenceField() {
        val v = violations("relay", "field")
        assertTrue(v.joinToString("\n"), v.isEmpty())
    }

    /** core/ is shared by both, so it must not depend on either (or on the app's ui/). */
    @Test
    fun coreDoesNotReferenceFeaturePackages() {
        val v = listOf("field", "relay", "ui").flatMap { violations("core", "$it.") }
        assertTrue(v.joinToString("\n"), v.isEmpty())
    }
}
