"""
Interactive wired 0x08 lightbar tester for AULA F99 Pro (0x258A:0x010C).
100% RAM-only (strictly cmd=0x08; never writes flash).
Run: python test_lightbar.py
"""

import hid


def open_wired():
    for d in hid.enumerate(0x258A, 0x010C):
        if d["usage_page"] == 0xFF00 and b"Col06" in d["path"]:
            dev = hid.device()
            dev.open_path(d["path"])
            return dev
    raise RuntimeError("Wired AULA F99 Pro (0x258A:0x010C Col06) not found.")


def send_08(dev, b2=0x00, b6=0x7A, b7=0x01, key_rgb=(0, 0, 0), fill_tail=0x00):
    buf = bytearray(520)
    buf[0] = 0x06
    buf[1] = 0x08
    buf[2] = b2
    buf[4] = 0x01
    buf[6] = b6
    buf[7] = b7
    for i in range(126):
        off = 8 + i * 3
        buf[off], buf[off + 1], buf[off + 2] = key_rgb
    for i in range(386, 520):
        buf[i] = fill_tail
    dev.send_feature_report(bytes(buf))


def main():
    dev = open_wired()
    print("Connected to wired AULA F99 Pro (RAM-only cmd=0x08).")
    print("Commands:")
    print("  b7 <hex>          -> test buf[7] (e.g. 'b7 00' freeze?, 'b7 02', 'b7 01' reset)")
    print("  b2 <hex>          -> test buf[2] with b7=01 (dimmer/override check)")
    print("  b3 <hex>          -> test buf[3] with b7=01 (dimmer/override check)")
    print("  b6 <hex> <b7_hex> -> test buf[6] and buf[7] (e.g. 'b6 00 02')")
    print("  step              -> step through b7 = 0x00..0x0F (press Enter each step)")
    print("  white             -> restore normal white keys (b6=7A, b7=01)")
    print("  q                 -> restore white and quit\n")
    try:
        while True:
            cmd = input("> ").strip().lower()
            if not cmd:
                continue
            if cmd == "q":
                break
            if cmd == "white":
                send_08(dev, b6=0x7A, b7=0x01, key_rgb=(255, 255, 255))
                print("Restored normal white (b6=0x7A, b7=0x01).")
            elif cmd == "step":
                for b7 in range(0x10):
                    send_08(dev, b6=0x00, b7=b7, key_rgb=(0, 0, 0), fill_tail=0xFF)
                    ans = input(f"  Sent b6=0x00 b7={b7:#04x} (Enter=next, q=stop): ").strip().lower()
                    if ans == "q":
                        break
                send_08(dev, b6=0x7A, b7=0x01, key_rgb=(255, 255, 255))
            elif cmd.startswith("b7 "):
                b7 = int(cmd.split()[1], 16)
                send_08(dev, b6=0x7A, b7=b7, key_rgb=(0, 0, 0), fill_tail=0x00)
                print(f"Sent b6=0x7A b7={b7:#04x}")
            elif cmd.startswith("b2 "):
                b2 = int(cmd.split()[1], 16)
                send_08(dev, b2=b2, b6=0x7A, b7=0x01, key_rgb=(80, 80, 80), fill_tail=0x00)
                print(f"Sent b2={b2:#04x} b6=0x7A b7=0x01")
            elif cmd.startswith("b3 "):
                b3 = int(cmd.split()[1], 16)
                buf = bytearray(520)
                buf[0], buf[1], buf[3], buf[4], buf[6], buf[7] = 0x06, 0x08, b3, 0x01, 0x7A, 0x01
                buf[8:386] = bytes((80, 80, 80)) * 126
                dev.send_feature_report(bytes(buf))
                print(f"Sent b3={b3:#04x} b6=0x7A b7=0x01")
            elif cmd.startswith("b6 "):
                parts = cmd.split()
                b6, b7 = int(parts[1], 16), int(parts[2], 16)
                send_08(dev, b6=b6, b7=b7, key_rgb=(0, 0, 0), fill_tail=0xFF)
                print(f"Sent b6={b6:#04x} b7={b7:#04x}")
            else:
                print("Unknown command. Try: step | b7 02 | b6 00 02 | white | q")
    finally:
        send_08(dev, b6=0x7A, b7=0x01, key_rgb=(255, 255, 255))
        dev.close()
        print("Restored white and exited.")


if __name__ == "__main__":
    main()
