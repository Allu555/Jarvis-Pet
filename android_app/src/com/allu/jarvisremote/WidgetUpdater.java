package com.allu.jarvisremote;

import android.app.PendingIntent;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.provider.AlarmClock;
import android.view.View;
import android.widget.RemoteViews;

/** Builds the RemoteViews for every home-screen widget. */
final class WidgetUpdater {

    private WidgetUpdater() {}

    static void updateAll(Context c) {
        updateClock(c);
        updateMusic(c);
    }

    static void updateClock(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        if (m == null) return;
        int[] ids = m.getAppWidgetIds(new ComponentName(c, ClockWidgetProvider.class));
        if (ids.length == 0) return;
        m.updateAppWidget(ids, buildClock(c));
    }

    static void updateMusic(Context c) {
        AppWidgetManager m = AppWidgetManager.getInstance(c);
        if (m == null) return;
        MediaHub.Track t = MediaHub.active();
        int[] music = m.getAppWidgetIds(new ComponentName(c, MusicWidgetProvider.class));
        if (music.length > 0) {
            RemoteViews rv = new RemoteViews(c.getPackageName(), R.layout.widget_music);
            bindMusic(c, rv, t, true);
            m.updateAppWidget(music, rv);
        }
        int[] combo = m.getAppWidgetIds(new ComponentName(c, ComboWidgetProvider.class));
        if (combo.length > 0) {
            RemoteViews rv = new RemoteViews(c.getPackageName(), R.layout.widget_combo);
            int accent = ClockPrefs.accent(c);
            rv.setTextColor(R.id.clock_accent, accent);
            rv.setOnClickPendingIntent(R.id.clock_main, alarmsIntent(c));
            bindMusic(c, rv, t, false);
            m.updateAppWidget(combo, rv);
        }
    }

    private static RemoteViews buildClock(Context c) {
        String style = ClockPrefs.widgetStyle(c);
        int layout = "digital".equals(style) ? R.layout.widget_clock_digital
                : "minimal".equals(style) ? R.layout.widget_clock_minimal
                : R.layout.widget_clock_bold;
        RemoteViews rv = new RemoteViews(c.getPackageName(), layout);
        rv.setTextColor(R.id.clock_accent, ClockPrefs.accent(c));
        if ("digital".equals(style) && android.text.format.DateFormat.is24HourFormat(c)) {
            rv.setViewVisibility(R.id.clock_accent, View.GONE);       // no AM/PM in 24-hour time
        }
        rv.setOnClickPendingIntent(R.id.clock_root, alarmsIntent(c));
        return rv;
    }

    private static void bindMusic(Context c, RemoteViews rv, MediaHub.Track t, boolean full) {
        boolean has = t.has();
        int accent = has ? t.accent : ClockPrefs.accent(c);

        rv.setTextViewText(R.id.w_title, has ? t.title : "Nothing playing");
        rv.setTextViewText(R.id.w_artist, has ? (t.artist.isEmpty() ? " " : t.artist)
                : "Play music on your phone or PC");
        rv.setTextViewText(R.id.w_source, has ? t.sourceLabel() : "MUSIC");
        rv.setTextColor(R.id.w_source, accent);
        rv.setInt(R.id.w_tint, "setColorFilter", accent);

        if (has && t.art != null) {
            rv.setImageViewBitmap(R.id.w_art, t.art);
        } else {
            rv.setImageViewResource(R.id.w_art, R.drawable.widget_art_placeholder);
        }
        rv.setImageViewResource(R.id.w_play, has && t.playing ? R.drawable.ic_w_pause : R.drawable.ic_w_play);

        if (full) {
            if (has && t.durMs > 0) {
                rv.setViewVisibility(R.id.w_progress, View.VISIBLE);
                rv.setProgressBar(R.id.w_progress, 1000, (int) (t.position() * 1000 / t.durMs), false);
            } else {
                rv.setViewVisibility(R.id.w_progress, View.INVISIBLE);
            }
        }

        rv.setOnClickPendingIntent(R.id.w_prev, mediaIntent(c, MediaActionReceiver.PREV, 11));
        rv.setOnClickPendingIntent(R.id.w_play, mediaIntent(c, MediaActionReceiver.PLAY, 12));
        rv.setOnClickPendingIntent(R.id.w_next, mediaIntent(c, MediaActionReceiver.NEXT, 13));
        rv.setOnClickPendingIntent(R.id.w_music, lockClockIntent(c));
    }

    private static PendingIntent mediaIntent(Context c, String cmd, int code) {
        Intent i = new Intent(c, MediaActionReceiver.class);
        i.setAction(MediaActionReceiver.ACTION + "." + cmd);
        i.putExtra(MediaActionReceiver.EXTRA_CMD, cmd);
        return PendingIntent.getBroadcast(c, code, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static PendingIntent lockClockIntent(Context c) {
        Intent i = new Intent(c, LockClockActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        return PendingIntent.getActivity(c, 20, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    private static PendingIntent alarmsIntent(Context c) {
        Intent i = new Intent(AlarmClock.ACTION_SHOW_ALARMS);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        if (i.resolveActivity(c.getPackageManager()) == null) {
            i = new Intent(c, WidgetSettingsActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
        }
        return PendingIntent.getActivity(c, 21, i,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }
}
