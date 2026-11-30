#!/usr/bin/env python3
"""match_libs.py — fingerprint-match firmware decompiles against reference
library sources (newlib nano + STM32F30x StdPeriph) to propose symbol names.

No ARM toolchain required: scores on (a) shared callee names after alias
normalisation, (b) shared distinctive numeric/string literals, (c) body size
as a weak tiebreak. Output is a REVIEW QUEUE, not ground truth — every
proposal needs decompile QC before entering ghidra-names-*.txt.

Sources expected under firmware/vendor/:
  newlib/newlib/libc/{stdio,stdlib,string,reent}/  (nano-*.c + wrappers)
  inav/lib/main/STM32F3/Drivers/STM32F30x_StdPeriph_Driver/src/*.c

Usage:
    python3 match_libs.py [--top N] [--min-score S]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GHIDRA = REPO / "firmware" / "ghidra"
VENDOR = REPO / "firmware" / "vendor"
OUT = REPO / "firmware" / "analysis" / "generated" / "lib-match-proposals.txt"

NEWLIB_DIRS = [
    VENDOR / "newlib/newlib/libc/stdio",
    VENDOR / "newlib/newlib/libc/stdlib",
    VENDOR / "newlib/newlib/libc/string",
    VENDOR / "newlib/newlib/libc/reent",
]
STDPERIPH_DIR = (
    VENDOR / "inav/lib/main/STM32F3/Drivers/STM32F30x_StdPeriph_Driver/src"
)

# newlib internal symbol -> our curated firmware name (only where verified)
ALIAS = {
    "memcpy": "memcpy", "memmove": "memmove", "memset": "memset",
    "memcmp": "memcmp", "strlen": "strlen", "strcpy": "strcpy",
    "strncpy": "strncpy", "strcmp": "strcmp", "strncmp": "strncmp",
    "strcat": "strcat", "strchr": "strchr", "strrchr": "strrchr",
    "strstr": "strstr", "strspn": "strspn", "strcspn": "strcspn",
    "strpbrk": "strpbrk", "strtok": "strtok", "abs": "abs",
    "labs": "abs", "qsort": "qsort", "bsearch": "bsearch",
    "atoi": "atoi", "atol": "atol", "strtol": "strtol",
    "strtoul": "strtoul", "strtod": "strtod", "malloc": "malloc",
    "free": "free", "calloc": "calloc", "realloc": "realloc",
    "_malloc_r": "heap_alloc", "_free_r": "free",
    "_realloc_r": "realloc", "_calloc_r": "calloc",
    "_sbrk_r": "sbrk", "_dtoa_r": "dtoa", "dtoa": "dtoa",
    "_errno": "__errno", "__errno": "__errno",
    "_impure_ptr": "impure_ptr", "_GLOBAL_REENT": "impure_ptr",
    "_fputc_r": "fputc", "_putc_r": "putc", "putc": "putc",
    "fputc": "fputc", "putchar": "putchar", "puts": "puts",
    "_puts_r": "puts", "printf": "printf", "fprintf": "fprintf",
    "sprintf": "sprintf", "snprintf": "snprintf",
    "vfprintf": "vfprintf", "_svfprintf_r": "svfprintf",
    "_vfprintf_r": "vfprintf", "vfscanf": "vfscanf",
    "_svfscanf_r": "svfscanf", "_vfscanf_r": "vfscanf",
    "scanf": "scanf", "sscanf": "sscanf", "fscanf": "fscanf",
    "ungetc": "ungetc", "_ungetc_r": "ungetc",
    "fgetc": "fgetc", "_fgetc_r": "fgetc", "getc": "getc",
    "fgets": "fgets", "_fgets_r": "fgets",
    "fread": "fread", "_fread_r": "fread",
    "fwrite": "fwrite", "_fwrite_r": "fwrite",
    "fflush": "fflush", "_fflush_r": "fflush",
    "feof": "feof", "ferror": "ferror", "clearerr": "clearerr",
    "__sprint_r": "sprint", "__sfputc_r": "sfputc",
    "__sfputs_r": "sfputs", "__ssprint_r": "ssprint",
    "__ssputs_r": "ssputs", "_malloc_usable_size_r": "malloc_usable",
    "_malloc_stats_r": "malloc_stats", "mallopt": "mallopt",
    "abort": "abort", "exit": "exit", "atexit": "atexit",
    "__assert_func": "assert_func", "assert": "assert",
    "div": "div", "ldiv": "ldiv", "labs": "labs",
    "_Balloc": "balloc", "_Bfree": "bfree", "__localeconv_r": "localeconv",
    "__locale_mb_cur_max": "mb_cur_max", "__sinit": "sinit",
    "__sfp": "sfp", "__swhatbuf": "swhatbuf", "__swhatbuf_r": "swhatbuf",
    "__sread": "sread", "__srefill": "srefill", "__sungetc": "sungetc",
    "__sseek": "sseek", "__swrite": "swrite", "__sclose": "sclose",
    "_cleanup_r": "cleanup", "__smakebuf": "smakebuf",
    "__sflush_r": "sflush", "__swsetup_r": "swsetup",
    "_fwalk": "fwalk", "_fwalk_reent": "fwalk", "__sinit_lock": "sinit_lock",
}

HEX_RE = re.compile(r"0x[0-9a-fA-F]+")
DEC_RE = re.compile(r"(?<![\w.])\d{3,}(?![\w.])")
STR_RE = re.compile(r'"([^"\\]{3,})"')
CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
FN_DEF_RE = re.compile(
    r"^(?:[A-Za-z_][\w\s\*]*?)\b([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{", re.M)

C_KEYWORDS = {
    "if", "for", "while", "switch", "return", "sizeof", "do", "else",
    "case", "goto", "typedef", "struct", "union", "enum", "static",
    "extern", "const", "volatile", "unsigned", "signed", "long", "short",
    "int", "char", "float", "double", "void", "register", "auto",
    "break", "continue", "default", "inline", "restrict",
}


def strip_comments_strings(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", " ", src, flags=re.S)
    src = re.sub(r"//[^\n]*", " ", src)
    return src


def literals(text: str):
    """Distinctive constants: hex literals (any) + decimals >= 100."""
    lits = set()
    for m in HEX_RE.finditer(text):
        v = int(m.group(0), 16)
        if v >= 0x10:
            lits.add(m.group(0).lower())
    for m in DEC_RE.finditer(text):
        lits.add(m.group(0))
    strs = {s for s in STR_RE.findall(text)}
    return lits, strs


def calls_in(text: str):
    return {
        c for c in CALL_RE.findall(text)
        if c not in C_KEYWORDS and not c.startswith("__func__")
    }


def norm_name(n: str) -> str:
    n = n.strip().lstrip("_").lower()
    if n.endswith("_r"):
        n = n[:-2]
    return ALIAS.get(n, n)


TABLE_ROW_RE = re.compile(r"^\s*(0x[0-9a-fA-F]+|\d+)\s*,")


def table_dominated(text: str) -> bool:
    """True when most lines are numeric table rows (charset maps, etc.)."""
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return True
    rows = sum(1 for l in lines if TABLE_ROW_RE.match(l) or l.strip() in "{}},")
    return rows > len(lines) * 0.5


def source_units():
    """Yield (unit_name, text) for every reference source file.

    StdPeriph: one unit per .c file (clean functions).
    newlib: one unit per .c file too — macro-generated variants are
    file-scoped anyway (nano-vfprintf*.c, nano-mallocr.c, dtoa.c...).
    """
    units = []
    for d in NEWLIB_DIRS:
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.c")):
            t = p.read_text(errors="replace")
            if table_dominated(t):
                continue
            units.append((f"newlib/{p.name}", t))
    if STDPERIPH_DIR.is_dir():
        for p in sorted(STDPERIPH_DIR.glob("*.c")):
            units.append((f"spl/{p.name}", p.read_text(errors="replace")))
    return units


def fw_functions():
    """Yield (addr, name, calls:set, lits:set, strs:set, size) per decompile."""
    for tree in ("app", "boot"):
        root = GHIDRA / tree
        if not root.is_dir():
            continue
        for p in sorted(root.rglob("*.c")):
            text = p.read_text(errors="replace")
            head = text[:2000]
            m = re.search(r"//\s*(\w+)\s+@\s+0x([0-9a-fA-F]+)", head)
            if not m:
                continue
            name = m.group(1)
            cm = re.search(r"//\s*calls:\s*([^\n]*)", head)
            calls = set()
            if cm:
                calls = {c.strip() for c in cm.group(1).split(",") if c.strip()}
            body = text[text.find("{"):]
            body_nc = strip_comments_strings(body)
            lits, strs = literals(body_nc)
            # size proxy: non-comment char count / 4 ~ instruction-ish bulk
            size = len(re.sub(r"\s+", "", body_nc)) // 4
            yield (m.group(2).lower(), name, tree, calls, lits, strs, size)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=3)
    ap.add_argument("--min-score", type=float, default=3.0)
    args = ap.parse_args()

    units = []
    for uname, text in source_units():
        nc = strip_comments_strings(text)
        calls = {norm_name(c) for c in calls_in(nc)}
        lits, strs = literals(nc)
        # pure data tables (charset maps etc.) have no calls and produce
        # literal-collision noise — skip them entirely
        if not calls and not FN_DEF_RE.search(nc):
            continue
        units.append({
            "name": uname, "calls": calls, "lits": lits, "strs": strs,
            "size": len(re.sub(r"\s+", "", nc)) // 4,
        })
    # inverse-document-frequency for literals AND calls: constants and
    # callees that appear in many units (0x10, memset, memcpy) carry
    # little signal
    from collections import Counter
    df = Counter()
    cdf = Counter()
    for u in units:
        for lit in u["lits"]:
            df[lit] += 1
        for c in u["calls"]:
            cdf[c] += 1
    n_units = max(len(units), 1)
    for u in units:
        u["lit_w"] = {l: 1.0 / (1.0 + df[l] / n_units * 20.0)
                      for l in u["lits"]}
        u["call_w"] = {c: 1.0 / (1.0 + cdf[c] / n_units * 20.0)
                       for c in u["calls"]}
    print(f"source units: {len(units)}", file=sys.stderr)

    rows = []
    for addr, name, tree, calls, lits, strs, size in fw_functions():
        if not (name.startswith("fn_") or name.startswith("FUN_")
                or name.startswith("caseD_")):
            continue
        # firmware calls are our curated names — normalise both sides
        fcalls = {norm_name(c) for c in calls}
        best = []
        for u in units:
            shared_c = fcalls & u["calls"]
            shared_l = lits & u["lits"]
            shared_s = strs & u["strs"]
            # require non-trivial evidence: a shared callee, a shared
            # string, or >=5 shared literals (single small constants are
            # coincidence, not fingerprint)
            if not (shared_c or shared_s or len(shared_l) >= 5):
                continue
            lit_score = sum(u["lit_w"].get(l, 0.5) for l in shared_l)
            call_score = sum(u["call_w"].get(c, 0.3) for c in shared_c)
            score = (12 * call_score + 3 * lit_score
                     + 8 * len(shared_s))
            # weak size tiebreak: penalise >4x or <0.25x
            if u["size"] > 0:
                r = size / u["size"]
                if r > 4 or r < 0.2:
                    score *= 0.5
            best.append((score, u["name"], shared_c, shared_l, shared_s))
        best.sort(reverse=True)
        if best and best[0][0] >= args.min_score:
            rows.append((addr, name, tree, best[: args.top]))

    rows.sort(key=lambda r: -r[3][0][0])
    with open(OUT, "w") as f:
        f.write("# lib-match proposals — REVIEW QUEUE, QC before naming\n")
        f.write("# cols: addr name tree | score srcunit shared_calls shared_lits shared_strs\n")
        for addr, name, tree, cands in rows:
            f.write(f"\n0x{addr} {name} [{tree}]\n")
            for score, uname, sc, sl, ss in cands:
                f.write(f"  {score:6.1f} {uname}\n")
                if sc:
                    f.write(f"        calls: {','.join(sorted(sc)[:12])}\n")
                if sl:
                    f.write(f"        lits:  {','.join(sorted(sl)[:10])}\n")
                if ss:
                    f.write(f"        strs:  {','.join(sorted(ss)[:6])}\n")
    print(f"proposals for {len(rows)} functions -> {OUT}", file=sys.stderr)


if __name__ == "__main__":
    main()
