#!/usr/bin/env python3
"""Carve the factory contact maps embedded in the Sensel Morph application
firmware (application.bin) into .senselmap files.

The firmware's overlay-mode handlers reference compiled-in 10-byte contact
records in flash. Five modes embed their full geometry in the image:

    ART      0x080588d0  20 records   (matches flash "Art" preset)
    QWERTY   0x08058998  79 records   (matches flash "QWERTY" preset)
    DVORAK   0x08058cb0  79 records   (firmware-only layout)
    AZERTY   0x08058fc8  80 records   (firmware-only layout, +1 key)
    BUCHLA   0x080592e8 315 records   (306-record flash preset + 9 extra;
                                      code holds a pointer to record 306)

Record format (10 bytes): bytes 0-6 event values, bytes 7-9 LED triple —
identical to the preset stride used by sensel-tools/extract-overlays.

Usage: extract-factory-maps.py <application.bin> [--outdir DIR]
"""
import os
import sys

APP_BASE = 0x0802b000

MAPS = [
    ('art',      'Art',             'ART',      0x080588d0, 20),
    ('qwerty',   'QWERTY Keyboard', 'QWERTY',   0x08058998, 79),
    ('dvorak',   'DVORAK',          'DVORAK',   0x08058cb0, 79),
    ('azerty',   'AZERTY',          'AZERTY',   0x08058fc8, 80),
    ('buchla',   'Buchla Thunder',  'BUCHLA',   0x080592e8, 315),
]

STRIDE = 10


def fmt_num(v):
    if isinstance(v, float):
        if v == int(v):
            return str(int(v))
        return ('%.4f' % v).rstrip('0').rstrip('.')
    return str(v)


def write_senselmap(path, key, display_name, map_label, records):
    count = len(records)
    values = [r[:7] for r in records]
    leds = [r[7:10] for r in records]
    positions = [(0, 0, 0, 0)] * count
    settings = [(0, 0, 0, 0, 0)] * count
    with open(path, 'w') as f:
        f.write("SenselMap\n")
        f.write("19\n")
        f.write(f"{count}\n7\n")
        for row in values:
            f.write(','.join(map(str, row)) + '\n')
        for row in values:
            f.write(','.join(map(str, row)) + '\n')
        f.write(f"{display_name}\n")
        f.write(f"{map_label}\n")
        f.write(f"{count}\n3\n")
        for row in leds:
            f.write(','.join(map(str, row)) + '\n')
        for row in leds:
            f.write(','.join(map(str, row)) + '\n')
        f.write(f"{count}\n4\n")
        for row in positions:
            f.write(','.join(fmt_num(v) for v in row) + '\n')
        for row in positions:
            f.write(','.join(fmt_num(v) for v in row) + '\n')
        f.write(f"{count}\n5\n")
        for row in settings:
            f.write(','.join(map(str, row)) + '\n')
        f.write(',' * (count + 1) + '\n')


def main():
    args = sys.argv[1:]
    outdir = 'overlays/factory'
    if '--outdir' in args:
        i = args.index('--outdir')
        outdir = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print("usage: extract-factory-maps.py <application.bin> [--outdir DIR]",
              file=sys.stderr)
        sys.exit(1)

    with open(args[0], 'rb') as f:
        data = f.read()

    os.makedirs(outdir, exist_ok=True)
    for key, display_name, map_label, addr, count in MAPS:
        off = addr - APP_BASE
        records = [data[off + i * STRIDE: off + (i + 1) * STRIDE]
                   for i in range(count)]
        path = os.path.join(outdir, f"{key}.senselmap")
        write_senselmap(path, key, display_name, map_label, records)
        print(f"extracted: {display_name} ({count} regions, "
              f"firmware {hex(addr)}) -> {path}")


if __name__ == '__main__':
    main()
