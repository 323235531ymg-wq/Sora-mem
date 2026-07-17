package com.example.sora;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.os.Bundle;
import android.util.Log;
import android.view.View;
import android.webkit.JavascriptInterface;
import android.webkit.WebView;

import androidx.webkit.WebSettingsCompat;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;
import androidx.webkit.WebViewRenderProcess;
import androidx.webkit.WebViewRenderProcessClient;
import androidx.core.content.ContextCompat;

import com.getcapacitor.BridgeActivity;

import org.json.JSONObject;

public class MainActivity extends BridgeActivity {
    private Boolean lastKnownSystemDark = null;
    private BroadcastReceiver themeReceiver;
    private volatile boolean readerSelectionActionsEnabled = false;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        WebView webView = getBridge().getWebView();
        webView.addJavascriptInterface(new AndroidThemeBridge(), "AndroidThemeBridge");
        webView.addJavascriptInterface(new SoraSignalsBridge(this), "SoraSignals");
        webView.addJavascriptInterface(new SoraReaderBridge(), "SoraReader");
        webView.addJavascriptInterface(new SoraDiagnosticsBridge(), "SoraDiagnostics");
        WebView.setWebContentsDebuggingEnabled(true);
        if (WebViewFeature.isFeatureSupported(WebViewFeature.WEB_VIEW_RENDERER_CLIENT_BASIC_USAGE)) {
            WebViewCompat.setWebViewRenderProcessClient(
                webView,
                ContextCompat.getMainExecutor(this),
                new WebViewRenderProcessClient() {
                    @Override
                    public void onRenderProcessUnresponsive(WebView view, WebViewRenderProcess renderer) {
                        recordDiagnostic("webview_renderer_unresponsive", "renderer stopped responding");
                    }

                    @Override
                    public void onRenderProcessResponsive(WebView view, WebViewRenderProcess renderer) {
                        String report = recordDiagnostic("webview_renderer_responsive", "renderer resumed");
                        view.evaluateJavascript(
                            "window.dispatchEvent(new CustomEvent('sora-native-diagnostic',{detail:" + JSONObject.quote(report) + "}));",
                            null
                        );
                    }
                }
            );
        }
        // 让 WebView 的 prefers-color-scheme 真正跟随系统深浅色；
        // 配合 index.html 的 <meta name="color-scheme" content="light dark">，
        // WebView 只如实报告系统深浅值，不会强制反色网页内容（网页用 data-theme 自己处理）。
        if (WebViewFeature.isFeatureSupported(WebViewFeature.ALGORITHMIC_DARKENING)) {
            WebSettingsCompat.setAlgorithmicDarkeningAllowed(webView.getSettings(), true);
        }
    }

    @Override
    public void onStart() {
        super.onStart();
        // 前台时系统「自动」切深浅（日落定时那种）走的是系统级配置广播，
        // 此场景用户没操作、App 不 resume，Activity 的 onConfigurationChanged 可能不及时触发，
        // 导致要切个后台才跟上。注册 ACTION_CONFIGURATION_CHANGED 广播在前台兜底捕捉，立刻跟随。
        if (themeReceiver == null) {
            themeReceiver = new BroadcastReceiver() {
                @Override
                public void onReceive(Context context, Intent intent) {
                    notifySystemThemeChanged(getResources().getConfiguration(), false);
                }
            };
        }
        registerReceiver(themeReceiver, new IntentFilter(Intent.ACTION_CONFIGURATION_CHANGED));
    }

    @Override
    public void onStop() {
        super.onStop();
        if (themeReceiver != null) {
            try {
                unregisterReceiver(themeReceiver);
            } catch (IllegalArgumentException ignored) {
                // 未注册时忽略
            }
        }
    }

    @Override
    public void onResume() {
        super.onResume();
        // 后台切回前台时兜底同步一次（系统在后台改了深浅色的情况）。
        notifySystemThemeChanged(getResources().getConfiguration(), true);
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        // 前台实时切换：用系统传来的权威配置值，避免读到过期的 getResources()。
        notifySystemThemeChanged(newConfig, false);
    }

    boolean areReaderSelectionActionsEnabled() {
        return readerSelectionActionsEnabled;
    }

    void requestReaderHighlight() {
        WebView webView = getBridge().getWebView();
        if (webView == null) return;
        webView.post(() -> webView.evaluateJavascript(
            "window.dispatchEvent(new CustomEvent('sora-reader-highlight-request'));",
            null
        ));
    }

    // Web 侧调用置位；仅 Reader reading mode 为 true。
    public class SoraReaderBridge {
        @JavascriptInterface
        public void setSelectionActionsEnabled(boolean enabled) {
            readerSelectionActionsEnabled = enabled;
        }
    }

    private String recordDiagnostic(String kind, String payload) {
        String report = System.currentTimeMillis() + "|" + kind + "|" + (payload == null ? "" : payload);
        if (report.length() > 32000) report = report.substring(0, 32000);
        getSharedPreferences("sora_diagnostics", MODE_PRIVATE)
            .edit()
            .putString("last_report", report)
            .apply();
        Log.e("SoraDiagnostics", report);
        return report;
    }

    public class SoraDiagnosticsBridge {
        @JavascriptInterface
        public void report(String payload) {
            recordDiagnostic("javascript", payload);
        }

        @JavascriptInterface
        public String getLastReport() {
            return getSharedPreferences("sora_diagnostics", MODE_PRIVATE)
                .getString("last_report", "");
        }
    }

    public class AndroidThemeBridge {
        @JavascriptInterface
        public void setTheme(String theme) {
            runOnUiThread(() -> applyThemeBackground(theme));
        }
    }

    private void applyThemeBackground(String theme) {
        String color = "dark".equals(theme)
            ? "#1C1B1A"
            : "work".equals(theme)
                ? "#f8f9fa"
                : "custom".equals(theme)
                    ? "#edf0f2"
                    : "#fbfaf7";
        int parsedColor = Color.parseColor(color);

        View root = findViewById(getResources().getIdentifier("sora_root", "id", getPackageName()));
        if (root != null) {
            root.setBackgroundColor(parsedColor);
        }

        WebView webView = getBridge().getWebView();
        if (webView != null) {
            webView.setBackgroundColor(parsedColor);
        }

        getWindow().setBackgroundDrawable(new ColorDrawable(parsedColor));
        getWindow().getDecorView().setBackgroundColor(parsedColor);
    }

    private void notifySystemThemeChanged(Configuration configuration, boolean force) {
        boolean isDark = (configuration.uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
        if (!force && lastKnownSystemDark != null && lastKnownSystemDark == isDark) {
            return;
        }
        WebView webView = getBridge().getWebView();
        if (webView == null) {
            return;
        }

        lastKnownSystemDark = isDark;
        // 只派发事件给网页（web 侧 syncAutoTheme 读 event.detail.dark）；
        // 不再写 window.__soraNativePrefersDark（web 侧已不读它，避免残留死状态）。
        String script = "window.dispatchEvent(new CustomEvent('sora-native-color-scheme-change',{detail:{dark:" + isDark + "}}));";
        webView.post(() -> webView.evaluateJavascript(script, null));
    }
}
