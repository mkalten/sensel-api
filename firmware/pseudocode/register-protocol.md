# Register protocol — pseudocode

Curated pseudo-C of the application's 256-entry register interface:
dispatch, read/write engines, the register file, and special-register
hooks. Source evidence: [`../architecture.md`](../analysis/architecture.md) §3,
`sensel-docs/registers.md`, [`../app-code-map.md`](../analysis/app-code-map.md)
All addresses are application image (`0x0802b000` base) unless noted.

## Address spaces

```c
#define REG_FILE          0x2000179c   // 256-byte register file [confirmed]
#define REGISTER_META     0x08057738   // u32×256 per-reg metadata: bits0-3 class
                                      // (0/3 → error 3), 4-5 valoff,
                                      // 6-7 size {1,2,4}B, 8-15 file
                                      // offset (regfile+0x52-based),
                                      // 16-23 bounds-table selector
                                      // → min/max literals @0x08057698/
                                      // 0x080576e8 [confirmed]
#define WRITE_ENGINE      0x0802f608   // fixed-size write path [confirmed]
#define EXT_FRAME_HANDLER 0x0802e82c   // var-len/chunked write session [confirmed]
#define READ_ENGINE       0x0802f068   // read dispatch: specials + ranged
                                      // regfile dump [confirmed]
#define WINDOWED_READ     0x0802ee3c   // region read-out (0xc0–0xc7,0xca)
                                      // [confirmed]
#define SIZE_TABLE_STATIC 0x08038918   // per-window write bounds [confirmed]
#define SIZE_TABLE_DYN    0x0803895c   // per-window read own-len [confirmed]
```

## Dispatch

```c
void transport_dispatcher(void) {        // app 0x0802ff8c [confirmed]
    // runs once per scan iteration; multiplexes 4 serial channels
    // (USB EP2 bulk, USART1 host serial, +2 aux) by rx-availability
    // polling; frame head {opcode, reg, len}; opcode low7 must == 1:
    //   opcode & 0x80 → read_engine(chan, reg, len)      // 0x0802f068
    //   len == 0      → ext_frame_handler(chan, reg)    // 0x0802e82c
    //   else          → write_engine(chan, reg, val, len, chk8)
    //                                        // 0x0802f608
}
```

## Write engine

```c
void write_engine(int chan, uint8_t reg, uint8_t *val,
                  int len, uint8_t chk8) {          // app 0x0802f608 [confirmed]
    // ENTRY specials (return early, before lane work):
    //   0xb5 → BLE DFU strobe: GPIO bit set, delay 300 ms, clear,
    //          return — NO UART frame [confirmed]
    //   0xb3 → ble_mirror + ble_write_cmd(0xb3,...) + scan-queue drain
    //   0xc8 → reply 05 c8, TX flush, delay 200 ms,
    //          reset_line_write(0), delay 200 ms, DSB×2, halt —
    //          the commit/app reset [confirmed]
    // checksum: low8 sum of param bytes vs chk8 — mismatch emits 0x06
    //   but the write STILL proceeds (advisory) [confirmed]
    // lane assembly: REGISTER_META_TABLE[reg] u32 per register;
    //   multi-byte regs assembled from successive byte writes;
    //   per-lane bounds check vs literals @0x08057698/0x080576e8
    //   → error_code=2 (class 0/3 → error 3, offset overflow → 1)
    //   [confirmed]

    // per-register specials fire as each lane completes [confirmed]:
    switch (reg) {
    case 0xe0: if (val == 1) { /* ~160-field defaults block inline,
                  then */ factory_defaults_apply();   // 0x08039e04
                  calibration_apply(); }              // 0x080479dc
              break;   // incl. scan_frame_rate=0x7d=125 factory [confirmed]
    case 0xed: if (val == 1) dfu_arm_pending = true; break;  // post-reply:
              // deadbeef → 0x2000fff8 + reset_line_write → ROM DFU
              // [confirmed]
    case 0x68: if (val == 0 || val == 1) timestamp_latch(val); break;
              // 0x0804304c — arg largely ignored, latches timestamp
              // [confirmed]
    case 0x66: if (val == 1) haptic_pulse(2); break; // 0x08043074 →
              // PB6 pulse gen pattern 2 (~200 µs burst) [confirmed]
    case 0xf4: speaker_pwm_arm(val == 1); break;     // 0x0804313c TIM8
              // [confirmed]
    case 0x25: if (val == 0) { scan_ctx_select(1);
                  scan_ctx_commit(); scan_ctx_select(0); } break;
    case 0xc9: if (val == 1) rdp_arm(); break;       // 0x08038898 —
              // option-byte halfword 0xbb; value 0 is NOT special-
              // cased here (mass-erase is a boot-side path) [confirmed]
    case 0x6e: reg6e_noop(val != 0); break;          // 0x08043048 —
              // literally EMPTY; the stored byte gates haptics at
              // ~5 consumer sites [confirmed]
    default:  /* generic metadata-driven store into regfile lanes;
                 window regs 0xc0–0xc7/0xca reach flash via the
                 chunked path in ext_frame_handler, not here */
    }
    // post-store hooks, after the byte lands [confirmed]:
    //   0x33      → calibration_apply() 0x080479dc
    //   0x34–0x37 → filter_bank_rebuild() 0x08047450
    // NOTE: 0xd1/0xd3/0xe1/0xe2/0x80/0xca are NOT write_engine
    // specials — 0x80/0xca/0xb6/0xb9/0xe2 live in ext_frame_handler;
    // 0xd1/0xd3/0xe1 are ordinary metadata-class registers
}
```

## Var-len / chunked write session (`ext_frame_handler`)

```c
void ext_frame_handler(int chan, uint8_t reg) {   // app 0x0802e82c [confirmed]
    // entered when frame len field == 0; header carries
    // {N=4: len32 | N=8: len32+off32} params, chk8 over params only
    // per-chunk: u16 lenword (bit15 = continuation), payload,
    //   1 trailing byte consumed-but-never-verified [confirmed]
    // chunk specials:
    //   window regs (reg+0x40)&0xff < 8 i.e. 0xc0–0xc7, plus 0xca
    //     → region_write_chunked(reg, off+written, payload, len)
    //       then ACK 0x07 <reg> per chunk [confirmed]
    //   0xb6 / 0xb9 → ble_raw_tunnel(payload) + TIM3 deadline +
    //       reply forwarding (6 B / 1 B resp.) [confirmed]
    //   0x80 → memcpy payload → LED strip buffer, ACK [confirmed]
    //   0xe2 → fetch_tagged_blob → ACK [confirmed]
    // firmware-side guards that DON'T exist [confirmed]:
    //   no offset+len <= region_size, no per-chunk page-crossing
    //   guard, chunk len unbounded vs 2 KB staging buffer
}
```

## Read engine

```c
void read_engine(int chan, uint8_t reg, int param3) {  // 0x0802f068 [confirmed]
    // param3 (frame len field) == 0 or 8 → "fixed" path:
    //   window regs (0xc0–0xc7) + 0xca → windowed_read_engine
    //     0x0802ee3c (own-len gated on base magic, AES view for
    //     0xc4/0xc7 — see serial-usb-transport.md) [confirmed]
    //   specials (verified in decompile):
    //     0x0f → 16 B blob @0x08028008, gated on *0x08028000 [confirmed]
    //     0xd2 → 12 B blob *_DAT_0802f3ec [confirmed]
    //     0xd5 → build_info_dump() — version/commit/date [confirmed]
    //     0x1c → 6 B reply, buffer byte1 zeroed [confirmed]
    //     0xb9 → ble_query(0xb9) + UART poll → 4 B serial reply [confirmed]
    //     0x26 → chan==1: contacts_emit_7B() one-shot frame;
    //            else sets flag *_DAT_0802f3e8 [confirmed]
    //     0x80 → 24 B LED strip buffer dump [confirmed]
    //     0xee → 03 ee 00 + four 0x00 bytes, no len word [confirmed]
    //   default → ACK 0x04 (unsupported) [confirmed]
    // param3 = other → RANGED regfile read: emits
    //   01 <reg> <len16> then per-byte:
    //   refresh side-effects en route: regs <2|0xf0 → battery query
    //   fn_039b6c; 0xc9 → rdp_state_read() live; first of
    //   {0x60,0x62,0x64} → accel_refresh(); 0xf2 →
    //   read_overlay_signature() live; 0xf5/0xf7/0xf9/0xfb →
    //   selftest_rows/cols_refresh; metadata class 1/4 → error 3;
    //   0x72 read clears power_button_pressed; 0xec size-1 read
    //   clears error_code [confirmed]
    //   0xb0/0xb1 BLE version/serial only when ble_claimed() [confirmed]
}
```

## Register file & key fields

```c
struct reg_file {                     // 256 B @ 0x2000179c [confirmed]
    uint8_t  base[0x88];              // host regs 0x00–0x87 area
    uint8_t  blob_tag_lo;             // file 0x8e = host 0xe3 low byte
    uint8_t  blob_tag_hi;             // file 0x8f = host 0xe4 [confirmed]
    // ... per-register fields per sensel-docs/registers.md ...
};

// proven semantics worth pseudocode form:
// 0x34–0x37 FILTER_XY_BETA/FCMIN/FORCE_MODIFIER writes → rebuild whole
//   16-channel filter bank via 0x08047450 (reads stored coeffs, ÷10000
//   ÷10 → f32, registers scalars as 0xe2 blobs 0x40–0x42) [confirmed]
// 0x4c CONTACTS_FILTER_ENABLED is a BITFIELD mode selector, not bool:
//   per-frame dispatcher 0x08046a60 tests bits → variants
//   0x08046518 alpha-beta (g-h) filter / 0x080466c0 solver /
//   0x08046408 deadzone /
//   0x08046018 motion estimator [confirmed]
// 0x4b CONTACTS_MASK bitmask gates ellipse/bbox compute + wire emit [confirmed]
// 0xd3 async contact-event enable → 0x2000140b → emitter 0x0803d924
//   stamps TT 0x09 vs 0x03 [confirmed]
```

## Window map (`0xc0`–`0xc7`, `0xca`)

```c
// static size table 0x08038918 (write bounds, nominal) [confirmed]
//   0xc0→0x800  0xc1→0x8000  0xc2→0x1000  0xc3→0x800
//   0xc4→0x45000 0xc5→0x15000 0xc6→0x800  0xc7→0 (disabled)
// dynamic own-len fn 0x0803895c mirrors boot's header-length reads [confirmed]
// 0xca is NOT in this table — ext_frame_handler special-cases it into
//   region_write_chunked → erases+reprograms flash page 0 (boot image)
//   with NO bounds check — NEVER PROBE [confirmed]

struct window { uint32_t reg, base, size_static; };
static const struct window WINDOWS[] = {
    {0xc0, 0x08029000, 0x800}, {0xc1, 0x08020000, 0x8000},
    {0xc2, 0x08028000, 0x1000}, {0xc3, 0x0802a000, 0x800},
    {0xc4, 0x0802b000, 0x45000}, {0xc5, 0x08070000, 0x15000},
    {0xc6, 0x0802a800, 0x800}, {0xc7, 0x08000000, 0},
};

void region_write_chunked(uint8_t reg, uint8_t *chunk) {
    // app writer 0x08038abc [confirmed]:
    // - immediate per-page erase+program, NO format validation
    // - staging 0x20001844 / page buffer 0x2000bbd4..0x2000c3d4 (2 KB)
    // - rejects 0xc4/0xc7 (returns 0); 0xc5 overshoots flash end —
    //   top 0x5000 of nominal window unmapped
    // - offset is unbounded u32: base+offset wraps → arbitrary-address
    //   read primitive via staging memcpy (used for fullflash dump)
    // - oversized chunks overflow the 2 KB staging buffer [confirmed]
}
```

## `0xe2` tagged-blob fetch family

```c
// invoked from ext_frame_handler's 0xe2 chunk case (var-len session),
// NOT a fixed-read special [confirmed]:
void fetch_tagged_blob(void) {                 // 0x0804c698 [confirmed]
    // scans ring 0x2000f884 newest-first (cap 30):
    //   entries {u16 tag|size<<16, u32 ptr}
    // bounds-checks offset+size vs entry size field,
    // memcpy's LIVE RAM cell to host — read-only diagnostics;
    // nothing internal consumes the ring [confirmed]
}
// tag selection: host writes u16 tag via regs 0xe3/0xe4
//   (regfile file offsets 0x8e/0x8f) [confirmed]

// registered producers (registrar 0x0804c660, 11 call sites) [confirmed]:
//   0x16–0x19 → u8 tuning bytes {20,150,30,100} @ 0x20000320+{0,2,3,4}
//               (gain/deadzone in contact→mm decode)
//   0x40–0x42 → f32 position-normalization scalars @ 0x20000390/94/98
//   0x43–0x46 → f32 auto-ranging normalization state
//               (divisors @ 0x200001BC/158/110/10C; EMA'd gains
//               @ 0x20000154/15C/178, ×5 boost, reset 1.0)
```

## Gaps

- Per-register semantic table lives in `sensel-docs/registers.md`;
  this spec covers mechanism, not the full 159-entry enumeration.
- Computed base+offset dispatch remains the only theoretically-open
  reachability channel (no supporting base literal found).
