#!/usr/bin/env python3
"""Offline IL inspection for SenselApp's Assembly-CSharp.dll.

Requires dnfile and dncil:
    python3 -m pip install dnfile dncil

Examples:
    python3 sensel-app-il.py types Sensel
    python3 sensel-app-il.py methods ReadMap --type SenselAppMapper
    python3 sensel-app-il.py disasm ReadMap --type SenselAppMapper
    python3 sensel-app-il.py calls WriteRegisterVS --opcode call,callvirt
    python3 sensel-app-il.py strings Morph
"""

import argparse
import logging
import os
import sys

try:
    import dnfile
    from dncil.cil.body.reader import read_method_body_from_bytes
    from dncil.clr.token import Token
except ImportError:
    print("Missing required modules. Install them with:")
    print("  python3 -m pip install dnfile dncil")
    sys.exit(1)

logging.getLogger("dnfile").setLevel(logging.CRITICAL)

DEFAULT_DLL = os.environ.get(
    "SENSEL_APP_DLL",
    "/Applications/SenselApp.app/Contents/Resources/Data/Managed/Assembly-CSharp.dll",
)


def type_name(row):
    namespace = str(getattr(row, "TypeNamespace", "") or "")
    name = str(getattr(row, "TypeName", "") or getattr(row, "Name", "") or "")
    return f"{namespace}.{name}" if namespace else name or repr(row)


def clr_flags_value(flags):
    if isinstance(flags, int):
        return flags
    value = 0
    for enum_class in getattr(flags, "_masks", {}).values():
        for member in enum_class:
            if getattr(flags, member.name, False):
                value |= int(member.value)
                break
    for value_class in getattr(flags, "_flags", ()):
        for member in value_class:
            if getattr(flags, member.name, False):
                value |= int(member.value)
    return value


class SenselAppIL:
    def __init__(self, path):
        self.pe = dnfile.dnPE(path)
        self.md = self.pe.net.mdtables
        self.method_owner = {}
        self.field_owner = {}
        self.method_entries = []
        self.field_entries = []
        self.field_rva = {}
        self._bodies = {}
        self._build_indexes()

    def _build_indexes(self):
        for typedef in self.md.TypeDef.rows:
            owner = type_name(typedef)
            for item in getattr(typedef, "MethodList", None) or []:
                row = getattr(item, "row", None)
                if row is None:
                    continue
                self.method_owner[id(row)] = (owner, str(row.Name))
                self.method_entries.append((owner, row))
            for item in getattr(typedef, "FieldList", None) or []:
                row = getattr(item, "row", None)
                if row is None:
                    continue
                self.field_owner[id(row)] = (owner, str(row.Name))
                self.field_entries.append((owner, row))

        field_rva_table = getattr(self.md, "FieldRva", None)
        for item in getattr(field_rva_table, "rows", None) or []:
            field = getattr(item, "Field", None)
            row = getattr(field, "row", None)
            if row is not None:
                self.field_rva[id(row)] = item.Rva

    def iter_methods(self, pattern=None, type_filter=None):
        pat = pattern.lower() if pattern else ""
        typ = type_filter.lower() if type_filter else ""
        for owner, row in self.method_entries:
            full = f"{owner}::{row.Name}"
            if typ and typ not in owner.lower():
                continue
            if pat and pat not in full.lower():
                continue
            yield owner, row

    def iter_fields(self, pattern=None, type_filter=None):
        pat = pattern.lower() if pattern else ""
        typ = type_filter.lower() if type_filter else ""
        for owner, row in self.field_entries:
            full = f"{owner}::{row.Name}"
            if typ and typ not in owner.lower():
                continue
            if pat and pat not in full.lower():
                continue
            yield owner, row

    def _memberref(self, row):
        name = str(row.Name)
        parent_ref = getattr(row, "Class", None)
        parent = getattr(parent_ref, "row", None)
        if parent is None:
            return name

        parent_kind = type(parent).__name__
        if hasattr(parent, "TypeName"):
            parent_name = type_name(parent)
        elif parent_kind == "TypeSpecRow":
            parent_name = f"TypeSpec#{getattr(parent_ref, 'row_index', '?')}"
        elif id(parent) in self.method_owner:
            type_part, method_part = self.method_owner[id(parent)]
            parent_name = f"{type_part}::{method_part}"
        elif hasattr(parent, "Name"):
            parent_name = str(parent.Name)
        else:
            parent_name = f"{parent_kind}#{getattr(parent_ref, 'row_index', '?')}"
        return f"{parent_name}::{name}"

    def _methodspec_target(self, row):
        method_ref = getattr(row, "Method", None)
        method = getattr(method_ref, "row", None)
        if method is None:
            return f"table={getattr(method_ref, 'table', '?')} rid={getattr(method_ref, 'row_index', '?')}"

        kind = type(method).__name__
        if kind == "MemberRefRow":
            return self._memberref(method)
        if kind == "MethodDefRow":
            owner = self.method_owner.get(id(method))
            if owner:
                return f"{owner[0]}::{owner[1]}"
            return f"MethodDef#{getattr(method_ref, 'row_index', '?')}"
        return f"{kind}#{getattr(method_ref, 'row_index', '?')}"

    def resolve_token(self, token):
        if not isinstance(token, Token):
            return str(token)

        table = token.table
        rid = token.rid
        try:
            if table == 0x01:
                return type_name(self.md.TypeRef.rows[rid - 1])
            if table == 0x02:
                return type_name(self.md.TypeDef.rows[rid - 1])
            if table == 0x04:
                row = self.md.Field.rows[rid - 1]
                owner = self.field_owner.get(id(row))
                return f"{owner[0]}::{owner[1]}" if owner else f"field#{rid}"
            if table == 0x06:
                row = self.md.MethodDef.rows[rid - 1]
                owner = self.method_owner.get(id(row))
                return f"{owner[0]}::{owner[1]}" if owner else f"method#{rid}"
            if table == 0x0A:
                return self._memberref(self.md.MemberRef.rows[rid - 1])
            if table == 0x1B:
                return f"TypeSpec#{rid}"
            if table == 0x2B:
                row = self.md.MethodSpec.rows[rid - 1]
                return f"MethodSpec#{rid} -> {self._methodspec_target(row)}"
            if table == 0x11:
                return f"StandAloneSig#{rid}"
            if table == 0x70:
                item = self.pe.net.user_strings.get(rid)
                if item is not None and item.value is not None:
                    return repr(item.value)
                return f"UserString#{rid}"
        except Exception as exc:
            return f"token(0x{token.value:08x} err {exc})"
        return f"table=0x{table:x} rid={rid}"

    def resolve_operand(self, operand):
        if operand is None:
            return ""
        if isinstance(operand, Token):
            return self.resolve_token(operand)
        return str(operand)

    def method_body(self, row):
        key = id(row)
        if key in self._bodies:
            return self._bodies[key]

        rva = getattr(row, "Rva", 0) or 0
        body = None
        if rva:
            data = self.pe.get_data(rva, 0x20000) or b""
            try:
                body = read_method_body_from_bytes(data)
            except Exception:
                body = None
        self._bodies[key] = body
        return body

    def dump_method(self, owner, row, max_insns=None):
        name = str(row.Name)
        body = self.method_body(row)
        if body is None:
            print(f"// {owner}::{name} // no body or parse error rva=0x{getattr(row, 'Rva', 0):x}")
            return

        locals_token = getattr(body, "local_var_sig_tok", None)
        locals_text = self.resolve_token(locals_token) if locals_token else ""
        print(f"// {owner}::{name} rva=0x{row.Rva:x} insns={len(body.instructions)} locals={locals_text}")
        for index, ins in enumerate(body.instructions):
            if max_insns and index >= max_insns:
                print("...")
                break
            opcode = ins.opcode.name if ins.opcode else "?"
            operand = self.resolve_operand(ins.operand)
            print(f"{ins.offset:04x}: {opcode:<12} {operand}".rstrip())

    def cmd_types(self, args):
        pattern = args.substring.lower() if args.substring else ""
        namespace = args.namespace.lower() if args.namespace else ""
        for typedef in self.md.TypeDef.rows:
            name = type_name(typedef)
            if pattern and pattern not in name.lower():
                continue
            if namespace and namespace not in str(getattr(typedef, "TypeNamespace", "") or "").lower():
                continue
            print(f"{name} methods={len(typedef.MethodList)} fields={len(typedef.FieldList)}")

    def cmd_methods(self, args):
        count = 0
        for owner, row in self.iter_methods(args.substring, args.type):
            print(f"{owner}::{row.Name} rva=0x{row.Rva:x}")
            count += 1
            if args.limit and count >= args.limit:
                break

    def cmd_fields(self, args):
        count = 0
        for owner, row in self.iter_fields(args.substring, args.type):
            flags_text = f"0x{clr_flags_value(getattr(row, 'Flags', 0)):x}"
            rva = self.field_rva.get(id(row))
            rva_text = f" rva=0x{rva:x}" if rva else ""
            print(f"{owner}::{row.Name} flags={flags_text}{rva_text}")
            count += 1
            if args.limit and count >= args.limit:
                break

    def cmd_disasm(self, args):
        count = 0
        for owner, row in self.iter_methods(args.substring, args.type):
            self.dump_method(owner, row, args.max_insns)
            count += 1
            if args.limit and count >= args.limit:
                break

    def cmd_calls(self, args):
        pattern = args.substring.lower()
        caller_pattern = args.caller.lower() if args.caller else ""
        opcodes = {op.strip().lower() for op in args.opcode.split(",")} if args.opcode else None
        count = 0

        for owner, row in self.method_entries:
            caller = f"{owner}::{row.Name}"
            if caller_pattern and caller_pattern not in caller.lower():
                continue
            body = self.method_body(row)
            if body is None:
                continue
            for ins in body.instructions:
                opcode = ins.opcode.name if ins.opcode else "?"
                if opcodes is not None and opcode.lower() not in opcodes:
                    continue
                operand = ins.operand
                if not isinstance(operand, Token):
                    continue
                target = self.resolve_token(operand)
                if pattern not in target.lower():
                    continue
                print(f"{caller} rva=0x{row.Rva:x} offset=0x{ins.offset:04x} {opcode} -> {target}")
                count += 1
                if args.limit and count >= args.limit:
                    return

    def cmd_strings(self, args):
        heap = self.pe.net.user_strings
        pattern = args.substring.lower() if args.substring else ""
        offset = 1
        count = 0
        while offset < heap.sizeof():
            item = heap.get(offset)
            if item is None or not item.raw_size:
                break
            value = item.value
            if value is not None and (not pattern or pattern in value.lower()):
                print(f"0x{0x70000000 | offset:08x} {value!r}")
                count += 1
                if args.limit and count >= args.limit:
                    break
            offset += item.raw_size

    def cmd_rva(self, args):
        try:
            rva = int(args.address, 0)
        except ValueError:
            rva = int(args.address, 16)
        length = max(0, min(args.length or 64, 65536))
        data = self.pe.get_data(rva, length) or b""
        if not data:
            print(f"// no data at RVA 0x{rva:x}")
            return
        for base in range(0, len(data), 16):
            chunk = data[base:base + 16]
            hex_text = " ".join(f"{byte:02x}" for byte in chunk)
            ascii_text = "".join(chr(byte) if 32 <= byte < 127 else "." for byte in chunk)
            print(f"{rva + base:08x}  {hex_text:<47}  |{ascii_text}|")

    def cmd_token(self, args):
        try:
            value = int(args.token, 0)
        except ValueError:
            value = int(args.token, 16)
        print(self.resolve_token(Token(value)))


def parse_args():
    parser = argparse.ArgumentParser(
        description="Offline IL inspection for SenselApp's Assembly-CSharp.dll"
    )
    parser.add_argument("--dll", default=DEFAULT_DLL, help="path to Assembly-CSharp.dll")
    subparsers = parser.add_subparsers(dest="command", required=True)

    types = subparsers.add_parser("types", help="list TypeDefs")
    types.add_argument("substring", nargs="?")
    types.add_argument("--namespace", help="filter by namespace substring")

    methods = subparsers.add_parser("methods", help="list MethodDefs")
    methods.add_argument("substring", nargs="?")
    methods.add_argument("--type", help="filter by type substring")
    methods.add_argument("--limit", type=int)

    fields = subparsers.add_parser("fields", help="list Fields")
    fields.add_argument("substring", nargs="?")
    fields.add_argument("--type", help="filter by type substring")
    fields.add_argument("--limit", type=int)

    disasm = subparsers.add_parser("disasm", help="disassemble matching methods")
    disasm.add_argument("substring")
    disasm.add_argument("--type", help="filter by type substring")
    disasm.add_argument("--max-insns", type=int)
    disasm.add_argument("--limit", type=int)

    calls = subparsers.add_parser("calls", help="scan call/instruction sites")
    calls.add_argument("substring", help="substring to find in resolved operands")
    calls.add_argument("--opcode", help="comma-separated opcode filter")
    calls.add_argument("--caller", help="filter by caller substring")
    calls.add_argument("--limit", type=int)

    strings = subparsers.add_parser("strings", help="list #US user strings")
    strings.add_argument("substring", nargs="?")
    strings.add_argument("--limit", type=int)

    rva = subparsers.add_parser("rva", help="dump bytes at an RVA")
    rva.add_argument("address", help="RVA in decimal or hex")
    rva.add_argument("length", nargs="?", type=int, default=64)

    token = subparsers.add_parser("token", help="resolve a metadata token")
    token.add_argument("token", help="metadata token, e.g. 0x06000001")

    return parser.parse_args()


def main():
    args = parse_args()
    try:
        app = SenselAppIL(args.dll)
    except Exception as exc:
        print(f"Error loading DLL {args.dll}: {exc}")
        sys.exit(1)

    command = getattr(app, f"cmd_{args.command}", None)
    if command is None:
        print(f"unknown command: {args.command}")
        sys.exit(1)
    command(args)


if __name__ == "__main__":
    main()
