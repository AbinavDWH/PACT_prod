package org.humanitarian.fieldapp.field.ack

import org.humanitarian.fieldapp.core.codec.DecodedFrame
import org.humanitarian.fieldapp.core.codec.FrameCodec
import org.humanitarian.fieldapp.core.codec.FrameError
import org.humanitarian.fieldapp.core.db.Mission
import org.humanitarian.fieldapp.core.db.PactDatabase

/** Who is signed in on this phone: the compact field uid and, for providers, the org id. */
data class Recipient(val fieldUid: String, val orgId: String?)

/**
 * Decides what an inbound SMS means for the field side (ABE-07). Only C| (receipts and match
 * results) and A| (provider allocations) are handled; Q|/S|/N|/G| belong to the relay.
 *
 * The backend sends these frames unsigned through a volunteer's phone, so the sender is
 * checked against the cached volunteer list. A C| from anyone else is ignored. An A| from an
 * unknown number is still kept (the relaying volunteer may not be in our top list) but is
 * flagged unconfirmed until GET /matches agrees.
 */
class FieldInbox(
    private val db: PactDatabase,
    private val codec: FrameCodec,
    private val onAck: suspend (DecodedFrame) -> Boolean,
    private val now: () -> Long = System::currentTimeMillis,
) {
    enum class Result { NOT_A_FRAME, BAD_FRAME, UNKNOWN_SENDER, NOT_FOR_ME, ACK, ACK_UNMATCHED, MISSION, MISSION_UNCONFIRMED }

    suspend fun handle(sender: String, text: String, me: Recipient): Result {
        val body = text.trim()
        if (!body.startsWith("C|") && !body.startsWith("A|")) return Result.NOT_A_FRAME
        val frame = try {
            codec.parse(body)
        } catch (_: FrameError) {
            return Result.BAD_FRAME
        }
        val known = isVolunteer(sender)
        return when (frame["type"]) {
            "C" -> when {
                !known -> Result.UNKNOWN_SENDER
                frame["uid"] != me.fieldUid && frame["uid"] != me.orgId -> Result.NOT_FOR_ME
                onAck(frame) -> Result.ACK
                else -> Result.ACK_UNMATCHED
            }
            "A" -> when {
                me.orgId == null || frame["org_id"] != me.orgId -> Result.NOT_FOR_ME
                else -> {
                    saveAllocation(frame, me.orgId, known)
                    if (known) Result.MISSION else Result.MISSION_UNCONFIRMED
                }
            }
            else -> Result.NOT_A_FRAME
        }
    }

    private suspend fun saveAllocation(frame: DecodedFrame, orgId: String, known: Boolean) = db.transaction {
        val matchId = frame["match_id"] as String
        val old = db.missions().byId(matchId)
        val items = Missions.parseItems(old?.items) + (frame["resource"] as String to frame["quantity"] as Int)
        db.missions().upsert(
            Mission(
                matchId = matchId, orgId = orgId, items = Missions.formatItems(items),
                lat = frame["lat"] as Double?, lon = frame["lon"] as Double?,
                etaMin = frame["eta_min"] as Int?,
                status = old?.status ?: "assigned", statusSeq = old?.statusSeq,
                // Once the server listed it, it stays confirmed.
                source = if (old?.source == Missions.SOURCE_HTTP) Missions.SOURCE_HTTP else if (known) Missions.SOURCE_SMS else Missions.SOURCE_SMS_UNCONFIRMED,
                updatedAt = now(),
            ),
        )
    }

    private suspend fun isVolunteer(sender: String): Boolean {
        val from = lastDigits(sender) ?: return false
        return db.gateways().all().any { lastDigits(it.phoneE164) == from }
    }

    companion object {
        /** Operators often drop the "+" or country code on delivery, so compare the last 10 digits. */
        fun lastDigits(phone: String): String? = phone.filter(Char::isDigit).takeLast(10).takeIf { it.length >= 7 }
    }
}

/** Helpers for the [Mission.items] text column ("W:12;M:3"). */
object Missions {
    const val SOURCE_HTTP = "http"
    const val SOURCE_SMS = "sms"
    const val SOURCE_SMS_UNCONFIRMED = "sms_unconfirmed"

    fun parseItems(text: String?): Map<String, Int> = text.orEmpty().split(';').filter { ':' in it }.associate {
        val (code, qty) = it.split(':', limit = 2)
        code to (qty.toIntOrNull() ?: 0)
    }

    fun formatItems(items: Map<String, Int>): String = items.entries.sortedBy { it.key }.joinToString(";") { "${it.key}:${it.value}" }
}
