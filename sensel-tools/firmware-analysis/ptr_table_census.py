#!/usr/bin/env python3
"""ptr_table_census.py — enumerate function-pointer tables in flash.

Scans each image for aligned u32 values that are odd (thumb) pointers
into the image's own code range, clusters them into tables, and resolves
each entry to its containing ghidra function. Literal-pool singles are
filtered by requiring >=3 entries within a small window.

Output: generated/ptr-tables-{app,boot}.txt
"""
from __future__ import annotations

import bisect
import sqlite3
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import match_compile as mc

OUT = (Path(__file__).resolve().parents[2]
       / "firmware" / "analysis" / "generated")
MIN_TABLE = 3
MAX_GAP = 16  # bytes between consecutive pointer slots still same table


def census(image: str):
    data = mc.fw_bins()[image]
    base = mc.IMAGE_BASE[image]
    size = len(data)
    hi = base + size

    db = sqlite3.connect(mc.DB)
    entries = sorted(r[0] for r in db.execute(
        "SELECT entry_address FROM ghidra_functions WHERE image_id=?",
        (image,)))
    names = {r[0]: r[1] for r in db.execute(
        "SELECT entry_address, name FROM ghidra_functions WHERE image_id=?",
        (image,))}
    db.close()

    def owner(a: int):
        i = bisect.bisect_right(entries, a) - 1
        return entries[i] if i >= 0 else None

    # collect pointer hits: file offset -> target
    hits = []
    for off in range(0, size - 4, 4):
        v = struct.unpack_from("<I", data, off)[0]
        if v & 1 and base <= (v & ~1) < hi:
            hits.append((base + off, v & ~1))

    # cluster: consecutive hits with slot gap <= MAX_GAP
    tables = []
    cur = []
    for addr, tgt in hits:
        if cur and addr - cur[-1][0] > MAX_GAP:
            if len(cur) >= MIN_TABLE:
                tables.append(cur)
            cur = []
        cur.append((addr, tgt))
    if len(cur) >= MIN_TABLE:
        tables.append(cur)

    lines = []
    for t in tables:
        taddr = t[0][0]
        slots = []
        named = 0
        for addr, tgt in t:
            o = owner(tgt)
            nm = names.get(o, "?") if o else "?"
            auto = nm.startswith(("fn_", "FUN_"))
            if not auto:
                named += 1
            slots.append((addr, tgt, nm, auto))
        lines.append((taddr, len(t), named,
                      t[-1][0] + 4 - taddr, slots))

    return lines


def main():
    for image, tag in (("application", "app"), ("boot_factory", "boot")):
        tables = census(image)
        tables.sort(key=lambda x: -x[2])
        out = OUT / f"ptr-tables-{tag}.txt"
        with out.open("w") as fo:
            fo.write(f"# function-pointer tables — {image}\n")
            fo.write("# base  size  named%  entries (resolved to ghidra fns)\n")
            for taddr, n, named, span, slots in tables:
                fo.write(f"\n# table @ {taddr:#x}  slots={n} "
                         f"named={named}/{n} span={span}\n")
                for addr, tgt, nm, auto in slots:
                    mark = " " if auto else "*"
                    fo.write(f"  {mark} {addr:#x} -> {tgt:#x} {nm}\n")
        tot = sum(t[1] for t in tables)
        print(f"{image}: {len(tables)} tables, {tot} pointer slots "
              f"-> {out}")


if __name__ == "__main__":
    main()
