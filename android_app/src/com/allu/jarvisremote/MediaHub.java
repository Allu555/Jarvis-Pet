package com.allu.jarvisremote;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.BitmapShader;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.RectF;
import android.graphics.Shader;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;

import java.util.concurrent.CopyOnWriteArrayList;

/**
 * What is playing on the phone and on the PC, and which one the widgets show.
 *
 * Rule (auto-switch): phone music wins while it plays; otherwise the PC's music
 * if it plays; otherwise whichever of the two played most recently.
 */
final class MediaHub {

    static final String SOURCE_PHONE = "phone";
    static final String SOURCE_PC = "pc";

    static final class Track {
        String source = SOURCE_PHONE;
        String title = "";
        String artist = "";
        String app = "";
        boolean playing;
        long posMs;
        long posAtMs;      // SystemClock.elapsedRealtime() when posMs was measured
        long durMs;
        float speed = 1f;
        Bitmap art;        // square, rounded, <= 300px
        Bitmap artSmall;   // tiny copy, used as a blurred background
        int accent = Color.parseColor("#8B7BFF");
        long lastPlayedAt;

        boolean has() {
            return title != null && title.length() > 0;
        }

        long position() {
            if (!playing) return posMs;
            long p = posMs + (long) ((SystemClock.elapsedRealtime() - posAtMs) * speed);
            return durMs > 0 ? Math.min(durMs, p) : p;
        }

        String sourceLabel() {
            String where = SOURCE_PC.equals(source) ? "PC" : "PHONE";
            return app == null || app.isEmpty() ? where : where + " · " + app.toUpperCase();
        }
    }

    interface Listener {
        void onMediaChanged();
    }

    private static Track phone = new Track();
    private static Track pc = newPc();
    private static final CopyOnWriteArrayList<Listener> listeners = new CopyOnWriteArrayList<>();
    private static final Handler main = new Handler(Looper.getMainLooper());
    private static Context appContext;
    private static boolean pendingNotify;

    private MediaHub() {}

    private static Track newPc() {
        Track t = new Track();
        t.source = SOURCE_PC;
        return t;
    }

    static synchronized void setPhone(Context ctx, Track t) {
        if (t == null) t = new Track();
        t.source = SOURCE_PHONE;
        t.lastPlayedAt = t.playing ? System.currentTimeMillis() : phone.lastPlayedAt;
        phone = t;
        changed(ctx);
    }

    static synchronized void setPc(Context ctx, Track t) {
        if (t == null) t = newPc();
        t.source = SOURCE_PC;
        t.lastPlayedAt = t.playing ? System.currentTimeMillis() : pc.lastPlayedAt;
        pc = t;
        changed(ctx);
    }

    static synchronized Track pc() {
        return pc;
    }

    static synchronized Track active() {
        if (phone.has() && phone.playing) return phone;
        if (pc.has() && pc.playing) return pc;
        if (phone.has() && (!pc.has() || phone.lastPlayedAt >= pc.lastPlayedAt)) return phone;
        if (pc.has()) return pc;
        return phone;
    }

    /** Flip play/pause right away so a widget tap feels instant; the next real update corrects it. */
    static synchronized void optimisticToggle(Context ctx) {
        Track t = active();
        if (!t.has()) return;
        t.posMs = t.position();
        t.posAtMs = SystemClock.elapsedRealtime();
        t.playing = !t.playing;
        if (t.playing) t.lastPlayedAt = System.currentTimeMillis();
        changed(ctx);
    }

    static void addListener(Listener l) {
        listeners.addIfAbsent(l);
    }

    static void removeListener(Listener l) {
        listeners.remove(l);
    }

    /** Coalesces bursts of updates into one widget refresh. */
    private static void changed(Context ctx) {
        if (ctx != null) appContext = ctx.getApplicationContext();
        if (pendingNotify) return;
        pendingNotify = true;
        main.postDelayed(new Runnable() {
            @Override
            public void run() {
                synchronized (MediaHub.class) {
                    pendingNotify = false;
                }
                if (appContext != null) WidgetUpdater.updateMusic(appContext);
                for (Listener l : listeners) l.onMediaChanged();
            }
        }, 120);
    }

    // ── bitmap helpers ───────────────────────────────────────────────────────

    static Bitmap roundedSquare(Bitmap src, int size, float radiusFrac) {
        if (src == null) return null;
        int side = Math.min(src.getWidth(), src.getHeight());
        if (side <= 0) return null;
        Bitmap square = Bitmap.createBitmap(src, (src.getWidth() - side) / 2, (src.getHeight() - side) / 2, side, side);
        Bitmap scaled = Bitmap.createScaledBitmap(square, size, size, true);
        Bitmap out = Bitmap.createBitmap(size, size, Bitmap.Config.ARGB_8888);
        Canvas c = new Canvas(out);
        Paint p = new Paint(Paint.ANTI_ALIAS_FLAG);
        p.setShader(new BitmapShader(scaled, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP));
        float r = size * radiusFrac;
        c.drawRoundRect(new RectF(0, 0, size, size), r, r, p);
        return out;
    }

    /** A vivid version of the artwork's average colour, for tints and accents. */
    static int accentFrom(Bitmap src, int fallback) {
        if (src == null) return fallback;
        try {
            Bitmap one = Bitmap.createScaledBitmap(src, 1, 1, true);
            int c = one.getPixel(0, 0);
            float[] hsv = new float[3];
            Color.colorToHSV(c, hsv);
            if (hsv[1] < 0.12f) return fallback;             // greyscale art: keep the theme colour
            hsv[1] = Math.max(0.45f, hsv[1]);
            hsv[2] = Math.max(0.78f, hsv[2]);
            return Color.HSVToColor(hsv);
        } catch (Exception e) {
            return fallback;
        }
    }

    /** Fills art / artSmall / accent on a track from a raw bitmap. */
    static void setArt(Track t, Bitmap raw, int fallbackAccent) {
        t.accent = fallbackAccent;
        if (raw == null) return;
        t.art = roundedSquare(raw, 300, 0.12f);
        t.artSmall = Bitmap.createScaledBitmap(raw, 24, 24, true);
        t.accent = accentFrom(raw, fallbackAccent);
    }

    static String fmt(long ms) {
        long s = Math.max(0, ms / 1000);
        return (s / 60) + ":" + String.format(java.util.Locale.US, "%02d", s % 60);
    }
}
