# Update / boot state machine — pseudocode

Curated pseudo-C of the boot/factory decision logic, host-triggered
mode transitions, and the `0xc4` AES update path. Source evidence:
[`../boot-update-state-machine.md`](../analysis/boot-update-state-machine.md)
[`../../boot-factory.md`](../boot-factory.md)
[`../flash-inventory.md`](../analysis/flash-inventory.md) All addresses are
boot image (`0x08000000` base) unless prefixed `app:`.

Confidence tags follow [`../conventions.md`](../analysis/conventions.md)

## Constants and state

```c
#define MAGIC_COMMITTED   0xcafefeedu   // header +0x00 accepted value [confirmed]
#define MAGIC_TRANSIENT   0x67452301u   // host phase-1 header magic (invalid) [confirmed]
#define SENTINEL_DFU       0xdeadbeefu   // SRAM 0x2000fff8 → ROM bootloader [confirmed]
#define SENTINEL_CONSUMED  0xcafefeedu   // sentinel value after DFU arm consumed [confirmed]

#define HDR_PAGE          0x08029000u   // region 0xc0 base, 1 flash page [confirmed]
#define HDR_MAGIC         (HDR_PAGE + 0x00)
#define HDR_APP_LEN       (HDR_PAGE + 0x18)  // app image length [confirmed]
#define HDR_COPY1         (HDR_PAGE + 0x1c)  // boot-written trial marker [confirmed]
#define HDR_COPY2         (HDR_PAGE + 0x20)  // app-written seal [confirmed]
// +0x24 copy2 word1: vestigial — never written; production reads 0xffffffff [confirmed]

#define APP_BASE          0x0802b000u
#define APP_VECTOR_SLOT   0x0802b004u   // app reset-handler vector slot [confirmed]
#define RAM_SENTINEL      0x2000fff8u   // top of SRAM, doubles as init MSP [confirmed]
#define ROM_BOOTLOADER    0x1fffd804u   // STM32F3 system-memory reset vector [confirmed]

// region window map (boot static size table) [confirmed]
// 0xc0→0x08029000/0x800  0xc1→0x08020000/0x8000  0xc2→0x08028000/0x1000
// 0xc3→0x0802a000/0x800  0xc4→0x0802b000/0x45000 0xc5→0x08070000/0x15000
// 0xc6→0x0802a800/0x800  0xc7→0x08000000/0 (disabled)
```

## Boot-time decision — runs once per reset

`boot_decide()` at file `0x12ddc`, sole caller = reset handler
(`0x0801a826`). Decision order is strict priority [confirmed]:

```c
void boot_decide(void) {                       // boot 0x12ddc [confirmed]
    if (*(uint32_t *)RAM_SENTINEL == SENTINEL_DFU) {
        // DFU arm consumed — one-shot [confirmed]
        flash_unlock();                        // 0x0801c520 helper family
        *(uint32_t *)RAM_SENTINEL = SENTINEL_CONSUMED;
        msp = RAM_SENTINEL;                    // hardcoded, not app vector
        ((void (*)(void))(*(uint32_t *)ROM_BOOTLOADER))();
        for (;;) ;                             // safety net
    }

    if (*(uint32_t *)HDR_MAGIC != MAGIC_COMMITTED) {
        enter_factory_firmware();              // serial update interface
        return;                                // never returns
    }

    uint32_t copy1 = *(uint32_t *)HDR_COPY1;    // 0x0802901c
    if (copy1 == 0xffffffff) {
        // trial boot: program copy1 = header magic, then chain-boot [confirmed]
        // 0x08012e0e..0x08012e20: unlock 0x0801c520, status-clear
        // 0x0801c59c (SR mask 0x34), program_u32 0x0801c664 → 0x0802901c,
        // lock 0x0801c53c. NO readback, NO error check; result ignored.
        flash_program_u32(HDR_COPY1, *(uint32_t *)HDR_MAGIC);
        chain_boot_app();
        return;
    }

    if (copy1 != MAGIC_COMMITTED) {
        enter_factory_firmware();
        return;
    }

    uint32_t copy2 = *(uint32_t *)HDR_COPY2;    // 0x08029020
    if (copy2 == copy1) {                       // cmp of loaded words, not literal [confirmed]
        chain_boot_app();
    } else {
        enter_factory_firmware();              // app crashed before sealing
    }
}

void chain_boot_app(void) {                    // 0x08012dfe..0x08012e4e [confirmed]
    uint32_t entry = *(uint32_t *)APP_VECTOR_SLOT;   // app reset handler
    *(uint32_t *)0x20000888 = entry;           // mirrored entry point
    msp = RAM_SENTINEL;                        // hardcoded 0x2000fff8 [confirmed]
    ((void (*)(void))entry)();                 // blx — never returns
    for (;;) ;                                 // safety net per path
}
```

Properties [confirmed]: no length/digest/signature/MAC check anywhere;
`0x01234567` exists in neither image so a transient-magic header can
never chain-boot; the boot main loop does **not** re-evaluate — every
transition requires a reset.

## Application startup seal

`app_seal()` — app file `0xd8d0`, called unconditionally early from
startup `0x1e90` [confirmed]:

```c
void app_seal(void) {                          // app 0xd8d0 [confirmed]
    // compares the 64-bit pair at 0x08029020 against (0xcafefeed, 0)
    if (*(uint64_t *)0x08029020 != 0x00000000cafefeedu) {
        flash_unlock();                        // app 0x08024560 family
        flash_status_clear();
        flash_program_u32(0x08029020, MAGIC_COMMITTED);  // +0x20 ONLY
        flash_lock();
        // +0x24 never written by any path — production reads
        // 0xffffffff, so this re-programs +0x20 every boot harmlessly
    }
    // no reset — app continues into normal operation
}
```

Net semantics: copy1 = "boot trial-started the app", copy2 = "the app
actually ran". Anti-brick, not anti-rollback [confirmed].

## Host-triggered transitions

```c
void handle_reg_write(uint8_t reg, uint8_t *val) {   // dispatch tail [confirmed]
    switch (reg) {
    case 0xc8:                          // commit/app reset — ENTRY
                                        // special in write_engine
                                        // 0x0802f608: reply 05 c8, TX
                                        // flush, 200 ms, reset_line_
                                        // write(0), 200 ms, DSB×2,
                                        // halt [confirmed]
        break;
    case 0xed:                          // DFU entry — value 1 only;
                                        // sets pending flag, arm runs
                                        // POST-reply: deadbeef →
                                        // 0x2000fff8 + reset [confirmed]
        if (*val == 1) dfu_arm_pending = true;
        break;
    case 0xc9:                          // option-byte / RDP — value 1
                                        // only → rdp_arm() 0x08038898;
                                        // 0 is NOT special-cased
                                        // app-side [confirmed]
        if (*val == 1) rdp_arm();
        break;
    case 0xc0:                          // header write — chunked window
                                        // path (ext_frame_handler →
                                        // region_write_chunked); bounds
                                        // per size tables [confirmed]
        break;
    // ... remaining regs: generic copy into config struct
    }
}

void arm_dfu_reset(void) {               // [confirmed]
    // after reply bytes emitted: wait TX flush, delay ~100 ms,
    // *(uint32_t *)0x2000fff8 = 0xdeadbeef,
    // AIRCR ← 0x05fa0004 (PRIGROUP preserved) → system reset.
    // Next boot: sentinel consumed → ROM bootloader at 0x1fffd804.
}
```

Normal update flow [confirmed end-to-end, host IL + boot path]:

```c
// host (SenselApp FirmwareUpdate / sensel-flash-firmware --flash):
write_header_phase1(0x67452301);        // 0xc0 write — INVALID magic
write_reg(0xc8, 1);                     // reset → boot/factory firmware
// ... device re-enumerates in boot context ...
for each 16-byte-multiple chunk of .sensel ciphertext:
    write_region_stream(0xc4, offset, chunk);   // AES-decrypt→program
verify: read_region_stream(0xc4) == ciphertext   // encrypt-on-read
write_header_committed(0xcafefeed);     // 0xc0 write
write_reg(0xc8, 1);                     // reset → chain-boot → app seals
```

## The `0xc4` AES update path

Key material [confirmed]: 32-byte static AES-256 key at boot file
`0x1f42c`, copied to RAM `0x2000018c` at reset (`0x0801a7f4`–`0x0801a810`).
No IV, counter, or chaining — pure ECB, independent 16-byte blocks
[confirmed].

```c
int aes256_ecb_crypt(int dir, uint8_t *ctx, const uint8_t *in,
                     uint8_t *out, uint32_t len) {
    // wrappers 0x080186c4 (encrypt) / 0x08018770 (decrypt) [confirmed]
    if (!ctx || !out)            return 0xc20;
    if (len < 1 || len % 16)     return 0xc1d;   // strict multiple [confirmed]
    if (ctx->flag & CTX_ERR)     return 0xc1e;
    aes_set_key(ctx, KEY_256);   // key len hardcoded 32 (movs r3,#32)
                                 // encrypt core 0x080014fc /
                                 // decrypt core 0x08001cec
    for (i = 0; i < len; i += 16)
        aes_block(ctx, in + i, out + i);        // ECB: no chaining
    return 0;
}
```

Callers — exactly one each, no indirect refs [confirmed]:

```c
void region_read(uint8_t reg, uint32_t off, uint8_t *dst, uint32_t len) {
    // dispatch 0x08014140 → read path 0x08018718
    if (reg == 0xc4 || reg == 0xc7) {           // encrypted view [confirmed]
        flash_read_plain(APP_BASE + off, staging, len);
        aes256_ecb_crypt(ENCRYPT, aes_ctx, staging, dst, len);
        // host sees CIPHERTEXT — byte-compare verifies .sensel, not flash
    } else {
        flash_read_plain(region_base(reg) + off, dst, len);
    }
}

void region_write(uint8_t reg, uint32_t off, const uint8_t *src, uint32_t len) {
    // dispatch 0x08014008 → write path 0x080187c4 → page programmer 0x080184fc
    if (reg == 0xc4 || reg == 0xc7) {
        aes256_ecb_crypt(DECRYPT, aes_ctx, src, staging, len);
        // crypto failure → returns 0 bytes; chunk still ACKed [confirmed]
    } else {
        memcpy(staging, src, len);
    }
    program_page(region_base(reg) + off, staging);  // erase+program 0x800 page
}
```

Six-stage pipeline `0x080186c4` decomposes as: dispatch/validate →
set-key → per-block crypt → staging handoff → page program → status
[strong — stage boundaries at `0x080024d0`/`0x0800251c`/`0x080025e6`/
`0x08002604`/`0x08002690`/`0x08002764` are the AES key-schedule and
block cores, not pipeline stages per se; see `boot-code-map.md`].

## Security posture (as pseudocode invariants)

```c
// NO secure boot:      boot_decide() checks magic only        [confirmed]
// NO integrity:        crypto library + auth island are dead  [confirmed]
//   ├─ MD5/SHA-1/SHA-256/HMAC cluster 0x08007000–0x0800adff —
//   │   zero inbound on every static channel
//   └─ CMAC-style auth island 0x08004968–0x08007000 — decoded,
//       only entry fun_0x08006d4c called solely from dead cluster
// NO anti-rollback:    no version monotonicity anywhere          [confirmed]
// Anti-brick:          copy1/copy2 trial-boot seal               [confirmed]
// Remote wipe:         0xc9=0 on RDP device mass-erases flash    [confirmed]
```

## Gaps

- `0xc7` size-0 window: the entire AES+flash pipeline is reachable
  only through the register window path — every pipeline stage
  (`0x080024d0`/`0x0800251c`/`0x080025e6`/`0x08002604`/`0x08002690`/
  `0x08002764`) has exactly one caller, the pipeline driver
  `0x080186c4`, itself called only from the `0xc4`/`0xc7` dispatch
  in `0x08018718` [confirmed]. No manufacturing/hidden consumer
  exists in this image; only an external host-side consumer of the
  helpers is conceivable (untestable) [unknown].
