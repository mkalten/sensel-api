#!/usr/bin/env python3
"""Generate a caveated peripheral-candidate report from the analysis database."""

import argparse
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from fwcommon import atomic_write_text

SLOTS = {
    0x40000000: "TIM2", 0x40000400: "TIM3", 0x40000800: "TIM4",
    0x40001000: "TIM6", 0x40001400: "TIM7", 0x40002800: "RTC",
    0x40002c00: "WWDG", 0x40003000: "IWDG", 0x40003400: "I2S2_EXT",
    0x40003800: "SPI2", 0x40003c00: "SPI3", 0x40004000: "I2S3_EXT",
    0x40004400: "USART2", 0x40004800: "USART3", 0x40004c00: "UART4",
    0x40005000: "UART5", 0x40005400: "I2C1", 0x40005800: "I2C2",
    0x40005c00: "USB_DEV_FS", 0x40006000: "USB_PMA",
    0x40006400: "CAN1", 0x40007000: "PWR", 0x40007400: "DAC1",
    0x40007800: "I2C3", 0x40009800: "DAC2",
    0x40010000: "SYSCFG", 0x40010400: "EXTI", 0x40012c00: "TIM1",
    0x40013000: "SPI1", 0x40013400: "TIM8", 0x40013800: "USART1",
    0x40013c00: "SPI4", 0x40014000: "TIM15", 0x40014400: "TIM16",
    0x40014800: "TIM17", 0x40017400: "HRTIM",
    0x40020000: "DMA1", 0x40020400: "DMA2", 0x40021000: "RCC",
    0x40022000: "FLASH_INTERFACE", 0x40023000: "CRC", 0x40024000: "TSC",
    0x48000000: "GPIOA", 0x48000400: "GPIOB", 0x48000800: "GPIOC",
    0x48000c00: "GPIOD", 0x48001000: "GPIOE", 0x48001400: "GPIOF",
    0x48001800: "GPIOG", 0x48001c00: "GPIOH",
    0x50000000: "ADC1", 0x50060000: "CRYP",
}
IMAGES = ("boot_factory", "application")
SLOT_SIZES = {0x50000000: 0x800, 0x50060000: 0x1000}


def slot_base(addr):
    for base in sorted(SLOTS, reverse=True):
        size = SLOT_SIZES.get(base, 0x400)
        if base <= addr < base + size:
            return base
    return None


def classify(addr, instruction):
    insn = (instruction or "").strip().lower()
    if insn.startswith("vldr"):
        return "float_or_literal_candidate"
    base = slot_base(addr)
    if base is not None:
        if addr == base:
            return "exact_base"
        return "in_slot" if addr % 4 == 0 else "unaligned_in_slot"
    if 0x42000000 <= addr <= 0x43FFFFFF:
        return "bitband_or_literal_candidate"
    if addr >= 0x40400000:
        return "float_or_literal_candidate"
    return "outside_known_slot"


def rows_by_slot(db_path):
    con = sqlite3.connect(db_path)
    rows = []
    for row in con.execute(
        "SELECT image_id, insn_offset, peripheral_address, peripheral_name, "
        "access_type, value, confidence, instruction FROM peripheral_accesses"
    ):
        image, off, addr, name, access_type, value, confidence, instruction = row
        base = slot_base(addr)
        rows.append({
            "image": image,
            "offset": off,
            "address": addr,
            "name": name,
            "access_type": access_type,
            "value": value,
            "confidence": confidence,
            "instruction": instruction or "",
            "slot_base": base,
            "slot": SLOTS.get(base, "OUTSIDE_KNOWN_SLOT"),
            "class": classify(addr, instruction),
        })
    con.close()
    grouped = defaultdict(list)
    for row in rows:
        grouped[row["slot"]].append(row)
    return grouped


def counts(rows, image):
    selected = [r for r in rows if r["image"] == image]
    return len(selected), len({r["address"] for r in selected}), sum(
        1 for r in selected if r["class"] == "exact_base"
    )


def fmt_hex(value):
    return f"0x{value:08x}"


def render(grouped):
    lines = [
        "# Peripheral-candidate report",
        "",
        "Generated from `analysis-db.sqlite` by `sensel-tools/firmware-analysis/peripheral_report.py`.",
        "",
        "## Methodology and caveats",
        "",
        "- Rows are immediate constants/address candidates recovered by the analyzer, **not proven memory-mapped I/O accesses**.",
        "- The analyzer capture window is `[0x40000000, 0x60000000)`; core peripherals such as NVIC/SCB/SysTick (`0xe0000000` range), DBGMCU, QSPI, and FMC are outside scope, so absence there means not captured.",
        "- Recursive-descent coverage is only about 34%; absence is negative evidence in the analyzed code, not proof that hardware is unused.",
        "- Many exact peripheral-base constants require follow-up data-flow analysis to prove dereference. Floating-point literals, bit-band aliases, shared-library constants, and magic values can all fall in this numeric range.",
        "- Slot names follow the STM32F3 memory map (libopencm3/cmsis): `0x40005c00`=USB_DEV_FS, `0x40006000`=USB_PMA, `0x40007800`=I2C3, ADC array at `0x50000000`-`0x500007ff`, TSC at `0x40024000`.",
        "",
        "## Summary",
        "",
        "| Slot | Base | Boot rows | Boot unique | Boot exact-base | App rows | App unique | App exact-base | Evidence distribution |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    slots = sorted(SLOTS.items(), key=lambda item: item[0])
    for base, slot in slots:
        rows = grouped.get(slot, [])
        bcount, bunique, bexact = counts(rows, "boot_factory")
        acount, aunique, aexact = counts(rows, "application")
        if bcount and acount:
            dist = "both images"
        elif bcount:
            dist = "boot only in recovered DB"
        elif acount:
            dist = "application only in recovered DB"
        else:
            dist = "no recovered rows"
        lines.append(
            f"| `{slot}` | `{fmt_hex(base)}` | {bcount} | {bunique} | {bexact} | "
            f"{acount} | {aunique} | {aexact} | {dist} |"
        )
    outside = grouped.get("OUTSIDE_KNOWN_SLOT", [])
    if outside:
        bcount, bunique, bexact = counts(outside, "boot_factory")
        acount, aunique, aexact = counts(outside, "application")
        lines.append(
            f"| `OUTSIDE_KNOWN_SLOT` | — | {bcount} | {bunique} | {bexact} | "
            f"{acount} | {aunique} | {aexact} | requires manual triage |"
        )

    lines.extend([
        "",
        "## Slot details",
        "",
    ])
    for base, slot in slots:
        rows = sorted(grouped.get(slot, []), key=lambda r: (r["address"], r["image"], r["offset"]))
        if not rows:
            continue
        classes = Counter(r["class"] for r in rows)
        unique = sorted({r["address"] for r in rows})
        lines.extend([
            f"### `{slot}` — `{fmt_hex(base)}`",
            "",
            f"- rows: {len(rows)}; unique addresses: {len(unique)}",
            "- classes: " + ", ".join(f"`{k}`={classes[k]}" for k in sorted(classes)),
            "- unique addresses: " + ", ".join(f"`{fmt_hex(a)}`" for a in unique[:12]) + (" …" if len(unique) > 12 else ""),
            "- representative rows:",
        ])
        for row in rows[:3]:
            lines.append(
                f"  - `{row['image']}` file `0x{row['offset']:x}`: `{fmt_hex(row['address'])}`, "
                f"class `{row['class']}`, `{row['instruction']}`"
            )
        lines.append("")

    lines.extend([
        "## Cross-image comparison",
        "",
        "- Strong shared candidates: RCC, FLASH_INTERFACE, DMA1/DMA2, EXTI, SYSCFG, USB_DEV_FS, TIM1/TIM6, and several UART/USART bases.",
        "- Boot-heavy or boot-only candidates in the recovered database: SPI3, GPIOB–GPIOF, USB_DEV_FS/PMA, CRC, TIM3/4/7/8/15/16, I2C1, USART1/USART2-heavy use, UART5.",
        "- No recovered rows in either image for TIM2, SPI1/SPI2, I2C2, TSC, GPIOA base, ADC array, or CRYP. Treat these as coverage-qualified negative evidence, not proof of absence — GPIO and USB register accesses are largely pointer-mediated and invisible to immediate-constant capture.",
        "- Application GPIO/USB register absence is especially coverage-sensitive because both obviously exist functionally (computed base + struct-mediated access); do not interpret missing constants as missing capability.",
        "",
        "## High-value follow-ups",
        "",
        "1. Add a used-as-address data-flow check: an immediate should only be promoted from candidate to likely MMIO when a later `ldr`/`str` dereferences it.",
        "2. USB PMA accessors at `0x08050c70`–`0x08050d2a` compose addresses from `*0x40005c50` (BTABLE) — decode the exact buffer-descriptor composition.",
        "3. Reconcile the historical `0x40240000` candidate: it has no rows in the current generated xref/peripheral database — superseded by the F3 map (no peripheral lives there).",
        "5. Recover indirect control flow before using peripheral absence as a hardware-negative result.",
    ])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("repo_root")
    parser.add_argument("--db", default="firmware/analysis/generated/analysis-db.sqlite")
    parser.add_argument("--out", default="firmware/analysis/generated/peripheral-access-report.md")
    args = parser.parse_args()
    root = Path(args.repo_root)
    db = root / args.db if not Path(args.db).is_absolute() else Path(args.db)
    out = root / args.out if not Path(args.out).is_absolute() else Path(args.out)
    report = render(rows_by_slot(db))
    atomic_write_text(out, report)
    print(out)


if __name__ == "__main__":
    main()
