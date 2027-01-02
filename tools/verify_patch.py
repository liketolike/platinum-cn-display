#!/usr/bin/env python3
"""Verify a built Patch-Pt.xzp: contents, hashes, arm9 trampoline /
call-site bytes and targets, overlay magic and hook dispatch table,
stub magic-address pool word, and that text bank 369 stayed Japanese
while 408/421 are Chinese (entry counts preserved). Prints PASS/FAIL
per check and exits nonzero on any failure. Static checks only - not
a substitute for melonDS testing (see TESTING.md)."""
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

    # Trampoline targets: main + trainer-name hooks must land in the
    # arm9 loader/stub zero area; record prologues, call sites and the
    # TV table pointer must land in the overlay RAM range. All targets
    # are Thumb (odd) and distinct where they must be.
    LOADER_LO, LOADER_HI = 0x020F8834, 0x020F8834 + 0x12C
    OVERLAY_LO, OVERLAY_HI = 0x0226FFC0, 0x02400000
    stub_targets = []
    for addr, label in ((0x02073E58, "get"), (0x02074560, "set"),
                        (0x02027420, "rival getter"),
                        (0x0202742C, "rival setter"),
                        (0x02025A94, "player setter"),
                        (0x0200B3D4, "player dialogue")):
        b = at(addr, 8)
        target = struct.unpack_from("<I", b, 4)[0]
        stub_targets.append(target)
        check(f"stub trampoline {label}",
              b[:4] == bytes.fromhex("004b1847") and target & 1 and
              LOADER_LO <= (target & ~1) < LOADER_HI,
              f"{b.hex()} -> {target:#010x}")
    check("stub trampoline targets distinct",
          len(set(stub_targets)) == len(stub_targets),
          " ".join(f"{t:#010x}" for t in stub_targets))
    record_targets = []
    for addr in (0x0202DD9C, 0x0202BCC4, 0x0202BD94):
        b = at(addr, 12)
        target = struct.unpack_from("<I", b, 8)[0]
        record_targets.append(target)
        check(f"record trampoline {addr:#010x}",
              b[:8] == bytes.fromhex("08b5014b1847c046") and target & 1 and
              OVERLAY_LO <= (target & ~1) < OVERLAY_HI,
              f"{b.hex()} -> {target:#010x}")
    check("record trampoline targets distinct",
          len(set(record_targets)) == len(record_targets))
    for site, orig in ((0x0205256C, 0x0202DB50), (0x0204A734, 0x0204A5D8),
                       (0x02029568, 0x020294DC), (0x02029F92, 0x020294DC),
                       (0x0206CEF0, 0x0206C638), (0x0202BFF4, 0x0202C0F4)):
        target = bl_target(arm9, site - ARM9_BASE)
        check(f"call site {site:#010x} rewritten",
              target is not None and target != orig and
              OVERLAY_LO <= target < OVERLAY_HI,
              f"-> {target:#010x}" if target else "not a BL")
    tv = struct.unpack_from("<I", arm9, 0x020EF67C - ARM9_BASE)[0]
    check("TV table pointer rewritten",
          tv != 0x0206CEF9 and tv & 1 and OVERLAY_LO <= (tv & ~1) < OVERLAY_HI,
          f"{tv:#010x}")

    overlay_name = find("overlay_0000.bin")
    check("overlay_0000.bin present", overlay_name is not None)
    overlay = zf.read(overlay_name)
    # Magic word 0x4E445350 ('NDSP', hooks.S / stub.S) stored
    # little-endian, so the bytes in the file are b'PSDN'. It must be
    # 4-aligned (the stub does a full-word compare and the dispatch
    # table follows it), appear exactly once, and be followed by the
    # 6-entry hook dispatch table: distinct Thumb addresses inside
    # the overlay RAM range.
    magic = struct.pack("<I", 0x4E445350)
    magic_off = overlay.find(magic)
    check("module magic in overlay",
          magic_off >= 0 and overlay.count(magic) == 1 and magic_off % 4 == 0,
          f"overlay size {len(overlay)} magic offset {magic_off}")
    if magic_off >= 0:
        table = struct.unpack_from("<6I", overlay, magic_off + 4)
        check("hook dispatch table after magic",
              all(t & 1 and 0x0226FFC0 <= (t & ~1) < 0x02400000
                  for t in table) and len(set(table)) == 6,
              " ".join(f"{t:#010x}" for t in table))
        # The stub pool word in the arm9 zero area must point at the
        # magic word's RAM address (overlay load base + file offset).
        magic_ram = 0x0226FFC0 + magic_off
        zero = at(0x020F8834, 0x12C)
        check("stub magic-address pool word",
              struct.pack("<I", magic_ram) in zero,
              f"magic RAM {magic_ram:#010x}")
        check("stub full magic value pool word",
              magic in zero)

    # Text banks: 369 must equal the Japanese original, 408 must differ.
    try:
        from ndspy import narc
        msg_name = find("pl_msg.narc")
        built = narc.NARC(zf.read(msg_name))
        original = narc.NARC(
            (Path(args.xzonn) / "original_files/Pt/data/msgdata/pl_msg.narc").read_bytes())
        check("text 369 stays Japanese",
              built.files[369] == original.files[369])
        # 408/421 must be the Chinese banks: different bytes from the
        # Japanese original with the same entry count (first u16).
        for bank, entries in ((408, 496), (421, 90)):
            built_count = struct.unpack_from("<H", built.files[bank], 0)[0]
            orig_count = struct.unpack_from("<H", original.files[bank], 0)[0]
            check(f"text {bank} is Chinese (differs, {entries} entries)",
                  built.files[bank] != original.files[bank] and
                  built_count == orig_count == entries,
                  f"built {len(built.files[bank])} bytes count {built_count}, "
                  f"original {len(original.files[bank])} bytes count {orig_count}")
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        check("text bank check ran", False, repr(exc))

    if failures:
        print(f"[verify] {len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("[verify] all static checks passed (emulator testing still required)")


if __name__ == "__main__":
    main()
