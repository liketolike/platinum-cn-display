#!/usr/bin/env python3
"""Verify a built Patch-Pt.xzp: contents, hashes, arm9 trampoline /
call-site bytes, overlay magic, and that text bank 369 stayed
Japanese while 408/421 are Chinese. Prints PASS/FAIL per check and exits
nonzero on any failure. Static checks only - not a substitute for
melonDS testing (see TESTING.md)."""
import argparse
import hashlib
import struct
import sys
import zipfile
from pathlib import Path

ARM9_BASE = 0x02000000
failures = []


def check(name, ok, detail=""):
    print(f"[verify] {'PASS' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        failures.append(name)


def bl_target(data, offset):
    hw1, hw2 = struct.unpack_from("<HH", data, offset)
    if hw1 >> 11 != 0b11110 or hw2 >> 11 != 0b11111:
        return None
    imm = ((hw1 & 0x7FF) << 12) | ((hw2 & 0x7FF) << 1)
    if imm & (1 << 22):
        imm -= 1 << 23
    return ARM9_BASE + offset + 4 + imm


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xzp", required=True)
    ap.add_argument("--xzonn", required=True, help="Xzonn clone (for original 369/408)")
    args = ap.parse_args()

    xzp = Path(args.xzp)
    blob = xzp.read_bytes()
    print(f"[verify] {xzp} size={len(blob)} sha256={hashlib.sha256(blob).hexdigest()}")
    zf = zipfile.ZipFile(xzp)
    names = zf.namelist()
    print(f"[verify] contents ({len(names)} files):")
    for n in sorted(names):
        info = zf.getinfo(n)
        print(f"  {n} {info.file_size}")

    def find(suffix):
        hits = [n for n in names if n.endswith(suffix)]
        return hits[0] if hits else None

    arm9_name = find("arm9.bin")
    check("arm9.bin present", arm9_name is not None)
    arm9 = zf.read(arm9_name)
    # Platinum arm9 is stored uncompressed plus a 12-byte trailer.
    def at(addr, size):
        return arm9[addr - ARM9_BASE: addr - ARM9_BASE + size]

    for addr, label in ((0x02073E58, "get"), (0x02074560, "set")):
        b = at(addr, 8)
        check(f"main trampoline {label}", b[:4] == bytes.fromhex("004b1847"),
              b.hex())
    for addr, label in ((0x02027420, "rival getter"),
                        (0x0202742C, "rival setter"),
                        (0x02025A94, "player setter"),
                        (0x0200B3D4, "player dialogue")):
        b = at(addr, 8)
        target = struct.unpack_from("<I", b, 4)[0]
        check(f"trainer-name trampoline {label}", b[:4] == bytes.fromhex("004b1847"),
              f"{b.hex()} -> {target:#010x}")
    for addr in (0x0202DD9C, 0x0202BCC4, 0x0202BD94):
        b = at(addr, 12)
        check(f"record trampoline {addr:#010x}",
              b[:8] == bytes.fromhex("08b5014b1847c046"), b.hex())
    for site, orig in ((0x0205256C, 0x0202DB50), (0x0204A734, 0x0204A5D8),
                       (0x02029568, 0x020294DC), (0x02029F92, 0x020294DC),
                       (0x0206CEF0, 0x0206C638), (0x0202BFF4, 0x0202C0F4)):
        target = bl_target(arm9, site - ARM9_BASE)
        check(f"call site {site:#010x} rewritten",
              target is not None and target != orig and target >= 0x0226FFC0,
              f"-> {target:#010x}" if target else "not a BL")
    tv = struct.unpack_from("<I", arm9, 0x020EF67C - ARM9_BASE)[0]
    check("TV table pointer rewritten", tv != 0x0206CEF9 and tv >= 0x0226FFC0,
          f"{tv:#010x}")

    overlay_name = find("overlay_0000.bin")
    check("overlay_0000.bin present", overlay_name is not None)
    overlay = zf.read(overlay_name)
    # Magic word 0x4E445350 ('NDSP', hooks.S / stub.S) stored
    # little-endian, so the bytes in the file are b'PSDN'.
    magic = struct.pack("<I", 0x4E445350)
    check("module magic in overlay", magic in overlay,
          f"overlay size {len(overlay)} magic offset {overlay.find(magic)}")

    # Text banks: 369 must equal the Japanese original, 408 must differ.
    try:
        from ndspy import narc
        msg_name = find("pl_msg.narc")
        built = narc.NARC(zf.read(msg_name))
        original = narc.NARC(
            (Path(args.xzonn) / "original_files/Pt/data/msgdata/pl_msg.narc").read_bytes())
        check("text 369 stays Japanese",
              built.files[369] == original.files[369])
        check("text 408 is Chinese (differs from original)",
              built.files[408] != original.files[408])
        check("text 421 preset names stay Chinese (differs from original)",
              built.files[421] != original.files[421])
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        check("text bank check ran", False, repr(exc))

    if failures:
        print(f"[verify] {len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("[verify] all static checks passed (emulator testing still required)")


if __name__ == "__main__":
    main()
