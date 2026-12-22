package com.freefall.remote;

import android.Manifest;
import android.app.Activity;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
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
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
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

    private EditText urlInput;
    private EditText codeInput;
    private EditText taskInput;
    private TextView statusText;
    private TextView historyText;
    private Button pairButton;
    private Button sendButton;
    private Button talkButton;
    private Button stopButton;
    private Button floatingButton;

    private SharedPreferences prefs;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private final ExecutorService io = Executors.newCachedThreadPool();
    private final Object recordLock = new Object();

    private volatile String baseUrl = "";
    private volatile String token = "";
    private boolean floatingWanted;
    private volatile boolean destroyed = false;
    private volatile boolean recording = false;
    private volatile boolean busy = false;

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
                    ui(() -> {
                        setStatus("Pairing expired. Enter the new code from the PC and press Pair.");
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
        baseUrl = prefs.getString(KEY_URL, "");
        token = prefs.getString(KEY_TOKEN, "");
        buildUi();
        updateFloatingButton();
        if (!baseUrl.isEmpty()) urlInput.setText(baseUrl);
        if (!token.isEmpty()) {
            setStatus("Connecting...");
            startPolling();
        } else {
            setStatus("Not paired. Enter the PC address and pairing code from Settings > Behaviour > Phone access.");
        }
        if (prefs.getBoolean("floating_enabled", false)
                && Settings.canDrawOverlays(this)
                && checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
            startFloatingService();
        }
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(COLOR_BG);
        scroll.setFillViewport(true);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(20), dp(22), dp(20), dp(30));
        root.setBackgroundColor(COLOR_BG);
        scroll.addView(root);
        setContentView(scroll);

        TextView title = text("Freefall Remote", 26, COLOR_INK, true);
        root.addView(title);
        TextView subtitle = text("Talk to Freefall on your PC from your phone.", 14, COLOR_MUTED, false);
        addWithTop(root, subtitle, 4);

        statusText = text("Starting...", 14, COLOR_BLUE, true);
        addWithTop(root, statusText, 16);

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
    protected void onResume() {
        super.onResume();
        updateFloatingButton();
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
        if (!enteredBase.contains("://")) enteredBase = "https://" + enteredBase;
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
        baseUrl = enteredBase;
        token = "";
        pairButton.setEnabled(false);
        setStatus("Pairing...");
        io.execute(() -> {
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
                        setStatus("Paired. Connecting...");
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
            sendButton.setText(busy ? "Send correction" : "Send task");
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
