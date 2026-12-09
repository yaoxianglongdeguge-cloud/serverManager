package com.servermanager.app

import android.annotation.SuppressLint
import android.app.Activity
import android.content.Intent
import android.net.http.SslCertificate
import android.net.http.SslError
import android.os.Bundle
import android.view.KeyEvent
import android.view.ViewGroup
import android.webkit.SslErrorHandler
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import java.security.MessageDigest

class MainActivity : Activity() {

    private lateinit var web: WebView
    private var lastBack = 0L

    // 消息服务入口（云 sshd 转发 -> 隧道 -> Debian sm-console）
    private val baseUrl = "https://39.96.200.248:8443/"
    private val host = "39.96.200.248:8443"

    // 固定的自签名证书 SHA-256（防止中间人；证书轮换时同步更新这里）
    private val pinnedSha256 =
        "4DF1991364D95D5F5CD535CD7CBB58600FA711A62D27CD3BFBDDD4A9A7418047"

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        web = WebView(this)
        setContentView(web, ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT))

        web.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            // 关键：false = 布局宽度强制等于 WebView 宽度（按手机屏幕排版），避免桌面宽度渲染导致内容出屏
            useWideViewPort = false
            loadWithOverviewMode = false
            setSupportZoom(false)
            builtInZoomControls = false
            mediaPlaybackRequiresUserGesture = false
            cacheMode = WebSettings.LOAD_NO_CACHE
            mixedContentMode = WebSettings.MIXED_CONTENT_NEVER_ALLOW
        }
        web.setBackgroundColor(0xFFFFFFFF.toInt())  // 浅色主题：避免加载时黑闪

        web.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val url = request.url.toString()
                return if (url.contains(host)) {
                    false
                } else {
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, request.url))
                    } catch (_: Exception) {
                    }
                    true
                }
            }

            override fun onReceivedSslError(
                view: WebView, handler: SslErrorHandler, error: SslError
            ) {
                val fp = sha256Of(error.certificate)
                if (fp == pinnedSha256) {
                    handler.proceed()
                } else {
                    handler.cancel()
                    runOnUiThread {
                        Toast.makeText(this@MainActivity, "证书校验失败，已阻止连接", Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
        web.loadUrl(baseUrl)
    }

    private fun sha256Of(cert: SslCertificate?): String? {
        return try {
            val x509 = cert?.x509Certificate ?: return null
            MessageDigest.getInstance("SHA-256")
                .digest(x509.encoded)
                .joinToString("") { "%02X".format(it) }
        } catch (_: Exception) {
            null
        }
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            if (web.canGoBack()) {
                web.goBack()
                return true
            }
            val now = System.currentTimeMillis()
            if (now - lastBack > 2000) {
                lastBack = now
                Toast.makeText(this, "再按一次退出", Toast.LENGTH_SHORT).show()
                return true
            }
        }
        return super.onKeyDown(keyCode, event)
    }

    override fun onResume() {
        super.onResume()
        web.onResume()
    }

    override fun onPause() {
        web.onPause()
        super.onPause()
    }

    override fun onDestroy() {
        web.destroy()
        super.onDestroy()
    }
}
