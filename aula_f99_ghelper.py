"""
AULA F99 Pro (Wired USB + 2.4GHz Wireless) & Logitech G102 G-Helper Audio Visualizer
------------------------------------------------------------------------------------
Syncs a single-color G-Helper AudioSpectrum (DominantColor) to:
  - AULA F99 Pro (Auto-detects & hot-switches Wired USB 0x258A:0x010C via 0x08 RAM
    stream at 30 FPS with volatile RAM lightbar bass-speed modulation buf[7]=1..6,
    OR 2.4GHz wireless dongle 0x3554:0xFA09 via 0x88 at RF-safe 20 FPS with
    cooldown-gated sub=0x4 lightbar boost)
  - Logitech G102 LIGHTSYNC (0x046D:0xC092 via HID++ 2.0 feature 0x8071)

Global Hotkeys: Ctrl+Alt+Shift+F12 AND native Calc key (VK_LAUNCH_APP2)
  - Toggle ON : Stream live G-Helper AudioSpectrum
  - Toggle OFF: Static white (255, 255, 255), close HID handles, pause audio (~0% CPU)
"""

from __future__ import annotations

import argparse
import colorsys
import ctypes
import ctypes.wintypes as wt
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import sys
import threading
import time
from typing import List, Optional, Tuple

import hid
import numpy as np

LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aula_f99_ghelper.log")
_handler = RotatingFileHandler(LOG_PATH, maxBytes=256 * 1024, backupCount=1, encoding="utf-8")
_handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s"))
log = logging.getLogger("aula_f99_ghelper")
log.setLevel(logging.INFO)
log.addHandler(_handler)

# ---------------------------------------------------------------------------
# Hardware & Protocol Constants
# ---------------------------------------------------------------------------
# AULA F99 Pro — Wired USB (520-byte Report ID 0x06, RAM-only cmd 0x08)
WIRED_VID = 0x258A
WIRED_PID = 0x010C
WIRED_USAGE_PAGE = 0xFF00
WIRED_REPORT_ID = 0x06
WIRED_CMD_LIVE_RGB = 0x08
WIRED_MAX_FPS = 30.0
WIRED_RGB_THRESHOLD = 2

# AULA F99 Pro — 2.4GHz Wireless Dongle (20-byte Report ID 0x13, cmd 0x88)
DONGLE_VID = 0x3554
DONGLE_PID = 0xFA09
VENDOR_USAGE_PAGE = 0xFF02
REPORT_ID = 0x13
CMD_LIVE_RGB = 0x88
CHUNK_PAYLOAD_SIZE = 14
INTER_PACKET_DELAY_S = 0.004  # 4.0 ms/chunk (~28 ms/frame; leaves 22 ms free RF airtime)
WIRELESS_MAX_FPS = 20.0
WIRELESS_RGB_THRESHOLD = 6
WIRELESS_BOOST_COOLDOWN_S = 0.25  # Prevent sub=0x4 from exceeding RF airtime budget

# Logitech G102 LIGHTSYNC (HID++ 2.0, RGB Effects feature 0x8071)
G102_VID = 0x046D
G102_PID = 0xC092
G102_USAGE_PAGE = 0xFF00
G102_USAGE = 0x0002
G102_FALLBACK_RGB_FEATURE_IDX = 0x0E

# Per-channel LED color-balance (1.0, 1.0, 1.0 = exact un-tinted G-Helper RGB)
SPECTRUM_RGB_CALIBRATION = (1.0, 1.0, 1.0)

# Audio silence staleness timeout (WASAPI loopback stops callbacks on pause)
AUDIO_STALE_TIMEOUT_S = 0.12

# Whitelisted processes whose active audio triggers the visualizer (None = allow all apps)
WHITELISTED_PROCS: Optional[set[str]] = None

# Global Hotkeys: Ctrl + Alt + Shift + F12 AND native Calc key (VK_LAUNCH_APP2)
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_F12 = 0x7B
VK_LAUNCH_APP2 = 0xB7
WM_HOTKEY = 0x0312
HOTKEY_ID = 1
HOTKEY_ID_CALC = 2

# ---------------------------------------------------------------------------
# F99 Pro 99-Key LED Matrix Indices (extracted from F99Pro/KB.ini)
# ---------------------------------------------------------------------------
ALL_LED_INDICES: Tuple[int, ...] = (
    0, 12, 18, 24, 30, 36, 42, 48, 54, 60, 66, 72, 78,
    1, 7, 13, 19, 25, 31, 37, 43, 49, 55, 61, 67, 73, 79,
    84, 90, 91, 97, 103, 109,
    2, 8, 14, 20, 26, 32, 38, 44, 50, 56, 62, 68, 74, 80,
    96, 85, 92, 98, 104, 110,
    3, 9, 15, 21, 27, 33, 39, 45, 51, 57, 63, 69, 81,
    93, 99, 105,
    4, 10, 16, 22, 28, 34, 40, 46, 52, 58, 64, 82, 88,
    94, 100, 106,
    5, 11, 17, 35, 53, 59, 87, 83, 89, 95, 101, 107, 112, 86,
)
ALL_LED_BYTES = bytes(ALL_LED_INDICES)

GHELPER_CONFIG_PATH = os.path.join(os.environ.get("APPDATA", ""), "GHelper", "config.json")


def load_ghelper_settings() -> Tuple[Tuple[int, int, int], float, int, float]:
    """Read aura_color, audio_decay, aura_mode (26=Spectrum, 27=Pulse), and mtime from G-Helper."""
    base_rgb = (255, 255, 255)
    decay = 0.70
    aura_mode = 26
    mtime = 0.0
    try:
        mtime = os.path.getmtime(GHELPER_CONFIG_PATH)
        with open(GHELPER_CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        if "aura_color" in cfg:
            argb = int(cfg["aura_color"]) & 0xFFFFFFFF
            base_rgb = ((argb >> 16) & 0xFF, (argb >> 8) & 0xFF, argb & 0xFF)
        if "audio_decay" in cfg:
            decay = max(0.1, min(0.95, float(cfg["audio_decay"]) / 100.0))
        if "aura_mode" in cfg:
            aura_mode = int(cfg["aura_mode"])
    except Exception:
        pass
    return base_rgb, decay, aura_mode, mtime


def _path_contains(path, token: str) -> bool:
    if isinstance(path, bytes):
        return token.encode() in path
    return token in str(path)


# ---------------------------------------------------------------------------
# Live Windows Default Audio Endpoint ID (bypasses PortAudio's cached list)
# ---------------------------------------------------------------------------
def get_default_render_endpoint_id() -> Optional[str]:
    """Query Windows Core Audio directly for the current default output device ID."""
    try:
        from pycaw.pycaw import AudioUtilities

        speakers = AudioUtilities.GetSpeakers()
        return getattr(speakers, "id", None)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# AULA F99 Pro Dual-Mode Transport (Wired USB 0x08 + 2.4GHz Wireless 0x88)
# ---------------------------------------------------------------------------
def _find_wired_path() -> Optional[bytes]:
    """Locate the 520-byte Feature Report collection (Col06) on wired F99 Pro."""
    fallback = None
    for d in hid.enumerate(WIRED_VID, WIRED_PID):
        if d.get("usage_page") == WIRED_USAGE_PAGE:
            p = d["path"]
            if _path_contains(p, "Col06"):
                return p
            fallback = p
    return fallback


def _find_dongle_path() -> Optional[bytes]:
    """Locate the 20-byte Output Report interface (UP 0xFF02) on the 2.4GHz dongle."""
    for d in hid.enumerate(DONGLE_VID, DONGLE_PID):
        if d.get("usage_page", 0) == VENDOR_USAGE_PAGE:
            return d["path"]
    for d in hid.enumerate(DONGLE_VID, DONGLE_PID):
        if d.get("usage_page", 0) >= 0xFF00:
            return d["path"]
    return None


class AulaF99Keyboard:
    """Auto-detects & hot-switches Wired USB (30 FPS) and 2.4GHz Wireless (20 FPS)."""

    def __init__(self) -> None:
        self._dev: Optional[hid.device] = None
        self.mode: Optional[str] = None  # "wired" or "wireless"
        self._last_state: Optional[Tuple[int, int, int, int]] = None  # (r, g, b, lb_speed)
        self._last_boost_ts = 0.0
        self._wired_buf = bytearray(520)
        self._wired_buf[0] = WIRED_REPORT_ID
        self._wired_buf[1] = WIRED_CMD_LIVE_RGB
        self._wired_buf[4] = 0x01
        self._wired_buf[6] = 0x7A
        self._wired_buf[7] = 0x01

    @property
    def frame_interval_s(self) -> float:
        return 1.0 / (WIRED_MAX_FPS if self.mode == "wired" else WIRELESS_MAX_FPS)

    def open(self) -> bool:
        if self._dev is not None:
            return True

        wired_path = _find_wired_path()
        if wired_path is not None:
            try:
                dev = hid.device()
                dev.open_path(wired_path)
                self._dev = dev
                self.mode = "wired"
                self._last_state = None
                log.info("Connected to AULA F99 Pro (Wired USB 0x258A:0x010C)")
                return True
            except Exception as exc:
                log.warning("Failed opening wired F99 Pro: %s", exc)

        dongle_path = _find_dongle_path()
        if dongle_path is not None:
            try:
                dev = hid.device()
                dev.open_path(dongle_path)
                dev.set_nonblocking(True)
                self._dev = dev
                self.mode = "wireless"
                self._last_state = None
                log.info("Connected to AULA F99 Pro (2.4GHz Wireless 0x3554:0xFA09)")
                return True
            except Exception as exc:
                log.warning("Failed opening 2.4GHz dongle: %s", exc)

        return False

    def check_wired_hotswitch(self) -> bool:
        """If currently wireless and USB-C cable is plugged in, hot-switch to wired."""
        if self.mode == "wireless" and _find_wired_path() is not None:
            log.info("Wired USB-C detected — hot-switching from 2.4GHz to Wired mode.")
            self.close()
            return self.open()
        return False

    def close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
            self._dev = None
            self.mode = None
            self._last_state = None

    def _write_checked(self, pkt: List[int]) -> None:
        assert self._dev is not None
        res = self._dev.write(pkt)
        if res < 0:
            self.close()
            raise OSError(f"HID write failed (returned {res})")

    def _send_wireless_0x88(self, payload: bytes) -> None:
        assert self._dev is not None
        total_chunks = max(1, (len(payload) + CHUNK_PAYLOAD_SIZE - 1) // CHUNK_PAYLOAD_SIZE)
        for pkt_idx in range(total_chunks):
            chunk = payload[pkt_idx * CHUNK_PAYLOAD_SIZE : (pkt_idx + 1) * CHUNK_PAYLOAD_SIZE]
            length = len(chunk)
            header = [REPORT_ID, CMD_LIVE_RGB, total_chunks, pkt_idx, 0x10 | length]
            body = list(chunk) + [0x00] * (CHUNK_PAYLOAD_SIZE - length)
            pkt = header + body
            pkt.append(sum(pkt) & 0xFF)
            self._write_checked(pkt)
            if pkt_idx < total_chunks - 1:
                time.sleep(INTER_PACKET_DELAY_S)
        try:
            while self._dev.read(20):
                pass
        except Exception:
            pass

    def _send_wired_0x08(self, r: int, g: int, b: int, lb_speed: int) -> None:
        """Send 520-byte RAM-only live RGB frame; buf[7] (1..6) modulates lightbar pulse speed."""
        assert self._dev is not None
        buf = self._wired_buf
        buf[6] = 0x7A
        buf[7] = max(1, min(6, lb_speed))
        buf[8:386] = bytes((r, g, b)) * 126
        res = self._dev.send_feature_report(bytes(buf))
        if res < 0:
            self.close()
            raise OSError(f"HID send_feature_report failed (returned {res})")

    def send_solid(
        self,
        rgb: Tuple[int, int, int],
        lightbar_speed: int = 1,
        force: bool = False,
    ) -> None:
        """Send uniform color (+ lightbar bass boost), checking hidapi -1 errors."""
        if self._dev is None and not self.open():
            return

        r = max(0, min(255, int(rgb[0])))
        g = max(0, min(255, int(rgb[1])))
        b = max(0, min(255, int(rgb[2])))
        # In wireless mode only binary boost (4 vs 1) is meaningful, preventing useless 1<->2 frames
        if self.mode == "wired":
            lb = max(1, min(6, int(lightbar_speed)))
        else:
            lb = 4 if (lightbar_speed >= 4 and (r, g, b) != (0, 0, 0)) else 1

        state = (r, g, b, lb)
        threshold = WIRED_RGB_THRESHOLD if self.mode == "wired" else WIRELESS_RGB_THRESHOLD
        if not force and self._last_state is not None:
            lr, lg, lb_c, l_spd = self._last_state
            if state == self._last_state:
                return
            if (
                lb == l_spd
                and (r, g, b) != (0, 0, 0)
                and (abs(r - lr) + abs(g - lg) + abs(b - lb_c) < threshold)
            ):
                return

        if self.mode == "wired":
            self._send_wired_0x08(r, g, b, lb)
        else:
            now = time.monotonic()
            if lb >= 4 and (now - self._last_boost_ts >= WIRELESS_BOOST_COOLDOWN_S):
                pkt = [REPORT_ID, CMD_LIVE_RGB, 0x01, 0x00, 0x45, r, g, b, 0x01, ALL_LED_INDICES[0]] + [0x00] * 9
                pkt.append(sum(pkt) & 0xFF)
                self._write_checked(pkt)
                self._last_boost_ts = now
                time.sleep(INTER_PACKET_DELAY_S)
            if (r, g, b) == (0, 0, 0):
                payload = bytes((0, 0, 0, 1, ALL_LED_INDICES[0]))
            else:
                payload = bytes((r, g, b, len(ALL_LED_INDICES))) + ALL_LED_BYTES
            self._send_wireless_0x88(payload)

        self._last_state = state


# ---------------------------------------------------------------------------
# Logitech G102 LIGHTSYNC Transport (0x046D:0xC092, HID++ 2.0 Feature 0x8071)
# ---------------------------------------------------------------------------
class LogitechG102:
    """Drives the Logitech G102 LIGHTSYNC in a single 20-byte HID++ 2.0 packet (<1 ms)."""

    def __init__(self) -> None:
        self._dev: Optional[hid.device] = None
        self._feat_idx: int = G102_FALLBACK_RGB_FEATURE_IDX
        self._last_rgb: Optional[Tuple[int, int, int]] = None

    def _query_rgb_feature_index(self, dev: hid.device) -> int:
        """Query HID++ 2.0 Root (0x0000) for RGB Effects feature 0x8071."""
        try:
            dev.set_nonblocking(False)
            while dev.read(20, timeout_ms=10):
                pass
            pkt = [0x11, 0xFF, 0x00, 0x0A, 0x80, 0x71] + [0x00] * 14
            if dev.write(pkt) >= 0:
                rx = dev.read(20, timeout_ms=150)
                if len(rx) >= 5 and rx[0] == 0x11 and rx[2] == 0x00 and rx[4] != 0:
                    return int(rx[4])
        except Exception:
            pass
        finally:
            try:
                dev.set_nonblocking(True)
            except Exception:
                pass
        return G102_FALLBACK_RGB_FEATURE_IDX

    def open(self) -> bool:
        if self._dev is not None:
            return True
        path = None
        for d in hid.enumerate(G102_VID, G102_PID):
            if d.get("usage_page") == G102_USAGE_PAGE and d.get("usage") == G102_USAGE:
                path = d["path"]
                break
        if path is None:
            return False
        try:
            dev = hid.device()
            dev.open_path(path)
            self._feat_idx = self._query_rgb_feature_index(dev)
            dev.set_nonblocking(True)
            self._dev = dev
            self._last_rgb = None
            return True
        except Exception:
            return False

    def close(self) -> None:
        if self._dev is not None:
            try:
                self._dev.close()
            except Exception:
                pass
            self._dev = None
            self._last_rgb = None

    def send_solid(self, rgb: Tuple[int, int, int], force: bool = False) -> None:
        r = max(0, min(255, int(rgb[0])))
        g = max(0, min(255, int(rgb[1])))
        b = max(0, min(255, int(rgb[2])))
        color = (r, g, b)
        if not force and color == self._last_rgb:
            return
        if self._dev is None and not self.open():
            return
        assert self._dev is not None
        pkt = [0x11, 0xFF, self._feat_idx, 0x1A, 0x00, 0x01, r, g, b] + [0x00] * 11
        try:
            res = self._dev.write(pkt)
            if res < 0:
                self.close()
                return
            self._last_rgb = color
            while self._dev.read(20):
                pass
        except Exception:
            self.close()


# ---------------------------------------------------------------------------
# G-Helper Single-Zone AudioSpectrum Math + Bass-Drop Lightbar Speed Envelope
# ---------------------------------------------------------------------------
class GHelperSingleZoneSpectrum:
    """
    Ports G-Helper's exact single-zone AudioSpectrum (ASUS TUF A15 1:1 sync)
    plus a warmup-gated sub-bass detector (40-140 Hz) for lightbar bass boosts.
    """

    BANDS = 8
    FFT_SIZE = 2048
    BASS_WARMUP_FRAMES = 20
    BASS_FLOOR = 0.015  # Prevents quiet chimes/noise from falsely triggering max speed

    def __init__(
        self,
        sample_rate: int = 48000,
        base_color: Tuple[int, int, int] = (255, 255, 255),
        decay: float = 0.70,
        aura_mode: int = 26,
    ) -> None:
        self.sample_rate = sample_rate
        self.base_color = base_color
        self.base_hue, _, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in base_color))
        self.decay = decay
        self.aura_mode = aura_mode

        self.gh_samples = max(16, sample_rate // 1000)
        self.gh_fft_size = 1 << (self.gh_samples - 1).bit_length()

        self.bass_window = np.hanning(self.FFT_SIZE).astype(np.float32)
        freqs = np.fft.rfftfreq(self.FFT_SIZE, d=1.0 / sample_rate)
        self.bass_mask = (freqs >= 40.0) & (freqs <= 140.0)
        self.bass_maxes: List[float] = []
        self.bass_env = 0.0

        self.bars = np.zeros(self.BANDS, dtype=np.float64)
        self.maxes: List[float] = []
        self.scale = 1.0
        self.envelope = 0.0
        self.smoothed_hue = self.base_hue
        self._last_time = time.monotonic()

    def update_settings(self, base_color: Tuple[int, int, int], decay: float, aura_mode: int) -> None:
        self.base_color = base_color
        self.base_hue, _, _ = colorsys.rgb_to_hsv(*(c / 255.0 for c in base_color))
        self.decay = decay
        self.aura_mode = aura_mode

    def process(self, samples: np.ndarray) -> Tuple[Tuple[int, int, int], int]:
        """Return ((R, G, B), lightbar_speed_1_to_6)."""
        now = time.monotonic()
        dt = max(0.005, min(0.2, now - self._last_time))
        self._last_time = now

        # 1. Exact G-Helper 64-pt linear FFT (bins 0..7)
        padded = np.zeros(self.gh_fft_size, dtype=np.float64)
        tail = samples[-self.gh_samples :]
        padded[: len(tail)] = tail
        mag = np.abs(np.fft.rfft(padded)) / self.gh_fft_size
        mag[1:-1] *= 2.0

        peak = 0.0
        for i in range(self.BANDS):
            val = float(np.sqrt(mag[i] * 10000.0))
            self.bars[i] = val
            if val > peak:
                peak = val

        if peak > 0.2:
            self.maxes.append(peak)
            if len(self.maxes) > 100:
                self.maxes.pop(0)
            sorted_maxes = sorted(self.maxes, reverse=True)
            self.scale = max(1.0, sorted_maxes[len(sorted_maxes) // 10])

        step_decay = self.decay ** (dt / 0.05)
        self.envelope = max(self.envelope * step_decay, peak if peak > 0.2 else 0.0)
        brightness = min(1.0, self.envelope / self.scale)
        curved_v = brightness * brightness * brightness

        cr, cg, cb = SPECTRUM_RGB_CALIBRATION
        if self.aura_mode == 27:
            # G-Helper AuraMode.AUDIOPULSE: pulse exact aura_color by curvedBrightness
            br, bg, bb = self.base_color
            rgb = (int(br * curved_v * cr), int(bg * curved_v * cg), int(bb * curved_v * cb))
        else:
            if peak > self.scale * 0.3:
                dominant = 1
                dominant_weighted = self.bars[1]
                for i in range(2, self.BANDS):
                    w = self.bars[i] * (1.0 + (i - 1) * 0.15)
                    if w > dominant_weighted:
                        dominant_weighted = w
                        dominant = i
                target_hue = (self.base_hue + (dominant - 1) / (self.BANDS - 2) * (2.0 / 3.0)) % 1.0
                keep = 0.6 ** (dt / 0.05)
                if self.base_hue <= 0.05:
                    self.smoothed_hue = self.smoothed_hue * keep + target_hue * (1.0 - keep)
                else:
                    diff = (target_hue - self.smoothed_hue + 0.5) % 1.0 - 0.5
                    self.smoothed_hue = (self.smoothed_hue + diff * (1.0 - keep)) % 1.0

            r, g, b = colorsys.hsv_to_rgb(self.smoothed_hue % 1.0, 1.0, curved_v)
            rgb = (int(r * 255 * cr), int(g * 255 * cg), int(b * 255 * cb))

        # 2. Warmup- & floor-gated sub-bass (40-140 Hz) punch detector -> lightbar speed 1..6
        lb_speed = 1
        if len(samples) >= self.FFT_SIZE and peak > 0.01:
            bass_spec = np.abs(np.fft.rfft(samples[-self.FFT_SIZE :] * self.bass_window)) / (self.FFT_SIZE / 2.0)
            bass_val = float(np.mean(bass_spec[self.bass_mask]))
            self.bass_maxes.append(bass_val)
            if len(self.bass_maxes) > 120:
                self.bass_maxes.pop(0)
            bass_scale = max(
                self.BASS_FLOOR,
                sorted(self.bass_maxes, reverse=True)[len(self.bass_maxes) // 10],
            )
            self.bass_env = max(self.bass_env * (0.65 ** (dt / 0.05)), bass_val)
            if len(self.bass_maxes) >= self.BASS_WARMUP_FRAMES and self.bass_env > self.BASS_FLOOR:
                bass_ratio = min(1.0, self.bass_env / bass_scale)
                if bass_ratio >= 0.85:
                    lb_speed = 6
                elif bass_ratio >= 0.72:
                    lb_speed = 4
                elif bass_ratio >= 0.58:
                    lb_speed = 2
        else:
            self.bass_env *= 0.65 ** (dt / 0.05)

        return rgb, lb_speed


# ---------------------------------------------------------------------------
# Background pycaw Whitelist Poller (only started if WHITELISTED_PROCS is set)
# ---------------------------------------------------------------------------
def is_whitelisted_audio_playing() -> bool:
    if WHITELISTED_PROCS is None:
        return True
    from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

    sessions = AudioUtilities.GetAllSessions()
    for session in sessions:
        proc = session.Process
        if proc is None:
            continue
        try:
            name = proc.name().lower()
        except Exception:
            continue
        if name not in WHITELISTED_PROCS:
            continue
        try:
            meter = session._ctl.QueryInterface(IAudioMeterInformation)
            if meter.GetPeakValue() > 1e-4:
                return True
        except Exception:
            continue
    return False


def _find_loopback_device(pa, wasapi_info) -> Optional[dict]:
    """Robustly locate the WASAPI loopback device matching the default output."""
    default_out = pa.get_device_info_by_index(wasapi_info["defaultOutputDevice"])
    if default_out.get("isLoopbackDevice") and int(default_out.get("maxInputChannels", 0)) > 0:
        return default_out

    target_name = default_out["name"]
    exact_target = f"{target_name} [Loopback]"
    fallback = None
    for lb in pa.get_loopback_device_info_generator():
        if int(lb.get("maxInputChannels", 0)) <= 0:
            continue
        if lb["name"] == exact_target:
            return lb
        if target_name in lb["name"] and fallback is None:
            fallback = lb
    return fallback


class VisualizerWorker:
    """Thread-safe, callback-driven WASAPI loopback + live endpoint/USB-C hot-switch."""

    def __init__(self, kb: AulaF99Keyboard, mouse: LogitechG102) -> None:
        self.kb = kb
        self.mouse = mouse
        self._io_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._render_thread: Optional[threading.Thread] = None
        self._policy_thread: Optional[threading.Thread] = None
        self._whitelist_active = True

    @property
    def is_running(self) -> bool:
        return self._render_thread is not None and self._render_thread.is_alive()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._whitelist_active = WHITELISTED_PROCS is None
        self._render_thread = threading.Thread(target=self._run_audio_and_hid, daemon=True)
        if WHITELISTED_PROCS is not None:
            self._policy_thread = threading.Thread(target=self._poll_whitelist, daemon=True)
            self._policy_thread.start()
        self._render_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._render_thread is not None:
            self._render_thread.join(timeout=3.0)
            if not self._render_thread.is_alive():
                self._render_thread = None
        if self._policy_thread is not None:
            self._policy_thread.join(timeout=1.0)
            if not self._policy_thread.is_alive():
                self._policy_thread = None

        with self._io_lock:
            try:
                if self.mouse.open():
                    self.mouse.send_solid((255, 255, 255), force=True)
                    self.mouse.close()
            except Exception as exc:
                log.warning("G102 restore on stop failed: %s", exc)
            try:
                if self.kb.open():
                    self.kb.send_solid((255, 255, 255), lightbar_speed=1, force=True)
                    self.kb.close()
            except Exception as exc:
                log.warning("F99 Pro restore on stop failed: %s", exc)

    def _poll_whitelist(self) -> None:
        import comtypes

        comtypes.CoInitialize()
        try:
            while not self._stop_event.is_set():
                try:
                    self._whitelist_active = is_whitelisted_audio_playing()
                except Exception:
                    self._whitelist_active = False
                self._stop_event.wait(0.05)
        finally:
            comtypes.CoUninitialize()

    def _run_audio_and_hid(self) -> None:
        import comtypes
        import pyaudiowpatch as pyaudio

        comtypes.CoInitialize()
        silence = np.zeros(GHelperSingleZoneSpectrum.FFT_SIZE, dtype=np.float32)

        try:
            while not self._stop_event.is_set():
                pa = None
                stream = None
                try:
                    with self._io_lock:
                        if not self.kb.open():
                            self._stop_event.wait(1.0)
                            continue

                    base_rgb, decay, aura_mode, cfg_mtime = load_ghelper_settings()
                    live_endpoint_id = get_default_render_endpoint_id()

                    pa = pyaudio.PyAudio()
                    wasapi_info = pa.get_host_api_info_by_type(pyaudio.paWASAPI)
                    loopback = _find_loopback_device(pa, wasapi_info)
                    if loopback is None:
                        log.warning("No WASAPI loopback device ready; retrying in 0.5s.")
                        self._stop_event.wait(0.5)
                        continue

                    sample_rate = int(loopback["defaultSampleRate"])
                    channels = int(loopback["maxInputChannels"])

                    ring = np.zeros(GHelperSingleZoneSpectrum.FFT_SIZE, dtype=np.float32)
                    ring_lock = threading.Lock()
                    last_cb_ts = [0.0]
                    spectrum = GHelperSingleZoneSpectrum(
                        sample_rate=sample_rate, base_color=base_rgb, decay=decay, aura_mode=aura_mode
                    )

                    def audio_callback(in_data, frame_count, time_info, status):
                        # Stereo/surround downmix so right-panned tracks & LFE aren't dropped
                        pcm = np.frombuffer(in_data, dtype=np.float32).reshape(-1, channels).mean(axis=1)
                        n = len(pcm)
                        with ring_lock:
                            if n >= len(ring):
                                ring[:] = pcm[-len(ring) :]
                            else:
                                ring[:-n] = ring[n:]
                                ring[-n:] = pcm
                            last_cb_ts[0] = time.monotonic()
                        return (None, pyaudio.paContinue)

                    stream = pa.open(
                        format=pyaudio.paFloat32,
                        channels=channels,
                        rate=sample_rate,
                        frames_per_buffer=128,
                        input=True,
                        input_device_index=loopback["index"],
                        stream_callback=audio_callback,
                    )
                    stream.start_stream()
                    log.info(
                        "Audio capture started on %r (%d Hz, %d ch) [F99 mode=%s]",
                        loopback["name"],
                        sample_rate,
                        channels,
                        self.kb.mode,
                    )

                    last_env_check = time.monotonic()
                    while not self._stop_event.is_set() and stream.is_active():
                        frame_start = time.monotonic()

                        # Periodically detect: (1) live Windows default output switch (BT/Speakers),
                        # (2) USB-C hot-plug while wireless, (3) G-Helper config.json changes
                        if frame_start - last_env_check >= 1.5:
                            last_env_check = frame_start
                            cur_ep = get_default_render_endpoint_id()
                            if cur_ep is not None and cur_ep != live_endpoint_id:
                                log.info("Default audio output changed -> reopening WASAPI loopback.")
                                break
                            with self._io_lock:
                                self.kb.check_wired_hotswitch()
                            new_rgb, new_decay, new_mode, new_mtime = load_ghelper_settings()
                            if new_mtime and new_mtime != cfg_mtime:
                                spectrum.update_settings(new_rgb, new_decay, new_mode)
                                cfg_mtime = new_mtime

                        if self._whitelist_active:
                            with ring_lock:
                                is_stale = (frame_start - last_cb_ts[0]) > AUDIO_STALE_TIMEOUT_S
                                snap = silence if is_stale else ring.copy()
                            rgb, lb_speed = spectrum.process(snap)
                        else:
                            rgb, lb_speed = spectrum.process(silence)

                        with self._io_lock:
                            self.mouse.send_solid(rgb)
                            try:
                                self.kb.send_solid(rgb, lightbar_speed=lb_speed)
                            except Exception as exc:
                                log.warning("F99 Pro I/O error (%s) -> reconnecting.", exc)
                                self.kb.close()
                                break

                        elapsed = time.monotonic() - frame_start
                        sleep_s = self.kb.frame_interval_s - elapsed
                        if sleep_s > 0:
                            self._stop_event.wait(sleep_s)
                except Exception as exc:
                    log.exception("Audio/HID loop error: %s", exc)
                    self._stop_event.wait(0.5)
                finally:
                    if stream is not None:
                        try:
                            stream.stop_stream()
                            stream.close()
                        except Exception:
                            pass
                    if pa is not None:
                        try:
                            pa.terminate()
                        except Exception:
                            pass
        finally:
            comtypes.CoUninitialize()


# ---------------------------------------------------------------------------
# Test Pulse & Main Hotkey Loop
# ---------------------------------------------------------------------------
def run_test_pulse(duration_s: float = 2.0) -> None:
    """Run a 2-second rainbow pulse (auto-detecting wired/2.4GHz), then restore white."""
    kb = AulaF99Keyboard()
    if not kb.open():
        raise RuntimeError("AULA F99 Pro (wired 0x258A:0x010C or 2.4G 0x3554:0xFA09) not found.")
    try:
        start = time.monotonic()
        frames = 0
        interval = kb.frame_interval_s
        while True:
            t = time.monotonic() - start
            if t >= duration_s:
                break
            r, g, b = colorsys.hsv_to_rgb((t / duration_s) % 1.0, 1.0, 1.0)
            lb_spd = 4 if (int(t * 4) % 2 == 0) else 1
            kb.send_solid((int(r * 255), int(g * 255), int(b * 255)), lightbar_speed=lb_spd, force=True)
            frames += 1
            rem = (start + frames * interval) - time.monotonic()
            if rem > 0:
                time.sleep(rem)
        print(f"Test pulse ({kb.mode}): {frames} frames in {duration_s:.1f}s ({frames / duration_s:.1f} FPS)")
        kb.send_solid((255, 255, 255), lightbar_speed=1, force=True)
    finally:
        kb.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="AULA F99 Pro G-Helper Audio Spectrum")
    parser.add_argument("--test-pulse", action="store_true", help="Run a 2-second color pulse and exit")
    args = parser.parse_args()

    if args.test_pulse:
        run_test_pulse(2.0)
        return 0

    kernel32 = ctypes.windll.kernel32
    _mutex = kernel32.CreateMutexW(None, False, "Local\\AulaF99GHelperSingleton")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        return 0

    kb = AulaF99Keyboard()
    mouse = LogitechG102()
    worker = VisualizerWorker(kb, mouse)

    # Default state on startup: OFF (static white on F99 Pro & G102, HID handles closed, audio paused)
    try:
        if mouse.open():
            mouse.send_solid((255, 255, 255), force=True)
            mouse.close()
    except Exception as exc:
        log.warning("G102 startup static-white failed: %s", exc)
    try:
        if kb.open():
            kb.send_solid((255, 255, 255), lightbar_speed=1, force=True)
            kb.close()
    except Exception as exc:
        log.warning("F99 Pro startup static-white failed: %s", exc)

    user32 = ctypes.windll.user32
    if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_NOREPEAT, VK_F12):
        log.error("Failed to register global hotkey Ctrl+Alt+Shift+F12 (err=%s)", ctypes.GetLastError())
        raise RuntimeError("Failed to register global hotkey Ctrl+Alt+Shift+F12.")

    calc_registered = bool(user32.RegisterHotKey(None, HOTKEY_ID_CALC, MOD_NOREPEAT, VK_LAUNCH_APP2))
    log.info(
        "Started and listening for Ctrl+Alt+Shift+F12%s (default OFF, static white).",
        " + native Calc key" if calc_registered else "",
    )
    msg = wt.MSG()
    last_toggle = 0.0
    try:
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and msg.wParam in (HOTKEY_ID, HOTKEY_ID_CALC):
                now = time.monotonic()
                if now - last_toggle < 0.4:
                    continue
                last_toggle = now
                if worker.is_running:
                    log.info("Hotkey pressed -> OFF (static white)")
                    worker.stop()
                else:
                    log.info("Hotkey pressed -> ON (live spectrum)")
                    worker.start()
    finally:
        worker.stop()
        user32.UnregisterHotKey(None, HOTKEY_ID)
        if calc_registered:
            user32.UnregisterHotKey(None, HOTKEY_ID_CALC)
    return 0


if __name__ == "__main__":
    sys.exit(main())
