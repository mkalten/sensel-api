#!/usr/bin/env python3
"""Phase-2.3 data-island census: TBB/TBH jump tables, pointer-table
candidates, and string inventory hiding inside unresolved regions.

Three scans over the analysis DB + image binaries:

  1. Jump tables — linear-sweep every classified function for tbb/tbh,
     recover the index bound (fwflow.find_index_bound) and table
     (fwflow.recover_jump_table), then check whether the table bytes or
     case targets land in unresolved-classed coverage.

  2. Pointer-table candidates — unresolved fragments whose aligned u32
     words are mostly image code pointers or RAM pointers (>=60%, >=4).

  3. String inventory — printable ASCII runs >=6 inside unresolved
     ranges (potential strings the classifier missed).

Output: data-islands.json + data-islands.md.
"""
import json
import sqlite3
import struct
import sys
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB, CS_MODE_MCLASS
from capstone.arm import ARM_OP_IMM, ARM_OP_MEM, ARM_OP_REG, ARM_REG_PC

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fwflow  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DB = REPO / "firmware" / "analysis" / "generated" / "analysis-db.sqlite"
CENSUS = REPO / "firmware" / "analysis" / "generated" / "frag-census.json"
OUT_DIR = REPO / "firmware" / "analysis" / "generated"

MIN_STRING = 6
PTR_MIN_WORDS = 4
PTR_RATIO = 0.6
RAM_LO, RAM_HI = 0x20000000, 0x20020000


def coverage_class(cur, image_id, offset):
    row = cur.execute(
        "select class from byte_coverage where image_id=? "
        "and start_offset<=? and end_offset>? limit 1",
        (image_id, offset, offset)).fetchone()
    return row[0] if row else None


def class_ranges(cur, image_id, cls):
    return cur.execute(
        "select start_offset, end_offset from byte_coverage "
        "where image_id=? and class=?", (image_id, cls)).fetchall()


def overlap_bytes(ranges, lo, hi):
    """Bytes of [lo,hi) covered by any range in `ranges` (offset space)."""
    total = 0
    for s, e in ranges:
        a, b = max(s, lo), min(e, hi)
        if b > a:
            total += b - a
    return total


def to_fwflow_insn(insn):
    ops = []
    for op in insn.operands:
        if op.type == ARM_OP_REG:
            ops.append((1, insn.reg_name(op.reg), None, None, None))
        elif op.type == ARM_OP_IMM:
            ops.append((2, op.imm, None, None, None))
        elif op.type == ARM_OP_MEM:
            ops.append((3, None,
                        insn.reg_name(op.mem.base),
                        insn.reg_name(op.mem.index) if op.mem.index else None,
                        op.mem.disp))
    return {"mnemonic": insn.mnemonic.lower(), "text": insn.op_str,
            "offset": insn.address, "operands": ops}


def scan_jump_tables(cur, img, cs):
    """Return (sites, recovered) for one image."""
    funs = cur.execute(
        "select entry_offset, end_offset from functions where image_id=?",
        (img.id,)).fetchall()
    sites = []
    recovered = []
    seen_branches = set()
    for entry, end in funs:
        if not end or end <= entry:
            continue
        chunk = img.data[entry:min(end, img.size)]
        insns = []
        for insn in cs.disasm(chunk, img.base + entry):
            rec = to_fwflow_insn(insn)
            rec["size"] = insn.size
            insns.append(rec)
            if insn.address - img.base in seen_branches:
                continue
            if insn.mnemonic.lower() in ("tbb", "tbh"):
                seen_branches.add(insn.address - img.base)
                sites.append(rec)
                mem_ops = [o for o in rec["operands"] if o[0] == 3]
                if not mem_ops or not mem_ops[0][3]:
                    continue
                index_reg = mem_ops[0][3]
                preceding = insns[-12:-1]
                bound = fwflow.find_index_bound(preceding, index_reg)
                if bound is None:
                    continue
                count, bound_conf = bound
                if count <= 0 or count > 512:
                    continue
                result = fwflow.recover_jump_table(
                    img.data, img.base, img.size,
                    insn.address, insn.size,
                    insn.mnemonic.lower() == "tbh", count)
                if result["valid_count"] == 0:
                    continue
                recovered.append({
                    "branch_va": hex(insn.address),
                    "branch_off": insn.address - img.base,
                    "index_reg": index_reg,
                    "entry_count": count,
                    "table_off": result["table_offset"],
                    "table_end": result["table_offset"] + result["table_size"],
                    "table_size": result["table_size"],
                    "valid_count": result["valid_count"],
                    "confidence": result["confidence"],
                    "bound_confidence": bound_conf,
                    "targets": [hex(t) for t in result["targets"]],
                })
    return sites, recovered


def ptr_scan(img, frags):
    out = []
    lo_code, hi_code = img.base, img.base + img.size
    for s, e in frags:
        data = img.data[s:e]
        nwords = len(data) // 4
        if nwords < PTR_MIN_WORDS:
            continue
        code_ptrs = ram_ptrs = 0
        for i in range(nwords):
            w = struct.unpack_from("<I", data, i * 4)[0]
            # Thumb function pointers are odd (bit0 set); data pointers even.
            if w & 1 and lo_code <= (w & ~1) < hi_code:
                code_ptrs += 1
            elif RAM_LO <= w < RAM_HI:
                ram_ptrs += 1
        total = code_ptrs + ram_ptrs
        if total >= PTR_MIN_WORDS and total / nwords >= PTR_RATIO:
            out.append({"start": s, "end": e, "size": e - s,
                        "va": hex(img.base + s),
                        "words": nwords, "code_ptrs": code_ptrs,
                        "ram_ptrs": ram_ptrs})
    return out


def string_scan(img, unresolved_ranges):
    found = []
    for s, e in unresolved_ranges:
        data = img.data[s:e]
        i = 0
        while i < len(data):
            if 32 <= data[i] < 127:
                j = i
                while j < len(data) and 32 <= data[j] < 127:
                    j += 1
                if j - i >= MIN_STRING:
                    found.append({"off": s + i, "va": hex(img.base + s + i),
                                  "len": j - i,
                                  "text": data[i:j].decode("ascii")})
                i = j
            else:
                i += 1
    return found


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    cur = con.cursor()
    cs = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    cs.detail = True

    census = json.loads(CENSUS.read_text())
    report = {}
    for image_id in ("boot_factory", "application"):
        row = cur.execute("select * from images where id=?",
                          (image_id,)).fetchone()
        img = type("Img", (), {})()
        img.id = row[0]
        p = Path(row[1])
        img.data = (REPO / p).read_bytes() if not p.is_absolute() else p.read_bytes()
        img.base = row[4]
        img.size = len(img.data)

        unres = class_ranges(cur, image_id, "unresolved")
        sites, recovered = scan_jump_tables(cur, img, cs)

        # annotate recovered tables with coverage overlap
        for t in recovered:
            t["unres_table_bytes"] = overlap_bytes(
                unres, t["table_off"], t["table_end"])
            t["unres_target_count"] = sum(
                1 for tv in t["targets"]
                if coverage_class(cur, image_id, int(tv, 16) - img.base)
                == "unresolved")

        frags = [(f["start"], f["end"]) for f in census[image_id]["fragments"]]
        ptrs = ptr_scan(img, frags)
        strings = string_scan(img, unres)

        report[image_id] = {
            "base": img.base,
            "tbb_tbh_sites": len(sites),
            "jump_tables": recovered,
            "tables_touching_unresolved": sum(
                1 for t in recovered if t["unres_table_bytes"] > 0),
            "ptr_candidates": ptrs,
            "unresolved_strings": strings[:300],
            "unresolved_string_count": len(strings),
        }

    (OUT_DIR / "data-islands.json").write_text(json.dumps(report, indent=2))

    lines = ["# Data-island census (phase 2.3)\n"]
    for image_id, r in report.items():
        lines.append(f"## {image_id}\n")
        lines.append(f"- tbb/tbh sites: {r['tbb_tbh_sites']}, "
                     f"recovered tables: {len(r['jump_tables'])}, "
                     f"touching unresolved: {r['tables_touching_unresolved']}")
        lines.append(f"- pointer-table candidates: {len(r['ptr_candidates'])}")
        lines.append(f"- unresolved string runs >= {MIN_STRING}: "
                     f"{r['unresolved_string_count']}\n")
        if r["jump_tables"]:
            lines.append("### jump tables\n")
            lines.append("| branch | entries | table VA range | unres B | unres targets | conf |")
            lines.append("|---|---|---|---|---|---|")
            for t in r["jump_tables"]:
                tva = hex(r["base"] + t["table_off"])
                lines.append(f"| {t['branch_va']} | {t['entry_count']} "
                             f"| {tva} (+{t['table_size']} B) "
                             f"| {t['unres_table_bytes']} "
                             f"| {t['unres_target_count']} "
                             f"| {t['confidence']}/{t['bound_confidence']} |")
            lines.append("")
        if r["ptr_candidates"]:
            lines.append("### pointer-table candidates\n")
            lines.append("| va | size | words | code ptrs | ram ptrs |")
            lines.append("|---|---|---|---|---|")
            for p in r["ptr_candidates"]:
                lines.append(f"| {p['va']} | {p['size']} | {p['words']} "
                             f"| {p['code_ptrs']} | {p['ram_ptrs']} |")
            lines.append("")
        if r["unresolved_strings"]:
            lines.append("### strings inside unresolved ranges\n")
            for s in r["unresolved_strings"][:60]:
                lines.append(f"- `{s['va']}` ({s['len']} B): {s['text']!r}")
            if r["unresolved_string_count"] > 60:
                lines.append(f"- … {r['unresolved_string_count'] - 60} more")
            lines.append("")
    (OUT_DIR / "data-islands.md").write_text("\n".join(lines))

    for image_id, r in report.items():
        print(f"{image_id}: tbb/tbh={r['tbb_tbh_sites']} "
              f"tables={len(r['jump_tables'])} "
              f"ptr_cands={len(r['ptr_candidates'])} "
              f"unres_strings={r['unresolved_string_count']}")


if __name__ == "__main__":
    main()
