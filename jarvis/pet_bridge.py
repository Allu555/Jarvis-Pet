"""
Tiny fire-and-forget bridge that lets the desktop pet act as JARVIS's body.

JARVIS sends one small JSON datagram per state change to the pet process on
localhost. If no pet is running the packet is simply dropped — this module
never raises and never blocks.

Events: "listening", "thinking", "working" (text = tool name),
        "speaking" (text = reply), "idle".
"""

from __future__ import annotations

import json
import os
import socket

PET_BRIDGE_PORT = int(os.getenv("PET_BRIDGE_PORT", "47651"))

_sock: socket.socket | None = None


def notify(event: str, text: str = "") -> None:
    global _sock
    try:
        if _sock is None:
            _sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        payload = json.dumps({"event": event, "text": text[:400]}).encode("utf-8")
        _sock.sendto(payload, ("127.0.0.1", PET_BRIDGE_PORT))
    except OSError:
        pass


def notify_status(status: str) -> None:
    """Map a JARVIS overlay status string onto a pet event."""
    s = status.lower()
    if s.startswith("listening"):
        notify("listening")
    elif s.startswith(("thinking", "transcribing")):
        notify("thinking")
    elif s.startswith("executing"):
        notify("working", status.split(":", 1)[-1].strip())
    elif s.startswith(("idle", "paused")):
        notify("idle")
    # "Speaking…" is sent by the speak hook together with the reply text


# ─── Approve / Deny on the Origin Island ──────────────────────────────────────

class ConfirmRequest:
    """Ask the pet's island to show an Approve / Deny card.

    The reply comes back as a datagram on a private ephemeral port (named in
    the request), so nothing else can answer and no fixed port is needed.
    If no pet is running the request just never gets an answer.
    """

    def __init__(self, question: str):
        import uuid
        self.id = uuid.uuid4().hex[:8]
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.settimeout(0.25)
        port = self._sock.getsockname()[1]
        notify("confirm", json.dumps({"id": self.id, "q": question[:300], "port": port}))

    def poll(self):
        """True / False once the user taps a button, else None."""
        try:
            data, _ = self._sock.recvfrom(2048)
            msg = json.loads(data.decode("utf-8"))
        except (OSError, ValueError):
            return None
        if msg.get("id") == self.id and isinstance(msg.get("approved"), bool):
            return msg["approved"]
        return None

    def close(self, outcome=None):
        """Dismiss the card (also when the answer came by voice)."""
        notify("confirm_done", json.dumps({"id": self.id, "approved": outcome}))
        try:
            self._sock.close()
        except OSError:
            pass


def notify_reminder(message: str) -> None:
    notify("reminder", message)
