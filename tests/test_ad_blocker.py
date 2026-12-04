"""Ad Blocker: the blocklist is safe and the hosts-file editing is exact.

Run:  python -m unittest tests.test_ad_blocker -v

Nothing here touches the real hosts file or shows a UAC prompt: every test uses
a temp file, and the elevated step is only checked as text.
"""

import base64
import ctypes
import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_APPDATA = tempfile.TemporaryDirectory()               # the downloaded list never touches the real one
os.environ["APPDATA"] = _APPDATA.name
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import ad_blocker as ab  # noqa: E402

ORIGINAL = (b"# Copyright (c) 1993-2009 Microsoft Corp.\r\n#\r\n"
            b"127.0.0.1       localhost\r\n::1             localhost\r\n"
            b"10.0.0.5  nas.home   # my nas\r\n")


class BlocklistTests(unittest.TestCase):
    def test_every_entry_is_a_plain_host_name(self):
        for h in ab.BLOCKLIST:
            self.assertRegex(h, ab.HOSTNAME_RE, h)
            self.assertNotRegex(h, r"[*/:\s]", h)

    def test_clean_blocklist_drops_junk_and_duplicates(self):
        got = ab.clean_blocklist(["Ads.Example.com", "ads.example.com", "*.bad.com", "http://x.com",
                                  "a b.com", "", "localhost", "ok.example.org"])
        self.assertEqual(got, ["ads.example.com", "ok.example.org"])

    def test_no_microsoft_or_windows_hosts(self):
        for h in ab.clean_blocklist():
            self.assertFalse(re.search(r"(microsoft|windows|msn|live\.com|office|bing|msedge|azure)", h), h)

    def test_never_blocks_hosts_the_app_itself_uses(self):
        used = self._app_hosts()
        self.assertIn("lrclib.net", used)                     # the scan really found the app's hosts
        blocked = set(ab.clean_blocklist())
        for h in used:
            self.assertNotIn(h, blocked, h)
            # a blocked name must not be a parent of a host the app calls either
            self.assertFalse(any(h.endswith("." + b) for b in blocked), h)

    def test_downloaded_lists_can_never_block_a_host_the_app_uses(self):
        for h in self._app_hosts():
            self.assertFalse(ab.is_safe_to_block(h), f"{h} is used by the app but a downloaded list could block it")

    def test_no_shorteners_or_big_cdns(self):
        blocked = set(ab.clean_blocklist())
        for h in ("t.co", "bit.ly", "is.gd", "googleapis.com", "gstatic.com", "cloudfront.net",
                  "akamaihd.net", "www.google.com", "github.com", "connect.facebook.net",
                  "analytics.google.com", "analytics.twitter.com", "ads.tiktok.com", "ads.reddit.com"):
            self.assertNotIn(h, blocked)

    @staticmethod
    def _app_hosts():
        skip = {"dist", "scratch", "tests", "__pycache__", ".git", "android_app", "docs"}
        found = set()
        for p in Path(ROOT).rglob("*.py"):
            if p.name == "ad_blocker.py" or skip & set(p.relative_to(ROOT).parts):
                continue
            found |= set(re.findall(r"https?://([A-Za-z0-9.-]+)", p.read_text(encoding="utf-8", errors="ignore")))
        ignore = {"example.com", "localhost", "127.0.0.1", "0.0.0.0", "www.w3.org"}
        return {h.lower().strip(".") for h in found
                if h.lower() not in ignore and not re.fullmatch(r"[0-9.]+", h) and "." in h}


class HostsFileTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name) / "hosts"
        self.path.write_bytes(ORIGINAL)

    def test_enable_keeps_original_bytes_and_adds_one_block(self):
        new = ab.render(ORIGINAL, True)
        self.assertTrue(new.startswith(ORIGINAL.rstrip(b"\r\n")))
        self.assertEqual(new.count(ab.START_MARK.encode()), 1)
        self.assertEqual(new.count(ab.END_MARK.encode()), 1)
        self.assertIn(b"0.0.0.0 pagead2.googlesyndication.com\r\n", new)

    def test_no_bom_and_crlf_only(self):
        new = ab.render(ORIGINAL, True)
        self.assertFalse(new.startswith(b"\xef\xbb\xbf"))
        self.assertNotIn(b"\n", new.replace(b"\r\n", b""))

    def test_bom_in_original_is_not_carried_into_the_block(self):
        new = ab.render(b"\xef\xbb\xbf" + ORIGINAL, True)
        self.assertFalse(new.startswith(b"\xef\xbb\xbf"))

    def test_enable_twice_is_the_same_as_once(self):
        once = ab.render(ORIGINAL, True)
        self.assertEqual(ab.render(once, True), once)

    def test_disable_restores_the_original(self):
        self.assertEqual(ab.render(ab.render(ORIGINAL, True), False), ORIGINAL)

    def test_disable_when_not_enabled_changes_nothing(self):
        self.assertEqual(ab.render(ORIGINAL, False), ORIGINAL)

    def test_text_after_the_block_survives_disable(self):
        tail = b"192.168.1.9 printer\r\n"
        blocked = ab.render(ORIGINAL, True)
        edited = blocked + tail
        self.assertEqual(ab.render(edited, False), ORIGINAL + tail)

    def test_empty_hosts_file(self):
        new = ab.render(b"", True)
        self.assertTrue(new.startswith(ab.START_MARK.encode()))
        self.assertEqual(ab.render(new, False), b"")

    def test_lf_only_file_is_handled(self):
        lf = b"127.0.0.1 localhost\n"
        self.assertIn(b"127.0.0.1 localhost", ab.render(lf, True))
        self.assertEqual(ab.render(ab.render(lf, True), False).strip(), lf.strip())

    def test_damaged_markers_are_refused(self):
        good = ab.render(ORIGINAL, True)
        for bad in (good.replace(ab.END_MARK.encode(), b""),                 # no end
                    good.replace(ab.START_MARK.encode(), b""),               # no start
                    good + good,                                             # doubled
                    ab.END_MARK.encode() + b"\r\n" + ab.START_MARK.encode()):  # backwards
            with self.assertRaises(ab.HostsError):
                ab.render(bad, False)

    def test_is_enabled_and_count_read_the_file(self):
        self.assertFalse(ab.is_enabled(self.path))
        self.assertEqual(ab.blocked_count(self.path), 0)
        self.path.write_bytes(ab.render(ORIGINAL, True))
        self.assertTrue(ab.is_enabled(self.path))
        self.assertEqual(ab.blocked_count(self.path), len(ab.clean_blocklist()))

    def test_unreadable_or_damaged_file_reads_as_off(self):
        self.assertFalse(ab.is_enabled(self.path.with_name("missing")))
        self.path.write_bytes(ab.START_MARK.encode())
        self.assertFalse(ab.is_enabled(self.path))

    def test_apply_refuses_a_damaged_file_without_any_prompt(self):
        self.path.write_bytes(ab.START_MARK.encode() + b"\r\n")
        status, msg = ab.apply(True, self.path)
        self.assertEqual(status, "error")
        self.assertIn("damaged", msg)


class ElevatedStepTests(unittest.TestCase):
    def test_script_checks_the_hash_and_makes_a_backup(self):
        s = ab._elevated_script(Path(r"C:\Temp\it's.txt"), "abcdef", Path(r"C:\Windows\System32\drivers\etc\hosts"))
        self.assertIn("'C:\\Temp\\it''s.txt'", s)               # quotes are escaped
        self.assertIn("ABCDEF", s)
        self.assertIn(".pixelpet.bak", s)
        self.assertIn("ReadAllBytes", s)
        self.assertIn("IsReadOnly", s)
        self.assertIn("flushdns", s)
        self.assertLess(s.index("exit 3"), s.index("WriteAllBytes"))   # hash check comes first

    def test_script_encodes_for_powershell(self):
        s = ab._elevated_script(Path("a"), "00", Path("b"))
        enc = base64.b64encode(s.encode("utf-16-le")).decode("ascii")
        self.assertEqual(base64.b64decode(enc).decode("utf-16-le"), s)
        self.assertLess(len(enc), 8000)


@unittest.skipUnless(sys.platform == "win32", "runs the real PowerShell step")
class ElevatedStepRunsTests(unittest.TestCase):
    """Runs the exact script the UAC prompt would run, minus the elevation, on temp files."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.target = self.dir / "hosts"
        self.target.write_bytes(ORIGINAL)
        self.src = self.dir / "new.txt"
        self.new = ab.render(ORIGINAL, True)
        self.src.write_bytes(self.new)

    def run_script(self, digest=None):
        digest = digest or hashlib.sha256(self.new).hexdigest()
        script = ab._elevated_script(self.src, digest, self.target)
        enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                               "-EncodedCommand", enc], capture_output=True, timeout=60).returncode

    def test_good_digest_writes_new_bytes_and_backs_up_the_original(self):
        self.assertEqual(self.run_script(), 0)
        self.assertEqual(self.target.read_bytes(), self.new)
        self.assertEqual((self.dir / "hosts.pixelpet.bak").read_bytes(), ORIGINAL)

    def test_wrong_digest_exits_3_and_changes_nothing(self):
        self.assertEqual(self.run_script("0" * 64), 3)
        self.assertEqual(self.target.read_bytes(), ORIGINAL)
        self.assertFalse((self.dir / "hosts.pixelpet.bak").exists())

    def test_file_swapped_after_hashing_is_refused(self):
        digest = hashlib.sha256(self.new).hexdigest()
        self.src.write_bytes(self.new + b"127.0.0.1 evil.example\r\n")
        self.assertEqual(self.run_script(digest), 3)
        self.assertEqual(self.target.read_bytes(), ORIGINAL)

    def test_read_only_hosts_file_is_still_written(self):
        os.chmod(self.target, 0o444)
        self.assertEqual(self.run_script(), 0)
        self.assertEqual(self.target.read_bytes(), self.new)

    def test_backup_keeps_the_first_original(self):
        self.assertEqual(self.run_script(), 0)
        self.new = ab.render(self.new, False)
        self.src.write_bytes(self.new)
        self.assertEqual(self.run_script(), 0)
        self.assertEqual((self.dir / "hosts.pixelpet.bak").read_bytes(), ORIGINAL)

    def test_shellexecuteinfo_matches_the_windows_struct_size(self):
        self.assertEqual(ctypes.sizeof(ab._ShellExecuteInfo), 112 if ctypes.sizeof(ctypes.c_void_p) == 8 else 60)

    def test_reapply_of_a_newer_list_is_not_reported_done_if_the_write_failed(self):
        self.target.write_bytes(ab.render(ORIGINAL, True))              # blocker already on, old list
        cache = self.dir / "cache.txt"
        cache.write_text("0.0.0.0 extra1.adnet-example.com" + chr(10), encoding="utf-8")
        real_cache, real_run = ab.cache_path, ab._run_elevated
        ab.cache_path = lambda: cache
        ab._run_elevated = lambda params: ("failed", 1)                  # nothing gets written
        try:
            self.assertEqual(ab.apply(True, self.target)[0], "error")
            ab._run_elevated = lambda params: ("ok", 0)                  # claims success, wrote nothing
            self.assertEqual(ab.apply(True, self.target)[0], "error")
        finally:
            ab.cache_path, ab._run_elevated = real_cache, real_run

    def test_no_admin_prompt_when_the_file_is_already_right(self):
        self.target.write_bytes(ab.render(ORIGINAL, True))
        real_run, calls = ab._run_elevated, []
        ab._run_elevated = lambda params: (calls.append(params), ("ok", 0))[1]
        try:
            self.assertEqual(ab.apply(True, self.target)[0], "ok")       # already on, same list
            self.target.write_bytes(ORIGINAL)
            self.assertEqual(ab.apply(False, self.target)[0], "ok")      # already off
        finally:
            ab._run_elevated = real_run
        self.assertEqual(calls, [])

    def test_apply_reports_ok_from_the_file_even_if_exit_code_is_bad(self):
        orig = ab._run_elevated
        try:
            def fake(params):                       # pretend the write worked but a late step failed
                self.target.write_bytes(self.new)
                return "failed", 1
            ab._run_elevated = fake
            self.assertEqual(ab.apply(True, self.target)[0], "ok")
            ab._run_elevated = lambda params: ("cancelled", 0)
            self.target.write_bytes(ORIGINAL)
            self.assertEqual(ab.apply(True, self.target)[0], "cancelled")
            ab._run_elevated = lambda params: ("failed", 1)
            self.assertEqual(ab.apply(True, self.target)[0], "error")
        finally:
            ab._run_elevated = orig


def _list_text(n=300, extra=()):
    lines = ["# Blocklist", "# ----"] + [f"127.0.0.1 tracker{i}.adnet-example.com" for i in range(n)]
    return "\n".join(lines + list(extra)) + "\n"


class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def read(self, n=-1):
        return self._data if n < 0 else self._data[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class DownloadedListTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.cache = Path(d.name) / "adblock_list.txt"
        self._real = ab.urllib.request.urlopen
        self.addCleanup(lambda: setattr(ab.urllib.request, "urlopen", self._real))

    def serve(self, text=None, data=None, error=None):
        payload = data if data is not None else (text or "").encode()

        def fake(req, timeout=0):
            if error:
                raise error
            return _FakeResponse(payload)
        ab.urllib.request.urlopen = fake

    def test_parse_keeps_only_valid_host_lines(self):
        got = ab.parse_hosts_list("# c\n0.0.0.0 a.example.com  # note\n127.0.0.1 B.Example.com\n"
                                  "8.8.8.8 dns.example.com\n0.0.0.0 *.bad.com\n0.0.0.0\njunk\n"
                                  "0.0.0.0 a.example.com\n0.0.0.0 two.example.com extra.example.com\n")
        self.assertEqual(got, ["a.example.com", "b.example.com"])

    def test_parse_drops_protected_and_microsoft_hosts(self):
        text = "\n".join(f"0.0.0.0 {h}" for h in (
            "ads.youtube.com", "www.youtube.com", "i.ytimg.com", "rr1.googlevideo.com", "api.spotify.com",
            "lrclib.net", "www.google.com", "t.co", "ads.msn.com", "bat.bing.com", "vortex.data.microsoft.com",
            "settings-win.data.windows.com", "ads.reddit.com", "ok.adnet-example.com"))
        self.assertEqual(ab.parse_hosts_list(text), ["ok.adnet-example.com"])

    def test_built_in_list_passes_its_own_safety_rule(self):
        self.assertEqual(ab.clean_blocklist(ab.BLOCKLIST), [h for h in ab.clean_blocklist(ab.BLOCKLIST) if ab.is_safe_to_block(h)])

    def test_download_saves_a_checked_list(self):
        self.serve(_list_text(300))
        count, msg = ab.download_list(path=self.cache)
        self.assertEqual(count, 300)
        self.assertIn("updated", msg)
        self.assertEqual(len(ab.load_downloaded(self.cache)), 300)
        self.assertIsNotNone(ab.list_updated_at(self.cache))

    def test_download_that_is_not_a_block_list_is_ignored_and_keeps_the_old_one(self):
        self.serve(_list_text(300))
        ab.download_list(path=self.cache)
        for bad in ("<html>Service unavailable</html>", _list_text(20), ""):
            self.serve(bad)
            with self.assertRaises(ValueError):
                ab.download_list(path=self.cache)
            self.assertEqual(len(ab.load_downloaded(self.cache)), 300)

    def test_network_failure_gives_a_plain_message(self):
        self.serve(error=OSError("no route"))
        with self.assertRaises(ValueError) as cm:
            ab.download_list(path=self.cache)
        self.assertIn("internet", str(cm.exception))
        self.assertFalse(self.cache.exists())

    def test_oversize_download_is_refused(self):
        self.serve(data=b"0" * (ab.MAX_DOWNLOAD_BYTES + 10))
        with self.assertRaises(ValueError):
            ab.download_list(path=self.cache)

    def test_only_https_addresses_are_used(self):
        with self.assertRaises(ValueError):
            ab.download_list(url="http://example.com/list", path=self.cache)

    def test_list_is_capped(self):
        self.serve(_list_text(ab.MAX_DOWNLOADED_HOSTS + 500))
        count, _ = ab.download_list(path=self.cache)
        self.assertEqual(count, ab.MAX_DOWNLOADED_HOSTS)

    def test_effective_list_merges_without_duplicates(self):
        built_in = ab.clean_blocklist(ab.BLOCKLIST)
        self.cache.write_text(f"0.0.0.0 {built_in[0]}\n0.0.0.0 extra1.adnet-example.com\n", encoding="utf-8")
        got = ab.effective_blocklist(self.cache)
        self.assertEqual(len(got), len(built_in) + 1)
        self.assertIn("extra1.adnet-example.com", got)
        self.assertEqual(len(got), len(set(got)))

    def test_missing_cache_means_built_in_only(self):
        self.assertEqual(ab.effective_blocklist(self.cache), ab.clean_blocklist(ab.BLOCKLIST))
        self.assertIsNone(ab.list_updated_at(self.cache))

    def test_block_written_to_hosts_uses_the_downloaded_names(self):
        self.cache.write_text("0.0.0.0 extra1.adnet-example.com\n", encoding="utf-8")
        real = ab.cache_path
        ab.cache_path = lambda: self.cache
        self.addCleanup(lambda: setattr(ab, "cache_path", real))
        out = ab.render(ORIGINAL, True)
        self.assertIn(b"0.0.0.0 extra1.adnet-example.com", out)
        self.assertEqual(ab.render(out, False), ORIGINAL)


class UpdateButtonTests(unittest.TestCase):
    """The Update Block List button: download, then apply only if the blocker is on."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.saved = {n: getattr(ab, n) for n in ("download_list", "apply", "is_enabled")}
        self.addCleanup(lambda: [setattr(ab, n, f) for n, f in self.saved.items()])
        self.calls = []

    def run_update(self, enabled, apply_result=("ok", "on")):
        ab.download_list = lambda: (300, "Block list updated: 536 hosts.")
        ab.is_enabled = lambda path=None: enabled
        ab.apply = lambda on, path=None: (self.calls.append(on), apply_result)[1]
        blocker = ab.AdBlocker()
        got = []
        blocker.finished.connect(lambda s, m: got.append((s, m)))
        blocker.update_list()
        import time
        end = time.time() + 5
        while not got and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertFalse(blocker.busy)
        return got[0]

    def test_when_off_it_only_downloads(self):
        status, msg = self.run_update(enabled=False)
        self.assertEqual(status, "ok")
        self.assertEqual(self.calls, [])                     # no admin prompt
        self.assertIn("switch the blocker on", msg)

    def test_when_on_it_applies_the_new_list(self):
        status, msg = self.run_update(enabled=True)
        self.assertEqual((status, self.calls), ("ok", [True]))
        self.assertIn("Applied", msg)

    def test_declined_prompt_keeps_the_download_and_is_not_an_error(self):
        status, msg = self.run_update(enabled=True, apply_result=("cancelled", "no"))
        self.assertEqual(status, "ok")
        self.assertIn("next time", msg)

    def test_download_failure_is_reported(self):
        def boom():
            raise ValueError("Could not download the block list (OSError). Check your internet connection.")
        ab.download_list = boom
        blocker = ab.AdBlocker()
        got = []
        blocker.finished.connect(lambda s, m: got.append((s, m)))
        blocker.update_list()
        import time
        end = time.time() + 5
        while not got and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertEqual(got[0][0], "error")

    def test_menu_has_the_button_and_a_status_line(self):
        from PySide6.QtWidgets import QMenu
        m = QMenu()
        ab.AdBlocker().populate_menu(m)
        texts = [a.text() for a in m.actions()]
        self.assertIn("Update Block List…", texts)
        self.assertTrue(any(t.startswith("List: ") for t in texts))


if __name__ == "__main__":
    unittest.main()
