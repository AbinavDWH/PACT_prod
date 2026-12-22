package org.humanitarian.fieldapp.core.sync

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.mockwebserver.MockWebServer
import org.humanitarian.fieldapp.core.network.NetworkModule
import org.humanitarian.fieldapp.core.network.PactApi
import retrofit2.Retrofit
import retrofit2.converter.kotlinx.serialization.asConverterFactory
import java.util.concurrent.TimeUnit

fun MockWebServer.pactApi(readTimeoutMs: Long = 2_000): PactApi = Retrofit.Builder()
    .baseUrl(url("/"))
    .client(OkHttpClient.Builder().readTimeout(readTimeoutMs, TimeUnit.MILLISECONDS).build())
    .addConverterFactory(NetworkModule.json.asConverterFactory("application/json".toMediaType()))
    .build()
    .create(PactApi::class.java)
