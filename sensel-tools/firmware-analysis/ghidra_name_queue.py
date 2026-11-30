#!/usr/bin/env python3
"""ghidra_name_queue.py — prioritized queue of unnamed REACHABLE functions.

Score = number of named caller/callee neighbors in the xref graph.
Reads ghidra-analysis.sqlite + reachability-{app,boot}.txt dead lists.
Writes generated/name-queue-{app,boot}.txt (top 40 per image).
"""
import sqlite3
from collections import defaultdict
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
DB = REPO / "firmware" / "analysis" / "generated" / "ghidra-analysis.sqlite"
OUT = REPO / "firmware" / "analysis" / "generated"
IMAGES = {"application": "app", "boot_factory": "boot"}
TOP = 40


def is_unnamed(name):
    return name.startswith("FUN_") or name.startswith("fn_")


def main():
    con = sqlite3.connect(DB)
    for image, tag in IMAGES.items():
        fns = dict(
            con.execute(
                "SELECT entry_address, name FROM ghidra_functions WHERE image_id=?",
                (image,),
            )
        )
        entries = sorted(fns)

        def owner(addr):
            # greatest entry <= addr
            import bisect
            i = bisect.bisect_right(entries, addr) - 1
            return entries[i] if i >= 0 else None

        edges = defaultdict(set)  # fn -> set of neighbor fn entries
        for frm, to, frm_fn in con.execute(
            "SELECT from_address, to_address, from_function_entry FROM ghidra_xrefs "
            "WHERE image_id=? AND (is_call=1 OR is_jump=1)",
            (image,),
        ):
            a = frm_fn if frm_fn in fns else owner(frm)
            b = owner(to)
            if a and b and a != b:
                edges[a].add(b)
                edges[b].add(a)

        dead = set()
        rfile = OUT / f"reachability-{tag}.txt"
        if rfile.exists():
            for line in rfile.read_text().splitlines():
                line = line.strip()
                if line.startswith("0x"):
                    dead.add(int(line.split()[0], 16))

        rows = []
        for entry, name in fns.items():
            if not is_unnamed(name) or entry in dead:
                continue
            nb = sorted(n for n in edges.get(entry, ()) if n in fns and not is_unnamed(fns[n]))
            rows.append((len(nb), entry, name, sorted({fns[n] for n in nb})))
        rows.sort(reverse=True)
        lines = [
            f"# prioritized unnamed REACHABLE functions — {tag}",
            "# score=named neighbors; unreachable excluded",
        ]
        for i, (score, entry, name, nbs) in enumerate(rows[:TOP], 1):
            via = ", ".join(f"'{x}'" for x in nbs[:5])
            lines.append(f"{i:3d} 0x{entry:08x} {name:24s} named_nb={score} via=[{via}]")
        lines.append(f"# total unnamed reachable: {len(rows)}")
        (OUT / f"name-queue-{tag}.txt").write_text("\n".join(lines) + "\n")
        print(f"{tag}: unnamed reachable={len(rows)}")


if __name__ == "__main__":
    main()
