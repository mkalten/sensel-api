#!/usr/bin/env python3
"""load_ghidra_db.py — load Ghidra headless TSV exports into ghidra-analysis.sqlite.

The Ghidra side (firmware/ghidra/tools/ExportGhidraDb.java) writes five TSV
files per image: <prefix>.{meta,functions,xrefs,strings,undefined}.tsv.
This script converts them into the ghidra_* tables of
firmware/analysis/generated/ghidra-analysis.sqlite — a SEPARATE database
from analysis-db.sqlite, which fwanalyze.py recreates from scratch on
every run. Cross-database queries use SQLite ATTACH.

Usage:
    python3 load_ghidra_db.py \
        --image application=/tmp/ghidra-db-app \
        --image boot_factory=/tmp/ghidra-db-boot
"""
from __future__ import annotations

import argparse
import csv
import sqlite3
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = REPO_ROOT / "firmware" / "analysis" / "generated" / "ghidra-analysis.sqlite"
VALID_IMAGES = {"application", "boot_factory"}

SCHEMA = """
DROP TABLE IF EXISTS ghidra_meta;
DROP TABLE IF EXISTS ghidra_functions;
DROP TABLE IF EXISTS ghidra_xrefs;
DROP TABLE IF EXISTS ghidra_strings;
DROP TABLE IF EXISTS ghidra_undefined;
CREATE TABLE ghidra_meta (
    image_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT,
    PRIMARY KEY (image_id, key));
CREATE TABLE ghidra_functions (
    image_id TEXT NOT NULL, entry_address INTEGER NOT NULL,
    entry_offset INTEGER NOT NULL, name TEXT,
    body_min_address INTEGER, body_max_address INTEGER,
    body_min_offset INTEGER, body_max_offset INTEGER,
    signature TEXT, is_external INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (image_id, entry_address));
CREATE TABLE ghidra_xrefs (
    image_id TEXT NOT NULL,
    from_address INTEGER NOT NULL, to_address INTEGER NOT NULL,
    from_offset INTEGER NOT NULL, to_offset INTEGER NOT NULL,
    ref_type TEXT, from_function_entry INTEGER,
    is_call INTEGER NOT NULL DEFAULT 0, is_jump INTEGER NOT NULL DEFAULT 0,
    is_data INTEGER NOT NULL DEFAULT 0, is_read INTEGER NOT NULL DEFAULT 0,
    is_write INTEGER NOT NULL DEFAULT 0);
CREATE TABLE ghidra_strings (
    image_id TEXT NOT NULL, address INTEGER NOT NULL, offset INTEGER NOT NULL,
    value TEXT NOT NULL, length INTEGER NOT NULL,
    PRIMARY KEY (image_id, address));
CREATE TABLE ghidra_undefined (
    image_id TEXT NOT NULL,
    start_address INTEGER NOT NULL, end_address INTEGER NOT NULL,
    start_offset INTEGER NOT NULL, end_offset INTEGER NOT NULL,
    size INTEGER NOT NULL);
CREATE INDEX idx_ghidra_xrefs_to ON ghidra_xrefs(image_id, to_address);
CREATE INDEX idx_ghidra_xrefs_fromfn ON ghidra_xrefs(image_id, from_function_entry);
CREATE INDEX idx_ghidra_functions_name ON ghidra_functions(image_id, name);
"""


def parse_int(value, base=16):
    """Parse a hex/decimal address string; None/'-' → None."""
    if value is None:
        return None
    value = value.strip()
    if not value or value == "-":
        return None
    try:
        return int(value, 0) if value.lower().startswith("0x") else int(value, base)
    except ValueError:
        return None


def read_tsv(path):
    """Yield dict rows from a headered TSV; warn+skip malformed rows."""
    skipped = 0
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            if None in row or any(v is None for v in row.values()):
                skipped += 1
                continue
            yield row
    if skipped:
        print(f"warning: {path}: skipped {skipped} malformed rows", file=sys.stderr)


def load_image(conn, image_id, prefix):
    prefix = Path(prefix)
    meta_path = Path(str(prefix) + ".meta.tsv")
    if not meta_path.exists():
        sys.exit(f"error: missing {meta_path}")

    meta = {}
    with open(meta_path, encoding="utf-8") as fh:
        for line in fh:
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 2:
                meta[parts[0]] = parts[1]

    # image_base may be '0x...' (image_base_hex) or bare hex (image_base).
    base_raw = meta.get("image_base_hex") or meta.get("image_base") or "0"
    image_base = parse_int(base_raw, 16) or 0

    counts = {"functions": 0, "xrefs": 0, "strings": 0, "undefined": 0}
    cur = conn.cursor()

    for key, value in meta.items():
        cur.execute(
            "INSERT OR REPLACE INTO ghidra_meta VALUES (?,?,?)",
            (image_id, key, value),
        )
    cur.execute(
        "INSERT OR REPLACE INTO ghidra_meta VALUES (?,?,?)",
        (image_id, "image_base_int", str(image_base)),
    )

    funcs = []
    fpath = Path(str(prefix) + ".functions.tsv")
    for row in read_tsv(fpath):
        entry = parse_int(row.get("entry"))
        if entry is None:
            continue
        bmin, bmax = parse_int(row.get("body_min")), parse_int(row.get("body_max"))
        funcs.append((
            image_id, entry, entry - image_base, row.get("name") or "",
            bmin, bmax,
            (bmin - image_base) if bmin is not None else None,
            (bmax - image_base) if bmax is not None else None,
            row.get("signature") or None,
            int(row.get("is_external") or 0),
        ))
    cur.executemany(
        "INSERT OR REPLACE INTO ghidra_functions VALUES (?,?,?,?,?,?,?,?,?,?)", funcs)
    counts["functions"] = len(funcs)

    xrefs = []
    for row in read_tsv(Path(str(prefix) + ".xrefs.tsv")):
        frm, to = parse_int(row.get("from")), parse_int(row.get("to"))
        if frm is None or to is None:
            continue
        xrefs.append((
            image_id, frm, to, frm - image_base, to - image_base,
            row.get("ref_type") or "",
            parse_int(row.get("from_function")),
            int(row.get("is_call") or 0), int(row.get("is_jump") or 0),
            int(row.get("is_data") or 0), int(row.get("is_read") or 0),
            int(row.get("is_write") or 0),
        ))
    cur.executemany(
        "INSERT INTO ghidra_xrefs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", xrefs)
    counts["xrefs"] = len(xrefs)

    strs = []
    for row in read_tsv(Path(str(prefix) + ".strings.tsv")):
        addr = parse_int(row.get("addr"))
        if addr is None:
            continue
        value = row.get("value") or ""
        strs.append((image_id, addr, addr - image_base, value, len(value)))
    cur.executemany(
        "INSERT OR REPLACE INTO ghidra_strings VALUES (?,?,?,?,?)", strs)
    counts["strings"] = len(strs)

    undefs = []
    for row in read_tsv(Path(str(prefix) + ".undefined.tsv")):
        start, end = parse_int(row.get("start")), parse_int(row.get("end"))
        size = parse_int(row.get("size"), 10)
        if start is None or end is None or size is None:
            continue
        undefs.append((
            image_id, start, end,
            start - image_base, end - image_base, size,
        ))
    cur.executemany(
        "INSERT INTO ghidra_undefined VALUES (?,?,?,?,?,?)", undefs)
    counts["undefined"] = len(undefs)

    return counts


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--image", action="append", required=True,
                    metavar="IMAGE_ID=TSV_PREFIX",
                    help="e.g. application=/tmp/ghidra-db-app")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--dry-run", action="store_true",
                    help="parse and count rows without writing the DB")
    args = ap.parse_args()

    images = {}
    for spec in args.image:
        if "=" not in spec:
            sys.exit(f"error: --image must be IMAGE_ID=TSV_PREFIX, got {spec!r}")
        image_id, prefix = spec.split("=", 1)
        if image_id not in VALID_IMAGES:
            sys.exit(f"error: unknown image_id {image_id!r} "
                     f"(expected one of {sorted(VALID_IMAGES)})")
        images[image_id] = prefix

    db_path = Path(args.db)
    conn = sqlite3.connect(":memory:" if args.dry_run else str(db_path))
    try:
        conn.executescript(SCHEMA)
        for image_id, prefix in images.items():
            counts = load_image(conn, image_id, prefix)
            print(f"image={image_id} "
                  f"functions={counts['functions']} xrefs={counts['xrefs']} "
                  f"strings={counts['strings']} "
                  f"undefined_ranges={counts['undefined']}")
        if not args.dry_run:
            db_path.parent.mkdir(parents=True, exist_ok=True)
            conn.commit()
            print(f"wrote {db_path}")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
