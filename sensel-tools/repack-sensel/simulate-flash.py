#!/usr/bin/env python3
"""Simulate a Sensel Morph firmware-update flash run entirely in memory.

Models the proven update flow (firmware/analysis/journal.md, 2026-11-28 entries) against a .sensel file:

  host                    device (boot/factory firmware)
  -----                    ---------------------------
  write 0xc0 header        36-byte validity header @ flash 0x08029000:
    magic 0x67452301         +0x00 magic le32, +0x04 own-len=36,
    size  = file.Length      +0x08..+0x17 reserved 0xff,
    rest  = 0xff             +0x18 app size le32, +0x1c copy1 magic,
  0xc8 reset --------------> +0x20 copy2 seal u64 {magic,0}
                             decision: magic!=0xcafefeed -> factory
  stream file via 0xc4      AES-256-ECB decrypt each 16B block (no IV),
    2048-byte chunks         write plaintext to app window 0x0802b000
  read back 0xc4            encrypted view -> byte-compare vs file
                            (wire: autonomous 81 c4 00 stream — boot has
                            no random-access read; len = header +0x18,
                            gated on magic != 0xffffffff)
  write 0xc0 committed      magic = 0xcafefeed
  0xc8 reset --------------> copy1 erased -> trial-boot: write copy1 @+0x1c,
                             chain-boot app reset vector *(0x0802b004)
                             in the SAME reset
  (app runs, seals copy2)   app startup writes ONLY +0x20 = 0xcafefeed;
                             +0x24 is never written (vestigial u64 guard)
  next reset --------------> copy1+copy2 set -> permanent chain-boot

Anti-brick: if the app fails before sealing copy2, the next boot sees
copy1 set + copy2 clear -> factory fallback.

Also modeled (boot-update-state-machine.md): the 0x2000fff8 SRAM
sentinel — 0xdeadbeef (armed by register 0xed, --enter-dfu) diverts the
next reset into the STM32 ROM system-memory bootloader before the
header decision is even consulted; boot consumes it by writing
0xcafefeed. And the corrupted-ciphertext case: the 0xc4 readback
compares against the host file, so a corrupt file passes transport
verify — only trial-boot protects against it.

Usage:
    simulate-flash.py <file.sensel> [--boot boot-factory.bin]
                     [--reference application.bin]
"""
import argparse
import importlib.util
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
_spec = importlib.util.spec_from_file_location(
    'repack_sensel', os.path.join(HERE, 'repack-sensel.py'))
_rs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_rs)
aes_ecb = _rs.aes_ecb
_extract_key = _rs._extract_key

APP_BASE = 0x0802B000
APP_WINDOW = 0x45000            # 0xc4 window size (boot region table)
RAM_LO, RAM_HI = 0x20000000, 0x20010000
MAGIC_PRE = 0x67452301   # host pre-write header magic (01 23 45 67)
MAGIC_OK = 0xCAFEBEED    # committed/boot-valid magic (ed fe fe ca)
ERASED = 0xFFFFFFFF      # erased flash word
SENTINEL_DFU = 0xDEADBEEF  # 0x2000fff8 -> ROM system-memory bootloader
SENTINEL_MARK = 0xCAFEBEED # boot's consumed-sentinel marker

_failures = 0


def check(cond, msg):
    global _failures
    print(('PASS' if cond else 'FAIL') + f': {msg}')
    if not cond:
        _failures += 1


def info(msg):
    print(f'INFO: {msg}')


def u32(b, off):
    return struct.unpack_from('<I', b, off)[0]


def w32(b, off, v):
    struct.pack_into('<I', b, off, v)


def build_header(file_len):
    """The flash-header region the host/boot/app treat as the validity
    header. The host-written template is 36 bytes (own-len field @+4),
    but the validation copies live at +0x1c/+0x20 — copy2's seal u64
    spans +0x20..+0x27, i.e. 4 bytes past the template into adjacent
    (erased) flash. Model the whole region as 64 bytes of 0xff with the
    36-byte template up front."""
    h = bytearray(b'\xff' * 64)
    w32(h, 0x00, MAGIC_PRE)      # pre-write magic; host patches later
    w32(h, 0x04, 36)             # own length
    w32(h, 0x18, file_len)       # application size = file.Length
    return h


def boot_decision(h, sentinel=0):
    """Model of the boot chain-boot decision (boot-update-state-machine.md).

    Priority order (all proven): SRAM sentinel 0x2000fff8 first, then the
    0xc0 header copies. Returns 'rom-dfu', 'factory', 'trial-boot', or
    'chain-boot'; for 'trial-boot' the caller must first apply the side
    effect (copy1 write) itself — boot writes copy1 and chain-boots the
    app in the SAME reset, it does not wait for another one.
    """
    if sentinel == SENTINEL_DFU:
        return 'rom-dfu'           # boot writes SENTINEL_MARK, jumps ROM
    if u32(h, 0x00) != MAGIC_OK:
        return 'factory'
    copy1 = u32(h, 0x1C)
    copy2 = u32(h, 0x20)
    if copy1 == ERASED:
        return 'trial-boot'        # boot writes copy1, then chain-boots now
    if copy1 != MAGIC_OK:
        return 'factory'
    if copy2 != MAGIC_OK:
        return 'factory'           # trial-booted once, app never sealed
    return 'chain-boot'


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument('sensel', help='.sensel firmware file (AES-256-ECB ciphertext)')
    ap.add_argument('--boot', default=os.path.join(HERE, '..', '..',
                    'firmware', 'boot-factory.bin'))
    ap.add_argument('--reference', help='optional plaintext application.bin to compare')
    args = ap.parse_args()

    data = open(args.sensel, 'rb').read()
    key = _extract_key(args.boot)

    # ---- Stage 0: file sanity vs proven device limits ----
    check(len(data) <= APP_WINDOW,
          f'file length {len(data)} fits the 0xc4 app window ({APP_WINDOW} bytes)')

    # ---- Stage 1: host pre-write header + reset -> factory mode ----
    info('stage 1: host writes 0xc0 pre-write header, resets (0xc8)')
    check(len(data) % 16 == 0,
          f'file length {len(data)} is a multiple of 16 (boot rejects 0xc1d otherwise)')
    header = build_header(len(data))
    d = boot_decision(header)
    check(d == 'factory', f'pre-write header magic 0x{MAGIC_PRE:08x} -> boot decision {d!r} (expect factory)')

    # ---- Stage 2: host streams 0xc4; boot decrypts blockwise to flash ----
    info('stage 2: host streams file via 0xc4 in 2048-byte chunks; boot AES-256-ECB decrypts to 0x0802b000')
    app_image = aes_ecb(data, key, decrypt=True)  # ECB blockwise == chunked decrypt (2048%16==0)
    check(len(app_image) == len(data), 'decrypted image length == file length')
    readback = aes_ecb(app_image, key)      # 0xc4 readback is the encrypted view
    check(readback == data, '0xc4 readback byte-compare vs host file passes')

    # ---- Stage 3: host commits header + reset -> trial-boot ----
    info('stage 3: host writes 0xc0 committed header (0xcafefeed), resets')
    w32(header, 0x00, MAGIC_OK)
    d = boot_decision(header)
    check(d == 'trial-boot', f'committed header -> boot decision {d!r} (expect trial-boot)')
    if d == 'trial-boot':
        w32(header, 0x1C, MAGIC_OK)        # boot side effect: seal copy1
        # boot chain-boots the app in the SAME reset — no extra reset needed
        # sanity: same state with copy2 still erased would fall back next reset
        probe = bytearray(header)
        check(boot_decision(probe) == 'factory',
              'trial-booted but unsealed -> factory fallback (anti-brick, preview)')

    # ---- Stage 4: app boots, sanity-checks vector table, seals copy2 ----
    info('stage 4: application boots from decrypted image')
    msp, reset = u32(app_image, 0), u32(app_image, 4)
    vec_ok = RAM_LO <= msp < RAM_HI
    check(vec_ok, f'initial MSP 0x{msp:08x} in RAM range')
    vec_ok &= 0x0802B000 <= reset < APP_BASE + len(app_image) and reset & 1
    check(0x0802B000 <= reset < APP_BASE + len(app_image) and reset & 1,
          f'reset handler 0x{reset:08x} in app window, Thumb bit set')
    if vec_ok:
        # model successful app startup: seal copy2 word0 @+0x20 ONLY.
        # +0x24 is NEVER written by any code path — it stays 0xffffffff,
        # so the app's u64 {0xcafefeed,0} compare fails every boot and it
        # redundantly re-programs +0x20 (vestigial guard, proven).
        w32(header, 0x20, MAGIC_OK)
        check(u32(header, 0x24) == ERASED,
              'copy2 word1 (+0x24) remains erased — never written by app seal')
        d = boot_decision(header)
        check(d == 'chain-boot', f'after app seals copy2 -> boot decision {d!r} (expect chain-boot)')

    # ---- Stage 5: anti-brick demonstration ----
    info('stage 5: anti-brick — image that fails before sealing falls back to factory')
    bad = build_header(len(data))
    w32(bad, 0x00, MAGIC_OK)
    w32(bad, 0x1C, MAGIC_OK)                # trial-boot happened
    # copy2 left erased (0xffffffff from template)
    check(boot_decision(bad) == 'factory',
          'copy1 set + copy2 erased -> factory fallback (anti-brick works)')

    # ---- Stage 5b: corrupted .sensel — transport verify is blind, trial-boot catches it ----
    info('stage 5b: corrupted ciphertext passes 0xc4 readback but fails trial-boot')
    corrupt = bytearray(data)
    corrupt[8] ^= 0xFF                      # inside AES block 0 -> destroys MSP
    corrupt_img = aes_ecb(bytes(corrupt), key, decrypt=True)
    corrupt_readback = aes_ecb(corrupt_img, key)
    check(corrupt_readback == bytes(corrupt),
          '0xc4 readback still byte-matches the (corrupt) file — transport verify cannot detect it')
    cmsp, creset = u32(corrupt_img, 0), u32(corrupt_img, 4)
    cvec_ok = RAM_LO <= cmsp < RAM_HI and \
        0x0802B000 <= creset < APP_BASE + len(corrupt_img) and creset & 1
    check(not cvec_ok, f'corrupted image vectors invalid (MSP 0x{cmsp:08x}) — app cannot start')
    # model the failed boot: `bad` = committed header + copy1 sealed by
    # boot's trial-boot, copy2 left erased because the app died pre-seal
    check(boot_decision(bad) == 'factory',
          'corrupted image -> app never seals -> factory fallback on next boot')

    # ---- Stage 5c: 0xed DFU_RESET -> ROM system-memory bootloader ----
    info('stage 5c: 0xed DFU_RESET sentinel path (sensel-flash-firmware --enter-dfu)')
    check(boot_decision(header, sentinel=SENTINEL_DFU) == 'rom-dfu',
          'sentinel 0xdeadbeef -> ROM bootloader decision (priority over header)')
    # boot consumes the sentinel (writes 0xcafefeed marker) before jumping
    check(boot_decision(header, sentinel=SENTINEL_MARK) == 'chain-boot',
          'sentinel consumed -> normal chain-boot decision resumes')

    # ---- Stage 6: optional plaintext reference compare ----
    if args.reference:
        ref = open(args.reference, 'rb').read()
        check(app_image == ref, 'decrypted image byte-equals --reference plaintext')

    print(f'VERDICT: {"PASS" if _failures == 0 else f"FAIL ({_failures} checks failed)"}')
    sys.exit(0 if _failures == 0 else 1)


if __name__ == '__main__':
    main()
