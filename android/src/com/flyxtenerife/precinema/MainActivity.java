package com.flyxtenerife.precinema;

import android.app.Activity;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.net.URL;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicReference;

/**
 * FlyX Precinema: finds the cinema PC on the Wi-Fi (port 8080) and shows its dashboard full screen.
 * The dashboard page itself lives on the PC, so it keeps updating without a new app.
 */
public class MainActivity extends Activity {
    private static final int PORT = 8080;
    private WebView web;
    private SharedPreferences prefs;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private volatile boolean searching = false;
    private volatile boolean onDashboard = false;

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences("precinema", MODE_PRIVATE);
        web = new WebView(this);
        web.setBackgroundColor(Color.BLACK);
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setCacheMode(WebSettings.LOAD_NO_CACHE);
        s.setMediaPlaybackRequiresUserGesture(false);
        web.addJavascriptInterface(new Bridge(), "App");
        web.setWebViewClient(new WebViewClient() {
            @Override
            public void onReceivedError(WebView v, WebResourceRequest req, WebResourceError err) {
                if (req.isForMainFrame() && onDashboard) {   // PC went away or changed address
                    onDashboard = false;
                    ui.postDelayed(MainActivity.this::search, 1500);
                }
            }
        });
        setContentView(web);
        immersive();
        search();
    }

    @Override
    protected void onResume() {
        super.onResume();
        immersive();
    }

    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) immersive();
    }

    @SuppressWarnings("deprecation")
    private void immersive() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN);
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        if (web.canGoBack()) web.goBack();       // never leave the app by accident
    }

    // ------------------------------------------------------------------ finding the PC
    private void status(String title, String detail, boolean showManual) {
        String html = "<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
            + "<style>body{margin:0;height:100vh;background:#000;color:#eee;font-family:sans-serif;display:flex;"
            + "flex-direction:column;align-items:center;justify-content:center;text-align:center}"
            + "h1{font:italic 800 56px sans-serif;margin:0;background:linear-gradient(180deg,#f6c56c,#c47a1c);"
            + "-webkit-background-clip:text;color:transparent}small{color:#d9a04a;letter-spacing:5px;font-weight:700}"
            + "h2{font-size:20px;margin:36px 0 6px}p{color:#999;margin:0 24px}"
            + ".sp{width:34px;height:34px;border:3px solid #333;border-top-color:#e3a84f;border-radius:50%;margin:26px auto 0;animation:r 1s linear infinite}"
            + "@keyframes r{to{transform:rotate(360deg)}}"
            + "input{margin-top:22px;padding:12px;font-size:18px;border-radius:10px;border:1px solid #444;background:#111;color:#fff;width:240px;text-align:center}"
            + "button{margin:12px 6px 0;padding:12px 20px;font-size:16px;border-radius:10px;border:0;background:#e3a84f;font-weight:700}"
            + "button.o{background:#222;color:#eee}</style></head><body>"
            + "<h1>FlyX</h1><small>TENERIFE</small><h2>" + title + "</h2><p>" + detail + "</p>"
            + (showManual
                ? "<input id='ip' placeholder='192.168.1.20' inputmode='decimal' value='" + prefs.getString("host", "") + "'>"
                  + "<div><button onclick=\"App.connect(document.getElementById('ip').value)\">Connect</button>"
                  + "<button class='o' onclick='App.retry()'>Search again</button></div>"
                : "<div class='sp'></div>")
            + "</body></html>";
        ui.post(() -> { onDashboard = false; web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null); });
    }

    private void open(String host) {
        prefs.edit().putString("host", host).apply();
        ui.post(() -> { onDashboard = true; web.loadUrl("http://" + host + ":" + PORT + "/"); });
    }

    /** True when this address answers like the precinema dashboard. */
    private static boolean isDashboard(String host, int timeoutMs) {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://" + host + ":" + PORT + "/api/version").openConnection();
            c.setConnectTimeout(timeoutMs);
            c.setReadTimeout(timeoutMs + 500);
            if (c.getResponseCode() != 200) return false;
            InputStream in = c.getInputStream();
            byte[] buf = new byte[256];
            int n = in.read(buf);
            return n > 0 && new String(buf, 0, n, "UTF-8").contains("\"version\"");
        } catch (Exception e) {
            return false;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    private void search() {
        if (searching) return;
        searching = true;
        status("Looking for the cinema PC…", "Make sure the tablet is on the same Wi-Fi as the PC.", false);
        new Thread(() -> {
            try {
                String last = prefs.getString("host", "");
                if (!last.isEmpty() && isDashboard(last, 1500)) { open(last); return; }
                String found = scan();
                if (found != null) { open(found); return; }
                status("Cinema PC not found",
                       "Is the PC switched on and the dashboard running? You can also type its address.", true);
            } finally {
                searching = false;
            }
        }).start();
    }

    /** Tries every address of the tablet's own Wi-Fi network (x.x.x.1 - x.x.x.254) at once. */
    private String scan() {
        List<String> prefixes = new ArrayList<>();
        try {
            for (NetworkInterface ni : Collections.list(NetworkInterface.getNetworkInterfaces())) {
                if (!ni.isUp() || ni.isLoopback()) continue;
                for (InetAddress a : Collections.list(ni.getInetAddresses())) {
                    if (a instanceof Inet4Address && a.isSiteLocalAddress()) {
                        String ip = a.getHostAddress();
                        String p = ip.substring(0, ip.lastIndexOf('.') + 1);
                        if (!prefixes.contains(p)) prefixes.add(p);
                    }
                }
            }
        } catch (Exception ignored) { }
        if (prefixes.isEmpty()) prefixes.add("192.168.1.");
        AtomicReference<String> hit = new AtomicReference<>();
        ExecutorService pool = Executors.newFixedThreadPool(64);
        for (String p : prefixes)
            for (int i = 1; i < 255; i++) {
                final String host = p + i;
                pool.execute(() -> { if (hit.get() == null && isDashboard(host, 700)) hit.compareAndSet(null, host); });
            }
        pool.shutdown();
        try {
            long end = System.currentTimeMillis() + 15000;
            while (hit.get() == null && !pool.isTerminated() && System.currentTimeMillis() < end)
                pool.awaitTermination(150, TimeUnit.MILLISECONDS);
        } catch (InterruptedException ignored) { }
        pool.shutdownNow();
        return hit.get();
    }

    private class Bridge {
        // the page asks for the screen to stay on only while a film plays (the end-of-film alarm needs it)
        @JavascriptInterface
        public void keepAwake(final boolean on) {
            ui.post(() -> {
                if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            });
        }

        @JavascriptInterface
        public void connect(String host) {
            final String h = host == null ? "" : host.trim().replace("http://", "").replaceAll(":\\d+.*$", "").replaceAll("/.*$", "");
            if (h.isEmpty()) return;
            status("Connecting to " + h + "…", "", false);
            new Thread(() -> {
                if (isDashboard(h, 2500)) open(h);
                else status("No dashboard at " + h, "Check the address shown by SETUP on the cinema PC.", true);
            }).start();
        }

        @JavascriptInterface
        public void retry() {
            prefs.edit().remove("host").apply();
            search();
        }
    }
}
