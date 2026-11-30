#!/usr/bin/env python3
"""match_aggregate.py — match a contiguous firmware zone against whole
archive objects.

Ghidra splits large C functions (e.g. newlib-nano's _printf_common)
into many small functions at jump-table/switch boundaries. This script
aggregates every ghidra function whose entry lies in [LO,HI) into one
virtual function and scores it against each candidate .o object —
one .o is one .c file, so its whole symbol set is the right granularity.

Usage: python3 match_aggregate.py image LO HI [--top N] [--libs nano|all]
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import match_compile as mc


def zone_aggregate(image: str, lo: int, hi: int):
    """Disassemble+aggregate all ghidra functions with entry in [lo,hi)."""
    db = sqlite3.connect(mc.DB)
    rows = db.execute(
        "SELECT entry_address, body_min_address, body_max_address "
        "FROM ghidra_functions WHERE image_id=? AND entry_address>=? "
        "AND entry_address<? ORDER BY entry_address",
        (image, lo, hi)).fetchall()
    addr2name = {}
    for img, entry, name in db.execute(
            "SELECT image_id, entry_address, name FROM ghidra_functions"):
        addr2name[(img, entry)] = name
    db.close()

    data = mc.fw_bins()[image]
    base = mc.IMAGE_BASE[image]
    mnems, consts, calls = [], set(), set()
    for entry, bmin, bmax in rows:
        for mnem, ops in mc.disasm_range(data, base, bmin, bmax):
            mnems.append(mnem)
            for hx in mc.IMM_RE.findall(ops):
                v = int(hx, 0)
                if v >= 0x100:
                    consts.add(v)
            if mnem.startswith("bl"):
                m = re.search(r"0x([0-9a-f]+)", ops)
                if m:
                    tgt = int(m.group(1), 16) & ~1
                    cn = addr2name.get((image, tgt))
                    if cn:
                        calls.add(cn)
    return {"image": image, "entry": lo, "name": f"zone_{lo:#x}",
            "mnems": mnems, "consts": consts, "calls": calls,
            "size": len(mnems), "mc": Counter(mnems), "nfuncs": len(rows)}


def obj_aggregate(obj: Path):
    """Aggregate every function inside one archive .o (one .c file)."""
    funcs = mc.parse_obj(obj)
    mnems, consts, calls = [], set(), set()
    mc_counter = Counter()
    for f in funcs.values():
        mnems += f["insns"]
        consts |= f["consts"]
        calls |= f["calls"]
        mc_counter.update(f["insns"])
    return {"insns": mnems, "consts": consts, "calls": calls,
            "mc": mc_counter, "nsyms": len(funcs)}


def score_zone(zone, ref):
    """Adapted mc.score_pair for aggregate shapes."""
    la, lb = len(zone["mnems"]), len(ref["insns"])
    if not la or not lb:
        return 0.0
    r = la / lb
    if r < 0.4 or r > 2.5:
        return 0.0
    ov = mc.cheap_overlap(zone["mc"], ref["mc"], la, lb)
    if ov < 0.45:
        return 0.0
    seq = mc.SequenceMatcher(None, zone["mnems"], ref["insns"]).ratio()
    shared_c = len(zone["consts"] & ref["consts"])
    shared_calls = len(zone["calls"] & ref["calls"])
    return (0.55 * seq + 0.25 * ov + min(shared_c, 8) * 0.02
            + min(shared_calls, 6) * 0.03)


def candidate_objs(libs: str):
    pats = ("printf", "scanf", "svf", "vf_", "sf_", "sb", "dtoa",
            "gdtoa", "stdio", "fwalk", "fileno", "fflush", "tmpfile",
            "isblank", "charsets", "reent", "impure", "sysreent")
    objs = []
    for libdir in sorted((mc.BUILD / "archive").iterdir()):
        if libs == "nano" and "nano" not in libdir.name:
            continue
        if not libdir.is_dir():
            continue
        for o in sorted(libdir.glob("*.o")):
            if any(p in o.name for p in pats):
                objs.append(o)
    return objs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("lo", type=lambda s: int(s, 16))
    ap.add_argument("hi", type=lambda s: int(s, 16))
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--libs", default="nano", choices=["nano", "all"])
    args = ap.parse_args()

    zone = zone_aggregate(args.image, args.lo, args.hi)
    print(f"zone {args.image} {args.lo:#x}-{args.hi:#x}: "
          f"{zone['nfuncs']} funcs, {zone['size']} insns, "
          f"{len(zone['consts'])} consts, {len(zone['calls'])} callees",
          file=sys.stderr)

    results = []
    for obj in candidate_objs(args.libs):
        ref = obj_aggregate(obj)
        s = score_zone(zone, ref)
        if s > 0:
            results.append((s, f"{obj.parent.name}/{obj.stem}",
                            ref["nsyms"], len(ref["insns"])))
    results.sort(reverse=True)
    for s, tag, nsyms, nins in results[:args.top]:
        print(f"{s:.3f}  {tag:50s} syms={nsyms:2d} insns={nins}")


if __name__ == "__main__":
    main()
