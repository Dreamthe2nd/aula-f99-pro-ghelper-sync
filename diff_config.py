"""
Read-only live 128-byte Config Page diff watcher for AULA F99 Pro (Wired 0x84 & 2.4GHz 0x44).
Zero flash writes — press Fn shortcuts on your keyboard to map every offset in 0x00..0x7F!

Run: python diff_config.py
"""

import time
import hid

KNOWN_OFFSETS = {
    0x09: "CUSTOM_FLAG",
    0x0A: "EFFECT_ID",
    0x0F: "WIN_LOCK",
    0x18: "SLEEP_HW",
    0x1A: "KNOB_MODE",
    0x1C: "LIGHTBAR_MODE",
    0x1D: "LIGHTBAR_COLOR",
    0x1E: "LIGHTBAR_BRIGHT",
    0x1F: "LIGHTBAR_SPEED",
    0x75: "CUSTOM_BRIGHT",
}


def _path_contains(path, token: str) -> bool:
    return (token.encode() in path) if isinstance(path, bytes) else (token in str(path))


def read_cfg_wired(dev) -> bytes:
    req = bytearray(520)
    req[0], req[1], req[4], req[6] = 0x06, 0x84, 0x01, 0x80
    if dev.send_feature_report(bytes(req)) < 0:
        return b""
    time.sleep(0.04)
    resp = dev.get_feature_report(0x06, 520)
    if len(resp) < 136:
        return b""
    page = bytes(resp[8:136])
    if len(page) == 128 and page[0x7E:0x80] == b"\x5A\xA5":
        return page
    return b""


def _wake_wireless(dev) -> None:
    """Send read-only 0x05 identity ping to wake a sleeping 2.4GHz F99 Pro."""
    pkt = [0x13, 0x05, 0x01, 0x00, 0x00] + [0x00] * 14
    pkt.append(sum(pkt) & 0xFF)
    dev.write(pkt)
    dev.read(20, timeout_ms=150)


def read_cfg_wireless(dev) -> bytes:
    while dev.read(20, timeout_ms=20):
        pass
    pkt = [0x13, 0x44, 0x01, 0x00, 0x00] + [0x00] * 14
    pkt.append(sum(pkt) & 0xFF)
    if dev.write(pkt) < 0:
        return b""
    chunks, total = {}, None
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        rx = dev.read(20, timeout_ms=200)
        if not rx:
            break
        if len(rx) != 20 or rx[0] != 0x13:
            continue
        if (sum(rx[:19]) & 0xFF) != rx[19]:
            continue
        if (rx[1] & 0x7F) != 0x44 or (rx[1] & 0x80):
            continue
        tot = rx[2]
        idx = rx[3]
        ln = rx[4] & 0x0F
        if not (1 <= tot <= 20) or not (0 <= idx < tot) or ln > 14:
            continue
        if total is None:
            total = tot
        elif tot != total:
            continue
        chunks[idx] = bytes(rx[5 : 5 + ln])
        if len(chunks) == total:
            break
    if not total or not all(i in chunks for i in range(total)):
        return b""
    page = b"".join(chunks[i] for i in range(total))
    if len(page) == 128 and page[0x7E:0x80] == b"\x5A\xA5":
        return page
    return b""


def open_kb():
    for d in hid.enumerate(0x258A, 0x010C):
        if d["usage_page"] == 0xFF00 and _path_contains(d["path"], "Col06"):
            dev = hid.device()
            dev.open_path(d["path"])
            return dev, "wired", read_cfg_wired
    for d in hid.enumerate(0x3554, 0xFA09):
        if d["usage_page"] == 0xFF02:
            dev = hid.device()
            dev.open_path(d["path"])
            dev.set_nonblocking(False)
            _wake_wireless(dev)
            return dev, "wireless", read_cfg_wireless
    raise RuntimeError("AULA F99 Pro (wired or 2.4GHz) not found.")


def main():
    dev, mode, reader = open_kb()
    print(f"Connected ({mode}). Reading baseline 128-byte config page (READ-ONLY)...")
    prev = b""
    while not prev:
        prev = reader(dev)
        if not prev:
            time.sleep(0.25)

    print("Baseline OK (tail=5aa5). Press Fn shortcuts on your keyboard (Ctrl+C to stop):\n")
    try:
        while True:
            time.sleep(0.5)
            cur = reader(dev)
            if not cur or cur == prev:
                continue
            diffs = []
            for i in range(128):
                if cur[i] != prev[i]:
                    label = KNOWN_OFFSETS.get(i, "UNKNOWN")
                    diffs.append(f"0x{i:02X} ({label}): {prev[i]} (0x{prev[i]:02X}) -> {cur[i]} (0x{cur[i]:02X})")
            print(f"[{time.strftime('%H:%M:%S')}] " + " | ".join(diffs), flush=True)
            prev = cur
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        dev.close()


if __name__ == "__main__":
    main()
