#!/usr/bin/env python3
"""
Phone-Link.py - zero-hassle scrcpy launcher for a wireless Android phone.

Replaces Microsoft Phone Link for screen mirroring + two-way clipboard sync.

What it does
------------
1. Finds a working device in `adb devices`.
2. If nothing is connected, it reconnects on its own by trying, in order:
      a) the endpoint that worked last time (cached in phone-link.json)
      b) the stable legacy port   <ip>:5555
      c) any service from `adb mdns services`
3. If the phone is unreachable (e.g. Wireless Debugging was switched off), it
   prints a friendly reminder and keeps retrying automatically - no IP typing.
4. Keeps the PC -> phone clipboard in sync automatically: copy on Windows and the text
   is already sitting on the phone, ready for a long-press Paste. (scrcpy on its own
   only pushes it when you press Ctrl+V inside its window - see the README.)
5. Launches scrcpy with high-fps mirroring, stay-awake and two-way clipboard sync.

Usage
-----
    python Phone-Link.py                       # connect + mirror
    python Phone-Link.py --screen-off          # also blank the phone's own screen
    python Phone-Link.py --host 192.168.1.50   # pin the phone's IP address
    python Phone-Link.py --no-retry            # fail fast instead of waiting
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import re
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRCPY_DIR = HERE / "scrcpy"
SCRCPY_EXE = SCRCPY_DIR / "scrcpy.exe"
CACHE_FILE = HERE / "phone-link.json"

# Extra places to look for adb if scrcpy's bundled copy is missing.
FALLBACK_ADB = [
    Path(r"C:\platform-tools\adb.exe"),
    Path(os.path.expandvars(r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe")),
    Path(os.path.expandvars(r"%USERPROFILE%\platform-tools\adb.exe")),
]

RETRY_SECONDS = 5


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def say(msg: str = "") -> None:
    print(msg, flush=True)


def banner(msg: str) -> None:
    say()
    say("=" * 62)
    say("  " + msg)
    say("=" * 62)


def find_adb() -> Path:
    """Prefer scrcpy's own adb so the whole tool uses ONE adb version."""
    bundled = SCRCPY_DIR / "adb.exe"
    if bundled.is_file():
        return bundled
    for cand in FALLBACK_ADB:
        if cand.is_file():
            return cand
    # last resort: whatever is on PATH
    from shutil import which

    for name in ("adb", "adb.exe"):
        found = which(name)
        if found:
            return Path(found)
    raise SystemExit(
        "[!] adb.exe not found.\n"
        "    Expected it at: %s\n"
        "    Re-extract the official scrcpy zip into the 'scrcpy' folder." % bundled
    )


def run(cmd: list[str], timeout: int = 25) -> tuple[int, str]:
    """Run a command, never raise, always return (rc, combined_output)."""
    try:
        p = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        out = p.stdout.decode("utf-8", errors="replace") if p.stdout else ""
        return p.returncode, out
    except subprocess.TimeoutExpired:
        return 124, "(timed out)"
    except FileNotFoundError:
        return 127, "(not found: %s)" % cmd[0]
    except OSError as exc:
        return 1, "(os error: %s)" % exc


class Adb:
    def __init__(self, exe: Path) -> None:
        self.exe = exe

    def __call__(self, *args: str, timeout: int = 25) -> tuple[int, str]:
        return run([str(self.exe), *args], timeout=timeout)

    # -- device table ------------------------------------------------------
    def devices(self) -> dict[str, str]:
        rc, out = self("devices")
        table: dict[str, str] = {}
        if rc != 0:
            return table
        for line in out.splitlines():
            line = line.strip()
            if not line or line.startswith("List of devices") or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                table[parts[0]] = parts[1]
        return table

    def mdns_services(self) -> list[str]:
        """Return 'host:port' strings from adb's mDNS browser (if supported)."""
        found: list[str] = []
        rc, out = self("mdns", "services")
        if rc != 0:
            return found
        for line in out.splitlines():
            if "_adb-tls-connect" not in line and "_adb" not in line:
                continue
            # formats seen: "name<TAB>_adb-tls-connect._tcp<TAB>192.168.1.5:41234"
            m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3}):(\d{2,5})", line)
            if m:
                found.append("%s:%s" % (m.group(1), m.group(2)))
        return found

    def mdns_available(self) -> bool:
        rc, out = self("mdns", "check")
        if rc != 0:
            return False
        # 'Openscreen discovery 0.0.0' is the dummy backend: mDNS is a no-op.
        return "0.0.0" not in out


# --------------------------------------------------------------------------
# cache
# --------------------------------------------------------------------------
def load_cache() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cache(data: dict) -> None:
    try:
        CACHE_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


# --------------------------------------------------------------------------
# connection logic
# --------------------------------------------------------------------------
def pick_device(table: dict[str, str]) -> str | None:
    """Choose the best serial among entries already in state 'device'."""
    ready = [s for s, st in table.items() if st == "device"]
    if not ready:
        return None
    # prefer a stable ip:port (5555 first), then any numeric endpoint, then mdns name
    def rank(serial: str) -> tuple[int, int]:
        if serial.endswith(":5555"):
            return (0, 0)
        if re.search(r":\d+$", serial):
            return (1, 0)
        return (2, 0)

    return sorted(ready, key=rank)[0]


def address_of(serial: str, adb: Adb) -> tuple[str | None, int | None]:
    """Best-effort host/port for a live serial."""
    if re.search(r":\d+$", serial):
        host, port = serial.rsplit(":", 1)
        return host, int(port)
    # mdns transport name - ask the device for its own IP
    rc, out = adb("-s", serial, "shell", "ip", "-4", "addr", "show", "wlan0")
    if rc == 0:
        m = re.search(r"inet (\d{1,3}(?:\.\d{1,3}){3})", out)
        if m:
            return m.group(1), None
    return None, None


def try_connect(adb: Adb, endpoints: list[str]) -> str | None:
    """Try adb connect on each endpoint. Returns the endpoint that worked."""
    for ep in endpoints:
        rc, out = adb("connect", ep, timeout=15)
        text = out.strip()
        if rc == 0 and ("connected to" in text) and ("cannot" not in text.lower()):
            # give adbd a moment to register the transport
            for _ in range(6):
                time.sleep(0.6)
                table = adb.devices()
                if table.get(ep) == "device":
                    return ep
                if any(st == "device" for st in table.values()):
                    return ep
        elif text:
            say("    - %s -> %s" % (ep, text.splitlines()[0]))
    return None


def prune_duplicates(adb: Adb, keep: str) -> None:
    """Drop other transports pointing at the same phone, so scrcpy sees one."""
    keep_host, _ = address_of(keep, adb)
    if not keep_host:
        return
    for serial in adb.devices():
        if serial == keep:
            continue
        host, _ = address_of(serial, adb)
        if host == keep_host:
            adb("disconnect", serial, timeout=10)
            say("    - tidied up duplicate transport: %s" % serial)


def connect(args, adb: Adb) -> str:
    """Block until we have one usable device. Returns its serial."""
    cache = load_cache()
    cached_host = args.host or cache.get("host")
    cached_endpoints: list[str] = list(cache.get("endpoints") or [])
    attempt = 0

    first_pass = True
    while True:
        attempt += 1
        table = adb.devices()

        serial = pick_device(table)
        if serial:
            host, port = address_of(serial, adb)
            cache.update({"serial": serial, "host": args.host or host or cached_host})
            # Remember every endpoint that points at this phone, so a later
            # reconnect can succeed even if the current port disappears.
            endpoints: list[str] = []
            if host:
                endpoints.append("%s:5555" % host)
                for other in list(table):
                    if re.search(r":\d+$", other):
                        other_host, _ = address_of(other, adb)
                        if other_host == host and other not in endpoints:
                            endpoints.append(other)
            if host and port:
                ep = "%s:%d" % (host, port)
                if ep not in endpoints:
                    endpoints.insert(0, ep)
            cache["endpoints"] = endpoints[:6]
            save_cache(cache)
            say("  [ok] connected: %s" % serial)
            prune_duplicates(adb, serial)
            return serial

        # ---- not connected: try to reconnect ourselves -------------------
        if first_pass:
            banner("Connecting to your phone")
            first_pass = False
            if not adb.mdns_available():
                say("  note: this adb build has no working mDNS backend")
                say("        (falls back to cached endpoint / port 5555)")

        endpoints: list[str] = []
        endpoints.extend(cached_endpoints)
        if cached_host:
            endpoints.append("%s:5555" % cached_host)
        endpoints.extend(adb.mdns_services())

        # de-duplicate, keep order
        seen: set[str] = set()
        endpoints = [e for e in endpoints if e and not (e in seen or seen.add(e))]

        if endpoints:
            say("  trying %d known endpoint(s)..." % len(endpoints))
            got = try_connect(adb, endpoints)
            if got:
                host, port = got.rsplit(":", 1)
                cache.update({"host": host, "port": int(port)})
                eps = list(cache.get("endpoints") or [])
                if got not in eps:
                    eps.insert(0, got)
                cache["endpoints"] = eps[:6]
                save_cache(cache)
                say("  [ok] reconnected: %s" % got)
                continue  # re-verify through the normal path

        # ---- still nothing: tell the human what to do --------------------
        states = {st for st in table.values()}
        if "unauthorized" in states:
            say("  [!] The phone is asking for permission.")
            say("      Unlock it and tap 'Allow' on the debugging prompt.")
        elif "offline" in states:
            say("  [!] A stale 'offline' entry is present - reconnecting...")
            for s, st in table.items():
                if st == "offline":
                    adb("disconnect", s, timeout=10)

        if args.no_retry:
            raise SystemExit(
                "\n[!] Phone not reachable and --no-retry was given.\n"
                "    Turn on Wireless debugging on the phone and try again."
            )

        say()
        say("  ------------------------------------------------")
        say("  Waiting for your phone (attempt %d)..." % attempt)
        say("  On the PHONE:")
        say("    1. Swipe down and tap the 'Wireless debugging' tile")
        say("       (Settings > System > Developer options)")
        say("    2. Make sure it is on the SAME Wi-Fi as this PC")
        if cached_host:
            say("    3. Stored phone address: %s" % cached_host)
        say("  Retrying automatically every %ds - press Ctrl+C to stop." % RETRY_SECONDS)
        say("  ------------------------------------------------")
        time.sleep(RETRY_SECONDS)


# --------------------------------------------------------------------------
# Windows clipboard -> phone clipboard auto-push
#
# Why this exists: scrcpy 5.x has NO "continuous PC -> phone" clipboard mode
# and NO clipboard-only operation. Its documented behaviour is that the PC
# clipboard is written to the device ONLY "before injecting Ctrl+v". The only
# flag is --no-clipboard-autosync (an off switch), so there is nothing to
# enable - the push has to be driven from outside.
#
# So we watch the Windows clipboard and post Ctrl+V straight into scrcpy's
# window with PostMessage. Two things were verified on real hardware:
#   1. scrcpy/SDL3 processes the posted WM_KEYDOWN even when its window is NOT
#      foreground, so the push never steals your PC focus or needs activation.
#   2. The guard built on mServedInputConnection is NOT trustworthy: ColorOS 16
#      keeps that connection alive when nothing is being edited, so trusting it
#      silently blocks the sync in normal use.
#
# Therefore the push is immediate by default. The optional --defer-while-typing
# switch restores the old "hold it while an editor looks focused" behaviour for
# people who would rather never risk pasting into a live text field.
#
# Note: Ctrl+V also makes scrcpy inject a PASTE keycode. With no editor focused
# that is a no-op and only the clipboard is set - which is the normal case.
# --------------------------------------------------------------------------
CF_UNICODETEXT = 13
WM_KEYDOWN, WM_KEYUP = 0x0100, 0x0101
VK_CONTROL, VK_V = 0x11, 0x56


class Win32Clip:
    """Thin ctypes wrapper around the handful of Win32 calls we need."""

    def __init__(self) -> None:
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.k = ctypes.WinDLL("kernel32", use_last_error=True)

        self.u.GetClipboardSequenceNumber.restype = wintypes.DWORD
        self.u.OpenClipboard.argtypes = [wintypes.HWND]
        self.u.OpenClipboard.restype = wintypes.BOOL
        self.u.GetClipboardData.argtypes = [wintypes.UINT]
        self.u.GetClipboardData.restype = ctypes.c_void_p
        self.u.CloseClipboard.restype = wintypes.BOOL
        self.k.GlobalLock.argtypes = [ctypes.c_void_p]
        self.k.GlobalLock.restype = ctypes.c_void_p
        self.k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        self.u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                        wintypes.WPARAM, wintypes.LPARAM]
        self.u.PostMessageW.restype = wintypes.BOOL
        self.u.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        self.u.MapVirtualKeyW.restype = wintypes.UINT
        self.u.IsWindowVisible.argtypes = [wintypes.HWND]
        self.u.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                                    ctypes.POINTER(wintypes.DWORD)]

    def seq(self) -> int:
        return int(self.u.GetClipboardSequenceNumber())

    def text(self) -> str | None:
        if not self.u.OpenClipboard(None):
            return None
        try:
            h = self.u.GetClipboardData(CF_UNICODETEXT)
            if not h:
                return None
            ptr = self.k.GlobalLock(h)
            if not ptr:
                return None
            try:
                return ctypes.wstring_at(ptr)
            finally:
                self.k.GlobalUnlock(h)
        finally:
            self.u.CloseClipboard()

    def find_window(self, pid: int):
        hits = []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def cb(hwnd, _lparam):
            owner = wintypes.DWORD()
            self.u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and self.u.IsWindowVisible(hwnd):
                hits.append(hwnd)
            return True

        self.u.EnumWindows(proto(cb), 0)
        return hits[0] if hits else None

    def post_ctrl_v(self, hwnd) -> bool:
        def lparam(vk: int, up: bool) -> int:
            scan = self.u.MapVirtualKeyW(vk, 0)
            value = 1 | (scan << 16)
            if up:
                value |= (1 << 30) | (1 << 31)
            return value

        seq = [
            (WM_KEYDOWN, VK_CONTROL, lparam(VK_CONTROL, False)),
            (WM_KEYDOWN, VK_V, lparam(VK_V, False)),
            (WM_KEYUP, VK_V, lparam(VK_V, True)),
            (WM_KEYUP, VK_CONTROL, lparam(VK_CONTROL, True)),
        ]
        ok = True
        for msg, vk, lp in seq:
            ok = bool(self.u.PostMessageW(hwnd, msg, vk, lp)) and ok
            time.sleep(0.06)
        return ok


class ClipboardPusher(threading.Thread):
    """Poll the Windows clipboard and push new text to the phone."""

    def __init__(self, adb, serial: str, scrcpy_pid: int,
                 stop: threading.Event, defer_while_typing: bool = False,
                 poll: float = 0.4):
        super().__init__(daemon=True)
        self.adb = adb
        self.serial = serial
        self.pid = scrcpy_pid
        self.stop = stop
        self.defer_while_typing = defer_while_typing
        self.poll = poll
        self.last_pushed: str | None = None
        self.pending: str | None = None
        self._win: Win32Clip | None = None

    # -- OPTIONAL guard: hold the push while the phone appears to be typing ---
    # Do not trust this too much. ColorOS 16 (and several other OEM ROMs) keep
    # mServedInputConnection alive even when no field is being edited, so the
    # check reports "typing" almost permanently and silently blocks the sync.
    # That is exactly why it is OFF by default and only used with
    # --defer-while-typing.
    def phone_has_editor(self) -> bool:
        rc, out = self.adb("-s", self.serial, "shell", "dumpsys", "input_method")
        if rc != 0 or not out:
            return True  # unknown -> assume an editor is focused, stay safe
        for line in out.splitlines():
            s = line.strip()
            if s.startswith("mServedInputConnection="):
                return not s.startswith("mServedInputConnection=null")
        return True

    def run(self) -> None:
        win = Win32Clip()
        self._win = win
        last_seq = win.seq()
        next_check = 0.0
        while not self.stop.wait(self.poll):
            # 1. notice a new clipboard value
            seq = win.seq()
            if seq != last_seq:
                last_seq = seq
                self.stop.wait(0.25)  # debounce: let the clipboard settle
                text = win.text()
                if text and text != self.last_pushed:
                    self.pending = text

            # 2. deliver whatever is pending
            if not self.pending:
                continue
            if self.defer_while_typing:
                now = time.monotonic()
                if now < next_check:
                    continue
                next_check = now + 1.5  # throttle the adb focus check
                if self.phone_has_editor():
                    # Hold it: never paste into your typing. It still lands the
                    # moment the field loses focus.
                    continue
            hwnd = win.find_window(self.pid)
            if not hwnd:
                continue  # scrcpy window not up yet / already gone
            if win.post_ctrl_v(hwnd):
                say("  [clipboard] pushed %d chars to the phone clipboard"
                    % len(self.pending))
                self.last_pushed = self.pending
                self.pending = None
            # On failure we deliberately keep self.pending, so the very next
            # tick retries instead of dropping the text.


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main() -> int:
    ap = argparse.ArgumentParser(description="Launch scrcpy against your phone.")
    ap.add_argument("--host", help="phone IP to use instead of the cached one")
    ap.add_argument("--no-retry", action="store_true", help="fail fast, do not wait")
    ap.add_argument("--screen-off", action="store_true",
                    help="blank the phone's screen while mirroring (Alt+O toggles)")
    ap.add_argument("--max-fps", default="120", help="frame rate cap (default 120)")
    ap.add_argument("--no-stay-awake", dest="stay_awake", action="store_false",
                    help="do not keep the phone awake (default: stay awake)")
    ap.add_argument("--extra", default="", help="extra arguments passed to scrcpy")
    ap.add_argument("--no-clipboard-push", dest="clip_push", action="store_false",
                    default=True,
                    help="do not auto-push PC clipboard changes to the phone")
    ap.add_argument("--defer-while-typing", dest="defer_while_typing",
                    action="store_true", default=False,
                    help="hold clipboard pushes while the phone reports a text "
                         "editor (can stall sync on ColorOS)")
    ap.add_argument("--window-title", default="Phone Link",
                    help="title bar text for the mirror window (default: 'Phone Link')")
    args = ap.parse_args()

    if not SCRCPY_EXE.is_file():
        raise SystemExit(
            "[!] scrcpy.exe not found at: %s\n"
            "    Download scrcpy-win64 from https://github.com/Genymobile/scrcpy/releases\n"
            "    and extract it into the 'scrcpy' folder." % SCRCPY_EXE
        )

    adb = Adb(find_adb())
    banner("Phone-Link  -  scrcpy " + scrcpy_version())
    say("  adb   : %s" % adb.exe)
    adb("start-server", timeout=40)

    serial = connect(args, adb)

    # Build the scrcpy command line.
    cmd: list[str] = [
        str(SCRCPY_EXE),
        "--serial", serial,
        "--max-fps=%s" % args.max_fps,
        "--window-title=%s" % args.window_title,
    ]
    if args.stay_awake:
        cmd.append("--stay-awake")
    if args.screen_off:
        cmd.append("--turn-screen-off")
    if args.extra:
        cmd.extend(args.extra.split())

    banner("Starting scrcpy")
    say("  device : %s" % serial)
    say("  command: %s" % " ".join(cmd))
    say()
    say("  Clipboard: device -> PC always (scrcpy default)")
    if args.clip_push:
        say("             PC -> phone immediately on every copy "
            "(Ctrl+C here = tap Paste there)")
        if args.defer_while_typing:
            say("             deferred while an editor looks focused "
                "(--defer-while-typing)")
    else:
        say("             PC -> phone only on Ctrl+V inside the window")
    say("  Alt+O  = toggle phone screen on/off    Ctrl+H = home")
    say("  Ctrl+P = power button                  Ctrl+Q = quit")
    say()

    env = os.environ.copy()
    env["ADB"] = str(adb.exe)  # keep scrcpy on the very same adb

    try:
        proc = subprocess.Popen(cmd, env=env)
    except KeyboardInterrupt:
        return 0

    stop = threading.Event()
    if args.clip_push:
        ClipboardPusher(adb, serial, proc.pid, stop,
                        defer_while_typing=args.defer_while_typing).start()

    try:
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        return 0
    finally:
        stop.set()


def scrcpy_version() -> str:
    rc, out = run([str(SCRCPY_EXE), "--version"], timeout=20)
    if rc == 0 and out:
        return out.strip().splitlines()[0].replace("scrcpy ", "v").split("<")[0].strip()
    return ""


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
