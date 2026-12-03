"""
safety.py – Confirmation, blocklist, and kill-switch logic for JARVIS.
"""

import re
import sys
import threading
import logging
from pathlib import Path

import keyboard  # type: ignore

from config import DANGEROUS_PATTERNS, SENSITIVE_EXTENSIONS, KILL_HOTKEY, ACTION_LOG

# ─── Logger ───────────────────────────────────────────────────────────────────
logger = logging.getLogger("jarvis.safety")

# ─── Global kill flag ─────────────────────────────────────────────────────────
_kill_event = threading.Event()

def is_killed() -> bool:
    return _kill_event.is_set()

def reset_kill():
    _kill_event.clear()

def trigger_kill():
    """Called when Ctrl+Alt+Q is pressed."""
    _kill_event.set()
    logger.warning("🛑 EMERGENCY KILL TRIGGERED – halting all actions.")


def register_kill_hotkey():
    """Register the global emergency kill hotkey. Call once at startup."""
    try:
        keyboard.add_hotkey(KILL_HOTKEY, trigger_kill, suppress=False)
        logger.info(f"Kill hotkey registered: {KILL_HOTKEY}")
    except Exception as e:
        logger.error(f"Could not register kill hotkey: {e}")


# ─── Action logger ────────────────────────────────────────────────────────────
def log_action(action: str, detail: str = ""):
    """Append an action record to the log file."""
    from datetime import datetime
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {action}"
    if detail:
        line += f" | {detail}"
    with open(ACTION_LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")
    logger.info(f"ACTION: {action} | {detail}")


# ─── Blocklist check ──────────────────────────────────────────────────────────
def is_command_dangerous(cmd: str) -> bool:
    """Return True if the shell command matches a known dangerous pattern."""
    lower = cmd.lower()
    for pattern in DANGEROUS_PATTERNS:
        if pattern in lower:
            return True
    return False


def is_file_deletion_sensitive(path: str) -> bool:
    """Return True if the file has an extension that warrants confirmation."""
    ext = Path(path).suffix.lower()
    return ext in SENSITIVE_EXTENSIONS


# ─── Confirmation: voice or the island's Approve / Deny card ─────────────────
_YES = re.compile(r"\b(yes|yeah|yep|yup|sure|ok|okay|do it|go ahead|confirm|approve)\b")
_NO = re.compile(r"\b(no|nope|nah|don't|do not|cancel|stop|deny|abort)\b")


def parse_yes_no(answer: str):
    """True / False for a clear answer, None if unclear."""
    a = (answer or "").lower().strip()
    if not a:
        return None
    if _NO.search(a):
        return False
    if _YES.search(a):
        return True
    return None


def ask_confirmation(question: str, speak_fn, listen_fn, timeout: float = 25.0) -> bool:
    """
    Ask before a risky action. The question is spoken *and* shown on the
    Origin Island as an Approve / Deny card; whichever answer comes first
    wins. No clear answer within ``timeout`` seconds means no.

    speak_fn(text)  → speaks text aloud
    listen_fn()     → returns transcribed string (short timeout)
    """
    import time as _time
    deadline = _time.monotonic() + timeout
    decided = {"v": None}
    done = threading.Event()

    req = None
    try:
        try:
            from pet_bridge import ConfirmRequest
        except ImportError:
            from jarvis.pet_bridge import ConfirmRequest
        req = ConfirmRequest(question)
    except Exception:
        req = None

    def _watch_island():
        while not done.is_set() and _time.monotonic() < deadline:
            v = req.poll()
            if v is not None and not done.is_set():
                decided["v"] = v
                done.set()

    if req is not None:
        threading.Thread(target=_watch_island, daemon=True).start()
        speak_fn(question + " Say yes or no, or tap Approve or Deny on the island.")
    else:
        speak_fn(question + " Say yes or no.")

    if not done.is_set():
        try:
            v = parse_yes_no(listen_fn())
        except Exception:
            v = None
        if v is not None and not done.is_set():
            decided["v"] = v
            done.set()

    if req is not None:
        done.wait(max(0.0, deadline - _time.monotonic()))
    done.set()
    if req is not None:
        req.close(decided["v"])

    if decided["v"] is True:
        log_action("CONFIRMATION_GRANTED", question)
        return True
    if decided["v"] is False:
        log_action("CONFIRMATION_DENIED", question)
        speak_fn("Alright, I've cancelled that.")
        return False
    speak_fn("I didn't get an answer. Cancelling to be safe.")
    log_action("CONFIRMATION_TIMEOUT", question)
    return False


# ─── Password guard ───────────────────────────────────────────────────────────
PASSWORD_KEYWORDS = re.compile(
    r"\b(password|passwd|secret|api[_\s]?key|token|credential)\b",
    re.IGNORECASE,
)

def contains_password_hint(text: str) -> bool:
    return bool(PASSWORD_KEYWORDS.search(text))
