package com.allu.jarvisremote;

import android.content.BroadcastReceiver;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.media.MediaMetadata;
import android.media.session.MediaController;
import android.media.session.MediaSessionManager;
import android.media.session.PlaybackState;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.provider.Settings;
import android.service.notification.NotificationListenerService;

import java.util.ArrayList;
import java.util.List;

/**
 * Reads what the phone itself is playing (Spotify, YouTube Music, …).
 *
 * Android only shares other apps' media sessions with a notification listener,
 * so this needs "Notification access" (we never read or store notifications).
 * Being a long-lived service, it also restarts PC polling when the screen turns
 * on and opens the Lock Clock when the phone locks (if that's switched on).
 */
public class NowPlayingService extends NotificationListenerService
        implements MediaSessionManager.OnActiveSessionsChangedListener {

    private static NowPlayingService instance;

    private final Handler main = new Handler(Looper.getMainLooper());
    private MediaSessionManager sessions;
    private final List<MediaController> controllers = new ArrayList<>();
    private MediaController current;
    private Bitmap lastRawArt;
    private MediaHub.Track lastArtTrack;
    private boolean screenReceiverOn;

    private final MediaController.Callback callback = new MediaController.Callback() {
        @Override
        public void onPlaybackStateChanged(PlaybackState state) {
            schedulePick();
        }

        @Override
        public void onMetadataChanged(MediaMetadata metadata) {
            schedulePick();
        }

        @Override
        public void onSessionDestroyed() {
            schedulePick();
        }
    };

    private final Runnable pickRunnable = new Runnable() {
        @Override
        public void run() {
            pick();
        }
    };

    /** Moves the widgets' progress bar every 5 s while phone music plays and the screen is on. */
    private final Runnable progressTick = new Runnable() {
        @Override
        public void run() {
            MediaHub.Track t = MediaHub.active();
            android.os.PowerManager pm = (android.os.PowerManager) getSystemService(Context.POWER_SERVICE);
            boolean screenOn = pm == null || pm.isInteractive();
            if (screenOn && t.playing && MediaHub.SOURCE_PHONE.equals(t.source)
                    && PcLink.hasMusicWidgets(NowPlayingService.this)) {
                WidgetUpdater.updateMusic(NowPlayingService.this);
                main.postDelayed(this, 5000);
            }
        }
    };

    private void startProgressTick() {
        main.removeCallbacks(progressTick);
        main.postDelayed(progressTick, 5000);
    }

    private final BroadcastReceiver screenReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            String a = intent.getAction();
            if (Intent.ACTION_SCREEN_ON.equals(a)) {
                PcLink.kick(context);
                WidgetUpdater.updateMusic(context);
                startProgressTick();
            } else if (Intent.ACTION_SCREEN_OFF.equals(a)) {
                maybeShowLockClock(context);
            }
        }
    };

    static boolean isEnabled(Context c) {
        String flat = Settings.Secure.getString(c.getContentResolver(), "enabled_notification_listeners");
        return flat != null && flat.contains(new ComponentName(c, NowPlayingService.class).flattenToString());
    }

    /** The controller for what the phone is playing, if any (used by widget buttons). */
    static MediaController phoneController() {
        NowPlayingService s = instance;
        return s == null ? null : s.current;
    }

    @Override
    public void onListenerConnected() {
        super.onListenerConnected();
        instance = this;
        try {
            sessions = (MediaSessionManager) getSystemService(Context.MEDIA_SESSION_SERVICE);
            ComponentName me = new ComponentName(this, NowPlayingService.class);
            sessions.addOnActiveSessionsChangedListener(this, me, main);
            onActiveSessionsChanged(sessions.getActiveSessions(me));
        } catch (SecurityException e) {
            sessions = null;
        }
        if (!screenReceiverOn) {
            IntentFilter f = new IntentFilter();
            f.addAction(Intent.ACTION_SCREEN_ON);
            f.addAction(Intent.ACTION_SCREEN_OFF);
            registerReceiver(screenReceiver, f);
            screenReceiverOn = true;
        }
        PcLink.kick(this);
    }

    @Override
    public void onListenerDisconnected() {
        cleanup();
        super.onListenerDisconnected();
    }

    @Override
    public void onDestroy() {
        cleanup();
        super.onDestroy();
    }

    private void cleanup() {
        main.removeCallbacks(progressTick);
        main.removeCallbacks(pickRunnable);
        if (sessions != null) {
            try {
                sessions.removeOnActiveSessionsChangedListener(this);
            } catch (Exception ignored) {
            }
        }
        for (MediaController c : controllers) c.unregisterCallback(callback);
        controllers.clear();
        current = null;
        if (screenReceiverOn) {
            try {
                unregisterReceiver(screenReceiver);
            } catch (Exception ignored) {
            }
            screenReceiverOn = false;
        }
        if (instance == this) instance = null;
    }

    @Override
    public void onActiveSessionsChanged(List<MediaController> list) {
        for (MediaController c : controllers) c.unregisterCallback(callback);
        controllers.clear();
        if (list != null) {
            for (MediaController c : list) {
                if (getPackageName().equals(c.getPackageName())) continue;
                c.registerCallback(callback, main);
                controllers.add(c);
            }
        }
        schedulePick();
    }

    private void schedulePick() {
        main.removeCallbacks(pickRunnable);
        main.postDelayed(pickRunnable, 150);
    }

    /** Chooses the playing session (else the first one with a title) and publishes it. */
    private void pick() {
        MediaController best = null;
        for (MediaController c : controllers) {
            PlaybackState st = c.getPlaybackState();
            if (st != null && st.getState() == PlaybackState.STATE_PLAYING && title(c).length() > 0) {
                best = c;
                break;
            }
        }
        if (best == null) {
            for (MediaController c : controllers) {
                if (title(c).length() > 0) {
                    best = c;
                    break;
                }
            }
        }
        current = best;
        if (best == null) {
            MediaHub.setPhone(this, null);
            return;
        }

        MediaMetadata md = best.getMetadata();
        PlaybackState st = best.getPlaybackState();
        MediaHub.Track t = new MediaHub.Track();
        t.title = title(best);
        t.artist = text(md, MediaMetadata.METADATA_KEY_ARTIST);
        if (t.artist.isEmpty()) t.artist = text(md, MediaMetadata.METADATA_KEY_ALBUM_ARTIST);
        if (t.artist.isEmpty()) t.artist = text(md, MediaMetadata.METADATA_KEY_DISPLAY_SUBTITLE);
        t.app = appLabel(best.getPackageName());
        if (st != null) {
            t.playing = st.getState() == PlaybackState.STATE_PLAYING;
            t.posMs = Math.max(0, st.getPosition());
            long upd = st.getLastPositionUpdateTime();
            t.posAtMs = upd > 0 ? upd : SystemClock.elapsedRealtime();
            t.speed = st.getPlaybackSpeed() > 0 ? st.getPlaybackSpeed() : 1f;
        } else {
            t.posAtMs = SystemClock.elapsedRealtime();
        }
        if (md != null) t.durMs = Math.max(0, md.getLong(MediaMetadata.METADATA_KEY_DURATION));

        Bitmap raw = null;
        if (md != null) {
            raw = md.getBitmap(MediaMetadata.METADATA_KEY_ALBUM_ART);
            if (raw == null) raw = md.getBitmap(MediaMetadata.METADATA_KEY_ART);
            if (raw == null) raw = md.getBitmap(MediaMetadata.METADATA_KEY_DISPLAY_ICON);
        }
        int fallback = ClockPrefs.accent(this);
        if (raw != null && raw == lastRawArt && lastArtTrack != null) {
            // Same artwork object as last time: reuse the processed bitmaps.
            t.art = lastArtTrack.art;
            t.artSmall = lastArtTrack.artSmall;
            t.accent = lastArtTrack.accent;
        } else {
            MediaHub.setArt(t, raw, fallback);
            lastRawArt = raw;
        }
        lastArtTrack = t;
        MediaHub.setPhone(this, t);
        if (t.playing) startProgressTick();
    }

    private static String title(MediaController c) {
        MediaMetadata md = c.getMetadata();
        String s = text(md, MediaMetadata.METADATA_KEY_TITLE);
        return s.isEmpty() ? text(md, MediaMetadata.METADATA_KEY_DISPLAY_TITLE) : s;
    }

    private static String text(MediaMetadata md, String key) {
        if (md == null) return "";
        CharSequence cs = md.getText(key);
        return cs == null ? "" : cs.toString().trim();
    }

    private String appLabel(String pkg) {
        try {
            PackageManager pm = getPackageManager();
            ApplicationInfo ai = pm.getApplicationInfo(pkg, 0);
            return pm.getApplicationLabel(ai).toString();
        } catch (Exception e) {
            return "";
        }
    }

    private static void maybeShowLockClock(Context c) {
        if (!ClockPrefs.lockAuto(c)) return;
        // Android only lets a background app open a screen if it may draw over other apps.
        if (!Settings.canDrawOverlays(c)) return;
        Intent i = new Intent(c, LockClockActivity.class);
        i.putExtra(LockClockActivity.EXTRA_AUTO, true);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_ANIMATION
                | Intent.FLAG_ACTIVITY_EXCLUDE_FROM_RECENTS);
        try {
            c.startActivity(i);
        } catch (Exception ignored) {
        }
    }
}
