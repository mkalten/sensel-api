#!/usr/bin/env python3
"""Fixture test for carve-flash.py: synthetic 512KB image with the validated
landmark layout, carved output must split at the right places."""
import os, struct, subprocess, sys, tempfile, json, hashlib

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CARVER = os.path.join(REPO, 'sensel-tools', 'carve-flash', 'carve-flash.py')

def build_fixture():
    img = bytearray(b'\xff' * 524288)
    def vt(off, sp, reset, extra=8):
        struct.pack_into('<II', img, off, sp, reset)
        for i in range(extra):
            struct.pack_into('<I', img, off + 8 + i*4, 0x08010001 + i*4)
    # boot vector table + solid content to 0x20000
    vt(0, 0x2000fff8, 0x0801a7f5)
    for off in range(0x100, 0x20000, 4):
        struct.pack_into('<I', img, off, (off * 2654435761) & 0xffffffff)
    # application vector table at 0x2b000 + content
    vt(0x2b000, 0x2000fff8, 0x0804d829)
    for off in range(0x2b100, 0x2b000 + 201376, 4):
        if off + 4 <= len(img):
            struct.pack_into('<I', img, off, (off * 2246822519) & 0xffffffff)
    # overwrite the vt area back after content fill
    vt(0x2b000, 0x2000fff8, 0x0804d829)
    # build metadata in application
    meta = b'BUILD_BRANCH=\x00\x00release/v0.19\x00\x00\x00BUILD_COMMIT=\x00\x00abcdef123456\x00\x00'
    img[0x57b00:0x57b00+len(meta)] = meta
    # magics
    img[0x20000:0x20004] = b'cali'
    img[0x28000:0x28004] = b'snv1'
    img[458752:458756] = b'\xca\xfe\xfe\xed'
    return bytes(img)

failures = []
with tempfile.TemporaryDirectory() as td:
    dump = os.path.join(td, 'dump.bin')
    out = os.path.join(td, 'out')
    open(dump, 'wb').write(build_fixture())
    r = subprocess.run([sys.executable, CARVER, dump, '--outdir', out],
                       capture_output=True, text=True)
    if r.returncode != 0:
        failures.append(f"carver exited {r.returncode}: {r.stderr[:200]}")
    else:
        meta = json.load(open(os.path.join(out, 'metadata.json')))
        boot = open(os.path.join(out, 'boot-factory.bin'), 'rb').read()
        app = open(os.path.join(out, 'application.bin'), 'rb').read()
        if len(boot) != 131072:
            failures.append(f"boot size {len(boot)} != 131072")
        if len(app) != 201376:
            failures.append(f"app size {len(app)} != 201376")
        if meta['build_metadata'].get('BRANCH') != 'release/v0.19':
            failures.append(f"branch metadata wrong: {meta['build_metadata']}")
        if meta['artifacts']['boot-factory.bin']['file_range'] != [0, 131072]:
            failures.append("boot range wrong")
        if meta['artifacts']['application.bin']['file_range'] != [0x2b000, 0x2b000 + 201376]:
            failures.append(f"app range wrong: {meta['artifacts']['application.bin']['file_range']}")
        # content fidelity: first bytes of each image must match fixture
        fx = build_fixture()
        if boot != fx[:131072]:
            failures.append("boot content mismatch")
        if app != fx[0x2b000:0x2b000+201376]:
            failures.append("app content mismatch")

if failures:
    for f in failures:
        print("FAIL:", f)
    sys.exit(1)
print("PASS: carve fixture splits correctly, metadata correct, content bit-exact")
