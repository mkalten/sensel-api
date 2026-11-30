# Boot image — resolved data tables

The boot image's unresolved tail (`0x0801e900`–`0x0801f700`) is **not**
code — it is a complete second copy of board-init data and a full USB
device personality used when the bootloader runs standalone (update /
DFU mode). Both were hiding in the classifier's `unresolved` bucket.

## GPIO pin-init descriptor tables

Two tables of 12-byte pin records in the **same format** as the app
image's `0x08058470` table:

```
{u32 port_base, u32 cfg, u16 pin_mask @+8, u8 pin @+0xa, u8 af @+0xb}
```

`cfg` decodes as a **GPIOx_MODER image** — every record has mode `01`
(general-purpose output), i.e. these are push-pull output-init records.

### Table A — `0x0801e9b4`–`0x0801ea24` (board power/management pins)

Two groups of records separated by u32 markers (`6`, then `2` — role
undetermined, possibly group IDs):

| Pin | Mask | AF | Likely function (cross-ref `sensel-docs/hardware.md`) |
|---|---|---|---|
| PD7 | 0x0080 | 0 | drive output (unidentified) |
| PB11 | 0x0800 | 0 | drive output |
| PC14 | 0x4000 | 0 | **charge-enable** (known from hardware doc) |
| PB13 | 0x2000 | 0 | drive output |
| PF6 | 0x0040 | 5 | **charge-state sense** (hardware doc) |
| PB14 | 0x4000 | 0 | drive output |
| PC15 | 0x8000 | 0 | drive output |
| PC6 | 0x0040 | 0 | drive output |
| PF2 | 0x0004 | 5 | **power button** (EXTI2, hardware doc) |

### Table B — `0x0801ecd8`–`0x0801ed0c` (shared + expander pins)

Four records (u32 separators `0x0a`, `0x09`):

| Record | Pin | AF | Role |
|---|---|---|---|
| `0x0801ecd8` | PB6 | 0 | piezo/beep — identical to app D0 |
| `0x0801ece4` | PD13 | 0 | overlay-ID poll — identical to app D1 |
| `0x0801ecf0` | PF10 | 5 | expander INT (EXTI10) — identical to app D2 |
| `0x0801ed00` | PF9 | 5 | second AF5 expander-bus pin (boot only) |

**Port correction:** `0x48001400` is **GPIOF**, not GPIOE — proven by
the boot RCC mapper `0x0801363c`, which maps port base →
`RCC_AHBENR` bit (A→bit17 … F→bit22 `GPIOFEN`). All earlier "PE10/PE9"
references are actually **PF10/PF9**. (GPIOE `0x48001000` remains
correct for the 16 scan-column pins — different table.)

### Consumers

- `0x0801369c` — GPIO init + **set** output (variant: BSRR write)
- `0x080136d8` — GPIO init + **reset** output (BRR write)
- `0x08013706` — AF-config variant (calls `0x0801c77a` with pin/af)
- `0x0801363c` — port-base → RCC enable-bit mapper
- `0x0801c6f0` — HAL_GPIO_Init core (MODER/OTYPER/OSPEEDR/PUPDR/BRR)
- `0x0801c77a` — alternate-function register writer

Callers load **individual record pointers** (e.g. `0x08018cd4`–
`0x08018cfc` literal pool → `0x0801e9d8`/`0x0801e9cc`/`0x0801ea00`/
`0x0801e9e4`/`0x0801e9f4`), so the tables are per-function init
recipes, not iterated lists.

## Boot USB device personality

The boot image carries a **complete composite USB device** for the
host update tool — the same class mix as the app, reduced:

### Configuration descriptor — `0x0801efba` (224 B, parses cleanly)

| Intf | Class | Endpoints | Function |
|---|---|---|---|
| 0 | 0x02 CDC-comm | EP81 IN int | virtual COM notify |
| 1 | 0x0a CDC-data | EP02 OUT + EP82 IN, bulk 64 | **virtual COM port** |
| 2 | 0x03 HID (boot mouse) | EP83 IN int | mouse + consumer control |
| 3 | 0x01/0x03 MIDI | EP04 OUT + EP84 IN, bulk 64 | **USB-MIDI** |
| 4 | 0x03 HID vendor | EP85 IN int 32 | custom HID (digitizer?) |
| 5 | 0x03 HID vendor | EP86 IN int 32 | custom HID (PTP?) |

### HID report descriptors

- `0x0801ea28` — **685 B**, report IDs {2: mouse buttons + X/Y axes,
  3: consumer control} — the boot's gamepad/media personality
- `0x0801ee97` — **221 B**, report ID 1: 5 buttons + 16-bit
  **absolute** X/Y (logical max 0x7fff) — digitizer-style pointer

### Strings & descriptor registry

- UTF-16LE string blobs: "Sensel", "Sensel Morph", "Sensel Trackpad",
  "Sensel Digitizer", "Sensel PTP", "Sensel Dev Port", "Sensel MIDI"
  (`0x0801ee4b`–`0x0801f0ba`) — same names as the app interface strings
- `0x0801ed10` — ASCII `"STANDBY"`, `"PROTOCOL"` (candidate
  iInterface/product strings for the boot personality)
- `{ptr,len}` descriptor registry `0x0801f560`–`0x0801f610` —
  includes **RAM pointer `0x200003b8`** = runtime-generated serial
  string, same pattern as the app's iSerial at `0x200011f0`
- Class callback tables: `0x0801f610`–`0x0801f630` and
  `0x0801f678`–`0x0801f6b8` — function pointers into the
  `0x0801a0xx`/`0x0801a3xx`/`0x08019cxx`–`0x08019fxx` USB code
- Device parameter block `0x0801f374`–`0x0801f3b5`: RAM buffer
  pointers (`0x20002260`/`0x2000224c`/`0x20002274`/`0x20000d44`/
  `0x20002224`) + constants `0x3e8`/`0x28`/`0x3c`/`0x5e` (timings or
  sizes)
- `0x0801f0e4` — C-library float-parse strings `"INF"/"inf"/"NAN"/
  "nan"/"Infinity"/"NaN"` (strtod support in boot)
- `0x0801a20c` — small RAM context-pointer struct
  `{0x2000d260, 0x20000370, 0x200005b0}`

### Device identity — byte-identical to the app

Device descriptor at `0x0801ee85` is **byte-for-byte identical** to
the app's at `0x0805a728`:

```
12 01 00 02 ef 02 01 40 2f 2c 03 00 00 02 01 02 03 01
```

VID `0x2c2f`, PID `0x0003`, bcdDevice `0x0200`, IAD composite class
(`0xef/0x02/0x01`), iManufacturer=1, iProduct=2, iSerial=3,
bNumConfigurations=1, EP0 max packet 64. The string set is the same
seven names as the app. **The host cannot distinguish boot mode from
application mode by device identity** — only by the reduced
interface count (6 vs 7; the app's extra HID/gamepad interface is
absent) and by behavioural differences. iSerial is again a runtime
RAM string generated from the same chip-UID source (`0x0801a2d8`
hex-formats UID words into the `0x200003b8` buffer), so even the CDC
node name is identical across modes.

Interface string indices: CDC function (intf 0/1, IAD at config
`+9`: first=0, count=2, class `02/02/01`) → iInterface=4 — "Sensel
Dev Port" by analogy with the app's identical string set. The
remaining interfaces map to iInterface 5–8 (mouse/consumer, MIDI,
two vendor HID).

### Endpoint data path

The tiny per-endpoint callbacks at `0x08019f04`–`0x0801a060` are the
class DataIn/DataOut providers: each checks transfer direction
(`cbnz r0`) and either stores a length into the EP-state word
(`[0x2000d260]→[0]→+0x10`) or returns a per-EP RAM buffer
(`0x20000304`/`0x20000350`/`0x200003a4`/`0x2000d070`). EP02 OUT /
EP82 IN (bulk 64) carry the CDC data — i.e. the **register-protocol
channel**, since the boot services the same `0xc0`/`0xc4`/`0xc8`
register interface already proven in `boot-update-state-machine.md`.
The class-request router at `0x08019d10` dispatches on interface
index (`tbb`, 6 cases) × (bmRequestType `0x20`/`0x21`) × bRequest ×
wValue — CDC line-coding requests on intf0, class/vendor requests on
the HID/MIDI interfaces — installing per-request handlers from the
`0x08019f35`–`0x0801a249` pool.

**Implication:** the host update tool enumerates the device in boot
mode as a composite CDC + HID + MIDI device that is **indistinguishable
in identity from the application** — the flasher's transport is the
CDC virtual COM port (EP02/EP82, "Sensel Dev Port"), carrying the
same register protocol the app uses. Boot is a self-contained
update-mode firmware (hence AES/SHA/string table), not a trampoline.

## What remains unresolved in boot

After this pass the boot's `unresolved` mass is dominated by **code**,
not data: the largest ranges (`0x08003d6c` 1335 B, `0x080073f0` 792 B,
`0x08005669` 764 B, `0x0801e258` 762 B, …) are Thumb code the
classifier never reached — consistent with the earlier estimate of
~17 KB live-or-dead library code (crypto, USB stack, printf) versus
~21 KB data, of which the tail tables above were the biggest single
concentration.
