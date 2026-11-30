#!/usr/bin/env python3
"""Scan firmware functions for RAM-structure accesses.

Per-function forward pass with simple constant propagation:
  - tracks registers holding constant values (movw/movt pairs, mov,
    add #imm, pc-relative ldr literal)
  - records every str-family write to a constant RAM address together
    with the stored value when it is itself constant (static callback
    registration detection)
  - records every blx register's defining load site and resolved
    table address (base const + displacement)

Usage: fwramscan.py <image.bin> --base 0x08000000 [--db analysis-db.sqlite]
       [--image application] [--kind writes|calls|all]
"""

import argparse
import sqlite3
import struct
import sys
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB, CS_MODE_MCLASS, CS_OP_MEM, CS_OP_IMM, CS_OP_REG
from capstone.arm import ARM_REG_PC, ARM_REG_LR, ARM_REG_SP

CALLER_SAVED = {0, 1, 2, 3, 12, 14}  # r0-r3, ip, lr (capstone reg ids may differ; matched by name below)


def reg_name(insn, op):
    return insn.reg_name(op.reg) if op.type == CS_OP_REG else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--base", type=lambda s: int(s, 0), required=True)
    ap.add_argument("--db", default="firmware/analysis/generated/analysis-db.sqlite")
    ap.add_argument("--image-id", default="application")
    ap.add_argument("--kind", default="all", choices=["writes", "calls", "consts", "all"])
    args = ap.parse_args()

    data = open(args.image, "rb").read()
    size = len(data)
    db = sqlite3.connect(args.db)
    fns = db.execute(
        "SELECT entry_offset, end_offset FROM functions WHERE image_id=? ORDER BY entry_offset",
        (args.image_id,),
    ).fetchall()

    cs = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    cs.detail = True

    RAM_LO, RAM_HI = 0x20000000, 0x20010000
    FLASH_LO = args.base

    writes = []   # (site, mnem, mem_addr, value_const_or_None, value_desc)
    calls = []    # (site, reg, def_site, table_addr_or_None, load_text)
    consts_out = []  # (site, reg_name, value) — every RAM const established

    for entry_off, end_off in fns:
        if end_off is None or end_off <= entry_off:
            end_off = min(entry_off + 0x400, size)
        end_off = min(end_off, size)
        code = data[entry_off:end_off]
        consts = {}    # reg_id -> int value
        partial = {}   # reg_id -> (lo16_known, hi16_known) handled via consts pairs
        defs = {}      # reg_id -> (site_addr, desc)
        pending_movw = {}  # reg_id -> low16 awaiting movt (Thumb movw zeroes? no: movw sets low16 keeps high? actually movw writes imm16 into low half, preserving? ARM movw: Rd = imm16 (zero-extended) — clears high. movt sets high half only)

        insns = list(cs.disasm(code, args.base + entry_off))
        for insn in insns:
            addr = insn.address
            mn = insn.mnemonic
            ops = insn.operands

            # ---- blx rX : report defining load ----
            if mn == "blx" and ops and ops[0].type == CS_OP_REG:
                rx = ops[0].reg
                d = defs.get(rx)
                site, desc = d if d else (None, "")
                tab = None
                if desc.startswith("ldr"):
                    # desc format: "ldr [base+#d]" with base const resolved at def time
                    tab = desc
                calls.append((addr, insn.reg_name(rx), site, desc))
                # blx clobbers lr + caller-saved
                for r in (ARM_REG_LR,):
                    consts.pop(r, None); defs.pop(r, None)
                continue

            # ---- str-family to constant RAM ----
            if (mn.startswith("str") or mn.startswith("vstr") or mn.startswith("stm")) and ops and len(ops) >= 2:
                mem = None
                for op in ops:
                    if op.type == CS_OP_MEM:
                        mem = op.mem
                        break
                if mem is not None:
                    base_reg = mem.base
                    disp = mem.disp
                    bv = consts.get(base_reg)
                    iv = consts.get(mem.index) if mem.index else 0
                    scale = mem.scale or 0
                    if bv is not None and iv is not None:
                        target = bv + disp + iv * (1 << scale)
                        if RAM_LO <= target < RAM_HI:
                            val = None
                            vdesc = ""
                            src = ops[0]
                            if src.type == CS_OP_REG:
                                sv = consts.get(src.reg)
                                if sv is not None and FLASH_LO <= sv < FLASH_LO + size:
                                    val = sv
                                    vdesc = f"fn:0x{sv:x}"
                                elif sv is not None:
                                    val = sv
                                    vdesc = f"0x{sv:x}"
                                else:
                                    vdesc = insn.reg_name(src.reg)
                            elif src.type == CS_OP_IMM:
                                val = src.imm
                                vdesc = f"0x{src.imm:x}"
                            writes.append((addr, mn, target, val, vdesc))
                elif mn.startswith("stm") and ops and ops[0].type == CS_OP_REG:
                    bv = consts.get(ops[0].reg)
                    if bv is not None:
                        target = bv  # stmia base (writeback forms still start here)
                        if RAM_LO <= target < RAM_HI:
                            writes.append((addr, mn, target, None, "stm"))

            # ---- constant propagation ----
            dst = None
            if ops and ops[0].type == CS_OP_REG:
                dst = ops[0].reg

            def set_const(r, v, desc=""):
                if v is not None and 0 <= v < (1 << 32):
                    v &= 0xFFFFFFFF
                    consts[r] = v
                    defs[r] = (addr, desc)
                    if RAM_LO <= v < RAM_HI:
                        consts_out.append((addr, insn.reg_name(r), v))
                else:
                    consts.pop(r, None); defs.pop(r, None)

            if mn == "movw" and len(ops) >= 2 and ops[1].type == CS_OP_IMM:
                set_const(dst, ops[1].imm, f"movw #0x{ops[1].imm:x}")
            elif mn == "movt" and len(ops) >= 2 and ops[1].type == CS_OP_IMM:
                lo = consts.get(dst, 0) & 0xFFFF
                set_const(dst, (ops[1].imm << 16) | lo, f"movt #0x{ops[1].imm:x}")
            elif mn == "mov" and len(ops) >= 2 and ops[1].type == CS_OP_REG:
                sv = consts.get(ops[1].reg)
                if sv is not None:
                    set_const(dst, sv, defs.get(ops[1].reg, (None, ""))[1])
                else:
                    consts.pop(dst, None)
                    defs[dst] = defs.get(ops[1].reg, (None, ""))
            elif mn == "movs" and len(ops) >= 2 and ops[1].type == CS_OP_IMM:
                set_const(dst, ops[1].imm & 0xFF, f"movs #0x{ops[1].imm & 0xFF:x}")
            elif mn in ("add", "add.w", "adds") and len(ops) >= 3:
                if ops[1].type == CS_OP_REG and ops[2].type == CS_OP_IMM:
                    bv = consts.get(ops[1].reg)
                    if bv is not None:
                        set_const(dst, bv + ops[2].imm, f"add {insn.reg_name(ops[1].reg)}+0x{ops[2].imm:x}")
                    else:
                        consts.pop(dst, None); defs.pop(dst, None)
                elif ops[1].type == CS_OP_IMM and ops[2].type == CS_OP_REG:
                    bv = consts.get(ops[2].reg)
                    if bv is not None:
                        set_const(dst, ops[1].imm + bv, "add imm+reg")
                    else:
                        consts.pop(dst, None); defs.pop(dst, None)
                else:
                    if dst is not None:
                        consts.pop(dst, None); defs.pop(dst, None)
            elif mn.startswith("ldr") and len(ops) >= 2:
                # ldr rd, [pc, #imm] -> literal pool constant
                is_lit = False
                for op in ops[1:]:
                    if op.type == CS_OP_MEM and op.mem.base == ARM_REG_PC:
                        lit_addr = ((addr + 4) & ~3) + op.mem.disp
                        loff = lit_addr - args.base
                        if 0 <= loff + 4 <= size:
                            val = struct.unpack_from("<I", data, loff)[0]
                            set_const(dst, val, f"lit[0x{lit_addr:x}]=0x{val:x}")
                            is_lit = True
                        break
                if not is_lit:
                    # ldr rd, [rm, #d] : record def with resolved base if const
                    for op in ops[1:]:
                        if op.type == CS_OP_MEM:
                            bv = consts.get(op.mem.base)
                            if bv is not None:
                                eff = bv + op.mem.disp
                                tag = f"ldr [{insn.reg_name(op.mem.base)}+0x{op.mem.disp:x}] -> 0x{eff:x}" if bv else ""
                                defs[dst] = (addr, tag)
                                consts.pop(dst, None)
                            else:
                                defs[dst] = (addr, f"ldr [{insn.reg_name(op.mem.base)}+0x{op.mem.disp:x}]")
                                consts.pop(dst, None)
                            break
            elif mn in ("bl", "blx", "b", "bx") or mn.startswith("b"):
                # calls clobber caller-saved regs
                for r in list(consts):
                    rn = insn.reg_name(r)
                    if rn and rn.startswith("r") and rn[1:].isdigit() and int(rn[1:]) <= 3:
                        consts.pop(r, None); defs.pop(r, None)
                consts.pop(ARM_REG_LR, None); defs.pop(ARM_REG_LR, None)
            elif dst is not None and mn not in ("cmp", "tst", "teq") and not mn.startswith("b"):
                # generic write to dst -> invalidate (conservative)
                if mn not in ("push", "pop"):
                    consts.pop(dst, None); defs.pop(dst, None)

    # ---- emit ----
    if args.kind in ("writes", "all"):
        print("# RAM writes (site, mnem, target, value, value_desc)")
        for a, m, t, v, d in sorted(writes, key=lambda w: (w[0], w[2])):
            vs = f"0x{v:x}" if v is not None else "-"
            print(f"0x{a:08x}\t{m}\t0x{t:08x}\t{vs}\t{d}")
    if args.kind in ("calls", "all"):
        print("# blx sites (site, reg, def_site, resolved_table_or_load)")
        for a, r, s, d in sorted(calls):
            ss = f"0x{s:08x}" if s else "-"
            print(f"0x{a:08x}\t{r}\t{ss}\t{d}")
    if args.kind in ("consts", "all"):
        seen = set()
        print("# RAM const constructions (site, reg, value)")
        for a, r, v in sorted(consts_out):
            if (a, v) in seen:
                continue
            seen.add((a, v))
            print(f"0x{a:08x}\t{r}\t0x{v:08x}")


if __name__ == "__main__":
    sys.exit(main())
