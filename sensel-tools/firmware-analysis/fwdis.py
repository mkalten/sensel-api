#!/usr/bin/env python3
"""Analyze raw ARM Cortex-M Thumb-2 firmware images with capstone."""

import sys
import argparse
import struct
from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB, CS_MODE_MCLASS, CS_OP_MEM, CS_OP_IMM
from capstone.arm import ARM_REG_PC


def parse_int(s):
    return int(s, 0)


def get_file_off(addr, base, size):
    off = addr - base if addr >= base else addr
    return off if 0 <= off < size else None


def normalize(addr, base, size, is_start=False):
    if addr & 1:
        if is_start:
            print(f"warning: odd start address 0x{addr:x} normalized to 0x{addr - 1:x}", file=sys.stderr)
        addr &= ~1
    return addr, get_file_off(addr, base, size)


def read_image(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)


def resolve_range(value, base, size, default):
    if value is None:
        return default
    off = get_file_off(value, base, size)
    if off is None:
        print(f"error: address/offset 0x{value:x} outside image", file=sys.stderr)
        sys.exit(1)
    return off


def u32_at(data, off):
    return struct.unpack_from("<I", data, off)[0]


def command_dis(args, data, cs):
    size = len(data)
    start_addr, start_off = normalize(args.start, args.base, size, True)
    if start_off is None:
        print(f"error: start 0x{args.start:x} outside image", file=sys.stderr)
        return 1
    end_off = resolve_range(args.end, args.base, size, size)
    if end_off <= start_off:
        print("error: end must be after start", file=sys.stderr)
        return 1

    count = args.count or 0
    start_va = args.base + start_off
    for insn in cs.disasm(data[start_off:end_off], start_va, count):
        annotations = []
        for op in insn.operands:
            if op.type == CS_OP_MEM and op.mem.base == ARM_REG_PC:
                pc = (insn.address + 4) & ~2
                target = pc + op.mem.disp
                t_off = get_file_off(target, args.base, size)
                if t_off is not None and t_off + 4 <= size:
                    val = u32_at(data, t_off)
                    annotations.append(
                        f"[pc{op.mem.disp:+#x}] ea=0x{target:08x} file=0x{t_off:x} val=0x{val:08x}"
                    )
            elif op.type == CS_OP_IMM and insn.mnemonic.startswith("b"):
                target = op.imm
                t_off = get_file_off(target, args.base, size)
                if t_off is not None:
                    annotations.append(f"target=0x{target:08x} file=0x{t_off:x}")
        anno = " ; " + "; ".join(annotations) if annotations else ""
        file_off = insn.address - args.base
        print(f"0x{file_off:06x}: {insn.bytes.hex():10} {insn.mnemonic:10} {insn.op_str}{anno}")
    return 0


def command_ptrscan(args, data):
    size = len(data)
    targets = {args.target + d for d in range(-args.before, args.after + 1)}
    found = 0
    for i in range(0, size - 3, 2):
        val = u32_at(data, i)
        if val in targets:
            print(f"0x{i:06x}: 0x{val:08x} delta={val - args.target:+d}")
            found += 1
    if not found:
        print("no hits")
    return 0


def command_scan_bl(args, data, cs):
    size = len(data)
    lo = resolve_range(args.lo, args.base, size, 0)
    hi = resolve_range(args.hi, args.base, size, size)
    refs = {}
    for i in range(lo, max(lo, hi - 3), 2):
        insns = list(cs.disasm(data[i:i + 4], args.base + i, 1))
        if not insns:
            continue
        insn = insns[0]
        if insn.mnemonic not in ("bl", "blx"):
            continue
        for op in insn.operands:
            if op.type == CS_OP_IMM:
                t_off = get_file_off(op.imm, args.base, size)
                if t_off is not None:
                    refs.setdefault(t_off, []).append(i)
    for target in sorted(refs):
        callers = " ".join(f"0x{x:x}" for x in refs[target])
        print(f"target 0x{target:06x} / 0x{args.base + target:08x}: {len(refs[target])} callers: {callers}")
    return 0


def command_scan_movw(args, data, cs):
    size = len(data)
    lo = resolve_range(args.lo, args.base, size, 0)
    hi = resolve_range(args.hi, args.base, size, size)
    rows = []
    for i in range(lo, max(lo, hi - 3), 2):
        insns = list(cs.disasm(data[i:i + 36], args.base + i, 20))
        if not insns or insns[0].mnemonic != "movw" or len(insns[0].operands) < 2:
            continue
        first = insns[0]
        reg = first.operands[0].reg
        low = first.operands[1].imm
        for insn in insns[1:]:
            if insn.address - first.address > 32:
                break
            if (insn.mnemonic == "movt" and len(insn.operands) >= 2
                    and insn.operands[0].reg == reg):
                val = (insn.operands[1].imm << 16) | low
                rows.append((i, reg, val))
                break
    for off, reg, val in rows:
        note = ""
        t_off = get_file_off(val & ~1, args.base, size)
        if t_off is not None:
            note = f" file=0x{t_off:x}"
        print(f"0x{off:06x}: r{reg - 66 if 66 <= reg <= 78 else reg} movw/movt = 0x{val:08x}{note}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="cmd", required=True)

    def add_common(p):
        p.add_argument("image")
        p.add_argument("--base", type=parse_int, required=True)

    p_dis = subparsers.add_parser("dis", help="linearly disassemble a Thumb-2 range")
    add_common(p_dis)
    p_dis.add_argument("--start", type=parse_int, required=True)
    group = p_dis.add_mutually_exclusive_group()
    group.add_argument("--end", type=parse_int)
    group.add_argument("--count", type=int)
    p_dis.set_defaults(func=command_dis)

    p_ptr = subparsers.add_parser("ptrscan", help="scan exact little-endian pointers")
    add_common(p_ptr)
    p_ptr.add_argument("target", type=parse_int)
    p_ptr.add_argument("--before", type=parse_int, default=0)
    p_ptr.add_argument("--after", type=parse_int, default=0)
    p_ptr.set_defaults(func=command_ptrscan)

    p_bl = subparsers.add_parser("scan-bl", help="heuristically scan direct BL targets")
    add_common(p_bl)
    p_bl.add_argument("--lo", type=parse_int)
    p_bl.add_argument("--hi", type=parse_int)
    p_bl.set_defaults(func=command_scan_bl)

    p_movw = subparsers.add_parser("scan-movw", help="heuristically scan movw/movt address pairs")
    add_common(p_movw)
    p_movw.add_argument("--lo", type=parse_int)
    p_movw.add_argument("--hi", type=parse_int)
    p_movw.set_defaults(func=command_scan_movw)

    args = parser.parse_args()
    data = read_image(args.image)
    cs = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    cs.detail = True
    return args.func(args, data, cs) if args.cmd != "ptrscan" else args.func(args, data)


if __name__ == "__main__":
    sys.exit(main())
