#!/usr/bin/env python3
"""Phase-0 census: feature vectors for unresolved byte_coverage ranges.

For every contiguous run of class='unresolved' bytes in the analysis DB,
emit a coarse feature vector via linear-sweep Thumb disassembly:

  - decoded span (how far a naive linear sweep gets before breaking)
  - outbound bl/b targets resolved to known function entries
  - pc-relative literal values classified: peripheral (STM32F3 slot map),
    RAM (0x20000000+), flash pointer (0x08000000+), or string bytes
  - inbound xrefs: which known functions reference into the fragment
  - zone hint: nearest preceding known function entry

Output: frag-census.json + frag-census.md (sorted by size desc).
Purely read-only against the DB and image files.
"""
import json
import sqlite3
import struct
import sys
from bisect import bisect_right
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB, CS_MODE_MCLASS
from capstone.arm import ARM_OP_IMM, ARM_OP_MEM, ARM_REG_PC

sys.path.insert(0, str(Path(__file__).resolve().parent))
from peripheral_report import SLOTS, slot_base  # noqa: E402

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DB = REPO / "firmware" / "analysis" / "generated" / "analysis-db.sqlite"
OUT_DIR = REPO / "firmware" / "analysis" / "generated"

PERIPH_LO, PERIPH_HI = 0x40000000, 0x60000000
RAM_LO, RAM_HI = 0x20000000, 0x20020000
FLASH_LO, FLASH_HI = 0x08000000, 0x08080000
MIN_FRAG = 16          # report runs >= 16 bytes individually
STRING_MAX = 48
CALLERS_MAX = 6


def u32(data, off):
    return struct.unpack_from("<I", data, off)[0] if 0 <= off <= len(data) - 4 else None


def cstring(data, off, limit=STRING_MAX):
    end = data.find(b"\x00", off, off + limit)
    if end < 0:
        return None
    s = data[off:end]
    if len(s) >= 4 and all(32 <= b < 127 for b in s):
        return s.decode("ascii")
    return None


class Image:
    def __init__(self, row):
        self.id = row[0]
        self.path = Path(row[1])
        if not self.path.is_absolute():
            self.path = REPO / self.path
        self.base = row[4]
        self.data = self.path.read_bytes() if self.path.exists() else b""
        self.size = len(self.data)


def load_unresolved(cur, image_id):
    rows = cur.execute(
        "select start_offset, end_offset from byte_coverage "
        "where image_id=? and class='unresolved' order by start_offset",
        (image_id,)).fetchall()
    frags = []
    for s, e in rows:
        if frags and s <= frags[-1][1]:
            frags[-1][1] = max(frags[-1][1], e)
        else:
            frags.append([s, e])
    return frags


def load_functions(cur, image_id):
    rows = cur.execute(
        "select entry_offset, entry_address, name, end_offset from functions "
        "where image_id=? order by entry_offset", (image_id,)).fetchall()
    return rows


def fn_lookup(functions):
    entries = [f[0] for f in functions]

    def resolve(off):
        i = bisect_right(entries, off) - 1
        if i < 0:
            return None
        f = functions[i]
        if f[3] and off < f[3]:
            return f[2]
        return f[2] + "~"  # nearest preceding entry, target past its end
    return resolve


def load_string_ranges(cur, image_id):
    rows = cur.execute(
        "select start_offset, end_offset from byte_coverage "
        "where image_id=? and class='string'", (image_id,)).fetchall()
    return rows


def string_at(str_ranges, off):
    for s, e in str_ranges:
        if s <= off < e:
            return (s, e)
    return None


def frag_features(img, frag, functions, resolve_fn, str_ranges, inbound, cs):
    start, end = frag
    size = end - start
    calls, literals, strings = [], [], []
    decoded_end = start
    insn_count = 0
    for insn in cs.disasm(img.data[start:end], img.base + start):
        insn_count += 1
        decoded_end = insn.address - img.base + insn.size
        m, ops = insn.mnemonic, insn.operands
        if m == "bl" and ops and ops[0].type == ARM_OP_IMM:
            t = ops[0].imm - img.base
            if 0 <= t < img.size:
                name = resolve_fn(t)
                if name:
                    calls.append(name)
        for op in ops:
            if op.type == ARM_OP_MEM and op.mem.base == ARM_REG_PC:
                pc = (insn.address + 4) & ~3
                ea = pc + op.mem.disp - img.base
                val = u32(img.data, ea)
                if val is None:
                    continue
                if PERIPH_LO <= val < PERIPH_HI:
                    base = slot_base(val)
                    if base is None:
                        continue
                    literals.append({
                        "kind": "peripheral", "addr": hex(val),
                        "name": SLOTS.get(base, "?"),
                        "via": hex(img.base + ea)})
                elif RAM_LO <= val < RAM_HI:
                    literals.append({"kind": "ram", "addr": hex(val),
                                     "via": hex(img.base + ea)})
                elif FLASH_LO <= val < FLASH_HI:
                    tgt = val - FLASH_LO
                    if 0 <= tgt < img.size:
                        sr = string_at(str_ranges, tgt)
                        if sr:
                            txt = cstring(img.data, tgt)
                            strings.append({"addr": hex(val),
                                            "text": txt or f"<{sr[0]:x}-{sr[1]:x}>"})
                        else:
                            literals.append({"kind": "flash_ptr",
                                             "addr": hex(val),
                                             "via": hex(img.base + ea)})
    # dedup preserving order
    def dedup(seq):
        seen, out = set(), []
        for x in seq:
            k = json.dumps(x, sort_keys=True) if isinstance(x, dict) else x
            if k not in seen:
                seen.add(k)
                out.append(x)
        return out
    calls, literals, strings = dedup(calls), dedup(literals), dedup(strings)
    # zone hint: nearest preceding function entry
    i = bisect_right([f[0] for f in functions], start) - 1
    zone = functions[i][2] if i >= 0 else None
    return {
        "start": start, "end": end, "size": size,
        "va": hex(img.base + start),
        "decoded_bytes": decoded_end - start,
        "decode_ratio": round((decoded_end - start) / size, 3),
        "insns": insn_count,
        "zone_hint": zone,
        "calls": calls[:12],
        "call_count": len(calls),
        "literals": literals[:16],
        "strings": strings[:8],
        "inbound": inbound.get((start, end), [])[:CALLERS_MAX],
        "inbound_count": len(inbound.get((start, end), [])),
    }


def main():
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    cur = con.cursor()
    cs = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    cs.detail = True

    report = {}
    for image_id in ("boot_factory", "application"):
        img_row = cur.execute("select * from images where id=?", (image_id,)).fetchone()
        img = Image(img_row)
        frags = load_unresolved(cur, image_id)
        functions = load_functions(cur, image_id)
        resolve_fn = fn_lookup(functions)
        str_ranges = load_string_ranges(cur, image_id)

        # inbound xrefs into unresolved ranges
        inbound = {}
        xrows = cur.execute(
            "select from_address, to_offset from xrefs where image_id=?",
            (image_id,)).fetchall()
        for fa, to in xrows:
            if to is None:
                continue
            for s, e in frags:
                if s <= to < e:
                    name = resolve_fn(fa - img.base)
                    inbound.setdefault((s, e), [])
                    if name and name not in inbound[(s, e)]:
                        inbound[(s, e)].append(name)
                    break

        feats = []
        slivers = []
        for s, e in frags:
            if e - s < MIN_FRAG:
                slivers.append((s, e))
                continue
            feats.append(frag_features(img, (s, e), functions, resolve_fn,
                                       str_ranges, inbound, cs))
        feats.sort(key=lambda f: -f["size"])
        report[image_id] = {
            "image": img_row[1], "base": hex(img.base), "size": img.size,
            "frag_count": len(feats),
            "sliver_count": len(slivers),
            "sliver_bytes": sum(e - s for s, e in slivers),
            "fragments": feats,
        }

    out_json = OUT_DIR / "frag-census.json"
    out_json.write_text(json.dumps(report, indent=2))

    lines = ["# Unresolved-fragment census (phase 0)\n"]
    for image_id, rep in report.items():
        lines.append(f"## {image_id}\n")
        lines.append(f"- fragments >= {MIN_FRAG} B: {rep['frag_count']} "
                     f"({sum(f['size'] for f in rep['fragments'])} B)")
        lines.append(f"- slivers < {MIN_FRAG} B: {rep['sliver_count']} "
                     f"({rep['sliver_bytes']} B)\n")

        # cluster summary: group by zone hint (nearest preceding function)
        from collections import defaultdict
        clusters = defaultdict(lambda: {"n": 0, "bytes": 0, "code": 0,
                                        "calls": set(), "inbound": 0})
        for f in rep["fragments"]:
            z = f["zone_hint"] or "(none)"
            c = clusters[z]
            c["n"] += 1
            c["bytes"] += f["size"]
            if f["decode_ratio"] >= 0.9:
                c["code"] += f["size"]
            c["calls"].update(f["calls"])
            c["inbound"] += f["inbound_count"]
        lines.append("### clusters by zone hint\n")
        lines.append("| zone | frags | bytes | high-decode B | shared callees | inbound |")
        lines.append("|---|---|---|---|---|---|")
        for z, c in sorted(clusters.items(), key=lambda kv: -kv[1]["bytes"]):
            callees = ", ".join(sorted(c["calls"])[:4]) or "-"
            lines.append(f"| {z} | {c['n']} | {c['bytes']} | {c['code']} "
                         f"| {callees} | {c['inbound']} |")
        lines.append("")
        lines.append("| va | size | dec% | insns | zone hint | calls | literals | strings | inbound |")
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for f in rep["fragments"]:
            lits = ", ".join(f"{l.get('name', l['kind'])}:{l['addr']}"
                             for l in f["literals"][:4]) or "-"
            strs = "; ".join(s["text"] for s in f["strings"][:2] if "text" in s) or "-"
            calls = str(f["call_count"])
            inb = str(f["inbound_count"])
            zone = (f["zone_hint"] or "-")[:28]
            lines.append(f"| {f['va']} | {f['size']} | {f['decode_ratio']} "
                         f"| {f['insns']} | {zone} | {calls} | {lits} "
                         f"| {strs} | {inb} |")
        lines.append("")
    out_md = OUT_DIR / "frag-census.md"
    out_md.write_text("\n".join(lines))
    print(f"wrote {out_json}")
    print(f"wrote {out_md}")
    for image_id, rep in report.items():
        print(f"{image_id}: {rep['frag_count']} fragments, "
              f"{rep['sliver_count']} slivers ({rep['sliver_bytes']} B)")


if __name__ == "__main__":
    main()
