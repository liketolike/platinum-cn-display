#!/usr/bin/env python3
"""Verify a built Patch-Pt.xzp (static checks only - not a substitute
for melonDS testing, see TESTING.md):

- exact file list, per-file CRC32, metadata commit field;
- arm9 trampoline / call-site / TV-table targets, compared against
  the exact linked symbol addresses when --symbols (from
  tools/gen_stub_addrs.py) and --loader-elf are provided, otherwise
  range/Thumb/distinctness checks;
- overlay magic word and hook dispatch table in selector order;
- loading-stub structure in the arm9 zero area: size cap, literal
  pool words (magic address/value, rival offset, String_ToChars,
  original entry+8 tails), no BL into the original entry+8
  addresses (fallback tails must be ldr/bx), fallback offset table
  decoding (with loader symbols);
- record prologue instruction pattern in the overlay (r3/lr/r4/sp
  restoring sequence, three copies);
- no BLX-immediate in the overlay targets a Thumb game import
  (build #5 defined the imports as addr|1, so every module call
  encoded as BLX and switched to ARM state in Thumb code:
  black screen on continue, freeze after naming);
- overlay table (overarm9.bin) base/size/sinit for overlays 0/60;
- text banks 369/408/421 entry counts and golden SHA-256 (build #4,
  pinned Xzonn commit; update the constants when the pin or the
  text changes), 369 byte-identical to the Japanese original, and
  the font archive hash recorded (printed, not asserted: the font
  is rendered on Windows and may legitimately vary).

Prints PASS/FAIL per check and exits nonzero on any failure. Run
against the build #4 artifact this script is expected to FAIL: that
build still has BL fallback tails, the old r3-destroying record
prologue, and no metadata commit field."""
import argparse
import hashlib
import json
import struct
import sys
import zipfile
import zlib
from pathlib import Path

ARM9_BASE = 0x02000000
LOADER_LO, LOADER_HI = 0x020F8834, 0x020F8834 + 0x12C
OVERLAY_LO, OVERLAY_HI = 0x0226FFC0, 0x02400000
MAGIC = 0x4E445350

EXPECTED_FILES = {
    "README.md", "arm9.bin", "banner.bin", "md5.txt", "metadata.json",
    "overarm9.bin", "symbols.txt",
    "data/dwc/utility.bin", "data/graphic/bag_gra.narc",
    "data/graphic/box.narc", "data/graphic/mystery.narc",
    "data/graphic/nutmixer.narc", "data/graphic/pl_bag_gra.narc",
    "data/graphic/pl_font.narc", "data/graphic/pl_pst_gra.narc",
    "data/graphic/pst_gra.narc", "data/graphic/touch_subwindow.narc",
    "data/graphic/trainer_case.narc", "data/graphic/zukan.narc",
    "data/application/zukanlist/zkn_data/zukan_data.narc",
    "data/application/zukanlist/zkn_data/zukan_data_gira.narc",
    "data/msgdata/pl_msg.narc", "data/demo/title/op_demo.narc",
    "data/demo/title/titledemo.narc", "data/battle/graphic/batt_obj.narc",
    "data/battle/graphic/pl_batt_obj.narc",
    "data/contest/graphic/contest_bg.narc",
    "data/contest/graphic/contest_obj.narc", "data/data/eoo.dat",
    "data/data/namein.narc", "data/data/slot.narc",
    "data/data/utility.bin", "overlay/overlay_0000.bin",
    "overlay/overlay_0016.bin", "overlay/overlay_0062.bin",
    "overlay/overlay_0088.bin", "overlay/overlay_0094.bin",
    "overlay/overlay_0097.bin",
}

# Golden text-bank hashes from build #4 (pinned Xzonn commit
# 54a3ab66bd9cf328b873e0d4b73a0739bc7ab64f). 408/421 must stay the
# Chinese banks, 369 the Japanese original. If the Xzonn pin or the
# merge patch changes, regenerate these from a reviewed build.
GOLDEN_BANKS = {
    369: "3dfad4d5744c9307fd3c1ea3ac0a83bb80e15861c23eba6a7b81b2548f64c787",
    408: "bee10b992acdd793cf4800ac571b462526875058704cdd2927140b5619cd4a42",
    421: "45240008bd20144dca781a492c87c6808fc3df7730e7fee646e2e7fd128504f0",
}
FONT_SHA256_BUILD4 = \
    "70249bba3d32f6f58f2215405886e0c6a77d886ba8cfb6432eb0948b3288ae13"

# Stub trampolines: arm9 address -> loader symbol (selector order).
STUB_TRAMPOLINES = (
    (0x02073E58, "NameDisplay_StubGet"),
    (0x02074560, "NameDisplay_StubSet"),
    (0x02027420, "NameDisplay_StubRivalName"),
    (0x0202742C, "NameDisplay_StubRivalSetter"),
    (0x02025A94, "NameDisplay_StubPlayerSetter"),
    (0x0200B3D4, "NameDisplay_StubPlayerTemplate"),
)
RECORD_TRAMPOLINES = (
    (0x0202DD9C, "NameDisplay_HallGetPrologue"),
    (0x0202BCC4, "NameDisplay_JournalTradePrologue"),
    (0x0202BD94, "NameDisplay_JournalGTSPrologue"),
)
# Call sites: site -> (original target, wrapper symbol).
CALL_SITES = (
    (0x0205256C, 0x0202DB50, "NameDisplay_HallOfFameAddEntry"),
    (0x0204A734, 0x0204A5D8, "NameDisplay_CopyToFrontierMon"),
    (0x02029568, 0x020294DC, "NameDisplay_PhotoSetData"),
    (0x02029F92, 0x020294DC, "NameDisplay_PhotoSetData"),
    (0x0206CEF0, 0x0206C638, "NameDisplay_TVSaveSegment"),
    (0x0202BFF4, 0x0202C0F4, "NameDisplay_JournalGetOnlineEventTrade"),
)
ORIG_ENTRY8 = (0x02073E60, 0x02074568, 0x0200B3DC)
# Thumb game functions imported by the module (even addresses).
# Calls to them must encode as BL, never BLX-immediate.
THUMB_IMPORTS = {
    0x0200B1B4, 0x0202391C, 0x020239E4, 0x0200220C, 0x0202DB50,
    0x0204A5D8, 0x020294DC, 0x0206C638, 0x0206CEF8, 0x0202C0F4,
    0x0200B384,
}

failures = []


def check(name, ok, detail=""):
    print(f"[verify] {'PASS' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        failures.append(name)


def bl_target(data, offset, base=ARM9_BASE):
    """Decode a Thumb BL (hw2 top bits 11111) or BLX-immediate
    (11101, PC aligned to 4, switches to ARM state). The old stub
    fallback tails were BLX into Thumb entry+8 code because the
    linker symbols were even; verify must catch both encodings."""
    hw1, hw2 = struct.unpack_from("<HH", data, offset)
    if hw1 >> 11 != 0b11110 or hw2 >> 11 not in (0b11111, 0b11101):
        return None
    imm = ((hw1 & 0x7FF) << 12) | ((hw2 & 0x7FF) << 1)
    if imm & (1 << 22):
        imm -= 1 << 23
    pc = base + offset + 4
    if hw2 >> 11 == 0b11101:
        pc &= ~3
    return pc + imm


def narc_files(data):
    """Minimal NARC reader (FATB/FIMG) so text-bank checks do not
    depend on ndspy being installed."""
    if data[:4] != b"NARC":
        raise ValueError("not a NARC archive")
    entries = None
    off = 0x10
    while off + 8 <= len(data):
        tag = data[off:off + 4]
        size = struct.unpack_from("<I", data, off + 4)[0]
        if size < 8 or off + size > len(data):
            raise ValueError(f"bad NARC chunk {tag} size {size}")
        if tag in (b"FATB", b"BTAF"):
            count = struct.unpack_from("<H", data, off + 8)[0]
            entries = [struct.unpack_from("<II", data, off + 12 + i * 8)
                       for i in range(count)]
        elif tag in (b"FIMG", b"GMIF"):
            if entries is None:
                raise ValueError("NARC FIMG before FATB")
            base = off + 8
            return [data[base + start:base + end] for start, end in entries]
        off += size
    raise ValueError("NARC has no FIMG chunk")


def load_loader_symbols(path):
    from elftools.elf.elffile import ELFFile
    with open(path, "rb") as fh:
        elf = ELFFile(fh)
        return {s.name: s["st_value"]
                for s in elf.get_section_by_name(".symtab").iter_symbols()}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xzp", required=True)
    ap.add_argument("--xzonn", required=True,
                    help="Xzonn clone (for original 369/408)")
    ap.add_argument("--symbols",
                    help="nd_symbols.json from tools/gen_stub_addrs.py")
    ap.add_argument("--loader-elf",
                    help="pt_overlay_ldr.elf for exact stub addresses")
    args = ap.parse_args()

    symbols = None
    if args.symbols:
        symbols = json.loads(Path(args.symbols).read_text(encoding="utf-8"))
    loader_symbols = None
    if args.loader_elf:
        loader_symbols = load_loader_symbols(args.loader_elf)
    if not symbols:
        print("[verify] INFO no --symbols: exact overlay target checks "
              "degraded to range checks")
    if not loader_symbols:
        print("[verify] INFO no --loader-elf: exact stub target checks "
              "degraded to range checks")

    xzp = Path(args.xzp)
    blob = xzp.read_bytes()
    print(f"[verify] {xzp} size={len(blob)} "
          f"sha256={hashlib.sha256(blob).hexdigest()}")
    zf = zipfile.ZipFile(xzp)
    names = zf.namelist()
    print(f"[verify] contents ({len(names)} files):")
    for n in sorted(names):
        data = zf.read(n)
        print(f"  {n} {len(data)} crc32={zlib.crc32(data) & 0xFFFFFFFF:08x}")
    check("file list exact", set(names) == EXPECTED_FILES,
          f"missing={sorted(EXPECTED_FILES - set(names))} "
          f"extra={sorted(set(names) - EXPECTED_FILES)}")

    def find(suffix):
        hits = [n for n in names if n.endswith(suffix)]
        return hits[0] if hits else None

    # Metadata must trace the artifact to a commit of this repo.
    try:
        metadata = json.loads(zf.read("metadata.json").decode("utf-8"))
        commit = metadata.get("nameDisplayCommit", "")
        check("metadata commit embedded",
              bool(commit) and commit != "UNKNOWN",
              f"nameDisplayCommit={commit!r}")
    except Exception as exc:  # noqa: BLE001
        check("metadata commit embedded", False, repr(exc))

    arm9_name = find("arm9.bin")
    check("arm9.bin present", arm9_name is not None)
    arm9 = zf.read(arm9_name)

    def at(addr, size):
        return arm9[addr - ARM9_BASE: addr - ARM9_BASE + size]

    # Stub trampolines -> loader stub entries (exact when known).
    stub_targets = []
    for addr, symbol in STUB_TRAMPOLINES:
        b = at(addr, 8)
        target = struct.unpack_from("<I", b, 4)[0]
        stub_targets.append(target)
        ok = (b[:4] == bytes.fromhex("004b1847") and target & 1 and
              LOADER_LO <= (target & ~1) < LOADER_HI)
        if loader_symbols and symbol in loader_symbols:
            ok = ok and target == (loader_symbols[symbol] | 1)
        check(f"stub trampoline {symbol}", ok,
              f"{b.hex()} -> {target:#010x}")
    check("stub trampoline targets distinct",
          len(set(stub_targets)) == len(stub_targets))

    # Record trampolines -> overlay prologues (exact when known).
    record_targets = []
    for addr, symbol in RECORD_TRAMPOLINES:
        b = at(addr, 12)
        target = struct.unpack_from("<I", b, 8)[0]
        record_targets.append(target)
        ok = (b[:8] == bytes.fromhex("08b5014b1847c046") and target & 1 and
              OVERLAY_LO <= (target & ~1) < OVERLAY_HI)
        if symbols and symbol in symbols.get("prologues", {}):
            ok = ok and target == symbols["prologues"][symbol]
        check(f"record trampoline {symbol}", ok,
              f"{b.hex()} -> {target:#010x}")
    check("record trampoline targets distinct",
          len(set(record_targets)) == len(record_targets))

    # Call-site BL rewrites -> record wrappers (exact when known).
    for site, orig, wrapper in CALL_SITES:
        target = bl_target(arm9, site - ARM9_BASE)
        ok = (target is not None and target != orig and
              OVERLAY_LO <= target < OVERLAY_HI)
        if symbols and wrapper in symbols.get("wrappers", {}):
            ok = ok and target == (symbols["wrappers"][wrapper] & ~1)
        check(f"call site {site:#010x} -> {wrapper}", ok,
              f"-> {target:#010x}" if target else "not a BL")

    tv = struct.unpack_from("<I", arm9, 0x020EF67C - ARM9_BASE)[0]
    tv_ok = tv != 0x0206CEF9 and tv & 1 and OVERLAY_LO <= (tv & ~1) < OVERLAY_HI
    if symbols:
        tv_ok = tv_ok and tv == symbols["wrappers"]["NameDisplay_TVLoadMessage"]
    check("TV table pointer rewritten", tv_ok, f"{tv:#010x}")

    # Overlay magic + dispatch table in selector order.
    overlay_name = find("overlay_0000.bin")
    check("overlay_0000.bin present", overlay_name is not None)
    overlay = zf.read(overlay_name)
    magic_bytes = struct.pack("<I", MAGIC)
    magic_off = overlay.find(magic_bytes)
    check("module magic in overlay",
          magic_off >= 0 and overlay.count(magic_bytes) == 1
          and magic_off % 4 == 0,
          f"overlay size {len(overlay)} magic offset {magic_off}")
    magic_ram = None
    if magic_off >= 0:
        magic_ram = OVERLAY_LO + magic_off
        table = struct.unpack_from("<6I", overlay, magic_off + 4)
        table_ok = (all(t & 1 and OVERLAY_LO <= (t & ~1) < OVERLAY_HI
                        for t in table) and len(set(table)) == 6)
        if symbols:
            expected = tuple(symbols["hooks"][name]
                             for name in symbols["hook_order"])
            table_ok = table_ok and table == expected
        check("hook dispatch table after magic (selector order)",
              table_ok, " ".join(f"{t:#010x}" for t in table))
        if symbols:
            check("magic address exact", magic_ram == symbols["magic"],
                  f"{magic_ram:#010x} vs {symbols['magic']:#010x}")

    # Record prologue pattern: push {r4}; ldr r4,[sp,#8]; mov lr,r4;
    # ldr r3,[sp,#4] ... (restores live r3). Three copies required.
    prologue_pattern = bytes.fromhex("10b4029ca646019b")
    check("record prologues restore r3 (pattern x3)",
          overlay.count(prologue_pattern) == 3,
          f"found {overlay.count(prologue_pattern)}")

    # Module calls to Thumb game imports must be BL, not BLX.
    # Scan the overlay for BLX-immediate encodings whose target is
    # one of the imports; also require at least one BL to an import
    # so a scan that finds nothing cannot pass vacuously.
    blx_hits, bl_hits = [], 0
    for off in range(0, len(overlay) - 3, 2):
        hw2 = struct.unpack_from("<H", overlay, off + 2)[0]
        if hw2 >> 11 not in (0b11111, 0b11101):
            continue
        target = bl_target(overlay, off, base=OVERLAY_LO)
        if target in THUMB_IMPORTS:
            if hw2 >> 11 == 0b11101:
                blx_hits.append((OVERLAY_LO + off, target))
            else:
                bl_hits += 1
    check("no BLX into Thumb game imports", not blx_hits,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in blx_hits))
    check("module calls Thumb imports via BL", bl_hits > 0,
          f"{bl_hits} BL call sites")

    # Loading stub in the arm9 zero area.
    zero = at(LOADER_LO, 0x12C)
    nonzero = [i for i, byte in enumerate(zero) if byte]
    extent = (max(nonzero) + 1) if nonzero else 0
    check("loader+stub fits zero area", 0 < extent <= 0x12C,
          f"nonzero extent {extent} / 300")
    if magic_ram is not None:
        check("stub magic-address pool word",
              struct.pack("<I", magic_ram) in zero,
              f"magic RAM {magic_ram:#010x}")
    check("stub full magic value pool word", magic_bytes in zero)
    check("stub rival offset pool word",
          struct.pack("<I", 0x724) in zero)
    check("stub String_ToChars pool word",
          struct.pack("<I", 0x020239E4 + 1) in zero)
    for entry8 in ORIG_ENTRY8:
        check(f"stub fallback tail pool {entry8:#010x}|1",
              struct.pack("<I", entry8 + 1) in zero)
    # No BL/BLX in the zero area may target an original entry+8:
    # fallback tails are ldr/bx so the saved-lr return path is not
    # overwritten (and BLX would switch to ARM state in Thumb code).
    bl_hits = []
    for off in range(0, 0x12C - 3, 2):
        target = bl_target(zero, off, base=LOADER_LO)
        if target in ORIG_ENTRY8:
            bl_hits.append((LOADER_LO + off, target))
    check("no BL/BLX fallback tail in stub", not bl_hits,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in bl_hits))
    if loader_symbols:
        table_addr = loader_symbols.get(
            "NameDisplay_StubFallbackOffsets", 0) & ~1
        state_addr = loader_symbols.get("NameDisplay_StubState", 0) & ~1
        check("stub state halfword at fallback table + 6",
              table_addr != 0 and state_addr == table_addr + 6,
              f"table {table_addr:#010x} state {state_addr:#010x}")
        if LOADER_LO <= table_addr < LOADER_HI:
            offsets = zero[table_addr - LOADER_LO:
                           table_addr - LOADER_LO + 6]
            targets = [table_addr + b for b in offsets]
            check("stub fallback offsets decode",
                  len(offsets) == 6
                  and all(b & 1 for b in offsets)
                  and all(LOADER_LO <= (t & ~1) < LOADER_HI for t in targets)
                  and len(set(targets)) == 6,
                  " ".join(f"{t:#010x}" for t in targets))
        load_once = loader_symbols.get("Pinyin_LoadOnce", 0)
        check("Pinyin_LoadOnce in zero area",
              bool(load_once & 1)
              and LOADER_LO <= (load_once & ~1) < LOADER_HI,
              f"{load_once:#010x}")

    # Overlay table: overlay 0 base/size/sinit, overlay 60 sinit
    # pointing at the loader pointer inside the zero area.
    try:
        table_data = zf.read("overarm9.bin")
        check("overlay table size", len(table_data) % 32 == 0,
              f"{len(table_data)} bytes")
        entries = {}
        for off in range(0, len(table_data), 32):
            entry = struct.unpack_from("<8I", table_data, off)
            entries[entry[0]] = entry
        e0 = entries[0]
        check("overlay 0 table entry",
              e0[1] == OVERLAY_LO and e0[2] >= len(overlay)
              and e0[6] == 0
              and e0[1] <= e0[4] <= e0[5] <= e0[1] + e0[2] + e0[3],
              f"ram {e0[1]:#010x} size {e0[2]:#x} bss {e0[3]:#x} "
              f"sinit {e0[4]:#010x}..{e0[5]:#010x} file {e0[6]}")
        e60 = entries[60]
        check("overlay 60 table entry",
              e60[6] == 60 and LOADER_LO <= e60[4] < LOADER_HI
              and e60[5] == e60[4] + 4,
              f"ram {e60[1]:#010x} size {e60[2]:#x} "
              f"sinit {e60[4]:#010x}..{e60[5]:#010x} file {e60[6]}")
    except Exception as exc:  # noqa: BLE001
        check("overlay table checks ran", False, repr(exc))

    # Font archive hash: recorded, not asserted (Windows rendering).
    font_name = find("pl_font.narc")
    if font_name:
        font_hash = hashlib.sha256(zf.read(font_name)).hexdigest()
        print(f"[verify] INFO font sha256={font_hash} "
              f"build4={FONT_SHA256_BUILD4} "
              f"match={font_hash == FONT_SHA256_BUILD4}")

    # Text banks: counts, golden hashes, 369 stays Japanese.
    try:
        msg_name = find("pl_msg.narc")
        built_files = narc_files(zf.read(msg_name))
        original_files = narc_files(
            (Path(args.xzonn)
             / "original_files/Pt/data/msgdata/pl_msg.narc").read_bytes())
        check("text 369 stays Japanese",
              built_files[369] == original_files[369])
        for bank, entries in ((369, 8), (408, 496), (421, 90)):
            data = built_files[bank]
            count = struct.unpack_from("<H", data, 0)[0]
            digest = hashlib.sha256(data).hexdigest()
            check(f"text {bank} golden hash + {entries} entries",
                  count == entries and digest == GOLDEN_BANKS[bank],
                  f"{len(data)} bytes count {count} sha256={digest}")
        check("text 408/421 differ from Japanese original",
              built_files[408] != original_files[408]
              and built_files[421] != original_files[421])
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        check("text bank check ran", False, repr(exc))

    if failures:
        print(f"[verify] {len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("[verify] all static checks passed (emulator testing still required)")


if __name__ == "__main__":
    main()
