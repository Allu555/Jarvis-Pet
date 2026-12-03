package com.allu.jarvisremote;

import android.appwidget.AppWidgetManager;
import android.appwidget.AppWidgetProvider;
import android.content.Context;

/** Home-screen clock (Bold Stacked / Digital / Minimal; TextClock keeps time with no polling). */
public class ClockWidgetProvider extends AppWidgetProvider {
    @Override
    public void onUpdate(Context context, AppWidgetManager manager, int[] ids) {
        WidgetUpdater.updateClock(context);
    }
}
