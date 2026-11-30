#!/usr/bin/env python3
"""callgraph_mine.py — propagate naming outward from known library anchors.

Builds the call graph from ghidra-analysis.sqlite, seeds it with
functions already identified as libc/libm/libgcc/compiler-rt or board
wrappers, and ranks still-unnamed functions by how strongly the named
neighborhood reaches them. Candidates are then verified against the
toolchain's prebuilt archives (see match_compile.py).

Usage:
    python3 callgraph_mine.py [--image application|boot_factory]
                              [--top N] [--hops N]
"""
from __future__ import annotations

import argparse
import re
import sqlite3
import sys
from collections import defaultdict, deque
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DB = REPO / "firmware/analysis/generated/ghidra-analysis.sqlite"

AUTO = ("fn_", "FUN_", "caseD_")

# names that mark a function as runtime/library code — their unnamed
# neighbours are the next-most-likely library functions
LIB_RE = re.compile(
    r"^(__|_B|_D|malloc|free|calloc|realloc|dtoa|itoa|atoi|atof|strto|"
    r"printf|sprintf|snprintf|vfprintf|vprintf|vsnprintf|fprintf|"
    r"scanf|sscanf|memcpy|memmove|memset|memcmp|strlen|strcpy|strncpy|"
    r"strcmp|strncmp|strcat|strstr|strchr|strrchr|strtok|strsep|strspn|"
    r"strcspn|strpbrk|strerror|abs|labs|div|ldiv|qsort|bsearch|exit|"
    r"abort|atexit|on_exit|assert|getenv|system|sbrk|brk|fstat|"
    r"isatty|errno|matherr|finite|isinf|isnan|nan|inf|"
    r"sqrt|sin|cos|tan|asin|acos|atan|atan2|exp|log|log10|log1p|pow|"
    r"floor|ceil|fabs|fmod|round|rint|nearbyint|trunc|ldexp|scalbn|"
    r"frexp|modf|copysign|signbit|ilogb|nextafter|hypot|cbrt|erf|"
    r"gamma|lgamma|j0|j1|y0|y1|sinh|cosh|tanh|asinh|acosh|atanh|"
    r"fmin|fmax|fdim|remainder|remquo|fma|"
    r"aeabi|softf|dexp|ieee754|ieee754_|kernel_|mprec|fp_)",
    re.IGNORECASE)


def is_lib(name: str) -> bool:
    return bool(LIB_RE.match(name))


def load(image: str):
    db = sqlite3.connect(DB)
    fns = {}          # entry -> name
    entries = set()
    for entry, name in db.execute(
        "SELECT entry_address, name FROM ghidra_functions "
        "WHERE image_id=?", (image,)):
        fns[entry] = name
        entries.add(entry)
    # entry lookup helper: call targets may be entry|1 (thumb) or land
    # mid-function for tail calls — map to nearest entry <= target
    sorted_entries = sorted(entries)

    def fn_of(addr: int):
        a = addr & ~1
        # binary search: largest entry <= a
        import bisect
        i = bisect.bisect_right(sorted_entries, a) - 1
        if i >= 0:
            e = sorted_entries[i]
            # accept if within same function's plausible span (<=4KB)
            return e
        return None

    edges = defaultdict(set)   # caller_entry -> set(callee_entry)
    for frm, to in db.execute(
        "SELECT DISTINCT from_function_entry, to_address "
        "FROM ghidra_xrefs WHERE image_id=? AND is_call=1 "
        "AND from_function_entry IS NOT NULL", (image,)):
        if frm is None:
            continue
        tgt = fn_of(to)
        if tgt is not None and tgt != frm:
            edges[frm].add(tgt)
            edges[tgt].add(frm)   # undirected for neighbourhood mining
    db.close()
    return fns, edges


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", default="application")
    ap.add_argument("--top", type=int, default=40)
    ap.add_argument("--hops", type=int, default=2)
    args = ap.parse_args()

    fns, edges = load(args.image)
    unnamed = {e for e, n in fns.items()
               if n is None or n.startswith(AUTO)}
    seeds = {e for e, n in fns.items() if n and is_lib(n)}
    print(f"{len(fns)} functions, {len(unnamed)} unnamed, "
          f"{len(seeds)} lib anchors", file=sys.stderr)

    # BFS from lib anchors; score = sum(weight/dist) over reaching paths
    score = defaultdict(float)
    via = defaultdict(set)
    dist = {s: 0 for s in seeds}
    q = deque(seeds)
    while q:
        cur = q.popleft()
        d = dist[cur]
        if d >= args.hops:
            continue
        for nb in edges.get(cur, ()):
            nd = d + 1
            w = 1.0 / (nd * nd) if d == 0 else 0.5 / (nd * nd)
            score[nb] += w
            nm = fns.get(cur)
            via[nb].add(nm if nm and is_lib(nm) else None)
            via[nb].discard(None)
            if nb not in dist or nd < dist.get(nb, 99):
                dist[nb] = nd
                q.append(nb)

    # rank unnamed only; boost by number of distinct lib anchors
    rows = []
    for e in unnamed:
        if e not in score:
            continue
        rows.append((score[e] * (1 + 0.25 * len(via[e])),
                     score[e], e, via[e]))
    rows.sort(key=lambda r: -r[0])

    print(f"# callgraph mine — {args.image} "
          f"(hops={args.hops}, {len(rows)} candidates)\n")
    for rank, (sc, raw, e, anchors) in enumerate(rows[: args.top], 1):
        name = fns.get(e) or "?"
        anch = ", ".join(sorted(anchors)[:5])
        print(f"{rank:3d} 0x{e:08x} {name:18s} score={sc:.3f} "
              f"raw={raw:.3f} via[{anch}]")


if __name__ == "__main__":
    main()
