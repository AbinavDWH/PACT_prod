package org.humanitarian.fieldapp.core.codec

import android.content.Context

/** Single FrameCodec for the process, built from the taxonomy.json bundled from shared/. */
object CodecProvider {
    @Volatile private var codec: FrameCodec? = null

    fun get(context: Context): FrameCodec = codec ?: synchronized(this) {
        codec ?: FrameCodec(
            Taxonomy.parse(context.applicationContext.assets.open("taxonomy.json").bufferedReader().use { it.readText() }),
        ).also { codec = it }
    }
}
