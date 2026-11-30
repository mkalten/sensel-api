# Sensel Morph Bluetooth LE

Everything verified about the Morph's BLE interface: what the module
advertises, the GATT layout, the live touch-data stream on the notify
characteristic, the connection lifecycle on macOS, and — just as
important — what does **not** work.

Sources: firmware analysis (`../firmware/analysis/`, esp. journal
entries `ble-uart-wire-detail`, `ble-streaming-path`,
`ble-crumbs-resolved`, `ble-live-capture`, `ble-stream-decode`,
`ble-write-path-refuted`, `ble-hold-mode`, `ble-tool-consolidation`)
and five live hardware
sessions via `sensel-tools/sensel-ble` on device `SM01172411850`
(fw 0.19.216).

The module is a Nordic nRF51-era part (inferred — see
[hardware.md](hardware.md#ble-module--nordic-nrf51822)) that bridges
the Morph's USART2 link to BLE. Its job is to turn Morph touch data
into **BLE HID reports** for the host OS; the vendor UART service is a
secondary data path.

---

## Advertising

- Advertises as **`morph-XXXX`** — last 4 digits of the serial
  (`SM01172411850` → `Morph-1850`).
- Advertised service UUIDs: `0x1812` (HID) and `0x0e5a`.
- BLE 4.0 LE era (matches the nRF51/SoftDevice S110 inference).
- **Short advertising window**: the module only advertises briefly
  after wake and stops when connected. "Sleep" affects *advertising*
  only — an established link is stable (see Behavior notes).
- A connected device does not advertise, so once macOS holds the
  link as HID, scan-based discovery finds nothing.

## GATT layout

Only two services exist in GATT:

| Service | Contents |
|---|---|
| `0x180a` Device Information | Manufacturer Name = "Sensel"; PnP ID `02 2f 2c 04 00 03 00` → VID `0x2c2f` (self-assigned, not SIG-registered) |
| `03b80e5a-ede8-4b33-a751-6ce34ec4c700` (vendor, the `0e5a` UUID) | UART-style characteristic pair, both sharing UUID `7772e5db-3868-4112-a1a9-f2669d106bf3` |

Characteristics (handles verified on hardware):

| Handle | Properties | Direction | Content |
|---|---|---|---|
| 15 | read + **notify** + write-without-response | device→host | live touch-data stream (below); plain GATT read returns a static 16-byte value `89 00 01 00 02 00 00 00 1c 00 00 01 00 00 88 f7` |
| 18 | **write** (with response) | host→device | accepts writes; no register-protocol replies observed |

Notes:

- **`0x1812` is advertised but no HID service exists in GATT** —
  advertising-only, presumably so the OS treats the device as HID.
- **Notify requires a bonded link**: the CCCD subscribe fails on an
  unbonded connection. On macOS, bleak cannot pair programmatically —
  pair once via System Settings, then reconnect. The bond persists
  across sessions.

## The notify data stream (decoded)

While touching the Morph, handle 15 emits **~10–45 packets/second** of
a compact binary stream:

```
<hdr>  <seq> <slot> <field> <val>   ×N records
```

One header byte followed by N 4-byte records `<seq> <slot> <field>
<value>` — observed lengths 5, 9, 13 bytes (N=1,2,3); the header byte
is a counter in the `0x80`–`0xbf` range, **not** a record-type
selector. `seq` increments in +5 steps — likely a frame/sample
counter.

A second record class interleaves with the touch records: slots
`0x90`–`0x94` carrying field `0x3c` — prime accelerometer candidate
(the Morph carries an LIS2DH on I2C1 @ `0x18`).

### Decoded field semantics

Established by scripted-touch correlation (idle → center hold →
left→right drag → opposite corners → two fingers; capture
`sensel-tools/sensel-ble/captures/scripted-01.txt`, 2934 packets) and
live multi-finger sessions:

| Byte | Meaning | Evidence |
|---|---|---|
| `slot` `0xb0+n` | **contact slot index** (n=0..4 → up to 5 simultaneous fingers; fingers beyond 5 are dropped) | `0xb1` activates only during multi-finger phases; 5 live slots observed simultaneously |
| `field` `0x48` | **X position, 0–127** (left→right) | monotonic 7→127 ramp during drag |
| `field` `0x4a` | **Y position, 0–127** | corner holds gave complementary extremes (4,123) vs (123,6) |
| `field` `0x68` | aux value, noisy 0–127 | jumps 1→127 on held fingers — **not** clean pressure; pressure/size candidate, open |
| `0x6a`/`0x4c`/`0x6c` | second field triplet | interleaves with the `{0x48,0x68,0x4a}` triplet per contact; sometimes updates slower than position; semantics **open** |
| `slot` `0x90`–`0x94`, `field` `0x3c` | non-touch class (accel/hall?) | appears in denser multi-contact traffic; untested with tilt |

- Both `hdr=0x80` and `hdr=0x8x` packets carry the same
  `{0x48,0x68,0x4a}` position triplet — the header is just a counter.
- Position range is **0–127 on both axes**: over the 160 mm width
  that's ~1.25 mm/unit if linear — far coarser than the raw contact
  pipeline. This is the **BLE-HID data path**: the module converts
  Morph touch into BLE HID reports for the OS, so the stream is a
  reduced-resolution view, not raw contacts.

## Host→device path: conclusively refuted for raw register framing

The Morph firmware parses the **same framed register protocol** on
USART2 as on USB CDC — so the obvious hypothesis was that the vendor
UART pair is a transparent BLE↔USART2 bridge giving full register
access over BLE. **Extensive live testing refuted this:**

During **active touch streaming** (~60s sessions, dozens of writes),
every framing variant written to handle 18 (with-response) and
handle 15 (write-without-response) produced **zero non-data replies**:

- `81 f2 02`, `81 00 06` (S3NS31 magic read) — raw register reads
- `81 b9` — module serial-read register
- `c0 … c0` — SLIP framing (the DFU-tunnel `0xb6` format)
- `01 b2 01 02 f2 02 00` — the module-bound frame format
- `01 71 01 64 64` — register *write* attempt

Every RX packet matched the normal `ble-data` pattern — no
`01`/`03`/`05`/`07` register frames, no module replies, nothing.
Conclusion: the UART service is a **device→host data pipe only**; the
module's write characteristic is for its own config/DFU handshake or
is inert.

`sensel-ble probe --interactive` (or `--script`) remains as the
manual tester: it fires arbitrary hex and flags anything that isn't
`ble-data` as `<<< INTERESTING`.

## Connection lifecycle on macOS (verified)

- **Pairing is one-time.** The bond persists across sessions; the
  tool caches the device address in `.sensel-ble-device` (gitignored)
  and connects directly without scanning.
- **The link does not sleep while held.** A subscribed client idle
  for >50 s (likely much longer) keeps the connection; touch data
  resumes on contact. Only *advertising* stops when connected/idle —
  earlier "device sleeps / stream dies" observations were data
  stopping, not link drops.
- **macOS auto-connects the bonded device as BLE HID** the instant it
  advertises, and the module accepts only one link — so a tool that
  connects *after* macOS loses every time. The HID-held connection is
  **invisible to CoreBluetooth**
  (`retrieveConnectedPeripheralsWithServices` returns nothing for the
  vendor service) and **cannot be disconnected programmatically**
  (no public API, no `blueutil`).
- Winning the connect race is not possible in practice: bluetoothd's
  auto-connect is internal and always beats an app's XPC path.
- **Working workflow**: if the device shows as a mouse in System
  Settings → Bluetooth, disconnect it there once, then run the tool —
  it connects via the cached address with no scan. `contacts --hold`
  keeps the link for the life of the process (auto-reconnect on
  drops), which prevents macOS from grabbing it *while running*, but
  does not help across separate runs — between runs the device is
  free to be taken as HID again.
- Connect order in `morph_client()`: cached/`--address` →
  CoreBluetooth connected-peripheral check → scan-and-connect race
  (fires `connect()` on first advertisement). The notify subscribe
  inside `morph_client` doubles as the bond check — a failed CCCD
  write means the link isn't bonded.

## Firmware side (Morph ↔ module, USART2)

For completeness — what the Morph firmware does on USART2 (full wire
primitives in [hardware.md](hardware.md#ble-module--nordic-nrf51822)):

- **USART2** `0x40004400`, PD5/PD6 + RTS/CTS, 115200 8N1, IRQ38, DMA
  ch6 RX (144-byte ring) / ch7 TX; protocol is polled, IRQ only
  clears error flags. Armed in **both** application and boot images —
  the BLE module stays reachable in update mode.
- Module-bound frames `{0x01,0xb2,cmd,len,payload,0x00}` (sent via
  `0x080383e0`, gated by BLE claim flag `0x200013c1`):
  - cmd 1: 8-byte HID report staging buffer `0x200013d4`
  - cmd 2: 19-byte USB HID EP3 report buffer `0x2000c6fc`
  - cmd 3: ≤64-byte chunks of the USB-MIDI IN ring `0x2000c5dc`
- BLE control registers (host-visible over USB): `0xb0`/`0xb1` version
  reads (1-byte replies), `0xb2` BLE_EVENT, `0xb3` claim/pair frames,
  `0xb5` DFU GPIO strobe (PD2, no UART frame), `0xb6` SLIP packet
  tunnel (6-byte module replies), `0xb9` advertising serial (4-byte
  read). `0xb7`/`0xb8` are implemented file-backed registers but have
  **zero regfile readers** — inert shadow storage with no firmware
  consumer.
- Boot carries the full link stack too: USART2 armed at board init,
  vectored IRQ38 → `0x08015aac` (IRQ39 is USART3 → dead default
  `0x0801a851`), autonomous pair/poll/reset machine `0x0801838c` on
  TIM7 IRQ55, BLE opcodes `0xf5`–`0xfb` (pair/reset/DFU/firmware/serial)
  dispatchable through the register protocol.
- TIM7 IRQ `0x080386b0` runs the autonomous module handshake: emits
  `0xb3` pair frames when unclaimed, polls `0x81` status for reply
  byte `2`, pulses module-reset GPIO after ~30 failed polls.

## Tooling

Single tool: `sensel-tools/sensel-ble/sensel-ble.py` (bleak backend,
`.venv`):

```sh
./sensel-ble.py scan|info|dump|read|notify|write   # GATT-level census
./sensel-ble.py regread <reg> [size]               # register-tunnel probe
./sensel-ble.py regwrite <reg> <hex>               # (flash/RDP/reset refused)
./sensel-ble.py bleinfo                            # safe-reg snapshot probe
./sensel-ble.py contacts [--json|--raw|--all] [--duration SEC] [--hold]
./sensel-ble.py probe [--interactive|--script|--send HEX]
./sensel-ble.py capture [--duration SEC] [--out FILE]
```

- `contacts` reconstructs live contacts: slots 0–4 with x/y/aux,
  `END` on lift-off; `--json` = JSON Lines, `--all` adds the
  `0x90`–`0x9f`/`0x3c` class, `--duration` bounds the session,
  `--hold` auto-reconnects while running.
- `probe` fires arbitrary hex at the write char while annotating all
  RX (`ble-data` vs `<<< INTERESTING`).
- `capture` logs every packet as `ms  hex  | decoded`.
- `notify` annotates decoded frames inline: `ble-data` stream packets,
  register-protocol replies, and `0xb2` module-bound frames.

## Open questions

1. Field `0x68` identity — it jumps 1→127 on held fingers, so it's
   **not** clean pressure; contact size/shape or a raw sensor byte
   are the remaining candidates. Second triplet `{0x6a,0x4c,0x6c}`
   semantics also open (updates slower than position).
2. Whether the 0–127 position range is linear mm, a HID-relative
   encoding, or mode-dependent. Ground-truth correlation with the USB
   contact pipeline would settle this.
3. Whether **any** host→Morph path exists over BLE — raw register
   framing is conclusively refuted; remaining candidates are the
   module's own protocol (unknown firmware) or a claim sequence a
   central can't inject.
4. Whether macOS actually receives BLE HID reports from the module
   (the notify stream is likely a mirror — check if touching the
   Morph moves the cursor).
5. The `0x90`–`0x94`/`0x3c` record class — accelerometer (tilt test
   pending) vs. hall/other sensor.
6. Whether any field carries pressure — needs a controlled
   single-finger press-hard-vs-light test.
