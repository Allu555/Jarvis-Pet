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
