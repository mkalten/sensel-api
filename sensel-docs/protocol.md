# The Sensel Morph USB Protocol

> **Provenance**: this document originates from the
> [Sensel-Morph-Liberation](https://github.com/GolanLevin/Sensel-Morph-Liberation)
> project (MIT license, Golan Levin) and is included here because it documents
> device information not covered by Sensel's original documentation, edited
> here to focus on the wire protocol itself. Paths such as
> `python/tools/decode_pressure.py` and `captures/pressure/` live in that
> project and are not included here.


![Composite image showing successful capture of contacts, labels, and pressure information from the Sensel Morph](img/sensel_example2_composite.png)<br/>*Composite image showing successful capture of contacts, labels, and pressure information from the Sensel Morph.*

---

## Overview

**This document compiles the low-level protocol information needed to talk to a Sensel Morph touchpad *without* the original Sensel SDK**. It explains how the device appears over USB, how its serial register protocol is framed, how live frames are structured, and how pressure, labels, contacts, and accelerometer values are represented on the wire. The register map itself — every known register with addresses, defaults, and verification status — lives in [registers.md](registers.md); this document covers only what is needed to parse the byte streams.

The intended reader is someone building or maintaining alternate Morph tools: tools like Python transmitters, Processing sketches, p5.js receivers, Max/TouchDesigner bridges, or other creative-coding integrations. The goal is practical: show what bytes to send, what bytes come back, and what assumptions our current tools make.

This information combines live-device measurements, serial captures, and comparison with Sensel's public SDK examples, cross-checked against the device firmware. The notes below are empirical protocol notes, not an official Sensel specification; where behavior has only been tested on one device, that is stated explicitly.

These notes are measured against Morph serial number `2044B8374E33` on macOS. The transport used here is the USB CDC (Communications Device Class) ACM (Abstract Control Model) serial device: `/dev/cu.usbmodem2044B8374E331`.

---

## USB Enumeration

This section describes how the Morph identifies itself to the operating system. It is useful when choosing the right transport path: the device exposes HID interfaces, but our raw data work uses the USB CDC serial interface.

- VID:PID: `2c2f:0003`
- Product: `Sensel Morph`
- Manufacturer: `Sensel`
- USB device version: `2.00`
- Speed: full speed, 12 Mbps
- Configuration count: `1`
- Max power: `100 mA` (descriptor `bMaxPower=0x32`, self-powered `bmAttributes=0xc0`)
- CDC serial node: `/dev/cu.usbmodem2044B8374E331`
- Alternate macOS tty node: `/dev/tty.usbmodem2044B8374E331`
- macOS HID services start for Trackpad, PTP, and Digitizer.
- `MIDIServer` takes exclusive ownership of the composite USB device, which explains Chrome/WebUSB-style failures but does not prevent CDC serial access.

Firmware-verified enumeration details (application image, flash `0x0805a728`+): the device/config descriptors, HID report descriptors, and string table are static in flash, but **string index 3 (iSerialNumber) is patched at runtime** — `DEVICE_PROP.Init` (`0x0804cf65`) builds the serial string in RAM at `0x200011f0` from the chip UID, which is why the CDC node name contains the board serial. The firmware uses the ST `STM32F3 USB-FS-Device` library (`DEVICE_PROP` table at flash `0x0805c114`); the USB ISR is `0x08043038` (IRQ20 — an identical-body twin exists at `0x0804d24c`), endpoint callbacks dispatch through RAM tables at `0x20001218`/`0x20001238`. **There is no EP0 vendor-request path** — all class/vendor `bmRequestType` requests stall; protocol traffic must use the interfaces below.

Observed USB interfaces and endpoints (config descriptor at flash `0x0805a8a4`, 249 bytes, 7 interfaces; names from string indices):

| Interface | String | Class / subclass / protocol | Purpose | Endpoint(s) |
|---:|---|---|---|---|
| `0` | Sensel Dev Port | `0x02 / 0x02 / 0x01` | CDC ACM control (IAD function) | `0x81` IN interrupt, max packet `8`, interval `255` |
| `1` | Sensel Dev Port | `0x0a / 0x00 / 0x00` | CDC ACM data — **the register-protocol channel** | `0x02` OUT bulk, max packet `64`; `0x82` IN bulk, max packet `64` |
| `2` | Sensel Trackpad | `0x03 / 0x01 / 0x02` | HID boot mouse / trackpad | `0x83` IN interrupt, max packet `19`, interval `1` |
| `3` | Sensel MIDI | `0x01 / 0x03 / 0x00` | USB MIDI streaming | `0x04` OUT bulk, max packet `64`; `0x84` IN bulk, max packet `64` |
| `4` | Sensel Digitizer | `0x03 / 0x00 / 0x00` | HID digitizer | `0x85` IN interrupt, max packet `64`, interval `1` |
| `5` | Sensel PTP | `0x03 / 0x00 / 0x00` | HID PTP / touch reports | `0x86` IN interrupt, max packet `64`, interval `1` |
| `6` | Sensel Trackpad | `0x03 / 0x00 / 0x00` | HID gamepad (report ID 7: X/Y/Z/Rz axes + 16 buttons) | `0x87` IN interrupt, max packet `19`, interval `1` |

The "Sensel Dev Port" name belongs to the CDC function (IAD `iFunction=4`), not a separate interface — the register protocol enters the firmware as CDC bulk-OUT traffic on EP `0x02`, drains into a ring buffer (context `0x200021d0`), and is dispatched by the transport loop at `0x0802ff8c` alongside UART and BLE channels. CDC defaults to 115200 8N1 line coding (stored at `0x0805c14c`).

HID report contents (from the report descriptors): IF2 "Trackpad" is multi-report — report ID 1 mouse (5 buttons, relative X/Y), ID 2 keyboard (modifiers + key array), ID 6 digitizer collection, ID 8 consumer/media keys, plus feature reports; IF4 "Digitizer" carries pen (tip/proximity/barrel/eraser + X/Y + pressure) and touchscreen-finger collections with vendor feature reports; IF5 "PTP" is a Windows-Precision-Touchpad-style descriptor (mouse report ID 2 + touch-pad finger collections with confidence/tip-switch/contact-ID/X/Y); IF6 is a gamepad (report ID 7).

Passive reads from the CDC serial device produce no unsolicited bytes; the device responds when the host sends register commands.


---

## Serial Register Framing

The Morph's useful control/data path is a small request-response register protocol over USB serial. The host sends register read/write commands, and the device replies with an acknowledgement, payload size, payload bytes, and a simple checksum.

Fixed register read:

```text
host -> device: 81 <reg> <size>
device -> host: 01 <reg> <size_le16> <payload> <checksum>
```

Fixed register write:

```text
host -> device: 01 <reg> <size> <payload> <checksum>
device -> host: 05 <reg>
```

Firmware-side write semantics (application image, instruction-verified — full detail in [registers.md](registers.md)):

- Byte2 of the command head selects direction: `!= 0` → write engine `0x0802f608`; `== 0` → extended-framed handler `0x0802e82c`, reached via opcode dispatcher `0x08030132` (opcode bit7 set → read engine `0x0802f068`; opcode `<0x80` with byte2 `0` → `0x0802e82c`; else normal write). `0x0802e82c` special-cases the virtual/flash-window registers — LED `0x80`, BLE `0xb6`/`0xb9`, flash windows `0xc0`–`0xc7`/`0xca`, `0xe2` — before the table engines. A multi-register write walks consecutive register addresses, consuming one payload byte per address. The module-side USART2 wire protocol behind `0xb5`–`0xb9` is decoded in [hardware.md](hardware.md#ble-module--nordic-nrf51822).
- The trailing checksum is `sum(payload) mod 256`; on mismatch the firmware logs error 6 **but writes anyway** — it is advisory, not enforced.
- Multi-byte registers accept partial writes: unwritten byte lanes keep their current values. Range-checked registers reject out-of-bounds values with status 2; writes to read-only registers return status 3. Status codes are observable via `0xec` `ERROR_CODE`.
- `0xe0` value 1 performs `SOFT_RESET` by restoring ~160 factory defaults into the register file; `0xed` value 1 arms the DFU reset (`0xdeadbeef` → `0x2000fff8`, then AIRCR system reset → STM32 ROM bootloader).

Variable-size register read:

```text
host -> device: 81 <reg> 00
device -> host: 03 <reg> 00 <size_le16> <payload> <checksum>
```

Variable-size register write (from the SenselApp's `Assembly-CSharp.dll`; used for the flash/overlay machinery — not part of the official SDK's public surface):

```text
host -> device: 01 <reg> 00 04 <len_le32> <chk8>                  (9-byte header)
host -> device: 01 <reg> 00 08 <len_le32> <offset_le32> <chk8>    (13-byte header)
device -> host: 07 <reg>                                         (header acknowledgement)
host -> device: <chunk_lenword_le16> <chunk_payload> <tail8>      (repeated chunks)
device -> host: 07 <reg>                                         (after each accepted chunk)
```

Both boot and application write handlers accept the 4-byte parameter form (`len` only, initial offset zero) and the 8-byte parameter form (`len` plus initial offset). For overlay flash writes the SenselApp uses the offset form; see [overlays.md](overlays.md). `len` is the total payload length in bytes.

The firmware pins down two details:

- `chk8` is the low 8 bits of the sum of the parameter bytes only — the four `len` bytes for the short form, or the four `len` bytes plus four `offset` bytes for the long form. It does **not** include the `01 <reg> 00 <param-count>` command head. This is visible in both write handlers; cross-check against a write capture before implementing new writer tooling.
- Payload data is not an unframed byte stream. Each chunk starts with a little-endian 16-bit length word. Its low 15 bits are the number of payload bytes written for that chunk; the firmware then consumes that many payload bytes **plus one trailing byte**. The trailing byte is the host's per-chunk additive checksum — `sum(payload) mod 256`, sent by `sensel-lib`'s `_senselWriteRegVS` — but **neither firmware image verifies it**: both read `len+1` bytes into staging and pass only `len` to the sink (app `0x0802eb3c`→`0x08038abc` with `r3=len&0x7fff`; boot chunk reader `0x08013e5c` returns payload length only). It is wire-format dead weight on the write path — tolerated arbitrary values will be accepted. Bit 15 is a continuation marker only in open-ended mode (`len` zero): set means more chunks follow, clear marks the final chunk. For a nonzero declared `len`, bit 15 is ignored and the transfer ends after the declared byte count.

Observed host tooling uses chunks of at most 512 bytes. Firmware validates the region and total `len` against the region size; the remaining guards are genuinely absent (see the firmware-side robustness findings below).

Extended-handler internals (`0x0802e82c`, application image, instruction-verified): after the `N` parameter bytes it reads a payload-length byte, then up to **four continuation frames** — each `{u16 len|bit15, payload, chk8}` individually checksum-verified with a receive timeout. Bounds are register-specific, not generic: window registers `0xc0`–`0xc7` are checked against a per-register size table (`0x08038918`), `0x80` accepts at most 24 bytes, and any other register is NAK'd with `07 <reg>`. Per-register sinks: `0xc0`–`0xc7`/`0xca` → window-write `0x08038abc` (offset masked `&0x7ff` + base, memcpy into the `0x2000bbd4` flash-page staging buffer, `07` ACK per chunk) — **except `0xca`, which has no region case and falls into the writer's generic path that erases+reprograms flash page 0 (`0x08000000`, the boot image) with no bounds check; see registers.md**; `0xb6`/`0xb9` → checksum-verifying byte streamer `0x08038398`; `0x80` → memcpy into a 24-byte staging buffer at `0x2000c3dc`; `0xe2` → tagged-blob fetch `0x0804c698` keyed by register-file byte `+0x8e`.

### Firmware-side write implementation facts

The exact byte-level state machine for both images:

- The first byte after the command head is the parameter-block byte count `N` (4 or 8); the device then reads `N` parameter bytes plus the checksum byte. `N=4` encodes only the total length (little-endian, initial offset implicitly zero); `N=8` encodes total length then initial offset (both little-endian). The offset is a byte offset into the logical region and persists across chunks: each chunk is written at `initial_offset + bytes_already_written`.
- The total length is validated once against the region's static size; the error byte is `08` (the acknowledgement byte is `07`, usually followed by the region echo). There is **no** check of `offset + len <= region_size`, so a nonzero initial offset can push the tail of the write beyond the end of the region.
- The `07`+region acknowledgement is emitted **before the parameter checksum is actually verified**, and a checksum failure exits silently with no error byte — the host can observe an ACK followed by silence. Do not treat the header ACK as proof the parameter block was accepted.
- Each accepted chunk is ACKed with `07`. Chunk writes use a read-modify-write cycle over a complete 2048-byte flash page staged in RAM. There is **no** per-chunk page-crossing guard and no bounds check on the chunk length inside the writer: a chunk that crosses a page boundary or an oversized length corrupts the staging logic (an unsigned subtraction underflows into a huge copy length). Host chunking rules below are therefore mandatory, not advisory.
- In the boot image, write failures inside the encrypted-region (`0xc4`/`0xc7`) write path are not propagated: the caller ACKs the chunk regardless, so an ACK is not proof of successful decryption+programming.
- Zero-length chunks are retried internally (up to four times in the boot handler) before the handler gives up; an abort flag byte can terminate the transfer silently.
- Unknown region values outside the implemented dispatch are silently skipped — no error byte is returned.

These are firmware behaviors, most of them robustness weaknesses. They are documented so host software can compensate; do not rely on the firmware to reject malformed writes.

### Host-side write guards (MUST)

Because the firmware-side checks are incomplete, host implementations must enforce all of the following locally before and during a write:

- validate that the target region is one the active image actually accepts;
- validate `offset + len <= region_size` using the authoritative region size;
- keep every chunk inside one 2048-byte flash page: `(offset % 0x800) + chunk_len <= 0x800` for the current offset of that chunk;
- use chunks no larger than the observed 512-byte host convention unless firmware support for larger chunks is proven;
- wait for the two-byte `07 <reg>` acknowledgement after the header and after each chunk before sending more data;
- treat erase/program latency as expected behavior and use timeouts/retries rather than blind retransmission.

These are conservative host-side robustness rules. Analysis may have missed another validation path, but relying on checks the firmware does not perform would risk wraparound writes, corrupted neighboring pages, or bricking.

### Chunked flash-region reads (hardware-validated, firmware 0.19.216)

Large regions — the flash block `0xc0`–`0xc7` — do not answer with a single response. After the same 3-byte initial request (`81 <reg> 00`), the device streams the region **autonomously** in chunks; the host sends nothing further:

```text
host -> device: 81 <reg> 00
device -> host: 03 <reg> 00                       (ack bytes - appear exactly ONCE, at stream start)
device -> host: <lenword_le16> <payload> <chk8>   (chunk, repeated until the region end)
```

- `lenword`: the low 15 bits are the chunk payload length; **bit 15 set means more chunks follow**. The final chunk has bit 15 clear — a complete stream ends either there or when the known region size is reached; the device sends no explicit terminator, just silence.
- `chk8` is the low 8 bits of the chunk payload byte sum, as with fixed transfers.
- No host acknowledgement bytes are required or expected between chunks; the stream is entirely device-paced. The host must tolerate inter-chunk gaps (read with timeouts rather than failing on a momentarily empty buffer).
- Observed chunk sizes: 128 bytes for the overlay region `0xc5` (17,408 bytes in 136 chunks); the header region `0xc0` arrives as a single 52-byte chunk with bit 15 clear.
- The read-protected firmware region `0xc4` returns the 3 ack bytes and then **nothing** in the application firmware's normal command mode — acknowledgement without data is the signature of protection, not a protocol error. The mechanism is instruction-verified: the app's per-chunk read dispatch (`0x08038a14`, `0xc4` case at `0x08038aa6`) reads flash `0x0802b000+offset` into a bounce buffer but returns 0 bytes transferred — the bounce→destination copy is skipped, so the stream engine sees an empty chunk and terminates after the acks. Region `0xc7` is protected the same way (common path returns 0 for `0xc7` specifically). The protection is command-scoped, not memory-scoped: window `0xc5` serves the same flash bytes normally via wrapped offsets. Boot firmware instead exposes `0xc4` as an AES-encrypted view for the update readback path (see [firmware.md](firmware.md)).

#### Boot-image stream specifics (instruction-verified, boot `0x080140cc`)

The boot image's autonomous stream differs from the app's in three hardware-relevant ways:

- **lenword bit 15 is never set** — the continuation-flag branch is dead code (`cmp #128` on a value capped at 128). Every boot chunk looks like a final chunk; the host must terminate on the expected region length or stream silence, not on bit15.
- **mandatory per-chunk host byte** — after *every* chunk, including the last, the device blocks in a receive-with-abort-flag wait for one host byte before checking stream end (`0x08013e30`). The host must answer `0x01` after each chunk (the SenselApp's read-loop byte); without it the stream stalls and the next command's first byte is eaten as flow control.
- **dynamic stream length** (`0x08018618`) — every window `0xc0`–`0xc6` is gated on its region-base magic `!= 0xffffffff` and streams that region's **own-length field at base+4**: `0xc0`→`[0x08029004]` (36), `0xc1`→`[0x08020004]`, `0xc2`→`[0x08028004]`, `0xc3`→`[0x0802a004]`, `0xc5`→`[0x08070004]`, `0xc6`→`[0x0802a804]`; `0xc4`→`[0x08029018]` (the header's app-size field) instead. `0xc7` and all other regs return length 0 (empty stream). Any non-erased magic passes — including the `0x67452301` pre-write header — so a `0xc4` readback during update returns exactly the size field the host wrote, regardless of trial-boot state. Because `0xc5` streams its own-len rather than the nominal `0x15000` window size, stream reads never reach the overshooting top of the window.
- Chunks are at most 128 bytes and each `0xc4`/`0xc7` chunk is AES-256-ECB **encrypted** on read (key `0x2000018c`); a chunk whose length is not a multiple of 16 returns zero bytes and would stall the stream — host chunking must keep lengths %16 (128 and a %16 file size guarantee this).

### Random-access chunked reads (hardware-validated)

Alongside the autonomous stream, the device honors an 11-byte continuation-request form — a **stateless random-access read primitive**, verified on the overlay region:

```text
host -> device: 81 <reg> 08 <chunksize_le32> <offset_le32>
device -> host: 03 <reg> 00 <lenword_le16> <payload> <chk8>
```

(`08` at byte 2 is the parameter-byte count; bytes 3–6 are the requested chunk size as le32 — the SenselApp uses 32 — bytes 7–10 the byte offset.) The device answers with exactly the requested length at exactly the requested offset (verified: offset 0 size 64 returns `ca fe fe ed…`; arbitrary mid-region offsets correct), capping responses at 128 bytes. Unlike the autonomous stream, each response carries its own 3 ack bytes and bit 15 stays clear.

**App-context only.** The random-access form is implemented solely by the application image: its read engine (`0x0802f06e`) routes param-count `0` **and** `8` to the windowed engine (`0x0802ee3c`), which distinguishes the two modes internally. The boot/factory read dispatch (`0x080141ac`) branches **only** on param-count `== 0` — every nonzero count falls into the fixed-size register-file read, which emits `01 <reg> <count_le16>` plus register-file bytes and never consumes the 8 parameter bytes (they remain in the RX stream and desync the next command head). In boot context `81 <reg> 08 …` therefore returns a fixed-register response, not region data — use the autonomous stream form instead (`_senselReadRegVSStream` in sensel-lib).

**Mandatory flow control**: after consuming each response the host must write back a single byte `0x01` — the same byte the SenselApp writes in its read loop. Without it the device deterministically ignores the next request entirely (every-other-request silence, hardware-verified); with it, back-to-back random-access reads complete in ~5 ms each. This is the form the SenselApp's read loop uses, and the preferable basis for host extraction tooling: stateless, retryable, no stream-alignment concerns. Note the device does not enforce region boundaries in this mode — reads beyond a region's logical end return further memory content. On the read-protected firmware region `0xc4` even this form returns only the ack with zero payload in application command mode — protection applies regardless of read mode there.

### Wrapping offsets — the memory-safety boundary

The random-access read primitive performs **no bounds checking whatsoever** (hardware-verified on fw 0.19.216): the 32-bit offset field is added to the region window base with wrapping arithmetic and read as absolute memory. Consequences:

- **negative offsets wrap**: through window `0xc5` (base at flash `0x08070000`), an offset of `0xffff8000` (−32768 as signed) reads flash 32KB *below* the window base — the entire flash is readable this way, including the regions whose own commands (`0xc4` firmware, `0xc7` factory) are read-protected in application command mode. **The protection is command-scoped, not memory-scoped** — it filters region commands, not addresses. This is how the full flash extraction (`sensel-dump-flash --region fullflash`) works.
- **out-of-range reads crash the device hard**: reading at or beyond the flash end (rel `+65536` in window `0xc5`) or below the flash base (rel `< −458752`) produces a bus fault and hangs the firmware — the device stops responding until power-cycled. No permanent harm (reads can't corrupt flash), but extraction tooling must clamp offsets to the validated safe window **[−458752, +65535]** for region `0xc5`.
- the 128 bytes immediately below the window base (rel −128..−1) are erratic — reads there fail inconsistently; the extraction fills them with `0xff` (both neighbors are unwritten flash).
- empty flash reads are session-unstable above `0x08060000`: the same addresses return all-`00` in one session and all-`ff` in another. Both mean unwritten memory; within a session reads are consistent. The fullflash extraction confirms the free span: `0x0805c2a0`–`0x0806fff0` is all-`0xff` (~79 KiB — the usable code cave for patched-in firmware).

The checksum for fixed-size transfers is the low 8 bits of the payload byte sum.

---

## Registers and Variable-Size Transfers

The register map — every known register with addresses, sizes, measured defaults, and verification status, including registers Sensel never documented — is maintained in [registers.md](registers.md). All values the Liberation project measured on its device are integrated there. What follows here is only the wire-level detail needed to move register payloads around.

Most registers are fixed one- or two-byte values transferred with the framing shown above. Some registers return or accept larger payloads. These are used for strings, decompression metadata, LED arrays, and other data where the register command first reports a payload length.

Device serial number register `0x0f`:

```text
03 0f 00 10 00 53 4d 30 31 31 36 34 39 31 30 33 36 38 ff ff ff d4
```

Payload decodes as `SM01164910368` followed by three `ff` bytes.

Compression metadata register `0x1c` depends on scan detail; the payloads per detail level are tabulated in the pressure-compression section below. The SDK passes this metadata into the `senselDecompressionTriggerDetailChange` routine (provided by this repository's open decompressor).


---

## Contact Packet Fields

![sensel_example2_contacts.png](img/sensel_example2_contacts.png)

"**Contacts**" are the firmware's higher-level interpretation of pressure blobs: fingertip/palm-like records with IDs, centers, ellipses, boxes, peaks, and movement deltas. Contact mask register `0x4b` controls which optional fields are appended to every contact record, and therefore how many bytes each record occupies on the wire:

| Bit | SDK name | Bytes/contact | Fields |
|---:|---|---:|---|
| `0x01` | `CONTACT_MASK_ELLIPSE` | 6 | `orientation`, `major_axis`, `minor_axis` |
| `0x02` | `CONTACT_MASK_DELTAS` | 8 | `delta_x`, `delta_y`, `delta_force`, `delta_area` |
| `0x04` | `CONTACT_MASK_BOUNDING_BOX` | 8 | `min_x`, `min_y`, `max_x`, `max_y` |
| `0x08` | `CONTACT_MASK_PEAK` | 6 | `peak_x`, `peak_y`, `peak_force` |

The contact center, ellipse axes, deltas, and bounding-box coordinates use Sensel's `dims_value_scale` fixed-point convention (`raw / 256`). Empirically, `peak_x` and `peak_y` are an exception: in full `0x0f` captures they are whole millimeter-like active-area coordinates. Dividing peak coordinates by `256` places crosshairs near the canvas origin. Further contact-geometry quirks — firmware ellipses being one frame stale, degenerate bounding boxes — are documented in [notes.md](notes.md).

Ellipse display convention: Sensel's public Processing/openFrameworks examples rotate by `orientation`, then draw `minor_axis` as local X width and `major_axis` as local Y height. The packet fields are still parsed literally; this is a rendering convention.


---

## Frame Read

Live sensor data is delivered by repeatedly asking the scan-read register for one frame. Each frame starts with a content mask, so readers know which sections are present and how to parse the rest of the payload.

Frame read command:

```text
host -> device: 81 26 00
device -> host: 03 26 00 <payload_size_le16> <payload> <checksum>
```

The frame payload begins:

```text
<TT> <content_mask> <rolling_counter> <timestamp_le32> <content sections...>
```

Firmware-verified frame details (application image):

- `TT` is the frame type byte: `0x03` = polled read response (this command), `0x09` = async push, `0x0a` = buffered push under rate limiting. Async pushes are gated by a flag struct at `0x20001370` (+0 enable, +1 rolling counter, +4 TIM2-derived deadline, +8 rate-limit counter vs register-file `+0x20`) and by the TX-ring drain predicate — frames are skipped while the host hasn't consumed the previous one.
- `content_mask` bit order matches the section order below: `0x04` contacts, `0x08` accel, `0x01`/`0x02` pressure/label streams. The mask byte is published in the frame header; register `0x4b` `CONTACTS_MASK` additionally gates which *optional contact sub-fields* are emitted (see Contact Packet Fields).
- `timestamp_le32` is a TIM2-derived millisecond-ish counter (deadline `0x20001374` = TIM2.CNT + accumulator `0x20001350`), also latched by the haptics-trigger path.
- The trailing checksum is a single additive u8: every emitted payload byte is summed mod 256 into accumulator `0x2000138c`, except two fixed placeholder bytes `0xBE`/`0xEF` which are emitted but explicitly excluded (their contributions are subtracted). Append it as the final byte.
- Contact wire records are variable-width: each contact emits a 10-byte mandatory block `{id<<4|state, force, x, y, …}` plus optional sub-blocks gated by `CONTACTS_MASK` bits — `&1`→+10..15, `&2`→+16..23, `&4`→+24..31, `&8`→+32..37.

The SDK parses content sections in this order:

1. contacts, if `content_mask & 0x04`
2. accelerometer, if `content_mask & 0x08`
3. compressed pressure/labels, if `content_mask & 0x03`

Accelerometer section format:

```text
s16_le x_accel
s16_le y_accel
s16_le z_accel
```

The values are signed 16-bit little-endian counts. In the accelerometer-only captures, the rest magnitude is roughly `15500..16000` counts, so `15600` counts per g is the current working scale. With the Morph lying approximately flat, positive local Z points up. Accelerometer data gives roll/pitch relative to gravity, but cannot determine yaw around gravity.

With `frame_content_control=0x07` at medium detail, one captured frame had:

- payload size: `54`
- content mask: `0x07`
- checksum: valid
- one contact section
- remaining pressure/label compressed bytes: `30`

With high detail and pressure-only content (`scan_detail=0`, `frame_content_control=0x01`), a 40-frame burst was captured. Payload sizes were variable and compact: `9`, `16`, `17`, `25`, `26`, `36`, `38`, `39`, `41`, `42`, `45`, and `47` bytes in this run. All checksums were valid.


---

## HID Access Test

The Morph also exposes HID interfaces, which might look tempting for raw data access. Our tests found that HID could be opened from the normal local process, but did not yield useful reports, so CDC serial remains the reliable path for pressure frames.

In our restricted revers-engineering environment, hidapi enumeration worked but `open_path` failed for all Sensel HID collections.

From the normal local process, hidapi successfully opened one path per HID interface:

- interface `2`, usage page `1`, usage `2`
- interface `4`, usage page `13`, usage `2`
- interface `5`, usage page `1`, usage `2`

Polling those opened HID handles for 10 seconds returned zero input reports. So the current result is narrower than "macOS owns HID": direct open is possible from a normal local process, but hidapi did not receive reports in this test.

The CDC serial path remains the useful raw-frame path because it can request compressed pressure frames through documented register commands.


---

## Pressure Compression

![sensel_example2_contacts.png](img/sensel_example2_pressure.png)

Raw pressure frames are compact because the Morph does not transmit all `185 x 105` pressure pixels directly. Instead, it sends a compressed lower-grid image and metadata that tells the decoder how to expand it back to sensor size.

Status: decoded from `LibSenselDecompress.dll` and validated against the pressure-only captures in `captures/pressure/`. **Firmware-confirmed (application image)**: the encoder `0x08031ba4` uses the same 7/14-bit varint codec — first varint is a per-frame base read from register-file `+0x29`, an optional calibration LUT (`0x080478e4`) can transform values when enabled by regfile `+0x2a`, and emitted values clamp at `0x7fff`. A `0x00` byte is a mode-switch marker, not a terminator; the stream ends when `cols*rows` cells are filled.

Pressure frame bytes after the 6-byte frame header are a low-resolution pressure image encoded with a small custom RLE. It is compressed, but it is not encrypted.

The compression metadata register describes the low-resolution grid:

| Detail | Metadata payload | Low-res grid | Scale to sensor grid |
|---|---|---:|---:|
| medium, register value `1` | `00 00 2f 1b 04 04` | `47 x 27` | `4 x 4` |
| high, register value `0` | `00 00 5d 35 02 02` | `93 x 53` | `2 x 2` |

The compressed pressure body uses 7/14-bit unsigned varints:

```text
if first_byte & 0x80:
    value = (first_byte & 0x7f) | (second_byte << 7)
else:
    value = first_byte
```

The first varint is a per-frame base value. The stream then alternates between zero-run mode and value mode:

1. Start in zero-run mode.
2. In zero-run mode, read varint `n`, emit `n` zero cells, then switch to value mode.
3. In value mode, read varint `v`.
4. If `v != 0`, emit one nonzero cell with value `base + v` and remain in value mode.
5. If `v == 0`, emit nothing and switch back to zero-run mode.
6. Decoding is complete only when exactly `cols * rows` cells have been emitted and all compressed bytes have been consumed.

Example: the quiet baseline body `03 f5 09` decodes as base `3` followed by one zero run of `1269` cells, which exactly fills the medium `47 x 27` grid.

`python/tools/decode_pressure.py` implements this decoder. It decoded every pressure-only capture with zero failures and produced physically plausible centroids for the recorded gestures:

- top-left hold: about `(8, 6)` on the high `93 x 53` grid
- top-right hold: about `(87, 5)`
- bottom-left hold: about `(4, 48)`
- bottom-right hold: about `(87, 46)`
- left-to-right sweep: about `x = 8..90`

One caveat: the earliest pressure captures requested high detail and read high compression metadata, but the compressed stream itself decoded as the medium `47 x 27` grid. Later captures decoded as high detail. A robust reader should therefore infer or validate the grid against each stream, not blindly trust the last-read metadata.

This caveat matters more when pressure and labels are requested together. The label stream follows the pressure stream in the same compressed byte body, so a wrong fallback pressure grid can appear to decode successfully while leaving the reader at the wrong byte offset for labels. In mixed pressure+label frames, prefer the current compression metadata first and treat fallback grids as validated only if the following label stream also decodes cleanly.

The decompressor then expands the low-resolution pressure grid with separable four-tap interpolation weights built from the metadata scale factors. The output size is:

```text
out_cols = (compressed_cols - 1) * x_scale + 1
out_rows = (compressed_rows - 1) * y_scale + 1
```

For high detail, this is `(93 - 1) * 2 + 1 = 185` columns and `(53 - 1) * 2 + 1 = 105` rows, matching the Morph sensor dimensions.

The DLL stores decompressed pressure as `(base + delta) / force_value_scale`. This device reports `UNIT_SHIFT_FORCE = 3`, so SDK-style force values are raw RLE pressure values divided by `8`. The analysis tool keeps raw units unless `--force-scale 8` is passed.


---

## Label Compression

![sensel_example2_contacts.png](img/sensel_example2_labels.png)

Label frames identify which low-resolution pressure cells belong to the same firmware contact region. They use a separate run-length encoding from pressure: still compact and byte-oriented, but optimized for repeated label IDs rather than repeated force values.

Labels use the same 7/14-bit unsigned varint format for run lengths as pressure compression. The stream begins in null-label mode:

1. Read a run length.
2. If in null-label mode, emit that many `255` cells and switch to non-null mode.
3. Otherwise read one label byte and emit `label_byte & 0x7f` for the run length.
4. If `label_byte < 0x80`, switch to null-label mode for the next run.
5. If `label_byte >= 0x80`, remain in non-null mode for the next run.

The value `255` means "no label" or background. Non-null label values are small contact IDs used to associate pressure cells with firmware contacts. This decoder has been validated against the current pressure+labels capture set. **Firmware detail (application image)**: raw label indices `0..29` are remapped through a label LUT before encoding (`0x08031fa4`), `0xff` is the null sentinel, and a label byte with bit 7 set chains the run into the next label-change boundary.

For display and interchange, labels should usually be expanded with nearest-neighbor sampling rather than linear or cubic interpolation. Label IDs are categorical regions, not scalar intensity values, so interpolation creates fictional intermediate IDs.
