# Serial / USB transport — pseudocode

Curated pseudo-C of the host-facing transport: USB enumeration, Dev
Port framing, opcode dispatch, chunked window protocols, and the
output-side EP routing. Source evidence:
[`../architecture.md`](../analysis/architecture.md) §3,
`sensel-docs/protocol.md`, [`../usb-descriptors.md`](../analysis/usb-descriptors.md)
[`../../sensel-docs/protocol.md`](../../sensel-docs/protocol.md)
All addresses are application image unless noted.

## USB composite device

```c
// config descriptor 0x0805a8a4 (249 B, wTotalLength=0xf9, 7 interfaces,
// bmAttr=0xc0 self-powered, bMaxPower=0x32=100 mA) [confirmed]
// VID:PID 2c2f:0003 "Sensel Morph"; ST STM32F3 USB-FS-Device stack;
// NO EP0 vendor path — all bmRequestType class/vendor requests stall [confirmed]

struct usb_map {
    // input side (host → device):
    EP 0x02 OUT bulk  → Dev Port ring 0x200021d0 → transport_dispatch()
    EP 0x04 OUT bulk  → USB-MIDI in → EP0x84 OUT parser 0x0803c688
                        (strips CIN → 0x2000c69c, scans for 0xF0) [confirmed]
    // output side (device → host):
    EP 0x82 IN bulk   → register-protocol replies
    EP 0x83 IN int    → HID trackpad reports (IDs 1,2,6,8)
    EP 0x84 IN bulk   → USB-MIDI ring 0x2000c5dc (192 B) [confirmed]
    EP 0x85 IN int    → HID digitizer (15 B reports, multitouch)
    EP 0x86 IN int    → HID PTP reports
    EP 0x87 IN int    → HID gamepad (7 B state 0x20001460)
    EP 0x81 IN int    → CDC notification (8 B)
};
// iSerial (string idx 3) patched at runtime into RAM 0x200011f0
// from chip UID by DEVICE_PROP.Init 0x0804cf65 [confirmed]
```

## Dev Port framing

```c
// host → device commands (sensel-docs/protocol.md) [confirmed]
//   fixed read:   81 <reg> <size>
//   fixed write:  01 <reg> <size> <payload> <chk8>
//   var read:     81 <reg> 00          → autonomous stream
//   var write:    01 <reg> 00 <N=4|8> <params> <chk8> then chunks
//   rand read:    81 <reg> 08 <size32> <off32>  (stateless, ≤128 B)
//
// device → host:
//   fixed read:   01 <reg> <size16> <payload> <chk8>
//   fixed write:  05 <reg>
//   stream:       03 <reg> 00  ONCE, then <lenword16> <payload> <chk8>*
//   write chunks: 07 <reg> per accepted chunk (header + each chunk)

uint8_t checksum(const uint8_t *p, int n) { return sum(p,n) & 0xff; }
// chk8 = low8 of payload sum — ADVISORY on writes: mismatch is logged
// but the write proceeds anyway [confirmed]
```

## Opcode dispatch

```c
void opcode_dispatch(uint8_t *frame) {          // app 0x0802ff8c [confirmed]
    // frame head {opcode, reg, len}; opcode low7 == 1 required:
    if (frame[0] & 0x80)        read_engine(chan, reg, len);   // 0x0802f068
    else if (frame[2] == 0)     ext_frame_handler(chan, reg); // 0x0802e82c
    else                        write_engine(chan, reg, val,
                                              len, chk8);    // 0x0802f608
}
// ext_frame_handler 0x0802e82c owns the var-len session AND the
// chunk specials: window regs 0xc0–0xc7 + 0xca → region_write_chunked,
// 0xb6/0xb9 BLE tunnel, 0x80 LED buffer, 0xe2 tagged-blob [confirmed]
// (full mechanics: register-protocol.md)
```

## Variable-length write protocol

```c
void var_write_session(uint8_t reg) {           // [confirmed]
    // header: 01 <reg> 00 <N> <params> <chk8>
    //   N=4: len32 only (offset = 0)
    //   N=8: len32 + offset32
    // chk8 covers ONLY the N param bytes, not the command head [confirmed]
    send_ack(reg);                              // 07 <reg> — emitted BEFORE
                                                // param checksum verify;
                                                // mismatch exits silently [confirmed]
    while (written < total_len) {
        uint16_t lenword = rx_u16();           // low15 = payload len
        payload = rx(lenword & 0x7fff);
        rx_u8();                               // trailing byte consumed,
                                                // NEVER verified (dead weight) [confirmed]
        region_write_chunk(reg, offset + written, payload, lenword & 0x7fff);
        send_ack(reg);                         // 07 <reg>
        written += lenword & 0x7fff;
        if (!(lenword & 0x8000) && total_len) break;  // bit15 only matters
                                                    // for open-ended len=0
    }
}
// firmware-side guards that DON'T exist [confirmed]:
//   no offset+len <= region_size, no per-chunk page-crossing guard,
//   chunk len unbounded vs 2 KB staging buffer
// host MUST enforce: page-aligned chunks, offset bounds, ≤512 B chunks
```

## Autonomous region read stream

```c
void region_read_stream(uint8_t reg) {          // [confirmed]
    send(0x03, reg, 0x00);                      // ack ONCE at start
    while (offset < stream_len(reg)) {
        n = min(128, stream_len - offset);
        chunk = read_window(reg, offset, n);   // app 0x08038a14 path;
                                                // 0xc4/0xc7 return 0 B
        send_u16(n | (more ? 0x8000 : 0));      // bit15 = continuation
        send(chunk, n); send_u8(checksum(chunk, n));
        offset += n;
    }
    // no terminator — silence = end; host uses known region size
}

// boot-image variant (boot 0x080140cc, 0x08018618) [confirmed]:
//   - bit15 NEVER set (dead continuation branch)
//   - device BLOCKS for one host byte (0x01) after EVERY chunk —
//     mandatory flow control, stream stalls without it
//   - stream length = region own-len field at base+4 (dynamic),
//     gated on base magic != 0xffffffff; 0xc4 uses header +0x18
//   - 0xc4/0xc7 chunks AES-256-ECB encrypted; len%16!=0 → 0 bytes
```

## Random-access read primitive

```c
void rand_read(uint8_t reg, uint32_t size, uint32_t off) {
    // 81 <reg> 08 <size32> <off32> — stateless [confirmed, hw-verified]
    // each response self-contained: 03 <reg> 00 <len16> <payload> <chk8>
    // capped at 128 B; offset unchecked → wrapping offsets read
    // absolute flash (the fullflash extraction primitive) [confirmed]
}
```

## Output-side routing

```c
void emit_contact_frames(void) {                // per-frame [confirmed]
    // producer 0x0802fe2c → builder 0x0802e700 → checksum append 0x080312ac
    // TT byte: 0x03 polled / 0x09 async / 0x0a rate-limited buffered
    // sections gated by reg 0x4b CONTACTS_MASK:
    //   &1 pressure RLE 0x08031ba4 (varint zero-run/delta + calib LUT)
    //   &2 labels RLE   0x08031fa4 (label-LUT remap, bit7 chaining)
    //   &4 contacts     0x0802e574 (10 B mandatory + optional blocks)
    //   &8 accel        6 B from IMU sampler 0x08039ae0 → 0x200017e8
    // async gate: flag struct 0x20001370 (+0 enable, +4 deadline,
    //   +8 rate counter vs regfile+0x20) [confirmed]
}

void ble_mirror(uint8_t cmd, uint8_t *payload, int len) {
    // USART2 link to nRF51822 module; gated by claim flag 0x200013c1
    // [confirmed] — set on 0xb3 write success (0x08038378),
    // cleared by PD2-pulse reset path 0x08045974
    // cmd=1: 8 B HID report staging 0x200013d4
    // cmd=2: 19 B USB HID EP3 report buffer 0x2000c6fc
    // cmd=3: ≤64 B chunks drained from USB-MIDI IN ring 0x2000c5dc
    //         (byte-mirror of HID report + entire MIDI output stream)
    // module→host {0x01,0xb2,…} frames → register 0xb2 BLE_EVENT
    // via shared dispatcher 0x0802ff8c — no separate parser [confirmed]
    // TIM7 0x080386b0: autonomous pair/poll/reset handshake,
    // ~7.5 s transaction window (ARR=7500), ~30-fail module reset
}
// peripheral inventory: USART1 = host/sensor serial (600 B ring),
// USART2 = BLE module link, USART3/UART4/UART5 unused (dead
// constants only) [confirmed]
```

## Gaps

- BLE module internals are a separate chip — wire protocol decoded,
  module firmware HW-blocked [unknown].
