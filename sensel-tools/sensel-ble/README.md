# sensel-ble

BLE census/evaluation tool for the Sensel Morph's BLE module, using
[bleak](https://github.com/hbldh/bleak) (CoreBluetooth on macOS).

The module advertises as `morph-XXXX` (last 4 digits of the serial,
e.g. `SM01172411850` → `Morph-1850`) with service UUIDs `0x1812` (HID,
advertising-only — no HID service exists in GATT) and `0x0e5a` (a
128-bit vendor service `03b80e5a-ede8-4b33-a751-6ce34ec4c700` with a
UART-style characteristic pair: read+notify / write). The Morph
firmware parses the **same register protocol** on the module's USART2
link as on USB CDC, so the vendor pair can act as a BLE tunnel to the
Morph register file — `regread`/`regwrite`/`bleinfo` below implement
that. See "Register tunnel" for the wire formats and caveats.

## Setup

```sh
python3 -m venv .venv
.venv/bin/pip install bleak
```

## Usage

```sh
./sensel-ble.py scan [--timeout SEC] [--name PREFIX]
./sensel-ble.py info [--timeout SEC] [--name PREFIX] [--address ID]
./sensel-ble.py dump [--timeout SEC] [--name PREFIX] [--address ID] [--pair]
./sensel-ble.py read <uuid|handle> [--timeout SEC] [--name PREFIX] [--address ID]
./sensel-ble.py notify <uuid|handle> [--duration SEC] [--timeout SEC] [--name PREFIX] [--address ID]
./sensel-ble.py write <uuid|handle> <hexbytes> [--no-response] [--timeout SEC] [--name PREFIX] [--address ID]
./sensel-ble.py regread <reg> [size] [--wait SEC] [--timeout SEC] [--name PREFIX] [--address ID] [--pair]
./sensel-ble.py regwrite <reg> <hexbytes> [--wait SEC] [--timeout SEC] [--name PREFIX] [--address ID] [--pair]
./sensel-ble.py bleinfo [--wait SEC] [--timeout SEC] [--name PREFIX] [--address ID] [--pair]
./sensel-ble.py contacts [--json|--raw|--all] [--duration SEC] [--hold] [--timeout SEC] [--name PREFIX] [--address ID]
./sensel-ble.py probe [--send HEX ...] [--script|--interactive] [--handle N] [--no-response] [--watch SEC]
./sensel-ble.py capture [--duration SEC] [--out FILE] [--timeout SEC] [--name PREFIX] [--address ID]
```

- `scan` prints name/address/RSSI/advertised UUIDs/manufacturer data.
- `info` connects and dumps the GATT table (services + characteristics
  with R/W/N/I properties).
- `dump` = GATT table **plus** reads every readable characteristic in a
  single connection (the device sleeps quickly between connections).
- `uuid` arguments accept 16-bit short forms, full 128-bit UUIDs, or a
  decimal **handle** (needed for the vendor characteristic, whose UUID is
  shared by two characteristics — use handle `15` for read+notify,
  `18` for write).
- `--pair` requests bonding after connecting — on macOS this is not
  implemented by bleak; pair via System Settings instead, then reconnect.
- `notify` annotates decoded frames under each hexdump: register-protocol
  replies (`reg-read`/`reg-stream`/`reg-ack`) and module-bound
  `{0x01,0xb2,cmd,…}` data-mirror frames (cmd 1 = 8-byte HID report
  staging, 2 = 19-byte USB HID EP3 buffer, 3 = ≤64-byte USB-MIDI ring
  chunk — firmware-decoded, see `firmware/analysis/journal.md`
  `ble-crumbs-resolved`).
- `contacts` reconstructs live touch contacts from the notify stream:
  slots `0xb0`–`0xb4` (up to 5 fingers) with x/y (0–127) and aux fields,
  `END` events on finger lift-off. `--json` = JSON Lines, `--all` also
  shows the `0x90`–`0x9f`/`0x3c` record class, `--hold` auto-reconnects
  for the life of the process.
- `probe` subscribes to the stream and fires arbitrary hex at the write
  characteristic (default handle 18 = write-with-response; `--handle 15`
  or `--no-response` for write-without-response). `--script` fires the
  built-in register/module framing battery; `--interactive` accepts hex
  lines on stdin. Anything that isn't the normal `ble-data` pattern is
  flagged `<<< INTERESTING`.
- `capture` logs every notify packet as `ms  hex  | decoded` and can
  append raw hex to `--out FILE`.
- All stream commands connect through `morph_client()`: cached address
  (`.sensel-ble-device`, gitignored) → CoreBluetooth
  connected-peripheral check → scan-and-connect race on first
  advertisement. The subscribe doubles as the bond check.

## Register tunnel (BLE → Morph registers)

Firmware analysis shows the Morph parses the **same framed register
protocol** on the BLE module's USART2 link as on USB CDC (transport loop
`0x0802ff8c` polls CDC, UART, USART2, and BLE-ring channels alike), and
the module's vendor UART pair is a byte-transparent bridge in the
firmware's model. The commands above therefore speak the standard
protocol:

- read request: `81 <reg> <size>` — size 1–7 = fixed read, `0`/omitted =
  variable-size read (`81 <reg> 00`)
- read reply: `01 <reg> <size_le16> <payload> <chk8>` (variable/stream:
  `03 <reg> 00 <lenword> <payload> <chk8>`, lenword bit15 = more chunks)
- write request: `01 <reg> <size> <payload> <chk8>` → ack `05 <reg>`
- `chk8` = low 8 bits of the payload byte sum (advisory, not enforced)

`bleinfo` reads, in one connection: `0xf2` hall signature, `0x70`/`0x71`
battery status/percentage, `0xf0` battery mV, `0xec` error code,
`0xd1` firmware mode, `0xd5` device-info string.

**Live-test results (bonded link, touch session):**

- **Notify = live touch-data stream.** While touching the Morph, the
  read+notify characteristic (handle 15) emits ~45 packets/sec: mostly
  13-byte packets = header byte + three 4-byte records
  `<seq> <reg> <field> <value>` where `reg` lands in the firmware's
  BLE_EVENT range `0xb0`–`0xb4` and values are 0–127; plus 5-byte marker
  packets with field `0x3c`. `notify` annotates these as `ble-data`.
  Raw capture: `captures/notify-touch-2025.txt` (893 packets).
- **Host→device writes produce no register replies — conclusively
  refuted.** During active touch streaming (~60 s sessions, dozens of
  writes), every framing variant produced zero non-data replies:
  raw register reads (`81 f2 02`, `81 00 06` S3NS31 magic, `81 b9`),
  SLIP framing (`c0 … c0`), the module-bound frame
  (`01 b2 01 02 f2 02 00`), and a register write (`01 71 01 64 64`).
  The vendor UART pair is a **device→host data pipe only**; the write
  characteristic is for module config/DFU or inert. `probe` remains as
  the manual tester for any future framing idea.
- `regwrite` refuses `0xc0`–`0xc9`, `0xca` (flash/RDP/page-0
  writer) and `0xed` (DFU reset) outright; everything else is allowed —
  BLE register writes are NOT covered by the official API's guardrails.
- BLE module DFU exists (`0xb5` PD2 GPIO strobe, `0xb6` SLIP packet
  tunnel, `0xb9` status; `0xb7` has no call site in firmware) but is not
  implemented here — it needs the SLIP-framed packet protocol and is
  brick-risk territory.

## Gotchas (macOS)

- The device advertises only in a short window after wake; a connected
  device does not advertise. The **link itself is stable while held** —
  a subscribed client can idle indefinitely and data resumes on touch;
  only the *advertising* stops.
- macOS auto-connects the bonded device as BLE HID the instant it
  advertises, and the module accepts only one link. The HID-held
  connection is invisible to CoreBluetooth and can't be dropped
  programmatically — if the device shows as a mouse, disconnect it once
  in System Settings → Bluetooth, then run the tool.
- Pairing is one-time: the bond persists across sessions and the
  address is cached in `.sensel-ble-device`, so later runs skip
  discovery entirely. `--hold` keeps the link for the life of the
  process (useful for long sessions; it does not prevent macOS from
  grabbing the device between runs).
- The notify characteristic requires a bonded link; subscribe fails on
  an unbonded connection.
