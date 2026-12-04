"""
Ad Blocker for PixelPet: a switch that blocks ad and tracker hosts for the whole
PC by pointing them at 0.0.0.0 in the Windows hosts file.

How it works
------------
* The blocklist lives in a marked block inside the hosts file. Everything outside
  the markers is left byte for byte as it was.
* The hosts file is the source of truth: the switch is "on" when the block is
  there. Nothing is stored in settings, so it can never disagree with reality.
* Editing the hosts file needs admin rights, so turning it on or off shows one
  Windows UAC prompt. The elevated step is a fixed PowerShell command. It reads
  the new hosts content once, checks its SHA-256 against a hash baked into the
  command line, and writes those same bytes. A file swapped in after the prompt
  is refused.
* The first change makes a backup next to the hosts file (``hosts.pixelpet.bak``).

Limits (shown in the menu, too)
-------------------------------
* The hosts file matches exact host names only, so this stops the well known ad
  and tracker servers, not every ad. YouTube video ads and ads served from the
  site's own domain are not touched.
* Browsers keep their own DNS cache, so restart the browser after switching.

The pure functions take a ``path`` so tests never touch the real hosts file.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import os
import re
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

START_MARK = "# >>> PixelPet Ad Blocker >>>"
END_MARK = "# <<< PixelPet Ad Blocker <<<"
BLOCK_IP = "0.0.0.0"
BACKUP_NAME = "hosts.pixelpet.bak"
ERROR_CANCELLED = 1223          # the user said No to the UAC prompt

HOSTNAME_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")

# Exact serving host names. The hosts file has no wildcards, so an apex domain
# does not cover its subdomains: list the real hosts. Left out on purpose:
# Microsoft and Windows hosts (Defender treats hosts-file edits there as
# tampering), link shorteners, CDNs, and every host PixelPet itself calls.
BLOCKLIST: Tuple[str, ...] = (
    # Google ads
    "pagead2.googlesyndication.com", "tpc.googlesyndication.com",
    "googleads.g.doubleclick.net", "stats.g.doubleclick.net", "ad.doubleclick.net",
    "static.doubleclick.net", "m.doubleclick.net", "securepubads.g.doubleclick.net",
    "adservice.google.com", "adservice.google.co.in", "partner.googleadservices.com",
    "www.googleadservices.com", "www.googletagservices.com", "pagead2.googleadservices.com",
    "fundingchoicesmessages.google.com",
    # Amazon / Facebook / Twitter ad servers
    "aax.amazon-adsystem.com", "c.amazon-adsystem.com", "s.amazon-adsystem.com",
    "z-na.amazon-adsystem.com", "fls-na.amazon.com",
    "an.facebook.com", "pixel.facebook.com",
    "ads-twitter.com", "static.ads-twitter.com", 
    # Ad exchanges and networks
    "ads.pubmatic.com", "image2.pubmatic.com", "simage2.pubmatic.com", "hbopenbid.pubmatic.com",
    "ib.adnxs.com", "secure.adnxs.com", "nym1-ib.adnxs.com", "acdn.adnxs.com",
    "prebid.adnxs.com", "cdn.adnxs.com",
    "ads.rubiconproject.com", "pixel.rubiconproject.com", "fastlane.rubiconproject.com",
    "optimized-by.rubiconproject.com", "eus.rubiconproject.com",
    "prebid-server.rubiconproject.com",
    "ap.lijit.com", "gslbeacon.lijit.com", "d.turn.com", "ads.yahoo.com", "adserver.yahoo.com",
    "gemini.yahoo.com", "analytics.yahoo.com", "udcm.yahoo.com", "beap.gemini.yahoo.com",
    "bidder.criteo.com", "gum.criteo.com", "static.criteo.net", "widget.criteo.com",
    "dis.criteo.com", "sslwidget.criteo.com", "cas.criteo.com", "rtax.criteo.com",
    "cdn.taboola.com", "trc.taboola.com", "api.taboola.com", "nr.taboola.com",
    "cdn.outbrain.com", "widgets.outbrain.com", "log.outbrain.com", "odb.outbrain.com",
    "tag.mediavine.com", "scripts.mediavine.com", "ads.mediavine.com",
    "ads.adthrive.com", "ads.ezoic.net", "g.ezoic.net", "go.ezodn.com",
    "cdn.id5-sync.com", "ssum-sec.casalemedia.com", "dsum-sec.casalemedia.com",
    "as-sec.casalemedia.com", "cdn.districtm.io", "hb.adscale.de",
    "ads.adaptv.advertising.com", "pixel.advertising.com", "ads.advertising.com",
    "ads.mopub.com", "ads.inmobi.com", "sdk.inmobi.com",
    "ads.unity3d.com", "unityads.unity3d.com", "adserver.unityads.unity3d.com",
    "ads.vungle.com", "api.vungle.com", "config.vungle.com",
    "ads.applovin.com", "d.applovin.com", "rt.applovin.com", "a.applovin.com",
    "ssc.adcolony.com", "ads30.adcolony.com", "androidads23.adcolony.com",
    "wd.adcolony.com", "adc3-launch.adcolony.com",
    "init.supersonicads.com", "outcome-ssp.supersonicads.com", "live.chartboost.com",
    "ads.tapjoy.com", "connect.tapjoy.com", "ws.tapjoyads.com",
    "adx.adform.net", "track.adform.net", "a1.adform.net", "server.adform.net",
    "ads.smartadserver.com", "www8.smartadserver.com", "match.sharethrough.com",
    "btlr.sharethrough.com", "ads.sharethrough.com", "ap.sharethrough.com",
    "ads.openx.net", "us-u.openx.net", "rtb.openx.net", "u.openx.net",
    "ad.360yield.com", "pixel.quantserve.com", "edge.quantserve.com", "rules.quantcount.com",
    "secure.quantserve.com", "ads.contextweb.com", "tag.contextweb.com",
    "pixel.adsafeprotected.com", "static.adsafeprotected.com",
    "fw.adsafeprotected.com", "dt.adsafeprotected.com", "cdn.doubleverify.com",
    "tps.doubleverify.com", "rtb0.doubleverify.com", "pixel.moatads.com",
    "z.moatads.com", "px.moatads.com", "geo.moatads.com",
    "ads.servenobid.com", "ads.undertone.com", "ads.yieldmo.com", "ads.kargo.com",
    "ads.stickyadstv.com", "ads.freewheel.tv", "ads.rfihub.com",
    "popads.net", "www.popads.net", "c.popads.net", "serve.popads.net",
    "syndication.exoclick.com", "main.exoclick.com", "ads.exoclick.com", "a.exoclick.com",
    "pl.popcash.net", "ads.propellerads.com", "go.pushnami.com",
    "cdn.adsterra.com", "ads.adsterra.com", "www.highperformanceformat.com",
    "pagead.l.doubleclick.net", "ad.atdmt.com", 
    
    # Trackers and analytics beacons
    "ssl.google-analytics.com", "www.google-analytics.com", 
    "stats.wp.com", "pixel.wp.com", "sb.scorecardresearch.com", "b.scorecardresearch.com",
    "beacon.krxd.net", "cdn.krxd.net", "consumer.krxd.net",
    "snap.licdn.com",
    "analytics.tiktok.com", 
    "ct.pinterest.com", "trk.pinterest.com",
    
    "cdn.mxpnl.com", "api.mixpanel.com", "decide.mixpanel.com",
    "api.amplitude.com",
    "script.hotjar.com", "static.hotjar.com", "vars.hotjar.com", "in.hotjar.com",
    "mc.yandex.ru", "mc.yandex.com", "an.yandex.ru", "ads.yandex.ru",
    "bam.nr-data.net", "js-agent.newrelic.com", "log.pinterest.com",
    "tracking.klaviyo.com", "static.klaviyo.com", "cdn.heapanalytics.com",
    "heapanalytics.com", "api.fullstory.com", "rs.fullstory.com", "edge.fullstory.com",
    "cdn.mouseflow.com", "o2.mouseflow.com", "cdn.luckyorange.com", "w1.luckyorange.com",
    "script.crazyegg.com", 
    "t.adcolony.com", "events.adcolony.com", "tracking.adjust.com", "app.appsflyer.com",
    "t.appsflyer.com", "launches.appsflyer.com", "sdk.appsflyer.com", "events.appsflyer.com",
    "api.branch.io", "cdn.branch.io", "api2.branch.io",
    "ping.chartbeat.net", "static.chartbeat.com", "static.chartbeat.net",
    "cdn.optimizely.com", "logx.optimizely.com", "pixel.mathtag.com", "sync.mathtag.com",
    "cm.g.doubleclick.net", "cdn.mgid.com", "servicer.mgid.com",
    "jsc.mgid.com", "s-img.mgid.com", "c.mgid.com", "ads.mgid.com",
    "cdn.revcontent.com", "trends.revcontent.com", "api.revcontent.com", "img.revcontent.com",
    "adserver.adtech.de", "ads.adtech.de", "pubads.g.doubleclick.net",
)


# ── updating the list from the internet ───────────────────────────────────────

LIST_URL = "https://pgl.yoyo.org/adservers/serverlist.php?hostformat=hosts&showintro=0&mimetype=plaintext"
MAX_DOWNLOAD_BYTES = 2_000_000
MAX_DOWNLOADED_HOSTS = 6000                # keeps the hosts file (and Windows' DNS cache) light
MIN_DOWNLOADED_HOSTS = 200                 # fewer than this means it was not really a block list

# A downloaded list is untrusted: it must never be able to block these. Exact names
# are hosts PixelPet itself calls; suffixes cover whole sites that should always work.
PROTECTED_EXACT = frozenset({
    "localhost", "www.google.com", "news.google.com", "maps.google.com", "mail.google.com",
    "meet.google.com", "accounts.google.com", "www.googleapis.com", "fonts.googleapis.com",
    "fonts.gstatic.com", "www.gstatic.com", "t.co", "bit.ly", "is.gd",
})
PROTECTED_SUFFIXES = (
    "youtube.com", "youtube-nocookie.com", "youtu.be", "ytimg.com", "googlevideo.com",
    "spotify.com", "scdn.co", "github.com", "githubusercontent.com", "lrclib.net",
    "open-meteo.com", "wttr.in", "nvidia.com", "aladhan.com", "coingecko.com", "cricapi.com",
    "football-data.org", "arcgisonline.com", "openstreetmap.org", "wikipedia.org", "w3.org",
    "whatsapp.com", "zoom.us", "netflix.com", "amazon.in", "flipkart.com", "instagram.com",
    "linkedin.com", "canva.com", "hotstar.com", "primevideo.com", "chatgpt.com", "openai.com",
    "anthropic.com", "claude.ai", "reddit.com", "x.com",
    "microsoft.com", "windows.com", "windowsupdate.com", "live.com", "msn.com", "bing.com",
    "office.com", "office365.com", "outlook.com", "msedge.net", "azure.com", "azureedge.net",
    "xboxlive.com", "skype.com", "msftconnecttest.com", "msftncsi.com",
)
_DOTTED_SUFFIXES = tuple("." + s for s in PROTECTED_SUFFIXES)
_MICROSOFT_RE = re.compile(r"(microsoft|windows|msn\.|xbox|office|msedge|azure)")


def is_safe_to_block(host: str) -> bool:
    h = host.lower()
    if h in PROTECTED_EXACT or _MICROSOFT_RE.search(h):
        return False
    return not (h in PROTECTED_SUFFIXES or h.endswith(_DOTTED_SUFFIXES))


def parse_hosts_list(text: str) -> List[str]:
    """Hosts from a hosts-format list: ``0.0.0.0 name`` or ``127.0.0.1 name`` lines.
    Anything else (comments, other IPs, junk, protected sites) is dropped."""
    out: List[str] = []
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip()
        parts = line.split()
        if len(parts) != 2 or parts[0] not in ("0.0.0.0", "127.0.0.1"):
            continue
        h = parts[1].lower()
        if HOSTNAME_RE.match(h) and is_safe_to_block(h):
            out.append(h)
    return clean_blocklist(out)


def cache_path() -> Path:
    base = os.environ.get("APPDATA") or str(Path.home())
    return Path(base) / "PixelPet" / "adblock_list.txt"


def load_downloaded(path: Optional[Path] = None) -> List[str]:
    try:
        return parse_hosts_list(Path(path or cache_path()).read_text(encoding="utf-8", errors="ignore"))
    except OSError:
        return []


def effective_blocklist(path: Optional[Path] = None) -> List[str]:
    """The built-in names plus the downloaded list, de-duplicated and capped."""
    built_in = clean_blocklist(h for h in BLOCKLIST if is_safe_to_block(h))
    extra = load_downloaded(path)[:MAX_DOWNLOADED_HOSTS]
    return clean_blocklist(list(built_in) + extra)


def list_updated_at(path: Optional[Path] = None) -> Optional[float]:
    try:
        return Path(path or cache_path()).stat().st_mtime
    except OSError:
        return None


def download_list(url: str = LIST_URL, path: Optional[Path] = None, timeout: float = 20.0) -> Tuple[int, str]:
    """Fetch the public list, check it, and save it. Returns (host count, message).
    Raises ValueError with a plain message when it can't be used; the saved list
    is only replaced by a good one."""
    if not url.lower().startswith("https://"):
        raise ValueError("The block list address must be https.")
    req = urllib.request.Request(url, headers={"User-Agent": "PixelPet-AdBlocker"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(MAX_DOWNLOAD_BYTES + 1)
    except Exception as e:
        raise ValueError(f"Could not download the block list ({e.__class__.__name__}). Check your internet connection.") from None
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise ValueError("The downloaded list was far bigger than expected, so it was ignored.")
    text = data.decode("utf-8", errors="ignore")
    hosts = parse_hosts_list(text)
    if len(hosts) < MIN_DOWNLOADED_HOSTS:
        raise ValueError("The download did not look like a block list, so it was ignored.")
    hosts = hosts[:MAX_DOWNLOADED_HOSTS]
    target = Path(path or cache_path())
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    tmp.write_text(chr(10).join(f"{BLOCK_IP} {h}" for h in hosts) + chr(10), encoding="utf-8")
    os.replace(tmp, target)
    return len(hosts), f"Block list updated: {len(effective_blocklist(target))} hosts."


# ── pure hosts-file helpers (path in, text out; no admin needed to test) ──────

def clean_blocklist(hosts: Iterable[str] = BLOCKLIST) -> List[str]:
    """Lowercased, valid, de-duplicated names in their original order."""
    seen, out = set(), []
    for raw in hosts:
        h = str(raw).strip().lower()
        if h in seen or not HOSTNAME_RE.match(h):
            continue
        seen.add(h)
        out.append(h)
    return out


def build_block(hosts: Optional[Iterable[str]] = None) -> str:
    names = effective_blocklist() if hosts is None else clean_blocklist(hosts)
    lines = [START_MARK, f"# {len(names)} ad and tracker hosts. Turned off from the PixelPet tray menu."]
    lines += [f"{BLOCK_IP} {h}" for h in names]
    lines.append(END_MARK)
    return "\r\n".join(lines) + "\r\n"


class HostsError(Exception):
    """The hosts file is in a shape we refuse to guess about."""


def _locate(text: str) -> Optional[Tuple[int, int]]:
    """Span of the marked block (including its end marker line), or None."""
    starts = [m.start() for m in re.finditer(re.escape(START_MARK), text)]
    ends = [m.end() for m in re.finditer(re.escape(END_MARK), text)]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or ends[0] < starts[0]:
        raise HostsError("The hosts file has a damaged PixelPet block (markers missing, doubled or out of order). "
                         "Remove it by hand and try again.")
    end = ends[0]
    if text[end:end + 2] == "\r\n":
        end += 2
    elif text[end:end + 1] == "\n":
        end += 1
    return starts[0], end


def _decode(data: bytes) -> str:
    return data.decode("utf-8-sig", errors="surrogateescape")


def _encode(text: str) -> bytes:
    return text.encode("utf-8", errors="surrogateescape")      # never adds a BOM


def is_enabled(path: Optional[Path] = None) -> bool:
    """True when the block is in the hosts file. False if it can't be read."""
    try:
        text = _decode(Path(path or hosts_path()).read_bytes())
        return _locate(text) is not None
    except (OSError, HostsError):
        return False


def blocked_count(path: Optional[Path] = None) -> int:
    try:
        text = _decode(Path(path or hosts_path()).read_bytes())
        span = _locate(text)
    except (OSError, HostsError):
        return 0
    if span is None:
        return 0
    return sum(1 for ln in text[span[0]:span[1]].splitlines() if ln.startswith(BLOCK_IP + " "))


def render(current: bytes, enable: bool, hosts: Optional[Iterable[str]] = None) -> bytes:
    """The hosts file as it should be after switching on or off.

    Raises HostsError for a damaged block. Calling it twice gives the same result.
    """
    text = _decode(current)
    span = _locate(text)
    if span is not None:
        before = text[:span[0]]
        if before.endswith("\r\n\r\n"):                  # the blank line we added above the block
            before = before[:-2]
        text = before + text[span[1]:]                   # drop the old block
    text = text.rstrip("\r\n")
    if enable:
        text = (text + "\r\n\r\n" if text else "") + build_block(hosts)
    elif text:
        text += "\r\n"
    return _encode(text)


def hosts_path() -> Path:
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    return Path(root) / "System32" / "drivers" / "etc" / "hosts"


# ── elevation (Windows only) ──────────────────────────────────────────────────

def _elevated_script(src: Path, digest: str, target: Path) -> str:
    q = lambda p: "'" + str(p).replace("'", "''") + "'"
    return (
        f"$ErrorActionPreference='Stop';$src={q(src)};$t={q(target)};$bak=$t+'.pixelpet.bak';"
        "$b=[IO.File]::ReadAllBytes($src);"
        "$h=([BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash($b))).Replace('-','');"
        f"if($h -ne '{digest.upper()}'){{exit 3}};"
        "if(-not(Test-Path -LiteralPath $bak)){Copy-Item -LiteralPath $t -Destination $bak};"
        "$f=Get-Item -LiteralPath $t -Force;if($f.IsReadOnly){$f.IsReadOnly=$false};"
        "[IO.File]::WriteAllBytes($t,$b);"
        "ipconfig /flushdns | Out-Null;"
        "exit 0"          # a failed flush must not fail the whole change
    )


class _ShellExecuteInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong), ("fMask", ctypes.c_ulong), ("hwnd", ctypes.c_void_p),
        ("lpVerb", ctypes.c_wchar_p), ("lpFile", ctypes.c_wchar_p), ("lpParameters", ctypes.c_wchar_p),
        ("lpDirectory", ctypes.c_wchar_p), ("nShow", ctypes.c_int), ("hInstApp", ctypes.c_void_p),
        ("lpIDList", ctypes.c_void_p), ("lpClass", ctypes.c_wchar_p), ("hkeyClass", ctypes.c_void_p),
        ("dwHotKey", ctypes.c_ulong), ("hIconOrMonitor", ctypes.c_void_p), ("hProcess", ctypes.c_void_p),
    ]


def _run_elevated(params: str) -> Tuple[str, int]:
    """Run PowerShell as admin and wait. Returns ("ok" | "cancelled" | "failed", exit code)."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    sh = ctypes.WinDLL("shell32", use_last_error=True)
    sh.ShellExecuteExW.argtypes = [ctypes.POINTER(_ShellExecuteInfo)]
    sh.ShellExecuteExW.restype = ctypes.c_int
    k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    k32.CloseHandle.argtypes = [ctypes.c_void_p]
    info = _ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040                              # SEE_MASK_NOCLOSEPROCESS: we need the exit code
    info.lpVerb = "runas"
    info.lpFile = "powershell.exe"
    info.lpParameters = params
    info.nShow = 0                                       # hidden
    if not sh.ShellExecuteExW(ctypes.byref(info)):
        return ("cancelled", 0) if ctypes.get_last_error() == ERROR_CANCELLED else ("failed", -1)
    k32.WaitForSingleObject(info.hProcess, 60_000)
    code = ctypes.c_ulong(1)
    k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k32.CloseHandle(info.hProcess)
    return ("ok" if code.value == 0 else "failed"), int(code.value)


def apply(enable: bool, path: Optional[Path] = None) -> Tuple[str, str]:
    """Switch the block on or off. Returns (status, message); status is
    "ok", "cancelled" (UAC declined) or "error". Blocks until done."""
    if sys.platform != "win32":
        return "error", "The ad blocker only works on Windows."
    target = Path(path or hosts_path())
    try:
        current = target.read_bytes()
        new = render(current, enable)
    except HostsError as e:
        return "error", str(e)
    except OSError as e:
        return "error", f"Could not read the hosts file: {e}"
    done = "Ad blocker is on." if enable else "Ad blocker is off."
    if new == current:
        return "ok", done                                # already exactly right: no admin prompt
    fd, tmp = tempfile.mkstemp(prefix="pixelpet_hosts_", suffix=".txt")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(new)
        script = _elevated_script(Path(tmp), hashlib.sha256(new).hexdigest(), target)
        enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        status, code = _run_elevated(f"-NoProfile -NonInteractive -WindowStyle Hidden -EncodedCommand {enc}")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    if status == "cancelled":
        return "cancelled", "Cancelled: Windows did not get permission."
    # Trust the file, not the exit code: a late step (flushing DNS) can fail after the write worked.
    # Compare the bytes, not just on/off, so re-applying a newer list can't be reported as done when it wasn't.
    try:
        wrote = target.read_bytes() == new
    except OSError:
        wrote = False
    if wrote:
        return "ok", done
    if code == 3:
        return "error", "The hosts file changed while we were working. Try again."
    if status == "ok":
        return "error", "The change did not stick. Security software may have reverted the hosts file."
    return "error", "Windows refused the change. Security software may be protecting the hosts file."


# ── Qt controller (tray menu) ─────────────────────────────────────────────────

try:
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication
except Exception:                                        # pragma: no cover - tests without Qt
    QObject = object                                     # type: ignore[assignment,misc]
    Signal = None                                        # type: ignore[assignment]
    QApplication = None                                  # type: ignore[assignment]


class AdBlocker(QObject):                                # type: ignore[misc]
    """Owns the on/off switch. The slow, UAC-prompting work runs on a thread and
    reports back through a signal, so the UI never freezes."""

    if Signal is not None:
        finished = Signal(str, str)

    def __init__(self, island=None, parent=None):
        super().__init__(parent)
        self._island = island
        self._tray = None
        self.busy = False
        self.finished.connect(self._on_finished)

    def attach_island(self, island, tray=None):
        self._island = island
        if tray is not None:
            self._tray = tray

    @property
    def enabled(self) -> bool:
        return is_enabled()

    def update_list(self):
        """Download the newest public block list. If the blocker is on, apply it
        right away (one admin prompt); if not, it is used the next time you switch on."""
        if self.busy:
            return
        self.busy = True

        def work():
            try:
                _count, msg = download_list()
                if is_enabled():
                    status, applied = apply(True)
                    if status == "ok":
                        out = ("ok", msg + " Applied.")
                    elif status == "cancelled":
                        out = ("ok", msg + " It will apply the next time you switch the blocker on.")
                    else:
                        out = ("error", applied)
                else:
                    out = ("ok", msg + " It applies when you switch the blocker on.")
            except ValueError as e:
                out = ("error", str(e))
            except Exception as e:                       # never let the thread die silently
                out = ("error", f"Block list update failed: {e}")
            self.finished.emit(*out)

        threading.Thread(target=work, name="adblock-update", daemon=True).start()

    def set_enabled(self, on: bool):
        if self.busy:
            return
        self.busy = True

        def work():
            try:
                status, msg = apply(bool(on))
            except Exception as e:                       # never let the thread die silently
                status, msg = "error", f"Ad blocker failed: {e}"
            self.finished.emit(status, msg)

        threading.Thread(target=work, name="adblock-toggle", daemon=True).start()

    def _on_finished(self, status: str, msg: str):
        self.busy = False
        if status == "cancelled":
            return                                       # the user changed their mind; not an error
        ok = status == "ok"
        show = getattr(self._island, "show_notification", None)
        if ok and callable(show) and getattr(self._island, "isVisible", lambda: False)():
            try:
                show("Ad Blocker", "🛡️ Ad Blocker", msg, force=True)
                return
            except Exception:
                pass
        # Errors, and anything while the Island is hidden, go to the tray so they are never silent.
        tray = self._tray
        if tray is not None:
            try:
                tray.showMessage("Ad Blocker", msg)
            except Exception:
                pass

    def populate_menu(self, menu):
        from PySide6.QtGui import QAction
        on = self.enabled
        toggle = QAction("Block Ads and Trackers" + ("  (working…)" if self.busy else ""), menu)
        toggle.setCheckable(True)
        toggle.setChecked(on)
        toggle.setEnabled(not self.busy and sys.platform == "win32")
        toggle.toggled.connect(self.set_enabled)
        menu.addAction(toggle)
        if on:
            n = QAction(f"🛡️ {blocked_count()} ad and tracker hosts blocked", menu)
            n.setEnabled(False)
            menu.addAction(n)
        update = QAction("Update Block List…", menu)
        update.setEnabled(not self.busy)
        update.triggered.connect(self.update_list)
        menu.addAction(update)
        stamp = list_updated_at()
        when = time.strftime("%d %b %Y", time.localtime(stamp)) if stamp else None
        info = QAction(f"List: {len(effective_blocklist())} hosts" + (f" · updated {when}" if when else " · built-in"), menu)
        info.setEnabled(False)
        menu.addAction(info)
        for line in ("Asks for admin permission once per change",
                     "Restart your browser after switching",
                     "Does not block YouTube video ads"):
            note = QAction(line, menu)
            note.setEnabled(False)
            menu.addAction(note)


_instance: Optional["AdBlocker"] = None


def install(island=None) -> Optional["AdBlocker"]:
    global _instance
    if _instance is None and QApplication is not None and QApplication.instance() is not None:
        _instance = AdBlocker(island, parent=QApplication.instance())
    return _instance


def manager() -> Optional["AdBlocker"]:
    return _instance
