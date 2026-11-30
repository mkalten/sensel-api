#!/usr/bin/env python3
"""Convert a Sensel Morph overlay-flash binary dump into .senselmap text files.

Input is a 17408-byte dump of flash region 0xc5 as produced by
sensel-dump-flash (--region overlays). One .senselmap is written per
populated contact-map slot; the Morph device-settings slot is written
as raw bytes. Format references: sensel-docs/overlays.md and the
hardware-verified senseless project documentation."""
import os
import sys
import struct

MAGIC = b'\xca\xfe\xfe\xed'
REGION_SIZE = 17408
VERSION = 1

SLOTS = [
    (12, 'qwerty',           "QWERTY Keyboard",  1024, 79,  'preset'),
    (16, 'piano',            "Piano",            1024, 38,  'preset'),
    (20, 'music_production', "Music Production", 1024, 47,  'preset'),
    (24, 'drum_pad',         "Drum Pad",         1024, 21,  'preset'),
    (28, 'art',              "Art",              1024, 20,  'preset'),
    (32, 'gaming',           "Gaming",           1024, 23,  'preset'),
    (36, 'morph',            "Morph",            1024, 0,   'settings'),
    (40, 'video_editing',    "Video Editing",    1024, 66,  'preset'),
    (44, 'innovators',       "Innovator's",      2048, 96,  'innovators'),
    (48, 'no_overlay',       "No Overlay",       1024, 1,   'preset'),
    (52, 'buchla',           "Buchla Thunder",   4096, 306, 'preset')
]


def read_le32(data, offset):
    return struct.unpack_from('<I', data, offset)[0]


def fmt_num(v):
    if isinstance(v, float):
        if v == int(v):
            return str(int(v))
        return ('%.4f' % v).rstrip('0').rstrip('.')
    return str(v)


def extract_overlay(data, outdir, slot_entry):
    header_offset, overlay_key, display_name, data_size, region_count, kind = slot_entry
    slot_offset = data[header_offset + 1] * 256
    if slot_offset == 0 or slot_offset >= len(data):
        return

    if kind == 'settings':
        settings_data = data[slot_offset + 4:slot_offset + 13]
        settings_path = os.path.join(outdir, 'morph-settings.txt')
        with open(settings_path, 'w') as f:
            f.write("# Morph device-settings slot, 9 bytes, raw\n")
            f.write(','.join(map(str, settings_data)) + '\n')
        print(f"extracted: {display_name} (device settings) -> {settings_path}")
        return

    stride = 20 if kind == 'innovators' else 10
    body_offset = slot_offset + 4
    records = []
    for _ in range(region_count):
        records.append(data[body_offset:body_offset + stride])
        body_offset += stride

    # preset maps carry the label as 0x0d0d-wrapped ASCII after the records
    map_label = overlay_key
    if kind == 'preset':
        label_start = data.find(b'\x0d\x0d', body_offset)
        if 0 < label_start < slot_offset + data_size:
            label_end = data.find(b'\x0d\x0d', label_start + 2)
            if label_end > label_start + 2:
                try:
                    map_label = data[label_start + 2:label_end].decode('ascii')
                except UnicodeDecodeError:
                    pass

    values = [record[:7] for record in records]
    leds = [record[7:10] for record in records]
    positions = []
    settings = []

    if kind == 'innovators':
        for record in records:
            x = record[10] + record[11] / 256.0
            y = record[12] + record[13] / 256.0
            w = record[14] + record[15] / 256.0
            h = record[16] + record[17] / 256.0
            positions.append((x, y, w, h))
            settings.append((record[18], 0, 0, 0, record[19]))
    else:
        positions = [(0, 0, 0, 0)] * region_count
        settings = [(0, 0, 0, 0, 0)] * region_count

    file_path = os.path.join(outdir, f"{overlay_key}.senselmap")
    with open(file_path, 'w') as f:
        f.write("SenselMap\n")
        f.write("19\n")
        f.write(f"{region_count}\n7\n")
        for row in values:
            f.write(','.join(map(str, row)) + '\n')
        for row in values:
            f.write(','.join(map(str, row)) + '\n')
        f.write(f"{display_name}\n")
        f.write(f"{map_label}\n")
        f.write(f"{region_count}\n3\n")
        for row in leds:
            f.write(','.join(map(str, row)) + '\n')
        for row in leds:
            f.write(','.join(map(str, row)) + '\n')
        f.write(f"{region_count}\n4\n")
        for row in positions:
            f.write(','.join(fmt_num(v) for v in row) + '\n')
        for row in positions:
            f.write(','.join(fmt_num(v) for v in row) + '\n')
        f.write(f"{region_count}\n5\n")
        for row in settings:
            f.write(','.join(map(str, row)) + '\n')
        f.write(',' * (region_count + 1) + '\n')

    print(f"extracted: {display_name} ({region_count} regions) -> {file_path}")


def main():
    args = sys.argv[1:]
    outdir = 'overlays'
    if '--outdir' in args:
        i = args.index('--outdir')
        outdir = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        print("usage: extract-overlays.py <dump.bin> [--outdir DIR]", file=sys.stderr)
        sys.exit(1)

    input_file = args[0]
    if not os.path.isfile(input_file):
        print(f"error: file {input_file} does not exist", file=sys.stderr)
        sys.exit(1)

    with open(input_file, 'rb') as f:
        data = f.read()

    if len(data) != REGION_SIZE:
        print(f"error: file size must be exactly {REGION_SIZE} bytes", file=sys.stderr)
        sys.exit(1)
    if data[:4] != MAGIC:
        print("error: invalid magic - not an overlay flash dump", file=sys.stderr)
        sys.exit(1)
    if read_le32(data, 4) != REGION_SIZE or read_le32(data, 8) != VERSION:
        print("error: unsupported header values", file=sys.stderr)
        sys.exit(1)

    os.makedirs(outdir, exist_ok=True)

    for slot_entry in SLOTS:
        header_offset = slot_entry[0]
        if data[header_offset] != 0xff:  # populated
            extract_overlay(data, outdir, slot_entry)


if __name__ == '__main__':
    main()
