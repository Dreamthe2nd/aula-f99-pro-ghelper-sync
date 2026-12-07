# AULA F99 Pro Lightbar & 2.4GHz RGB Protocol Research

Hardware-verified reverse-engineering notes for the **AULA F99 Pro** (Sinowealth `0x258A:0x010C` wired / Compx `0x3554:0xFA09` 2.4GHz wireless) collected on Windows 11 with `hidapi`.

---

## 1. Summary of Discoveries

| Capability | Wired USB (`0x258A:0x010C`, Report `0x06`) | 2.4GHz Wireless (`0x3554:0xFA09`, Report `0x13`) | Flash Wear? |
|---|---|---|---|
| **Live 99-key RGB streaming** | `cmd = 0x08`, 520-byte Feature Report (< 2 ms, **30+ FPS**) | `cmd = 0x88`, chunked 20-byte Output Report (4 ms/chunk, **20 FPS** RF-safe) | **No** (RAM-only) |
| **Per-LED lightbar RGB** | Not exposed in `0x08` slots `0..125` or trailing bytes `378..511` | Not exposed in `0x88` slots `0..255` or `sub = 0x1..0x5` | N/A |
| **Volatile lightbar animation speed** | **`buf[7] = 0x01..0x06`** inside `cmd = 0x08` scales onboard lightbar pulse speed (`1x` → `2x` → rapid pulse) | **`sub = 0x4` / `0x7..0xF`** (`byte 4` high nibble inside `cmd = 0x88`) triggers **2× lightbar pulse speed + much brighter flash** in volatile RAM! (`sub = 0x2` blacks out keys only) | **No** (RAM-only) |
| **Persistent lightbar mode/color** | `cmd = 0x04` (128-byte config page, offsets `0x1C..0x1F`) | `cmd = 0x04` (10 × 20-byte chunks, ~306 ms, offsets `0x1C..0x1F`) | **Yes** (EEPROM/Flash) |

---

## 2. Wired Mode (`0x258A:0x010C`, `MI_01&Col06`, 520-Byte Feature Report `0x06`)

### Packet Structure (`cmd = 0x08`, Volatile Live RGB)
```text
buf[0]      = 0x06   # HID Report ID
buf[1]      = 0x08   # Volatile RAM live RGB stream
buf[2..3]   = 0x00, 0x00
buf[4]      = 0x01   # Total packets
buf[5]      = 0x00   # Packet index
buf[6]      = 0x7A   # 122 (standard LED count / low byte of 0x017A = 378)
buf[7]      = 0x01..0x06  # Lightbar animation speed multiplier (0x01 = normal 1x)
buf[8..385] = 126 × (R, G, B) interleaved key colors
buf[386..519] = 0x00 (134 unused trailing bytes)
```

### Hardware Findings on the 134–146 Trailing Bytes & `buf[7]`
1. **Trailing bytes (`buf[374..519]`) are NOT addressable lightbar pixels:**
   - Setting `buf[6] = 0x7A..0xFE` with `buf[7] = 0x01` and filling `buf[374..519]` with `0xFF` leaves the lightbar completely unchanged (verified with all 99 keys pitch black).
   - A read-only `0x88` 512-byte query returns raw **8051 machine code** (`90 03 8e ee f0 a3...` = `MOV DPTR, #0x038E; MOVX @DPTR, A`) past byte `378`, confirming no pixel array exists there.
2. **Volatile RAM Lightbar Speed Modulation via `buf[7]`:**
   - Keeping `buf[7] = 0x01` runs the lightbar's current onboard animation at normal `1×` speed.
   - Changing `buf[7]` to `0x02` immediately doubles the lightbar's animation speed (e.g., White Breathing `0x1C=4, 0x1D=6` accelerates to `2×` pulse), with incremental speed increases up through `0x06` (diminishing returns beyond `0x06`).
   - Returning `buf[7]` to `0x01` immediately restores normal `1×` breathing speed.
   - Readback via `0x84` confirms the 128-byte flash config page (`5A A5` tail, `0x1C..0x1F`) remains **100% untouched** — zero flash wear.
   - In `aula_f99_ghelper.py`, a `40–140 Hz` sub-bass detector drives `buf[7]` (`1` → `2` → `4` → `6`) on heavy bass drops so a white-breathing lightbar kicks into rapid pulse on drops without a single flash write.

---

## 3. 2.4GHz Wireless Mode (`0x3554:0xFA09`, `UP = 0xFF02`, 20-Byte Report `0x13`)

### Volatile Per-Key Streaming (`cmd = 0x88`) Works on F99 Pro
Previously thought to be F75-only (with F99 Pro tools assuming wired USB was mandatory for live RGB/music sync), `cmd = 0x88` works directly on the AULA F99 Pro's Compx 2.4GHz receiver:

```text
byte 0     = 0x13                    # Report ID
byte 1     = 0x88                    # Volatile RAM live RGB
byte 2     = total_chunks            # ceil(len(payload) / 14)
byte 3     = pkt_idx                 # 0 .. total_chunks - 1
byte 4     = (sub << 4) | chunk_len  # sub = 0x1 for RGB update, chunk_len <= 14
byte 5..18 = chunk payload           # zero-padded to 14 bytes
byte 19    = sum(bytes[0..18]) & 0xFF
```

- **Payload format**: Packed color groups `[R, G, B, count, led_idx_0, ..., led_idx_{count-1}]`. Any omitted LED is turned OFF automatically.
- **RF airtime / stability limit**: Hammering `0x88` at `2.0 ms/chunk` / 30 FPS (`240 packets/sec`) saturates the 2.4GHz radio and hangs keystrokes. Pacing at **`4.0 ms/chunk`** (`~28 ms` for an 8-chunk single-color frame) capped at **20 FPS** leaves `~22 ms` of free RF airtime per frame for responsive typing.

### 2.4GHz Lightbar Probe Results (`test_wireless_lightbar.py`)
Tested safely strictly inside RAM-only `cmd = 0x88`:
- `sub = 0x1` (`0x10 | len`): Normal volatile key RGB update.
- `sub = 0x2` (`0x20 | len`): Turns **all keys OFF** (volatile blackout/clear), leaving the lightbar unchanged.
- `sub = 0x4` and **`sub = 0x7..0xF`** (`0x40..0xF0 | len`): Accelerates the onboard lightbar animation to **~2× speed and noticeably brighter flash** in volatile RAM (zero flash wear)! Used in `aula_f99_ghelper.py` as a 1-chunk bass-drop lightbar boost over 2.4GHz wireless.
- High LED indices `140..255`: Slight animation speedup when written past the 126-slot key buffer; `sub = 0x4` achieves the same speedup + brightness boost cleanly in a single 20-byte packet.

### Hardware-Verified 2.4GHz Read Command Table (`0x05` & `0x40..0x4F`)
Scanned read-only (`op = 0`, `len = 0`) on `0x3554:0xFA09` `UP = 0xFF02`:

| Command | Packets | Payload Size | Verified Contents |
|---|---|---|---|
| `0x05` | 1 | 10 B | Device identity (`03 00 00 00 01 58 ...` = AULA F99 Pro) |
| `0x41` | 36 | 504 B | Keymap (126 × 4-byte HID usage entries) |
| `0x42` | 27 | 378 B | Per-key static RGB table (3 × 126 color planes) |
| `0x43` | 37 | 512 B | Macro page 0 / reserved (all `0x00` by default) |
| `0x44` | 10 | 128 B | Persistent Config Page (`5A A5` tail, lightbar at `0x1C..0x1F`) |
| `0x49` | 35 | 490 B | **Effect Color Palette** (starts with `FF0000 00FF00 0000FF FFFF00 FF00FF 00FFFF FFFFFF` — 23 effects × 7 RGB colors + 7-byte tail) |
| `0x4A` | 1 | 2 B | Battery level & flags (`0x64 0x01` = 100%) |
| `0x40, 0x45..0x48, 0x4B..0x4F` | — | — | No reply |

> Use `python diff_config.py` (100% read-only) while pressing `Fn` shortcuts to map any remaining unknown bytes in the 128-byte `0x44`/`0x84` config page with zero flash writes.

---

## 4. Persistent Config Page (`0x44` / `0x84` Read, `0x04` Write) & OEM Driver Disassembly

- **Disassembly of `OemDrv.exe`** (`C:\Program Files (x86)\AULA\F99\OemDrv.exe`):
  - `SendMusicData` (`vtable+0x38`) only calls wired `HidD_SetFeature`.
  - `SendLightBarMusicData` (`vtable+0x3c`, `VA 0x4866A0`) is a 5-byte empty stub (`33 C0 C2 0C 00` = `xor eax, eax; ret 0x0C`).
- **Config Page Offsets `0x1C..0x1F`** (verified live via `0x44` read & `0x04` read-modify-write on F99 Pro):
  - `0x1C`: Mode (`0`=Off, `1/2`=Rainbow, `3`=Steady, `4`=Blinking/Pulse)
  - `0x1D`: Color (`0`=Red, `1`=Green, `2`=Blue, `3`=Yellow, `4`=Magenta, `5`=Cyan, `6`=White)
  - `0x1E`: Brightness (`0`=Off .. `4`=Max)
  - `0x1F`: Speed (`0`=Slowest .. `4`=Fastest)
  - `0x7E..0x7F`: Mandatory signature `0x5A 0xA5` (**always** validate before writing `0x04`).
- **Why `0x04` is NOT used for per-beat pulsing**: Each `0x04` write takes `~306 ms` over 2.4GHz (10 paced chunks) and erases/rewrites the 128-byte flash config sector, risking EEPROM/flash wear if triggered repeatedly on beats.
