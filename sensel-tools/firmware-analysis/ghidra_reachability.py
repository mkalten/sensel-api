#!/usr/bin/env python3
"""ghidra_reachability.py — BFS over ghidra-analysis.sqlite xrefs.

Roots: isr_* functions + reset/init entry + every function entry that
is the target of a data xref (callback/vector tables).
Edges: call + jump xrefs between functions in the same image.

Writes firmware/analysis/generated/reachability-{app,boot}.txt
"""
import bisect
import sqlite3
import sys
from collections import deque
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DB = REPO / "firmware" / "analysis" / "generated" / "ghidra-analysis.sqlite"
OUT = REPO / "firmware" / "analysis" / "generated"

IMAGES = {
    "application": "app",
    "boot_factory": "boot",
}


def reachability(con, image_id):
    fns = {
        r[0]: r[1]
        for r in con.execute(
            "SELECT entry_address, name FROM ghidra_functions WHERE image_id=?",
            (image_id,),
        )
    }
    # map any address to its containing function: greatest entry <= addr.
    # xref to_address is often a mid-body target (tail blocks, switch cases)
    # and function bodies can be disjoint, so entry-equality alone misses edges.
    entries = sorted(fns)

    def owner(addr):
        if addr is None:
            return None
        i = bisect.bisect_right(entries, addr) - 1
        return entries[i] if i >= 0 else None

    roots = set()
    for entry, name in fns.items():
        if name and (name.startswith("isr_") or name in (
            "reset_handler", "app_startup", "main_task", "main_loop",
        )):
            roots.add(entry)
    # data-referenced code (callback tables, vector tables)
    for (to_addr,) in con.execute(
        "SELECT DISTINCT to_address FROM ghidra_xrefs "
        "WHERE image_id=? AND is_data=1 AND to_address IS NOT NULL",
        (image_id,),
    ):
        o = owner(to_addr)
        if o in fns:
            roots.add(o)

    # adjacency between containing functions
    adj = {}
    for frm, to in con.execute(
        "SELECT DISTINCT from_function_entry, to_address FROM ghidra_xrefs "
        "WHERE image_id=? AND (is_call=1 OR is_jump=1)",
        (image_id,),
    ):
        src, dst = owner(frm), owner(to)
        if src in fns and dst in fns and src != dst:
            adj.setdefault(src, set()).add(dst)

    seen = set(roots)
    q = deque(roots)
    while q:
        cur = q.popleft()
        for nxt in adj.get(cur, ()):
            if nxt not in seen:
                seen.add(nxt)
                q.append(nxt)
    dead = sorted(set(fns) - seen)
    return fns, roots, seen, dead


def main():
    con = sqlite3.connect(DB)
    for image_id, tag in IMAGES.items():
        fns, roots, seen, dead = reachability(con, image_id)
        out = OUT / f"reachability-{tag}.txt"
        with open(out, "w") as fh:
            fh.write("# functions unreachable from ISR/init/callback-table roots\n")
            fh.write("# (heuristic: roots=isr_*+init+data-referenced entries; runtime-registered\n")
            fh.write("#  callbacks stored via computed addresses may be false positives)\n")
            for entry in dead:
                fh.write(f"0x{entry:08x} {fns[entry]}\n")
        print(f"{tag}: fns={len(fns)} roots={len(roots)} reachable={len(seen)} dead={len(dead)}")


if __name__ == "__main__":
    sys.exit(main())
