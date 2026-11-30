#!/usr/bin/env python3
"""match_compile.py — instruction-level matching of compiled reference
sources against firmware functions.

Pipeline:
  1. compile vendor sources with era-correct GCC (8.3.1, cortex-m4,
     -mfloat-abi=softfp, -mfpu=fpv4-sp-d16, -O2) into .o files
  2. objdump -dr each .o -> per-function normalized instruction streams
     (mnemonics + operand shapes + immediates + resolved bl callees)
  3. disassemble firmware function bodies straight from the .bin images
     (bounds from ghidra-analysis.sqlite)
  4. score pairs: mnemonic-stream similarity + shared constants +
     shared callees -> ranked review queue

This is a REVIEW QUEUE generator, not ground truth — QC every proposal.

Usage:
    python3 match_compile.py [--spl-only] [--top N]
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
FW = REPO / "firmware"
SPL = FW / "vendor/stm32f30x-spl"
GCC = "/tmp/arm-gcc/xpack-arm-none-eabi-gcc-8.3.1-1.4/bin/arm-none-eabi-gcc"
OBJDUMP = "/tmp/arm-gcc/xpack-arm-none-eabi-gcc-8.3.1-1.4/bin/arm-none-eabi-objdump"
DB = FW / "analysis/generated/ghidra-analysis.sqlite"
BUILD = Path("/tmp/spl-match-build")
OUT = FW / "analysis/generated/lib-match-compile.txt"

IMAGE_BASE = {"application": 0x0802B000, "boot_factory": 0x08000000}
IMAGE_BIN = {
    "application": FW / "application.bin",
    "boot_factory": FW / "boot-factory.bin",
}

CFLAGS = [
    "-c", "-mcpu=cortex-m4", "-mthumb", "-mfloat-abi=softfp",
    "-mfpu=fpv4-sp-d16", "-O2", "-ffreestanding", "-DSTM32F303xE",
    "-w",  # SPL has assert_param quirks; warnings don't matter
    "-I", str(SPL / "CMSIS/Device"),
    "-I", str(SPL / "CMSIS/Core"),
    "-I", str(SPL / "STM32F30x_StdPeriph_Driver/inc"),
]
SPL_SRC = SPL / "STM32F30x_StdPeriph_Driver/src"

# Prebuilt era-correct libraries shipped inside the xpack GCC 8.3.1
# toolchain — compiled with the exact compiler + softfp/nano config a
# 2019 firmware build would use, so they bypass all flag guessing.
TOOLCHAIN_LIB = Path(
    "/tmp/arm-gcc/xpack-arm-none-eabi-gcc-8.3.1-1.4/arm-none-eabi/lib"
    "/thumb/v7e-m+fp/softfp")
ARCHIVES = [
    "libc_nano.a", "libc.a", "libm.a", "libg_nano.a", "libg.a",
]
ARM_AR = str(Path(OBJDUMP).with_name("arm-none-eabi-ar"))

INSN_RE = re.compile(r"^\s*([0-9a-f]+):\s+(?:[0-9a-f]{4}\s+)+\s*(\S+)\s*(.*)$")
RELOC_RE = re.compile(r"^\s*([0-9a-f]+):\s+R_ARM_\w+\s+(\S+)")
IMM_RE = re.compile(r"#(0x[0-9a-fA-F]+|\d+)")


def build_objects():
    BUILD.mkdir(exist_ok=True)
    jobs = []  # (src, cflags, tag)
    for src in sorted(SPL_SRC.glob("stm32f30x_*.c")):
        jobs.append((src, CFLAGS, "spl-" + src.stem))
    # newlib/libm/libgcc are matched via the toolchain's prebuilt
    # archives (extract_archives) — exact nano/softfp config, real
    # symbol names; compiling the sources with guessed flags is
    # redundant and was pure noise.
    objs = []
    for src, cflags, tag in jobs:
        obj = BUILD / (tag + ".o")
        if not obj.exists():
            r = subprocess.run(
                [GCC, *cflags, str(src), "-o", str(obj)],
                capture_output=True, text=True)
            if r.returncode != 0:
                print(f"  compile FAIL {src.name}: {r.stderr[:160]}",
                      file=sys.stderr)
                continue
        objs.append(obj)
    objs.extend(extract_archives())
    return objs


def extract_archives():
    """Extract .a members into BUILD/archive/<lib>/ and return .o paths.

    Members keep their real symbol names — no source/flag guessing.
    """
    objs = []
    for lib in ARCHIVES:
        arc = TOOLCHAIN_LIB / lib
        if not arc.exists():
            print(f"  archive missing: {lib}", file=sys.stderr)
            continue
        dest = BUILD / "archive" / lib[:-2]
        dest.mkdir(parents=True, exist_ok=True)
        if not any(dest.glob("*.o")):
            r = subprocess.run([ARM_AR, "x", str(arc)],
                               cwd=dest, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"  ar FAIL {lib}: {r.stderr[:160]}", file=sys.stderr)
                continue
        for o in sorted(dest.glob("*.o")):
            objs.append(o)
    return objs


def norm_ops(ops: str) -> str:
    """Normalize operand text: keep register names and immediates,
    strip branch/call target addresses (resolved separately)."""
    ops = ops.split(";")[0].strip()
    # branch/call targets: keep symbol name if present else 'B'
    if ops and not ops.startswith("{"):
        m = re.match(r"^[\w.]+$", ops)
        if m and re.match(r"^(0x)?[0-9a-f]+$", ops):
            ops = "B"
    return ops


def parse_obj(obj: Path):
    """Return {func_name: {"insns": [mnemonic...], "ops": [...],
    "consts": set, "calls": set}}"""
    out = subprocess.run(
        [OBJDUMP, "-dr", str(obj)], capture_output=True, text=True
    ).stdout
    funcs = {}
    cur = None
    # reloc map: insn addr -> symbol
    relocs = {}
    for line in out.splitlines():
        rm = RELOC_RE.match(line)
        if rm:
            relocs[int(rm.group(1), 16)] = rm.group(2)
    for line in out.splitlines():
        fm = re.match(r"^[0-9a-f]+ <([^>]+)>:", line)
        if fm:
            cur = fm.group(1)
            funcs[cur] = {"insns": [], "ops": [], "consts": set(),
                          "calls": set()}
            continue
        im = INSN_RE.match(line)
        if im and cur:
            addr = int(im.group(1), 16)
            mnem, ops = im.group(2), im.group(3)
            f = funcs[cur]
            f["insns"].append(mnem)
            f["ops"].append(norm_ops(ops))
            for hx in IMM_RE.findall(ops):
                v = int(hx, 0)
                if v >= 0x10:
                    f["consts"].add(v)
            if mnem.startswith("bl"):
                sym = relocs.get(addr)
                if sym:
                    f["calls"].add(sym.lstrip("_"))
            # literal pool .word values surface as data, not insns —
            # objdump -d prints them as .word; capture as consts
            if ".word" in ops or mnem == ".word":
                for hx in IMM_RE.findall(line):
                    f["consts"].add(int(hx, 0))
        for f in funcs.values():
            f["mc"] = Counter(f["insns"])
    return funcs


def fw_functions():
    """Yield (image, entry, name, body_min, body_max) from ghidra db."""
    db = sqlite3.connect(DB)
    for image, entry, name, bmin, bmax in db.execute(
        "SELECT image_id, entry_address, name, body_min_address, "
        "body_max_address FROM ghidra_functions"
    ):
        yield image, entry, name, bmin, bmax
    db.close()


def fw_bins():
    cache = {}
    for image, path in IMAGE_BIN.items():
        cache[image] = path.read_bytes()
    return cache


def disasm_range(data: bytes, base: int, addr: int, end: int):
    """Disassemble [addr,end) of an image; return insn list."""
    off = addr - base
    length = end - addr + 2  # +2: body_max is last byte addr
    chunk = data[off:off + length]
    if len(chunk) < 4:
        return []
    tmp = Path("/tmp/fw-fn.bin")
    tmp.write_bytes(chunk)
    out = subprocess.run(
        [OBJDUMP, "-D", "-b", "binary", "-m", "arm",
         "-M", "force-thumb", f"--adjust-vma={addr:#x}", str(tmp)],
        capture_output=True, text=True).stdout
    insns = []
    for line in out.splitlines():
        im = INSN_RE.match(line)
        if im:
            mnem, ops = im.group(2), im.group(3)
            insns.append((mnem, norm_ops(ops)))
    return insns


def load_fw_all():
    """Disassemble every firmware function once; cache insn streams."""
    bins = fw_bins()
    # name lookup for bl targets: entry addr -> name
    db = sqlite3.connect(DB)
    addr2name = {}
    for image, entry, name in db.execute(
        "SELECT image_id, entry_address, name FROM ghidra_functions"
    ):
        addr2name[(image, entry)] = name
    db.close()

    result = []
    for image, entry, name, bmin, bmax in fw_functions():
        data = bins[image]
        base = IMAGE_BASE[image]
        insns = disasm_range(data, base, bmin, bmax)
        mnems = [m for m, _ in insns]
        consts = set()
        calls = set()
        for mnem, ops in insns:
            for hx in IMM_RE.findall(ops):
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
        result.append({
            "image": image, "entry": entry, "name": name,
            "mnems": mnems, "consts": consts, "calls": calls,
            "size": len(mnems), "mc": Counter(mnems),
        })
    return result


def cheap_overlap(a: Counter, b: Counter, la: int, lb: int) -> float:
    """Multiset overlap of mnemonic streams, 0..1."""
    if not la or not lb:
        return 0.0
    inter = sum((a & b).values())
    return inter / max(la, lb)


def score_pair(fw, ref):
    """Return similarity score 0..1."""
    la, lb = len(fw["mnems"]), len(ref["insns"])
    if not la or not lb:
        return 0.0
    # size sanity
    r = la / lb
    if r < 0.4 or r > 2.5:
        return 0.0
    ov = cheap_overlap(fw["mc"], ref["mc"], la, lb)
    if ov < 0.45:
        return 0.0
    seq = SequenceMatcher(None, fw["mnems"], ref["insns"]).ratio()
    shared_c = len(fw["consts"] & ref["consts"])
    shared_calls = len(fw["calls"] & ref["calls"])
    score = 0.55 * seq + 0.25 * ov + min(shared_c, 8) * 0.02 \
        + min(shared_calls, 6) * 0.03
    return score


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--min", type=float, default=0.55)
    args = ap.parse_args()

    print("compiling SPL sources...", file=sys.stderr)
    objs = build_objects()
    print(f"{len(objs)} objects", file=sys.stderr)

    refs = []  # (srcfile, funcname, data)
    for obj in objs:
        tag = (f"{obj.parent.name}/{obj.stem}"
               if "archive" in obj.parts else obj.stem)
        for fname, data in parse_obj(obj).items():
            if len(data["insns"]) >= 4:
                refs.append((tag, fname, data))
    print(f"{len(refs)} reference functions", file=sys.stderr)

    print("disassembling firmware...", file=sys.stderr)
    fws = load_fw_all()
    unnamed = [f for f in fws
               if f["name"].startswith(("fn_", "FUN_", "caseD_"))]
    print(f"{len(fws)} firmware functions, {len(unnamed)} unnamed",
          file=sys.stderr)

    rows = []
    for fw in unnamed:
        best = []
        for stem, fname, ref in refs:
            s = score_pair(fw, ref)
            if s >= args.min:
                best.append((s, f"{stem}:{fname}", ref))
        best.sort(key=lambda x: -x[0])
        if best:
            rows.append((fw, best[: args.top]))

    rows.sort(key=lambda r: -r[1][0][0])
    with open(OUT, "w") as f:
        f.write("# compile-match proposals — REVIEW QUEUE, QC before naming\n")
        f.write("# score = mnemonic-stream sim + const/call evidence\n")
        for fw, cands in rows:
            f.write(f"\n0x{fw['entry']:08x} {fw['name']} [{fw['image']}]"
                    f" size={fw['size']}\n")
            for s, label, ref in cands:
                f.write(f"  {s:.3f} {label} (insns={len(ref['insns'])})\n")
    print(f"{len(rows)} proposals -> {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
