package org.humanitarian.fieldapp.core.db

import android.app.Application
import android.database.sqlite.SQLiteDatabase
import androidx.room.Room
import androidx.test.core.app.ApplicationProvider
import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import org.junit.Assert.assertEquals
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import java.io.File

/**
 * Builds a real v1 database from the committed schema (app/schemas/.../1.json), then opens it
 * with the current PactDatabase. Room runs the auto-migrations and validates every table
 * against the new schema on open, so a broken migration fails here.
 */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [35], application = Application::class)
class MigrationTest {
    private val schemaDir = File(System.getProperty("pact.schemaDir") ?: error("pact.schemaDir not set"))
        .resolve(PactDatabase::class.java.name)

    private fun createFromSchema(file: File, version: Int) {
        val schema = Json.parseToJsonElement(schemaDir.resolve("$version.json").readText()).jsonObject.getValue("database").jsonObject
        file.parentFile?.mkdirs()
        SQLiteDatabase.openOrCreateDatabase(file, null).use { db ->
            for (entity in schema.getValue("entities").jsonArray.map { it.jsonObject }) {
                val table = entity.getValue("tableName").jsonPrimitive.content
                db.execSQL(entity.getValue("createSql").jsonPrimitive.content.replace("\${TABLE_NAME}", table))
                entity["indices"]?.jsonArray?.forEach { idx ->
                    db.execSQL(idx.jsonObject.getValue("createSql").jsonPrimitive.content.replace("\${TABLE_NAME}", table))
                }
            }
            schema.getValue("setupQueries").jsonArray.forEach { db.execSQL(it.jsonPrimitive.content) }
            db.version = version
        }
    }

    @Test
    fun v1ToCurrentKeepsQueuedReports() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        val file = context.getDatabasePath("migrate.db")
        createFromSchema(file, 1)
        SQLiteDatabase.openDatabase(file.path, null, SQLiteDatabase.OPEN_READWRITE).use { db ->
            db.execSQL(
                "INSERT INTO field_outbox_queue (client_id, kind, seq, uid, frame, http_body, status, http_attempts, " +
                    "http_maybe_delivered, sms_attempts, created_at, updated_at) " +
                    "VALUES ('c1', 'NEED', 7, 'U1', 'Q|007|U1|x|y|ABCD', '{}', 'QUEUED', 0, 0, 0, 1, 1)",
            )
        }

        val migrated = Room.databaseBuilder(context, PactDatabase::class.java, "migrate.db").build()
        try {
            val item = migrated.outbox().byClientId("c1")!!
            assertEquals(7, item.seq)
            assertEquals(OutboxStatus.QUEUED, item.status)
            assertEquals("", item.smsTried)
            assertEquals(4, migrated.openHelper.readableDatabase.version)
            assertEquals(emptyList<Mission>(), migrated.missions().all("ORG1"))
        } finally {
            migrated.close()
        }
    }

    @Test
    fun v2ToV3AddsMissions() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        val file = context.getDatabasePath("migrate2.db")
        createFromSchema(file, 2)
        val migrated = Room.databaseBuilder(context, PactDatabase::class.java, "migrate2.db").build()
        try {
            migrated.missions().upsert(Mission("M1", "ORG1", "W:2", 13.08, 80.27, 30, "assigned", null, "sms", 1))
            assertEquals("W:2", migrated.missions().byId("M1")!!.items)
        } finally {
            migrated.close()
        }
    }

    @Test
    fun v3ToV4AddsReportCoordinates() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Application>()
        val file = context.getDatabasePath("migrate3.db")
        createFromSchema(file, 3)
        SQLiteDatabase.openDatabase(file.path, null, SQLiteDatabase.OPEN_READWRITE).use { db ->
            db.execSQL(
                "INSERT INTO submitted_reports (client_id, uid, seq, situation, urgency, headcount_code, needs, created_at, updated_at) " +
                    "VALUES ('c1', 'U1', 3, '1', 'C', '2', 'W', 1, 1)",
            )
        }
        val migrated = Room.databaseBuilder(context, PactDatabase::class.java, "migrate3.db").build()
        try {
            val r = migrated.reports().byClientId("c1")!!
            assertEquals(3, r.seq)
            assertEquals(null, r.lat) // older reports simply have no pin
        } finally {
            migrated.close()
        }
    }
}
