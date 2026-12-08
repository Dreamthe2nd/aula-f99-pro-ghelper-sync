"""
Interactive wired 0x08 lightbar tester for AULA F99 Pro (0x258A:0x010C).
100% RAM-only (strictly cmd=0x08; never writes flash).
Run: python test_lightbar.py
"""

import hid


def _path_contains(path, token: str) -> bool:
    return (token.encode() in path) if isinstance(path, bytes) else (token in str(path))


def open_wired():
    for d in hid.enumerate(0x258A, 0x010C):
        if d["usage_page"] == 0xFF00 and _path_contains(d["path"], "Col06"):
            dev = hid.device()
            dev.open_path(d["path"])
            return dev
    raise RuntimeError("Wired AULA F99 Pro (0x258A:0x010C Col06) not found.")


def send_08(dev, b2=0x00, b3=0x00, b6=0x7A, b7=0x01, key_rgb=(0, 0, 0)):
    buf = bytearray(520)
    buf[0] = 0x06
    buf[1] = 0x08
    buf[2] = b2 & 0xFF
    buf[3] = b3 & 0xFF
    buf[4] = 0x01
    buf[6] = b6 & 0xFF
    buf[7] = b7 & 0xFF
    buf[8:386] = bytes(key_rgb) * 126
    dev.send_feature_report(bytes(buf))


def main():
    dev = open_wired()
    print("Connected to wired AULA F99 Pro (RAM-only cmd=0x08).")
    print("Commands:")
    print("  b7 <hex>          -> test buf[7] (e.g. 'b7 00', 'b7 02', 'b7 01' reset)")
    print("  b2 <hex>          -> test buf[2] with b7=01")
    print("  b3 <hex>          -> test buf[3] with b7=01")
    print("  b6 <hex> <b7_hex> -> test buf[6] and buf[7] (e.g. 'b6 7a 02')")
    print("  step              -> step through b7 = 0x01..0x06 (press Enter each step)")
    print("  white             -> restore normal white keys (b6=7A, b7=01)")
    print("  q                 -> restore white and quit\n")
    try:
        while True:
            cmd = input("> ").strip().lower()
            if not cmd:
                continue
            if cmd == "q":
                break
            parts = cmd.split()
            try:
                if cmd == "white":
                    send_08(dev, b6=0x7A, b7=0x01, key_rgb=(255, 255, 255))
                    print("Restored normal white (b6=0x7A, b7=0x01).")
                elif cmd == "step":
                    for b7 in range(1, 7):
                        send_08(dev, b6=0x7A, b7=b7, key_rgb=(80, 80, 80))
                        ans = input(f"  Sent b6=0x7A b7={b7:#04x} (Enter=next, q=stop): ").strip().lower()
                        if ans == "q":
                            break
                    send_08(dev, b6=0x7A, b7=0x01, key_rgb=(255, 255, 255))
                elif parts[0] == "b7" and len(parts) == 2:
                    b7 = int(parts[1], 16)
                    send_08(dev, b6=0x7A, b7=b7, key_rgb=(80, 80, 80))
                    print(f"Sent b6=0x7A b7={b7:#04x}")
                elif parts[0] == "b2" and len(parts) == 2:
                    b2 = int(parts[1], 16)
                    send_08(dev, b2=b2, b6=0x7A, b7=0x01, key_rgb=(80, 80, 80))
                    print(f"Sent b2={b2:#04x} b6=0x7A b7=0x01")
                elif parts[0] == "b3" and len(parts) == 2:
                    b3 = int(parts[1], 16)
                    send_08(dev, b3=b3, b6=0x7A, b7=0x01, key_rgb=(80, 80, 80))
                    print(f"Sent b3={b3:#04x} b6=0x7A b7=0x01")
                elif parts[0] == "b6" and len(parts) == 3:
                    b6, b7 = int(parts[1], 16), int(parts[2], 16)
                    send_08(dev, b6=b6, b7=b7, key_rgb=(80, 80, 80))
                    print(f"Sent b6={b6:#04x} b7={b7:#04x}")
                else:
                    print("Unknown command. Try: step | b7 02 | b2 01 | b3 01 | b6 7a 02 | white | q")
            except (ValueError, IndexError):
                print("Invalid hex argument. Example: 'b7 02' or 'b6 7a 02'")
    finally:
        send_08(dev, b6=0x7A, b7=0x01, key_rgb=(255, 255, 255))
        dev.close()
        print("Restored white and exited.")


if __name__ == "__main__":
    main()
