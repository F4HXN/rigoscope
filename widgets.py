"""Afficheur de fréquence, bouton de VFO, bargraph."""
import math
import time

from PyQt5 import QtCore, QtGui, QtWidgets


class FrequencyDisplay(QtWidgets.QLabel):
    """Affichage de la fréquence, réglable à la molette."""
    tuned = QtCore.pyqtSignal(int)

    def __init__(self):
        super().__init__("--.---.---")
        self.setStyleSheet("font: bold 30pt monospace; color: #4fc3f7;")
        self.setToolTip("Molette : changer la fréquence")
        self.setCursor(QtCore.Qt.SizeVerCursor)
        self._angle = 0

    def wheelEvent(self, event):
        self._angle += event.angleDelta().y()
        steps = int(self._angle / 120)
        if steps:
            self._angle -= steps * 120
            self.tuned.emit(steps)
        event.accept()


class TuningKnob(QtWidgets.QWidget):
    """Bouton de VFO : on le tourne à la souris (glisser) ou à la molette."""
    tuned = QtCore.pyqtSignal(int)
    DETENTS = 40                    # crans par tour

    def __init__(self):
        super().__init__()
        self.setFixedSize(150, 150)
        self.setCursor(QtCore.Qt.OpenHandCursor)
        self.setToolTip("Glisser en tournant ou molette : changer la fréquence")
        self.angle = 0.0
        self._accum = 0.0
        self._last = None
        self._wheel = 0

    def _angle_at(self, pos):
        c = self.rect().center()
        return math.degrees(math.atan2(pos.y() - c.y(), pos.x() - c.x()))

    def _rotate(self, degrees):
        self.angle = (self.angle + degrees) % 360
        self._accum += degrees
        per_detent = 360 / self.DETENTS
        steps = int(self._accum / per_detent)
        if steps:
            self._accum -= steps * per_detent
            self.tuned.emit(steps)
        self.update()

    def mousePressEvent(self, event):
        self._last = self._angle_at(event.pos())
        self.setCursor(QtCore.Qt.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._last is None:
            return
        a = self._angle_at(event.pos())
        delta = (a - self._last + 180) % 360 - 180
        self._last = a
        self._rotate(delta)

    def mouseReleaseEvent(self, event):
        self._last = None
        self.setCursor(QtCore.Qt.OpenHandCursor)

    def wheelEvent(self, event):
        self._wheel += event.angleDelta().y()
        steps = int(self._wheel / 120)
        if steps:
            self._wheel -= steps * 120
            self._rotate(steps * 360 / self.DETENTS)
        event.accept()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        c = QtCore.QPointF(self.rect().center())
        r = min(self.width(), self.height()) / 2 - 2
        # graduations
        p.setPen(QtGui.QPen(QtGui.QColor("#455a64"), 2))
        for i in range(self.DETENTS):
            a = math.radians(i * 360 / self.DETENTS)
            p.drawLine(c + QtCore.QPointF(math.cos(a), math.sin(a)) * (r - 1),
                       c + QtCore.QPointF(math.cos(a), math.sin(a)) * (r - 8))
        # corps du bouton
        body = r - 12
        grad = QtGui.QRadialGradient(c - QtCore.QPointF(body / 3, body / 3), body * 1.6)
        grad.setColorAt(0, QtGui.QColor("#5f6b75"))
        grad.setColorAt(1, QtGui.QColor("#15191d"))
        p.setPen(QtGui.QPen(QtGui.QColor("#0b0f13"), 2))
        p.setBrush(grad)
        p.drawEllipse(c, body, body)
        # trou pour le doigt
        a = math.radians(self.angle - 90)
        dimple = c + QtCore.QPointF(math.cos(a), math.sin(a)) * body * 0.62
        p.setPen(QtGui.QPen(QtGui.QColor("#0b0f13"), 1))
        p.setBrush(QtGui.QColor("#22292f"))
        p.drawEllipse(dimple, body * 0.17, body * 0.17)
        # repère
        p.setPen(QtGui.QPen(QtGui.QColor("#4fc3f7"), 3,
                            cap=QtCore.Qt.RoundCap))
        p.drawLine(c + QtCore.QPointF(math.cos(a), math.sin(a)) * body * 0.86,
                   c + QtCore.QPointF(math.cos(a), math.sin(a)) * body * 0.97)


class BarGraph(QtWidgets.QWidget):
    """Bargraph à segments avec mémoire de crête.

    Les segments ont la même taille dans tous les bargraphs : leur nombre
    dépend de la largeur."""
    SEGMENT_PX = 14

    def __init__(self, minimum, maximum, ticks, red_from):
        super().__init__()
        self.minimum = minimum
        self.maximum = maximum
        self.ticks = ticks
        self.red_from = red_from
        self.value = minimum
        self.peak = minimum
        self.peak_time = 0.0
        self.setMinimumHeight(44)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,
                           QtWidgets.QSizePolicy.Fixed)

    def setValue(self, value):
        value = min(max(value, self.minimum), self.maximum)
        self.value = value
        now = time.monotonic()
        if value >= self.peak:
            self.peak = value
            self.peak_time = now
        elif now - self.peak_time > 1.0:
            step = (self.maximum - self.minimum) * 0.015
            self.peak = max(value, self.peak - step)
        self.update()

    def _fraction(self, value):
        return (value - self.minimum) / (self.maximum - self.minimum)

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        w, h = self.width(), self.height()
        margin = 6
        bar_h = h - 18
        inner_w = w - 2 * margin
        p.fillRect(self.rect(), QtGui.QColor("#0b0f13"))
        segments = max(4, round(inner_w / self.SEGMENT_PX))
        seg_w = inner_w / segments
        lit_fraction = self._fraction(self.value)
        green, red = QtGui.QColor("#3ddc84"), QtGui.QColor("#ff5252")
        for i in range(segments):
            centre = (i + 0.5) / segments
            seg_value = self.minimum + centre * (self.maximum - self.minimum)
            color = red if seg_value >= self.red_from else green
            if centre > lit_fraction:
                color = color.darker(500)
            p.fillRect(QtCore.QRectF(margin + i * seg_w + 1, 4, seg_w - 2,
                                     bar_h - 4), color)
        if self.peak > self.minimum:
            x = margin + self._fraction(self.peak) * inner_w
            p.fillRect(QtCore.QRectF(x - 1.5, 2, 3, bar_h), QtGui.QColor("#ffd54a"))
        font = p.font()
        font.setPointSizeF(8)
        p.setFont(font)
        p.setPen(QtGui.QColor("#b0bec5"))
        for value, label in self.ticks:
            x = margin + self._fraction(value) * inner_w
            x = min(max(x, 24), w - 24)
            p.drawText(QtCore.QRectF(x - 24, bar_h + 1, 48, 16),
                       QtCore.Qt.AlignCenter, label)


