package com.allu.jarvisremote;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;

/** Home-screen now-playing card with prev / play / next (phone or PC music). */
public class MusicWidgetProvider extends AppWidgetProvider {
    @Override
    public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        WidgetUpdater.updateMusic(context);
        PcLink.kick(context);
        PcLink.refreshSoon(context, 0);
    }
}
