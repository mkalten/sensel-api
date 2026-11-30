#!/usr/bin/env python3
"""End-to-end phase-1 firmware-analysis validation."""

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS = Path(__file__).resolve().parent
IMAGES = {
    "boot-factory": ("boot_factory", 0x08000000),
    "application": ("application", 0x0802B000),
}


def run(cmd, **kwargs):
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True, **kwargs)


def fail(message):
    print(f"error: {message}", file=sys.stderr)
    return 1


def validate_annotation_export(path):
    data = json.loads(path.read_text())
    if data.get("schema_version") != "0.1.0":
        return None, "unexpected rizin annotation schema version"
    counts = {}
    for image_id in ("boot_factory", "application"):
        image = data.get("images", {}).get(image_id)
        if image is None:
            return None, f"rizin annotation export is missing {image_id}"
        counts[image_id] = image.get("counts", {})
        if not all(counts[image_id].get(kind, 0) for kind in ("flags", "comments", "functions")):
            return None, f"rizin annotation export has empty tables for {image_id}: {counts[image_id]}"
        for kind in ("flags", "comments", "functions"):
            rows = image.get(kind, [])
            if any("file_offset" not in row for row in rows):
                return None, f"rizin annotation export lacks file offsets in {image_id}.{kind}"
            if kind == "functions" and any(row.get("file_offset") is None for row in rows):
                return None, f"rizin functions are not mapped into {image_id}"
    return counts, None


def run_export(args, failure, quiet=False):
    proc = run([sys.executable, str(TOOLS / "export_rizin_annotations.py"), str(ROOT), *args])
    if not quiet:
        print(proc.stdout, end="")
    if proc.returncode:
        print(proc.stderr, end="", file=sys.stderr)
        raise RuntimeError(failure)
    return proc


def validate_project_roundtrip():
    stem, (_, base) = next(iter(IMAGES.items()))
    script = ROOT / "firmware" / "analysis" / "generated" / f"{stem}.rz"
    with tempfile.TemporaryDirectory(prefix="sensel-rizin-roundtrip-") as tmp:
        tmpdir = Path(tmp)
        project = tmpdir / "roundtrip.rzdb"
        probe_out = tmpdir / "annotations.json"
        proc = run([
            "rizin", "-q", "-N", "-n", "-a", "arm", "-b", "16",
            "-e", "asm.cpu=cortexm", "-m", hex(base), "-i", str(script),
            "-c", f"s {hex(base)}", "-c", "CCu roundtrip_probe",
            "-c", f"f test.roundtrip_probe 1 @ {hex(base + 2)}",
            "-c", f"Ps {project}", "-c", "q", f"firmware/{stem}.bin",
        ])
        if proc.returncode or proc.stderr.strip() or not project.exists():
            return "failed to save rizin roundtrip project"
        try:
            run_export(["--project", f"boot_factory={project}", "--out", str(probe_out)], "rizin project annotation export failed", quiet=True)
        except RuntimeError as exc:
            return str(exc)
        data = json.loads(probe_out.read_text())
        boot = data["images"]["boot_factory"]
        if not any(row.get("name") == "roundtrip_probe" for row in boot["comments"]):
            return "roundtrip comment was not recovered from the rizin project"
        if not any(row.get("name") == "test.roundtrip_probe" for row in boot["flags"]):
            return "roundtrip flag was not recovered from the rizin project"
    return None


def main():
    missing = [tool for tool in ("arm-none-eabi-objdump", "rizin") if shutil.which(tool) is None]
    if missing:
        return fail("missing required tools: " + ", ".join(missing))

    for stem, (_, base) in IMAGES.items():
        proc = run([
            "arm-none-eabi-objdump", "-D", "-b", "binary", "-m", "arm",
            "-M", "force-thumb", f"--adjust-vma={hex(base)}", f"firmware/{stem}.bin",
        ])
        if proc.returncode:
            return fail(f"objdump failed for {stem}: {proc.stderr.strip()}")
        (ROOT / "firmware" / f"{stem}.objdump.asm").write_text(proc.stdout)

    proc = run([sys.executable, str(TOOLS / "objdiff.py"), "regress", str(ROOT), "--json-out", "firmware/analysis/objdiff-regression.json"])
    print(proc.stdout, end="")
    if proc.returncode:
        print(proc.stderr, end="", file=sys.stderr)
        return fail("objdiff regression failed")

    proc = run([sys.executable, str(TOOLS / "fwanalyze.py"), "analyze", str(ROOT), "--out-dir", "firmware/analysis/generated"])
    print(proc.stdout, end="")
    if proc.returncode:
        print(proc.stderr, end="", file=sys.stderr)
        return fail("fwanalyze failed")

    proc = run([sys.executable, str(TOOLS / "peripheral_report.py"), str(ROOT)])
    if proc.returncode:
        print(proc.stderr, end="", file=sys.stderr)
        return fail("peripheral report generation failed")
    peripheral_report = ROOT / "firmware" / "analysis" / "generated" / "peripheral-access-report.md"
    if "not proven memory-mapped I/O accesses" not in peripheral_report.read_text():
        return fail("peripheral report lacks required evidence caveat")

    proc = run([sys.executable, str(TOOLS / "gen_rizin_bootstrap.py"), str(ROOT)])
    if proc.returncode:
        print(proc.stderr, end="", file=sys.stderr)
        return fail("rizin bootstrap generation failed")

    boot_script = (ROOT / "firmware" / "analysis" / "generated" / "boot-factory.rz").read_text()
    application_script = (ROOT / "firmware" / "analysis" / "generated" / "application.rz").read_text()
    if "boot_flash_region_staging_buffer" in application_script or "application_flash_page_staging_buffer" in boot_script:
        return fail("rizin bootstrap image-specific RAM labels leaked into the wrong image")

    db_path = ROOT / "firmware" / "analysis" / "generated" / "analysis-db.json"
    database = json.loads(db_path.read_text())
    relationships = database.get("regression_relationships", [])
    missing_relationships = [row["id"] for row in relationships if row.get("status") != "found"]
    if missing_relationships:
        return fail("missing analyzer regression relationships: " + ", ".join(missing_relationships))

    sqlite_path = ROOT / "firmware" / "analysis" / "generated" / "analysis-db.sqlite"
    db = sqlite3.connect(sqlite_path)
    try:
        counts = {}
        for table in ("images", "functions", "xrefs", "byte_coverage", "peripheral_accesses", "unresolved"):
            counts[table] = db.execute(f"select count(*) from {table}").fetchone()[0]
        if not all(counts.values()):
            return fail(f"sqlite output has empty tables: {counts}")
    finally:
        db.close()

    for stem, (_, base) in IMAGES.items():
        script = ROOT / "firmware" / "analysis" / "generated" / f"{stem}.rz"
        proc = run([
            "rizin", "-q", "-N", "-n", "-a", "arm", "-b", "16",
            "-e", "asm.cpu=cortexm", "-m", hex(base), "-i", str(script),
            "-c", "afl", f"firmware/{stem}.bin",
        ])
        if proc.returncode or not proc.stdout.strip():
            return fail(f"rizin bootstrap validation failed for {stem}: {proc.stderr.strip()}")
        print(f"rizin {stem}: functions={len(proc.stdout.splitlines())} stderr_lines={len(proc.stderr.splitlines())}")
        if proc.stderr.strip():
            return fail(f"rizin bootstrap emitted errors for {stem}")

    annotations_path = ROOT / "firmware" / "analysis" / "generated" / "rizin-annotations.json"
    try:
        run_export(["--out", str(annotations_path)], "rizin annotation export failed")
    except RuntimeError as exc:
        return fail(str(exc))
    annotation_counts, error = validate_annotation_export(annotations_path)
    if error:
        return fail(error)

    error = validate_project_roundtrip()
    if error:
        return fail(error)
    print("rizin roundtrip: project annotations recovered")

    print("sqlite rows:", " ".join(f"{k}={v}" for k, v in counts.items()))
    print("rizin annotations:", " ".join(f"{image}={counts['flags']}f/{counts['comments']}c/{counts['functions']}fn" for image, counts in annotation_counts.items()))
    print("phase-1 validation passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
