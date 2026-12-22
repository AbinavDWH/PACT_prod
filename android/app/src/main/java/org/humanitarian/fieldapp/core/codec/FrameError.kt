package org.humanitarian.fieldapp.core.codec

/**
 * A frame that breaks the protocol. [code] is one of spec.error_order in
 * shared/golden_vectors.json; [field] is set only for BAD_FIELD and BAD_HMAC.
 */
class FrameError(val code: String, val field: String? = null) :
    IllegalArgumentException(if (field != null) "$code: $field" else code)
