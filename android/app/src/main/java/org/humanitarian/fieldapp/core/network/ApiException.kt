package org.humanitarian.fieldapp.core.network

import kotlinx.serialization.decodeFromString
import kotlinx.serialization.json.Json
import retrofit2.HttpException

/** Gateway error code/message parsed from an HTTP error body (ErrorResponse in the OpenAPI spec). */
fun HttpException.apiError(json: Json = NetworkModule.json): ApiErrorBody? =
    runCatching { response()?.errorBody()?.string()?.let { json.decodeFromString<ApiErrorBody>(it) } }.getOrNull()
