"""
Safe RAM-only 2.4GHz Wireless (0x3554:0xFA09, Report 0x13, cmd 0x88) Lightbar Probe
-----------------------------------------------------------------------------------
Strictly uses volatile cmd=0x88 (never writes flash 0x04).
Tests:
  - sub-nibble (byte[4] >> 4) values 0x1..0x6 (including 0x2 seen in keylux music captures)
  - remaining high LED indices 140..255

Run:
  python test_wireless_lightbar.py --sweep   (6-step visual sweep, keys 1..6 dim green)
  python test_wireless_lightbar.py           (interactive mode)
"""

import argparse
import sys
import time
import hid

sys.path.insert(0, ".")
from aula_f99_ghelper import ALL_LED_BYTES, ALL_LED_INDICES

DONGLE_VID = 0x3554
DONGLE_PID = 0xFA09


def open_dongle():
    for d in hid.enumerate(DONGLE_VID, DONGLE_PID):
        if d["usage_page"] == 0xFF02:
            dev = hid.device()
            dev.open_path(d["path"])
            dev.set_nonblocking(True)
            return dev
    raise RuntimeError("2.4GHz dongle (0x3554:0xFA09 UP 0xFF02) not found.")


def send_88(dev, payload: bytes, sub: int = 1, delay_s: float = 0.005):
    total = max(1, (len(payload) + 13) // 14)
    for idx in range(total):
        chunk = payload[idx * 14 : (idx + 1) * 14]
        pkt = [0x13, 0x88, total, idx, ((sub & 0x0F) << 4) | len(chunk)]
        pkt += list(chunk) + [0x00] * (14 - len(chunk))
        pkt.append(sum(pkt) & 0xFF)
        dev.write(pkt)
        if idx < total - 1:
            time.sleep(delay_s)
    time.sleep(0.01)
    replies = []
    while True:
        r = dev.read(20)
        if not r:
            break
        replies.append(r)
    return replies


def run_sweep():
    dev = open_dongle()
    try:
        # Key indices for 1..6: 7, 13, 19, 25, 31, 37
        steps = [
            ("1 (sub=0x1 baseline)", 1, bytes([0, 80, 0, 1, 7])),
            ("2 (sub=0x2 + key 2)", 2, bytes([0, 80, 0, 1, 13])),
            ("3 (sub=0x3 + key 3)", 3, bytes([0, 80, 0, 1, 19])),
            ("4 (sub=0x4 + key 4)", 4, bytes([0, 80, 0, 1, 25])),
            ("5 (sub=0x5 + key 5)", 5, bytes([0, 80, 0, 1, 31])),
            (
                "6 (sub=0x1, LED indices 140..255 WHITE + key 6)",
                1,
                bytes([0, 80, 0, 1, 37]) + bytes([255, 255, 255, 116] + list(range(140, 256))),
            ),
        ]
        for label, sub, payload in steps:
            print(label, flush=True)
            # For steps 2..5 also light the indicator key first with sub=1 so you know which step is active
            if sub != 1:
                key_idx = payload[4]
                send_88(dev, bytes([0, 80, 0, 1, key_idx]), sub=1)
                time.sleep(0.05)
                rx = send_88(dev, payload, sub=sub)
            else:
                rx = send_88(dev, payload, sub=sub)
            if rx:
                print("  RX:", [[hex(x) for x in r] for r in rx], flush=True)
            time.sleep(2.5)

        # Restore static white
        send_88(dev, bytes([255, 255, 255, len(ALL_LED_INDICES)]) + ALL_LED_BYTES, sub=1)
        print("Done - restored WHITE.")
    finally:
        dev.close()


def run_isolate():
    """Isolate whether wireless lightbar speedup came from sub=4/5/6 OR indices 140..255."""
    dev = open_dongle()
    try:
        steps = [
            ("1 (sub=0x4 ONLY)", 4, bytes([0, 80, 0, 1, 7]), 7),
            ("2 (sub=0x5 ONLY)", 5, bytes([0, 80, 0, 1, 13]), 13),
            ("3 (sub=0x6 ONLY)", 6, bytes([0, 80, 0, 1, 19]), 19),
            (
                "4 (sub=0x1, indices 140..255 WHITE ONLY)",
                1,
                bytes([0, 80, 0, 1, 25]) + bytes([255, 255, 255, 116] + list(range(140, 256))),
                25,
            ),
        ]
        for label, sub, payload, key_idx in steps:
            print(label, flush=True)
            if sub != 1:
                send_88(dev, bytes([0, 80, 0, 1, key_idx]), sub=1)
                time.sleep(0.05)
            send_88(dev, payload, sub=sub)
            time.sleep(3.0)

        send_88(dev, bytes([255, 255, 255, len(ALL_LED_INDICES)]) + ALL_LED_BYTES, sub=1)
        print("Done - restored WHITE.")
    finally:
        dev.close()


def run_high_sub():
    """Safely sweep sub=0x7..0xF strictly inside RAM-only cmd=0x88 (keys 1..9 dim green)."""
    dev = open_dongle()
    try:
        # Top number row keys 1..9 LED indices
        key_indices = [7, 13, 19, 25, 31, 37, 43, 49, 55]
        for idx, sub in enumerate(range(0x7, 0x10)):
            k_idx = key_indices[idx]
            print(f"Key {idx + 1}: sub={sub:#04x}", flush=True)
            send_88(dev, bytes([0, 80, 0, 1, k_idx]), sub=1)
            time.sleep(0.05)
            rx = send_88(dev, bytes([0, 80, 0, 1, k_idx]), sub=sub)
            if rx:
                print("  RX:", [[hex(x) for x in r] for r in rx], flush=True)
            time.sleep(2.0)

        send_88(dev, bytes([255, 255, 255, len(ALL_LED_INDICES)]) + ALL_LED_BYTES, sub=1)
        print("Done - restored WHITE.")
    finally:
        dev.close()


def run_probe_sub4():
    """Test zero-payload sub=0x4 (byte4=0x40), byte5 sweep, and log RX replies across sub=0..F."""
    dev = open_dongle()
    dev.set_nonblocking(False)
    try:
        print("1) Logging RX replies for zero-payload sub=0x0..0xF (byte4=sub<<4):")
        for sub in range(0x10):
            while dev.read(20, timeout_ms=10):
                pass
            pkt = [0x13, 0x88, 0x01, 0x00, (sub << 4) | 0x00] + [0x00] * 14
            pkt.append(sum(pkt) & 0xFF)
            dev.write(pkt)
            rx = dev.read(20, timeout_ms=80)
            if rx:
                print(f"  sub={sub:#04x} RX: {[hex(x) for x in rx]}")
        print("   (any unlisted sub returned no RX packet)\n")

        print("2) Visual sweep of sub=0x4: Key 1=zero-payload (0x40), Keys 2..7=byte5 in [0x00,0x01,0x04,0x10,0x40,0xFF]")
        tests = [
            ("Key 1: byte4=0x40 (zero payload)", 7, b""),
            ("Key 2: byte4=0x41, byte5=0x00", 13, bytes([0x00])),
            ("Key 3: byte4=0x41, byte5=0x01", 19, bytes([0x01])),
            ("Key 4: byte4=0x41, byte5=0x04", 25, bytes([0x04])),
            ("Key 5: byte4=0x41, byte5=0x10", 31, bytes([0x10])),
            ("Key 6: byte4=0x41, byte5=0x40", 37, bytes([0x40])),
            ("Key 7: byte4=0x41, byte5=0xFF", 43, bytes([0xFF])),
        ]
        dev.set_nonblocking(True)
        for label, k_idx, data in tests:
            print(" ", label, flush=True)
            send_88(dev, bytes([0, 80, 0, 1, k_idx]), sub=1)
            time.sleep(0.05)
            send_88(dev, data, sub=4)
            time.sleep(2.5)

        send_88(dev, bytes([255, 255, 255, len(ALL_LED_INDICES)]) + ALL_LED_BYTES, sub=1)
        print("Done - restored WHITE.")
    finally:
        dev.close()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sweep", action="store_true")
    parser.add_argument("--isolate", action="store_true")
    parser.add_argument("--high-sub", action="store_true")
    parser.add_argument("--probe-sub4", action="store_true")
    args = parser.parse_args()
    if args.sweep:
        run_sweep()
        return
    if args.isolate:
        run_isolate()
        return
    if args.high_sub:
        run_high_sub()
        return
    if args.probe_sub4:
        run_probe_sub4()
        return

    dev = open_dongle()
    print("Connected to 2.4GHz F99 Pro (RAM-only cmd=0x88).")
    print("Commands: sub <0-15> | raw <sub_hex> <hex bytes...> | white | q\n")
    try:
        while True:
            cmd = input("> ").strip().lower()
            if not cmd or cmd == "q":
                break
            if cmd == "white":
                send_88(dev, bytes([255, 255, 255, len(ALL_LED_INDICES)]) + ALL_LED_BYTES, sub=1)
                print("Restored white.")
            elif cmd.startswith("sub "):
                s = int(cmd.split()[1], 0)
                rx = send_88(dev, bytes([255, 255, 255, 1, 0]), sub=s)
                print(f"Sent sub={s:#x}, RX={rx}")
            elif cmd.startswith("raw "):
                parts = cmd.split()
                s = int(parts[1], 16)
                data = bytes(int(x, 16) for x in parts[2:])
                rx = send_88(dev, data, sub=s)
                print(f"Sent sub={s:#x} data={data.hex()}, RX={rx}")
    finally:
        send_88(dev, bytes([255, 255, 255, len(ALL_LED_INDICES)]) + ALL_LED_BYTES, sub=1)
        dev.close()


if __name__ == "__main__":
    main()
