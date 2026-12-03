package com.allu.jarvisremote;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.media.AudioManager;
import android.media.session.MediaController;
import android.os.SystemClock;
import android.view.KeyEvent;

/** Handles prev / play / next taps from the widgets and the Lock Clock. */
public class MediaActionReceiver extends BroadcastReceiver {

    static final String ACTION = "com.allu.jarvisremote.WIDGET_MEDIA";
    static final String EXTRA_CMD = "cmd";
    static final String PREV = "prev", PLAY = "play", NEXT = "next";

    @Override
    public void onReceive(Context context, Intent intent) {
        String cmd = intent.getStringExtra(EXTRA_CMD);
        if (cmd != null) send(context, cmd);
    }

    static void send(Context ctx, String cmd) {
        MediaHub.Track t = MediaHub.active();
        if (MediaHub.SOURCE_PC.equals(t.source) && t.has()) {
            if (PLAY.equals(cmd)) MediaHub.optimisticToggle(ctx);
            PcLink.sendCommand(ctx, PLAY.equals(cmd) ? "play_pause" : NEXT.equals(cmd) ? "next_track" : "prev_track");
            return;
        }

        MediaController c = NowPlayingService.phoneController();
        if (c != null) {
            MediaController.TransportControls tc = c.getTransportControls();
            if (PLAY.equals(cmd)) {
                if (t.playing) tc.pause();
                else tc.play();
                MediaHub.optimisticToggle(ctx);
            } else if (NEXT.equals(cmd)) {
                tc.skipToNext();
            } else {
                tc.skipToPrevious();
            }
            return;
        }

        // No notification access: a media key still reaches whichever app plays.
        int key = PLAY.equals(cmd) ? KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE
                : NEXT.equals(cmd) ? KeyEvent.KEYCODE_MEDIA_NEXT : KeyEvent.KEYCODE_MEDIA_PREVIOUS;
        AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
        if (am != null) {
            long now = SystemClock.uptimeMillis();
            am.dispatchMediaKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_DOWN, key, 0));
            am.dispatchMediaKeyEvent(new KeyEvent(now, now, KeyEvent.ACTION_UP, key, 0));
        }
    }
}
