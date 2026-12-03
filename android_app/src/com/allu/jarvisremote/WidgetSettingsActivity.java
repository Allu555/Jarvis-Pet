package com.allu.jarvisremote;

import android.app.Activity;
import android.appwidget.AppWidgetManager;
import android.content.ComponentName;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.provider.Settings;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.CompoundButton;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

/** Setup screen: permissions, clock styles, accent colour, add widgets, Lock Clock options. */
public class WidgetSettingsActivity extends Activity {

    private LinearLayout list;
    private TextView phoneStatus;
    private Switch autoSwitch;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.parseColor("#060609"));
        getWindow().setNavigationBarColor(Color.parseColor("#060609"));
        build();
    }

    @Override
    protected void onResume() {
        super.onResume();
        refreshStatus();
    }

    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private TextView label(String s, float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(sp);
        t.setTextColor(color);
        if (bold) t.setTypeface(Typeface.create("sans-serif-medium", Typeface.BOLD));
        return t;
    }

    private void header(String s) {
        TextView t = label(s.toUpperCase(), 12, 0xFF8B7BFF, true);
        t.setLetterSpacing(0.12f);
        t.setPadding(0, dp(26), 0, dp(8));
        list.addView(t);
    }

    private void note(String s) {
        TextView t = label(s, 13, 0x99FFFFFF, false);
        t.setPadding(0, dp(2), 0, dp(8));
        list.addView(t);
    }

    private TextView button(String s, View.OnClickListener l) {
        TextView b = label(s, 15, Color.WHITE, true);
        b.setPadding(dp(16), dp(14), dp(16), dp(14));
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(0xFF15151E);
        bg.setCornerRadius(dp(16));
        bg.setStroke(dp(1), 0x22FFFFFF);
        b.setBackground(bg);
        b.setOnClickListener(l);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.setMargins(0, dp(4), 0, dp(4));
        list.addView(b, lp);
        return b;
    }

    /** A row of pill choices; the selected one is filled with the accent colour. */
    private void choices(final String[] keys, final String[] names, String current, final Chooser onPick) {
        final LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        for (int i = 0; i < keys.length; i++) {
            final String key = keys[i];
            TextView chip = label(names[i], 13, Color.WHITE, true);
            chip.setGravity(Gravity.CENTER);
            chip.setPadding(dp(6), dp(10), dp(6), dp(10));
            chip.setTag(key);
            chip.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    onPick.pick(key);
                    paintChips(row, key);
                }
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, -2, 1f);
            lp.setMargins(dp(3), dp(4), dp(3), dp(4));
            row.addView(chip, lp);
        }
        paintChips(row, current);
        list.addView(row);
    }

    private void paintChips(LinearLayout row, String selected) {
        int accent = ClockPrefs.accent(this);
        for (int i = 0; i < row.getChildCount(); i++) {
            View v = row.getChildAt(i);
            boolean on = selected.equals(v.getTag());
            GradientDrawable bg = new GradientDrawable();
            bg.setCornerRadius(dp(14));
            bg.setColor(on ? accent : 0xFF15151E);
            bg.setStroke(dp(1), on ? accent : 0x22FFFFFF);
            v.setBackground(bg);
            ((TextView) v).setTextColor(on && accent == 0xFFFFFFFF ? Color.BLACK : Color.WHITE);
        }
    }

    interface Chooser {
        void pick(String key);
    }

    private void build() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(Color.parseColor("#060609"));
        list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        list.setPadding(dp(20), dp(28), dp(20), dp(40));
        scroll.addView(list);

        list.addView(label("Clocks & Widgets", 26, Color.WHITE, true));
        note("Home-screen clocks, a now-playing widget, and a Lock Clock for your lock screen. "
                + "Music comes from the phone when it plays, otherwise from your PC.");

        // ── music sources
        header("Music sources");
        phoneStatus = label("", 14, Color.WHITE, false);
        phoneStatus.setPadding(0, dp(2), 0, dp(6));
        list.addView(phoneStatus);
        button("Allow phone music (Notification access)", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS));
            }
        });
        note("Android only shares what other apps are playing with apps that have notification access. "
                + "JARVIS Remote doesn't read or keep your notifications.");
        button("Test PC connection", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                Toast.makeText(WidgetSettingsActivity.this, "Checking " + ClockPrefs.pcBase(WidgetSettingsActivity.this) + " …",
                        Toast.LENGTH_SHORT).show();
                PcLink.refreshSoon(WidgetSettingsActivity.this, 0);
                v.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        MediaHub.Track pc = MediaHub.pc();
                        Toast.makeText(WidgetSettingsActivity.this,
                                pc.has() ? "PC is playing: " + pc.title : "No music from the PC (is PixelPet running on the same Wi-Fi?)",
                                Toast.LENGTH_LONG).show();
                    }
                }, 3500);
            }
        });
        note("Uses the PC address you set with the ⚙ IP button in the app.");

        // ── home screen
        header("Home screen widgets");
        button("＋  Add Clock", pinner(ClockWidgetProvider.class));
        button("＋  Add Now Playing", pinner(MusicWidgetProvider.class));
        button("＋  Add Clock + Music", pinner(ComboWidgetProvider.class));
        note("Or long-press your home screen → Widgets → JARVIS Remote.");

        list.addView(label("Clock widget style", 14, 0xCCFFFFFF, true));
        choices(ClockPrefs.WIDGET_STYLES, ClockPrefs.WIDGET_STYLE_NAMES, ClockPrefs.widgetStyle(this), new Chooser() {
            @Override
            public void pick(String key) {
                ClockPrefs.setWidgetStyle(WidgetSettingsActivity.this, key);
                WidgetUpdater.updateClock(WidgetSettingsActivity.this);
            }
        });

        list.addView(label("Accent colour", 14, 0xCCFFFFFF, true));
        LinearLayout swatches = new LinearLayout(this);
        for (final int color : ClockPrefs.ACCENTS) {
            View s = new View(this);
            GradientDrawable d = new GradientDrawable();
            d.setShape(GradientDrawable.OVAL);
            d.setColor(color);
            d.setStroke(dp(2), color == ClockPrefs.accent(this) ? Color.WHITE : 0x33FFFFFF);
            s.setBackground(d);
            s.setOnClickListener(new View.OnClickListener() {
                @Override
                public void onClick(View v) {
                    ClockPrefs.setAccent(WidgetSettingsActivity.this, color);
                    WidgetUpdater.updateAll(WidgetSettingsActivity.this);
                    recreate();
                }
            });
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(38), dp(38));
            lp.setMargins(dp(4), dp(8), dp(8), dp(8));
            swatches.addView(s, lp);
        }
        list.addView(swatches);

        // ── lock screen
        header("Lock screen");
        button("Open Lock Clock now", new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                startActivity(new Intent(WidgetSettingsActivity.this, LockClockActivity.class));
            }
        });

        autoSwitch = new Switch(this);
        autoSwitch.setText("Show Lock Clock when the phone locks");
        autoSwitch.setTextColor(Color.WHITE);
        autoSwitch.setTextSize(15);
        autoSwitch.setPadding(0, dp(12), 0, dp(4));
        autoSwitch.setChecked(ClockPrefs.lockAuto(this));
        autoSwitch.setOnCheckedChangeListener(new CompoundButton.OnCheckedChangeListener() {
            @Override
            public void onCheckedChanged(CompoundButton b, boolean on) {
                ClockPrefs.setLockAuto(WidgetSettingsActivity.this, on);
                if (on && !Settings.canDrawOverlays(WidgetSettingsActivity.this)) {
                    Toast.makeText(WidgetSettingsActivity.this,
                            "Allow \"Display over other apps\" so the Lock Clock can open when you lock the phone.",
                            Toast.LENGTH_LONG).show();
                    startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:" + getPackageName())));
                }
                refreshStatus();
            }
        });
        list.addView(autoSwitch);
        note("Needs notification access and \"Display over other apps\". It sits over your lock screen; "
                + "swipe up to unlock as usual. Android doesn't let apps replace the system lock screen itself.");

        list.addView(label("Lock Clock style", 14, 0xCCFFFFFF, true));
        choices(ClockPrefs.FACE_STYLES, ClockPrefs.FACE_STYLE_NAMES, ClockPrefs.faceStyle(this), new Chooser() {
            @Override
            public void pick(String key) {
                ClockPrefs.setFaceStyle(WidgetSettingsActivity.this, key);
            }
        });

        setContentView(scroll);
    }

    private View.OnClickListener pinner(final Class<?> provider) {
        return new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                AppWidgetManager m = AppWidgetManager.getInstance(WidgetSettingsActivity.this);
                if (m != null && m.isRequestPinAppWidgetSupported()) {
                    m.requestPinAppWidget(new ComponentName(WidgetSettingsActivity.this, provider), null, null);
                } else {
                    Toast.makeText(WidgetSettingsActivity.this,
                            "Long-press your home screen → Widgets → JARVIS Remote", Toast.LENGTH_LONG).show();
                }
            }
        };
    }

    private void refreshStatus() {
        boolean listener = NowPlayingService.isEnabled(this);
        phoneStatus.setText(listener ? "✅  Phone music: on" : "⚠️  Phone music: off — tap below to allow");
        if (autoSwitch != null && autoSwitch.isChecked()) {
            boolean overlay = Settings.canDrawOverlays(this);
            if (!overlay || !listener) {
                autoSwitch.setText("Show Lock Clock when the phone locks  (needs "
                        + (!listener ? "notification access" : "\"Display over other apps\"") + ")");
            } else {
                autoSwitch.setText("Show Lock Clock when the phone locks");
            }
        }
    }
}
