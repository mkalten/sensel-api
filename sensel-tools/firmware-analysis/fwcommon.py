#!/usr/bin/env python3
"""Shared loaders and address helpers for Sensel firmware analysis."""

import hashlib
import json
import os
import tempfile
from pathlib import Path


def parse_hex(value):
    return int(value, 0) if isinstance(value, str) else int(value)


def hex32(value):
    return f"0x{value:08x}"


class FirmwareImage:
    def __init__(self, image_id, path, data, base, sha256):
        self.id = image_id
        self.path = Path(path)
        self.data = data
        self.base = base
        self.size = len(data)
        self.sha256 = sha256

    def contains_offset(self, off):
        return 0 <= off < self.size

    def contains_address(self, addr):
        return self.contains_offset((addr & ~1) - self.base)

    def offset_to_address(self, off):
        if not self.contains_offset(off):
            raise ValueError(f"offset 0x{off:x} outside {self.id}")
        return self.base + off

    def address_to_offset(self, addr):
        off = (addr & ~1) - self.base
        if not self.contains_offset(off):
            raise ValueError(f"address 0x{addr:x} outside {self.id}")
        return off

    def maybe_address_to_offset(self, addr):
        off = (addr & ~1) - self.base
        return off if self.contains_offset(off) else None

    def u32_offset(self, off):
        if not 0 <= off <= self.size - 4:
            raise ValueError(f"u32 offset 0x{off:x} outside {self.id}")
        return int.from_bytes(self.data[off:off + 4], "little")

    def u32_address(self, addr):
        return self.u32_offset(self.address_to_offset(addr))

    def slice_offsets(self, start, end):
        return self.data[start:end]


class FirmwareContext:
    def __init__(self, repo_root, memory_map, vector_tables, images):
        self.repo_root = Path(repo_root)
        self.memory_map = memory_map
        self.vector_tables = vector_tables
        self.images = images

    @classmethod
    def load(cls, repo_root):
        repo_root = Path(repo_root).resolve()
        analysis_dir = repo_root / "firmware" / "analysis"
        memory_map = json.loads((analysis_dir / "memory-map.json").read_text())
        vector_tables = json.loads((analysis_dir / "vector-tables.json").read_text())
        images = {}
        for artifact in memory_map["artifacts"]:
            image_id = artifact["id"]
            if image_id not in ("boot_factory", "application"):
                continue
            path = (analysis_dir / artifact["file"]).resolve()
            data = path.read_bytes()
            digest = hashlib.sha256(data).hexdigest()
            if digest != artifact["sha256"]:
                raise RuntimeError(f"{image_id}: sha256 mismatch for {path}")
            if len(data) != int(artifact["size"]):
                raise RuntimeError(f"{image_id}: size mismatch for {path}")
            images[image_id] = FirmwareImage(
                image_id,
                path,
                data,
                parse_hex(artifact["flash_base"]),
                digest,
            )
        missing = {"boot_factory", "application"} - set(images)
        if missing:
            raise RuntimeError(f"missing required artifacts: {sorted(missing)}")
        return cls(repo_root, memory_map, vector_tables, images)


def image_for_address(context, address):
    for image in context.images.values():
        if image.contains_address(address):
            return image
    return None


def normalize_thumb_target(value):
    return value & ~1


def atomic_write_text(path, text):
    path = Path(path)
    if path.parent != Path(""):
        path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
