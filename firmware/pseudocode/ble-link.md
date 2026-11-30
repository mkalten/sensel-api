# BLE module link — pseudocode

Curated pseudo-C of the USART2 link to the onboard BLE module
(nRF51822-class, inferred): the framed coprocessor register protocol,
the claim/handshake state machine, the live data-mirror commands, and
the legacy Nordic DFU path. Source evidence:
[`../../sensel-docs/hardware.md`](../../sensel-docs/hardware.md)
BLE section, [`../../sensel-docs/registers.md`](../../sensel-docs/registers.md)
BLE family rows, [`../journal.md`](../analysis/journal.md) `ble-uart-wire-detail`/
`ble-crumbs-resolved`/`ble-gatt-census`,
[`../../sensel-docs/bluetooth.md`](../../sensel-docs/bluetooth.md)
Application image unless marked `boot:`.

## Link hardware & transport

```c
#define USART2_BASE   0x40004400u   // PD5/PD6 TX/RX + PD3/PD4 RTS/CTS
#define USART2_BAUD   115200        // 8N1 [confirmed]
#define RX_RING       /* 144 B */   // DMA ch6 RX; DMA ch7 TX [confirmed]
#define CLAIM_FLAG    0x200013c1    // BLE claimed/active [confirmed]
#define READY_FLAG    0x200013c3    // module-ready (poll reply==2) [confirmed]
// IRQ38 = error-flag janitor ONLY — all protocol work is polled [confirmed]
// USART1 = host/sensor serial link (600 B ring); USART3/UART4/5 dead [confirmed]
```

## Wire primitives (app)

```c
// four verified frame forms [confirmed]:
void ble_query(uint8_t reg)          { uart_tx(0x81, reg); }        // 0x08038420
void ble_write_b2(uint8_t cmd, const uint8_t *p, int n) {
    uart_tx_framed(0x01, 0xb2, cmd, n, p, 0x00);                   // 0x080383e0
}
void ble_write_cmd(uint8_t cmd, const uint8_t *p, int n, uint8_t tail) {
    uart_tx_framed(0x01, cmd, n, p, tail);                         // 0x08038444
}
void ble_raw_tunnel(const uint8_t *p, int n) {
    for (i = 0; i < n; i++) uart_tx_byte(p[i]);                    // 0x08038398
}
// module→host {0x01,0xb2,…} frames → shared transport dispatcher
//   0x0802ff8c as ordinary writes to register 0xb2 (BLE_EVENT) —
//   no separate parser exists [confirmed]
```

## Host-visible BLE register family (`0xb0`–`0xb9`)

```c
// semantics per sensel-docs/registers.md [confirmed wire behavior]:
// 0xb0/0xb1 BLE_VERSION_MAJOR/MINOR — read → ble_query, 1-B reply
// 0xb2 BLE_EVENT            — module→host event source (see above)
// 0xb3 BLE_PAIR             — write → ble_write_cmd passthrough;
//                             success sets CLAIM_FLAG (0x08038378)
// 0xb4 BLE_RESET            — module reset command
// 0xb5 BLE_DFU              — write → NO UART frame: ~300 ms GPIO
//                             strobe on PD2 via 0x0803861c
//                             (GPIOD 0x48000c00 OR/BIC + delay)
// 0xb6 BLE_FIRMWARE         — write → ble_raw_tunnel; SLIP-encoded
//                             legacy Nordic DFU packets; expects
//                             6-B module reply forwarded verbatim
//                             to host (SenselApp response6 decode)
// 0xb7 BLE_ACTIVATE_FIRMWARE— presumably activates image; no app
//                             call site in analyzed build [unknown]
// 0xb8 BLE_DEBUG            — debug channel
//   (0xb7/0xb8 ARE implemented register-file entries — metadata
//    0x08057738 → nibble class 2, file slots 0x77/0x78 — ordinary
//    stored registers, not dispatch specials; nothing writes them
//    in the analyzed build, so any consumer is internal or absent)
// 0xb9 BLE_ADVERTISING_SERIAL— read → ble_query, 4-B serial reply;
//                             write path tunnels via 0x08038398,
//                             1-B reply
```

## Claim & handshake state machine

```c
void tim7_ble_pump(void) {                     // IRQ55 → 0x080386b0 [confirmed]
    // autonomous, runs regardless of host traffic:
    if (!CLAIM_FLAG) {
        emit_pair_frames();                   // 0xb3 pair frames
        if (poll_status() == 2)               // ble_query expect '2'
            READY_FLAG = 1;                   // 0x200013c3
    }
    // ~7.5 s transaction window (ARR=7500); after ~30 failed polls
    // → module-reset GPIO pulse; BLE state drives LED strip
    //   via 0x08039f58/0x08039f34/0x08039ef8 [confirmed]
}
// CLAIM_FLAG lifecycle [confirmed]:
//   set   — successful 0xb3 write via 0x08038378
//   clear — PD2-pulse reset path 0x08045974 (event 0x4a)
```

## Live data mirror (claim-gated)

```c
void ble_mirror_push(uint8_t cmd, const uint8_t *p, int n) {
    // all four 0x080383e0 call sites gated by CLAIM_FLAG [confirmed]
    ble_write_b2(cmd, p, n);                   // {0x01,0xb2,cmd,len,…}
}
// cmd=1: 8-B HID report staging 0x200013d4
// cmd=2: 19-B USB HID EP3 report buffer 0x2000c6fc
// cmd=3: ≤64-B chunks drained from USB-MIDI IN ring 0x2000c5dc
//        (EP 0x84) — byte-mirror of HID report + entire MIDI
//        output stream to the module [confirmed]
// mirror is an output-only tap — contact-frame emission timing is
//   unaffected [strong]
```

## DFU path (module firmware update)

```c
void ble_dfu_entry(void) {                     // register 0xb5 write [confirmed]
    // NO UART frame — tail-calls GPIO strobe 0x0803861c:
    //   PD2 via GPIOD 0x48000c00, ~300 ms pulse → module DFU mode
}
void ble_dfu_data(const uint8_t *slip_pkt) {
    // host streams SLIP-encoded legacy Nordic serial-DFU packets
    //   through register 0xb6 → ble_raw_tunnel → USART2 [confirmed]
    // module replies 6 bytes → forwarded verbatim into host response
    // (matches SenselApp response6 SLIP decode) [confirmed]
    // packet contents per sensel-docs/firmware.md: legacy Nordic DFU
    //   fields — device type/rev zeroed, app version 0xffff wildcard,
    //   one-entry SoftDevice req accepting 0xfffe (S110-era/BLE4.0) [confirmed]
}
```

## Module identity & GATT (context)

```c
// nRF51822 = working assumption, NOT firmware-confirmed [inferred]:
//   dedicated flow-controlled UART + coprocessor framed protocol +
//   legacy Nordic DFU tunnel fit nRF51-era; no string/ID names part
// live GATT census (sensel-ble tool): advertises "Morph-1850",
//   UUIDs 0x1812+0x0e5a (advertising-only HID — no HID svc in GATT),
//   DIS svc mfr "Sensel" PnP VID 0x2c2f (self-assigned),
//   vendor svc 03b80e5a-… with UART-style pair (h15 R+notify,
//   h18 write, shared UUID 7772e5db-…); notify needs bonding;
//   no data observed — module likely gates streaming behind an
//   activation write [confirmed census / unknown semantics]
```

## Boot-image parity

```c
// boot: carries the SAME USART2 BLE link stack [confirmed]:
//   byte writer 0x0801553c, frame writer 0x08018220 (cmd 0xb3),
//   GPIO strobe 0x0801832c, pair/poll/reset machine 0x0801838c
//   (runs from vector.71/IRQ55 — TIM7 equivalent), host-frame
//   emitter 0x08018260 ({0x01,0x26,…} ≡ app 0x0803848c)
//   same 0xb3/0xb5/0xc8 BLE surface as app — no dedicated
//   provisioning register [confirmed]
```

## Gaps

- Module firmware internals — separate chip, HW-blocked [unknown].
- `0xb7`/`0xb8` semantics — implemented file-backed registers
  (class 2, slots `0x77`/`0x78` = regfile `0x20001813`/`0x20001814`);
  no direct-offset reader of either slot exists image-wide, so they
  are inert shadow storage — semantics unknown, consumer absent or
  computed [unknown].
- Notify gating / activation write — requires bonded live session
  [unknown].
