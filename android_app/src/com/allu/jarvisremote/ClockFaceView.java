package com.allu.jarvisremote;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Rect;
import android.graphics.Typeface;
import android.text.format.DateFormat;
import android.view.View;

import java.util.Calendar;
import java.util.Locale;

/**
 * Full-size clock face for the Lock Clock: Bold Stacked, Digital, Analog or
 * Minimal (the same four faces as the PC's desktop clock).
 */
public class ClockFaceView extends View {

    private String style = "digital";
    private int accent = Color.parseColor("#8B7BFF");
    private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Paint shadow = new Paint(Paint.ANTI_ALIAS_FLAG);
    private final Rect bounds = new Rect();
    private final Typeface black = Typeface.create("sans-serif-black", Typeface.NORMAL);
    private final Typeface medium = Typeface.create("sans-serif-medium", Typeface.NORMAL);
    private final Typeface thin = Typeface.create("sans-serif-thin", Typeface.NORMAL);
    private final Typeface light = Typeface.create("sans-serif-light", Typeface.NORMAL);

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            invalidate();
            long now = System.currentTimeMillis();
            postDelayed(this, 1000 - (now % 1000) + 5);
        }
    };

    public ClockFaceView(Context c) {
        super(c);
        shadow.setColor(0x59000000);
    }

    void setStyle(String s) {
        style = s;
        invalidate();
    }

    void setAccent(int c) {
        if (accent != c) {
            accent = c;
            invalidate();
        }
    }

    @Override
    protected void onAttachedToWindow() {
        super.onAttachedToWindow();
        post(tick);
    }

    @Override
    protected void onDetachedFromWindow() {
        removeCallbacks(tick);
        super.onDetachedFromWindow();
    }

    private boolean is24() {
        return DateFormat.is24HourFormat(getContext());
    }

    private String hour(Calendar c, boolean pad) {
        int h = is24() ? c.get(Calendar.HOUR_OF_DAY) : (c.get(Calendar.HOUR) == 0 ? 12 : c.get(Calendar.HOUR));
        return pad || is24() ? String.format(Locale.US, "%02d", h) : String.valueOf(h);
    }

    /** Sets the paint so digits are `inkH` tall (and fit in maxW); returns the ink bounds. */
    private void fit(String text, Typeface tf, float inkH, float maxW) {
        paint.setTypeface(tf);
        paint.setTextSize(100);
        paint.getTextBounds("0123456789", 0, 10, bounds);
        float size = 100f * inkH / Math.max(1, bounds.height());
        paint.setTextSize(size);
        float w = paint.measureText(text);
        if (w > maxW && maxW > 0) paint.setTextSize(size * maxW / w);
    }

    /** Draws text centred on (cx, cy) by ink, with a soft drop shadow. */
    private void drawCentered(Canvas cv, String text, float cx, float cy, int color) {
        paint.setTextAlign(Paint.Align.CENTER);
        paint.getTextBounds(text, 0, text.length(), bounds);
        float y = cy - bounds.exactCenterY();
        shadow.setTypeface(paint.getTypeface());
        shadow.setTextSize(paint.getTextSize());
        shadow.setTextAlign(Paint.Align.CENTER);
        shadow.setLetterSpacing(paint.getLetterSpacing());
        cv.drawText(text, cx, y + Math.max(2f, paint.getTextSize() * 0.02f), shadow);
        paint.setColor(color);
        cv.drawText(text, cx, y, paint);
    }

    private void smallText(Canvas cv, String text, float cx, float cy, float size, Typeface tf, int color, float spacing) {
        paint.setTypeface(tf);
        paint.setTextSize(size);
        paint.setLetterSpacing(spacing);
        drawCentered(cv, text, cx, cy, color);
        paint.setLetterSpacing(0f);
    }

    @Override
    protected void onDraw(Canvas cv) {
        float W = getWidth(), H = getHeight();
        if (W <= 0 || H <= 0) return;
        Calendar now = Calendar.getInstance();
        int white = 0xF5FFFFFF, dim = 0xBFFFFFFF;
        String mm = String.format(Locale.US, "%02d", now.get(Calendar.MINUTE));
        String date = DateFormat.format("EEEE, d MMMM", now).toString();
        float cx = W / 2f;
        paint.setStyle(Paint.Style.FILL);

        if ("bold".equals(style)) {
            float dateH = H * 0.11f;
            float line = (H - dateH) / 2f;
            fit("00", black, line * 0.8f, W * 0.95f);
            drawCentered(cv, hour(now, true), cx, line * 0.52f, white);
            drawCentered(cv, mm, cx, line * 1.48f, accent);
            smallText(cv, date, cx, H - dateH / 2f, dateH * 0.5f, medium, dim, 0f);
            return;
        }

        if ("analog".equals(style)) {
            float dateH = H * 0.11f;
            float side = Math.min(W, H - dateH) * 0.94f;
            float r = side / 2f, ccx = cx, ccy = (H - dateH) / 2f;
            paint.setColor(0x9910101A);
            cv.drawCircle(ccx, ccy, r, paint);
            paint.setStyle(Paint.Style.STROKE);
            paint.setStrokeWidth(Math.max(1f, side * 0.006f));
            paint.setColor(0x2EFFFFFF);
            cv.drawCircle(ccx, ccy, r, paint);
            paint.setStrokeCap(Paint.Cap.ROUND);
            for (int i = 0; i < 60; i++) {
                boolean major = i % 5 == 0;
                double a = Math.toRadians(i * 6);
                float r1 = r * (major ? 0.80f : 0.87f), r2 = r * 0.92f;
                paint.setStrokeWidth(side * (major ? 0.016f : 0.006f));
                paint.setColor(major ? 0xDDFFFFFF : 0x46FFFFFF);
                cv.drawLine(ccx + r1 * (float) Math.sin(a), ccy - r1 * (float) Math.cos(a),
                        ccx + r2 * (float) Math.sin(a), ccy - r2 * (float) Math.cos(a), paint);
            }
            float sec = now.get(Calendar.SECOND);
            float min = now.get(Calendar.MINUTE) + sec / 60f;
            float hr = now.get(Calendar.HOUR) + min / 60f;
            hand(cv, ccx, ccy, hr * 30f, r * 0.50f, side * 0.034f, white, 0);
            hand(cv, ccx, ccy, min * 6f, r * 0.74f, side * 0.022f, white, 0);
            hand(cv, ccx, ccy, sec * 6f, r * 0.82f, side * 0.008f, accent, r * 0.16f);
            paint.setStyle(Paint.Style.FILL);
            paint.setColor(accent);
            cv.drawCircle(ccx, ccy, side * 0.025f, paint);
            smallText(cv, date, cx, H - dateH / 2f, dateH * 0.45f, medium, dim, 0f);
            return;
        }

        if ("minimal".equals(style)) {
            float top = H * 0.16f, dateH = H * 0.16f, mid = H - top - dateH;
            smallText(cv, DateFormat.format("EEEE", now).toString().toUpperCase(Locale.getDefault()),
                    cx, top / 2f, top * 0.5f, black, accent, 0.25f);
            String t = hour(now, false) + ":" + mm;
            fit(t, thin, mid * 0.62f, W * 0.95f);
            drawCentered(cv, t, cx, top + mid / 2f, white);
            smallText(cv, DateFormat.format("d MMMM yyyy", now).toString(), cx, H - dateH / 2f,
                    dateH * 0.42f, light, dim, 0f);
            return;
        }

        // digital
        float dateH = H * 0.2f, body = H - dateH;
        String t = hour(now, false) + ":" + mm;
        fit(t, medium, body * 0.6f, W * 0.74f);
        float mainW = paint.measureText(t);
        float mainSize = paint.getTextSize();
        Paint sub = new Paint(Paint.ANTI_ALIAS_FLAG);
        sub.setTypeface(black);
        sub.setTextSize(mainSize * 0.3f);
        String secs = String.format(Locale.US, "%02d", now.get(Calendar.SECOND));
        String ampm = is24() ? "" : DateFormat.format("a", now).toString().toUpperCase(Locale.getDefault());
        float subW = Math.max(sub.measureText(secs), sub.measureText(ampm.isEmpty() ? "00" : ampm));
        float gap = mainSize * 0.06f;
        float left = cx - (mainW + gap + subW) / 2f;
        float cy = body / 2f;
        drawCentered(cv, t, left + mainW / 2f, cy, white);
        paint.getTextBounds("0", 0, 1, bounds);
        float inkTop = cy - bounds.height() / 2f;
        float subX = left + mainW + gap;
        sub.setColor(accent);
        Rect sb = new Rect();
        sub.getTextBounds("0", 0, 1, sb);
        cv.drawText(secs, subX, inkTop + sb.height(), sub);
        if (!ampm.isEmpty()) {
            sub.setColor(dim);
            cv.drawText(ampm, subX, inkTop + sb.height() * 2.5f, sub);
        }
        smallText(cv, date, cx, H - dateH / 2f, dateH * 0.38f, medium, dim, 0f);
    }

    private void hand(Canvas cv, float cx, float cy, float deg, float len, float width, int color, float tail) {
        double a = Math.toRadians(deg);
        float dx = (float) Math.sin(a), dy = (float) -Math.cos(a);
        paint.setStyle(Paint.Style.STROKE);
        paint.setStrokeCap(Paint.Cap.ROUND);
        paint.setStrokeWidth(width);
        paint.setColor(color);
        cv.drawLine(cx - dx * tail, cy - dy * tail, cx + dx * len, cy + dy * len, paint);
    }
}
