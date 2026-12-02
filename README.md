# scrcpy-phone-link

**A zero-hassle, open-source replacement for Microsoft Phone Link — mirror your Android phone on Windows at up to 120 FPS with clipboard sync that actually works both ways.**

![Python](https://img.shields.io/badge/python-3.8%2B-blue?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D4?logo=windows&logoColor=white)
![scrcpy](https://img.shields.io/badge/scrcpy-v5%2B-6f42c1)
![License](https://img.shields.io/badge/license-MIT-green)

---

## Why use this over Microsoft Phone Link?

| | Microsoft Phone Link | **scrcpy-phone-link** |
|---|---|---|
| **Frame rate** | Compressed stream, heavily capped | **Up to 120 FPS**, hardware-decoded (D3D11VA) |
| **Latency** | Noticeable input lag | **Near-zero** — direct H.264/H.265 video stream |
| **PC → Android clipboard** | Only inside supported apps | **Automatic on every `Ctrl+C`** — no keystroke needed |
| **Clipboard focus stealing** | — | **Never steals your PC focus** (posts to scrcpy, doesn't activate it) |
| **Clipboard while you're typing** | Can clobber input | Immediate by default; optional **`--defer-while-typing`** queue holds the push until the field loses focus |
| **Background bloat** | Persistent service + companion apps | **Zero** — one process that exits when you close the window |
| **Screen-off mode** | ✗ | ✓ **`Alt+O`** — mirror with the phone's own screen dark (privacy + battery) |
| **Connection recovery** | Sometimes needs manual repair | **Auto-reconnects**, survives port changes and reboots |
| **Open source / telemetry** | Proprietary, telemetry | **MIT, no telemetry, no network calls** |

---

## Features

- **One-click launch** — double-click a `.bat`, no terminals or IP addresses.
- **Smart auto-reconnect** — if the wireless ADB link drops, it finds the phone again on its own: cached endpoint → stable `:5555` → `adb mdns services`. If Wireless Debugging was switched off, it prints what to tap and keeps retrying.
- **Automatic PC → phone clipboard** — copy text on Windows and it is already on your phone's clipboard, ready for a long-press **Paste**. No `Ctrl+V` on the PC required.
- **Immediate by default, guard optional** — the push fires the instant you copy. If you would rather never risk pasting into a live phone text field, `--defer-while-typing` queues it until the field loses focus.
- **Two-way clipboard** — copying on the phone still lands in your Windows clipboard.
- **High refresh rate** — drives the mirror at up to 120 FPS on capable devices.
- **Stay awake / screen-off** — configurable, toggled live with `Alt+O`.

---

## Requirements

- **Windows 10 / 11**
- **Python 3.8+** (the launcher auto-detects `py -3`, `python`, or a standard install path)
- **Android 11+** with Wireless Debugging, on the **same Wi-Fi** as your PC
- **scrcpy v5+** — official release from [Genymobile/scrcpy](https://github.com/Genymobile/scrcpy/releases) (tested with 5.0.1)

---

## Quick Start

**1. Enable Wireless Debugging and fix the port**

On the phone: *Settings → System → Developer options → Wireless debugging → On*.

Then, once, from a PC with the phone connected (USB or already paired):

```bat
adb tcpip 5555
```

This makes the phone listen on the stable legacy port `5555`, which is what allows reconnects without hunting for a new random port each time.

**2. Drop in scrcpy**

Download `scrcpy-win64-vX.Y.Z.zip` from the [scrcpy releases page](https://github.com/Genymobile/scrcpy/releases) and extract it so the folder looks like this:

```
scrcpy-phone-link/
├── Launch-Phone.bat
├── Phone-Link.py
├── README.md
├── LICENSE
└── scrcpy/
    ├── scrcpy.exe
    ├── adb.exe
    └── ...
```

**3. Run it**

```bat
Launch-Phone.bat
```

That's it. It connects, launches scrcpy, and starts the clipboard watcher.

> **Optional — desktop shortcut.** Create one that runs *minimized* so no console window sits in your way:
>
> ```powershell
> $ws = New-Object -ComObject WScript.Shell
> $lnk = $ws.CreateShortcut("$([Environment]::GetFolderPath('Desktop'))\Phone Link.lnk")
> $lnk.TargetPath = "$PWD\Launch-Phone.bat"
> $lnk.WorkingDirectory = "$PWD"
> $lnk.WindowStyle = 7   # minimized
> $lnk.IconLocation = "$PWD\scrcpy\scrcpy.exe,0"
> $lnk.Save()
> ```

---

## Keyboard shortcuts

The scrcpy modifier key is **Alt** by default.

| Shortcut | Action |
|---|---|
| `Alt+O` | **Turn the phone's screen off** (mirroring continues) |
| `Alt+F` | Fullscreen / exit fullscreen |
| `Alt+H` | Home · `Alt+B` Back · `Alt+S` App switch |
| `Alt+P` | Power button |
| `Alt+G` | Resize to 1:1 · `Alt+W` fit to window |
| `Alt+V` | Paste PC clipboard into the phone |
| `Alt+Shift+V` | Type the PC clipboard as key events |
| **Drag & drop** | Drop an **APK** → installs it · drop **any other file** → pushed to the phone |
| `Alt+Q` | Quit |

---

## Command-line flags

Pass them to the batch file (or directly to `Phone-Link.py`):

| Flag | Description |
|---|---|
| `--screen-off` | Blank the phone's own screen on launch (toggle later with `Alt+O`) |
| `--defer-while-typing` | Hold clipboard pushes while the phone reports a text editor. Restores the safe-queue behaviour, but note that ColorOS 16 keeps that state alive and can stall sync. |
| `--no-clipboard-push` | Disable automatic PC → phone clipboard entirely (scrcpy default behaviour only) |
| `--host <ip>` | Pin the phone's IP instead of using the cached one |
| `--max-fps <n>` | Frame-rate cap (default `120`) |
| `--window-title <text>` | Title bar text for the mirror window |
| `--no-stay-awake` | Do not keep the phone awake |
| `--no-retry` | Fail fast instead of waiting for the phone to come back |
| `--extra "<args>"` | Extra arguments passed straight through to scrcpy |

Examples:

```bat
Launch-Phone.bat --screen-off
Launch-Phone.bat --host 192.168.1.50
Launch-Phone.bat --max-fps 60 --no-clipboard-push
```

---

## How the PC → phone clipboard sync works

This is the part scrcpy doesn't do out of the box, so it's worth explaining.

scrcpy 5.x has **no continuous PC → device clipboard mode** and **no clipboard-only operation**. Its only clipboard flag is `--no-clipboard-autosync` (an off switch), and the documented behaviour is that the PC clipboard is written to the device *"before injecting Ctrl+V"* — so it only happens when you press `Ctrl+V` inside the scrcpy window. `adb shell cmd clipboard` has no handler on Android 16 either, so ADB can't set the Android clipboard directly.

This launcher closes the gap:

1. It polls `GetClipboardSequenceNumber()` every 400 ms — cheap, no global hooks.
2. On change it reads the text and posts a synthetic `Ctrl+V` **directly to scrcpy's window via `PostMessage`**. Because the window is *not activated*, **your focus is never stolen** while you're copying in an editor or browser. This was verified on hardware with scrcpy deliberately in the background — SDL3 still processes the posted key event.
3. The push is **immediate** — no waiting, no gate. Optional hardening: `--defer-while-typing` asks the phone for a live text-input connection (`dumpsys input_method` → `mServedInputConnection`) and holds the push until it clears.

> **Why the guard is opt-in:** an earlier build gated every push on `mServedInputConnection`. On ColorOS 16 that connection stays alive even when nothing is being edited, so the gate reported "typing" almost permanently and the sync silently never fired. The default was flipped after testing real devices — trusting that signal is worse than the small risk it was guarding against.

Net result: **copy on the PC, then long-press → Paste on the phone, and the text is already there.**

---

## Troubleshooting

| Symptom | Fix |
|---|---|
| "Phone not reachable" loop | Turn Wireless Debugging back on (Quick Settings tile) and make sure both devices are on the same Wi-Fi. It retries automatically. |
| Works over USB but not Wi-Fi | Run `adb tcpip 5555` again — a phone reboot clears the legacy TCP listener. |
| Clipboard stops syncing | Check the taskbar/link log for `[clipboard] pushed …`. If nothing appears, scrcpy must be running (this launcher starts it). |
| Text appears in the phone while typing | Expected by default — scrcpy's `Ctrl+V` also injects a PASTE. Add `--defer-while-typing` to hold pushes while an editor looks focused. |
| `scrcpy.exe not found` | Extract the official zip so `scrcpy\scrcpy.exe` sits next to `Phone-Link.py`. |

---

## Notes & limitations

- Wireless Debugging ports are random; the stable `:5555` listener is what makes reconnects painless. After a **phone reboot** it is gone, and the launcher falls back to the cached port or mDNS discovery automatically.
- The clipboard watcher rides scrcpy's `Ctrl+V` handler, so scrcpy must be running for pushes to happen.
- Tested on Windows 10 10.0.26300 with Python 3.12 and scrcpy 5.0.1.
- No telemetry, no analytics, no network access beyond the local ADB connection.

---

## Uninstall

Delete the folder and the desktop shortcut. Nothing is written to the registry, and your phone is untouched (except the `adb tcpip 5555` setting, which a reboot clears).

---

## Credits & license

Built on [scrcpy](https://github.com/Genymobile/scrcpy) by Genymobile and contributors — this project is a thin, opinionated launcher around it and does not bundle or modify scrcpy itself.

Released under the [MIT License](LICENSE).
