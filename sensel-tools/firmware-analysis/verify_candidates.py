#!/usr/bin/env python3
"""verify_candidates.py — score selected firmware functions against a
subset of archive reference objects (libm + heap/stdio/dtoa members).

Usage: python3 verify_candidates.py image addr [addr...]
"""
from __future__ import annotations

import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import match_compile as mc

BUILD = mc.BUILD / "archive"


def selected_objs():
    objs = []
    libm = BUILD / "libm"
    objs += sorted(libm.glob("*.o"))
    pats = ("malloc", "free", "calloc", "realloc", "sbrk", "dtoa",
            "strtod", "vfprintf", "svf", "vf_", "printf", "scanf",
            "mprec", "gdtoa", "b2d", "s2b", "ldtoa", "dtoastub")
    for lib in ("libc_nano", "libg_nano", "libc", "libg"):
        d = BUILD / lib
        if not d.is_dir():
            continue
        for o in sorted(d.glob("*.o")):
            if any(p in o.name for p in pats):
                objs.append(o)
    return objs


def main():
    image = sys.argv[1]
    addrs = [int(a, 16) for a in sys.argv[2:]]

    refs = []
    for obj in selected_objs():
        tag = f"{obj.parent.name}/{obj.stem}"
        for fname, data in mc.parse_obj(obj).items():
            if len(data["insns"]) >= 4:
                refs.append((tag, fname, data))
    print(f"{len(refs)} refs", file=sys.stderr)

    db = sqlite3.connect(mc.DB)
    addr2name = {}
    for img, entry, name in db.execute(
            "SELECT image_id, entry_address, name FROM ghidra_functions"):
        addr2name[(img, entry)] = name
    db.close()

    data = mc.fw_bins()[image]
    base = mc.IMAGE_BASE[image]
    for a in addrs:
        row = db_row = None
        # fetch body bounds
        db = sqlite3.connect(mc.DB)
        row = db.execute(
            "SELECT name, body_min_address, body_max_address "
            "FROM ghidra_functions WHERE image_id=? AND entry_address=?",
            (image, a)).fetchone()
        db.close()
        if not row:
            print(f"0x{a:08x} not a function")
            continue
        name, bmin, bmax = row
        insns = mc.disasm_range(data, base, bmin, bmax)
        mnems = [m for m, _ in insns]
        consts, calls = set(), set()
        for mnem, ops in insns:
            for hx in mc.IMM_RE.findall(ops):
                v = int(hx, 0)
                if v >= 0x100:
                    consts.add(v)
            if mnem.startswith("bl"):
                import re as _re
                m = _re.search(r"0x([0-9a-f]+)", ops)
                if m:
                    tgt = int(m.group(1), 16) & ~1
                    cn = addr2name.get((image, tgt))
                    if cn:
                        calls.add(cn)
        fw = {"mnems": mnems, "consts": consts, "calls": calls,
              "mc": Counter(mnems), "size": len(mnems)}
        scored = []
        for tag, fname, ref in refs:
            s = mc.score_pair(fw, ref)
            if s > 0:
                scored.append((s, f"{tag}:{fname}", len(ref["insns"])))
        scored.sort(reverse=True)
        print(f"0x{a:08x} {name} size={len(mnems)}")
        for s, lbl, n in scored[:4]:
            print(f"    {s:.3f} {lbl} ({n})")


if __name__ == "__main__":
    main()
