# USB composite-device descriptor bank (application image)

All descriptors for the 7-interface USB composite device are compiled
into `application.bin` flash. This document maps the bank; evidence is
instruction/pointer-level unless marked otherwise.

## Layout

| flash range | content |
|---|---|
| `0x08057f00`–`0x08057fb4` | unattributed record prefix ahead of the MIDI_DRUMS preset blob (likely piano/DUBSPOT-family records — see `data-tables.md`) |
| `0x08057fb4`–`0x08058087` | **MIDI_DRUMS factory preset blob** — 21×10 B preset records (see `data-tables.md`); *not* a keyboard HID keymap — earlier identification was wrong |
| `0x08058088`–`0x08058470` | **live 999-byte PTP HID report descriptor** (interface 5) — `{ptr,len}` = `{0x08058088, 0x3e7}` at tail slot `0x0805c144`, served by `fn_04cd20`←`0x0805c144`. The earlier "mouse descriptor + dead HID set" identification was **wrong** — the whole span is one live descriptor |
| `0x0805a6cc`–`0x0805aa20` | live HID report descriptors + HID class descriptors |
| `0x0805a8a4`–`0x0805ab9d` | 249-byte configuration descriptor (inside the range above) |
| `0x0805bf00`–`0x0805c29c` | USB tail table — endpoint/string/HID descriptor directory + class callbacks |

## Configuration descriptor — `0x0805a8a4` (249 B)

`{ptr=0x0805a8a4, len=0xf9}` in the tail table; raw bytes re-dumped
and re-parsed (Ghidra reassessment — the earlier field decode was
misaligned):

- Config header: `wTotalLength=0xf9`, **7 interfaces**,
  `bmAttributes=0xc0` (self-powered), `bMaxPower=0x32` = **100 mA**.
- **iface 0**: CDC control (class `02`, subclass `02`, proto `01`),
  CDC header/call-mgmt/ACM/union functional descriptors, EP `0x81`
  INT 8 B @ interval 255 — the "Sensel Dev Port" command channel.
- **iface 1**: CDC data (class `0a`), EP `0x02`/`0x82` BULK 64 B —
  serial data.
- **iface 2**: HID class `03` subclass `01` proto `02` (**boot-protocol
  mouse** = the trackpad personality), EP `0x83` INT **19 B**,
  report descriptor 236 B — **"Sensel Trackpad"** (report IDs
  {1,2,6,8}: boot mouse/keyboard/digitizer/consumer).
- **iface 3**: USB-MIDI (audio class `01`, subclass `03`), CS
  endpoints jack descriptors, EP `0x04` OUT / `0x84` IN BULK 64 B —
  matches the 192-byte TX ring `0x2000c5dc` and EP3 HID report paths
  already documented.
- **iface 4**: HID `03/00/00`, EP `0x85` INT 64 B, report descriptor
  355 B — **"Sensel Digitizer"** (contact/digitizer reports).
- **iface 5**: HID `03/00/00`, EP `0x86` INT 64 B, report descriptor
  **999 B** — **"Sensel PTP"** (Windows Precision Touchpad).
- **iface 6**: HID `03/00/00`, EP `0x87` INT 19 B, report descriptor
  48 B — **gamepad** (report ID 7, buttons/axes).

*Correction (Ghidra reassessment):* the earlier parse had the
config-header fields misaligned (claimed 384 mA/`bmAttributes 00`) and
mislabeled iface2 as "joystick/gamepad proto 05" with EP `0x83` as the
gamepad endpoint — raw re-dump shows iface2 is the boot-protocol
trackpad and iface6 is the gamepad. ifaces 4–6 all carry proto `00`,
not `07`/`08`/`09`.

## String descriptor table (tail table `0x0805c094`–`0x0805c0e4`)

`{ptr,len}` pairs; all UTF-16LE with standard `{len,type=3,index}`
headers:

| index | address | string |
|---|---|---|
| LANGID | `0x0805a9d8` | `04 03 09 04` (en-US) |
| iManufacturer | `0x0805a828` | "Sensel" |
| iProduct | `0x0805a6ec` | "Sensel Morph" |
| iSerial | `0x200011f0` (RAM) | **dynamic** — built at runtime, len 26 |
| iface strings | `0x0805a9a0`/`0x0805a6cc`/`0x0805a9c0`/`0x0805a838`/`0x0805a85c`/`0x0805a708` | "Sensel Dev Port", "Sensel Trackpad" ×2, "Sensel MIDI", "Sensel Digitizer", "Sensel PTP" |

The serial string living in RAM (`0x200011f0`) explains why no serial
text appears in flash descriptors — it is generated at runtime
(consistently with the `snv1` blob being host-read-only factory data).

## HID class + report descriptor pairs

HID class descriptors (`bDescriptorType 0x21`, 9 B) each name their
report descriptor (`0x22` + length). **Four live report descriptors**
(tail-table `{ptr,len}` pairs verified in `fullflash.bin`):

| iface | HID class desc | tail slot | report desc | len | report IDs | getter |
|---|---|---|---|---|---|---|
| 2 trackpad | `0x0805a8f8` | `0x0805c104` | `0x0805a73c` | 236 (`0xec`) | 1,2,6,8 | `fn_04cd68` |
| 4 digitizer | `0x0805a95b` | `0x0805c050` | `0x0805a568` | 355 (`0x163`) | 3,4,5,9 | `fn_04cd38` |
| 5 PTP | `0x0805a974` | `0x0805c144` | `0x08058088` | **999 (`0x3e7`)** | 2,3,4,6,7,8,0xd | `fn_04cd20` |
| 6 gamepad | `0x0805a98d` | `0x0805c0fc` | `0x0805a874` | 48 (`0x30`) | 7 | `fn_04cd50` |

Report-ID coverage {1–9,0xd} across the four live descriptors matches
the multi-report interface design (digitizer contacts, PTP, trackpad
boot interfaces, gamepad buttons/axes). The 999-byte PTP descriptor at
`0x08058088` is the large span previously misidentified as "mouse +
dead set" — it is live and served on EP `0x86`.

## `0x08058088`–`0x08058470` — live PTP report descriptor

The entire ~1 KB span is **one live HID report descriptor** for the
PTP interface — `{ptr=0x08058088, len=0x3e7}` at tail slot
`0x0805c144`, returned by `fn_04cd20` for GET_DESCRIPTOR `0x22` on
interface 5. The earlier "dead HID descriptor set" claim (ten
identical 75-B descriptors etc.) was a mis-parse of this single
large descriptor's internal item structure — there is no dead set and
no separate mouse descriptor.

## USB tail table — `0x0805bf00`–`0x0805c29c`

End-of-image directory consumed by the USB device stack:

- `0x0805bf14`–`0x0805c034`: eleven 0x1c-byte(?) records pairing RAM
  buffer pointers (`0x2000cf6a`–`0x2000d52f` TX staging, `0x2000d4ad`–
  `0x2000d52f` RX) — endpoint buffer bookkeeping.
- `0x0805c034`–`0x0805c068`: config-descriptor `{ptr,len}` head
  (`0x0805a8a4`/`0xf9`) plus HID class-descriptor entries.
- `0x0805c068`–`0x0805c090`: class-ops function pointers — default
  handler `0x080508f1` repeated, real handlers `0x0804c83d`,
  `0x0804c855` (HID class callbacks).
- `0x0805c094`–`0x0805c110`: the string-descriptor `{ptr,len}` array
  and HID report-descriptor `{ptr,len}` pairs listed above.
- `0x0805c114`–`0x0805c134`: twelve function pointers
  (`0x0804cf65`…`0x0804cd75`) — EP/class callback table.
- `0x0805c144`–`0x0805c160`: PTP report descriptor `{ptr=0x08058088,
  len=0x3e7}` plus scalar fields (`0x1c200`, `0x80000`, `0x108`).
- `0x0805c188`–`0x0805c1c4`: second callback table (HID report
  handlers, `0x080508f1` defaults + `0x0804d1xx`/`0x0804d2xx` real).
- `0x0805c230`–`0x0805c258`: `0x2000125c` RAM pointer followed by ten
  pointers all to `0x0805aa10` — per-instance string/descriptor slots
  (role undecoded; the earlier "ten gamepad-class instances tied to a
  dead descriptor pool" speculation is withdrawn — the descriptor pool
  turned out to be one live PTP descriptor).
- `0x0805c268`–`0x0805c29c`: tail scalars — u16 pair table
  `(0xffff,0),(1,0),(4,2),(8,6),(12,10),(32,16),(128,64)` (bitmask or
  interval pairs) then trailing config bytes.

## `0x08057f00`–`0x08058088` — preset data, not a HID keymap

*Correction (Ghidra reassessment):* the earlier "keyboard HID keymap"
identification was wrong — this region is widget/mode preset data:

- `0x08057fb4`–`0x08058087`: the **MIDI_DRUMS factory preset blob** —
  21×10 B records consumed by cb3 `0x0804218c` (literal `0x0804241c`
  → `0x08057fb4`). The "keycodes 0x24–0x33" previously read as HID
  usages are drum/preset fields. See `data-tables.md`.
- `0x08057f00`–`0x08057fb4`: ~10-byte records ahead of the blob —
  likely sibling preset records (piano/DUBSPOT-family); the earlier
  "keycode `0x3c`–`0x48` + incrementing index" pattern is consistent
  with preset record fields, not HID items.
- `0x08058085`–`0x08058088`: the last bytes abut the PTP descriptor at
  `0x08058088` — no separate "usage-page marker" entry; that reading
  was a boundary artifact.

The keyboard-emitter path consumes mode descriptors / widget tables
elsewhere (`0x0804241c` literal load is the preset blob, not a keymap).
