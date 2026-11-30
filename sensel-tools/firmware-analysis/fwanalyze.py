#!/usr/bin/env python3
"""Recursive-descent Cortex-M firmware analyzer and report generator."""

import argparse
import json
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

from capstone import (
    CS_ARCH_ARM,
    CS_GRP_BRANCH_RELATIVE,
    CS_GRP_CALL,
    CS_GRP_JUMP,
    CS_MODE_MCLASS,
    CS_MODE_THUMB,
    CS_OP_IMM,
    CS_OP_MEM,
    CS_OP_REG,
    Cs,
)
from capstone.arm import ARM_REG_LR, ARM_REG_PC

import fwclassify
import fwflow
from fwcommon import FirmwareContext, atomic_write_text, hex32, normalize_thumb_target, parse_hex

SCHEMA_VERSION = "0.1.0"
CONDITIONAL_BRANCHES = {
    "beq", "bne", "bcs", "bhs", "bcc", "blo", "bmi", "bpl",
    "bvs", "bvc", "bhi", "bls", "bge", "blt", "bgt", "ble",
    "cbz", "cbnz",
}
EXPLICIT_SEEDS = {
    "boot_factory": [
        0x12DDC, 0x13EB4, 0x140CC, 0x141AC, 0x187C4, 0x18718,
        0x184FC, 0x186C4, 0x18770, 0x251C, 0x2690,
        # Phase 11.5 coverage pass: Thumb-2-looking entries found in
        # byte_coverage 'unresolved' regions outside all function extents.
        0x1B34, 0x2780, 0x2A9C, 0x2EDC, 0x301A, 0x3334, 0x3574,
        0x397A, 0x3B7C, 0x43E0, 0x4FEC, 0x5ABC, 0x6AD4, 0x7708,
        0x7ACC, 0x83EC, 0x85AC, 0x864C, 0x8E56, 0x9008, 0x9310,
        0x9442, 0x9568, 0x99DE, 0x9E66, 0x9FA2, 0xA130, 0xA224,
        0xA734, 0xA828, 0xAD20, 0xB2CC, 0xB306, 0xB6B0, 0xBF04,
        0xC0C4, 0xCA66, 0xCA92, 0xCAD0, 0xD160, 0xD4C2, 0xD5FE,
        0xD8A8, 0xDAB0, 0xDD3C, 0xDF38, 0xE15A, 0xE654, 0xE932,
        0xE95C, 0xEB2A, 0xEEFC, 0xF2D0, 0xF45C, 0xF718, 0x10894,
        0x10980, 0x111A0,
        # Coverage pass 2: push-with-lr prologue candidates inside
        # unresolved ranges (boot-code-map.md TODO#1). Excludes the
        # proven-dead crypto island (0x7000-0xAE00), the dead
        # zero-caller region (0x10000-0x11000), and data-bank false
        # positives (>0x1E000).
        0x1BC, 0x1822, 0x18C7, 0x200E, 0x24A4, 0x283C, 0x2B9C,
        0x2F98, 0x33F0, 0x3B5C, 0x3D44, 0x4264, 0x4968, 0x4C43,
        0x4CA9, 0x4CD5, 0x55A8, 0x5F8E, 0x6894, 0x6BD0, 0xB452,
        0xB8E8, 0xB987, 0xBC4C, 0xD56E, 0xD888, 0xE5B8, 0xE5FA,
        0xE61E, 0x1144C, 0x14F02, 0x1A08F, 0x1A0AC, 0x1A218,
        0x1A340, 0x1A548, 0x1A8B0, 0x1A968, 0x1A988, 0x1AF60,
        0x1B03E, 0x1BC98, 0x1BD30, 0x1BE40, 0x1BE52, 0x1C018,
        0x1C0C8, 0x1C0FA, 0x1C1BC, 0x1D06C, 0x1D090, 0x1D0B4,
        # Coverage pass 3: TBB case targets inside unresolved ranges
        # (class-request router 0x08019D1E, utility TBB 0x0800DB4E)
        # + remaining even prologue candidates.
        0xDD26, 0xDD30, 0xDD32,
        0x19D2C, 0x19D40, 0x19D58, 0x19D62, 0x19D70, 0x19D92,
        0x19DD6, 0x19E10, 0x19E56,
        0x2120, 0x11ECA,
        # Coverage pass 4: direct branch targets landing inside
        # unresolved ranges (verified real branch sites across the
        # USB handler cluster and utility regions).
        0x1864, 0x1922, 0x198A, 0x1A62, 0x1BF8, 0x1C1C, 0x1C4E,
        0x1C54, 0x1C64, 0x1C88, 0x1C9E, 0x1CA4, 0x1CE6, 0x1FF0,
        0x2130, 0x213E, 0x1A2A2,
        0x20B4, 0x2152, 0x2198, 0x21B8, 0x21DA, 0x21DC, 0x222E,
        0x2242, 0x224C, 0x2268, 0x228E, 0x229C, 0x22CA, 0x2326,
        0x2328, 0x232A, 0x2342, 0x2354, 0x23C0, 0x23EC, 0x2414,
        0x241E, 0x242E, 0x2458, 0x24AA, 0x4BD4, 0x4CC2, 0x114BC,
        0x114D0, 0x114D8, 0x114FE, 0x1151C, 0x11532, 0x11558,
        0x11570,
        0x1151C, 0x11532, 0x11558, 0x11570, 0x115B6, 0x115BA, 0x115D0,
        0x11606, 0x1161E, 0x1167C, 0x11EEC, 0x11F06, 0x11F20, 0x19D3A,
        0x19DAE, 0x19DF2, 0x19E2C, 0x19E68, 0x19E6C, 0x19E70, 0x19E74,
        0x19E7C, 0x19E80, 0x19E94, 0x19E98, 0x19E9C, 0x19EF6, 0x19F64,
        0x19FD8, 0x19FF0, 0x1A008, 0x1A020, 0x1A02C, 0x1A038, 0x1A050,
        0x1A068, 0x1A080, 0x1A29E, 0x1A304, 0x1A328, 0x1A33C, 0x1AA62,
        0x1AA74, 0x1AA76, 0x1AA82, 0x1AAA0, 0x1AAB2, 0x1AABC, 0x1AB28,
        0x1AB44, 0x1AB5E, 0x1AB6A, 0x1ABA4, 0x1ABB0, 0x1ABB8, 0x1ABE0,
        0x1ABE6, 0x1AC04, 0x1AC10, 0x1AC14, 0x1AC18, 0x1AC2C, 0x1AC38,
        0x1AC3A, 0x1AC42, 0x1AC4E, 0x1AC60, 0x1AC66, 0x1AC70, 0x1AC8A,
        0x1ACBC, 0x1ACC6, 0x1ACCC, 0x1ACE4, 0x1ACFE, 0x1AD24, 0x1AD38,
        0x1AD3C, 0x1AD56, 0x1AD5A, 0x1AD76, 0x1AD88, 0x1AD9C, 0x1ADA2,
        0x1ADC4, 0x1ADE0, 0x1ADFE, 0x1AE18, 0x1AE1E, 0x1AE32, 0x1AE36,
        0x1AE4A, 0x1AE50, 0x1AE62, 0x1AE8E, 0x1AEA6, 0x1AEBA, 0x1AED2,
        0x1AEF2, 0x1AF04, 0x1AF0E, 0x1AF26, 0x1AF3E, 0x1AF48, 0x1AF5A,
        0x1BC90, 0x1C260, 0x1C274, 0x1C2A4, 0x1C2B2, 0x1C2B6, 0x1C2CC,
        0x1C2CE, 0x1D400, 0x1D404, 0x1D772,
        # Coverage pass 5: pointer-table callback targets found by the
        # computed-blx audit — USB class callback tables
        # 0x0801F570+/0x0801F618+, EP callback table 0x08019EA4+,
        # early-init ptr 0x0801F29C. Excludes the coincidental
        # packed-data hit 0x0801F4D8->0x08010700 (dead zone).
        0x198, 0x19CD4, 0x19CEC, 0x19CF8, 0x19D0C, 0x19D10, 0x19EF4,
        0x19F1C, 0x19F34, 0x19F4C, 0x19F7C, 0x19F94, 0x19FAC, 0x19FC4,
        0x1A048, 0x1A060, 0x1A08C, 0x1A248, 0x1A280, 0x1A300, 0x1A378,
        0x1A384, 0x1A390, 0x1A39C, 0x1A3A8, 0x1D8B0,
    ],
    "application": [0x382C, 0xD898, 0xD8D0, 0xD918, 0xD95C, 0xDA14, 0xDABC, 0x1E90,
        # Coverage pass: push-with-lr prologue candidates found inside
        # unresolved code/mixed ranges (app-code-map.md residual census).
        0xE0B0, 0xE234, 0xE3F4, 0xFD44, 0xFF18, 0x12D32, 0x12E8C,
        0x13888, 0x14DBC, 0x15298, 0x15694, 0x161B0, 0x16F20, 0x175FC,
        0x179F2, 0x17A84, 0x17C37, 0x17C4B, 0x18420, 0x1854C, 0x18C70,
        0x19718, 0x19728, 0x1AB48, 0x1CD70, 0x1D38C, 0x1DF3C, 0x1E2D0,
        0x1E7BC, 0x1E814, 0x1E848, 0x1E8F0, 0x1F18C, 0x21F64, 0x2219C,
        0x229A4, 0x229C4, 0x2307A, 0x23E80, 0x23E92, 0x241FC, 0x250AC,
        0x25D9C, 0x25DF0, 0x25E4C, 0x261AC, 0x26268, 0x265D0, 0x276C8,
        0x28978, 0x28AA0,
        # Coverage pass 2: second prologue sweep over post-seed
        # unresolved ranges (app-code-map.md TODO#4). Excludes the
        # decoded data region >=0x29000 (element tables, factory
        # maps, data bank).
        0x1BC, 0x47A, 0x49A, 0xF8E0, 0x11688, 0x15108, 0x15124,
        0x15190, 0x15210, 0x16E34, 0x174FC, 0x1A038, 0x1A0C8,
        0x1A464, 0x1AE20, 0x1CD10, 0x1CF28, 0x1D21C, 0x1E608,
        0x1E890, 0x1F618, 0x21608, 0x21630, 0x2215C, 0x22AA0,
        0x22F9C, 0x250D0, 0x250F4, 0x26B32, 0x28DC4,
        # Coverage pass 3: lone remaining prologue candidate
        # (TBB scan: zero case targets in unresolved ranges).
        0xCB6,
        # Coverage pass 4: direct branch targets landing inside
        # unresolved ranges (verified real branch sites, incl. the
        # 0x0804C91C merge cascade and the 0x21Axx-0x22Fxx dispatch
        # cluster). Recovers fragment tails linear sweep missed.
        0x268, 0x27C, 0x284, 0x2AA, 0x2C8, 0x2DE, 0x304, 0x31C, 0x3B2, 0x3CA, 0x428, 0xCD8, 0xCF2, 0xD0C, 0xFAB8, 0xFAC8, 0xFB00, 0x14EE8, 0x14F00, 0x14F0C, 0x15058, 0x15068, 0x15096, 0x150A6, 0x150D8, 0x150E4, 0x150E8, 0x150EE, 0x150F2, 0x150F6, 0x15170, 0x15178, 0x15186, 0x151E4, 0x151F0, 0x151FE, 0x15520, 0x15530, 0x1555E, 0x1556E, 0x155A0, 0x155AC, 0x155B0, 0x155B6, 0x155BA, 0x155BE, 0x1733E, 0x17426, 0x174BE, 0x1AA7C, 0x1AAD4, 0x1AAD6, 0x1AB32, 0x1DE4C, 0x1DE4E, 0x1DEA6, 0x1DEA8, 0x1DF04, 0x1E1E0, 0x1E1E2, 0x1E23A, 0x1E23C, 0x1E298, 0x1E53C, 0x1E594, 0x1E596, 0x1E5F2, 0x2189C, 0x2191C, 0x21966, 0x2197E, 0x2198C, 0x2199E, 0x219B4, 0x219CA, 0x219CE, 0x219F6, 0x21A02, 0x21A06, 0x21A0A, 0x21A0E, 0x21A12, 0x21A16, 0x21A26, 0x21A3C, 0x21A40, 0x21A48, 0x21A4C, 0x21A50, 0x21A58, 0x21A60, 0x21AFA, 0x21AFE, 0x21B22, 0x21C0E, 0x21C12, 0x21D88, 0x22A9E, 0x22B64, 0x22B80, 0x22B9A, 0x22BA6, 0x22BE0, 0x22BEC, 0x22BF4, 0x22C1C, 0x22C22, 0x22C40, 0x22C4C, 0x22C50, 0x22C54, 0x22C68, 0x22C74, 0x22C76, 0x22C7E, 0x22C8A, 0x22C9C, 0x22CA2, 0x22CAC, 0x22CC6, 0x22CF8, 0x22D02, 0x22D08, 0x22D1C, 0x22D20, 0x22D3A, 0x22D60, 0x22D74, 0x22D78, 0x22D92, 0x22D96, 0x22DB2, 0x22DC4, 0x22DD8, 0x22DDE, 0x22E00, 0x22E1C, 0x22E3A, 0x22E54, 0x22E5A, 0x22E6E, 0x22E72, 0x22E86, 0x22E8C, 0x22E9E, 0x22ECA, 0x22EE2, 0x22EF6, 0x22F0E, 0x22F2E, 0x22F40, 0x22F4A, 0x22F62, 0x22F7A, 0x22F84, 0x22F96, 0x23CD0, 0x2430C, 0x2430E, 0x25B0C, 0x25B1C, 0x25B6E, 0x25B90, 0x25BCA, 0x25BEC, 0x25C54, 0x25C74, 0x270B6,
        # Coverage pass 5: final branch-target stragglers.
        0x1DF10, 0x1E2A4,
        # Coverage pass 6: pointer-table callback targets found by the
        # computed-blx audit — 29-entry ops table 0x0804CA70, widget
        # triple 0x08049174/4FC/784, image-head triple 0x0803000C,
        # tail ops tables 0x0805C060+/0x0805AF6C (.data fn ptr).
        0x198, 0x51F4, 0x5200, 0x520C, 0x1DE10, 0x1E1A4, 0x1E530, 0x2183C,
        0x21854, 0x21864, 0x21878, 0x2187C, 0x21AEC, 0x21B20, 0x21B30, 0x21B48,
        0x21B60, 0x21B78, 0x21B90, 0x21BA8, 0x21BC0, 0x21BD8, 0x21BF0, 0x21C08,
        0x21C3C, 0x21C54, 0x21C6C, 0x21C84, 0x21C9C, 0x21CB4, 0x21CCC, 0x21CE4,
        0x21CFC, 0x21D14, 0x21D20, 0x21D2C, 0x21D38, 0x21D44, 0x21D50, 0x21D5C,
        0x21D68, 0x21D74, 0x21D94, 0x21DA0, 0x21DAC, 0x21F98, 0x21FB8, 0x221D8,
        0x221E8, 0x221F8, 0x22208, 0x2222C, 0x2223C, 0x258F0],
}
PERIPHERAL_LO = 0x40000000
PERIPHERAL_HI = 0x60000000
FLASH_IF_LO = 0x40022000
FLASH_IF_HI = 0x40022100
FLASH_CONST_LO = 0x08000000
FLASH_CONST_HI = 0x08085000
FLASH_UNLOCK_KEYS = {0x45670123, 0xCDEF89AB}

# STM32L4 flash helper library entries. The boot and application carry copies of
# substantially the same library at different image offsets. Names are functional
# inference from control-register bit use, not vendor symbols.
FLASH_PRIMITIVES = {
    "boot_factory": {
        0x1C520: "flash_unlock",
        0x1C53C: "flash_lock",
        0x1C54C: "option_unlock",
        0x1C568: "option_lock",
        0x1C578: "flash_control_set_2000",
        0x1C588: "flash_error_flags_read",
        0x1C59C: "flash_status_clear",
        0x1C5A8: "flash_status_decode",
        0x1C5D0: "flash_wait_ready",
        0x1C5F4: "option_halfword_program",
        0x1C664: "flash_program_u32",
        0x1C6B4: "flash_erase_page",
        0x184FC: "boot_region_program",
    },
    "application": {
        0x24560: "flash_unlock",
        0x2457C: "flash_lock",
        0x2458C: "option_unlock",
        0x245A8: "option_lock",
        0x245B8: "flash_control_set_2000",
        0x245C8: "flash_error_flags_read",
        0x245DC: "flash_status_clear",
        0x245E8: "flash_status_decode",
        0x24610: "flash_wait_ready",
        0x24634: "option_halfword_program",
        0x246A4: "flash_program_u32",
        0x246F4: "flash_erase_page",
    },
}


def base_mnemonic(mnemonic):
    for suffix in (".w", ".n"):
        if mnemonic.endswith(suffix):
            return mnemonic[:-len(suffix)]
    return mnemonic


def last_immediate(insn):
    values = [op.imm for op in insn.operands if op.type == CS_OP_IMM]
    return values[-1] if values else None


def operands_include_reg(insn, reg):
    if any(op.type == CS_OP_REG and op.reg == reg for op in insn.operands):
        return True
    # Capstone sometimes exposes writeback/register lists only through regs_read/regs_write.
    try:
        return reg in insn.regs_write or reg in insn.regs_read
    except Exception:
        return False


def insn_text(insn):
    return f"{insn.mnemonic} {insn.op_str}".strip()


class ImageAnalyzer:
    def __init__(self, context, image):
        self.context = context
        self.image = image
        self.cs = Cs(CS_ARCH_ARM, CS_MODE_THUMB | CS_MODE_MCLASS)
        self.cs.detail = True
        self.visited = set()
        self.instructions = {}
        self.functions = {}
        self.xrefs = []
        self.unresolved = []
        self.peripheral_accesses = {}
        self.flash_constants = {}
        self.flash_key_refs = []
        self.flows = []
        self.jump_tables = []
        self.max_instructions = 200000

    def add_function(self, off, reached_by):
        if off not in self.functions:
            self.functions[off] = {
                "entry_offset": off,
                "entry_address": self.image.offset_to_address(off),
                "name": f"fun_{self.image.id}_{off:x}",
                "reached_by": [],
                "end_offset": None,
                "boundary_confidence": "unknown",
                "analysis_status": "partial",
            }
        if reached_by not in self.functions[off]["reached_by"]:
            self.functions[off]["reached_by"].append(reached_by)

    def add_unresolved(self, kind, off, message, insn=None):
        row = {
            "kind": kind,
            "offset": off,
            "address": self.image.offset_to_address(off) if self.image.contains_offset(off) else None,
            "message": message,
            "confidence": "inferred",
        }
        if insn is not None:
            row["instruction"] = insn_text(insn)
        self.unresolved.append(row)

    def xref(self, insn, target, xref_type, confidence="strong", value=None, resolution=None):
        from_off = self.image.address_to_offset(insn.address)
        to_off = None
        if target is not None:
            to_off = self.image.maybe_address_to_offset(target)
        if resolution is None:
            resolution = "resolved" if to_off is not None else "external"
        row = {
            "image_id": self.image.id,
            "from_offset": from_off,
            "from_address": insn.address,
            "to_offset": to_off,
            "to_address": target,
            "type": xref_type,
            "instruction": insn_text(insn),
            "confidence": confidence,
            "resolution": resolution,
        }
        if value is not None:
            row["value"] = value
        self.xrefs.append(row)
        return row

    def note_value(self, value, source_kind, insn):
        if value is None:
            return
        off = self.image.address_to_offset(insn.address)
        if PERIPHERAL_LO <= value < PERIPHERAL_HI:
            key = (off, value, source_kind)
            self.peripheral_accesses[key] = {
                "image_id": self.image.id,
                "insn_offset": off,
                "insn_address": insn.address,
                "peripheral_address": value,
                "peripheral_name": self.peripheral_name(value),
                "access_type": "unknown",
                "source_kind": source_kind,
                "instruction": insn_text(insn),
                "confidence": "inferred",
            }
        if FLASH_CONST_LO <= value < FLASH_CONST_HI:
            key = (off, value, source_kind)
            self.flash_constants[key] = {
                "insn_offset": off,
                "insn_address": insn.address,
                "value": value,
                "source_kind": source_kind,
                "instruction": insn_text(insn),
            }
        if value in FLASH_UNLOCK_KEYS:
            self.flash_key_refs.append({
                "insn_offset": off,
                "insn_address": insn.address,
                "value": value,
                "source_kind": source_kind,
                "instruction": insn_text(insn),
            })

    def peripheral_name(self, address):
        for item in self.context.memory_map.get("peripheral_landmarks", []):
            base = parse_hex(item["address"])
            if base <= address < base + 0x400:
                return item["name"]
        if FLASH_IF_LO <= address < FLASH_IF_HI:
            return "FLASH_INTERFACE"
        return None

    def decode_one(self, off):
        if not self.image.contains_offset(off):
            return None
        addr = self.image.offset_to_address(off)
        data = self.image.data[off:min(self.image.size, off + 4)]
        rows = list(self.cs.disasm(data, addr, 1))
        return rows[0] if rows else None

    def insn_to_dict(self, insn):
        """Convert a Capstone instruction into the fwflow instruction dict format."""
        operands = []
        for op in insn.operands:
            if op.type == CS_OP_REG:
                operands.append((CS_OP_REG, self.cs.reg_name(op.reg), None, None, None))
            elif op.type == CS_OP_IMM:
                operands.append((CS_OP_IMM, op.imm, None, None, None))
            elif op.type == CS_OP_MEM:
                base = self.cs.reg_name(op.mem.base) if op.mem.base else None
                index = self.cs.reg_name(op.mem.index) if op.mem.index else None
                operands.append((CS_OP_MEM, None, base, index, op.mem.disp))
        return {
            "offset": insn.address,
            "mnemonic": insn.mnemonic.lower(),
            "operands": operands,
            "text": insn_text(insn),
        }

    def preceding_window(self, off, limit_bytes=64):
        """Decoded instructions before file offset `off`, ascending, as fwflow dicts."""
        addr = self.image.offset_to_address(off)
        rows = []
        for prev_off in sorted(self.instructions):
            if prev_off >= off:
                break
            if off - prev_off > limit_bytes:
                continue
            rows.append(self.insn_to_dict(self.instructions[prev_off]))
        if rows and rows[-1]["offset"] == addr:
            rows.pop()
        return rows

    def try_recover_jump_table(self, insn, off, owner):
        """Attempt tbb/tbh table recovery; queue case targets on success."""
        mem_ops = [op for op in insn.operands if op.type == CS_OP_MEM]
        if not mem_ops or not mem_ops[0].mem.index:
            return False
        index_reg = self.cs.reg_name(mem_ops[0].mem.index)
        preceding = self.preceding_window(off)
        bound = fwflow.find_index_bound(preceding, index_reg)
        if bound is None:
            return False
        count, bound_confidence = bound
        if count <= 0 or count > 512:
            return False
        result = fwflow.recover_jump_table(
            self.image.data, self.image.base, self.image.size,
            insn.address, insn.size, insn.mnemonic.lower() == "tbh", count,
        )
        if result["valid_count"] == 0:
            return False
        confidence = result["confidence"] if bound_confidence == "strong" else "inferred"
        table_start = result["table_offset"]
        table_end = table_start + result["table_size"]
        self.jump_tables.append({
            "branch_offset": off,
            "table_offset": table_start,
            "table_end": table_end,
            "index_reg": index_reg,
            "entry_count": count,
            "valid_count": result["valid_count"],
            "invalid_indices": result["invalid_indices"],
            "confidence": confidence,
        })
        for target in result["targets"]:
            row = self.xref(insn, target, "jump_table", confidence=confidence)
            self.queue_target(self.current_queue, target, owner, "jump_table")
            row["resolution"] = "resolved"
        if result["invalid_indices"]:
            self.add_unresolved(
                "jump_table_partial", off,
                f"table branch recovered with {len(result['invalid_indices'])} invalid of {count} entries",
                insn,
            )
        return True

    def queue_target(self, queue, target, owner, reached_by, as_function=False):
        target = normalize_thumb_target(target)
        off = self.image.maybe_address_to_offset(target)
        if off is None:
            return False
        if as_function:
            self.add_function(off, reached_by)
            owner = off
        if off not in self.visited:
            queue.append((off, owner, reached_by))
        return True

    def record_literal_refs(self, insn):
        for op in insn.operands:
            if op.type != CS_OP_MEM or op.mem.base != ARM_REG_PC:
                continue
            pc = (insn.address + 4) & ~2
            ea = pc + op.mem.disp
            value = None
            ea_off = self.image.maybe_address_to_offset(ea)
            if ea_off is not None and ea_off + 4 <= self.image.size:
                value = self.image.u32_offset(ea_off)
            self.xref(insn, ea, "literal", value=value)
            self.note_value(value, "literal", insn)

    def run_flow(self, start_off, owner, reached_by):
        off = start_off
        count = 0
        last_end = start_off
        while self.image.contains_offset(off) and off not in self.visited:
            if len(self.instructions) >= self.max_instructions:
                self.add_unresolved("analysis_limit", off, "global instruction limit reached")
                return
            insn = self.decode_one(off)
            if insn is None:
                self.add_unresolved("invalid_instruction", off, "Capstone could not decode instruction")
                return
            self.visited.add(off)
            self.instructions[off] = insn
            count += 1
            self.record_literal_refs(insn)

            mnemonic = insn.mnemonic.lower()
            base = base_mnemonic(mnemonic)
            imm = last_immediate(insn)
            fallthrough = off + insn.size
            last_end = fallthrough
            end_flow = False

            if CS_GRP_CALL in insn.groups and base in ("bl", "blx"):
                if imm is not None:
                    target = normalize_thumb_target(imm)
                    row = self.xref(insn, target, "call")
                    if not self.queue_target(self.current_queue, target, target and self.image.maybe_address_to_offset(target), "direct_call", True):
                        row["resolution"] = "external"
                        self.add_unresolved("external_call", off, f"call target {hex32(target)} outside image", insn)
                else:
                    self.xref(insn, None, "computed_call", confidence="inferred", resolution="unresolved")
                    self.add_unresolved("computed_call", off, "register/indirect call", insn)

            elif base in CONDITIONAL_BRANCHES and imm is not None:
                target = normalize_thumb_target(imm)
                row = self.xref(insn, target, "branch")
                if not self.queue_target(self.current_queue, target, owner, "conditional_branch"):
                    row["resolution"] = "external"
                    self.add_unresolved("external_branch", off, f"branch target {hex32(target)} outside image", insn)

            elif base == "b" and CS_GRP_JUMP in insn.groups and imm is not None:
                target = normalize_thumb_target(imm)
                row = self.xref(insn, target, "branch")
                if not self.queue_target(self.current_queue, target, owner, "unconditional_branch"):
                    row["resolution"] = "external"
                    self.add_unresolved("external_branch", off, f"branch target {hex32(target)} outside image", insn)
                end_flow = True

            elif base == "bx":
                regs = [op.reg for op in insn.operands if op.type == CS_OP_REG]
                if regs and regs[0] == ARM_REG_LR:
                    end_flow = True
                else:
                    self.xref(insn, None, "computed_branch", confidence="inferred", resolution="unresolved")
                    self.add_unresolved("computed_branch", off, "register/indirect branch", insn)
                    end_flow = True

            elif base in ("tbb", "tbh"):
                if not self.try_recover_jump_table(insn, off, owner):
                    self.xref(insn, None, "jump_table", confidence="inferred", resolution="unresolved")
                    self.add_unresolved("jump_table", off, "table branch requires table recovery", insn)
                end_flow = True

            elif base in ("pop", "ldm", "ldmia") and operands_include_reg(insn, ARM_REG_PC):
                end_flow = True

            if end_flow:
                break
            off = fallthrough
        self.flows.append({"start_offset": start_off, "owner": owner, "reached_by": reached_by, "instructions": count, "last_end_offset": last_end})

    def seed_vectors(self, queue):
        table = self.context.vector_tables["tables"].get(self.image.id, {})
        for entry in table.get("entries", []):
            if not entry.get("target_in_image"):
                continue
            target = parse_hex(entry["even_target"])
            off = self.image.maybe_address_to_offset(target)
            if off is None:
                continue
            role = entry.get("role", f"vector_{entry.get('index')}")
            self.add_function(off, f"vector:{role}")
            queue.append((off, off, f"vector:{role}"))

    def scan_movw_movt(self):
        rows = sorted(self.instructions.items())
        offsets = [off for off, _ in rows]
        for index, (off, insn) in enumerate(rows):
            if base_mnemonic(insn.mnemonic.lower()) != "movw" or len(insn.operands) < 2:
                continue
            if insn.operands[0].type != CS_OP_REG or insn.operands[1].type != CS_OP_IMM:
                continue
            reg = insn.operands[0].reg
            low = insn.operands[1].imm & 0xFFFF
            for next_off, candidate in rows[index + 1:]:
                if next_off - off > 40:
                    break
                if base_mnemonic(candidate.mnemonic.lower()) != "movt":
                    continue
                if len(candidate.operands) < 2 or candidate.operands[0].type != CS_OP_REG:
                    continue
                if candidate.operands[0].reg != reg or candidate.operands[1].type != CS_OP_IMM:
                    continue
                value = ((candidate.operands[1].imm & 0xFFFF) << 16) | low
                reg_name = self.cs.reg_name(reg)
                xref_row = {
                    "image_id": self.image.id,
                    "from_offset": off,
                    "from_address": self.image.offset_to_address(off),
                    "to_offset": self.image.maybe_address_to_offset(value),
                    "to_address": value,
                    "type": "constructed",
                    "instruction": f"movw/movt {reg_name}",
                    "confidence": "inferred",
                    "resolution": "resolved" if self.image.maybe_address_to_offset(value) is not None else "external",
                    "value": value,
                }
                self.xrefs.append(xref_row)
                self.note_value(value, "constructed", insn)
                break

    def scan_heuristic_bl(self):
        """Scan all aligned positions for direct BL encodings.

        This deliberately supplements recursive descent: useful command handlers
        may be reached through indirect dispatch or not yet recovered control
        flow. Such rows are marked resolution=heuristic rather than treated as
        proved reachable.
        """
        existing = {(x["from_offset"], x["to_offset"], x["type"]) for x in self.xrefs}
        for off in range(0, self.image.size - 3, 2):
            insn = self.decode_one(off)
            if insn is None or insn.mnemonic.lower() != "bl" or not insn.operands:
                continue
            imm = last_immediate(insn)
            if imm is None:
                continue
            target = normalize_thumb_target(imm)
            to_off = self.image.maybe_address_to_offset(target)
            if to_off is None or (off, to_off, "call") in existing:
                continue
            row = {
                "image_id": self.image.id,
                "from_offset": off,
                "from_address": self.image.offset_to_address(off),
                "to_offset": to_off,
                "to_address": target,
                "type": "call",
                "instruction": insn_text(insn),
                "confidence": "unknown",
                "resolution": "heuristic",
            }
            self.xrefs.append(row)
            existing.add((off, to_off, "call"))

    def scan_exact_pointers(self):
        for off in range(0, self.image.size - 3, 4):
            value = self.image.u32_offset(off)
            target_off = self.image.maybe_address_to_offset(value)
            if target_off is None:
                continue
            self.xrefs.append({
                "image_id": self.image.id,
                "from_offset": off,
                "from_address": self.image.offset_to_address(off),
                "to_offset": target_off,
                "to_address": normalize_thumb_target(value),
                "type": "pointer",
                "instruction": None,
                "confidence": "unknown",
                "resolution": "resolved",
                "value": value,
            })

    def drain_queue(self):
        cursor = 0
        while cursor < len(self.current_queue):
            off, owner, reached_by = self.current_queue[cursor]
            cursor += 1
            if off in self.visited or not self.image.contains_offset(off):
                continue
            self.run_flow(off, owner, reached_by)

    def resolve_indirect_calls(self):
        """Fixpoint pass resolving `blx reg` computed calls via backward dataflow.

        Statically resolvable targets are queued as functions; RAM-structure
        loads are reclassified as runtime callbacks so they stop counting as
        opaque unresolved control flow.
        """
        for _round in range(4):
            changed = False
            remaining = []
            for row in self.unresolved:
                if row["kind"] != "computed_call":
                    remaining.append(row)
                    continue
                off = row["offset"]
                insn = self.instructions.get(off) or self.decode_one(off)
                if insn is None:
                    remaining.append(row)
                    continue
                regs = [op.reg for op in insn.operands if op.type == CS_OP_REG]
                if not regs:
                    remaining.append(row)
                    continue
                reg_name = self.cs.reg_name(regs[0])
                preceding = self.preceding_window(off)
                result = fwflow.classify_blx(preceding, reg_name, normalize_thumb_target)
                if result is None:
                    remaining.append(row)
                    continue
                kind = result["kind"]
                if kind == "runtime_callback":
                    row["kind"] = "runtime_callback"
                    row["message"] = (
                        f"runtime-registered callback: ldr {reg_name}, "
                        f"[{result['base_reg']}, #{result['disp']}] — target written into RAM structure"
                    )
                    remaining.append(row)
                    changed = True
                    continue
                target = None
                if kind == "constructed":
                    target = result["value"]
                elif kind == "literal":
                    lit_off = self.image.maybe_address_to_offset(result["literal_addr"])
                    if lit_off is not None and lit_off + 4 <= self.image.size:
                        target = normalize_thumb_target(self.image.u32_offset(lit_off))
                if target is not None and self.image.maybe_address_to_offset(target) is not None:
                    xrow = self.xref(insn, target, "call", confidence=result["confidence"], resolution="resolved")
                    xrow["instruction"] = insn_text(insn)
                    self.queue_target(self.current_queue, target, self.image.maybe_address_to_offset(target), "indirect_call_resolved", True)
                    changed = True
                else:
                    row["kind"] = "computed_call_classified"
                    row["message"] = f"indirect call source identified as {kind} but target is external/invalid"
                    remaining.append(row)
                    changed = True
            self.unresolved = remaining
            self.drain_queue()
            if not changed:
                break

    def infer_boundaries(self):
        """Populate end_offset/boundary_confidence from decoded flow extents.

        Flows are attributed to their owning function entry via `owner`.
        A function's extent is the union of its owned flows; tail branches
        (`b` to shared code) merge into the caller's extent, so extents are
        upper bounds — confidence stays "inferred". Functions with no owned
        flow fall back to the next function entry ("weak").
        """
        extents = {}
        for flow in self.flows:
            extents.setdefault(flow["owner"], []).append(flow["last_end_offset"])
        entries = sorted(self.functions)
        for index, entry in enumerate(entries):
            fn = self.functions[entry]
            owned = extents.get(entry)
            if owned:
                fn["end_offset"] = min(max(owned), self.image.size)
                fn["boundary_confidence"] = "inferred"
            else:
                nxt = entries[index + 1] if index + 1 < len(entries) else self.image.size
                fn["end_offset"] = min(nxt, self.image.size)
                fn["boundary_confidence"] = "weak"

    def analyze(self):
        self.current_queue = []
        self.seed_vectors(self.current_queue)
        for off in EXPLICIT_SEEDS.get(self.image.id, []):
            self.add_function(off, "explicit_seed")
            self.current_queue.append((off, off, "explicit_seed"))
        self.drain_queue()
        self.resolve_indirect_calls()
        self.scan_movw_movt()
        self.scan_heuristic_bl()
        self.scan_exact_pointers()
        self.infer_boundaries()
        return self.result()

    def classification_refs(self):
        """Reference inputs for gap byte classification."""
        literal_offsets = set()
        pointer_offsets = set()
        for x in self.xrefs:
            if x["type"] == "literal" and x["to_offset"] is not None:
                literal_offsets.add(x["to_offset"])
            if x["type"] == "pointer" and x["from_offset"] % 4 == 0:
                pointer_offsets.add(x["from_offset"])
        return {
            "literal_offsets": literal_offsets,
            "pointer_offsets": pointer_offsets,
            "table_ranges": [(t["table_offset"], t["table_end"]) for t in self.jump_tables],
            "image_base": self.image.base,
            "image_size": self.image.size,
        }

    def byte_coverage(self):
        intervals = []
        table = self.context.vector_tables["tables"].get(self.image.id, {})
        vector_len = parse_hex(table.get("byte_length", "0x0"))
        if vector_len:
            intervals.append({"start_offset": 0, "end_offset": min(vector_len, self.image.size), "class": "data", "confidence": "strong", "owner_symbol": "primary_vector_table"})
        for off, insn in sorted(self.instructions.items()):
            intervals.append({"start_offset": off, "end_offset": min(off + insn.size, self.image.size), "class": "code", "confidence": "strong", "owner_symbol": None})
        intervals.sort(key=lambda row: (row["start_offset"], row["end_offset"]))
        merged = []
        for row in intervals:
            if merged and row["class"] == merged[-1]["class"] and row["start_offset"] <= merged[-1]["end_offset"]:
                merged[-1]["end_offset"] = max(merged[-1]["end_offset"], row["end_offset"])
            elif not (merged and row["end_offset"] <= merged[-1]["end_offset"]):
                merged.append(dict(row))
        refs = self.classification_refs()
        output = []
        cursor = 0
        for row in merged:
            if cursor < row["start_offset"]:
                output.extend(self.gap_rows(cursor, row["start_offset"], refs))
            output.append(row)
            cursor = max(cursor, row["end_offset"])
        if cursor < self.image.size:
            output.extend(self.gap_rows(cursor, self.image.size, refs))
        return output

    def gap_rows(self, start, end, refs):
        if end <= start:
            return []
        rows = fwclassify.classify_gap(self.image.data, start, end, refs)
        for row in rows:
            row["owner_symbol"] = None
        return rows

    def coverage_summary(self, coverage):
        counts = defaultdict(int)
        for row in coverage:
            counts[row["class"]] += row["end_offset"] - row["start_offset"]
        return {
            "size": self.image.size,
            "decoded_instructions": len(self.instructions),
            "function_entries": len(self.functions),
            "code_bytes": counts["code"],
            "code_percent": round(counts["code"] * 100.0 / self.image.size, 2),
            "data_bytes": counts["data"],
            "table_bytes": counts["table"],
            "literal_bytes": counts["literal"],
            "pointer_data_bytes": counts["pointer_data"],
            "string_bytes": counts["string"],
            "padding_bytes": counts["padding"],
            "empty_bytes": counts["empty"],
            "unresolved_bytes": counts["unresolved"],
            "unresolved_percent": round(counts["unresolved"] * 100.0 / self.image.size, 2),
            "jump_tables": len(self.jump_tables),
            "xrefs": len(self.xrefs),
            "unresolved_items": len(self.unresolved),
        }

    def result(self):
        coverage = self.byte_coverage()
        return {
            "artifact": {
                "path": str(self.image.path.relative_to(self.context.repo_root)),
                "sha256": self.image.sha256,
                "size": self.image.size,
                "flash_base": self.image.base,
            },
            "functions": sorted(self.functions.values(), key=lambda row: row["entry_offset"]),
            "xrefs": sorted(self.xrefs, key=lambda row: (row["from_offset"], row["type"])),
            "byte_coverage": coverage,
            "peripheral_accesses": sorted(self.peripheral_accesses.values(), key=lambda row: (row["insn_offset"], row["peripheral_address"])),
            "flash_constants": sorted(self.flash_constants.values(), key=lambda row: (row["insn_offset"], row["value"])),
            "flash_key_refs": self.flash_key_refs,
            "unresolved": self.unresolved,
            "flows": self.flows,
            "jump_tables": self.jump_tables,
            "coverage_summary": self.coverage_summary(coverage),
        }


def write_sqlite(path, database):
    if Path(path).exists():
        Path(path).unlink()
    db = sqlite3.connect(path)
    try:
        cur = db.cursor()
        cur.execute("create table images (id text primary key, path text, sha256 text, size integer, flash_base integer)")
        cur.execute("create table functions (image_id text, entry_offset integer, entry_address integer, name text, end_offset integer, boundary_confidence text, reached_by text, analysis_status text)")
        cur.execute("create table xrefs (image_id text, from_offset integer, from_address integer, to_offset integer, to_address integer, type text, instruction text, confidence text, resolution text, value integer)")
        cur.execute("create table byte_coverage (image_id text, start_offset integer, end_offset integer, class text, owner_symbol_id integer, confidence text)")
        cur.execute("create table peripheral_accesses (image_id text, insn_offset integer, peripheral_address integer, peripheral_name text, access_type text, value integer, confidence text, instruction text)")
        cur.execute("create table unresolved (image_id text, offset integer, address integer, kind text, message text, instruction text, confidence text)")
        for image_id, image in database["images"].items():
            art = image["artifact"]
            cur.execute("insert into images values (?,?,?,?,?)", (image_id, art["path"], art["sha256"], art["size"], art["flash_base"]))
            for f in image["functions"]:
                cur.execute("insert into functions values (?,?,?,?,?,?,?,?)", (image_id, f["entry_offset"], f["entry_address"], f["name"], f["end_offset"], f["boundary_confidence"], json.dumps(f["reached_by"]), f["analysis_status"]))
            for x in image["xrefs"]:
                cur.execute("insert into xrefs values (?,?,?,?,?,?,?,?,?,?)", (image_id, x["from_offset"], x["from_address"], x["to_offset"], x["to_address"], x["type"], x["instruction"], x["confidence"], x["resolution"], x.get("value")))
            for c in image["byte_coverage"]:
                cur.execute("insert into byte_coverage values (?,?,?,?,?,?)", (image_id, c["start_offset"], c["end_offset"], c["class"], None, c["confidence"]))
            for p in image["peripheral_accesses"]:
                cur.execute("insert into peripheral_accesses values (?,?,?,?,?,?,?,?)", (image_id, p["insn_offset"], p["peripheral_address"], p["peripheral_name"], p["access_type"], p["peripheral_address"], p["confidence"], p["instruction"]))
            for u in image["unresolved"]:
                cur.execute("insert into unresolved values (?,?,?,?,?,?,?)", (image_id, u["offset"], u["address"], u["kind"], u["message"], u.get("instruction"), u["confidence"]))
        db.commit()
    finally:
        db.close()


def validate_relationships(repo_root, images):
    path = Path(repo_root) / "firmware" / "analysis" / "regression-windows.json"
    if not path.exists():
        return []
    config = json.loads(path.read_text())
    results = []
    for rel in config.get("relationships", []):
        image_id = rel["image"]
        source = parse_hex(rel["from"])
        target = parse_hex(rel["to"])
        found = any(
            x["type"] == rel.get("type", "call") and x["from_offset"] == source and x["to_offset"] == target
            for x in images.get(image_id, {}).get("xrefs", [])
        )
        results.append({**rel, "status": "found" if found else "missing"})
    return results


def markdown_reports(out_dir, database):
    lines = ["# Firmware recursive-descent coverage report", ""]
    for image_id, image in database["images"].items():
        s = image["coverage_summary"]
        lines += [
            f"## {image_id}", "",
            f"- image size: `{s['size']}` bytes",
            f"- decoded instructions: `{s['decoded_instructions']}`",
            f"- function entries: `{s['function_entries']}`",
            f"- classified code: `{s['code_bytes']}` bytes ({s['code_percent']}%)",
            f"- vector/data bytes currently classified: `{s['data_bytes']}`",
            f"- jump-table bytes: `{s['table_bytes']}` across `{s['jump_tables']}` recovered tables",
            f"- literal-pool bytes: `{s['literal_bytes']}`",
            f"- pointer-data bytes: `{s['pointer_data_bytes']}`",
            f"- string bytes: `{s['string_bytes']}`",
            f"- alignment/padding bytes: `{s['padding_bytes']}`",
            f"- empty bytes: `{s['empty_bytes']}`",
            f"- unresolved bytes: `{s['unresolved_bytes']}` ({s['unresolved_percent']}%)",
            f"- xrefs: `{s['xrefs']}`",
            f"- unresolved control-flow items: `{s['unresolved_items']}`",
            "",
        ]
    rel = database.get("regression_relationships", [])
    if rel:
        lines += ["## Regression relationships", ""]
        for row in rel:
            lines.append(f"- `{row['status']}` {row['id']}: {row['image']} {row['from']} → {row['to']}")
        lines.append("")
    atomic_write_text(out_dir / "coverage-report.md", "\n".join(lines))

    lines = [
        "# Static flash-access candidate inventory", "",
        "This report is generated from literal and `movw`/`movt` constant recovery. It is a static candidate inventory, not semantic proof that each instruction writes flash.", "",
    ]
    for image_id, image in database["images"].items():
        lines += [f"## {image_id}", "", "### Flash primitive call sites", ""]
        primitives = FLASH_PRIMITIVES.get(image_id, {})
        primitive_rows = []
        for x in image["xrefs"]:
            if x["type"] == "call" and x["to_offset"] in primitives:
                primitive_rows.append(x)
        if primitive_rows:
            for x in sorted(primitive_rows, key=lambda row: (row["to_offset"], row["from_offset"])):
                state = "recursive" if x["resolution"] != "heuristic" else "heuristic-linear-scan"
                lines.append(f"- `{hex32(x['from_offset'])}` → `{hex32(x['to_offset'])}` {primitives[x['to_offset']]} ({state})")
        else:
            lines.append("- none recovered")
        lines += ["", "### Flash-interface peripheral constants", ""]
        rows = [p for p in image["peripheral_accesses"] if FLASH_IF_LO <= p["peripheral_address"] < FLASH_IF_HI]
        if rows:
            for p in rows:
                lines.append(f"- `{hex32(p['insn_offset'])}` `{p['instruction']}` → `{hex32(p['peripheral_address'])}` ({p['source_kind']})")
        else:
            lines.append("- none recovered")
        lines += ["", "### STM32 flash unlock-key constants", ""]
        if image["flash_key_refs"]:
            for row in image["flash_key_refs"]:
                lines.append(f"- `{hex32(row['insn_offset'])}` `{row['instruction']}` → `{hex32(row['value'])}`")
        else:
            lines.append("- none recovered")
        lines += ["", "### Flash-region constants", ""]
        rows = image["flash_constants"][:200]
        for row in rows:
            lines.append(f"- `{hex32(row['insn_offset'])}` `{row['instruction']}` → `{hex32(row['value'])}` ({row['source_kind']})")
        if len(image["flash_constants"]) > len(rows):
            lines.append(f"- ... {len(image['flash_constants']) - len(rows)} additional rows omitted; see analysis-db.json")
        lines.append("")
    atomic_write_text(out_dir / "flash-access-report.md", "\n".join(lines))

    lines = ["# Unresolved control-flow and external-reference report", ""]
    for image_id, image in database["images"].items():
        lines += [f"## {image_id}", ""]
        if not image["unresolved"]:
            lines.append("- none")
        for row in image["unresolved"][:300]:
            ins = f" `{row.get('instruction')}`" if row.get("instruction") else ""
            lines.append(f"- `{hex32(row['offset'])}` {row['kind']}: {row['message']}{ins}")
        if len(image["unresolved"]) > 300:
            lines.append(f"- ... {len(image['unresolved']) - 300} additional rows omitted; see analysis-db.json")
        lines.append("")
    atomic_write_text(out_dir / "unresolved-report.md", "\n".join(lines))


def rizin_symbols(database):
    output = {"schema_version": SCHEMA_VERSION, "images": {}}
    for image_id, image in database["images"].items():
        flags = []
        for function in image["functions"]:
            flags.append({
                "name": function["name"],
                "address": function["entry_address"],
                "kind": "function",
                "comment": "reached_by " + ",".join(function["reached_by"]),
            })
        output["images"][image_id] = {"flags": flags}
    return output


def analyze_command(args):
    repo = Path(args.repo_root).resolve()
    out_dir = Path(args.out_dir)
    if not out_dir.is_absolute():
        out_dir = repo / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    context = FirmwareContext.load(repo)
    images = {}
    for image_id in ("boot_factory", "application"):
        images[image_id] = ImageAnalyzer(context, context.images[image_id]).analyze()
    database = {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "fwanalyze.py recursive-descent analyzer",
        "images": images,
    }
    database["regression_relationships"] = validate_relationships(repo, images)
    atomic_write_text(out_dir / "analysis-db.json", json.dumps(database, indent=2) + "\n")
    write_sqlite(out_dir / "analysis-db.sqlite", database)
    atomic_write_text(out_dir / "rizin-symbols.json", json.dumps(rizin_symbols(database), indent=2) + "\n")
    markdown_reports(out_dir, database)
    for image_id, image in images.items():
        s = image["coverage_summary"]
        print(f"{image_id}: functions={s['function_entries']} instructions={s['decoded_instructions']} code={s['code_bytes']} ({s['code_percent']}%) xrefs={s['xrefs']} unresolved={s['unresolved_items']}")
    missing = [r for r in database["regression_relationships"] if r["status"] != "found"]
    print(f"regression relationships: {len(database['regression_relationships']) - len(missing)}/{len(database['regression_relationships'])} found")
    if missing:
        for row in missing:
            print(f"warning missing relationship {row['id']}", file=sys.stderr)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("analyze", help="run recursive-descent analysis")
    p.add_argument("repo_root")
    p.add_argument("--out-dir", default="firmware/analysis/generated")
    p.set_defaults(func=analyze_command)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
