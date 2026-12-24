package pl.minoshealth.app.ui

import android.annotation.SuppressLint
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.io.ByteArrayInputStream
import java.io.IOException
import java.util.concurrent.ExecutorService
import org.json.JSONException
import org.json.JSONObject
import pl.minoshealth.app.engine.Answer
import pl.minoshealth.app.engine.EngineHost

const val ORIGIN = "https://minoshealth.pl"
private const val MAX_POST_CHARACTERS = 256 * 1024

/**
 * One of the site's own pages, answered by the engine on the phone.
 *
 * Every request is answered here, so no page can reach the network: site files
 * come from the app's assets, everything else on the origin from the engine,
 * and any other host gets an empty refusal.
 */
@SuppressLint("SetJavaScriptEnabled", "ViewConstructor")
class MinosPage(
    context: Context,
    private val engine: EngineHost,
    private val executor: ExecutorService,
    private val onNative: (path: String, fragment: String?) -> Unit,
    private val onMoved: () -> Unit,
    private val onLost: () -> Unit,
) : WebView(context) {
    private val style = context.assets.open("app.css").use { it.readBytes().toString(Charsets.UTF_8) }
    private val script = context.assets.open("app.js").use { it.readBytes().toString(Charsets.UTF_8) }

    init {
        setBackgroundColor(Color.parseColor("#F3F5F7"))
        settings.javaScriptEnabled = true
        settings.domStorageEnabled = true
        settings.allowFileAccess = false
        settings.allowContentAccess = false
        settings.setGeolocationEnabled(false)
        settings.cacheMode = WebSettings.LOAD_NO_CACHE
        settings.mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        webViewClient = Client()
        if (WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT) &&
            WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
        ) {
            // Why: an intercepted request does not carry its body, so POST lookups come through this channel.
            WebViewCompat.addWebMessageListener(this, "minosEngine", setOf(ORIGIN)) { _, message, _, isMainFrame, reply ->
                val text = message.data
                if (isMainFrame && text != null && text.length <= MAX_POST_CHARACTERS) {
                    executor.execute {
                        val answer = post(text)
                        post { reply.postMessage(answer) }
                    }
                }
            }
            WebViewCompat.addDocumentStartJavaScript(
                this,
                script.replace("\"__STYLE__\"", JSONObject.quote(style)),
                setOf(ORIGIN),
            )
        }
    }

    fun open(path: String) = loadUrl(ORIGIN + path)

    private fun post(message: String): String {
        val reply = JSONObject()
        try {
            val call = JSONObject(message)
            reply.put("id", call.getInt("id"))
            val path = call.getString("path")
            val allowed = path == "/api/v1/search" || path == "/api/v1/group"
            val answer = if (allowed) engine.request("POST", path, call.getString("body").toByteArray()) else null
            reply.put("status", answer?.status ?: 404)
            reply.put("body", answer?.body?.toString(Charsets.UTF_8) ?: "{}")
        } catch (error: JSONException) {
            reply.put("status", 400).put("body", "{}")
        } catch (error: IOException) {
            reply.put("status", 503).put("body", "{}")
        }
        return reply.toString()
    }

    private inner class Client : WebViewClient() {
        override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
            val url = request.url
            if (url.scheme == "https" && url.host == Uri.parse(ORIGIN).host) {
                val path = url.path.orEmpty()
                if (path != "/" && path != "/gruper") return false
                onNative(path, url.fragment)
                return true
            }
            if (request.hasGesture() && url.scheme in setOf("https", "mailto")) {
                try {
                    context.startActivity(Intent(Intent.ACTION_VIEW, url).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                } catch (error: ActivityNotFoundException) {
                    return true
                }
            }
            return true
        }

        override fun doUpdateVisitedHistory(view: WebView, url: String, isReload: Boolean) = onMoved()

        // Why: unanswered, a renderer that crashes or is reclaimed for memory takes the app and the open case with it.
        override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
            onLost()
            return true
        }

        override fun onPageFinished(view: WebView, url: String) = onMoved()

        override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse {
            val url = request.url
            if (url.scheme != "https" || url.host != Uri.parse(ORIGIN).host || request.method != "GET") return refused()
            val path = url.path.orEmpty()
            asset(path)?.let { return it }
            return try {
                served(follow(url.encodedPath.orEmpty()))
            } catch (error: IOException) {
                refused()
            }
        }
    }

    /** A page cannot be handed a redirect, so the target's content is served at once. */
    private fun follow(path: String): Answer {
        var answer = engine.request("GET", path)
        repeat(3) {
            if (answer.status !in 300..399 || !answer.location.startsWith("/")) return answer
            answer = engine.request("GET", answer.location)
        }
        return answer
    }

    private fun asset(path: String): WebResourceResponse? {
        val name = PAGES[path] ?: path.removePrefix("/")
        if (name.isEmpty() || ".." in name) return null
        val stream = try {
            context.assets.open("web/$name")
        } catch (error: IOException) {
            return null
        }
        val type = TYPES[name.substringAfterLast('.')] ?: "application/octet-stream"
        return WebResourceResponse(type, "utf-8".takeIf { type.startsWith("text") }, 200, "OK", HEADERS, stream)
    }

    private fun served(answer: Answer): WebResourceResponse {
        val status = if (answer.status in 300..399) 502 else answer.status
        val type = answer.contentType.substringBefore(';').trim()
        return WebResourceResponse(type, "utf-8", status, "Minos", HEADERS, ByteArrayInputStream(answer.body))
    }

    private fun refused() =
        WebResourceResponse("text/plain", "utf-8", 403, "Offline", HEADERS, ByteArrayInputStream(ByteArray(0)))

    private companion object {
        val PAGES = mapOf(
            "/gruper" to "grouper.html",
            "/slowniki" to "dictionaries.html",
            "/polityka-prywatnosci" to "privacy-policy.html",
            "/regulamin" to "terms.html",
        )
        val TYPES = mapOf(
            "html" to "text/html",
            "css" to "text/css",
            "js" to "text/javascript",
            "woff2" to "font/woff2",
            "svg" to "image/svg+xml",
            "jpg" to "image/jpeg",
            "png" to "image/png",
        )
        val HEADERS = mapOf(
            "Cache-Control" to "no-store",
            "X-Content-Type-Options" to "nosniff",
            // Why: a second lock on the promise that no page contacts the network.
            "Content-Security-Policy" to "default-src 'self'; style-src 'self' 'unsafe-inline'; " +
                "script-src 'self' 'unsafe-inline'; img-src 'self' data:; form-action 'none'",
        )
    }
}
