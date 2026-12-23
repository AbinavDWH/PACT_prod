package org.humanitarian.fieldapp.relay

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.atomic.AtomicBoolean

/** [GatewaySocketOpener] on OkHttp. [request] builds the upgrade request (URL carries the token). */
class OkHttpGatewaySocketOpener(
    private val client: OkHttpClient,
    private val request: (idToken: String) -> Request,
) : GatewaySocketOpener {
    override fun open(idToken: String, events: (SocketEvent) -> Unit): GatewaySocket {
        val ended = AtomicBoolean(false)
        fun end(code: Int?) { if (ended.compareAndSet(false, true)) events(SocketEvent.Ended(code)) }

        val ws = client.newWebSocket(request(idToken), object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) = events(SocketEvent.Opened)
            override fun onMessage(webSocket: WebSocket, text: String) = events(SocketEvent.Message(text))
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                end(null)
            }
            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) = end(null)
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                // A refused upgrade (401/403 from $connect) arrives here with the HTTP response.
                end(response?.code)
                response?.close()
            }
        })
        return object : GatewaySocket {
            override fun send(text: String): Boolean = !ended.get() && ws.send(text)
            override fun close() {
                if (!ws.close(1000, null)) ws.cancel()
            }
        }
    }
}
