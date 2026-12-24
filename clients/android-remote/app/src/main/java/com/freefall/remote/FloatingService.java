package com.freefall.remote;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Build;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewConfiguration;
import android.view.WindowManager;
import android.widget.ImageView;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Keeps the Freefall parachute button floating over other apps. Hold it to
 * record a short voice request; release to send it to the paired PC and close
 * nothing else. The full Freefall panel is never brought to the front.
 */
public class FloatingService extends Service {
    public static final String ACTION_STOP = "com.freefall.remote.STOP_FLOATING";
    public static volatile boolean running = false;

    private static final String CHANNEL_ID = "freefall_floating";
    private static final int NOTIFICATION_ID = 8123;
    private static final String PREFS = "freefall_remote";

    private WindowManager windowManager;
    private ImageView button;
    private WindowManager.LayoutParams layoutParams;
    private SharedPreferences prefs;
    private NotificationManager notificationManager;
    private int sizePx;
    private int touchSlop;
    private final Handler mainHandler = new Handler(Looper.getMainLooper());

    private boolean recording;
    private AudioRecord recorder;
    private Thread recordThread;
    private ByteArrayOutputStream pcm;
    private GradientDrawable normalBackground;
    private GradientDrawable recordingBackground;

    private float downRawX;
    private float downRawY;
    private int startX;
    private int startY;
    private boolean dragging;
    private boolean longPressFired;

    private final Runnable longPress = new Runnable() {
        @Override
        public void run() {
            if (!dragging && !recording) {
                longPressFired = true;
                beginRecording();
            }
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        running = true;
        prefs = getSharedPreferences(PREFS, MODE_PRIVATE);
        windowManager = (WindowManager) getSystemService(WINDOW_SERVICE);
        notificationManager = (NotificationManager) getSystemService(NOTIFICATION_SERVICE);
        sizePx = dp(64);
        touchSlop = ViewConfiguration.get(this).getScaledTouchSlop();
        createNotificationChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null && ACTION_STOP.equals(intent.getAction())) {
            prefs.edit().putBoolean("floating_enabled", false).apply();
            stopSelf();
            return START_NOT_STICKY;
        }
        prefs.edit().putBoolean("floating_enabled", true).apply();
        if (!startForegroundCompat()) {
            stopSelf();
            return START_NOT_STICKY;
        }
        showFloatingButton();
        return START_STICKY;
    }

    private boolean startForegroundCompat() {
        PendingIntent open = PendingIntent.getActivity(
                this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent hide = PendingIntent.getService(
                this, 1, new Intent(this, FloatingService.class).setAction(ACTION_STOP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = new Notification.Builder(this, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Freefall floating button")
                .setContentText("Hold the parachute to talk. Release to send.")
                .setContentIntent(open)
                .setOngoing(true)
                .addAction(0, "Hide", hide);
        Notification notification = builder.build();
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                startForeground(NOTIFICATION_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            } else {
                startForeground(NOTIFICATION_ID, notification);
            }
        } catch (Exception exc) {
            toast("Freefall could not start its floating button: " + exc.getMessage());
            return false;
        }
        return true;
    }

    private void createNotificationChannel() {
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID, "Freefall floating button", NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("Keeps the Freefall talk button available over other apps");
        channel.setShowBadge(false);
        notificationManager.createNotificationChannel(channel);
    }

    private void showFloatingButton() {
        if (button != null) return;
        if (!android.provider.Settings.canDrawOverlays(this)) {
            toast("Allow Freefall to display over other apps, then try again.");
            stopSelf();
            return;
        }
        normalBackground = new GradientDrawable();
        normalBackground.setShape(GradientDrawable.OVAL);
        normalBackground.setColor(Color.parseColor("#2563EB"));
        normalBackground.setStroke(dp(2), Color.WHITE);
        recordingBackground = new GradientDrawable();
        recordingBackground.setShape(GradientDrawable.OVAL);
        recordingBackground.setColor(Color.parseColor("#DC2626"));
        recordingBackground.setStroke(dp(2), Color.WHITE);

        button = new ImageView(this);
        button.setImageResource(R.drawable.ic_launcher);
        button.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        button.setPadding(dp(11), dp(11), dp(11), dp(11));
        button.setBackground(normalBackground);
        button.setElevation(dp(8));
        button.setContentDescription("Freefall. Hold to talk.");
        button.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View view, MotionEvent event) {
                switch (event.getActionMasked()) {
                    case MotionEvent.ACTION_DOWN:
                        downRawX = event.getRawX();
                        downRawY = event.getRawY();
                        startX = layoutParams.x;
                        startY = layoutParams.y;
                        dragging = false;
                        longPressFired = false;
                        mainHandler.postDelayed(longPress, 300);
                        return true;
                    case MotionEvent.ACTION_MOVE:
                        if (recording) return true;
                        float dx = event.getRawX() - downRawX;
                        float dy = event.getRawY() - downRawY;
                        if (!dragging && (Math.abs(dx) > touchSlop || Math.abs(dy) > touchSlop)) {
                            dragging = true;
                            mainHandler.removeCallbacks(longPress);
                        }
                        if (dragging) {
                            moveButton(startX + (int) dx, startY + (int) dy);
                        }
                        return true;
                    case MotionEvent.ACTION_UP:
                    case MotionEvent.ACTION_CANCEL:
                        mainHandler.removeCallbacks(longPress);
                        if (recording) {
                            endRecording();
                        } else if (dragging) {
                            savePosition();
                        } else if (!longPressFired) {
                            toast("Hold the Freefall button to talk.");
                        }
                        dragging = false;
                        return true;
                    default:
                        return true;
                }
            }
        });

        layoutParams = new WindowManager.LayoutParams(
                sizePx, sizePx,
                WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE
                        | WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
                PixelFormat.TRANSLUCENT);
        layoutParams.gravity = Gravity.TOP | Gravity.START;
        android.util.DisplayMetrics metrics = getResources().getDisplayMetrics();
        int defaultX = metrics.widthPixels - sizePx - dp(14);
        int defaultY = (int) (metrics.heightPixels * 0.62f);
        layoutParams.x = prefs.getInt("float_x", defaultX);
        layoutParams.y = prefs.getInt("float_y", defaultY);
        clampPosition();
        try {
            windowManager.addView(button, layoutParams);
        } catch (Exception exc) {
            button = null;
            toast("Could not show the floating button: " + exc.getMessage());
            stopSelf();
        }
    }

    private void moveButton(int x, int y) {
        if (button == null) return;
        layoutParams.x = x;
        layoutParams.y = y;
        clampPosition();
        try {
            windowManager.updateViewLayout(button, layoutParams);
        } catch (Exception ignored) {
            // Service may be shutting down.
        }
    }

    private void clampPosition() {
        android.util.DisplayMetrics metrics = getResources().getDisplayMetrics();
        int maxX = Math.max(0, metrics.widthPixels - sizePx);
        int maxY = Math.max(0, metrics.heightPixels - sizePx);
        layoutParams.x = Math.max(0, Math.min(layoutParams.x, maxX));
        layoutParams.y = Math.max(0, Math.min(layoutParams.y, maxY));
    }

    private void savePosition() {
        prefs.edit().putInt("float_x", layoutParams.x).putInt("float_y", layoutParams.y).apply();
    }

    private void setRecordingLook(boolean active) {
        if (button != null) {
            button.setBackground(active ? recordingBackground : normalBackground);
            button.setContentDescription(active ? "Freefall. Recording. Release to send." : "Freefall. Hold to talk.");
        }
    }

    private void beginRecording() {
        if (recording) return;
        String token = prefs.getString("token", "");
        if (token == null || token.isEmpty()) {
            toast("Pair Freefall on the PC first.");
            return;
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            toast("Allow microphone access for Freefall, then try again.");
            return;
        }
        int min = AudioRecord.getMinBufferSize(16000, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT);
        if (min <= 0) {
            toast("This phone cannot record 16 kHz audio.");
            return;
        }
        final AudioRecord created = new AudioRecord(MediaRecorder.AudioSource.VOICE_RECOGNITION,
                16000, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT,
                Math.max(min, 6400));
        if (created.getState() != AudioRecord.STATE_INITIALIZED) {
            created.release();
            toast("Could not open the microphone.");
            return;
        }
        final ByteArrayOutputStream buffer = new ByteArrayOutputStream();
        try {
            created.startRecording();
        } catch (Exception exc) {
            created.release();
            toast("Could not start recording: " + exc.getMessage());
            return;
        }
        recorder = created;
        pcm = buffer;
        recording = true;
        recordThread = new Thread(() -> {
            byte[] chunk = new byte[3200];
            try {
                while (recording) {
                    int count = created.read(chunk, 0, chunk.length);
                    if (count > 0) {
                        buffer.write(chunk, 0, count);
                        if (buffer.size() > 120 * 32000) break;
                    }
                }
            } catch (Exception ignored) {
                // Stopping the service or the release race.
            }
        }, "freefall-floating-record");
        recordThread.start();
        setRecordingLook(true);
        updateNotification("Listening... release to send");
        toast("Listening... release to send.");
    }

    private void endRecording() {
        if (!recording) return;
        recording = false;
        setRecordingLook(false);
        updateNotification("Hold the parachute to talk. Release to send.");
        final AudioRecord rec = recorder;
        final ByteArrayOutputStream buffer = pcm;
        final Thread thread = recordThread;
        recorder = null;
        pcm = null;
        recordThread = null;
        new Thread(() -> {
            try {
                if (thread != null) thread.join(700);
            } catch (InterruptedException exc) {
                Thread.currentThread().interrupt();
            }
            if (rec != null) {
                try {
                    rec.stop();
                } catch (Exception ignored) {
                    // It may already have stopped in the recording thread.
                }
                rec.release();
            }
            if (buffer == null || buffer.size() < 640) {
                toast("That was too short to hear. Hold and speak, then release.");
                return;
            }
            upload(buffer.toByteArray());
        }, "freefall-floating-send").start();
    }

    private void upload(byte[] audio) {
        String baseUrl = prefs.getString("base_url", "");
        String token = prefs.getString("token", "");
        if (baseUrl == null || baseUrl.isEmpty() || token == null || token.isEmpty()) {
            toast("Pair Freefall on the PC first.");
            return;
        }
        String resolved = PortFallback.resolvePreferred(baseUrl);
        if (!resolved.equals(baseUrl)) {
            baseUrl = resolved;
            prefs.edit().putString("base_url", baseUrl).apply();
        }
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(baseUrl + "/api/voice").openConnection();
            connection.setRequestMethod("POST");
            connection.setConnectTimeout(8000);
            connection.setReadTimeout(95000);
            connection.setRequestProperty("Authorization", "Bearer " + token);
            connection.setRequestProperty("Content-Type", "audio/L16; rate=16000; channels=1");
            connection.setFixedLengthStreamingMode(audio.length);
            try (OutputStream output = connection.getOutputStream()) {
                output.write(audio);
            }
            int status = connection.getResponseCode();
            InputStream stream = status >= 400 ? connection.getErrorStream() : connection.getInputStream();
            String body = "";
            if (stream != null) {
                try (InputStream input = stream) {
                    ByteArrayOutputStream out = new ByteArrayOutputStream();
                    byte[] chunk = new byte[4096];
                    int count;
                    while ((count = input.read(chunk)) >= 0) {
                        if (count > 0) out.write(chunk, 0, count);
                    }
                    body = out.toString(StandardCharsets.UTF_8.name());
                }
            }
            JSONObject response = body.isEmpty() ? new JSONObject() : new JSONObject(body);
            if (status == 200 && response.optBoolean("ok")) {
                String heard = response.optString("text", "");
                if (response.optBoolean("redirected")) {
                    toast("Correction sent: " + heard);
                } else {
                    toast("Sent: " + heard);
                }
            } else if (status == 401) {
                toast("Pairing expired. Open Freefall and pair again.");
            } else {
                String error = response.optString("error", "HTTP " + status);
                toast("Freefall voice failed: " + error);
            }
        } catch (Exception exc) {
            toast("Freefall voice error: " + exc.getMessage());
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private void updateNotification(String text) {
        PendingIntent open = PendingIntent.getActivity(
                this, 0, new Intent(this, MainActivity.class),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        PendingIntent hide = PendingIntent.getService(
                this, 1, new Intent(this, FloatingService.class).setAction(ACTION_STOP),
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification notification = new Notification.Builder(this, CHANNEL_ID)
                .setSmallIcon(android.R.drawable.ic_btn_speak_now)
                .setContentTitle("Freefall floating button")
                .setContentText(text)
                .setContentIntent(open)
                .setOngoing(true)
                .addAction(0, "Hide", hide)
                .build();
        notificationManager.notify(NOTIFICATION_ID, notification);
    }

    private void toast(String message) {
        mainHandler.post(() -> Toast.makeText(this, message, Toast.LENGTH_SHORT).show());
    }

    private int dp(int value) {
        return Math.round(android.util.TypedValue.applyDimension(
                android.util.TypedValue.COMPLEX_UNIT_DIP, value, getResources().getDisplayMetrics()));
    }

    @Override
    public void onDestroy() {
        running = false;
        mainHandler.removeCallbacksAndMessages(null);
        recording = false;
        if (recorder != null) {
            try {
                recorder.stop();
            } catch (Exception ignored) {
                // Nothing to do while shutting down.
            }
            recorder.release();
            recorder = null;
        }
        if (button != null) {
            try {
                windowManager.removeView(button);
            } catch (Exception ignored) {
                // Window may already be gone.
            }
            button = null;
        }
        stopForeground(STOP_FOREGROUND_REMOVE);
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
