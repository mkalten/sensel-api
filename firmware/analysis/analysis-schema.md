# Analysis database schema

This is the target schema for the function/xref database. The current implementation materializes a flattened subset (`images`, `functions`, `xrefs`, `byte_coverage`, `peripheral_accesses`, and `unresolved`) in both SQLite and JSON; the normalized `symbols`/`evidence` tables below remain the target model for future work. If both formats exist, SQLite is the query format and JSON the interchange/export format.

## Design principles

1. Every factual statement carries confidence and evidence.
2. Addresses are canonical integer values internally; hexadecimal is presentation only.
3. File offsets and absolute addresses are separate columns or namespaces, never overloaded.
4. Inference is allowed, but unresolved objects must remain representable.
5. The schema must support round-tripping labels/comments to rizin without requiring rizin.

## Core tables

### `images`

| column | type | notes |
|---|---|---|
| `id` | text primary key | `boot_factory`, `application` |
| `path` | text | artifact path |
| `sha256` | text | artifact digest |
| `size` | integer | bytes |
| `flash_base` | integer | absolute base |
| `vector_table_offset` | integer null | file offset when confirmed/strong |

### `memory_regions`

| column | type | notes |
|---|---|---|
| `id` | text primary key | stable region name |
| `space` | text | `flash`, `sram`, `system`, `peripheral`, `logical_window` |
| `base` | integer | inclusive base |
| `end_exclusive` | integer null | exclusive end when bounded |
| `access` | text null | `rx`, `rw`, `ro`, `unknown` |
| `source` | text | artifact/interface/inference source |
| `confidence` | text | controlled vocabulary |
| `notes` | text | free text |

### `symbols`

| column | type | notes |
|---|---|---|
| `id` | integer primary key | database-local id |
| `image_id` | text null | null for absolute memory/system symbols |
| `address` | integer null | absolute address when applicable |
| `file_offset` | integer null | image-local offset when applicable |
| `name` | text | canonical stable name |
| `kind` | text | `function`, `data`, `table`, `string`, `peripheral`, `ram`, `register`, `unknown` |
| `size` | integer null | bytes when known |
| `confidence` | text | controlled vocabulary |
| `source` | text | `auto`, `manual`, `import`, `rizin`, `journal` |
| `comment` | text | free text |

Unique index on `(image_id, file_offset, kind)` where `file_offset` is non-null; unique index on `(address, kind)` where address is non-null.

### `symbol_aliases`

| column | type | notes |
|---|---|---|
| `symbol_id` | integer | references `symbols` |
| `alias` | text | alternate/generated/semantic name |
| `source` | text | who introduced it |

### `xrefs`

| column | type | notes |
|---|---|---|
| `id` | integer primary key | |
| `image_id` | text | source image |
| `from_offset` | integer | source file offset |
| `from_address` | integer | source absolute address |
| `to_offset` | integer null | target file offset if inside same image |
| `to_address` | integer null | absolute target when known |
| `type` | text | `call`, `branch`, `tail_call`, `read`, `write`, `literal`, `pointer`, `constructed`, `jump_table`, `computed` |
| `instruction` | text | mnemonic/text evidence |
| `confidence` | text | controlled vocabulary |
| `resolution` | text | `resolved`, `external`, `unresolved`, `heuristic`, `false_positive` |

### `functions`

| column | type | notes |
|---|---|---|
| `symbol_id` | integer primary key | references the function symbol |
| `entry_offset` | integer | image-local entry offset |
| `end_offset` | integer null | exclusive end when known |
| `boundary_confidence` | text | controlled vocabulary |
| `frame_type` | text null | optional stack-frame classification |
| `calling_convention` | text null | usually inferred AAPCS |
| `reached_by` | text | seed/call/vector/table/linear-sweep/manual |
| `analysis_status` | text | `unexamined`, `partial`, `understood`, `rejected` |

### `byte_coverage`

| column | type | notes |
|---|---|---|
| `image_id` | text | |
| `start_offset` | integer | inclusive |
| `end_offset` | integer | exclusive |
| `class` | text | `code`, `literal`, `table`, `string`, `pointer_data`, `padding`, `empty`, `data`, `unresolved` (byte-classification vocabulary) |
| `owner_symbol_id` | integer null | owning function/data object |
| `confidence` | text | controlled vocabulary |

### `peripheral_accesses`

| column | type | notes |
|---|---|---|
| `id` | integer primary key | |
| `image_id` | text | |
| `function_symbol_id` | integer null | |
| `insn_offset` | integer | file offset |
| `peripheral_address` | integer | absolute peripheral/base/register address |
| `peripheral_name` | text null | resolved name if known |
| `access_type` | text | `read`, `write`, `modify`, `unknown` |
| `value` | integer null | immediate/value when statically known |
| `confidence` | text | controlled vocabulary |

### `evidence`

| column | type | notes |
|---|---|---|
| `id` | integer primary key | |
| `subject_table` | text | table being evidenced |
| `subject_id` | integer/text | row identifier |
| `type` | text | controlled evidence vocabulary |
| `reference` | text | offset/address/document/test reference |
| `excerpt` | text null | concise disassembly/byte/text excerpt |
| `notes` | text | free text |

### `journal_entries`

| column | type | notes |
|---|---|---|
| `id` | text primary key | stable slug |
| `date` | text | ISO date |
| `title` | text | |
| `status` | text | `current`, `open`, `superseded`, `rejected` |
| `confidence` | text | controlled vocabulary |
| `summary` | text | |
| `supersedes` | text null | previous journal id |

## Required reports

The analyzer should be able to generate:

- byte coverage summary per image;
- unresolved indirect-call list;
- unresolved external-reference list;
- flash write/erase target inventory;
- peripheral-access inventory;
- symbols/xrefs export for rizin import;
- rizin flag/comment/function annotation export for round-tripping interactive analysis.

## Non-goals

- No complete basic-block model yet.
- No type system or decompiler output representation yet.
- No automatic semantic naming without evidence.
