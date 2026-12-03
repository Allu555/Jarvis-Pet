package com.allu.jarvisremote;

import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.os.Handler;
import android.os.HandlerThread;
import android.os.PowerManager;
import android.os.SystemClock;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;

/**
 * Talks to the PixelPet PC over Wi-Fi: reads what the PC is playing
 * (GET /api/widget, cover from /api/media/cover) and sends play / next / prev.
 *
 * Polls only while something can show it: the screen is on and a music widget
 * exists, or the Lock Clock is open. Backs off when the PC can't be reached.
 */
final class PcLink {

    private static final long FAST_MS = 3000;
    private static final long SLOW_MS = 15000;

    private static HandlerThread thread;
    private static Handler handler;
    private static boolean lockClockOpen;
    private static boolean running;
    private static String coverId = "";
    private static Bitmap coverRaw;
    private static int failures;

    private PcLink() {}

    private static synchronized Handler handler() {
        if (thread == null) {
            thread = new HandlerThread("pc-link");
            thread.start();
            handler = new Handler(thread.getLooper());
        }
        return handler;
    }

    static synchronized void setLockClockOpen(Context ctx, boolean open) {
        lockClockOpen = open;
        kick(ctx);
    }

    /** Starts polling if anything needs it (safe to call often). */
    static synchronized void kick(final Context ctx) {
        final Context app = ctx.getApplicationContext();
        if (running) return;
        if (!wanted(app)) return;
        running = true;
        handler().post(new Runnable() {
            @Override
            public void run() {
                loop(app);
            }
        });
    }

    /** One fetch now, regardless of screen state (used after a widget tap). */
    static void refreshSoon(Context ctx, long delayMs) {
        final Context app = ctx.getApplicationContext();
        handler().postDelayed(new Runnable() {
            @Override
            public void run() {
                fetch(app);
            }
        }, delayMs);
    }

    private static boolean wanted(Context c) {
        if (lockClockOpen) return true;
        PowerManager pm = (PowerManager) c.getSystemService(Context.POWER_SERVICE);
        if (pm != null && !pm.isInteractive()) return false;
        return hasMusicWidgets(c);
    }

    static boolean hasMusicWidgets(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        if (m == null) return false;
        return m.getAppWidgetIds(new ComponentName(c, MusicWidgetProvider.class)).length > 0
                || m.getAppWidgetIds(new ComponentName(c, ComboWidgetProvider.class)).length > 0;
    }

    private static void loop(final Context app) {
        boolean ok = fetch(app);
        synchronized (PcLink.class) {
            if (!wanted(app)) {
                running = false;
                return;
            }
        }
        handler().postDelayed(new Runnable() {
            @Override
            public void run() {
                loop(app);
            }
        }, ok ? FAST_MS : SLOW_MS);
    }

    /** Returns true when the PC answered. */
    private static boolean fetch(Context app) {
        String base = ClockPrefs.pcBase(app);
        try {
            JSONObject root = new JSONObject(new String(get(base + "/api/widget", 2500), "UTF-8"));
            failures = 0;
            JSONObject np = root.optJSONObject("now_playing");
            if (np == null || np.optString("title", "").isEmpty()) {
                MediaHub.setPc(app, null);
                return true;
            }
            MediaHub.Track t = new MediaHub.Track();
            t.title = np.optString("title", "");
            t.artist = np.optString("artist", "");
            String pcName = root.optString("pc_name", "");
            t.app = pcName;
            t.playing = np.optBoolean("is_playing", false);
            t.posMs = (long) (np.optDouble("pos_sec", 0) * 1000);
            t.posAtMs = SystemClock.elapsedRealtime();
            t.durMs = (long) (np.optDouble("dur_sec", 0) * 1000);

            int fallback = ClockPrefs.accent(app);
            try {
                String hex = np.optString("accent_color", "");
                if (!hex.isEmpty()) fallback = Color.parseColor(hex);
            } catch (Exception ignored) {
            }

            String id = np.optString("cover_id", "");
            if (!id.equals(coverId)) {
                coverId = id;
                coverRaw = null;
                if (np.optBoolean("has_cover", false)) {
                    try {
                        byte[] img = get(base + "/api/media/cover", 4000);
                        coverRaw = BitmapFactory.decodeByteArray(img, 0, img.length);   // SVG placeholder -> null
                    } catch (Exception ignored) {
                    }
                }
            }
            MediaHub.setArt(t, coverRaw, fallback);
            MediaHub.setPc(app, t);
            return true;
        } catch (Exception e) {
            failures++;
            if (failures >= 2 && MediaHub.pc().has()) MediaHub.setPc(app, null);   // PC asleep / off Wi-Fi
            return false;
        }
    }

    /** "play_pause", "next_track" or "prev_track" — the same commands the web remote sends. */
    static void sendCommand(Context ctx, final String command) {
        final Context app = ctx.getApplicationContext();
        handler().post(new Runnable() {
            @Override
            public void run() {
                HttpURLConnection con = null;
                try {
                    con = (HttpURLConnection) new URL(ClockPrefs.pcBase(app) + "/api/command").openConnection();
                    con.setConnectTimeout(2500);
                    con.setReadTimeout(2500);
                    con.setRequestMethod("POST");
                    con.setDoOutput(true);
                    con.setRequestProperty("Content-Type", "application/json");
                    JSONObject body = new JSONObject();
                    body.put("command", command);
                    body.put("query", "");
                    OutputStream os = con.getOutputStream();
                    os.write(body.toString().getBytes("UTF-8"));
                    os.close();
                    con.getResponseCode();
                } catch (Exception ignored) {
                } finally {
                    if (con != null) con.disconnect();
                }
                fetch(app);
            }
        });
        refreshSoon(app, 1200);
    }

    private static byte[] get(String url, int timeoutMs) throws Exception {
        HttpURLConnection con = (HttpURLConnection) new URL(url).openConnection();
        try {
            con.setConnectTimeout(timeoutMs);
            con.setReadTimeout(timeoutMs);
            con.setUseCaches(false);
            if (con.getResponseCode() != 200) throw new Exception("HTTP " + con.getResponseCode());
            InputStream in = con.getInputStream();
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            in.close();
            return out.toByteArray();
        } finally {
            con.disconnect();
        }
    }
}
