#!/usr/bin/env python3
"""Generate reproducible rizin bootstrap scripts from phase-0/phase-1 metadata."""

import argparse
import json
import re
import sys
from pathlib import Path

from fwcommon import FirmwareContext, atomic_write_text, hex32, parse_hex

EXPLICIT_SEEDS = {
    "boot_factory": [0x12DDC, 0x13EB4, 0x14000, 0x140CC, 0x14138, 0x141AC, 0x187C4, 0x18718],
    "application": [0x382C, 0xD8D0, 0x1E90],
}


def flag_name(text):
    text = re.sub(r"[^A-Za-z0-9_.]+", "_", text)
    text = re.sub(r"_+", "_", text).strip("_")
    return text or "unnamed"


def comment_text(text):
    return " ".join(str(text).splitlines()).replace("`", "'")[:240]


def load_analysis_symbols(path):
    if not path or not Path(path).exists():
        return {}
    data = json.loads(Path(path).read_text())
    return data.get("images", {})


def generate(context, image_id, analysis_images):
    image = context.images[image_id]
    table = context.vector_tables["tables"][image_id]
    image_stem = "boot-factory" if image_id == "boot_factory" else image_id
    lines = [
        "# Generated rizin bootstrap; safe to regenerate.",
        f"# Open with: rizin -N -n -a arm -b 16 -e asm.cpu=cortexm -m {hex32(image.base)} -i {image_stem}.rz firmware/{image_stem}.bin",
        "e asm.arch=arm",
        "e asm.bits=16",
        "e asm.cpu=cortexm",
        "e cfg.bigendian=false",
        "fs fw",
        "",
        "# primary vector table",
        f"f fw.{image_id}.vector_table {parse_hex(table['byte_length'])} @ {hex32(image.base)}",
        f"CCu primary vector table @ {hex32(image.base)}",
    ]

    vector_targets = []
    emitted_addresses = {image.base}
    vectors_by_target = {}
    for entry in table["entries"]:
        if not entry.get("target_in_image"):
            continue
        target = parse_hex(entry["even_target"])
        vectors_by_target.setdefault(target, []).append(entry)
    for target, entries in sorted(vectors_by_target.items()):
        first = entries[0]
        roles = ",".join(f"{entry['index']}:{entry.get('role', 'vector')}" for entry in entries)
        role = first.get("role", f"vector_{first['index']}")
        name = flag_name(f"fw.{image_id}.vector.{first['index']}.{role}")
        lines.append(f"f {name} @ {hex32(target)}")
        lines.append(f"CCu vectors {roles} @ {hex32(target)}")
        emitted_addresses.add(target)
        vector_targets.append(target)

    lines += ["", "# memory-map landmarks"]
    for landmark in context.memory_map.get("ram_landmarks", []):
        scope = landmark.get("image", "shared")
        if scope not in ("shared", image_id):
            continue
        addr = parse_hex(landmark["address"])
        name = flag_name(f"fw.ram.{landmark['name']}")
        lines.append(f"f {name} @ {hex32(addr)}")
    for landmark in context.memory_map.get("peripheral_landmarks", []):
        addr = parse_hex(landmark["address"])
        name = flag_name(f"fw.peripheral.{landmark['name']}")
        lines.append(f"f {name} @ {hex32(addr)}")

    analysis = analysis_images.get(image_id, {})
    functions = analysis.get("functions", [])
    if functions:
        lines += ["", "# recursive-descent function-entry flags"]
        for function in functions:
            if function["entry_address"] in emitted_addresses:
                continue
            name = flag_name(f"fw.{image_id}.{function['name']}")
            lines.append(f"f {name} @ {hex32(function['entry_address'])}")
            emitted_addresses.add(function["entry_address"])

    analyze_targets = sorted(set(vector_targets + [image.offset_to_address(x) for x in EXPLICIT_SEEDS.get(image_id, [])]))
    lines += ["", "# constrained initial function analysis"]
    for target in analyze_targets:
        lines.append(f"af @ {hex32(target)}")
    lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_root")
    parser.add_argument("--analysis-db", default="firmware/analysis/generated/analysis-db.json")
    parser.add_argument("--out-dir", default="firmware/analysis/generated")
    args = parser.parse_args(argv)

    repo = Path(args.repo_root).resolve()
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = repo / out_dir
    analysis_path = Path(args.analysis_db)
    if not analysis_path.is_absolute():
        analysis_path = repo / analysis_path
    context = FirmwareContext.load(repo)
    analysis_images = load_analysis_symbols(analysis_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    for image_id in ("boot_factory", "application"):
        stem = "boot-factory" if image_id == "boot_factory" else image_id
        path = out_dir / f"{stem}.rz"
        atomic_write_text(path, generate(context, image_id, analysis_images))
        print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
