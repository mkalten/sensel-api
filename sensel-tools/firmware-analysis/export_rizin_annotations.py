#!/usr/bin/env python3
"""Export rizin flags, comments, and analyzed functions into project JSON."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

from fwcommon import FirmwareContext, atomic_write_text

SCHEMA_VERSION = "0.1.0"
IMAGES = {
    "boot_factory": ("boot-factory", 0x08000000),
    "application": ("application", 0x0802B000),
}
QUERIES = {
    "flags": "flj",
    "comments": "CClj",
    "functions": "aflj",
}


def rizin_base_args(base):
    return [
        "rizin", "-q", "-N", "-n", "-a", "arm", "-b", "16",
        "-e", "asm.cpu=cortexm", "-m", hex(base),
    ]


def run_rizin_query(repo_root, image_stem, base, script, project, query):
    cmd = rizin_base_args(base)
    if script is not None:
        cmd.extend(["-i", str(script)])
    if project is not None:
        cmd.extend(["-c", f"Poo {project}"])
    cmd.extend(["-c", query, "-c", "q", str(repo_root / "firmware" / f"{image_stem}.bin")])
    proc = subprocess.run(cmd, cwd=repo_root, text=True, capture_output=True)
    if proc.returncode:
        raise RuntimeError(f"rizin {query} failed for {image_stem}: {proc.stderr.strip()}")
    if proc.stderr.strip():
        raise RuntimeError(f"rizin {query} emitted errors for {image_stem}: {proc.stderr.strip()}")
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"rizin {query} did not return JSON for {image_stem}: {exc}") from exc


def with_file_offsets(rows, image):
    output = []
    for row in rows:
        row = dict(row)
        address = row.get("offset", row.get("addr"))
        if address is not None:
            row["file_offset"] = image.maybe_address_to_offset(address & ~1)
        else:
            row["file_offset"] = None
        output.append(row)
    return sorted(output, key=lambda row: (row.get("offset") is None, row.get("offset", 0), row.get("name", "")))


def export(context, script_dir, projects):
    images = {}
    for image_id, (stem, base) in IMAGES.items():
        image = context.images[image_id]
        script = script_dir / f"{stem}.rz" if script_dir is not None else None
        if script is not None and not script.exists():
            raise RuntimeError(f"missing rizin bootstrap script {script}")
        project = projects.get(image_id)
        if project is not None and not project.exists():
            raise RuntimeError(f"missing rizin project database {project}")
        rows = {
            kind: with_file_offsets(
                run_rizin_query(context.repo_root, stem, base, script, project, query),
                image,
            )
            for kind, query in QUERIES.items()
        }
        images[image_id] = {
            "artifact_path": str(image.path.relative_to(context.repo_root)),
            "project": str(project) if project is not None else None,
            "counts": {kind: len(rows[kind]) for kind in QUERIES},
            **rows,
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "export_rizin_annotations.py",
        "images": images,
    }


def parse_project_specs(values):
    projects = {}
    for value in values or []:
        if "=" not in value:
            raise ValueError("project specs must use IMAGE_ID=PATH")
        image_id, path = value.split("=", 1)
        if image_id not in IMAGES:
            raise ValueError(f"unknown project image id {image_id!r}; expected one of {', '.join(IMAGES)}")
        if image_id in projects:
            raise ValueError(f"duplicate project for {image_id}")
        projects[image_id] = Path(path).expanduser().resolve()
    return projects


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo_root")
    parser.add_argument("--script-dir", default="firmware/analysis/generated")
    parser.add_argument("--no-bootstrap", action="store_true", help="do not preload generated bootstrap scripts")
    parser.add_argument("--project", action="append", metavar="IMAGE_ID=PATH", help="rizin project database to overlay with Poo; repeatable")
    parser.add_argument("--out", default="firmware/analysis/generated/rizin-annotations.json")
    args = parser.parse_args(argv)

    repo = Path(args.repo_root).resolve()
    script_dir = None if args.no_bootstrap else Path(args.script_dir)
    if script_dir is not None and not script_dir.is_absolute():
        script_dir = repo / script_dir
    try:
        projects = parse_project_specs(args.project)
    except ValueError as exc:
        parser.error(str(exc))
    out = Path(args.out)
    if not out.is_absolute():
        out = repo / out

    context = FirmwareContext.load(repo)
    result = export(context, script_dir, projects)
    atomic_write_text(out, json.dumps(result, indent=2) + "\n")
    for image_id, image in result["images"].items():
        counts = image["counts"]
        print(f"{image_id}: flags={counts['flags']} comments={counts['comments']} functions={counts['functions']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
