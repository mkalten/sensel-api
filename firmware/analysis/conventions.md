# Firmware-analysis conventions

## Confidence levels

Use these values exactly in machine-readable data:

| level | meaning |
|---|---|
| `confirmed` | directly established from bytes, disassembled instructions, metadata, or explicit hardware observation |
| `strong` | convergent static evidence; unlikely to be wrong but not exhaustively proven |
| `inferred` | plausible interpretation or working hypothesis requiring more validation |
| `unknown` | recognized gap, placeholder, or unresolved object |

Do not use `verified`, `high`, `medium`, `probable`, or ad hoc synonyms in new machine-readable data.

## Hypothesis status values

Use these statuses in the analysis journal:

| status | meaning |
|---|---|
| `current` | currently accepted explanation at the stated confidence level |
| `open` | unresolved question under investigation |
| `superseded` | formerly accepted or considered explanation replaced by newer evidence |
| `rejected` | tested and found false |

A correction should normally create a new journal entry and mark the older claim `superseded` or `rejected` rather than silently rewriting history.

## Evidence types

Use these evidence type strings where evidence is represented structurally:

| type | meaning |
|---|---|
| `bytes` | exact bytes/words present in an artifact |
| `instruction` | a specific disassembled instruction or instruction sequence |
| `xref` | a branch, call, pointer, literal-pool, or constructed-address reference |
| `metadata` | extraction/build metadata |
| `hardware` | direct observation on the physical device |
| `host-il` | evidence recovered from SenselApp IL analysis |
| `inference` | interpretation derived from other evidence |

Evidence references should use file offsets for image-local facts and absolute addresses for runtime/memory facts.

## Naming conventions

Use stable snake_case names. Do not encode uncertain interpretation into otherwise confirmed names.

### Functions

Initial automatic names:

```
fun_<image>_<file-offset-hex>
```

Examples: `fun_boot_12ddc`, `fun_app_d8d0`.

When a function is understood, add a semantic alias while preserving the original address-based name as an alias:

```
boot_chain_decision
app_write_validation_copy2
boot_aes_ecb_encrypt_blocks
```

### Data tables and constants

```
tab_<image>_<file-offset-hex>_<kind>
const_<image>_<file-offset-hex>_<kind>
```

Examples: `tab_boot_17ec_aes_te0`, `const_app_d910_validation_pair`.

### Memory and peripheral objects

```
mem_<name>
periph_<name>
preg_<peripheral>_<offset-or-name>
cmd_<hex>
```

Examples: `mem_sram`, `periph_flash_interface`, `preg_flash_interface_10`, `cmd_c4`.

`cmd_*` names are host-visible register commands. `preg_*` names are MCU peripheral registers. Keep these namespaces separate.

### Jump tables and function pointers

```
jt_<image>_<file-offset-hex>
fp_<image>_<file-offset-hex>_<role>
```

## Address formatting

- Use lowercase hexadecimal with `0x` in JSON and documentation.
- Flash addresses are absolute unless explicitly labeled file offsets.
- File offsets are lowercase hexadecimal and refer to the carved image unless another artifact is named.
- Thumb function pointers may be odd. Store both the raw pointer value and the even execution target when representing them structurally.

## Units and ranges

- Store byte sizes as decimal integers plus optional `*_hex` convenience fields.
- Store ranges as inclusive/exclusive pairs (`base`, `end_exclusive`) where possible.
- If an inclusive end already exists in documentation, preserve it explicitly as `end_inclusive` rather than mixing conventions.

## Separation of observation and interpretation

Machine-readable data should distinguish:

- physical/observed memory extent;
- logical interface windows;
- runtime RAM locations;
- inferred MCU memory layout.

A logical interface window is not proof of physical memory presence. In particular, interface sizes must not silently be treated as physical flash capacity.
