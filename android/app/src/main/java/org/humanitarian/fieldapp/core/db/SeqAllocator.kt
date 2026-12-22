package org.humanitarian.fieldapp.core.db

/**
 * Monotonic frame sequence numbers (1..9999, then wraps to 1). One counter per signed-in uid,
 * shared by Q and S frames, so (sender, seq) is unique inside the backend's 24 h dedupe window.
 * A field user would need ~10k frames in a day to collide.
 */
class SeqAllocator(private val db: PactDatabase) {
    suspend fun next(uid: String): Int = db.transaction {
        val key = "seq:$uid"
        val last = db.syncMeta().get(key)?.toIntOrNull() ?: 0
        val next = if (last >= MAX) 1 else last + 1
        db.syncMeta().put(SyncMeta(key, next.toString()))
        next
    }

    companion object { const val MAX = 9999 }
}
