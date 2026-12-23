package org.humanitarian.fieldapp.field.map

import android.content.Context
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.suspendCancellableCoroutine
import org.maplibre.android.MapLibre
import org.maplibre.android.geometry.LatLngBounds
import org.maplibre.android.offline.OfflineManager
import org.maplibre.android.offline.OfflineRegion
import org.maplibre.android.offline.OfflineRegionError
import org.maplibre.android.offline.OfflineRegionStatus
import org.maplibre.android.offline.OfflineTilePyramidRegionDefinition
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

/** A downloaded (or partly downloaded) map area. */
data class OfflineArea(val id: Long, val name: String, val createdAt: Long, val tiles: Long)

sealed interface DownloadProgress {
    data class Running(val done: Long, val required: Long, val bytes: Long) : DownloadProgress
    data class Done(val bytes: Long) : DownloadProgress
    data class Failed(val reason: String) : DownloadProgress
}

/** Offline map storage, as the map screen needs it (faked in tests). */
interface OfflineAreaStore {
    suspend fun list(): List<OfflineArea>
    fun download(name: String, styleUrl: String, plan: DownloadPlan, pixelRatio: Float, now: Long): Flow<DownloadProgress>
    suspend fun delete(id: Long)
}

/** MapLibre offline regions, wrapped in coroutines. Must be used from the main thread. */
class OfflineAreas(context: Context) : OfflineAreaStore {
    private val app = context.applicationContext
    private val manager: OfflineManager by lazy {
        MapLibre.getInstance(app)
        OfflineManager.getInstance(app)
    }

    override suspend fun list(): List<OfflineArea> = regions().map { r ->
        val meta = AreaMeta.decode(r.metadata)
        OfflineArea(r.id, meta?.name ?: "Area ${r.id}", meta?.createdAt ?: 0, meta?.tiles ?: 0)
    }.sortedByDescending { it.createdAt }

    /**
     * Download [plan] using the tiles of [styleUrl]. The flow ends when the download completes
     * or fails; cancelling the collector pauses it (MapLibre resumes a paused region later).
     */
    override fun download(name: String, styleUrl: String, plan: DownloadPlan, pixelRatio: Float, now: Long): Flow<DownloadProgress> = callbackFlow {
        val b = plan.bounds
        val definition = OfflineTilePyramidRegionDefinition(
            styleUrl, LatLngBounds.from(b.north, b.east, b.south, b.west),
            plan.minZoom.toDouble(), plan.maxZoom.toDouble(), pixelRatio,
        )
        var region: OfflineRegion? = null
        manager.createOfflineRegion(definition, AreaMeta(name, now, plan.tiles).encode(), object : OfflineManager.CreateOfflineRegionCallback {
            override fun onCreate(offlineRegion: OfflineRegion) {
                region = offlineRegion
                offlineRegion.setObserver(object : OfflineRegion.OfflineRegionObserver {
                    override fun onStatusChanged(status: OfflineRegionStatus) {
                        if (status.isComplete) {
                            trySend(DownloadProgress.Done(status.completedResourceSize))
                            offlineRegion.setDownloadState(OfflineRegion.STATE_INACTIVE)
                            close()
                        } else {
                            trySend(DownloadProgress.Running(status.completedResourceCount, status.requiredResourceCount, status.completedResourceSize))
                        }
                    }

                    override fun onError(error: OfflineRegionError) {
                        // Network hiccups are retried by MapLibre; only report them.
                        trySend(DownloadProgress.Failed("${error.reason}: ${error.message}"))
                    }

                    override fun mapboxTileCountLimitExceeded(limit: Long) {
                        trySend(DownloadProgress.Failed("Area too large (over $limit tiles). Zoom in and try again."))
                        offlineRegion.setDownloadState(OfflineRegion.STATE_INACTIVE)
                        close()
                    }
                })
                offlineRegion.setDownloadState(OfflineRegion.STATE_ACTIVE)
            }

            override fun onError(error: String) {
                trySend(DownloadProgress.Failed(error))
                close()
            }
        })
        awaitClose {
            region?.setObserver(null)
            region?.setDownloadState(OfflineRegion.STATE_INACTIVE)
        }
    }

    override suspend fun delete(id: Long) {
        val region = regions().firstOrNull { it.id == id } ?: return
        suspendCancellableCoroutine { cont ->
            region.delete(object : OfflineRegion.OfflineRegionDeleteCallback {
                override fun onDelete() = cont.resume(Unit)
                override fun onError(error: String) = cont.resumeWithException(IllegalStateException(error))
            })
        }
    }

    private suspend fun regions(): List<OfflineRegion> = suspendCancellableCoroutine { cont ->
        manager.listOfflineRegions(object : OfflineManager.ListOfflineRegionsCallback {
            override fun onList(offlineRegions: Array<OfflineRegion>?) = cont.resume(offlineRegions?.toList().orEmpty())
            override fun onError(error: String) = cont.resumeWithException(IllegalStateException(error))
        })
    }
}
