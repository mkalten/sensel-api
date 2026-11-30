#!/usr/bin/env python3
"""Phase-1 coarse labeling: assign probable subsystem labels to unresolved
fragments using the master-map zone tables from app-code-map.md /
boot-code-map.md plus per-fragment decode evidence from frag-census.json.

Label = zone subsystem + content kind:
  code-tail      decode_ratio >= 0.9  (real code the classifier missed)
  mixed          0.3 <= decode < 0.9
  data-residue   decode < 0.3, or fragment inside a data-classified zone

Confidence:
  high    live zone + code-tail/mixed
  medium  live zone + data-residue, or dead zone + code-tail
  low     dead zone + data-residue, or unmapped VA

Output: frag-labels.json + frag-labels.md (zone rollup + priority list).
"""
import json
from bisect import bisect_right
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
CENSUS = REPO / "firmware" / "analysis" / "generated" / "frag-census.json"
OUT_DIR = REPO / "firmware" / "analysis" / "generated"

# VA ranges -> (label, status). status: live | dead | data | mixed
BOOT_ZONES = [
    (0x08000000, 0x08001000, "vectors/early-init", "live"),
    (0x08001000, 0x08007000, "flash/AES update engine", "live"),
    (0x08007000, 0x0800adff, "dead crypto cluster", "dead"),
    (0x0800adff, 0x0800afa0, "crypto/utility gap", "unknown"),
    (0x0800afa0, 0x0800c000, "utility API layer", "live"),
    (0x0800c000, 0x08010000, "mid library", "live"),
    (0x08010000, 0x08011000, "dead fn island", "dead"),
    (0x08011000, 0x08013000, "compiler-rt", "live"),
    (0x08013000, 0x08016000, "DMA+UART/SPI+board drivers", "live"),
    (0x08016000, 0x0801a000, "USB device stack + reg dispatch", "live"),
    (0x0801a000, 0x0801e000, "USB class implementations", "live"),
    (0x0801e000, 0x0801e258, "peripheral config records", "data"),
    (0x0801e258, 0x0801e552, "peripheral records", "data"),
    (0x0801e552, 0x0801e9b4, "peripheral records tail gap", "unknown"),
    (0x0801e9b4, 0x0801ed0c, "GPIO pin-init tables", "data"),
    (0x0801ed10, 0x0801f700, "USB descriptor bank", "data"),
    (0x0801f42c, 0x0801f44c, "AES-256 key", "data"),
    (0x0801f700, 0x08020000, "C-library strings/tail", "data"),
]

APP_ZONES = [
    (0x0802b000, 0x0802c000, "startup/runtime helpers", "live"),
    (0x0802c000, 0x0802f000, "sensor pipeline front-end", "live"),
    (0x0802f000, 0x08038000, "contact-record engine", "live"),
    (0x08038000, 0x08039000, "overlay directory + reg helpers", "live"),
    (0x08039000, 0x08042000, "overlay engine", "live"),
    (0x08042000, 0x08045000, "widget/mode engine", "live"),
    (0x08045000, 0x08048000, "mode callbacks + filter bank", "live"),
    (0x08048000, 0x0804c000, "VFP math core", "live"),
    (0x0804c000, 0x0804d000, "registration/emit glue", "live"),
    (0x0804d000, 0x0804e000, "C runtime + stdio head", "live"),
    (0x0804e000, 0x08050000, "Reset_Handler + dead printf + MAC cb", "mixed"),
    (0x08050000, 0x08053000, "float transfer functions", "live"),
    (0x08053000, 0x08054000, "piano geometry table", "data"),
    (0x08054000, 0x08056920, "element tables", "data"),
    (0x08056920, 0x08057000, "element-table tail gap", "data"),
    (0x08057000, 0x08058000, "reg metadata + device strings", "data"),
    (0x08058000, 0x0805a000, "factory contact maps", "data"),
    (0x0805a000, 0x0805c000, "USB descriptors + cb/mode tables", "data"),
    (0x0805c000, 0x0805c3a0, "tail pointer tables", "data"),
]

ZONE_TABLES = {"boot_factory": BOOT_ZONES, "application": APP_ZONES}


def zone_of(zones, va):
    for lo, hi, label, status in zones:
        if lo <= va < hi:
            return label, status
    return "(unmapped)", "unknown"


def kind_of(dec, status):
    if status == "data":
        return "data-residue"
    if dec >= 0.9:
        return "code-tail"
    if dec >= 0.3:
        return "mixed"
    return "data-residue"


def confidence_of(kind, status):
    if status == "unknown":
        return "low"
    if status == "dead":
        return "medium" if kind == "code-tail" else "low"
    if status == "data":
        return "medium" if kind != "data-residue" else "low"
    return "high" if kind != "data-residue" else "medium"


def main():
    census = json.loads(CENSUS.read_text())
    out = {}
    for image_id, rep in census.items():
        zones = ZONE_TABLES[image_id]
        labeled = []
        for f in rep["fragments"]:
            va = int(f["va"], 16)
            label, status = zone_of(zones, va)
            kind = kind_of(f["decode_ratio"], status)
            conf = confidence_of(kind, status)
            entry = dict(f)
            entry.update({"zone_label": label, "zone_status": status,
                          "kind": kind, "confidence": conf})
            labeled.append(entry)
        # priority: live zone + code-bearing, biggest first
        prio = [f for f in labeled
                if f["zone_status"] == "live" and f["kind"] != "data-residue"]
        prio.sort(key=lambda f: -f["size"])
        out[image_id] = {"fragments": labeled, "priority": prio}

    (OUT_DIR / "frag-labels.json").write_text(json.dumps(out, indent=2))

    lines = ["# Unresolved-fragment labels (phase 1)\n"]
    for image_id, rep in out.items():
        fr = rep["fragments"]
        lines.append(f"## {image_id}\n")
        # rollup by zone label
        roll = {}
        for f in fr:
            r = roll.setdefault(f["zone_label"],
                                {"n": 0, "bytes": 0, "code": 0, "status": f["zone_status"]})
            r["n"] += 1
            r["bytes"] += f["size"]
            if f["kind"] != "data-residue":
                r["code"] += f["size"]
        lines.append("| zone | status | frags | bytes | code-bearing B |")
        lines.append("|---|---|---|---|---|")
        for z, r in sorted(roll.items(), key=lambda kv: -kv[1]["bytes"]):
            lines.append(f"| {z} | {r['status']} | {r['n']} | {r['bytes']} | {r['code']} |")
        lines.append("")
        lines.append("### priority fragments (live zone, code-bearing)\n")
        lines.append("| va | size | dec% | kind | conf | zone | calls | inbound |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for f in rep["priority"][:40]:
            lines.append(f"| {f['va']} | {f['size']} | {f['decode_ratio']} "
                         f"| {f['kind']} | {f['confidence']} | {f['zone_label']} "
                         f"| {f['call_count']} | {f['inbound_count']} |")
        lines.append("")
    (OUT_DIR / "frag-labels.md").write_text("\n".join(lines))

    for image_id, rep in out.items():
        fr = rep["fragments"]
        kinds = {}
        for f in fr:
            kinds[f["kind"]] = kinds.get(f["kind"], 0) + f["size"]
        print(f"{image_id}: {len(fr)} frags, "
              f"priority={len(rep['priority'])}, "
              f"kind bytes={ {k: v for k, v in kinds.items()} }")


if __name__ == "__main__":
    main()
