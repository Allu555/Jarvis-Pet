package com.allu.jarvisremote;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;

/** Settings for the clocks and widgets (shares the app's preference file). */
final class ClockPrefs {

    static final String PREFS = "jarvis_remote_prefs";
    static final String DEFAULT_URL = "http://192.168.1.100:8765/remote";

    // Widget clock styles (home screen) and face styles (lock clock).
    static final String[] WIDGET_STYLES = {"bold", "digital", "minimal"};
    static final String[] WIDGET_STYLE_NAMES = {"Bold Stacked", "Digital", "Minimal"};
    static final String[] FACE_STYLES = {"bold", "digital", "analog", "minimal"};
    static final String[] FACE_STYLE_NAMES = {"Bold Stacked", "Digital", "Analog", "Minimal"};

    static final int[] ACCENTS = {
            0xFF8B7BFF, // violet
            0xFF00D2FF, // cyan
            0xFFFF4F8B, // pink
            0xFFFF9F43, // orange
            0xFF2ED47A, // green
            0xFFFFFFFF, // white
    };

    private ClockPrefs() {}

    private static SharedPreferences p(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static String widgetStyle(Context c) {
        return p(c).getString("clock_widget_style", "bold");
    }

    static void setWidgetStyle(Context c, String s) {
        p(c).edit().putString("clock_widget_style", s).apply();
    }

    static String faceStyle(Context c) {
        return p(c).getString("lock_face_style", "digital");
    }

    static void setFaceStyle(Context c, String s) {
        p(c).edit().putString("lock_face_style", s).apply();
    }

    static void cycleFaceStyle(Context c) {
        String cur = faceStyle(c);
        int i = 0;
        for (int k = 0; k < FACE_STYLES.length; k++) if (FACE_STYLES[k].equals(cur)) i = k;
        setFaceStyle(c, FACE_STYLES[(i + 1) % FACE_STYLES.length]);
    }

    static int accent(Context c) {
        return p(c).getInt("clock_accent", ACCENTS[0]);
    }

    static void setAccent(Context c, int color) {
        p(c).edit().putInt("clock_accent", color).apply();
    }

    static boolean lockAuto(Context c) {
        return p(c).getBoolean("lock_clock_auto", false);
    }

    static void setLockAuto(Context c, boolean on) {
        p(c).edit().putBoolean("lock_clock_auto", on).apply();
    }

    /** "http://192.168.1.5:8765" from the remote URL the user typed for the main app. */
    static String pcBase(Context c) {
        String url = p(c).getString("server_url", DEFAULT_URL);
        try {
            Uri u = Uri.parse(url);
            if (u.getScheme() != null && u.getAuthority() != null) {
                return u.getScheme() + "://" + u.getAuthority();
            }
        } catch (Exception ignored) {
        }
        return "http://192.168.1.100:8765";
    }
}
