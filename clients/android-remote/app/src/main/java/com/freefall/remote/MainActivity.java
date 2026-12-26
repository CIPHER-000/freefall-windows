package com.freefall.remote;

import android.Manifest;
import android.app.Activity;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.text.InputType;
import android.util.TypedValue;
import android.util.Log;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Native Freefall phone remote. It talks to the Windows tray app's loopback
 * phone server through a Tailscale Serve HTTPS address (or a private VPN URL).
 */
public class MainActivity extends Activity {
    private static final int REQ_AUDIO = 77;
    private static final int REQ_NOTIFICATIONS = 78;
    private static final int REQ_OVERLAY = 79;
    private static final String PREFS = "freefall_remote";
    private static final String KEY_URL = "base_url";
    private static final String KEY_TOKEN = "token";
    private static final int COLOR_INK = Color.parseColor("#0F172A");
    private static final int COLOR_MUTED = Color.parseColor("#64748B");
    private static final int COLOR_BLUE = Color.parseColor("#2563EB");
    private static final int COLOR_BG = Color.parseColor("#F8FAFC");
    private static final int COLOR_CARD = Color.parseColor("#FFFFFF");
    private static final String LOG_TAG = "FreefallRemote";
    private static final int REFRESH_PULL_DP = 72;

    private EditText urlInput;
    private EditText codeInput;
    private EditText taskInput;
    private TextView statusText;
    private TextView modeText;
    private TextView historyText;
    private Button pairButton;
    private Button sendButton;
    private Button talkButton;
    private Button stopButton;
    private Button floatingButton;
    private TextView responseStateText;
    private ScrollView pageScroll;
    private ScrollView responseScroll;
    private LinearLayout responseList;
    private TextView responseEmpty;
    private Switch fastModeSwitch;
    private TextView refreshHint;
    private ProgressBar refreshProgress;

    private SharedPreferences prefs;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newCachedThreadPool();
    private final Object recordLock = new Object();
    private final Object responseLock = new Object();

    private volatile String baseUrl = "";
    private volatile String token = "";
    private volatile String responseFeedId = "";
    private volatile long responseLastId = 0;
    private volatile long responseGeneration = 0;
    private volatile boolean responseStreamOn = false;
    private volatile HttpURLConnection responseConnection;
    private Thread responseThread;
    private volatile boolean activityResumed = false;
    private volatile boolean resolvingBaseUrl = false;
    private volatile boolean fastModeChanging = false;
    private volatile boolean modeSwitching = false;
    private volatile String pcMode = "";
    private boolean settingFastMode = false;
    private NotificationManager notificationManager;
    private static final String RESPONSE_CHANNEL_ID = "freefall_responses";
    private static final int RESPONSE_NOTIFICATION_ID = 8124;
    private boolean floatingWanted;
    private volatile boolean destroyed = false;
    private volatile boolean recording = false;
    private volatile boolean busy = false;
    private boolean refreshing = false;
    private boolean refreshPulling = false;
    private boolean refreshStartedInResponse = false;
    private float refreshDownY = 0f;

    private AudioRecord recorder;
    private Thread recordThread;
    private ByteArrayOutputStream pcm;

    private final Runnable poller = new Runnable() {
        @Override
        public void run() {
            if (destroyed || token == null || token.isEmpty()) return;
            io.execute(() -> {
                ApiResult result;
                try {
                    result = request("GET", "/api/state", null, "application/json");
                } catch (Exception exc) {
                    ui(() -> setStatus("Connection error: " + exc.getMessage()));
                    scheduleNextPoll();
                    return;
                }
                if (result.status == 401) {
                    token = "";
                    prefs.edit().remove(KEY_TOKEN).apply();
                    stopResponseStream();
                    ui(() -> {
                        setStatus("Pairing expired. Enter the new code from the PC and press Pair.");
                        setResponseState("Pairing expired");
                        sendButton.setEnabled(true);
                    });
                    return;
                }
                final ApiResult finalResult = result;
                ui(() -> applyState(finalResult));
                scheduleNextPoll();
            });
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Window window = getWindow();
        window.setStatusBarColor(Color.parseColor("#0F172A"));
        window.setNavigationBarColor(Color.parseColor("#0F172A"));
        prefs = getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        notificationManager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        createResponseChannel();
        baseUrl = prefs.getString(KEY_URL, "");
        token = prefs.getString(KEY_TOKEN, "");
        buildUi();
        updateFloatingButton();
        if (!baseUrl.isEmpty()) urlInput.setText(baseUrl);
        if (!token.isEmpty()) {
            setStatus("Connecting...");
            final String loadedBase = baseUrl;
            if (PortFallback.alternateBase(loadedBase) != null) {
                resolvingBaseUrl = true;
                io.execute(() -> {
                    String resolved = PortFallback.resolvePreferred(loadedBase);
                    if (!resolved.equals(loadedBase)) {
                        baseUrl = resolved;
                        prefs.edit().putString(KEY_URL, resolved).apply();
                        ui(() -> {
                            if (urlInput != null) urlInput.setText(resolved);
                        });
                    }
                    resolvingBaseUrl = false;
                    ui(() -> {
                        startPolling();
                        if (!responseStreamOn) startResponseStream();
                    });
                });
            } else {
                startPolling();
            }
        } else {
            setStatus("Not paired. Enter the PC address and pairing code from Settings > Behaviour > Phone access.");
            if (responseStateText != null) responseStateText.setText("Not connected");
        }
        if (prefs.getBoolean("floating_enabled", false)
                && Settings.canDrawOverlays(this)
                && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            startFloatingService();
        }
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this) {
            @Override
            public boolean onInterceptTouchEvent(MotionEvent event) {
                // Do not steal a vertical drag that starts inside the Live
                // Response feed. That feed is its own scroll view and must be
                // able to show the full text of long replies.
                if (responseScroll != null
                        && pointInView(responseScroll, event.getRawX(), event.getRawY())) {
                    return false;
                }
                return super.onInterceptTouchEvent(event);
            }
        };
        pageScroll = scroll;
        scroll.setBackgroundColor(COLOR_BG);
        scroll.setFillViewport(true);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(22), dp(20), dp(30));
        root.setBackgroundColor(COLOR_BG);
        scroll.addView(root);
        setContentView(scroll);
        scroll.setFocusableInTouchMode(true);
        scroll.requestFocus();

        TextView title = text("Freefall Remote", 26, COLOR_INK, true);
        root.addView(title);
        TextView subtitle = text("Talk to Freefall on your PC from your phone.", 14, COLOR_MUTED, false);
        addWithTop(root, subtitle, 4);

        LinearLayout refreshRow = new LinearLayout(this);
        refreshRow.setOrientation(LinearLayout.HORIZONTAL);
        refreshRow.setGravity(Gravity.CENTER_VERTICAL);
        refreshProgress = new ProgressBar(this, null, android.R.attr.progressBarStyleSmall);
        refreshProgress.setIndeterminate(true);
        refreshProgress.setVisibility(View.GONE);
        refreshRow.addView(refreshProgress, new LinearLayout.LayoutParams(dp(18), dp(18)));
        refreshHint = hint("Pull down at the top to refresh");
        LinearLayout.LayoutParams refreshHintParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        refreshHintParams.leftMargin = dp(8);
        refreshRow.addView(refreshHint, refreshHintParams);
        addWithTop(root, refreshRow, 8);

        statusText = text("Starting...", 14, COLOR_BLUE, true);
        addWithTop(root, statusText, 16);
        modeText = text("", 12, COLOR_MUTED, true);
        modeText.setVisibility(View.GONE);
        addWithTop(root, modeText, 4);

        LinearLayout responseCard = new LinearLayout(this);
        responseCard.setOrientation(LinearLayout.VERTICAL);
        responseCard.setPadding(dp(14), dp(14), dp(14), dp(12));
        responseCard.setBackground(roundedBox(COLOR_CARD, 16, Color.parseColor("#E2E8F0")));
        LinearLayout responseHeader = new LinearLayout(this);
        responseHeader.setOrientation(LinearLayout.HORIZONTAL);
        responseHeader.setGravity(Gravity.CENTER_VERTICAL);
        TextView responseTitle = text("LIVE RESPONSE", 12, COLOR_MUTED, true);
        responseTitle.setLetterSpacing(0.08f);
        responseHeader.addView(responseTitle, new LinearLayout.LayoutParams(0,
                LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        responseStateText = text("Connecting...", 12, COLOR_BLUE, false);
        responseHeader.addView(responseStateText);
        responseCard.addView(responseHeader);
        responseScroll = new ScrollView(this);
        responseScroll.setFillViewport(true);
        responseScroll.setVerticalScrollBarEnabled(true);
        responseScroll.setScrollbarFadingEnabled(false);
        responseScroll.setNestedScrollingEnabled(true);
        responseScroll.setOnTouchListener((view, event) -> {
            if (event.getActionMasked() == MotionEvent.ACTION_DOWN) {
                view.getParent().requestDisallowInterceptTouchEvent(true);
            } else if (event.getActionMasked() == MotionEvent.ACTION_UP
                    || event.getActionMasked() == MotionEvent.ACTION_CANCEL) {
                view.getParent().requestDisallowInterceptTouchEvent(false);
            }
            return false;
        });
        LinearLayout.LayoutParams scrollParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(220));
        scrollParams.topMargin = dp(8);
        responseCard.addView(responseScroll, scrollParams);
        responseList = new LinearLayout(this);
        responseList.setOrientation(LinearLayout.VERTICAL);
        responseList.setPadding(0, dp(2), 0, dp(4));
        responseEmpty = text("Replies from Freefall will appear here.", 13, COLOR_MUTED, false);
        responseEmpty.setPadding(dp(2), dp(6), dp(2), dp(6));
        responseList.addView(responseEmpty);
        responseScroll.addView(responseList, new ScrollView.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        View responseDivider = new View(this);
        responseDivider.setBackgroundColor(Color.parseColor("#E2E8F0"));
        LinearLayout.LayoutParams dividerParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(1));
        dividerParams.topMargin = dp(10);
        dividerParams.bottomMargin = dp(10);
        responseCard.addView(responseDivider, dividerParams);
        LinearLayout fastRow = new LinearLayout(this);
        fastRow.setOrientation(LinearLayout.HORIZONTAL);
        fastRow.setGravity(Gravity.CENTER_VERTICAL);
        TextView fastLabel = text("Fast mode on PC", 14, COLOR_INK, false);
        fastRow.addView(fastLabel, new LinearLayout.LayoutParams(0,
                LinearLayout.LayoutParams.WRAP_CONTENT, 1));
        fastModeSwitch = new Switch(this);
        fastModeSwitch.setText("");
        fastModeSwitch.setContentDescription("Fast mode on the PC");
        fastModeSwitch.setEnabled(false);
        fastModeSwitch.setOnCheckedChangeListener((buttonView, isChecked) -> {
            if (settingFastMode) return;
            changeFastMode(isChecked);
        });
        fastRow.addView(fastModeSwitch);
        responseCard.addView(fastRow);
        addWithTop(responseCard, hint("Local safety checks and lighter frames. Changing this restarts the PC brain."), 2);
        addWithTop(root, responseCard, 16);

        root.addView(section("FLOATING TALK BUTTON"));
        floatingButton = button("Show floating talk button", COLOR_BLUE, Color.WHITE);
        addWithTop(root, floatingButton, 4);
        floatingButton.setOnClickListener(v -> toggleFloating());
        addWithTop(root, hint(
                "Keep the Freefall parachute over other apps. Hold it to talk, release to send; "
                        + "it never opens the full panel. Drag it to move it."), 6);

        root.addView(section("PC CONNECTION"));
        urlInput = field("https://your-pc.your-tailnet.ts.net", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        urlInput.setSingleLine(true);
        root.addView(urlInput);
        addWithTop(root, hint("Use the HTTPS Tailscale Serve address, or the direct Tailscale address printed by the PC's Phone access helper."), 6);

        codeInput = field("Pairing code", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        codeInput.setSingleLine(true);
        addWithTop(root, codeInput, 10);
        pairButton = button("Pair phone", COLOR_BLUE, Color.WHITE);
        addWithTop(root, pairButton, 12);
        pairButton.setOnClickListener(v -> pairPhone());

        root.addView(section("TASK"));
        taskInput = field("Ask Freefall to do something on the PC", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_MULTI_LINE | InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        taskInput.setMinLines(2);
        taskInput.setGravity(Gravity.TOP | Gravity.START);
        root.addView(taskInput);
        sendButton = button("Send task", COLOR_INK, Color.WHITE);
        addWithTop(root, sendButton, 10);
        sendButton.setOnClickListener(v -> sendTask());
        addWithTop(root, hint("While a task is running, this sends a correction: Freefall stops that run and re-plans from the current screen."), 6);

        talkButton = button("Hold to talk", COLOR_BLUE, Color.WHITE);
        addWithTop(root, talkButton, 18);
        talkButton.setOnTouchListener((v, event) -> {
            switch (event.getAction()) {
                case MotionEvent.ACTION_DOWN:
                    beginTalk();
                    return true;
                case MotionEvent.ACTION_UP:
                    endTalk();
                    v.performClick();
                    return true;
                case MotionEvent.ACTION_CANCEL:
                    endTalk();
                    return true;
                default:
                    return true;
            }
        });
        addWithTop(root, hint("Hold, speak, then release. Audio is sent to the PC for DeepSeek transcription, then the transcript becomes the task or correction."), 6);

        stopButton = button("Stop task", Color.parseColor("#B91C1C"), Color.WHITE);
        addWithTop(root, stopButton, 12);
        stopButton.setOnClickListener(v -> stopTask());

        root.addView(section("RECENT"));
        historyText = text("No activity yet.", 13, COLOR_INK, false);
        historyText.setTypeface(Typeface.MONOSPACE);
        historyText.setTextIsSelectable(true);
        addWithTop(root, historyText, 4);

        TextView footer = text(
                "Freefall listens only on the PC's loopback address. Keep the Tailscale app signed in on this phone and the PC. Never port-forward the PC server to the internet.",
                12, COLOR_MUTED, false
        );
        addWithTop(root, footer, 20);
        scroll.post(() -> scroll.scrollTo(0, 0));
    }

    private TextView text(String value, float size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(TypedValue.COMPLEX_UNIT_SP, size);
        view.setTextColor(color);
        if (bold) view.setTypeface(Typeface.DEFAULT_BOLD);
        return view;
    }

    private TextView hint(String value) {
        TextView view = text(value, 12, COLOR_MUTED, false);
        view.setLineSpacing(0f, 1.15f);
        return view;
    }

    private EditText field(String hint, int inputType) {
        EditText edit = new EditText(this);
        edit.setHint(hint);
        edit.setHintTextColor(Color.parseColor("#94A3B8"));
        edit.setTextColor(COLOR_INK);
        edit.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        edit.setInputType(inputType);
        edit.setBackgroundColor(COLOR_CARD);
        edit.setPadding(dp(12), dp(10), dp(12), dp(10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        edit.setLayoutParams(lp);
        return edit;
    }

    private TextView section(String value) {
        TextView view = text(value, 12, COLOR_MUTED, true);
        view.setLetterSpacing(0.08f);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(22);
        lp.bottomMargin = dp(6);
        view.setLayoutParams(lp);
        return view;
    }

    private Button button(String label, int background, int foreground) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setTextColor(foreground);
        button.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        button.setTypeface(Typeface.DEFAULT_BOLD);
        button.setBackgroundTintList(ColorStateList.valueOf(background));
        button.setPadding(dp(16), dp(8), dp(16), dp(8));
        return button;
    }

    private void addWithTop(LinearLayout parent, View child, int topDp) {
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(topDp);
        parent.addView(child, lp);
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, value, getResources().getDisplayMetrics()));
    }

    private void ui(Runnable action) {
        if (destroyed) return;
        runOnUiThread(() -> {
            if (!destroyed) action.run();
        });
    }

    private void setStatus(String message) {
        if (statusText != null) statusText.setText(message);
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent event) {
        switch (event.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                refreshDownY = event.getRawY();
                refreshPulling = false;
                refreshStartedInResponse = pointInView(responseScroll, event.getRawX(), event.getRawY());
                break;
            case MotionEvent.ACTION_MOVE:
                if (!refreshing && !refreshPulling && pageScroll != null
                        && pageScroll.getScrollY() <= 0
                        && (!refreshStartedInResponse
                        || (responseScroll != null && responseScroll.getScrollY() <= 0))
                        && event.getRawY() - refreshDownY > dp(REFRESH_PULL_DP)) {
                    refreshPulling = true;
                    refreshFromPc();
                }
                break;
            case MotionEvent.ACTION_UP:
            case MotionEvent.ACTION_CANCEL:
                refreshPulling = false;
                break;
            default:
                break;
        }
        return super.dispatchTouchEvent(event);
    }

    private boolean pointInView(View view, float rawX, float rawY) {
        if (view == null) return false;
        int[] location = new int[2];
        view.getLocationOnScreen(location);
        return rawX >= location[0] && rawX <= location[0] + view.getWidth()
                && rawY >= location[1] && rawY <= location[1] + view.getHeight();
    }

    private void setRefreshingUi(boolean active) {
        if (refreshProgress != null) {
            refreshProgress.setVisibility(active ? View.VISIBLE : View.GONE);
        }
        if (refreshHint != null) {
            refreshHint.setText(active ? "Refreshing..." : "Pull down at the top to refresh");
        }
    }

    private void refreshFromPc() {
        if (destroyed || refreshing) return;
        if (!hasConnection()) {
            setStatus("Pair with the PC first.");
            return;
        }
        refreshing = true;
        setRefreshingUi(true);
        setStatus("Refreshing...");
        Log.i(LOG_TAG, "manual refresh");
        stopResponseStream();
        responseFeedId = "";
        responseLastId = 0;
        resetResponseView();
        startResponseStream();
        io.execute(() -> {
            ApiResult result = null;
            String error = null;
            try {
                result = request("GET", "/api/state", null, "application/json");
            } catch (Exception exc) {
                error = exc.getMessage();
            }
            final ApiResult finalResult = result;
            final String finalError = error;
            ui(() -> {
                if (finalResult != null) {
                    if (finalResult.status == 401) {
                        token = "";
                        prefs.edit().remove(KEY_TOKEN).apply();
                        stopResponseStream();
                        setResponseState("Pairing expired");
                        setStatus("Pairing expired. Enter the new code from the PC and press Pair.");
                    } else {
                        applyState(finalResult);
                    }
                } else {
                    setStatus("Refresh failed: " + finalError);
                }
                refreshing = false;
                setRefreshingUi(false);
                Log.i(LOG_TAG, "manual refresh complete");
            });
        });
    }

    @Override
    protected void onResume() {
        super.onResume();
        activityResumed = true;
        updateFloatingButton();
        if (hasConnection() && !resolvingBaseUrl) {
            startPolling();
            if (!responseStreamOn) startResponseStream();
        }
    }

    @Override
    protected void onPause() {
        activityResumed = false;
        super.onPause();
    }

    private void updateFloatingButton() {
        if (floatingButton != null) {
            floatingButton.setText(FloatingService.running
                    ? "Hide floating talk button"
                    : "Show floating talk button");
        }
    }

    private void toggleFloating() {
        if (FloatingService.running) {
            prefs.edit().putBoolean("floating_enabled", false).apply();
            stopService(new Intent(this, FloatingService.class));
            handler.postDelayed(this::updateFloatingButton, 250);
            return;
        }
        prefs.edit().putBoolean("floating_enabled", true).apply();
        floatingWanted = true;
        if (!Settings.canDrawOverlays(this)) {
            Toast.makeText(this, "Allow Freefall to display over other apps.", Toast.LENGTH_LONG).show();
            startActivityForResult(
                    new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:" + getPackageName())),
                    REQ_OVERLAY);
            return;
        }
        ensureFloatingPermissions();
    }

    private void ensureFloatingPermissions() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_AUDIO);
            return;
        }
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIFICATIONS);
        }
        startFloatingService();
    }

    private void startFloatingService() {
        if (!Settings.canDrawOverlays(this)) {
            prefs.edit().putBoolean("floating_enabled", false).apply();
            floatingWanted = false;
            setStatus("Allow Freefall to display over other apps first.");
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            return;
        }
        try {
            if (Build.VERSION.SDK_INT >= 26) {
                startForegroundService(new Intent(this, FloatingService.class));
            } else {
                startService(new Intent(this, FloatingService.class));
            }
        } catch (Exception exc) {
            setStatus("Could not start floating button: " + exc.getMessage());
        }
        floatingWanted = false;
        handler.postDelayed(this::updateFloatingButton, 350);
    }

    private void scheduleNextPoll() {
        if (!destroyed && token != null && !token.isEmpty()) {
            handler.postDelayed(poller, 1500);
        }
    }

    private void startPolling() {
        handler.removeCallbacks(poller);
        if (!destroyed && token != null && !token.isEmpty()) {
            handler.post(poller);
        }
    }

    private void pairPhone() {
        String enteredBase = urlInput.getText().toString().trim();
        String code = codeInput.getText().toString().trim().toUpperCase();
        if (enteredBase.isEmpty() || code.isEmpty()) {
            setStatus("Enter the PC address and pairing code.");
            return;
        }
        if (!enteredBase.contains("://")) {
            boolean tailscaleIp = enteredBase.matches(
                    "^100\\.(?:6[4-9]|[7-9]\\d|1[01]\\d|12[0-7])\\.\\d{1,3}\\.\\d{1,3}(?::\\d+)?(?:/.*)?$");
            enteredBase = (tailscaleIp ? "http://" : "https://") + enteredBase;
        }
        while (enteredBase.endsWith("/")) enteredBase = enteredBase.substring(0, enteredBase.length() - 1);
        try {
            new URL(enteredBase);
        } catch (Exception exc) {
            setStatus("That PC address is not a valid URL.");
            return;
        }
        if (!enteredBase.startsWith("https://")) {
            setStatus("Use the HTTPS Tailscale Serve address when possible.");
        }
        final String targetBase = enteredBase;
        baseUrl = enteredBase;
        token = "";
        pairButton.setEnabled(false);
        setStatus("Pairing...");
        io.execute(() -> {
            baseUrl = PortFallback.resolvePreferred(targetBase);
            try {
                JSONObject payload = new JSONObject();
                payload.put("code", code);
                ApiResult result = request("POST", "/api/pair",
                        payload.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                if (result.status == 200) {
                    JSONObject response = new JSONObject(result.body);
                    final String newToken = response.optString("token", "");
                    if (newToken.isEmpty()) {
                        ui(() -> {
                            pairButton.setEnabled(true);
                            setStatus("The PC did not return a pairing token.");
                        });
                        return;
                    }
                    token = newToken;
                    prefs.edit().putString(KEY_URL, baseUrl).putString(KEY_TOKEN, newToken).apply();
                    ui(() -> {
                        pairButton.setEnabled(true);
                        codeInput.setText("");
                        if (urlInput != null) urlInput.setText(baseUrl);
                        setStatus("Paired. Connecting...");
                        responseFeedId = "";
                        responseLastId = 0;
                        restartResponseStream();
                        startPolling();
                    });
                } else {
                    final String error = errorFrom(result.body, result.status);
                    ui(() -> {
                        pairButton.setEnabled(true);
                        setStatus("Pairing failed: " + error);
                    });
                }
            } catch (Exception exc) {
                ui(() -> {
                    pairButton.setEnabled(true);
                    setStatus("Pairing error: " + exc.getMessage());
                });
            }
        });
    }

    private void sendTask() {
        String text = taskInput.getText().toString().trim();
        if (text.isEmpty()) {
            setStatus("Type a task first.");
            return;
        }
        if (!hasConnection()) {
            setStatus("Pair with the PC first.");
            return;
        }
        sendButton.setEnabled(false);
        setStatus("Sending...");
        io.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("text", text);
                ApiResult result = request("POST", "/api/task",
                        payload.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                JSONObject response = result.body.isEmpty() ? new JSONObject() : new JSONObject(result.body);
                if (result.status == 200 && response.optBoolean("ok")) {
                    final boolean redirected = response.optBoolean("redirected");
                    ui(() -> {
                        sendButton.setEnabled(true);
                        taskInput.setText("");
                        setStatus(redirected ? "Correction sent: Freefall is re-planning." : "Task sent.");
                        startPolling();
                    });
                } else if (result.status == 401) {
                    token = "";
                    prefs.edit().remove(KEY_TOKEN).apply();
                    ui(() -> {
                        sendButton.setEnabled(true);
                        setStatus("Pairing expired. Pair again.");
                    });
                } else {
                    final String error = errorFrom(result.body, result.status);
                    ui(() -> {
                        sendButton.setEnabled(true);
                        setStatus("Task failed: " + error);
                    });
                }
            } catch (Exception exc) {
                ui(() -> {
                    sendButton.setEnabled(true);
                    setStatus("Task error: " + exc.getMessage());
                });
            }
        });
    }

    private void stopTask() {
        if (!hasConnection()) {
            setStatus("Pair with the PC first.");
            return;
        }
        stopButton.setEnabled(false);
        io.execute(() -> {
            try {
                ApiResult result = request("POST", "/api/stop", new byte[0], "application/json");
                JSONObject response = result.body.isEmpty() ? new JSONObject() : new JSONObject(result.body);
                final String message;
                if (result.status == 200 && response.optBoolean("ok")) {
                    message = response.optBoolean("stopped") ? "Stop sent." : "No task is running.";
                } else if (result.status == 401) {
                    token = "";
                    prefs.edit().remove(KEY_TOKEN).apply();
                    message = "Pairing expired. Pair again.";
                } else {
                    message = "Stop failed: " + errorFrom(result.body, result.status);
                }
                ui(() -> {
                    stopButton.setEnabled(true);
                    setStatus(message);
                });
            } catch (Exception exc) {
                ui(() -> {
                    stopButton.setEnabled(true);
                    setStatus("Stop error: " + exc.getMessage());
                });
            }
        });
    }

    private boolean hasConnection() {
        return token != null && !token.isEmpty() && baseUrl != null && !baseUrl.isEmpty();
    }

    private GradientDrawable roundedBox(int fill, int radiusDp, int strokeColor) {
        GradientDrawable shape = new GradientDrawable();
        shape.setColor(fill);
        shape.setCornerRadius(dp(radiusDp));
        if (strokeColor != 0) shape.setStroke(dp(1), strokeColor);
        return shape;
    }

    private void setResponseState(String message) {
        if (responseStateText != null) responseStateText.setText(message);
    }

    private void createResponseChannel() {
        if (Build.VERSION.SDK_INT >= 26 && notificationManager != null) {
            NotificationChannel channel = new NotificationChannel(
                    RESPONSE_CHANNEL_ID, "Freefall replies", NotificationManager.IMPORTANCE_DEFAULT);
            channel.setDescription("Answers from Freefall while you are away from the PC");
            notificationManager.createNotificationChannel(channel);
        }
    }

    private void postResponseNotification(String text) {
        if (notificationManager == null) return;
        try {
            Intent open = new Intent(this, MainActivity.class);
            open.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            PendingIntent pending = PendingIntent.getActivity(
                    this, 2, open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
            Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(this, RESPONSE_CHANNEL_ID)
                    : new Notification.Builder(this);
            String shortText = text.length() > 240 ? text.substring(0, 239) + "..." : text;
            Notification notification = builder
                    .setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle("Freefall")
                    .setContentText(shortText)
                    .setStyle(new Notification.BigTextStyle().bigText(text))
                    .setContentIntent(pending)
                    .setAutoCancel(true)
                    .build();
            notificationManager.notify(RESPONSE_NOTIFICATION_ID, notification);
        } catch (Exception ignored) {
            // A reply notification must never kill the stream.
        }
    }

    private void addResponseEvent(String kind, String text) {
        if (responseList == null || destroyed) return;
        final boolean wasAtBottom = responseScroll == null || !responseScroll.canScrollVertically(1);
        final int previousScrollY = responseScroll == null ? 0 : responseScroll.getScrollY();
        if (responseEmpty != null) {
            responseList.removeView(responseEmpty);
            responseEmpty = null;
        }
        String clean = text == null ? "" : text.trim();
        TextView bubble = new TextView(this);
        if (kind.equals("task")) {
            bubble.setText("You\n" + clean);
            bubble.setTextColor(COLOR_INK);
            bubble.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
            bubble.setTypeface(Typeface.DEFAULT_BOLD);
            bubble.setBackground(roundedBox(Color.parseColor("#F1F5F9"), 10, 0));
        } else if (kind.equals("status")) {
            bubble.setText(clean);
            bubble.setTextColor(COLOR_MUTED);
            bubble.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
            bubble.setBackground(null);
        } else {
            bubble.setText("Freefall\n" + clean);
            bubble.setTextColor(COLOR_INK);
            bubble.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
            bubble.setBackground(roundedBox(Color.parseColor("#EFF6FF"), 12, 0));
        }
        bubble.setPadding(dp(10), dp(8), dp(10), dp(8));
        bubble.setLineSpacing(0f, 1.15f);
        bubble.setTextIsSelectable(true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(8);
        int pageY = pageScroll == null ? 0 : pageScroll.getScrollY();
        responseList.addView(bubble, lp);
        while (responseList.getChildCount() > 60) responseList.removeViewAt(0);
        if (responseScroll != null) {
            // Scroll only the inner reply list. fullScroll() can propagate a
            // nested scroll to the outer page and jump the task form away.
            responseScroll.post(() -> {
                if (wasAtBottom) {
                    responseScroll.scrollTo(0, responseList.getHeight());
                } else {
                    responseScroll.scrollTo(0, previousScrollY);
                }
                if (pageScroll != null) pageScroll.scrollTo(0, pageY);
            });
        }
    }

    private void resetResponseView() {
        if (responseList == null) return;
        responseList.removeAllViews();
        responseEmpty = text("Replies from Freefall will appear here.", 13, COLOR_MUTED, false);
        responseEmpty.setPadding(dp(2), dp(6), dp(2), dp(6));
        responseList.addView(responseEmpty);
    }

    private void handleResponseEvent(String data) {
        try {
            JSONObject event = new JSONObject(data);
            int id = event.optInt("id", 0);
            String feed = event.optString("feed", "");
            if (!feed.isEmpty()) responseFeedId = feed;
            if (id > 0) responseLastId = id;
            String kind = event.optString("kind", "reply");
            String text = event.optString("text", "");
            if (text.isEmpty()) return;
            boolean notify = kind.equals("reply") && !activityResumed;
            ui(() -> addResponseEvent(kind, text));
            if (notify) postResponseNotification(text);
        } catch (Exception ignored) {
            // Ignore malformed stream frames, keep the connection alive.
        }
    }

    private void startResponseStream() {
        if (!hasConnection() || destroyed) return;
        synchronized (responseLock) {
            responseStreamOn = true;
            responseGeneration++;
            final long generation = responseGeneration;
            responseThread = new Thread(() -> responseLoop(generation), "freefall-response-stream");
            responseThread.start();
        }
        ui(() -> setResponseState("Connecting..."));
    }

    private void stopResponseStream() {
        final HttpURLConnection connection;
        synchronized (responseLock) {
            responseStreamOn = false;
            responseGeneration++;
            connection = responseConnection;
            responseConnection = null;
            responseThread = null;
        }
        if (connection != null) {
            try {
                connection.disconnect();
            } catch (Exception ignored) {
                // Already closed.
            }
        }
    }

    private void restartResponseStream() {
        stopResponseStream();
        startResponseStream();
    }

    private void responseLoop(long generation) {
        while (!destroyed && responseStreamOn && generation == responseGeneration) {
            HttpURLConnection connection = null;
            try {
                String base = baseUrl;
                String auth = token;
                if (base == null || base.isEmpty() || auth == null || auth.isEmpty()) break;
                String query = "/api/events?since=" + responseLastId;
                if (!responseFeedId.isEmpty()) {
                    query += "&feed=" + URLEncoder.encode(responseFeedId, "UTF-8");
                }
                connection = (HttpURLConnection) new URL(base + query).openConnection();
                responseConnection = connection;
                connection.setRequestMethod("GET");
                connection.setConnectTimeout(10000);
                connection.setReadTimeout(0);
                connection.setUseCaches(false);
                connection.setRequestProperty("Authorization", "Bearer " + auth);
                connection.setRequestProperty("Accept", "text/event-stream");
                connection.setRequestProperty("Cache-Control", "no-cache");
                int status = connection.getResponseCode();
                if (status == 401) {
                    ui(() -> {
                        setResponseState("Pairing expired");
                        setStatus("Pairing expired. Pair again.");
                    });
                    break;
                }
                if (status != 200) throw new IOException("HTTP " + status);
                ui(() -> setResponseState("Live"));
                try (BufferedReader reader = new BufferedReader(new InputStreamReader(
                        connection.getInputStream(), StandardCharsets.UTF_8))) {
                    String data = null;
                    String line;
                    while (!destroyed && responseStreamOn && generation == responseGeneration
                            && (line = reader.readLine()) != null) {
                        if (line.startsWith("data:")) {
                            data = line.substring(5).trim();
                        } else if (line.isEmpty() && data != null) {
                            handleResponseEvent(data);
                            data = null;
                        }
                    }
                }
            } catch (Exception exc) {
                // Reconnect below; the status line reports the slow path.
            } finally {
                if (connection != null) {
                    try {
                        connection.disconnect();
                    } catch (Exception ignored) {
                        // Already closed.
                    }
                }
                if (responseConnection == connection) responseConnection = null;
            }
            if (destroyed || !responseStreamOn || generation != responseGeneration) break;
            ui(() -> setResponseState("Reconnecting..."));
            try {
                Thread.sleep(1600);
            } catch (InterruptedException exc) {
                Thread.currentThread().interrupt();
                break;
            }
        }
    }

    private void changeFastMode(boolean enabled) {
        if (!hasConnection() || fastModeChanging) {
            revertFastMode(enabled);
            return;
        }
        fastModeChanging = true;
        if (fastModeSwitch != null) fastModeSwitch.setEnabled(false);
        setStatus("Changing fast mode...");
        io.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("enabled", enabled);
                ApiResult result = request("POST", "/api/fast_mode",
                        payload.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                JSONObject response = result.body.isEmpty() ? new JSONObject() : new JSONObject(result.body);
                boolean ok = result.status == 200 && response.optBoolean("ok");
                if (!ok) {
                    final String error = errorFrom(result.body, result.status);
                    ui(() -> {
                        fastModeChanging = false;
                        revertFastMode(enabled);
                        setStatus("Fast mode failed: " + error);
                    });
                } else {
                    final boolean restarting = response.optBoolean("restarting");
                    ui(() -> {
                        fastModeChanging = false;
                        if (fastModeSwitch != null) fastModeSwitch.setEnabled(!busy);
                        setStatus("Fast mode " + (enabled ? "on" : "off")
                                + (restarting ? ". Restarting the PC brain..." : "."));
                        startPolling();
                    });
                }
            } catch (Exception exc) {
                ui(() -> {
                    fastModeChanging = false;
                    revertFastMode(enabled);
                    setStatus("Fast mode error: " + exc.getMessage());
                });
            }
        });
    }

    private void revertFastMode(boolean attempted) {
        if (fastModeSwitch != null) {
            settingFastMode = true;
            fastModeSwitch.setChecked(!attempted);
            settingFastMode = false;
            fastModeSwitch.setEnabled(hasConnection() && !busy);
        }
    }

    private void updateModeUi(String mode) {
        pcMode = mode == null ? "" : mode;
        if (modeText == null) return;
        if (pcMode.isEmpty()) {
            modeText.setVisibility(View.GONE);
            return;
        }
        modeText.setVisibility(View.VISIBLE);
        if ("drive".equals(pcMode)) {
            modeText.setText("PC access: Full (Drive mode)");
            modeText.setTextColor(COLOR_MUTED);
            modeText.setOnClickListener(null);
            modeText.setClickable(false);
            return;
        }
        String label;
        if ("background".equals(pcMode)) {
            label = "limited to the shared app (Background)";
        } else if ("dry-run".equals(pcMode)) {
            label = "Dry-run (no actions)";
        } else if ("guide".equals(pcMode)) {
            label = "Guide only (no actions)";
        } else {
            label = pcMode;
        }
        modeText.setText("PC access: " + label + ". Tap to enable full PC access.");
        modeText.setTextColor(COLOR_BLUE);
        modeText.setOnClickListener(v -> switchPcToDrive());
        modeText.setClickable(true);
    }

    private void switchPcToDrive() {
        if (destroyed || !hasConnection()) {
            setStatus("Pair with the PC first.");
            return;
        }
        if (modeSwitching) return;
        if ("drive".equals(pcMode)) return;
        modeSwitching = true;
        setStatus("Switching the PC to full access (Drive mode)...");
        io.execute(() -> {
            try {
                JSONObject payload = new JSONObject();
                payload.put("mode", "drive");
                ApiResult result = request("POST", "/api/mode",
                        payload.toString().getBytes(StandardCharsets.UTF_8), "application/json");
                JSONObject response = result.body.isEmpty() ? new JSONObject() : new JSONObject(result.body);
                boolean ok = result.status == 200 && response.optBoolean("ok");
                if (!ok) {
                    final String error = errorFrom(result.body, result.status);
                    ui(() -> {
                        modeSwitching = false;
                        if (result.status == 401) {
                            token = "";
                            prefs.edit().remove(KEY_TOKEN).apply();
                            stopResponseStream();
                            setStatus("Pairing expired. Enter the new code from the PC and press Pair.");
                        } else {
                            setStatus("Full access failed: " + error);
                        }
                    });
                } else {
                    ui(() -> {
                        modeSwitching = false;
                        setStatus("Full PC access enabled.");
                        startPolling();
                    });
                }
            } catch (Exception exc) {
                ui(() -> {
                    modeSwitching = false;
                    setStatus("Full access error: " + exc.getMessage());
                });
            }
        });
    }

    private void applyState(ApiResult result) {
        if (result.status != 200) {
            setStatus("PC error: " + errorFrom(result.body, result.status));
            return;
        }
        try {
            JSONObject state = new JSONObject(result.body);
            boolean ready = state.optBoolean("ready");
            busy = state.optBoolean("busy");
            String status;
            if (!ready) {
                status = "Connected, but the Freefall brain is not ready on the PC.";
            } else if (busy) {
                JSONObject current = state.optJSONObject("current");
                String task = current == null ? "" : current.optString("text", "");
                if (task.length() > 70) task = task.substring(0, 70) + "...";
                status = "Working" + (task.isEmpty() ? "" : ": " + task);
            } else {
                status = "Ready. Type a task or hold to talk.";
            }
            setStatus(status);
            updateModeUi(state.optString("mode", ""));
            sendButton.setText(busy ? "Send correction" : "Send task");
            if (fastModeSwitch != null && !fastModeChanging) {
                boolean hasFastMode = state.has("fast_mode");
                if (hasFastMode) {
                    settingFastMode = true;
                    fastModeSwitch.setChecked(state.optBoolean("fast_mode", false));
                    settingFastMode = false;
                }
                fastModeSwitch.setEnabled(hasFastMode && !busy);
            }
            JSONArray history = state.optJSONArray("history");
            if (history == null || history.length() == 0) {
                historyText.setText("No activity yet.");
                return;
            }
            StringBuilder builder = new StringBuilder();
            int shown = 0;
            for (int i = 0; i < history.length() && shown < 8; i++) {
                JSONObject row = history.optJSONObject(i);
                if (row == null) continue;
                String task = row.optString("task", "");
                String error = row.optString("error", "");
                boolean stopped = row.optBoolean("stopped");
                boolean success = row.optBoolean("ok");
                String mark = stopped ? "STOPPED" : (success ? "DONE" : "FAILED");
                if (shown > 0) builder.append("\n\n");
                builder.append(mark).append("  ").append(task);
                if (!error.isEmpty() && !success) builder.append("\n  ").append(error);
                double seconds = row.optDouble("seconds", 0.0);
                builder.append("\n  ").append(String.format("%.1fs", seconds));
                shown++;
            }
            historyText.setText(builder.toString());
        } catch (Exception exc) {
            setStatus("Bad state from PC: " + exc.getMessage());
        }
    }

    private String errorFrom(String body, int fallbackStatus) {
        try {
            JSONObject object = new JSONObject(body);
            String error = object.optString("error", "");
            if (!error.isEmpty()) return error;
        } catch (Exception ignored) {
            // Fall through to the HTTP status.
        }
        return "HTTP " + fallbackStatus;
    }

    private void beginTalk() {
        if (!hasConnection()) {
            setStatus("Pair with the PC first.");
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_AUDIO);
            setStatus("Allow microphone access, then hold again.");
            return;
        }
        synchronized (recordLock) {
            if (recording) return;
            int minBuffer = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO,
                    AudioFormat.ENCODING_PCM_16BIT);
            if (minBuffer <= 0) {
                setStatus("This phone cannot record 16 kHz PCM audio.");
                return;
            }
            AudioRecord created = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION,
                    16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                    Math.max(minBuffer, 6400));
            if (created.getState() != AudioRecord.STATE_INITIALIZED) {
                created.release();
                setStatus("Could not open the microphone.");
                return;
            }
            recorder = created;
            pcm = new ByteArrayOutputStream();
            recording = true;
            created.startRecording();
            recordThread = new Thread(() -> {
                byte[] buffer = new byte[3200];
                try {
                    while (recording) {
                        int count = created.read(buffer, 0, buffer.length);
                        if (count > 0) {
                            pcm.write(buffer, 0, count);
                            if (pcm.size() > 120 * 32000) break;
                        }
                    }
                } catch (Exception ignored) {
                    // Stop/release races during cancel are expected.
                }
            }, "freefall-record");
            recordThread.start();
            talkButton.setText("Release to send");
            setStatus("Recording...");
        }
    }

    private void endTalk() {
        ByteArrayOutputStream voice = null;
        Thread thread;
        AudioRecord rec;
        synchronized (recordLock) {
            if (!recording) return;
            recording = false;
            thread = recordThread;
            rec = recorder;
            voice = pcm;
            recordThread = null;
            recorder = null;
            pcm = null;
        }
        talkButton.setText("Hold to talk");
        try {
            if (thread != null) thread.join(700);
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
        }
        if (rec != null) {
            try {
                rec.stop();
            } catch (Exception ignored) {
                // The recorder may already have stopped with the thread.
            }
            rec.release();
        }
        if (voice == null || voice.size() < 640) {
            setStatus("That was too short to hear. Hold and speak, then release.");
            return;
        }
        final byte[] audio = voice.toByteArray();
        setStatus("Transcribing on the PC...");
        io.execute(() -> {
            try {
                ApiResult result = request("POST", "/api/voice", audio,
                        "audio/L16; rate=16000; channels=1");
                JSONObject response = result.body.isEmpty() ? new JSONObject() : new JSONObject(result.body);
                if (result.status == 200 && response.optBoolean("ok")) {
                    final String transcript = response.optString("text", "");
                    final boolean redirected = response.optBoolean("redirected");
                    ui(() -> {
                        setStatus("Heard: " + transcript);
                        taskInput.setText("");
                        if (redirected) {
                            Toast.makeText(this, "Correction sent; Freefall is re-planning.",
                                    Toast.LENGTH_SHORT).show();
                        }
                        startPolling();
                    });
                } else if (result.status == 401) {
                    token = "";
                    prefs.edit().remove(KEY_TOKEN).apply();
                    ui(() -> setStatus("Pairing expired. Pair again."));
                } else {
                    final String error = errorFrom(result.body, result.status);
                    ui(() -> setStatus("Voice failed: " + error));
                }
            } catch (Exception exc) {
                ui(() -> setStatus("Voice error: " + exc.getMessage()));
            }
        });
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQ_AUDIO) {
            boolean granted = grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED;
            setStatus(granted ? "Microphone allowed. Hold to talk." : "Microphone permission is needed for voice.");
            if (floatingWanted) {
                if (granted) {
                    ensureFloatingPermissions();
                } else {
                    floatingWanted = false;
                    prefs.edit().putBoolean("floating_enabled", false).apply();
                }
            }
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQ_OVERLAY && floatingWanted) {
            if (Settings.canDrawOverlays(this)) {
                ensureFloatingPermissions();
            } else {
                floatingWanted = false;
                prefs.edit().putBoolean("floating_enabled", false).apply();
                setStatus("Allow Freefall to display over other apps first.");
            }
        }
    }

    private ApiResult request(String method, String path, byte[] body, String contentType) throws Exception {
        String target = baseUrl + path;
        HttpURLConnection connection = (HttpURLConnection) new URL(target).openConnection();
        connection.setRequestMethod(method);
        connection.setConnectTimeout(8000);
        connection.setReadTimeout(95000);
        connection.setUseCaches(false);
        if (token != null && !token.isEmpty()) {
            connection.setRequestProperty("Authorization", "Bearer " + token);
        }
        if (body != null) {
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", contentType);
            connection.setFixedLengthStreamingMode(body.length);
            try (OutputStream output = connection.getOutputStream()) {
                output.write(body);
            }
        }
        int status = connection.getResponseCode();
        InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
        String responseBody = "";
        if (stream != null) {
            try (InputStream input = stream) {
                ByteArrayOutputStream buffer = new ByteArrayOutputStream();
                byte[] chunk = new byte[4096];
                int count;
                while ((count = input.read(chunk)) >= 0) {
                    if (count > 0) buffer.write(chunk, 0, count);
                }
                responseBody = buffer.toString(StandardCharsets.UTF_8.name());
            }
        }
        connection.disconnect();
        return new ApiResult(status, responseBody);
    }

    @Override
    protected void onDestroy() {
        destroyed = true;
        stopResponseStream();
        handler.removeCallbacksAndMessages(null);
        synchronized (recordLock) {
            recording = false;
            if (recorder != null) {
                try {
                    recorder.stop();
                } catch (Exception ignored) {
                    // Nothing to do while the Activity is going away.
                }
                recorder.release();
                recorder = null;
            }
        }
        io.shutdownNow();
        super.onDestroy();
    }

    private static final class ApiResult {
        final int status;
        final String body;

        ApiResult(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }
}
