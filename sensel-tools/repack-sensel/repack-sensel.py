#!/usr/bin/env python3
"""Repack an extracted Sensel Morph application image into a .sensel
firmware-update file.

The official encrypted.sensel format is raw AES-256-ECB ciphertext of the
application flash image: no container, no header, no MAC, no signature.
The host streams the file verbatim into register 0xc4 FLASH_APP; the boot
firmware decrypts each 16-byte block independently (no IV, no chaining)
and writes plaintext flash. The file length is copied into the 0xc0 flash
header by the host, so the file must be exactly the image — nothing more.

The static 32-byte AES key lives in the boot/factory image at file offset
0x1f42c (copied to RAM 0x2000018c at reset; firmware/boot-factory.md).
The tool self-tests by decrypting its own output.

Length contract: input must be a multiple of 16 bytes (boot rejects other
lengths with error 0xc1d) and fit the 0xc4 app window (0x45000 bytes).
On encrypt, the input is sanity-checked as an application image
(vector-table MSP/reset-handler bounds, proven layout) unless --force
is given — a wrong input still produces a well-formed .sensel that only
fails trial-boot on hardware. The AES key is verified against the
known fleet-uniform value before use.

application.bin is 201,376 bytes = 12,586 blocks, so no padding is
ever needed.

Usage:
    repack-sensel.py <application.bin> [--boot boot-factory.bin]
                     [--out FILE.sensel] [--decrypt] [--force]

    --decrypt   treat the input as a .sensel file and write plaintext
    --force     skip the application-image sanity check on encrypt
"""
import os
import sys

# --- AES-256 (Rijndael, Nk=8, Nr=14), public-domain style compact impl ---

SBOX = []
INV_SBOX = []


def _init_aes_tables():
    p = q = 1
    sbox = [0] * 256
    while True:
        p = p ^ ((p << 1) & 0xFF) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1
        q ^= q << 2
        q ^= q << 4
        q &= 0xFF
        if q & 0x80:
            q ^= 0x09
        xformed = q ^ ((q << 1) | (q >> 7)) ^ ((q << 2) | (q >> 6)) \
            ^ ((q << 3) | (q >> 5)) ^ ((q << 4) | (q >> 4))
        sbox[p] = (xformed ^ 0x63) & 0xFF
        if p == 1:
            break
    sbox[0] = 0x63
    inv = [0] * 256
    for i, v in enumerate(sbox):
        inv[v] = i
    return sbox, inv


SBOX, INV_SBOX = _init_aes_tables()
RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]


def _xtime(a):
    a <<= 1
    if a & 0x100:
        a ^= 0x11B
    return a & 0xFF


def _mul(a, b):
    r = 0
    while b:
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _sub_word(w):
    return [SBOX[b] for b in w]


def _rot_word(w):
    return w[1:] + w[:1]


def _expand_key(key):
    # key: 32 bytes -> 15 round keys of 16 bytes (240 bytes total)
    nk = 8
    nr = 14
    words = [list(key[4 * i:4 * i + 4]) for i in range(nk)]
    for i in range(nk, 4 * (nr + 1)):
        t = list(words[i - 1])
        if i % nk == 0:
            t = _sub_word(_rot_word(t))
            t[0] ^= RCON[i // nk - 1]
        elif i % nk == 4:
            t = _sub_word(t)
        words.append([words[i - nk][j] ^ t[j] for j in range(4)])
    rk = []
    for r in range(nr + 1):
        rk.append([b for w in words[4 * r:4 * r + 4] for b in w])
    return rk


def _add_round_key(s, rk):
    for c in range(4):
        for r in range(4):
            s[r][c] ^= rk[c * 4 + r]


def _sub_bytes(s):
    for r in range(4):
        for c in range(4):
            s[r][c] = SBOX[s[r][c]]


def _inv_sub_bytes(s):
    for r in range(4):
        for c in range(4):
            s[r][c] = INV_SBOX[s[r][c]]


def _shift_rows(s):
    for r in range(1, 4):
        s[r] = s[r][r:] + s[r][:r]


def _inv_shift_rows(s):
    for r in range(1, 4):
        s[r] = s[r][-r:] + s[r][:-r]


def _mix_columns(s):
    for c in range(4):
        a = [s[r][c] for r in range(4)]
        s[0][c] = _mul(a[0], 2) ^ _mul(a[1], 3) ^ a[2] ^ a[3]
        s[1][c] = a[0] ^ _mul(a[1], 2) ^ _mul(a[2], 3) ^ a[3]
        s[2][c] = a[0] ^ a[1] ^ _mul(a[2], 2) ^ _mul(a[3], 3)
        s[3][c] = _mul(a[0], 3) ^ a[1] ^ a[2] ^ _mul(a[3], 2)


def _inv_mix_columns(s):
    for c in range(4):
        a = [s[r][c] for r in range(4)]
        s[0][c] = _mul(a[0], 14) ^ _mul(a[1], 11) ^ _mul(a[2], 13) ^ _mul(a[3], 9)
        s[1][c] = _mul(a[0], 9) ^ _mul(a[1], 14) ^ _mul(a[2], 11) ^ _mul(a[3], 13)
        s[2][c] = _mul(a[0], 13) ^ _mul(a[1], 9) ^ _mul(a[2], 14) ^ _mul(a[3], 11)
        s[3][c] = _mul(a[0], 11) ^ _mul(a[1], 13) ^ _mul(a[2], 9) ^ _mul(a[3], 14)


def _crypt_block(block, rk, decrypt=False):
    # state[r][c] = block[c*4+r]  (column-major, standard AES)
    s = [[block[c * 4 + r] for c in range(4)] for r in range(4)]
    if not decrypt:
        _add_round_key(s, rk[0])
        for rnd in range(1, 14):
            _sub_bytes(s)
            _shift_rows(s)
            _mix_columns(s)
            _add_round_key(s, rk[rnd])
        _sub_bytes(s)
        _shift_rows(s)
        _add_round_key(s, rk[14])
    else:
        _add_round_key(s, rk[14])
        for rnd in range(13, 0, -1):
            _inv_shift_rows(s)
            _inv_sub_bytes(s)
            _add_round_key(s, rk[rnd])
            _inv_mix_columns(s)
        _inv_shift_rows(s)
        _inv_sub_bytes(s)
        _add_round_key(s, rk[0])
    return bytes(s[r][c] for c in range(4) for r in range(4))


def aes_ecb(data, key, decrypt=False):
    rk = _expand_key(key)
    fn = (lambda b: _crypt_block(b, rk, True)) if decrypt else (lambda b: _crypt_block(b, rk))
    return b''.join(fn(data[i:i + 16]) for i in range(0, len(data), 16))


# --- tool ---

KEY_FILE_OFFSET = 0x1F42C
KEY_SIZE = 32
# Fleet-uniform AES-256-ECB key (boot-factory.bin @0x1f42c, proven
# instruction-level; see firmware/boot-factory.md). Verified on extract
# so a wrong --boot file fails here instead of on-device.
KEY_PREFIX = bytes.fromhex('abd088f5')
KEY_SUFFIX = bytes.fromhex('f2964ead')

APP_BASE = 0x0802B000
APP_WINDOW = 0x45000
RAM_LO, RAM_HI = 0x20000000, 0x20010000
REFERENCE_APP_SIZE = 201376   # firmware 0.19.216 application.bin

NIST_KEY = bytes(range(32))
NIST_PT = bytes.fromhex('00112233445566778899aabbccddeeff')
NIST_CT = bytes.fromhex('8ea2b7ca516745bfeafc49904b496089')


def _u32(b, off):
    return int.from_bytes(b[off:off + 4], 'little')


def _check_app_image(data):
    """Verify the plaintext input looks like a Morph application image:
    vector-table MSP in SRAM, reset handler inside the app window with
    the Thumb bit set, size within the 0xc4 window. Mirrors the checks
    simulate-flash.py runs post-decrypt."""
    if len(data) > APP_WINDOW:
        sys.exit(f'error: input {len(data)} bytes exceeds the 0xc4 app '
                 f'window ({APP_WINDOW}) — not an application image '
                 '(use --force to override)')
    msp, reset = _u32(data, 0), _u32(data, 4)
    if not (RAM_LO <= msp < RAM_HI):
        sys.exit(f'error: initial MSP 0x{msp:08x} not in SRAM range — '
                 'input does not look like an application image '
                '(use --force to override)')
    if not (APP_BASE <= reset < APP_BASE + len(data) and reset & 1):
        sys.exit(f'error: reset handler 0x{reset:08x} outside app window '
                 f'0x{APP_BASE:08x}..0x{APP_BASE + len(data):08x} or '
                 'missing Thumb bit — input does not look like an '
                 'application image (use --force to override)')


def _selftest():
    if aes_ecb(NIST_PT, NIST_KEY) != NIST_CT:
        sys.exit('internal AES self-test FAILED (encrypt)')
    if aes_ecb(NIST_CT, NIST_KEY, decrypt=True) != NIST_PT:
        sys.exit('internal AES self-test FAILED (decrypt)')


def _extract_key(boot_path):
    with open(boot_path, 'rb') as f:
        f.seek(KEY_FILE_OFFSET)
        key = f.read(KEY_SIZE)
    if len(key) != KEY_SIZE:
        sys.exit(f'error: {boot_path} too short for key at 0x{KEY_FILE_OFFSET:x}')
    if key[:4] != KEY_PREFIX or key[-4:] != KEY_SUFFIX:
        sys.exit(f'error: key extracted from {boot_path} @0x{KEY_FILE_OFFSET:x} '
                 f'({key[:4].hex()}…{key[-4:].hex()}) does not match the '
                 f'known fleet key ({KEY_PREFIX.hex()}…{KEY_SUFFIX.hex()}) — '
                 'wrong --boot image? refusing to encrypt with an unverified key')
    return key


def main():
    args = sys.argv[1:]
    boot = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        '..', '..', 'firmware', 'boot-factory.bin')
    out = None
    decrypt = False
    force = False
    if '--boot' in args:
        i = args.index('--boot')
        boot = args[i + 1]
        del args[i:i + 2]
    if '--out' in args:
        i = args.index('--out')
        out = args[i + 1]
        del args[i:i + 2]
    if '--decrypt' in args:
        decrypt = True
        args.remove('--decrypt')
    if '--force' in args:
        force = True
        args.remove('--force')
    if len(args) != 1:
        print('usage: repack-sensel.py <application.bin> [--boot boot-factory.bin]\n'
              '                     [--out FILE.sensel] [--decrypt] [--force]',
              file=sys.stderr)
        sys.exit(1)

    _selftest()

    with open(args[0], 'rb') as f:
        data = f.read()
    if not data:
        sys.exit('error: empty input')
    if len(data) % 16:
        sys.exit(f'error: input length {len(data)} is not a multiple of 16 '
                 '(boot rejects it with 0xc1d); pad externally if intended')

    if not decrypt and not force:
        _check_app_image(data)

    key = _extract_key(boot)

    if decrypt:
        result = aes_ecb(data, key, decrypt=True)
        # verify by re-encrypting
        if aes_ecb(result, key) != data:
            sys.exit('error: decrypt/re-encrypt round-trip failed')
    else:
        result = aes_ecb(data, key)
        if aes_ecb(result, key, decrypt=True) != data:
            sys.exit('error: encrypt/decrypt round-trip failed')

    if out is None:
        base = os.path.splitext(args[0])[0]
        out = base + ('.bin' if decrypt else '.sensel')
    with open(out, 'wb') as f:
        f.write(result)

    print(f"{'decrypted' if decrypt else 'encrypted'}: {args[0]} "
          f"({len(data)} bytes, {len(data)//16} blocks)")
    print(f"key: {boot} @0x{KEY_FILE_OFFSET:x}")
    print(f"output: {out} ({len(result)} bytes)")
    if not decrypt:
        print('note: .sensel is AES-256-ECB ciphertext of the application '
              'image — no container/header/MAC. The host writes the file '
              'length into the 0xc0 flash header itself.')
        if len(data) != REFERENCE_APP_SIZE:
            print(f'note: size {len(data)} differs from the reference '
                  f'application image ({REFERENCE_APP_SIZE} bytes, fw '
                  '0.19.216) — fine for other firmware versions, just '
                  'confirm this is the intended image')


if __name__ == '__main__':
    main()
