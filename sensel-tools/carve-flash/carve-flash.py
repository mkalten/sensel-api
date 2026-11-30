#!/usr/bin/env python3
"""Carve a Sensel Morph full-flash dump (512KB, from sensel-dump-flash
--region fullflash) into its firmware images and data regions.

File offset 0 = flash base 0x08000000. Layout detection is automatic
(vector-table scan, magic search, embedded flash-header size field);
the validated fw-0.19.216 landmarks are expectations, not assumptions -
deviations are reported but carving proceeds with what was detected."""
import os
import sys
import struct
import hashlib
import json
import re

FLASH_SIZE = 524288


def read_le32(data, offset):
    return struct.unpack_from("<I", data, offset)[0]


def find_vector_tables(data):
    tables = []
    for offset in range(0, len(data) - 32, 4):
        sp = read_le32(data, offset)
        reset = read_le32(data, offset + 4)
        if not (0x20000000 <= sp <= 0x20020000):
            continue
        if not (0x08000001 <= reset <= 0x08080000 and reset & 1):
            continue
        followers = sum(1 for i in range(2, 8)
                        if 0x08000001 <= read_le32(data, offset + i * 4) <= 0x08080000)
        if followers >= 4:
            tables.append((offset, sp, reset))
    return tables


def find_image_end(data, start_offset):
    """first fully-ff 4KB block after start_offset (images are content-solid)"""
    for offset in range(start_offset + 4096, len(data) - 4096, 4096):
        if data[offset:offset + 4096] == b'\xff' * 4096:
            return offset
    return len(data)


def find_build_metadata(data):
    metadata = {}
    for match in re.finditer(rb"BUILD_(TIME|USER|BRANCH|COMMIT|DIRTY)=\x00*([^\x00\n]{1,80})", data):
        key, value = match.groups()
        metadata[key.decode()] = value.decode('ascii', 'replace').strip()
    return metadata


def carve(dump_path, outdir):
    with open(dump_path, "rb") as f:
        data = f.read()
    if len(data) != FLASH_SIZE:
        sys.stderr.write(f"error: input must be exactly {FLASH_SIZE} bytes\n")
        sys.exit(1)

    os.makedirs(outdir, exist_ok=True)
    warnings = []

    # --- vector tables ---
    tables = find_vector_tables(data)
    if not tables or tables[0][0] != 0:
        sys.stderr.write("error: no boot vector table at file offset 0 - not a fullflash dump?\n")
        sys.exit(1)
    boot_offset, boot_sp, boot_reset = tables[0]
    boot_end = find_image_end(data, boot_offset)
    # the calibration region (cali magic) is a hard landmark inside what the
    # ff-scan would otherwise include in the boot image - clamp there
    cali_pos_early = data.find(b'cali', 0x10000)
    if cali_pos_early > 0 and (cali_pos_early & ~0xfff) < boot_end:
        boot_end = cali_pos_early & ~0xfff

    # application: first vector table beyond the boot image
    app_table = None
    for t in tables[1:]:
        if t[0] >= boot_end:
            app_table = t
            break
    if app_table is None:
        warnings.append("no application vector table beyond boot image - falling back to 0x2b000")
        app_offset, app_sp, app_reset = 0x2b000, 0, 0
    else:
        app_offset, app_sp, app_reset = app_table
        if app_offset != 0x2b000:
            warnings.append(f"application vector table at 0x{app_offset:x}, expected 0x2b000 on fw 0.19.216")

    # application size: embedded flash header. Accepts both header magics —
    # committed 0xcafefeed and the 0x67452301 pre-write header an in-flight
    # update leaves behind (its +0x18 still holds the file length). own-len
    # at +4 must be 36, size at +24 in a plausible range.
    app_size = 201376
    size_source = "fallback"
    header_off = None
    for magic, mname in ((b'\xed\xfe\xfe\xca', 'cafefeed'),
                         (b'\x01\x23\x45\x67', 'pre-write')):
        for m in re.finditer(re.escape(magic), data):
            hoff = m.start()
            if read_le32(data, hoff + 4) == 36:
                candidate = read_le32(data, hoff + 24)
                if 50000 <= candidate <= 300000:
                    app_size = candidate
                    size_source = f"embedded-header@0x{hoff:x} ({mname})"
                    header_off = hoff
                    break
        if header_off is not None:
            break
    app_end = min(app_offset + app_size, len(data))

    # boot decision state from the header's copy fields
    # (boot-update-state-machine.md): magic!=cafefeed -> factory;
    # copy1 erased -> trial-boot; copy2a==copy1 -> chain-boot;
    # otherwise factory fallback.
    boot_state = None
    if header_off is not None and header_off + 0x28 <= len(data):
        hdr = data[header_off:header_off + 0x28]
        hmagic = read_le32(hdr, 0)
        copy1 = read_le32(hdr, 0x1c)
        copy2a = read_le32(hdr, 0x20)
        if hmagic != 0xcafefeed:
            boot_state = "factory (header magic not boot-valid)"
        elif copy1 == 0xffffffff:
            boot_state = "trial-boot pending (copy1 erased)"
        elif copy2a == copy1:
            boot_state = "chain-boot"
        else:
            boot_state = "factory fallback (copy1 set, copy2 mismatch)"

    boot_image = data[boot_offset:boot_end]
    app_image = data[app_offset:app_end]

    # --- data regions ---
    artifacts = {}
    cali_pos = cali_pos_early
    if cali_pos > 0:
        base = cali_pos & ~0xfff
        artifacts["calibration.bin"] = (data[base:base + 4096], base, base + 4096)
    else:
        warnings.append("cali magic not found - calibration blob skipped")

    snv1_pos = data.find(b'snv1', 0x10000)
    if snv1_pos > 0:
        base = snv1_pos & ~0xfff
        artifacts["serial-info.bin"] = (data[base:base + 4096], base, base + 4096)
    else:
        warnings.append("snv1 magic not found - serial-info blob skipped")

    # overlay region: table-first, search-fallback. The fw-0.19.216 entry
    # (0x70000) is used when it validates — a magic match is sufficient
    # since the blob's own u32 at +4 supplies the size (0x4400 = 17408;
    # same field boot's dynamic-length fn streams for 0xc5). When the
    # table entry does not validate, magic-search beyond app_end for a
    # hit with a plausible size field — stricter than table acceptance
    # because coincidental magic bytes in unexpected content are the
    # risk there. Searching from app_end keeps magic bytes inside a
    # larger app image from false-positiving.
    OVERLAY_MAGIC = b'\xca\xfe\xfe\xed'
    EXPECTED_OVERLAY_OFF = 458752
    OVERLAY_FALLBACK_SIZE = 17408

    def overlay_size_field(pos):
        cand = read_le32(data, pos + 4)
        return cand if 0x1000 <= cand <= 0x20000 else None

    overlay_pos = None
    overlay_size = OVERLAY_FALLBACK_SIZE
    if data[EXPECTED_OVERLAY_OFF:EXPECTED_OVERLAY_OFF + 4] == OVERLAY_MAGIC:
        overlay_pos = EXPECTED_OVERLAY_OFF
        sz = overlay_size_field(overlay_pos)
        if sz is not None:
            overlay_size = sz
        else:
            warnings.append("overlay size field implausible - using 17408")
    else:
        pos = app_end
        while True:
            pos = data.find(OVERLAY_MAGIC, pos)
            if pos < 0 or pos + 0x1000 > len(data):
                break
            sz = overlay_size_field(pos)
            if sz is not None:
                overlay_pos, overlay_size = pos, sz
                break
            pos += 1
        if overlay_pos is None:
            warnings.append("overlay magic not found beyond app image - overlays.bin skipped")
    if overlay_pos is not None:
        if overlay_pos != EXPECTED_OVERLAY_OFF:
            warnings.append(f"overlay magic at 0x{overlay_pos:x}, expected 0x70000 on fw 0.19.216")
        OVERLAY_BLOB = data[overlay_pos:overlay_pos + overlay_size]
        artifacts["overlays.bin"] = (OVERLAY_BLOB, overlay_pos, overlay_pos + overlay_size)

    # metadata windows (registers 0xc3/0xc6): empty on fw 0.19.216 but the
    # windows exist — emit as artifacts only when populated so future
    # firmware versions' metadata is not silently dropped
    for name, start, size in (("meta-a.bin", 0x2a000, 0x800),
                              ("meta-b.bin", 0x2a800, 0x800)):
        blob = data[start:start + size]
        if any(b != 0xff for b in blob):
            artifacts[name] = (blob, start, start + size)

    # unexpected-content check: flag populated 4KB blocks not covered by
    # any artifact or the header page — catches regions future firmware
    # versions may use that this carve does not know about
    covered = bytearray(len(data))
    def mark(s, e):
        covered[s:e] = b'\x01' * (e - s)
    mark(boot_offset, boot_end)
    mark(app_offset, app_end)
    for _, (blob, s, e) in artifacts.items():
        mark(s, e)
    if header_off is not None:
        mark(header_off & ~0xfff, (header_off & ~0xfff) + 0x1000)
    unexpected = []
    for bs in range(0, len(data), 4096):
        be = min(bs + 4096, len(data))
        blk = data[bs:be]
        if blk == b'\xff' * len(blk):
            continue
        if any(data[i] != 0xff and not covered[i] for i in range(bs, be)):
            unexpected.append(bs)
    for bs in unexpected[:8]:
        warnings.append(f"populated content outside known artifacts at file 0x{bs:x} "
                        f"(flash 0x{0x08000000 + bs:08x}) - not carved")
    if len(unexpected) > 8:
        warnings.append(f"... and {len(unexpected) - 8} more populated blocks outside artifacts")

    # --- write artifacts ---
    def write_file(name, content):
        with open(os.path.join(outdir, name), "wb") as f:
            f.write(content)

    write_file("boot-factory.bin", boot_image)
    write_file("application.bin", app_image)
    for name, (blob, _, _) in artifacts.items():
        write_file(name, blob)

    build = find_build_metadata(app_image)

    meta = {
        "input_sha256": hashlib.sha256(data).hexdigest(),
        "artifacts": {
            "boot-factory.bin": {
                "sha256": hashlib.sha256(boot_image).hexdigest(),
                "size": len(boot_image),
                "file_range": [boot_offset, boot_end],
                "flash_range": [hex(0x08000000 + boot_offset), hex(0x08000000 + boot_end)],
                "vector_table": {"sp": hex(boot_sp), "reset": hex(boot_reset)},
            },
            "application.bin": {
                "sha256": hashlib.sha256(app_image).hexdigest(),
                "size": len(app_image),
                "file_range": [app_offset, app_end],
                "flash_range": [hex(0x08000000 + app_offset), hex(0x08000000 + app_end)],
                "vector_table": {"sp": hex(app_sp), "reset": hex(app_reset)} if app_table else None,
                "size_source": size_source,
            },
        },
        "vector_tables_detected": [
            {"file_offset": hex(o), "sp": hex(s), "reset": hex(r)} for o, s, r in tables
        ],
        "build_metadata": build,
        "boot_state": boot_state,
        "header_offset": hex(header_off) if header_off is not None else None,
        "magics": {
            "cali": hex(cali_pos) if cali_pos > 0 else None,
            "snv1": hex(snv1_pos) if snv1_pos > 0 else None,
            "overlay": hex(overlay_pos) if overlay_pos is not None else None,
        },
        "extraction_caveats": "file [458624,458752) is ff-filled (unreadable boundary zone); "
                              "memory above flash+0x61000 may normalize 00/ff (both mean empty)",
        "warnings": warnings,
    }
    for name, (blob, start, end) in artifacts.items():
        meta["artifacts"][name] = {
            "sha256": hashlib.sha256(blob).hexdigest(),
            "size": len(blob),
            "file_range": [start, end],
        }

    with open(os.path.join(outdir, "metadata.json"), "w") as f:
        json.dump(meta, f, indent=2)

    print(f"boot-factory.bin: {len(boot_image)} bytes (flash 0x{0x08000000+boot_offset:08x}-0x{0x08000000+boot_end:08x})")
    print(f"application.bin: {len(app_image)} bytes (flash 0x{0x08000000+app_offset:08x}-0x{0x08000000+app_end:08x}, size source: {size_source})")
    for name, (blob, _, _) in artifacts.items():
        print(f"{name}: {len(blob)} bytes")
    if build:
        print(f"build: {build.get('BRANCH','?')} commit {build.get('COMMIT','?')[:12]} time {build.get('TIME','?')}")
    if boot_state:
        print(f"boot state: {boot_state}")
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)


def main():
    args = sys.argv[1:]
    outdir = "firmware"
    if "--outdir" in args:
        i = args.index("--outdir")
        if i + 1 >= len(args):
            sys.stderr.write("error: --outdir needs an argument\n")
            sys.exit(1)
        outdir = args[i + 1]
        del args[i:i + 2]
    if len(args) != 1:
        sys.stderr.write("usage: carve-flash.py <dump.bin> [--outdir DIR]\n")
        sys.exit(1)
    carve(args[0], outdir)


if __name__ == "__main__":
    main()
