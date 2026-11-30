#!/usr/bin/env python3
"""Parse objdump listings and compare them with Capstone decoding."""

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from capstone import CS_ARCH_ARM, CS_MODE_MCLASS, CS_MODE_THUMB, Cs

from fwcommon import FirmwareContext, FirmwareImage, atomic_write_text, hex32, parse_hex


@dataclass
class ParsedInstruction:
    address: int
    raw_hex: str
    size: int
    mnemonic: str
    operands: str
    comment: str

    @property
    def raw_bytes(self):
        return bytes.fromhex(self.raw_hex)


LINE_RE = re.compile(
    r"^\s*([0-9a-fA-F]+):\s*\t?((?:[0-9a-fA-F]{4,8}\s+)+)\t([^\t]+)\t?([^\t]*)\t?(?:@?\s*(.*))?$"
)


def instruction_bytes(tokens):
    raw = bytearray()
    for token in tokens:
        if len(token) % 4 != 0:
            raise ValueError(f"unexpected objdump byte token {token!r}")
        for pos in range(0, len(token), 4):
            halfword = token[pos:pos + 4]
            raw.extend((int(halfword[2:4], 16), int(halfword[0:2], 16)))
    return bytes(raw)


def parse_objdump(text_or_path):
    path = Path(str(text_or_path))
    text = path.read_text(errors="replace") if path.exists() else str(text_or_path)
    instructions = []
    for line in text.splitlines():
        if not line.strip() or line.strip() == "...":
            continue
        match = LINE_RE.match(line)
        if not match:
            continue
        addr_text, byte_text, mnemonic, operands, comment = match.groups()
        tokens = byte_text.split()
        try:
            raw = instruction_bytes(tokens)
        except ValueError:
            continue
        instructions.append(ParsedInstruction(
            int(addr_text, 16),
            raw.hex(),
            len(raw),
            mnemonic.strip(),
            (operands or "").strip(),
            (comment or "").strip(),
        ))
    return instructions


def capstone_window(image, start_off, end_off):
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
    md.detail = False
    data = image.slice_offsets(start_off, end_off)
    return list(md.disasm(data, image.offset_to_address(start_off)))


def norm_mnemonic(mnemonic):
    mnemonic = mnemonic.lower().strip()
    for suffix in (".w", ".n"):
        if mnemonic.endswith(suffix):
            return mnemonic[:-len(suffix)]
    return mnemonic


def compare_window(image, objdump_instructions, start_off, end_off):
    if not image.contains_offset(start_off) or end_off > image.size or end_off <= start_off:
        raise ValueError(f"invalid window 0x{start_off:x}..0x{end_off:x} for {image.id}")
    start_addr = image.offset_to_address(start_off)
    end_addr = image.offset_to_address(end_off)
    objdump = {
        insn.address: insn for insn in objdump_instructions
        if start_addr <= insn.address < end_addr
    }
    capstone = capstone_window(image, start_off, end_off)
    capstone_addrs = {insn.address for insn in capstone}
    counts = Counter()
    mismatches = []

    def add(kind, address, detail=None):
        counts[kind] += 1
        if len(mismatches) < 100:
            row = {"type": kind, "address": hex32(address)}
            if detail:
                row.update(detail)
            mismatches.append(row)

    for insn in capstone:
        other = objdump.get(insn.address)
        if other is None:
            add("missing_in_objdump", insn.address, {
                "capstone": f"{insn.mnemonic} {insn.op_str}",
                "capstone_bytes": insn.bytes.hex(),
            })
            continue
        if insn.bytes != other.raw_bytes:
            add("raw_bytes_mismatch", insn.address, {
                "capstone_bytes": insn.bytes.hex(),
                "objdump_bytes": other.raw_hex,
            })
        if insn.size != other.size:
            add("size_mismatch", insn.address, {
                "capstone_size": insn.size,
                "objdump_size": other.size,
            })
        if norm_mnemonic(insn.mnemonic) != norm_mnemonic(other.mnemonic):
            add("mnemonic_mismatch", insn.address, {
                "capstone": insn.mnemonic,
                "objdump": other.mnemonic,
            })
    for address, other in objdump.items():
        if address not in capstone_addrs:
            add("missing_in_capstone", address, {
                "objdump": f"{other.mnemonic} {other.operands}",
                "objdump_bytes": other.raw_hex,
            })
    counts["capstone_instructions"] = len(capstone)
    counts["objdump_instructions_in_window"] = len(objdump)
    hard = sum(counts[k] for k in (
        "missing_in_objdump", "missing_in_capstone", "raw_bytes_mismatch", "size_mismatch"
    ))
    return {
        "start_offset": hex32(start_off),
        "end_offset": hex32(end_off),
        "counts": dict(counts),
        "hard_mismatch_count": hard,
        "warning_count": counts["mnemonic_mismatch"],
        "mismatches": mismatches,
    }


def load_image_for_compare(image_path, base):
    data = Path(image_path).read_bytes()
    image_id = Path(image_path).stem.replace("-", "_")
    return FirmwareImage(image_id, image_path, data, parse_hex(base), "unvalidated")


def as_offset(image, value):
    value = parse_hex(value)
    if value >= image.base:
        return image.address_to_offset(value)
    if image.contains_offset(value):
        return value
    raise ValueError(f"0x{value:x} is neither a file offset nor flash address in {image.id}")


def command_parse(args):
    rows = [asdict(insn) for insn in parse_objdump(args.listing)]
    text = json.dumps(rows, indent=2) + "\n"
    if args.json_out:
        atomic_write_text(args.json_out, text)
    else:
        print(text, end="")
    return 0


def command_compare(args):
    image = load_image_for_compare(args.image, args.base)
    result = compare_window(
        image,
        parse_objdump(args.listing),
        as_offset(image, args.start),
        as_offset(image, args.end),
    )
    text = json.dumps(result, indent=2) + "\n"
    if args.json_out:
        atomic_write_text(args.json_out, text)
    else:
        print(text, end="")
    return 1 if result["hard_mismatch_count"] else 0


def command_regress(args):
    repo = Path(args.repo_root).resolve()
    config = json.loads((repo / "firmware" / "analysis" / "regression-windows.json").read_text())
    context = FirmwareContext.load(repo)
    results = []
    failed = False
    warnings = 0
    for window in config["windows"]:
        image = context.images[window["image"]]
        stem = "boot-factory" if image.id == "boot_factory" else image.id
        listing = repo / "firmware" / f"{stem}.objdump.asm"
        if not listing.exists():
            result = {"id": window["id"], "error": f"missing listing {listing}"}
            failed = True
        else:
            result = compare_window(
                image,
                parse_objdump(listing),
                parse_hex(window["start"]),
                parse_hex(window["end"]),
            )
            result["id"] = window["id"]
            failed = failed or bool(result["hard_mismatch_count"])
            warnings += result["warning_count"]
        results.append(result)
        if "error" in result:
            print(f"{window['id']}: ERROR {result['error']}")
        else:
            print(
                f"{window['id']}: hard={result['hard_mismatch_count']} "
                f"warnings={result['warning_count']} "
                f"capstone={result['counts'].get('capstone_instructions', 0)}"
            )
    report = {"windows": results, "failed": failed, "mnemonic_warnings": warnings}
    if args.json_out:
        atomic_write_text(args.json_out, json.dumps(report, indent=2) + "\n")
    return 1 if failed else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("parse", help="parse an objdump listing into JSON")
    p.add_argument("listing")
    p.add_argument("--json-out")
    p.set_defaults(func=command_parse)

    p = sub.add_parser("compare", help="compare one objdump/Capstone window")
    p.add_argument("image")
    p.add_argument("listing")
    p.add_argument("--base", required=True)
    p.add_argument("--start", required=True)
    p.add_argument("--end", required=True)
    p.add_argument("--json-out")
    p.set_defaults(func=command_compare)

    p = sub.add_parser("regress", help="run configured regression windows")
    p.add_argument("repo_root")
    p.add_argument("--json-out")
    p.set_defaults(func=command_regress)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
