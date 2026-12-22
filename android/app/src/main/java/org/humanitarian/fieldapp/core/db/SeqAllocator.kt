package org.humanitarian.fieldapp.core.db

/**
 * Monotonic frame sequence numbers (1..9999, then wraps to 1). One counter per signed-in uid,
 * shared by Q and S frames, so (sender, seq) is unique inside the backend's 24 h dedupe window.
 * A field user would need ~10k frames in a day to collide.
 */
class SeqAllocator(private val db: PactDatabase) {
    /**
     * Next number for [uid]. [above] is the highest seq the server already holds for the
     * target (a match's status_seq): S updates are applied only when their seq is higher.
     */
    suspend fun next(uid: String, above: Int = 0): Int = db.transaction {
        val key = "seq:$uid"
        val last = maxOf(db.syncMeta().get(key)?.toIntOrNull() ?: 0, above)
        val next = if (last >= MAX) 1 else last + 1
        db.syncMeta().put(SyncMeta(key, next.toString()))
        next
    }

    companion object { const val MAX = 9999 }
}
