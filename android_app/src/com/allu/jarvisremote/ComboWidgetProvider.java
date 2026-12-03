package com.allu.jarvisremote;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;

/** Big clock with a compact now-playing strip underneath. */
public class ComboWidgetProvider extends AppWidgetProvider {
    @Override
    public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        WidgetUpdater.updateMusic(context);
        PcLink.kick(context);
        PcLink.refreshSoon(context, 0);
    }
}
