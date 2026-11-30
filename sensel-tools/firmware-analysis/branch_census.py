#!/usr/bin/env python3
"""Census of TBB/TBH computed branches and function-pointer tables.

Scans objdump output for `tbb`/`tbh [pc, rX]`, decodes the jump table that
follows each instruction, and reports which Ghidra functions own the case
targets. Also lists `ldr pc`/`add pc` computed branches (none expected on
Thumb-2). Output: generated/branch-census-{app,boot}.txt
"""
import bisect
import re
import sqlite3
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import match_compile as mc

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "firmware/analysis/generated/ghidra-analysis.sqlite"
OUT = ROOT / "firmware/analysis/generated"

IMAGES = [
    ("application", 0x0802B000, "application", "/tmp/app-disasm.txt"),
    ("boot_factory", 0x08000000, "boot_factory", "/tmp/boot-disasm.txt"),
]


INSN_RE = re.compile(r"^\s*([0-9a-f]+):\t(?:[0-9a-f]{2,8}\s)+\t(\S+)\s*(.*)$")


def load_disasm(path):
    insns = []
    for line in open(path):
        m = INSN_RE.match(line)
        if m:
            insns.append((int(m.group(1), 16), m.group(2), m.group(3)))
    return insns


def decode_table(data, base, pc, kind, limit=32):
    off = pc + 4 - base
    tgts = []
    if kind == "tbb":
        for j in range(limit):
            b = data[off + j]
            if b == 0 and j > 0:
                break
            tgts.append(pc + 4 + b * 2)
    else:
        for j in range(limit):
            h = struct.unpack("<H", data[off + 2 * j : off + 2 * j + 2])[0]
            if h == 0 and j > 0:
                break
            tgts.append(pc + 4 + h * 2)
    return tgts


def main():
    db = sqlite3.connect(DB)
    bins = mc.fw_bins()
    for img, base, binname, dispath in IMAGES:
        fmap = {}
        for entry, name in db.execute(
            "select entry_address,name from ghidra_functions where image_id=?", (img,)
        ):
            fmap[int(entry, 16) if isinstance(entry, str) else entry] = name
        ks = sorted(fmap)
        data = bins[binname]
        insns = load_disasm(dispath)
        out = [f"# branch census {img}  ({len(insns)} insns)"]
        n_tbb = n_tbh = n_ldr = 0
        for pc, mnem, ops in insns:
            if mnem in ("tbb", "tbh") and "[pc," in ops:
                kind = mnem
                if kind == "tbb":
                    n_tbb += 1
                else:
                    n_tbh += 1
                i = bisect.bisect_right(ks, pc) - 1
                fn = fmap[ks[i]] if i >= 0 else "?"
                tgts = decode_table(data, base, pc, kind)
                owners = sorted({fmap.get(t, hex(t)) for t in tgts})
                in_fn = sum(1 for t in tgts if ks[i] <= t < (ks[i + 1] if i + 1 < len(ks) else 1 << 32))
                out.append(
                    f"{pc:#x} {kind} fn={fn} cases={len(tgts)} "
                    f"in_fn={in_fn} owners={owners}"
                )
            elif (mnem.startswith("ldr") and ops.startswith("pc,")) or (
                mnem == "add" and ops.startswith("pc,")
            ):
                n_ldr += 1
                out.append(f"{pc:#x} {mnem} {ops.strip()}")
        out.insert(1, f"# tbb={n_tbb} tbh={n_tbh} computed_pc={n_ldr}")
        dest = OUT / f"branch-census-{img.split('_')[0]}.txt"
        dest.write_text("\n".join(out) + "\n")
        print(f"{img}: tbb={n_tbb} tbh={n_tbh} computed_pc={n_ldr} -> {dest}")


if __name__ == "__main__":
    main()
