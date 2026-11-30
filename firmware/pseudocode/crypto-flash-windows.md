# Crypto & flash windows — pseudocode

Curated pseudo-C of the AES-256-ECB machinery, the `0xc1`/`0xc4`/
`0xc7`/`0xca` window semantics, and the dead-crypto inventory.
Source evidence: [`../../boot-factory.md`](../boot-factory.md)
[`../flash-inventory.md`](../analysis/flash-inventory.md)
[`../boot-code-map.md`](../analysis/boot-code-map.md) `sensel-docs/registers.md`.
Boot addresses are `0x08000000`-based; app addresses `0x0802b000`-based.

## AES-256-ECB core (boot)

```c
// static key [confirmed]: 32 B at boot file 0x1f42c → RAM 0x2000018c
//   copied at reset (0x0801a7f4–0x0801a810); no IV/counter/chaining —
//   pure ECB, independent 16-byte blocks
// T-tables: enc first word a5 63 63 c6 @file 0x17ec; dec 50 a7 f4 51
//   @file 0x1fd0; inv-S-box 52 09 6a d5 @file 0x23d0 [confirmed]
// generic set-key/key-schedule/block cores accept AES-128/192/256;
//   update path always selects 32 (movs r3,#32) [confirmed]

#define ERR_CTX_NULL   0xc20
#define ERR_BAD_LEN    0xc1d    // len<1 or len%16
#define ERR_CTX_FLAG   0xc1e    // context flag bit set

int aes256_ecb(int dir, aes_ctx *ctx, const uint8_t *in,
               uint8_t *out, uint32_t len) {
    // wrappers 0x080186c4 encrypt / 0x08018770 decrypt [confirmed]
    if (!ctx || !out)        return ERR_CTX_NULL;
    if (len < 1 || len % 16) return ERR_BAD_LEN;   // strict [confirmed]
    if (ctx->flags & ERR)    return ERR_CTX_FLAG;
    aes_set_key_256(ctx);                         // enc core 0x080014fc
                                                 // dec core 0x08001cec
    for (uint32_t i = 0; i < len; i += 16)
        aes_block(dir, ctx, in + i, out + i);     // ECB block
    return 0;
}
// caller map — exactly one site each, no blx/pointer/constructed refs
//   [confirmed]:
//   encrypt helper 0x080186c4 ← region-read 0x08018718 ← dispatch 0x08014140
//   decrypt helper 0x08018770 ← region-write 0x080187c4 ← dispatch 0x08014008
//   set-key calls: single sites 0x080186e6 / 0x08018792
```

## Window semantics

```c
// boot static window table (write bounds) [confirmed]:
//   0xc0→0x08029000/0x800   0xc1→0x08020000/0x8000
//   0xc2→0x08028000/0x1000  0xc3→0x0802a000/0x800
//   0xc4→0x0802b000/0x45000 0xc5→0x08070000/0x15000
//   0xc6→0x0802a800/0x800   0xc7→0x08000000/0 (disabled)
// region-read/write dispatchers: read 0x08014140, write 0x08014008 [confirmed]

void boot_region_read(uint8_t reg, uint32_t off, uint8_t *dst, uint32_t len) {
    // → 0x08018718; streams own-len gated on base magic != 0xffffffff,
    //   len field at base+4; 0xc4 uses header +0x18 [confirmed]
    if (reg == 0xc4 || reg == 0xc7) {          // encrypted view [confirmed]
        flash_read_plain(base(reg) + off, staging, len);
        aes256_ecb(ENCRYPT, aes_ctx, staging, dst, len);
        // chunk len %16 != 0 → returns 0 bytes → stream stall [confirmed]
    } else {
        flash_read_plain(base(reg) + off, dst, len);
    }
}

void boot_region_write(uint8_t reg, uint32_t off, const uint8_t *src,
                       uint32_t len) {
    // → 0x080187c4 → page programmer 0x080184fc [confirmed]
    if (reg == 0xc4 || reg == 0xc7) {
        int rc = aes256_ecb(DECRYPT, aes_ctx, src, staging, len);
        if (rc) return 0;      // crypto failure → 0 bytes written;
                               // chunk still ACKed (swallowed) [confirmed]
    } else {
        memcpy(staging, src, len);
    }
    program_page(base(reg) + off, staging);    // erase+program 0x800 page
}
```

## Page programmer (shared primitive)

```c
void program_page(uint32_t target, uint8_t *src) {   // boot 0x080184fc [confirmed]
    page = target & ~0x7ff;                    // align down 0x800
    // preserve unaffected leading/trailing bytes of src staging
    flash_unlock();                            // 0x0801c520
    flash_erase_page(page);                    // 0x0801c6b4
    for (i = 0; i < 0x800; i += 4)
        flash_program_u32(page + i, *(u32*)(src + i));  // 0x0801c664
    flash_lock();                              // 0x0801c53c
}
// ONLY direct caller = write path 0x08018814 [confirmed]
// app twin: writer 0x08038abc, same shape, staging 0x2000bbd4 [confirmed]
// STM32 flash helper library is shared between images —
//   see flash-inventory.md table (unlock/lock/option_*/erase/program)
```

## App-side window semantics

```c
void app_region_write(uint8_t reg, uint32_t off, const uint8_t *src,
                      uint32_t len) {
    // app 0x08038abc [confirmed]:
    if (reg == 0xc4 || reg == 0xc7) return 0;  // rejected [confirmed]
    base = window_base(reg);                   // 0xc0–0xc7, NOT 0xca
    // NOTE: 0xca falls through to generic path → erases+reprograms
    //   flash page 0 (boot image) with NO bounds check — NEVER PROBE
    //   (sensel-docs/registers.md) [confirmed]
    // offset = unbounded u32; base+offset wraps mod 2^32 →
    //   arbitrary-address read via staging memcpy (fullflash
    //   extraction primitive); oversized chunks overflow 2 KB
    //   staging buffer 0x2000bbd4..0x2000c3d4 [confirmed]
}
// app read protection: 0xc4/0xc7 dispatch reads flash into bounce
//   buffer but returns 0 bytes (copy skipped) → ack-then-silence
//   signature [confirmed]
```

## Dead crypto inventory (all proven unreachable)

```c
// crypto library cluster 0x08007000–0x0800adff (~12 KB) [confirmed]:
//   MD5 consts @0x0800925c, SHA-1 @0x0800a2fc,
//   SHA-256 block @0x08009ee4 + init @0x0800a7b0 + final @0x0800a734
//   + pad @0x0800a828 + update @0x0800ac5c,
//   HMAC-SHA256 keysetup @0x0800a99c + final @0x0800ad20,
//   second hash-round impl @0x080086c8, HMAC-style wrappers
//   @0x0800a828/0x0800ad20 — ZERO inbound: no pointers (odd+even
//   image-wide), no literals, no movw/movt, no xrefs, no vectors,
//   all blx sites are RAM-struct callbacks [confirmed]
//
// firmware-auth island 0x08004968–0x08007000 (~9.8 KB) [confirmed]:
//   CMAC-style MAC module — init 0x08004af8-family, update/final
//   frag 0x0800567a (747 B): alg-select [ctx+0x34] 0x18/0x20 →
//   CRC helpers 0x08000d20/0x080014fc/0x080005b0, 16-B rev+eor CBC
//   feed-forward + block counter + padding tail, errors 0xc1e/0xc20
//   sole external entry fun_0x08006d4c called ONLY from dead cluster
//   → production updates NEVER authenticate firmware [confirmed]
//
// zero-caller island 0x08010000–0x08011000 (~2.5 KB) [confirmed]
// off-path AES sites: 7 key-expander callers
//   0x0800282a/0x08002f86/0x080033de/0x080035e8/0x08004b5c/
//   0x08005aa0/0x08006932 + tolerant wrappers — all in unreached
//   dead-library bytes, unrelated to live paths [confirmed]
```

## Update-length contract

```c
// .sensel file = raw AES-256-ECB ciphertext of app image; length MUST
//   be multiple of 16 (else 0xc1d after ACKing earlier chunks) [confirmed]
// host verifies by 0xc4 ciphertext readback — proves the FILE, not
//   the plaintext flash content [confirmed]
// key is fleet-uniform by distribution argument (single .sensel per
//   release must decrypt on every device); confidentiality nominal,
//   integrity none, anti-rollback none [confirmed]
```

## Gaps

- `0xc7` size-0 window: no in-image consumer exists — every AES
  pipeline stage has a single caller chain ending at the `0xc4`/`0xc7`
  register dispatch; the window is unreachable through the
  size-checked register interface and nothing else calls the
  pipeline [confirmed]. Only a hypothetical external host consumer
  of the helpers remains [unknown].
- Whether any *computed* (non-literal) address reaches dead crypto —
  no precedent in codebase; residual theoretical channel [unknown].
