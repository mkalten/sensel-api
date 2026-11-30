# sensel-app-il

Offline IL inspection for the official SenselApp's `Assembly-CSharp.dll`
(verified against the April 2019 Unity/Mono build, v0.19.32). It combines
type/method/field/string/RVA browsing with method-body disassembly and
call-site scanning, using `dnfile` + `dncil`.

This is the permanent version of the throwaway `/tmp` IL dumper used for
the [`../../sensel-docs/app.md`](../../sensel-docs/app.md) analysis.

## Dependencies

```sh
python3 -m pip install dnfile dncil
```

Tested with `dnfile 0.18.0` and `dncil 1.0.2`.

## Usage

```sh
python3 sensel-app-il.py [--dll PATH] <command> [args]
```

`--dll` defaults to `SENSEL_APP_DLL` or the installed app path:

```text
/Applications/SenselApp.app/Contents/Resources/Data/Managed/Assembly-CSharp.dll
```

## Commands

| command | what it does |
|---|---|
| `types [substring] [--namespace NS]` | List TypeDefs with method/field counts. |
| `methods [substring] [--type SUBSTR] [--limit N]` | List MethodDefs as `Type::Method rva=0x...`. |
| `fields [substring] [--type SUBSTR] [--limit N]` | List Fields, including `FieldRVA` data addresses when present. |
| `disasm <substring> [--type SUBSTR] [--max-insns N] [--limit N]` | Disassemble matching method bodies with resolved metadata tokens, strings, and call targets. |
| `calls <substring> [--opcode OP[,OP...]] [--caller SUBSTR] [--limit N]` | Scan all method bodies for instructions whose resolved operand contains `substring`. |
| `strings [substring] [--limit N]` | Enumerate the `#US` user-string heap as metadata tokens + decoded UTF-16 strings. |
| `rva <address> [length]` | Hex/ASCII dump of bytes at a metadata RVA (decimal or `0x` hex). |
| `token <0x...>` | Resolve a metadata token (`TypeRef`, `TypeDef`, `Field`, `MethodDef`, `MemberRef`, `TypeSpec`, `MethodSpec`, `StandAloneSig`, `UserString`). |

## Examples

```sh
# Find the overlay/map implementation
python3 sensel-app-il.py types SenselAppDevices
python3 sensel-app-il.py methods ReadMap --type SenselAppDevices
python3 sensel-app-il.py disasm ReadMap --type SenselAppDevices --max-insns 120

# Trace every call site of the variable-size register write primitive
python3 sensel-app-il.py calls WriteRegisterVS --opcode call,callvirt

# Inspect user-facing strings and a FieldRVA blob
python3 sensel-app-il.py strings Morph --limit 40
python3 sensel-app-il.py fields '<PrivateImplementationDetails>'
python3 sensel-app-il.py rva 0xaa000 96
```

Notes:

- `disasm` prints IL offsets and resolved operands; it is not a full C#
  decompiler, but it is enough to trace register reads/writes, string
  constants, and call targets.
- `calls` resolves `Token` operands only; immediate operands are skipped.
- `#US` token RIDs are heap byte offsets, so `strings` prints tokens as
  `0x70000000 | offset`.
