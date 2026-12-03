"""
Receiver side of the JARVIS → pet bridge (see jarvis/pet_bridge.py).

Listens for JSON datagrams on 127.0.0.1 and re-emits them as a Qt signal on
the GUI thread, so the pet can animate and speak JARVIS's replies.
"""

from __future__ import annotations

import json
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QHostAddress, QUdpSocket

PET_BRIDGE_PORT = int(os.getenv("PET_BRIDGE_PORT", "47651"))


class JarvisLink(QObject):
    event_received = Signal(str, str)   # (event, text)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sock = QUdpSocket(self)
        self.ok = self._sock.bind(QHostAddress(QHostAddress.SpecialAddress.LocalHost), PET_BRIDGE_PORT)
        if self.ok:
            self._sock.readyRead.connect(self._read)
        else:
            print(f"[pet_link] Could not bind UDP {PET_BRIDGE_PORT}: {self._sock.errorString()}")

    def _read(self):
        while self._sock.hasPendingDatagrams():
            dgram = self._sock.receiveDatagram()
            try:
                msg = json.loads(bytes(dgram.data()).decode("utf-8"))
                event = str(msg.get("event", ""))
                text = str(msg.get("text", ""))
            except (ValueError, AttributeError):
                continue
            if event:
                self.event_received.emit(event, text)

    def close(self):
        self._sock.close()
