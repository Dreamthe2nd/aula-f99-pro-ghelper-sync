# AULA F99 Pro + Logitech G102 — G-Helper Audio Spectrum Sync

Lightweight Windows 11 background Python daemon that syncs **G-Helper's** single-zone `AudioSpectrum` (`DominantColor`) visualizer from an ASUS laptop (e.g., TUF Gaming A15) to:
- **AULA F99 Pro** — auto-detects and hot-switches between **Wired USB (`0x258A:0x010C`)** at **30 FPS** *and* **2.4GHz Wireless (`0x3554:0xFA09`)** at RF-safe **20 FPS** using volatile RAM-only RGB streaming (zero flash wear).
- **Volatile RAM Lightbar Bass-Drop Reaction (Wired & 2.4GHz)** — dynamically accelerates the F99 Pro lightbar's onboard breathing/pulse animation on `40–140 Hz` bass drops with **zero flash wear** (`buf[7] = 1..6` wired; cooldown-gated 1-chunk `sub = 0x4` wireless boost).
- **Logitech G102 LIGHTSYNC (`0x046D:0xC092`)** — dynamically queries HID++ 2.0 feature `0x8071` and syncs in lockstep via a single 20-byte packet (`< 1 ms`).

> See **[LIGHTBAR_RESEARCH.md](LIGHTBAR_RESEARCH.md)** for full hardware-verified reverse-engineering notes on AULA F99 Pro wired `0x08` (`buf[7]` lightbar speed modulation), 2.4GHz `0x88` live RGB + `sub = 0x4` boost + `sub = 0x2` blackout, complete `0x05`/`0x40..0x4F` read command table, `0x0A` async wake/battery push, `UP=0xFF04` dongle Feature Report, and `OemDrv.exe` findings.

---

## Features
- **1:1 G-Helper Sync**: Ports G-Helper's exact `AudioVisualizer.cs` / `Aura.cs` single-zone `DominantColor` math (1 ms zero-padded 64-point linear FFT, bins `0..7`, rolling 90th-percentile dynamic scale, `0.70` decay envelope, `peak > Scale * 0.3` gate) and live-reloads `aura_color` + `audio_decay` from `%APPDATA%\GHelper\config.json`.
- **Dual-Mode Auto-Detect & USB-C Hot-Switch**:
  - **Wired USB (`0x258A:0x010C`, `Col06`)**: Single 520-byte `cmd = 0x08` Feature Report (< 2 ms) at **30 FPS** + live `40–140 Hz` bass-drop lightbar speed modulation (`buf[7] = 1..6`).
  - **2.4GHz Dongle (`0x3554:0xFA09`, `UP 0xFF02`)**: Volatile `Report ID 0x13` / `cmd = 0x88` streaming at **20 FPS** (`4.0 ms/chunk` RF-safe pacing + cooldown-gated `sub = 0x4` bass boost). Automatically hot-switches to wired mode when USB-C is plugged in.
- **Reliable Audio & Sleep/Pause Handling**:
  - Queries live Windows Core Audio default endpoint ID (bypassing PortAudio's cached device list) so **Speakers ↔ Bluetooth Headphones** switches automatically in both directions.
  - Detects WASAPI loopback callback staleness on pause/silence and smoothly decays to off instead of freezing on the last frame.
  - Warmup- and noise-floor-gated sub-bass detector prevents false bass spikes on quiet chimes or acoustic tracks.
- **Zero-Overhead Idle & Global Hotkey**:
  - Starts **OFF** by default (static white `(255, 255, 255)`, HID handles closed, WASAPI loopback stopped → ~0% idle CPU).
  - Toggle ON/OFF anytime with **`Ctrl+Alt+Shift+F12`** or the native **`Calc`** key (`VK_LAUNCH_APP2`).
  - Thread-safe I/O locking, `hidapi` `-1` disconnect detection, Win32 single-instance mutex, and rotating log file (`256 KB`).
- **Optional App Whitelist**: Set `WHITELISTED_PROCS = {"spotify.exe", "chrome.exe"}` in `aula_f99_ghelper.py` to filter with `pycaw` (default `None` reacts to all system audio).

---

## Setup (Windows 11)

```powershell
pip install -r requirements.txt
```

### Quick Hardware Test (2-Second Pulse)
```powershell
python aula_f99_ghelper.py --test-pulse
```

### Run Silently on Login (Task Scheduler + `pythonw.exe`)
```powershell
$scriptPath = (Resolve-Path ".\aula_f99_ghelper.py").Path
$pythonw = Join-Path (Split-Path (python -c "import sys; print(sys.executable)")) "pythonw.exe"
$action = New-ScheduledTaskAction -Execute $pythonw -Argument "`"$scriptPath`"" -WorkingDirectory (Split-Path $scriptPath)
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName "AulaF99GHelper" -Action $action -Trigger $trigger -Settings $settings -Force
Start-ScheduledTask -TaskName "AulaF99GHelper"
```

### Tips
- **Lightbar White Bass Pulse**: Press `Fn + RShift` until your lightbar is in **Breathing/Pulse** mode and `Fn + /` until it is **White** — bass drops automatically speed up/brighten the white pulse in volatile RAM on both Wired (`buf[7]`) and 2.4GHz (`sub = 0x4`).
- **Logitech G HUB**: Set your G102 lighting to **Fixed** (or **Off**) in G HUB so it doesn't overwrite live frames.

---

## Research Tools
- `diff_config.py` — Read-only live 128-byte config page (`0x44` / `0x84`) diff watcher with checksum validation and 2.4GHz `0x05` wake.
- `test_lightbar.py` — Interactive RAM-only (`cmd = 0x08`) wired lightbar tester (`b7`, `b2`, `b3`, `b6`).
- `test_wireless_lightbar.py` — Safe in-bounds RAM-only (`cmd = 0x88`) 2.4GHz wireless `sub`-nibble probe (`--sweep`, `--high-sub`, `--probe-sub4`).
