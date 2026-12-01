package com.uzyiot.mymusic;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.view.KeyEvent;
import android.view.View;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * 安卓壳：一个全屏 WebView 装服务端的播放器页面。
 * 服务端地址存在 SharedPreferences，连不上时显示错误页可改地址；
 * 长按桌面图标 →「服务器地址」也能改（res/xml/shortcuts.xml）。
 */
public class MainActivity extends Activity {

    private static final String PREFS = "my_music";
    private static final String KEY_URL = "url";

    private WebView web;
    private LinearLayout errorPanel;
    private TextView errorUrl;
    private TextView errorDetail;
    private SharedPreferences prefs;
    private String currentUrl;
    private boolean hadError;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        currentUrl = normalize(prefs.getString(KEY_URL, BuildConfig.DEFAULT_URL));
        setContentView(R.layout.activity_main);

        web = findViewById(R.id.web);
        errorPanel = findViewById(R.id.error_panel);
        errorUrl = findViewById(R.id.error_url);
        errorDetail = findViewById(R.id.error_detail);

        findViewById(R.id.btn_retry).setOnClickListener(v -> load(currentUrl));
        findViewById(R.id.btn_server).setOnClickListener(v -> showSettings());

        configureWeb();
        load(currentUrl);

        Intent it = getIntent();
        if (it != null && it.getBooleanExtra("open_settings", false)) showSettings();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (intent != null && intent.getBooleanExtra("open_settings", false)) showSettings();
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void configureWeb() {
        web.setBackgroundColor(Color.parseColor("#08080A"));

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);   // 页面进入即自动播第一首
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        s.setSupportZoom(false);
        s.setBuiltInZoomControls(false);
        s.setDisplayZoomControls(false);
        s.setLoadsImagesAutomatically(true);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);

        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return openExternal(request.getUrl());
            }

            // API 23 走这个旧回调
            @SuppressWarnings("deprecation")
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                return openExternal(Uri.parse(url));
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                // 加载失败后 WebView 也会回调 onPageFinished，别把错误页盖掉
                if (!hadError) hideError();
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    hadError = true;
                    showError(String.valueOf(error.getDescription()));
                }
            }
        });
    }

    private boolean openExternal(Uri u) {
        String scheme = u.getScheme() == null ? "" : u.getScheme();
        if (scheme.equals("http") || scheme.equals("https")) return false;
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, u));
        } catch (Exception ignored) {
            // 没有能处理的应用就算了
        }
        return true;
    }

    private void load(String url) {
        currentUrl = normalize(url);
        hadError = false;
        hideError();
        // 别把这次失败留在返回栈里，否则按返回会退回到打不开的那一页
        web.clearHistory();
        web.loadUrl(currentUrl);
    }

    private void showError(String detail) {
        errorUrl.setText(currentUrl);
        errorDetail.setText(detail);
        errorPanel.setVisibility(View.VISIBLE);
    }

    private void hideError() {
        errorPanel.setVisibility(View.GONE);
    }

    private void showSettings() {
        final EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(currentUrl);
        input.setSelection(input.getText().length());
        input.setHint(R.string.settings_hint);

        new AlertDialog.Builder(this)
                .setTitle(R.string.settings_title)
                .setMessage(R.string.settings_hint)
                .setView(input)
                .setPositiveButton(R.string.save, (d, w) -> {
                    String url = normalize(input.getText().toString());
                    if (url.isEmpty()) return;
                    prefs.edit().putString(KEY_URL, url).apply();
                    load(url);
                })
                .setNegativeButton(R.string.cancel, null)
                .show();
    }

    private static String normalize(String raw) {
        String url = raw == null ? "" : raw.trim();
        if (url.isEmpty()) return "";
        if (!url.contains("://")) url = "http://" + url;
        while (url.endsWith("/")) url = url.substring(0, url.length() - 1);
        return url;
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        if (keyCode == KeyEvent.KEYCODE_BACK) {
            if (errorPanel.getVisibility() == View.VISIBLE) {
                finish();
                return true;
            }
            if (web.canGoBack()) {
                web.goBack();
                return true;
            }
        }
        return super.onKeyDown(keyCode, event);
    }

    @Override
    protected void onDestroy() {
        if (web != null) {
            web.loadUrl("about:blank");
            web.destroy();
        }
        super.onDestroy();
    }
}
