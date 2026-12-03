"""
Vector icon painters for the Origin Island (moved out of origin_island.py).

Every icon is drawn with QPainter paths at a given centre point, so it stays
crisp at any DPI. Mixed into ``OriginIsland``; the only island state an icon
reads is ``self._anim_time`` for the few that animate.
"""

from __future__ import annotations

import math
from typing import Optional

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (QColor, QFont, QLinearGradient, QPainter, QPainterPath,
                           QPen, QPolygonF, QRadialGradient)


class IslandIconsMixin:

    def _draw_vector_spark(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(0, 240, 255), scale: float = 1.0):
        """Draws a sleek 4-point AI spark icon (Gemini/Claude/JARVIS AI Core)."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        path = QPainterPath()
        r = 7.0 * scale
        inner = 2.0 * scale
        path.moveTo(cx, cy - r)
        path.quadTo(cx, cy - inner, cx + inner, cy)
        path.quadTo(cx, cy + inner, cx, cy + r)
        path.quadTo(cx, cy + inner, cx - inner, cy)
        path.quadTo(cx, cy - inner, cx, cy - r)
        p.drawPath(path)
        # Center glow core dot
        p.setBrush(QColor(255, 255, 255, 230))
        p.drawEllipse(QPointF(cx, cy), 1.2 * scale, 1.2 * scale)
        p.restore()

    def _draw_vector_mic(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255), scale: float = 1.0):
        """Draws a crisp vector microphone icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(cx - 3.0 * scale, cy - 6.5 * scale, 6.0 * scale, 10.0 * scale), 3.0 * scale, 3.0 * scale)
        p.setPen(QPen(color, 1.4 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        arc_rect = QRectF(cx - 5.5 * scale, cy - 4.0 * scale, 11.0 * scale, 9.5 * scale)
        p.drawArc(arc_rect, 0, -180 * 16)
        p.drawLine(QPointF(cx, cy + 5.5 * scale), QPointF(cx, cy + 8.5 * scale))
        p.drawLine(QPointF(cx - 3.5 * scale, cy + 8.5 * scale), QPointF(cx + 3.5 * scale, cy + 8.5 * scale))
        p.restore()

    def _draw_vector_send(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255), scale: float = 1.0):
        """Draws a crisp paper airplane send icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.3 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(cx - 4.5 * scale, cy - 4.5 * scale)
        path.lineTo(cx + 5.5 * scale, cy)
        path.lineTo(cx - 4.5 * scale, cy + 4.5 * scale)
        path.lineTo(cx - 1.5 * scale, cy)
        path.closeSubpath()
        p.drawPath(path)
        p.restore()

    def _draw_vector_camera(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255), scale: float = 1.0):
        """Draws a clean minimal vector camera icon for screenshots without emojis."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.25 * scale, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        w_cam, h_cam = 13.0 * scale, 8.5 * scale
        p.drawRoundedRect(QRectF(cx - w_cam / 2.0, cy - h_cam / 2.0 + 1.2 * scale, w_cam, h_cam), 2.0 * scale, 2.0 * scale)
        # Top bump
        p.drawRoundedRect(QRectF(cx - 3.2 * scale, cy - h_cam / 2.0 - 1.2 * scale, 6.4 * scale, 2.2 * scale), 1.0 * scale, 1.0 * scale)
        # Lens
        p.drawEllipse(QPointF(cx, cy + 1.2 * scale), 2.4 * scale, 2.4 * scale)
        p.restore()

    def _draw_vector_play_circle(self, p: QPainter, cx: int, cy: int, r: int = 10, is_playing: bool = False, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPoint(cx, cy), r, r)

        if is_playing:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(cx - 3.5, cy - 4.5, 2.2, 9), 1, 1)
            p.drawRoundedRect(QRectF(cx + 1.3, cy - 4.5, 2.2, 9), 1, 1)
        else:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(color)
            tri = QPainterPath()
            tri.moveTo(cx - 2.5, cy - 4.8)
            tri.lineTo(cx - 2.5, cy + 4.8)
            tri.lineTo(cx + 4.8, cy)
            tri.closeSubpath()
            p.drawPath(tri)
        p.restore()

    def _draw_vector_note(self, p: QPainter, cx: int, cy: int, size: int = 14, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPoint(cx - 3, cy + 3), 3, 2)
        p.drawRect(QRectF(cx - 1, cy - 5, 1.6, 8))
        flag = QPainterPath()
        flag.moveTo(cx - 1, cy - 5)
        flag.quadTo(cx + 4, cy - 4, cx + 4, cy - 1)
        flag.quadTo(cx + 2, cy - 3, cx - 1, cy - 2)
        flag.closeSubpath()
        p.drawPath(flag)
        p.restore()

    def _draw_vector_speaker(self, p: QPainter, cx: int, cy: int, level: int = 2, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        
        # Speaker cone
        cone = QPainterPath()
        cone.moveTo(cx - 5, cy - 2.5)
        cone.lineTo(cx - 2, cy - 2.5)
        cone.lineTo(cx + 2, cy - 5.5)
        cone.lineTo(cx + 2, cy + 5.5)
        cone.lineTo(cx - 2, cy + 2.5)
        cone.lineTo(cx - 5, cy + 2.5)
        cone.closeSubpath()

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(cone)

        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        if level == 0:
            # Mute X
            p.drawLine(cx + 4, cy - 3, cx + 8, cy + 3)
            p.drawLine(cx + 8, cy - 3, cx + 4, cy + 3)
        elif level == 1:
            # Single sound arc (Volume Down / Low)
            p.drawArc(QRectF(cx + 1, cy - 4, 6, 8), -50 * 16, 100 * 16)
        elif level >= 2:
            # Double sound arcs (Volume Up / High)
            p.drawArc(QRectF(cx + 1, cy - 4, 6, 8), -50 * 16, 100 * 16)
            p.drawArc(QRectF(cx + 4, cy - 6, 7, 12), -50 * 16, 100 * 16)

        p.restore()

    def _draw_vector_weather_icon(self, p: QPainter, cx: int, cy: int, icon_type: str = "sun", color: QColor = QColor(255, 255, 255), scale: float = 1.0):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.translate(cx, cy)
        p.scale(scale, scale)

        t = self._anim_time

        if icon_type in ["sun", "hot"]:
            # Radiant rotating sun corona + pulsating solar flares
            rot = (t * 25.0) % 360.0
            p.save()
            p.rotate(rot)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 180, 0, 80))
            p.drawEllipse(QPoint(0, 0), 7, 7)
            
            p.setBrush(QColor(255, 204, 0))
            p.drawEllipse(QPoint(0, 0), 5, 5)

            pen = QPen(QColor(255, 214, 10), 1.4)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            ray_len = 9.5 + math.sin(t * 4.0) * 1.0
            for angle in [0, 45, 90, 135, 180, 225, 270, 315]:
                rad = math.radians(angle)
                x1 = math.cos(rad) * 6.5
                y1 = math.sin(rad) * 6.5
                x2 = math.cos(rad) * ray_len
                y2 = math.sin(rad) * ray_len
                p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
            p.restore()

            if icon_type == "hot":
                # Shimmer wave below sun
                p.setPen(QPen(QColor(255, 150, 50, 180), 1.2))
                wave = QPainterPath()
                wave.moveTo(-6, 8 + math.sin(t * 3.0) * 1.5)
                wave.quadTo(0, 8 - math.sin(t * 3.0) * 1.5, 6, 8 + math.sin(t * 3.0) * 1.5)
                p.drawPath(wave)

        elif icon_type == "night":
            # Glowing crescent moon with starlight halo
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 214, 10, 40))
            p.drawEllipse(QPoint(0, 0), 9, 9)

            cres = QPainterPath()
            cres.moveTo(2, -6)
            cres.cubicTo(6, -2, 6, 4, 1, 6)
            cres.cubicTo(-5, 6, -7, -1, -3, -6)
            cres.cubicTo(-2, -3, 0, -5, 2, -6)
            cres.closeSubpath()
            p.setBrush(QColor(255, 214, 10))
            p.drawPath(cres)

            # Animated twinkle star
            star_a = int(120 + 130 * abs(math.sin(t * 3.0)))
            p.setBrush(QColor(255, 255, 255, star_a))
            p.drawEllipse(QPointF(5.5, -4.5), 1.2, 1.2)

        elif icon_type in ["rain", "thunder"]:
            # Cloud base
            cloud = QPainterPath()
            cloud.moveTo(-7, 0)
            cloud.cubicTo(-9, -3, -5, -7, -2, -5)
            cloud.cubicTo(0, -9, 6, -8, 6, -4)
            cloud.cubicTo(9, -3, 9, 1, 6, 2)
            cloud.lineTo(-6, 2)
            cloud.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(200, 220, 240, 230))
            p.drawPath(cloud)

            if icon_type == "rain":
                # Animated falling rain drops
                pen = QPen(QColor(96, 165, 250), 1.3)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                offset = (t * 14.0) % 4.0
                p.drawLine(QPointF(-4, 3 + offset), QPointF(-5, 6 + offset))
                p.drawLine(QPointF(0, 4 + offset), QPointF(-1, 7 + offset))
                p.drawLine(QPointF(4, 3 + offset), QPointF(3, 6 + offset))
            else:
                # Animated lightning bolt
                bolt = QPainterPath()
                bolt.moveTo(1, 2)
                bolt.lineTo(-2, 6)
                bolt.lineTo(0.5, 6)
                bolt.lineTo(-1, 10)
                bolt.lineTo(3, 5)
                bolt.lineTo(0.5, 5)
                bolt.closeSubpath()
                p.setPen(Qt.PenStyle.NoPen)
                bolt_alpha = 180 + int(75 * abs(math.sin(t * 8.0)))
                p.setBrush(QColor(255, 220, 20, bolt_alpha))
                p.drawPath(bolt)

        elif icon_type == "snow":
            # Cloud + drifting flakes
            cloud = QPainterPath()
            cloud.moveTo(-7, 0)
            cloud.cubicTo(-9, -3, -5, -7, -2, -5)
            cloud.cubicTo(0, -9, 6, -8, 6, -4)
            cloud.cubicTo(9, -3, 9, 1, 6, 2)
            cloud.lineTo(-6, 2)
            cloud.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(220, 235, 255, 230))
            p.drawPath(cloud)
            
            p.setBrush(QColor(255, 255, 255))
            f_offset = (t * 3.0) % 5.0
            p.drawEllipse(QPointF(-4 + math.sin(t * 2) * 1.5, 3 + f_offset), 1.1, 1.1)
            p.drawEllipse(QPointF(1 + math.cos(t * 2) * 1.5, 4 + f_offset), 1.1, 1.1)
            p.drawEllipse(QPointF(5 + math.sin(t * 3) * 1.5, 3 + f_offset), 1.1, 1.1)

        elif icon_type == "wind":
            # Flowing aerodynamic wind streams
            pen = QPen(QColor(148, 163, 184), 1.3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)

            w1 = QPainterPath()
            w1.moveTo(-8, -3 + math.sin(t * 4.0) * 1.0)
            w1.lineTo(2, -3 + math.sin(t * 4.0) * 1.0)
            w1.quadTo(6, -3, 6, -5)
            p.drawPath(w1)

            w2 = QPainterPath()
            w2.moveTo(-6, 2 + math.cos(t * 4.0) * 1.0)
            w2.lineTo(4, 2 + math.cos(t * 4.0) * 1.0)
            w2.quadTo(8, 2, 8, 4)
            p.drawPath(w2)

        else:  # "cloud"
            # Multi-layer floating cloud with gentle atmospheric bob
            bob = math.sin(t * 2.0) * 0.8
            cloud = QPainterPath()
            cloud.moveTo(-7, 2 + bob)
            cloud.cubicTo(-9, -1 + bob, -5, -6 + bob, -2, -4 + bob)
            cloud.cubicTo(0, -8 + bob, 6, -7 + bob, 7, -2 + bob)
            cloud.cubicTo(10, 0 + bob, 9, 4 + bob, 6, 4 + bob)
            cloud.lineTo(-6, 4 + bob)
            cloud.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(220, 230, 245, 240))
            p.drawPath(cloud)

        p.restore()

    def _draw_vector_clock(self, p: QPainter, cx: int, cy: int, r: int = 7, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPoint(cx, cy), r, r)
        p.drawLine(cx, cy, cx, cy - (r - 2.5))
        p.drawLine(cx, cy, cx + (r - 3.5), cy)
        p.restore()

    def _draw_vector_droplet(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(96, 165, 250)):
        """Dynamic animated water droplet with surface tension breathing, specular glint, and liquid ripple."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._anim_time

        # Floating vertical bob & organic liquid squash/stretch
        bob_y = math.sin(t * 3.5) * 1.2
        squash = 1.0 + math.sin(t * 3.5) * 0.08
        stretch = 1.0 - math.sin(t * 3.5) * 0.08

        p.translate(cx, cy + bob_y)
        p.scale(squash, stretch)

        # 1. Outer Soft Water Glow
        glow_col = QColor(color.red(), color.green(), color.blue(), 35)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(glow_col)
        p.drawEllipse(QPointF(0, 1), 6, 6)

        # 2. Main Teardrop Path
        drop = QPainterPath()
        drop.moveTo(0, -6.0)
        drop.cubicTo(4.2, -1.5, 4.2, 4.5, 0, 4.5)
        drop.cubicTo(-4.2, 4.5, -4.2, -1.5, 0, -6.0)
        drop.closeSubpath()

        # Gradient shading for 3D liquid volume
        grad = QLinearGradient(0, -6, 0, 5)
        grad.setColorAt(0.0, QColor(min(255, color.red() + 60), min(255, color.green() + 50), 255, 250))
        grad.setColorAt(0.7, color)
        grad.setColorAt(1.0, QColor(max(0, color.red() - 40), max(0, color.green() - 30), max(0, color.blue() - 30), 240))
        p.setBrush(grad)
        p.drawPath(drop)

        # 3. Dynamic Specular Light Glint (shines & pulses)
        glint_alpha = int(160 + 80 * math.sin(t * 4.0))
        p.setBrush(QColor(255, 255, 255, glint_alpha))
        p.drawEllipse(QPointF(-1.4, -1.8), 1.2, 1.8)

        # 4. Tiny Micro Drip Ripple below droplet
        p.restore()
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        ripple_prog = (t * 2.0) % 1.0
        r_w = 2.0 + ripple_prog * 5.5
        r_h = 0.8 + ripple_prog * 2.0
        r_alpha = int((1.0 - ripple_prog) * 110)
        if r_alpha > 0:
            p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), r_alpha), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QPointF(cx, cy + 6.0), r_w, r_h)
        p.restore()

    def _draw_vector_wind(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(148, 163, 184)):
        """Dynamic flowing wind streams with animated aerodynamic curls, oscillating gusts, and speed streaks."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._anim_time

        # Oscillation for gust waves
        w1_sin = math.sin(t * 5.0) * 0.9
        w2_sin = math.cos(t * 4.5) * 0.9
        curl_pulse = math.sin(t * 6.0) * 1.2

        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        # Streamline 1 (Top stream with upper aerodynamic curl)
        w1 = QPainterPath()
        w1.moveTo(cx - 7, cy - 2.5 + w1_sin)
        w1.lineTo(cx + 2, cy - 2.5 + w1_sin)
        w1.quadTo(cx + 5.5, cy - 2.5 + w1_sin, cx + 5.5, cy - 5.0 + curl_pulse * 0.6)
        p.drawPath(w1)

        # Streamline 2 (Bottom stream with lower aerodynamic curl)
        w2 = QPainterPath()
        w2.moveTo(cx - 5, cy + 2.5 + w2_sin)
        w2.lineTo(cx + 3, cy + 2.5 + w2_sin)
        w2.quadTo(cx + 7.0, cy + 2.5 + w2_sin, cx + 7.0, cy + 5.0 - curl_pulse * 0.6)
        p.drawPath(w2)

        # Streamline 3 (Middle fast breeze micro-streak)
        mid_prog = (t * 3.5) % 1.0
        streak_x = cx - 6 + mid_prog * 12.0
        streak_alpha = int(math.sin(mid_prog * math.pi) * 220)
        if streak_alpha > 0:
            streak_pen = QPen(QColor(color.red(), color.green(), color.blue(), streak_alpha), 1.2)
            streak_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(streak_pen)
            p.drawLine(QPointF(streak_x - 2.0, cy), QPointF(streak_x + 2.0, cy))

        p.restore()

    def _draw_vector_clipboard_icon(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        """Apple SF Symbol style clipboard with rounded clip clamp and interior page lines."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # Main board outline
        p.drawRoundedRect(QRectF(cx - 5, cy - 4.5, 10, 11), 1.5, 1.5)
        # Top clip clamp
        p.drawRoundedRect(QRectF(cx - 2.5, cy - 6.5, 5, 2.5), 1, 1)
        # Internal document lines
        p.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 180), 1.0))
        p.drawLine(cx - 2.5, cy - 0.5, cx + 2.5, cy - 0.5)
        p.drawLine(cx - 2.5, cy + 2.2, cx + 1.5, cy + 2.2)
        p.restore()

    def _draw_vector_shelf_icon(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        """Vector shelf / drawer icon for tab bar."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 5.5, cy - 4.5, 11, 9.5), 1.5, 1.5)
        p.drawLine(cx - 4, cy - 0.5, cx + 4, cy - 0.5)
        p.drawLine(cx - 1.5, cy + 2.2, cx + 1.5, cy + 2.2)
        p.restore()

    def _draw_vector_shelf_drop_tray(self, p: QPainter, cx: int, cy: int, scale: float = 1.0, color: QColor = QColor(255, 255, 255)):
        """Matching Screenshot 2 tray icon with downward arrow entering box."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.translate(cx, cy)
        p.scale(scale, scale)
        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        tray = QPainterPath()
        tray.moveTo(-13, -3)
        tray.lineTo(-13, 8)
        tray.lineTo(13, 8)
        tray.lineTo(13, -3)
        tray.moveTo(-13, 2)
        tray.lineTo(-5, 2)
        tray.lineTo(-2.5, 5.5)
        tray.lineTo(2.5, 5.5)
        tray.lineTo(5, 2)
        tray.lineTo(13, 2)
        p.drawPath(tray)

        p.drawLine(0, -12, 0, -1)
        p.drawLine(-4, -4.5, 0, -1)
        p.drawLine(4, -4.5, 0, -1)
        p.restore()

    def _draw_vector_trash(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        """Vector trash can icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 3.5, cy - 2, 7, 7.5), 1, 1)
        p.drawLine(cx - 5, cy - 3, cx + 5, cy - 3)
        p.drawLine(cx - 1.5, cy - 4.5, cx + 1.5, cy - 4.5)
        p.restore()

    def _draw_vector_case(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        """Vector typography case conversion icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.setPen(color)
        p.drawText(QRect(cx - 7, cy - 7, 14, 14), Qt.AlignmentFlag.AlignCenter, "Aa")
        p.restore()

    def _draw_vector_swatch(self, p: QPainter, cx: int, cy: int, color_hex: str):
        """Vector color swatch preview box."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(QColor(255, 255, 255, 120), 1.0))
        try:
            p.setBrush(QColor(color_hex))
        except Exception:
            p.setBrush(QColor(255, 255, 255))
        p.drawRoundedRect(QRectF(cx - 5, cy - 5, 10, 10), 2.5, 2.5)
        p.restore()

    def _draw_vector_bolt(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        bolt = QPainterPath()
        bolt.moveTo(cx + 1, cy - 6)
        bolt.lineTo(cx - 4, cy - 0.5)
        bolt.lineTo(cx - 0.5, cy - 0.5)
        bolt.lineTo(cx - 1.5, cy + 6)
        bolt.lineTo(cx + 3.5, cy + 0.5)
        bolt.lineTo(cx, cy + 0.5)
        bolt.closeSubpath()
        p.drawPath(bolt)
        p.restore()

    def _draw_vector_globe(self, p: QPainter, cx: int, cy: int, r: int = 6, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPoint(cx, cy), r, r)
        p.drawLine(cx - r, cy, cx + r, cy)
        p.drawEllipse(QPoint(cx, cy), max(1, r // 2), r)
        p.restore()

    def _draw_vector_search(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPoint(cx - 1.5, cy - 1.5), 4, 4)
        p.drawLine(cx + 1.5, cy + 1.5, cx + 5, cy + 5)
        p.restore()

    def _draw_vector_copy(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 5, cy - 5, 7, 8), 1, 1)
        p.setBrush(QColor(0, 0, 0, 180))
        p.drawRoundedRect(QRectF(cx - 2, cy - 2, 7, 8), 1, 1)
        p.restore()

    def _draw_vector_cpu(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(52, 199, 89)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 5, cy - 5, 10, 10), 2, 2)
        # Pins
        p.drawLine(cx - 3, cy - 7, cx - 3, cy - 5)
        p.drawLine(cx + 3, cy - 7, cx + 3, cy - 5)
        p.drawLine(cx - 3, cy + 5, cx - 3, cy + 7)
        p.drawLine(cx + 3, cy + 5, cx + 3, cy + 7)
        p.drawLine(cx - 7, cy - 3, cx - 5, cy - 3)
        p.drawLine(cx - 7, cy + 3, cx - 5, cy + 3)
        p.drawLine(cx + 5, cy - 3, cx + 7, cy - 3)
        p.drawLine(cx + 5, cy + 3, cx + 7, cy + 3)
        p.restore()

    def _draw_vector_ram(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(0, 122, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 7, cy - 4, 14, 8), 1.5, 1.5)
        p.drawLine(cx - 4, cy - 2, cx - 4, cy + 2)
        p.drawLine(cx - 1, cy - 2, cx - 1, cy + 2)
        p.drawLine(cx + 2, cy - 2, cx + 2, cy + 2)
        p.drawLine(cx + 5, cy - 2, cx + 5, cy + 2)
        p.restore()

    def _draw_vector_scissors(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPoint(cx - 3, cy + 3), 2, 2)
        p.drawEllipse(QPoint(cx + 3, cy + 3), 2, 2)
        p.drawLine(cx - 2, cy + 1, cx + 4, cy - 5)
        p.drawLine(cx + 2, cy + 1, cx - 4, cy - 5)
        p.restore()

    def _draw_vector_calc(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 5, cy - 6, 10, 12), 1.5, 1.5)
        p.fillRect(QRectF(cx - 3.5, cy - 4.5, 7, 2.5), color)
        p.setPen(color)
        p.drawPoint(cx - 2, cy + 1)
        p.drawPoint(cx + 2, cy + 1)
        p.drawPoint(cx - 2, cy + 4)
        p.drawPoint(cx + 2, cy + 4)
        p.restore()

    def _draw_vector_notes(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 5, cy - 6, 10, 12), 1.5, 1.5)
        p.drawLine(cx - 3, cy - 2, cx + 3, cy - 2)
        p.drawLine(cx - 3, cy + 1, cx + 3, cy + 1)
        p.drawLine(cx - 3, cy + 4, cx + 1, cy + 4)
        p.restore()

    def _draw_vector_wallpaper(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 6, cy - 5, 12, 10), 1.5, 1.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx + 2.5, cy - 2.0), 1.3, 1.3)
        tri = QPainterPath()
        tri.moveTo(cx - 4.5, cy + 3.5)
        tri.lineTo(cx - 1.0, cy - 0.5)
        tri.lineTo(cx + 1.5, cy + 1.5)
        tri.lineTo(cx + 4.5, cy - 1.0)
        tri.lineTo(cx + 4.5, cy + 3.5)
        tri.closeSubpath()
        p.drawPath(tri)
        p.restore()

    def _draw_vector_lock(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 4, cy - 1, 8, 7), 1.5, 1.5)
        p.drawArc(QRectF(cx - 2.5, cy - 6, 5, 6), 0, 180 * 16)
        p.restore()

    def _draw_vector_browser_app(self, p: QPainter, cx: float, cy: float, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), 8.0, 8.0)
        p.drawLine(QPointF(cx - 8.0, cy), QPointF(cx + 8.0, cy))
        p.drawEllipse(QPointF(cx, cy), 4.2, 8.0)
        p.restore()

    def _draw_vector_code_app(self, p: QPainter, cx: float, cy: float, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(cx - 3.5, cy - 4.5), QPointF(cx - 7.0, cy))
        p.drawLine(QPointF(cx - 7.0, cy), QPointF(cx - 3.5, cy + 4.5))
        p.drawLine(QPointF(cx - 1.0, cy + 5.0), QPointF(cx + 1.0, cy - 5.0))
        p.drawLine(QPointF(cx + 3.5, cy - 4.5), QPointF(cx + 7.0, cy))
        p.drawLine(QPointF(cx + 7.0, cy), QPointF(cx + 3.5, cy + 4.5))
        p.restore()

    def _draw_vector_spotify_app(self, p: QPainter, cx: float, cy: float, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawArc(QRectF(cx - 7.0, cy - 6.0, 14.0, 8.0), 35 * 16, 110 * 16)
        p.drawArc(QRectF(cx - 5.5, cy - 2.5, 11.0, 7.0), 35 * 16, 110 * 16)
        p.drawArc(QRectF(cx - 4.0, cy + 1.0, 8.0, 6.0), 35 * 16, 110 * 16)
        p.restore()

    def _draw_vector_discord_app(self, p: QPainter, cx: float, cy: float, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 8.0, cy - 5.5, 16.0, 11.0), 3.5, 3.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx - 3.5, cy), 1.6, 1.6)
        p.drawEllipse(QPointF(cx + 3.5, cy), 1.6, 1.6)
        p.restore()

    def _draw_vector_folder_app(self, p: QPainter, cx: float, cy: float, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 8.0, cy - 4.0, 16.0, 10.0), 1.5, 1.5)
        tab = QPainterPath()
        tab.moveTo(cx - 8.0, cy - 4.0)
        tab.lineTo(cx - 8.0, cy - 6.5)
        tab.lineTo(cx - 3.0, cy - 6.5)
        tab.lineTo(cx - 1.5, cy - 4.0)
        p.drawPath(tab)
        p.restore()

    def _draw_vector_terminal_app(self, p: QPainter, cx: float, cy: float, color: QColor = QColor(255, 255, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(QPen(color, 1.2))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 8.0, cy - 5.5, 16.0, 11.0), 1.8, 1.8)
        p.setPen(QPen(color, 1.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.drawLine(QPointF(cx - 5.0, cy - 2.5), QPointF(cx - 2.5, cy))
        p.drawLine(QPointF(cx - 2.5, cy), QPointF(cx - 5.0, cy + 2.5))
        p.drawLine(QPointF(cx - 0.5, cy + 2.5), QPointF(cx + 4.0, cy + 2.5))
        p.restore()

    def _draw_vector_bluetooth(self, p: QPainter, cx: int, cy: int, is_connected: bool = True, color: QColor = QColor(0, 122, 255)):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)

        bt = QPainterPath()
        # Vertical spine
        bt.moveTo(cx, cy - 7)
        bt.lineTo(cx, cy + 7)
        # Upper loop & cross
        bt.moveTo(cx - 4, cy - 3.5)
        bt.lineTo(cx + 4, cy + 3.5)
        bt.lineTo(cx, cy + 7)
        # Lower loop & cross
        bt.lineTo(cx + 4, cy - 3.5)
        bt.lineTo(cx - 4, cy + 3.5)
        p.drawPath(bt)
        p.restore()

    def _draw_vector_chatgpt(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(16, 163, 127), scale: float = 1.0):
        """Vector representation of OpenAI / ChatGPT rosette icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.translate(cx, cy)
        p.scale(scale, scale)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        for i in range(6):
            p.save()
            p.rotate(i * 60)
            p.drawArc(QRectF(-4.5, -6.5, 9, 9), 30 * 16, 180 * 16)
            p.restore()
        p.restore()

    def _draw_vector_map_pin(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(234, 67, 53)):
        """Vector Google Maps Pin icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)

        pin = QPainterPath()
        pin.moveTo(cx, cy + 6)
        pin.cubicTo(cx - 5.5, cy + 1, cx - 5.5, cy - 4, cx, cy - 4)
        pin.cubicTo(cx + 5.5, cy - 4, cx + 5.5, cy + 1, cx, cy + 6)
        pin.closeSubpath()
        p.drawPath(pin)

        # Center cutout
        p.setBrush(QColor(255, 255, 255))
        p.drawEllipse(QPoint(cx, cy - 1), 2, 2)
        p.restore()

    def _draw_vector_compass_icon(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(255, 255, 255)):
        """Vector compact compass icon for tab headers."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPoint(cx, cy), 6, 6)

        needle = QPainterPath()
        needle.moveTo(cx, cy - 4.5)
        needle.lineTo(cx + 2.5, cy + 2.5)
        needle.lineTo(cx - 2.5, cy + 2.5)
        needle.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(needle)
        p.restore()

    def _draw_vector_directions(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(66, 133, 244)):
        """Vector route turn / navigation direction arrow."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(cx - 4, cy - 4, 8, 8), 0, 90 * 16)
        p.drawLine(cx, cy - 4, cx + 4, cy - 4)
        p.drawLine(cx + 4, cy - 4, cx + 2, cy - 6)
        p.drawLine(cx + 4, cy - 4, cx + 2, cy - 2)
        p.restore()

    def _draw_vector_satellite(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(251, 188, 4)):
        """Vector orbital satellite icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 2.5, cy - 2.5, 5, 5), 1, 1)
        p.drawLine(cx - 5, cy, cx - 2.5, cy)
        p.drawLine(cx + 2.5, cy, cx + 5, cy)
        p.drawArc(QRectF(cx - 5, cy - 5, 10, 10), 45 * 16, 90 * 16)
        p.restore()

    def _draw_vector_traffic(self, p: QPainter, cx: int, cy: int, color: QColor = QColor(52, 168, 83)):
        """Vector traffic congestion lights icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(234, 67, 53))
        p.drawEllipse(QPoint(cx, cy - 4), 1.5, 1.5)
        p.setBrush(QColor(251, 188, 4))
        p.drawEllipse(QPoint(cx, cy), 1.5, 1.5)
        p.setBrush(QColor(52, 168, 83))
        p.drawEllipse(QPoint(cx, cy + 4), 1.5, 1.5)
        p.restore()

    def _draw_vector_battery(self, p: QPainter, x: int, y: int, percent: int, is_plugged: bool = False, color: QColor = QColor(255, 255, 255), is_charging: Optional[bool] = None, **kwargs):
        """Vector Apple/Bloom Battery symbol with charge fill and optional charging bolt."""
        if is_charging is not None:
            is_plugged = is_charging
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        # Battery body outline
        body_rect = QRectF(x, y, 22, 11)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(body_rect, 3.0, 3.0)

        # Terminal cap
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x + 22.8, y + 3, 2, 5), 1, 1)

        # Fill level
        fill_w = max(2.0, min(18.0, 18.0 * (percent / 100.0)))
        fill_col = QColor(52, 199, 89) if percent > 20 else QColor(255, 59, 48)
        p.setBrush(fill_col)
        p.drawRoundedRect(QRectF(x + 2, y + 2, fill_w, 7), 2.0, 2.0)

        # Lightning bolt if charging
        if is_plugged:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(255, 255, 255))
            poly = QPolygonF([
                QPointF(x + 12, y + 1),
                QPointF(x + 8.5, y + 6),
                QPointF(x + 11.5, y + 6),
                QPointF(x + 10, y + 10),
                QPointF(x + 14.5, y + 5),
                QPointF(x + 11.5, y + 5),
            ])
            p.drawPolygon(poly)

        p.restore()

    def _draw_vector_taskbar_icon(self, p: QPainter, cx: float, cy: float, color: QColor):
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        mon_w, mon_h = 16.0, 11.0
        x = cx - mon_w / 2.0
        y = cy - mon_h / 2.0 - 2.0
        p.setPen(QPen(color, 1.3))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(x, y, mon_w, mon_h), 2.5, 2.5)
        p.drawLine(QPointF(cx, y + mon_h), QPointF(cx, y + mon_h + 3.0))
        p.drawLine(QPointF(cx - 3.5, y + mon_h + 3.0), QPointF(cx + 3.5, y + mon_h + 3.0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x + 2.0, y + mon_h - 3.0, mon_w - 4.0, 1.8), 0.8, 0.8)
        p.restore()

    def _draw_vector_wifi(self, p: QPainter, cx: int, cy: int, size: int = 14, color: QColor = QColor(255, 255, 255)):
        """Vector Wi-Fi waves and dot."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        # 3 Arcs
        p.drawArc(QRectF(cx - 7, cy - 7, 14, 14), 45 * 16, 90 * 16)
        p.drawArc(QRectF(cx - 4.5, cy - 4.5, 9, 9), 45 * 16, 90 * 16)
        p.drawArc(QRectF(cx - 2, cy - 2, 4, 4), 45 * 16, 90 * 16)
        # Dot
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx, cy + 3.5), 1.2, 1.2)
        p.restore()

    def _draw_vector_sliders_icon(self, p: QPainter, cx: int, cy: int, size: int = 13, color: QColor = QColor(255, 255, 255)):
        """Vector iOS/Bloom Control Center Sliders Icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)

        # Left vertical line with upper knob
        p.drawLine(cx - 3.5, cy - 5.5, cx - 3.5, cy + 5.5)
        p.setBrush(color)
        p.drawEllipse(QPointF(cx - 3.5, cy - 2), 2.2, 2.2)

        # Right vertical line with lower knob
        p.drawLine(cx + 3.5, cy - 5.5, cx + 3.5, cy + 5.5)
        p.drawEllipse(QPointF(cx + 3.5, cy + 2), 2.2, 2.2)
        p.restore()

    def _draw_vector_calendar_icon(self, p: QPainter, cx: int, cy: int, size: int = 13, color: QColor = QColor(255, 255, 255)):
        """Vector Mini Calendar page icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(cx - 5.5, cy - 5.5, 11, 11), 2.5, 2.5)

        # Header divider
        p.drawLine(cx - 5.5, cy - 2, cx + 5.5, cy - 2)

        # Binder rings on top
        p.drawLine(cx - 3, cy - 7, cx - 3, cy - 5)
        p.drawLine(cx + 3, cy - 7, cx + 3, cy - 5)

        # Day dots
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRect(QRectF(cx - 3.5, cy + 0.5, 1.5, 1.5))
        p.drawRect(QRectF(cx - 0.7, cy + 0.5, 1.5, 1.5))
        p.drawRect(QRectF(cx + 2.0, cy + 0.5, 1.5, 1.5))
        p.drawRect(QRectF(cx - 3.5, cy + 3.0, 1.5, 1.5))
        p.drawRect(QRectF(cx - 0.7, cy + 3.0, 1.5, 1.5))
        p.drawRect(QRectF(cx + 2.0, cy + 3.0, 1.5, 1.5))
        p.restore()

    def _draw_vector_moon(self, p: QPainter, cx: int, cy: int, size: int = 13, color: QColor = QColor(255, 255, 255)):
        """Vector Crescent Moon icon for Focus / Night mode."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        r = size / 2.0
        path.moveTo(cx, cy - r)
        path.arcTo(QRectF(cx - r, cy - r, size, size), 90, -180)
        path.arcTo(QRectF(cx - r * 0.4, cy - r, size * 0.8, size), 270, 180)
        path.closeSubpath()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(path)
        p.restore()

    def _draw_vector_launchpad(self, p: QPainter, cx: int, cy: int, size: int = 12, color: QColor = QColor(255, 255, 255)):
        """Vector App Grid / Launchpad icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        offsets = [-3.5, 0, 3.5]
        for ox in offsets:
            for oy in offsets:
                p.drawRoundedRect(QRectF(cx + ox - 1, cy + oy - 1, 2, 2), 0.5, 0.5)
        p.restore()

    def _draw_vector_bell(self, p: QPainter, cx: int, cy: int, size: int = 13, color: QColor = QColor(255, 255, 255)):
        """Vector Notification Bell icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.2)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        bell = QPainterPath()
        bell.moveTo(cx - 4.5, cy + 3)
        bell.lineTo(cx + 4.5, cy + 3)
        bell.quadTo(cx + 3.5, cy - 2, cx + 2, cy - 4.5)
        bell.arcTo(QRectF(cx - 2, cy - 6, 4, 3), 0, 180)
        bell.quadTo(cx - 3.5, cy - 2, cx - 4.5, cy + 3)
        bell.closeSubpath()
        p.drawPath(bell)
        p.drawEllipse(QPointF(cx, cy + 4.5), 1.2, 1.2)
        p.restore()

    def _draw_vector_gear(self, p: QPainter, cx: int, cy: int, size: int = 13, color: QColor = QColor(255, 255, 255)):
        """Vector Settings Gear icon."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(cx, cy), 3, 3)
        for ang in range(0, 360, 60):
            p.save()
            p.translate(cx, cy)
            p.rotate(ang)
            p.drawLine(0, -4.5, 0, -6)
            p.restore()
        p.restore()

    def _draw_vector_refresh(self, p: QPainter, cx: int, cy: int, size: int = 13, color: QColor = QColor(255, 255, 255)):
        """Vector circular refresh / restart arrow."""
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pen = QPen(color, 1.3)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(cx - 5, cy - 5, 10, 10), 45 * 16, 270 * 16)
        # Arrowhead
        p.drawLine(cx + 2, cy - 5, cx + 5, cy - 5)
        p.drawLine(cx + 5, cy - 5, cx + 5, cy - 2)
        p.restore()

    def _draw_vector_heart(self, p: QPainter, cx: float, cy: float, size: float, color: QColor, alpha: float):
        p.save()
        path = QPainterPath()
        s = size / 10.0
        path.moveTo(cx, cy + 3.0 * s)
        path.cubicTo(cx - 5.5 * s, cy - 2.0 * s, cx - 5.5 * s, cy - 5.8 * s, cx, cy - 3.2 * s)
        path.cubicTo(cx + 5.5 * s, cy - 5.8 * s, cx + 5.5 * s, cy - 2.0 * s, cx, cy + 3.0 * s)
        p.setPen(Qt.PenStyle.NoPen)
        # Soft aura
        glow = QRadialGradient(cx, cy, size * 1.2)
        glow.setColorAt(0.0, QColor(color.red(), color.green(), color.blue(), int(75 * alpha)))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), size * 1.2, size * 1.2)
        p.setBrush(QColor(color.red(), color.green(), color.blue(), int(235 * alpha)))
        p.drawPath(path)
        p.restore()

    def _draw_vector_tear(self, p: QPainter, cx: float, cy: float, size: float, color: QColor, alpha: float):
        p.save()
        path = QPainterPath()
        s = size / 8.0
        path.moveTo(cx, cy - 4.0 * s)
        path.cubicTo(cx - 3.2 * s, cy, cx - 3.2 * s, cy + 3.2 * s, cx, cy + 3.8 * s)
        path.cubicTo(cx + 3.2 * s, cy + 3.2 * s, cx + 3.2 * s, cy, cx, cy - 4.0 * s)
        p.setPen(Qt.PenStyle.NoPen)
        glow = QRadialGradient(cx, cy, size * 1.2)
        glow.setColorAt(0.0, QColor(color.red(), color.green(), color.blue(), int(70 * alpha)))
        glow.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(glow)
        p.drawEllipse(QPointF(cx, cy), size * 1.2, size * 1.2)
        p.setBrush(QColor(color.red(), color.green(), color.blue(), int(220 * alpha)))
        p.drawPath(path)
        p.restore()

    def _draw_vector_sparkle(self, p: QPainter, cx: float, cy: float, size: float, color: QColor, alpha: float):
        p.save()
        path = QPainterPath()
        s = size / 2.0
        path.moveTo(cx, cy - s)
        path.quadTo(cx, cy, cx + s, cy)
        path.quadTo(cx, cy, cx, cy + s)
        path.quadTo(cx, cy, cx - s, cy)
        path.quadTo(cx, cy, cx, cy - s)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color.red(), color.green(), color.blue(), int(235 * alpha)))
        p.drawPath(path)
        p.restore()

    def _draw_vector_anger_mark(self, p: QPainter, cx: float, cy: float, size: float, alpha: float):
        p.save()
        pen = QPen(QColor(239, 68, 68, int(235 * alpha)), 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        s = size / 2.0
        p.drawLine(QPointF(cx - s, cy - s * 0.45), QPointF(cx + s, cy - s * 0.45))
        p.drawLine(QPointF(cx - s, cy + s * 0.45), QPointF(cx + s, cy + s * 0.45))
        p.drawLine(QPointF(cx - s * 0.45, cy - s), QPointF(cx - s * 0.45, cy + s))
        p.drawLine(QPointF(cx + s * 0.45, cy - s), QPointF(cx + s * 0.45, cy + s))
        p.restore()

        p.restore()
