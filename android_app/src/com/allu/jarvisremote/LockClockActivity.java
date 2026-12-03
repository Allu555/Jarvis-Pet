package com.allu.jarvisremote;

import android.app.Activity;
import android.app.KeyguardManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.BatteryManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.GestureDetector;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.Window;
import android.view.WindowManager;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;

/**
 * Lock Clock: a full-screen clock and music face that can show over the lock
 * screen. Tap the clock to change its style; swipe up to unlock / close.
 *
 * Opened from the app, from the music widgets, or by itself when the phone
 * locks (if "Show on lock screen" is on). In that last case it closes itself
 * once you unlock the phone.
 */
public class LockClockActivity extends Activity implements MediaHub.Listener {

    static final String EXTRA_AUTO = "auto";

    private final Handler main = new Handler(Looper.getMainLooper());
    private ClockFaceView face;
    private ImageView backdrop, art, play;
    private TextView source, title, artist, posText, durText, battery;
    private ProgressBar progress;
    private LinearLayout card;
    private boolean auto;
    private boolean receiverOn;

    private final Runnable progressTick = new Runnable() {
        @Override
        public void run() {
            updateProgress();
            main.postDelayed(this, 1000);
        }
    };

    private final BroadcastReceiver receiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (Intent.ACTION_USER_PRESENT.equals(intent.getAction())) {
                if (auto) finish();              // phone unlocked: get out of the way
            } else if (Intent.ACTION_BATTERY_CHANGED.equals(intent.getAction())) {
                int level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1);
                int scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, 100);
                int status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1);
                boolean charging = status == BatteryManager.BATTERY_STATUS_CHARGING
                        || status == BatteryManager.BATTERY_STATUS_FULL;
                if (level >= 0) {
                    battery.setText((level * 100 / Math.max(1, scale)) + "%" + (charging ? "  ⚡" : ""));
                }
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        auto = getIntent().getBooleanExtra(EXTRA_AUTO, false);

        if (Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true);
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED);
        }
        requestWindowFeature(Window.FEATURE_NO_TITLE);
        Window w = getWindow();
        w.addFlags(WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS);
        w.setStatusBarColor(Color.TRANSPARENT);
        w.setNavigationBarColor(Color.TRANSPARENT);
        if (Build.VERSION.SDK_INT >= 28) {
            w.getAttributes().layoutInDisplayCutoutMode =
                    WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES;
        }
        hideSystemBars();
        buildUi();
    }

    @SuppressWarnings("deprecation")
    private void hideSystemBars() {
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_IMMERSIVE_STICKY | View.SYSTEM_UI_FLAG_FULLSCREEN
                        | View.SYSTEM_UI_FLAG_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE
                        | View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION);
    }

    private int dp(float v) {
        return (int) TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics());
    }

    private TextView text(float sp, int color, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
        t.setTextColor(color);
        t.setSingleLine(true);
        t.setEllipsize(TextUtils.TruncateAt.END);
        if (bold) t.setTypeface(android.graphics.Typeface.create("sans-serif-medium", android.graphics.Typeface.BOLD));
        return t;
    }

    private ImageView button(int icon, int sizeDp, final String cmd) {
        ImageView b = new ImageView(this);
        b.setImageResource(icon);
        int pad = dp(sizeDp * 0.24f);
        b.setPadding(pad, pad, pad, pad);
        b.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                v.performHapticFeedback(android.view.HapticFeedbackConstants.VIRTUAL_KEY);
                MediaActionReceiver.send(LockClockActivity.this, cmd);
            }
        });
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(sizeDp), dp(sizeDp));
        lp.setMargins(dp(10), 0, dp(10), 0);
        b.setLayoutParams(lp);
        return b;
    }

    private void buildUi() {
        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#060609"));

        backdrop = new ImageView(this);
        backdrop.setScaleType(ImageView.ScaleType.CENTER_CROP);
        root.addView(backdrop, new FrameLayout.LayoutParams(-1, -1));

        View shade = new View(this);
        GradientDrawable g = new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{0x80000000, 0x66000000, 0xD9000000});
        shade.setBackground(g);
        root.addView(shade, new FrameLayout.LayoutParams(-1, -1));

        battery = text(14, 0xD9FFFFFF, true);
        FrameLayout.LayoutParams blp = new FrameLayout.LayoutParams(-2, -2, Gravity.TOP | Gravity.END);
        blp.setMargins(0, dp(28), dp(24), 0);
        root.addView(battery, blp);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setGravity(Gravity.CENTER_HORIZONTAL);
        col.setPadding(dp(20), dp(70), dp(20), dp(40));
        root.addView(col, new FrameLayout.LayoutParams(-1, -1));

        face = new ClockFaceView(this);
        face.setOnClickListener(new View.OnClickListener() {
            @Override
            public void onClick(View v) {
                ClockPrefs.cycleFaceStyle(LockClockActivity.this);
                face.setStyle(ClockPrefs.faceStyle(LockClockActivity.this));
            }
        });
        col.addView(face, new LinearLayout.LayoutParams(-1, 0, 1.25f));

        View spacer = new View(this);
        col.addView(spacer, new LinearLayout.LayoutParams(-1, 0, 0.15f));

        // music card
        card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(18), dp(18), dp(18), dp(12));
        GradientDrawable cardBg = new GradientDrawable();
        cardBg.setColor(0x26FFFFFF);
        cardBg.setCornerRadius(dp(28));
        cardBg.setStroke(dp(1), 0x26FFFFFF);
        card.setBackground(cardBg);

        LinearLayout top = new LinearLayout(this);
        top.setOrientation(LinearLayout.HORIZONTAL);
        top.setGravity(Gravity.CENTER_VERTICAL);
        art = new ImageView(this);
        art.setScaleType(ImageView.ScaleType.CENTER_CROP);
        top.addView(art, new LinearLayout.LayoutParams(dp(76), dp(76)));
        LinearLayout meta = new LinearLayout(this);
        meta.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams mlp = new LinearLayout.LayoutParams(0, -2, 1f);
        mlp.setMargins(dp(14), 0, 0, 0);
        source = text(10, 0xFF8B7BFF, true);
        source.setLetterSpacing(0.08f);
        title = text(18, Color.WHITE, true);
        artist = text(14, 0xB3FFFFFF, false);
        meta.addView(source);
        meta.addView(title);
        meta.addView(artist);
        top.addView(meta, mlp);
        card.addView(top);

        progress = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progress.setMax(1000);
        progress.setProgressDrawable(getResources().getDrawable(R.drawable.widget_progress, getTheme()));
        LinearLayout.LayoutParams plp = new LinearLayout.LayoutParams(-1, dp(4));
        plp.setMargins(0, dp(16), 0, dp(4));
        card.addView(progress, plp);

        FrameLayout times = new FrameLayout(this);
        posText = text(11, 0x99FFFFFF, false);
        durText = text(11, 0x99FFFFFF, false);
        times.addView(posText, new FrameLayout.LayoutParams(-2, -2, Gravity.START));
        times.addView(durText, new FrameLayout.LayoutParams(-2, -2, Gravity.END));
        card.addView(times);

        LinearLayout btns = new LinearLayout(this);
        btns.setGravity(Gravity.CENTER);
        btns.addView(button(R.drawable.ic_w_prev, 52, MediaActionReceiver.PREV));
        play = button(R.drawable.ic_w_play, 64, MediaActionReceiver.PLAY);
        play.setBackgroundResource(R.drawable.widget_play_bg);
        btns.addView(play);
        btns.addView(button(R.drawable.ic_w_next, 52, MediaActionReceiver.NEXT));
        card.addView(btns, new LinearLayout.LayoutParams(-1, -2));

        LinearLayout.LayoutParams clp = new LinearLayout.LayoutParams(-1, -2);
        col.addView(card, clp);

        View spacer2 = new View(this);
        col.addView(spacer2, new LinearLayout.LayoutParams(-1, 0, 0.35f));

        TextView hint = text(13, 0x8CFFFFFF, false);
        hint.setGravity(Gravity.CENTER);
        hint.setText("⌃  Swipe up to unlock  ·  tap the clock for a new style");
        col.addView(hint, new LinearLayout.LayoutParams(-1, -2));

        final GestureDetector swipe = new GestureDetector(this, new GestureDetector.SimpleOnGestureListener() {
            @Override
            public boolean onDown(MotionEvent e) {
                return true;
            }

            @Override
            public boolean onFling(MotionEvent e1, MotionEvent e2, float vx, float vy) {
                if (e1 != null && e1.getY() - e2.getY() > dp(80) && Math.abs(vy) > Math.abs(vx)) {
                    unlock();
                    return true;
                }
                return false;
            }
        });
        root.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View v, MotionEvent event) {
                return swipe.onTouchEvent(event);
            }
        });
        col.setOnTouchListener(new View.OnTouchListener() {
            @Override
            public boolean onTouch(View v, MotionEvent event) {
                return swipe.onTouchEvent(event);
            }
        });

        setContentView(root);
    }

    private void unlock() {
        KeyguardManager km = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
        if (km != null && km.isKeyguardLocked()) {
            km.requestDismissKeyguard(this, new KeyguardManager.KeyguardDismissCallback() {
                @Override
                public void onDismissSucceeded() {
                    finish();
                }
            });
        } else {
            finish();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        auto = intent.getBooleanExtra(EXTRA_AUTO, false);
    }

    @Override
    protected void onResume() {
        super.onResume();
        hideSystemBars();
        face.setStyle(ClockPrefs.faceStyle(this));
        MediaHub.addListener(this);
        PcLink.setLockClockOpen(this, true);
        PcLink.refreshSoon(this, 0);
        onMediaChanged();
        main.post(progressTick);
        if (!receiverOn) {
            IntentFilter f = new IntentFilter();
            f.addAction(Intent.ACTION_USER_PRESENT);
            f.addAction(Intent.ACTION_BATTERY_CHANGED);
            registerReceiver(receiver, f);
            receiverOn = true;
        }
    }

    @Override
    protected void onPause() {
        MediaHub.removeListener(this);
        PcLink.setLockClockOpen(this, false);
        main.removeCallbacks(progressTick);
        if (receiverOn) {
            unregisterReceiver(receiver);
            receiverOn = false;
        }
        super.onPause();
    }

    @Override
    public void onMediaChanged() {
        MediaHub.Track t = MediaHub.active();
        int themeAccent = ClockPrefs.accent(this);
        int accent = t.has() ? t.accent : themeAccent;
        face.setAccent(accent);
        source.setTextColor(accent);
        if (t.has()) {
            source.setText(t.sourceLabel());
            title.setText(t.title);
            artist.setText(t.artist);
            if (t.art != null) art.setImageBitmap(t.art);
            else art.setImageResource(R.drawable.widget_art_placeholder);
            // A 24px copy stretched to full screen reads as a soft blur.
            backdrop.setImageBitmap(t.artSmall);
            play.setImageResource(t.playing ? R.drawable.ic_w_pause : R.drawable.ic_w_play);
        } else {
            source.setText("MUSIC");
            title.setText("Nothing playing");
            artist.setText("Play music on your phone or PC");
            art.setImageResource(R.drawable.widget_art_placeholder);
            backdrop.setImageDrawable(null);
            play.setImageResource(R.drawable.ic_w_play);
        }
        updateProgress();
    }

    private void updateProgress() {
        MediaHub.Track t = MediaHub.active();
        if (t.has() && t.durMs > 0) {
            long pos = t.position();
            progress.setVisibility(View.VISIBLE);
            progress.setProgress((int) (pos * 1000 / t.durMs));
            posText.setText(MediaHub.fmt(pos));
            durText.setText("-" + MediaHub.fmt(t.durMs - pos));
        } else {
            progress.setVisibility(View.INVISIBLE);
            posText.setText("");
            durText.setText("");
        }
    }
}
