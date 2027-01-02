#!/usr/bin/env python3
"""Verify a built Patch-Pt.xzp (static checks only - not a substitute
for melonDS testing, see TESTING.md).

Gates, grouped by the bug class they exist to catch:

- Artifact identity: exact file list with no duplicate zip entries,
  golden SHA-256 manifest for every file that must not change
  between reviewed builds (all data files incl. the whole pl_msg
  archive, other overlays, banner, symbols/md5; only arm9.bin,
  overlay_0000.bin, overarm9.bin, metadata.json and the Windows-
  rendered font are exempt), metadata commit (exact match with
  --expect-commit), text banks 369/408/421 golden hashes.
- Symbol parity/type: every module call to a Thumb game import must
  encode as BL, never BLX-immediate. GNU ld decides BL vs BLX
  from the absolute symbol's parity: addr|1 = Thumb (BL), even =
  ARM (BLX). Build #5 defined the module imports at even
  addresses, so all 17 module calls encoded as BLX and switched
  to ARM state in Thumb code (black screen on continue, freeze
  after naming); Xzonn's own imports in the same symbols_Pt.ld
  are addr|1 and their 10 call sites in the same artifact encode
  as BL, and the even FS_LoadOverlay (ARM) correctly encodes as
  BLX in the loader. Thumb imports must therefore be addr|1,
  exactly like Xzonn's. (An earlier audit inverted this and
  'fixed' the imports to even addresses; the BLX scan below is
  what would have caught that in CI.) Generalized: no BLX-immediate anywhere in overlay 0 may
  target arm9 except the ARM whitelist (FS_LoadOverlay), no BL may
  target the ARM whitelist, and every BL leaving the overlay file
  must target a whitelisted import (this module's imports plus
  Xzonn's symbols_Pt.ld imports) - a typo'd import address or a
  parity flip on a currently-uncalled import cannot slip through.
  Call-site rewrites in arm9 must be BL encodings, not BLX.
- Exact targets: arm9 trampolines / call sites / TV table /
  dispatch table compared against the linked symbol addresses
  (--symbols + --loader-elf + --overlay-elf; --strict requires all
  of them plus --repo and --expect-commit so a degraded run can
  never report PASS in CI). The symbols JSON is re-validated
  (parity, range, distinctness) and bound to the overlay ELF
  (addresses, STT_FUNC type, defined in an executable section, no
  undefined symbols beyond the linker-script imports and the
  ENTRY(_start) placeholder (ELF_UNDEFINED_OK), magic +
  dispatch words in the ELF bytes). Loader ELF stub symbols get
  the same type/defined treatment.
- Code templates: record prologues (full sequence + wrapper pool
  word per prologue, not just a pattern count), main/record replay
  wrappers with their entry+8/entry+12 pool words, stub selector
  entries (movs r3,#selector + branch to the common path, in
  trampoline order), stub fallback replay blocks and initial state
  halfword, stub literal-pool words occurring exactly once.
- Name tables: jp_species_names.h / preset_names.h re-validated
  (counts, EOS padding, uniqueness, cross-disjointness) and the
  exact table bytes must occur exactly once in overlay 0, so a
  stale or hand-edited header cannot ship. integrate.py's import
  definitions are cross-checked against THUMB_IMPORTS here.
- arm9 confinement: built arm9 vs the Japanese original from the
  Xzonn clone - every differing byte must lie in an allowed range
  (our trampolines/call sites/TV pointer/zero area plus the pinned
  Xzonn patch ranges), so an overwrite that runs long or a stray
  patch elsewhere fails.
- Overlay table: every entry sane, entries other than the known
  Xzonn/module ones identical to the original table, overlay 0
  size exact, static-init pointers land where they must.

Run against the build #5 artifact this script is expected to FAIL
only the BLX gates (17 BLX call sites); build #4 additionally fails
the fallback-tail, prologue and metadata gates. Passing every gate
still does not prove the patch works on an emulator."""
import argparse
import hashlib
import json
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from elf_min import Elf, ElfError, SHF_EXECINSTR, SHN_ABS, STT_FUNC  # noqa: E402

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

# Golden SHA-256 manifest from build #5 (pinned Xzonn commit
# 54a3ab66bd9cf328b873e0d4b73a0739bc7ab64f); every listed file was
# byte-identical between builds #4 and #5. Exempt: arm9.bin,
# overlay/overlay_0000.bin, overarm9.bin (module code/layout),
# metadata.json (commit), data/graphic/pl_font.narc (rendered on
# Windows, hash printed below). If the Xzonn pin or a text/graphic
# input legitimately changes, regenerate from a reviewed build and
# say so in the commit - never to make a red build green blindly.
GOLDEN_FILES = {
    "README.md": "6a47b849f9d47a106bb2247148095450840c5a68ac2b5b6aa1d385e7d0c4a724",
    "banner.bin": "247b470558d595965aadc0157f8a6c92e881c6287b7bbde6c20ea912bffee9ae",
    "data/application/zukanlist/zkn_data/zukan_data.narc": "18c342132b312dc4fe400ec09364b44fefb4624a68de6ec5cfb65a5c613ec2d1",
    "data/application/zukanlist/zkn_data/zukan_data_gira.narc": "c4a32bba365205b0f084d8b093712e25303e4575be117f64f5bcf6737192dfbd",
    "data/battle/graphic/batt_obj.narc": "f59a6610bbc8f561b29fe601890d27224c5d538ee44a3223f53492bee81a94a2",
    "data/battle/graphic/pl_batt_obj.narc": "a5e48b83240c7656fe6f342112a4f6b922bb1dcb990a3ed0c44059300d45a7f3",
    "data/contest/graphic/contest_bg.narc": "49b729a2082ef980d07ff718e6a23a14e0794ab9690e181d46023a862e42fa92",
    "data/contest/graphic/contest_obj.narc": "6badc4d6f3ce9b53aac158a5adeda7b626adf36a7fcb013966dd540bdce6aca8",
    "data/data/eoo.dat": "4d4c669f86c9ed848cdad5b01f9235187621dd7a0d10daa45cd96cdc70df85c1",
    "data/data/namein.narc": "052b3a8710fb289945e27beb7a10d97d4920325c361e18803e3b540638b257e2",
    "data/data/slot.narc": "0a754dd2f1ed4764870fefced19b704a2a6da1b76dbbb72d909b1e0b0de12582",
    "data/data/utility.bin": "94cc72c893872d502cd607ffda7517d062796d0e468ba8b33c27977a41e133ae",
    "data/demo/title/op_demo.narc": "4b229f1f6cae1ea77bd5376fe4b2f7865cc264e13c953b6978d8a2569fc10d35",
    "data/demo/title/titledemo.narc": "30be4884347eb34e2f234dd765fc224d8b834d5676b81f1d20499f42439ae6e2",
    "data/dwc/utility.bin": "94cc72c893872d502cd607ffda7517d062796d0e468ba8b33c27977a41e133ae",
    "data/graphic/bag_gra.narc": "ff576d405b07451dd5baeeb051018c0c62779d304e3280d05a4ff800df4e9302",
    "data/graphic/box.narc": "9c1400fef8ce68a5445e66922f07ce5f50133e59455f0e9e7374aa2d85e613fd",
    "data/graphic/mystery.narc": "f024edf28e028022e2b129c003dc47316bff09fed669950573e64381af81b2ae",
    "data/graphic/nutmixer.narc": "d06913ac160af5fbc1387b13a21b1062acb240c6edff3ee754dcbd17bd41a8fb",
    "data/graphic/pl_bag_gra.narc": "0f7f962d6c909dcd6be370d8bd2458bc2ba0ae3e66dca198779c100042d200d7",
    "data/graphic/pl_pst_gra.narc": "6392af08d2c303ba7c5fda13ac981fa01f606a3d9b46e9ebec1a62adc894baa7",
    "data/graphic/pst_gra.narc": "1f00bec02ba60783662b16ecd2aaf0ce5915d2e99a55795c5695b93d8e8156bd",
    "data/graphic/touch_subwindow.narc": "99233a70f3b2e3d9b77f611e6047c95de3c1873cec5f36cfd68e95ff3e8c8389",
    "data/graphic/trainer_case.narc": "069b737c30a1507c671e67d9a6f4fb733d08b7aef560ff8d34db7df894063372",
    "data/graphic/zukan.narc": "17971cfc8cf7a2a3f5e3b7e0907d7698bbbd855db26665949d2522ad3b508a1d",
    "data/msgdata/pl_msg.narc": "2b4171fc66eff5c19d1687040825ce4fa487d05216a811d479005ce45fbe10f6",
    "md5.txt": "ba7e45fda3f2c51b81b05843ec37977d632c3f671fd647e3320194a29fdce284",
    "overlay/overlay_0016.bin": "80547666a78aa18c16c9332b9a85457eab6082b89f696e2a5d3fde5ff829ceff",
    "overlay/overlay_0062.bin": "892d71a34126380cd2cefd2620b3ff4fc4bd43e5cedb39ca210485f9fd662926",
    "overlay/overlay_0088.bin": "dff6a1f89bb964266e845560cc883f26bf5d776dce8f7186beadf179c5a55966",
    "overlay/overlay_0094.bin": "dec95cafe1062f9dc92d53ea2bd6dd5e8a7b61316b8e16f7cfee46cd0ced320c",
    "overlay/overlay_0097.bin": "3383cc1e4548c02094cc23abc5827eb974c248e6b94f7c9a95501a7546c4cf74",
    "symbols.txt": "d3fff9bac13ff44260c3207c31e7b6be47483eb2809ec4d922970fdfbed0b8ad",
}

# Golden text-bank hashes from build #4 (pinned Xzonn commit).
# 408/421 must stay the Chinese banks, 369 the Japanese original.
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
    (0x0202DD9C, "NameDisplay_HallGetPrologue",
     "NameDisplay_HallOfFameGetEntry"),
    (0x0202BCC4, "NameDisplay_JournalTradePrologue",
     "NameDisplay_JournalCreateTrade"),
    (0x0202BD94, "NameDisplay_JournalGTSPrologue",
     "NameDisplay_JournalCreateGTS"),
)
# Call sites: site -> (original target, wrapper symbol).
CALL_SITES = (
    (0x0205256C, 0x0202DB50, "NameDisplay_HallOfFameAddEntry"),
    (0x0204A734, 0x0204A5D8, "NameDisplay_CopyToFrontierMon"),
    (0x02029568, 0x020294DC, "NameDisplay_PhotoSetData"),
    (0x02029F92, 0x020294DC, "NameDisplay_PhotoSetData"),
    (0x0206CEF0, 0x0206C638, "NameDisplay_TVSaveSegment"),
)
# Journal online-event unpack BL site: rewritten to the arm9
# loading stub (selector 6), not into the overlay, because the
# journal auto-display on continue can reach it before any
# party/box read. (site, original target, stub entry symbol)
JOURNAL_BL_SITE = (0x0202BFF4, 0x0202C0F4, "NameDisplay_StubJournalGet")
ORIG_ENTRY8 = (0x02073E60, 0x02074568, 0x0200B3DC)
# Thumb game functions imported by the module (even base
# addresses). In symbols_Pt.ld they must be defined as addr|1 or
# GNU ld encodes calls as BLX (see module docstring); the BL
# target decoded from the artifact is the even base address.
# Cross-checked against tools/integrate.py SYMBOLS_Pt_EXTRA.
MODULE_IMPORTS = {
    "MessageLoader_GetSpeciesName": 0x0200B1B4,
    "String_CopyChars": 0x0202391C,
    "String_ToChars": 0x020239E4,
    "CharCode_Compare": 0x0200220C,
    "HallOfFame_AddEntry_Orig": 0x0202DB50,
    "CopyPokemonToFrontierMon_Orig": 0x0204A5D8,
    "PhotoPokemon_SetDataFromMon_Orig": 0x020294DC,
    "FieldSystem_SaveTVSegment": 0x0206C638,
    "TVSegment_LoadMessage_RateThatNameChange_Orig": 0x0206CEF8,
    "JournalEntry_GetOnlineEventTrade_Orig": 0x0202C0F4,
    "SetStringTemplateArg": 0x0200B384,
}
THUMB_IMPORTS = set(MODULE_IMPORTS.values())
# Required linker-script definitions (addr|1 = Thumb marking).
MODULE_IMPORT_DEFS = {name: addr | 1
                      for name, addr in MODULE_IMPORTS.items()}
# ARM-state game functions: BLX to them is correct, BL to them is
# the inverse parity bug. FS_LoadOverlay is called from the stub.
ARM_IMPORTS = {0x020C82F8}
# Xzonn's overlay and loader linker scripts both say ENTRY(_start)
# but nothing defines _start, so both ELFs carry it as an undefined
# symbol (GNU ld tolerates an undefined entry symbol; a real
# undefined reference would fail the link). The game loads the
# overlay/loader binaries at fixed addresses and calls the hook
# entries directly - the ELF entry point is never used. Exactly
# this one name is allowed undefined; anything else is a missing
# import. (Build #7's new undefined-symbol gate false-fired on
# _start before any verify step could run.)
ELF_UNDEFINED_OK = {"_start"}
# Original record-entry bytes (12) replayed by replay_gen.S.
RECORD_ENTRY_BYTES = {
    0x0202DD9C: "f8b5051c0e1c171c1c1c002d",
    0x0202BCC4: "f8b5071c06980d1c00921e1c",
    0x0202BD94: "f8b5071c06980d1c00921e1c",
}
# arm9 ranges allowed to differ from the Japanese original: our
# sites + zero area + pinned Xzonn patch ranges (build #5 diff).
# (start, end-exclusive)
ALLOWED_ARM9_DIFF = tuple(
    [(addr, addr + 8) for addr, _ in STUB_TRAMPOLINES]
    + [(addr, addr + 12) for addr, _, _ in RECORD_TRAMPOLINES]
    + [(site, site + 4) for site, _, _ in CALL_SITES]
    + [(JOURNAL_BL_SITE[0], JOURNAL_BL_SITE[0] + 4)]
    + [(0x020EF67C, 0x020EF680), (LOADER_LO, LOADER_HI)]
    + [(0x0202311C, 0x0202311E), (0x0202315A, 0x0202315C),
       (0x02023378, 0x02023379), (0x020866B2, 0x020866B6),
       (0x020866DA, 0x020866DE), (0x020866F2, 0x020866F6),
       (0x02086704, 0x02086708), (0x02087D2E, 0x02087D32),
       (0x02087D56, 0x02087D5A), (0x020C27AC, 0x020C27AF),
       (0x020F67F0, 0x020F6819), (0x020F692A, 0x020F6969),
       (0x020F6A46, 0x020F6AEF), (0x020F6C92, 0x020F6CEF),
       (0x020F7404, 0x020F74D3), (0x020F74D8, 0x020F7E44)])
# Overlay-table entries Xzonn/module legitimately change vs the
# original table; all other entries must be identical.
CHANGED_OVERLAY_ENTRIES = {0, 16, 60, 62, 88, 94, 97}

failures = []


def check(name, ok, detail=""):
    print(f"[verify] {'PASS' if ok else 'FAIL'} {name} {detail}")
    if not ok:
        failures.append(name)


def bl_target(data, offset, base=ARM9_BASE):
    """Decode a Thumb BL/BLX-immediate at offset. Returns
    (target, is_blx) or None. BLX-immediate (hw2 top bits 11101)
    aligns PC to 4 and switches to ARM state - the build #5 bug."""
    if offset + 4 > len(data):
        return None
    hw1, hw2 = struct.unpack_from("<HH", data, offset)
    if hw1 >> 11 != 0b11110 or hw2 >> 11 not in (0b11111, 0b11101):
        return None
    imm = ((hw1 & 0x7FF) << 12) | ((hw2 & 0x7FF) << 1)
    if imm & (1 << 22):
        imm -= 1 << 23
    pc = base + offset + 4
    is_blx = hw2 >> 11 == 0b11101
    if is_blx:
        pc &= ~3
    return pc + imm, is_blx


def template_match(data, offset, template_hex, wildcard_bytes=()):
    """Exact byte template with optional wildcard byte positions
    (literal-pool load immediates that legitimately move with
    layout)."""
    template = bytes.fromhex(template_hex)
    if offset < 0 or offset + len(template) > len(data):
        return False
    return all(i in wildcard_bytes or data[offset + i] == b
               for i, b in enumerate(template))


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


def parse_symbols_ld(text):
    """name -> value for `name = expr;` absolute definitions in a
    linker script fragment. Handles `0xADDR`, `0xADDR|1`, `0xADDR+1`."""
    out = {}
    for name, expr in re.findall(
            r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*([^;]+);", text):
        expr = expr.strip()
        m = re.fullmatch(r"(0x[0-9A-Fa-f]+)(?:\s*([|+])\s*(1))?", expr)
        if m:
            value = int(m.group(1), 16)
            if m.group(2):
                value |= 1
            out[name] = value
    return out


def check_elf_symbols(label, elf, expected):
    """expected: name -> (address, must_be_func). Each symbol must
    exist once as a global, at the exact address, defined (not UND;
    ABS only where must_be_func is False), and functions must be
    STT_FUNC in an executable section. Parity alone is not enough:
    an even absolute symbol is treated as ARM by GNU ld and calls
    to it encode as BLX (build #5); Thumb imports need addr|1."""
    try:
        globals_ = elf.global_symbols()
    except ElfError as exc:
        check(f"{label} ELF global symbols unique", False, str(exc))
        return {}
    for name, (addr, must_be_func) in sorted(expected.items()):
        sym = globals_.get(name)
        if sym is None:
            check(f"{label} ELF symbol {name}", False, "missing")
            continue
        ok = sym["value"] == addr
        detail = f"{sym['value']:#010x} type={sym['type']} shndx={sym['shndx']}"
        if must_be_func:
            sec = (elf.sections[sym["shndx"]]
                   if sym["shndx"] < len(elf.sections) else None)
            ok = (ok and sym["type"] == STT_FUNC and sec is not None
                  and bool(sec["flags"] & SHF_EXECINSTR))
            detail += f" section={sec['name'] if sec else '?'}"
        else:
            ok = ok and sym["shndx"] != 0
        check(f"{label} ELF symbol {name}", ok, detail)
    return globals_


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xzp", required=True)
    ap.add_argument("--xzonn", required=True,
                    help="Xzonn clone (original arm9/text/overlay table)")
    ap.add_argument("--symbols",
                    help="nd_symbols.json from tools/gen_stub_addrs.py")
    ap.add_argument("--loader-elf",
                    help="pt_overlay_ldr.elf for exact stub addresses")
    ap.add_argument("--overlay-elf",
                    help="pt_overlay_0000.elf to bind --symbols to")
    ap.add_argument("--repo",
                    help="this repository (name tables, integrate.py)")
    ap.add_argument("--expect-commit",
                    help="metadata nameDisplayCommit must equal this")
    ap.add_argument("--strict", action="store_true",
                    help="require --symbols/--loader-elf/--overlay-elf/"
                         "--repo/--expect-commit (CI must use this so "
                         "exact checks cannot degrade silently)")
    args = ap.parse_args()

    if args.strict:
        missing = [flag for flag, value in (
            ("--symbols", args.symbols), ("--loader-elf", args.loader_elf),
            ("--overlay-elf", args.overlay_elf), ("--repo", args.repo),
            ("--expect-commit", args.expect_commit)) if not value]
        check("strict mode inputs complete", not missing,
              f"missing {missing}")
    symbols = None
    if args.symbols:
        symbols = json.loads(Path(args.symbols).read_text(encoding="utf-8"))
    loader_elf = overlay_elf = None
    if args.loader_elf:
        loader_elf = Elf(Path(args.loader_elf).read_bytes())
    if args.overlay_elf:
        overlay_elf = Elf(Path(args.overlay_elf).read_bytes())
    if not symbols:
        print("[verify] INFO no --symbols: exact overlay target checks "
              "degraded to range checks")
    if not loader_elf:
        print("[verify] INFO no --loader-elf: exact stub target checks "
              "degraded to range checks")

    # Symbols JSON is itself untrusted input (stale/hand-edited):
    # re-validate parity, range and distinctness before using it.
    if symbols:
        for group in ("hooks", "prologues", "wrappers"):
            addrs = list(symbols.get(group, {}).values())
            check(f"symbols JSON {group} sane",
                  bool(addrs)
                  and all(a & 1 and OVERLAY_LO <= (a & ~1) < OVERLAY_HI
                          for a in addrs)
                  and len(set(addrs)) == len(addrs),
                  " ".join(f"{a:#010x}" for a in addrs))
        magic_json = symbols.get("magic", 0)
        check("symbols JSON magic sane",
              magic_json % 4 == 0 and OVERLAY_LO <= magic_json < OVERLAY_HI,
              f"{magic_json:#010x}")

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
    check("file list exact, no duplicates",
          set(names) == EXPECTED_FILES and len(names) == len(EXPECTED_FILES),
          f"missing={sorted(EXPECTED_FILES - set(names))} "
          f"extra={sorted(set(names) - EXPECTED_FILES)} "
          f"entries={len(names)}")
    bad_golden = [n for n, digest in GOLDEN_FILES.items()
                  if n not in names
                  or hashlib.sha256(zf.read(n)).hexdigest() != digest]
    check("golden file manifest", not bad_golden,
          f"mismatch={bad_golden}")

    def find(suffix):
        hits = [n for n in names if n.endswith(suffix)]
        return hits[0] if hits else None

    # Metadata must trace the artifact to the expected commit.
    try:
        metadata = json.loads(zf.read("metadata.json").decode("utf-8"))
        commit = metadata.get("nameDisplayCommit", "")
        ok = bool(commit) and commit != "UNKNOWN"
        if args.expect_commit:
            ok = ok and commit == args.expect_commit
        check("metadata commit embedded", ok,
              f"nameDisplayCommit={commit!r}")
        check("metadata patch identity",
              metadata.get("nameDisplayPatch") == "platinum-cn-display"
              and metadata.get("id") == "xzonn-CPUJ",
              f"id={metadata.get('id')!r} "
              f"patch={metadata.get('nameDisplayPatch')!r}")
    except Exception as exc:  # noqa: BLE001
        check("metadata commit embedded", False, repr(exc))

    arm9_name = find("arm9.bin")
    check("arm9.bin present", arm9_name is not None)
    arm9 = zf.read(arm9_name)

    def at(addr, size):
        return arm9[addr - ARM9_BASE: addr - ARM9_BASE + size]

    loader_symbols = {}
    if loader_elf:
        # Exact addresses come from the trampolines themselves; the
        # ELF check then proves type/definedness at those addresses.
        expected = {}
        for addr, symbol in STUB_TRAMPOLINES:
            expected[symbol] = (struct.unpack_from("<I", at(addr, 8), 4)[0],
                                True)
        journal_decoded = bl_target(arm9, JOURNAL_BL_SITE[0] - ARM9_BASE)
        if journal_decoded:
            expected[JOURNAL_BL_SITE[2]] = (journal_decoded[0] | 1, True)
        globals_ = check_elf_symbols("loader", loader_elf, expected)
        loader_symbols = {name: sym["value"]
                          for name, sym in globals_.items()}
        for symbol in ("Pinyin_LoadOnce", "NameDisplay_StubFallbackOffsets",
                       "NameDisplay_StubState"):
            sym = globals_.get(symbol)
            check(f"loader ELF symbol {symbol} present",
                  sym is not None and sym["shndx"] != 0,
                  f"{sym['value']:#010x}" if sym else "missing")
        if "Pinyin_LoadOnce" in globals_:
            sym = globals_["Pinyin_LoadOnce"]
            check("Pinyin_LoadOnce is Thumb func in zero area",
                  sym["type"] == STT_FUNC and sym["value"] & 1
                  and LOADER_LO <= (sym["value"] & ~1) < LOADER_HI,
                  f"{sym['value']:#010x} type={sym['type']}")
        undef = [name for name in loader_elf.undefined()
                 if name not in ELF_UNDEFINED_OK]
        check("loader ELF no undefined symbols except ENTRY(_start)",
              not undef, f"{undef}")

    # Stub trampolines -> loader stub entries (exact when known),
    # and each entry must load its own selector then reach the
    # common path (a swapped selector passes every range check).
    stub_targets = []
    common_targets = set()
    for selector, (addr, symbol) in enumerate(STUB_TRAMPOLINES):
        b = at(addr, 8)
        target = struct.unpack_from("<I", b, 4)[0]
        stub_targets.append(target)
        ok = (b[:4] == bytes.fromhex("004b1847") and target & 1 and
              LOADER_LO <= (target & ~1) < LOADER_HI)
        if symbol in loader_symbols:
            ok = ok and target == (loader_symbols[symbol] | 1)
        check(f"stub trampoline {symbol}", ok,
              f"{b.hex()} -> {target:#010x}")
        entry = at(target & ~1, 4)
        hw1, hw2 = struct.unpack_from("<HH", entry, 0)
        sel_ok = hw1 == 0x2300 | selector
        branch_ok = hw2 >> 11 == 0b11100
        imm = hw2 & 0x7FF
        if imm & (1 << 10):
            imm -= 1 << 11
        if branch_ok:
            # Branch is at entry+2; PC = branch addr + 4.
            common_targets.add((target & ~1) + 6 + (imm << 1))
        sel_ok = sel_ok and branch_ok
        check(f"stub selector entry {symbol} loads selector {selector}",
              sel_ok, entry.hex())
    check("stub trampoline targets distinct",
          len(set(stub_targets)) == len(stub_targets))
    check("stub selectors reach one common path",
          len(common_targets) == 1
          and LOADER_LO <= next(iter(common_targets)) < LOADER_HI,
          " ".join(f"{t:#010x}" for t in sorted(common_targets)))

    # Journal unpack BL site -> stub selector 6 entry, which loads
    # selector 6 and falls through into the common path (push).
    journal_site, journal_orig, journal_symbol = JOURNAL_BL_SITE
    decoded = bl_target(arm9, journal_site - ARM9_BASE)
    journal_target, journal_blx = decoded if decoded else (None, None)
    journal_ok = (journal_target is not None and not journal_blx
                  and journal_target != journal_orig
                  and LOADER_LO <= journal_target < LOADER_HI)
    if journal_symbol in loader_symbols:
        journal_ok = journal_ok and \
            journal_target == (loader_symbols[journal_symbol] & ~1)
    check(f"journal BL site -> {journal_symbol} (BL encoding)",
          journal_ok,
          f"-> {journal_target:#010x} blx={journal_blx}"
          if journal_target else "not a BL")
    if journal_target and LOADER_LO <= journal_target < LOADER_HI:
        entry = at(journal_target, 4)
        hw1, hw2 = struct.unpack_from("<HH", entry, 0)
        check("stub selector entry journal loads selector 6, "
              "falls through to common",
              hw1 == 0x2306 and hw2 == 0xB51F
              and len(common_targets) == 1
              and journal_target + 2 == next(iter(common_targets)),
              entry.hex())

    # Record trampolines -> overlay prologues; each prologue must be
    # the full r3/lr/r4/sp restoring sequence ending in bx ip with
    # the pool word naming its own C wrapper (a swapped wrapper or
    # a dropped pool +1 passes a pattern count but crashes).
    record_targets = []
    prologue_pools = []
    for addr, symbol, wrapper in RECORD_TRAMPOLINES:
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

    overlay_name = find("overlay_0000.bin")
    check("overlay_0000.bin present", overlay_name is not None)
    overlay = zf.read(overlay_name)
    overlay_end = OVERLAY_LO + len(overlay)

    def ov_at(addr, size):
        return overlay[addr - OVERLAY_LO: addr - OVERLAY_LO + size]

    for (addr, symbol, wrapper), target in zip(RECORD_TRAMPOLINES,
                                               record_targets):
        body = ov_at(target & ~1, 24)
        # push{r4}; ldr r4,[sp,#8]; mov lr,r4; ldr r3,[sp,#4];
        # ldr r4,[pc,#imm]; mov ip,r4; pop{r4}; add sp,#8; bx ip; nop
        template_ok = template_match(
            body, 0, "10b4029ca646019b004ca44610bc02b06047c046",
            wildcard_bytes={8})
        pool = struct.unpack_from("<I", body, 20)[0] if len(body) == 24 else 0
        prologue_pools.append(pool)
        pool_ok = bool(pool & 1) and OVERLAY_LO <= (pool & ~1) < overlay_end
        if symbols and wrapper in symbols.get("wrappers", {}):
            pool_ok = pool_ok and pool == symbols["wrappers"][wrapper]
        check(f"record prologue {symbol} sequence + wrapper pool",
              template_ok and pool_ok,
              f"{body.hex()} pool {pool:#010x} -> {wrapper}")
    check("record prologue wrapper pools distinct",
          len(set(prologue_pools)) == len(prologue_pools))

    # Call-site BL rewrites -> record wrappers. Encoding must be
    # BL: a BLX here would switch to ARM state in the overlay.
    for site, orig, wrapper in CALL_SITES:
        decoded = bl_target(arm9, site - ARM9_BASE)
        target, is_blx = decoded if decoded else (None, None)
        ok = (target is not None and not is_blx and target != orig and
              OVERLAY_LO <= target < overlay_end)
        if symbols and wrapper in symbols.get("wrappers", {}):
            ok = ok and target == (symbols["wrappers"][wrapper] & ~1)
        check(f"call site {site:#010x} -> {wrapper} (BL encoding)", ok,
              f"-> {target:#010x} blx={is_blx}" if target else "not a BL")

    tv = struct.unpack_from("<I", arm9, 0x020EF67C - ARM9_BASE)[0]
    tv_ok = tv != 0x0206CEF9 and tv & 1 and OVERLAY_LO <= (tv & ~1) < overlay_end
    if symbols:
        tv_ok = tv_ok and tv == symbols["wrappers"]["NameDisplay_TVLoadMessage"]
    check("TV table pointer rewritten", tv_ok, f"{tv:#010x}")

    # Overlay magic + dispatch table in selector order.
    magic_bytes = struct.pack("<I", MAGIC)
    magic_off = overlay.find(magic_bytes)
    check("module magic in overlay",
          magic_off >= 0 and overlay.count(magic_bytes) == 1
          and magic_off % 4 == 0,
          f"overlay size {len(overlay)} magic offset {magic_off}")
    magic_ram = None
    if magic_off >= 0:
        magic_ram = OVERLAY_LO + magic_off
        table = struct.unpack_from("<7I", overlay, magic_off + 4)
        table_ok = (all(t & 1 and OVERLAY_LO <= (t & ~1) < overlay_end
                        for t in table) and len(set(table)) == 7)
        if symbols:
            expected = tuple(symbols["hooks"][name]
                             for name in symbols["hook_order"])
            table_ok = table_ok and table == expected
        check("hook dispatch table after magic (selector order)",
              table_ok, " ".join(f"{t:#010x}" for t in table))
        if symbols:
            check("magic address exact", magic_ram == symbols["magic"],
                  f"{magic_ram:#010x} vs {symbols['magic']:#010x}")

    # Replay wrappers: exact templates + entry pool words, once each.
    replay_templates = (
        ("get replay wrapper",
         "f0b583b00191011c004b1847" + struct.pack("<I", 0x02073E61).hex()),
        ("set replay wrapper",
         "f8b594b00191011c004b1847" + struct.pack("<I", 0x02074569).hex()),
    ) + tuple(
        (f"record replay {addr:#010x}",
         entry_hex + "004b1847"
         + struct.pack("<I", addr + 12 + 1).hex())
        for addr, entry_hex in RECORD_ENTRY_BYTES.items())
    for label, template_hex in replay_templates:
        count = overlay.count(bytes.fromhex(template_hex))
        check(f"overlay {label} exact, once", count == 1, f"found {count}")

    # Call-target whitelist + parity scan over the whole overlay.
    # The overlay also contains Xzonn's ARM entry code and data, so
    # the scan is scoped by target range: BLX into arm9 is only
    # legal to the ARM whitelist; BL out of the overlay file is
    # only legal to a whitelisted import; BL/BLX into the overlay
    # BSS gap (past the file, below OVERLAY_HI) is never legal.
    # Xzonn imports come from its symbols_Pt.ld (integrated clone:
    # our appended block is in there too, addr|1 like Xzonn's).
    xzonn = Path(args.xzonn)
    ld_imports = {}
    symbols_ld = xzonn / "asm/pinyin_keyboard/common/symbols_Pt.ld"
    if symbols_ld.exists():
        ld_imports = parse_symbols_ld(
            symbols_ld.read_text(encoding="utf-8"))
    allowed_bl = set(THUMB_IMPORTS)
    allowed_bl |= {v & ~1 for v in ld_imports.values()
                   if ARM9_BASE <= (v & ~1) < OVERLAY_LO}
    allowed_bl -= ARM_IMPORTS
    blx_hits, bl_arm_hits, bl_unknown, bl_bss = [], [], [], []
    bl_import_hits = 0
    for off in range(0, len(overlay) - 3, 2):
        decoded = bl_target(overlay, off, base=OVERLAY_LO)
        if not decoded:
            continue
        target, is_blx = decoded
        site = OVERLAY_LO + off
        if is_blx:
            if ARM9_BASE <= target < OVERLAY_LO \
                    and target not in ARM_IMPORTS:
                blx_hits.append((site, target))
            elif overlay_end <= target < OVERLAY_HI:
                bl_bss.append((site, target))
        else:
            if target in ARM_IMPORTS:
                bl_arm_hits.append((site, target))
            elif overlay_end <= target < OVERLAY_HI:
                bl_bss.append((site, target))
            elif not OVERLAY_LO <= target < overlay_end:
                if target in allowed_bl:
                    bl_import_hits += 1
                elif ARM9_BASE <= target < OVERLAY_HI:
                    bl_unknown.append((site, target))
    check("no BLX into Thumb/arm9 code", not blx_hits,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in blx_hits))
    check("no BL into ARM-state imports", not bl_arm_hits,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in bl_arm_hits))
    check("overlay BL targets whitelisted", not bl_unknown,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in bl_unknown))
    check("no BL/BLX into overlay BSS gap", not bl_bss,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in bl_bss))
    check("module calls Thumb imports via BL", bl_import_hits > 0,
          f"{bl_import_hits} BL call sites to whitelisted imports")

    # Overlay ELF binding: symbols JSON must match the ELF that was
    # actually linked (stale JSON from a previous link fails here),
    # module functions must be STT_FUNC in an executable section,
    # and undefined symbols may only be linker-script imports.
    if overlay_elf and symbols:
        expected = {}
        for group in ("hooks", "prologues", "wrappers"):
            for name, addr in symbols.get(group, {}).items():
                expected[name] = (addr, True)
        expected["NameDisplay_Magic"] = (symbols["magic"], False)
        check_elf_symbols("overlay", overlay_elf, expected)
        magic_word = overlay_elf.bytes_at(
            symbols["magic"], 4 * (len(symbols["hook_order"]) + 1))
        table_expected = struct.pack(
            f"<{len(symbols['hook_order']) + 1}I", MAGIC,
            *[symbols["hooks"][n] for n in symbols["hook_order"]])
        check("overlay ELF magic + dispatch words",
              magic_word == table_expected,
              magic_word.hex() if magic_word else "not in ELF sections")
        undef = overlay_elf.undefined()
        check("overlay ELF undefined symbols are ld imports only",
              all(name in ld_imports or name in ELF_UNDEFINED_OK
                  for name in undef),
              f"undefined={undef}")
        # Absolute import symbols in the ELF must be addr|1:
        # GNU ld treats an even absolute symbol as ARM and encodes
        # Thumb calls to it as BLX (build #5, 17 sites), while
        # Xzonn's addr|1 imports in the same link encode as BL
        # (10 sites). Scoped to our imports; the BLX scan above
        # covers the encoded outcome for every import.
        globals_ = overlay_elf.global_symbols()
        wrong_abs = sorted(
            name for name in MODULE_IMPORT_DEFS
            if name in globals_
            and globals_[name]["shndx"] == SHN_ABS
            and globals_[name]["value"] != MODULE_IMPORT_DEFS[name])
        check("overlay ELF module imports exact addr|1 (Thumb)",
              not wrong_abs, f"{wrong_abs}")
        if symbols.get("elf_sha256") and args.overlay_elf:
            digest = hashlib.sha256(
                Path(args.overlay_elf).read_bytes()).hexdigest()
            check("symbols JSON bound to overlay ELF hash",
                  digest == symbols["elf_sha256"], digest)

    # Loading stub in the arm9 zero area.
    zero = at(LOADER_LO, 0x12C)
    nonzero = [i for i, byte in enumerate(zero) if byte]
    extent = (max(nonzero) + 1) if nonzero else 0
    check("loader+stub fits zero area", 0 < extent <= 0x12C,
          f"nonzero extent {extent} / 300")
    pool_words = [("full magic value", MAGIC), ("rival offset", 0x724),
                  ("String_ToChars", 0x020239E4 + 1),
                  ("journal unpack original", 0x0202C0F4 + 1)]
    pool_words += [(f"fallback tail {e:#010x}|1", e + 1)
                   for e in ORIG_ENTRY8]
    if magic_ram is not None:
        pool_words.append(("magic address", magic_ram))
    for label, value in pool_words:
        count = zero.count(struct.pack("<I", value))
        check(f"stub pool word {label} exactly once", count == 1,
              f"{value:#010x} count {count}")
    # No BL/BLX in the zero area may target an original entry+8:
    # fallback tails are ldr/bx so the saved-lr return path is not
    # overwritten (and BLX would switch to ARM state in Thumb code).
    stub_bl_hits = []
    for off in range(0, 0x12C - 3, 2):
        decoded = bl_target(zero, off, base=LOADER_LO)
        if decoded and decoded[0] in ORIG_ENTRY8:
            stub_bl_hits.append((LOADER_LO + off, decoded[0]))
    check("no BL/BLX fallback tail in stub", not stub_bl_hits,
          " ".join(f"{s:#010x}->{t:#010x}" for s, t in stub_bl_hits))
    if loader_symbols:
        table_addr = loader_symbols.get(
            "NameDisplay_StubFallbackOffsets", 0) & ~1
        # Odd address (table+7): exact symbol value, no Thumb mask.
        state_addr = loader_symbols.get("NameDisplay_StubState", 0)
        check("stub state byte at fallback table + 7",
              table_addr != 0 and state_addr == table_addr + 7,
              f"table {table_addr:#010x} state {state_addr:#010x}")
        if LOADER_LO <= table_addr < LOADER_HI:
            offsets = zero[table_addr - LOADER_LO:
                           table_addr - LOADER_LO + 8]
            targets = [table_addr + b for b in offsets[:7]]
            check("stub fallback offsets decode + state starts 0",
                  len(offsets) == 8
                  and all(b & 1 for b in offsets[:7])
                  and all(LOADER_LO <= (t & ~1) < LOADER_HI for t in targets)
                  and len(set(targets)) == 7
                  and offsets[7:8] == b"\0",
                  " ".join(f"{t:#010x}" for t in targets)
                  + f" state {offsets[7:8].hex()}")
            # Fallback replay blocks, in selector order. Literal-
            # load immediates are wildcarded (layout-dependent);
            # everything else, incl. push lists and stack adjust,
            # must match the replayed original entry exactly.
            fallback_templates = (
                ("get", "f0b583b00191011c004b1847", {8}),
                ("set", "f8b594b00191011c004b1847", {8}),
                ("rival getter", "004940187047", {0}),
                ("rival setter", "004bc018", {0}),
                ("player setter", "0300080019000822004b1847", {8}),
                ("player template", "38b5050010000c00004b1847", {8}),
                ("journal unpack", "004b1847", {0}),
            )
            for (label, template_hex, wild), target in zip(
                    fallback_templates, targets):
                body = at(target & ~1, len(template_hex) // 2)
                check(f"stub fallback block {label} template",
                      template_match(body, 0, template_hex, wild),
                      f"{target:#010x} {body.hex()}")

    # arm9 confinement vs the Japanese original.
    try:
        original_arm9 = (xzonn / "original_files/Pt/Pt/arm9.bin").read_bytes()
        check("arm9 length equals original",
              len(arm9) == len(original_arm9),
              f"{len(arm9)} vs {len(original_arm9)}")
        stray = []
        for i in range(min(len(arm9), len(original_arm9))):
            if arm9[i] != original_arm9[i]:
                addr = ARM9_BASE + i
                if not any(lo <= addr < hi for lo, hi in ALLOWED_ARM9_DIFF):
                    stray.append(addr)
        check("arm9 diff confined to allowed ranges", not stray,
              " ".join(f"{a:#010x}" for a in stray[:16])
              + (f" (+{len(stray) - 16} more)" if len(stray) > 16 else ""))
    except Exception as exc:  # noqa: BLE001
        check("arm9 confinement check ran", False, repr(exc))

    # Overlay table: all entries sane; untouched entries identical
    # to the original; overlay 0 size exact; sinit pointers land
    # where the loader/static-init contract requires.
    try:
        table_data = zf.read("overarm9.bin")
        original_table = (xzonn / "original_files/Pt/Pt/overarm9.bin").read_bytes()
        check("overlay table size", len(table_data) % 32 == 0
              and len(table_data) == len(original_table),
              f"{len(table_data)} vs original {len(original_table)}")
        entries, original_entries = {}, {}
        for off in range(0, len(table_data), 32):
            entry = struct.unpack_from("<8I", table_data, off)
            entries[entry[0]] = entry
        for off in range(0, len(original_table), 32):
            entry = struct.unpack_from("<8I", original_table, off)
            original_entries[entry[0]] = entry
        check("overlay table ids match original",
              set(entries) == set(original_entries))
        untouched_bad = [i for i in entries
                         if i not in CHANGED_OVERLAY_ENTRIES
                         and entries[i] != original_entries.get(i)]
        check("untouched overlay entries identical to original",
              not untouched_bad, f"{untouched_bad}")
        insane = []
        for i, e in entries.items():
            if e[1] % 4 or e[2] % 4 or e[3] % 4 or e[6] != i \
                    or not (e[4] == e[5] == 0
                            or e[1] <= e[4] <= e[5] <= e[1] + e[2] + e[3]
                            or i == 60):
                insane.append(i)
        check("overlay table entries sane", not insane, f"{insane}")
        e0 = entries[0]
        check("overlay 0 table entry exact size",
              e0[1] == OVERLAY_LO and e0[2] == len(overlay) and e0[6] == 0
              and e0[1] <= e0[4] < e0[5] <= e0[1] + e0[2],
              f"ram {e0[1]:#010x} size {e0[2]:#x} bss {e0[3]:#x} "
              f"sinit {e0[4]:#010x}..{e0[5]:#010x} file {e0[6]}")
        sinit_words = [struct.unpack_from("<I", overlay, a - OVERLAY_LO)[0]
                       for a in range(e0[4], e0[5], 4)]
        check("overlay 0 sinit pointers into overlay",
              bool(sinit_words)
              and all(OVERLAY_LO <= (w & ~1) < overlay_end
                      for w in sinit_words),
              " ".join(f"{w:#010x}" for w in sinit_words))
        # Arena-low (arm9 word at 0x020C27AC, bumped by
        # install_keyboard) must sit exactly at the 16-aligned end
        # of overlay 0 RAM+BSS: lower would let the heap overwrite
        # the module, higher wastes heap. Build #5: end 0x02277688,
        # arena-low 0x02277690.
        arena_lo = struct.unpack_from(
            "<I", arm9, 0x020C27AC - ARM9_BASE)[0]
        arena_expected = (e0[1] + e0[2] + e0[3] + 15) & ~15
        check("arena-low == align16(overlay 0 ram+size+bss)",
              arena_lo == arena_expected,
              f"arena-low {arena_lo:#010x} expected "
              f"{arena_expected:#010x}")
        e60 = entries[60]
        sinit60 = struct.unpack_from("<I", arm9, e60[4] - ARM9_BASE)[0] \
            if ARM9_BASE <= e60[4] < ARM9_BASE + len(arm9) else 0
        check("overlay 60 table entry + sinit word in zero area",
              e60[6] == 60 and LOADER_LO <= e60[4] < LOADER_HI
              and e60[5] == e60[4] + 4
              and sinit60 & 1 and LOADER_LO <= (sinit60 & ~1) < LOADER_HI,
              f"sinit {e60[4]:#010x}..{e60[5]:#010x} word {sinit60:#010x}")
        for i in (16, 62, 88, 94, 97):
            e, o = entries[i], original_entries[i]
            check(f"overlay {i} ram/sinit/file unchanged vs original",
                  e[1] == o[1] and e[4] == o[4] and e[5] == o[5]
                  and e[6] == o[6] and e[7] == e[2],
                  f"size {e[2]:#x} field7 {e[7]:#x}")
    except Exception as exc:  # noqa: BLE001
        check("overlay table checks ran", False, repr(exc))

    # Font archive hash: recorded, not asserted (Windows rendering).
    font_name = find("pl_font.narc")
    if font_name:
        font_hash = hashlib.sha256(zf.read(font_name)).hexdigest()
        print(f"[verify] INFO font sha256={font_hash} "
              f"build4={FONT_SHA256_BUILD4} "
              f"match={font_hash == FONT_SHA256_BUILD4}")

    # Text banks: counts, golden hashes, 369 stays Japanese. (The
    # golden manifest above additionally pins the whole archive,
    # so every other bank is covered too.)
    try:
        msg_name = find("pl_msg.narc")
        built_files = narc_files(zf.read(msg_name))
        original_files = narc_files(
            (xzonn / "original_files/Pt/data/msgdata/pl_msg.narc").read_bytes())
        check("text 369 stays Japanese",
              built_files[369] == original_files[369])
        for bank, entries_count in ((369, 8), (408, 496), (421, 90)):
            data = built_files[bank]
            count = struct.unpack_from("<H", data, 0)[0]
            digest = hashlib.sha256(data).hexdigest()
            check(f"text {bank} golden hash + {entries_count} entries",
                  count == entries_count and digest == GOLDEN_BANKS[bank],
                  f"{len(data)} bytes count {count} sha256={digest}")
        check("text 408/421 differ from Japanese original",
              built_files[408] != original_files[408]
              and built_files[421] != original_files[421])
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        check("text bank check ran", False, repr(exc))

    # Repository-side gates: name tables valid + present in the
    # overlay bytes; integrate.py imports match THUMB_IMPORTS.
    if args.repo:
        repo = Path(args.repo)
        try:
            check_name_tables(repo, overlay)
            integrate_text = (repo / "tools/integrate.py").read_text(
                encoding="utf-8")
            block = integrate_text.split('SYMBOLS_Pt_EXTRA = """', 1)[1] \
                .split('"""', 1)[0]
            imports = parse_symbols_ld(block)
            check("integrate.py imports == MODULE_IMPORT_DEFS (addr|1)",
                  imports == MODULE_IMPORT_DEFS,
                  " ".join(f"{k}={v:#010x}"
                           for k, v in sorted(imports.items())))
        except Exception as exc:  # noqa: BLE001
            check("repository gates ran", False, repr(exc))

    if failures:
        print(f"[verify] {len(failures)} FAILURES: {failures}")
        sys.exit(1)
    print("[verify] all static checks passed (emulator testing still required)")


def parse_name_header(path, row_len):
    """Rows of hex charcodes from a generated name-table header."""
    text = path.read_text(encoding="utf-8")
    rows = []
    for body in re.findall(r"\{\s*((?:0x[0-9A-Fa-f]{4},\s*)+"
                           r"0x[0-9A-Fa-f]{4})\s*\}", text):
        codes = [int(c, 16) for c in re.findall(r"0x[0-9A-Fa-f]{4}", body)]
        if len(codes) == row_len:
            rows.append(tuple(codes))
    return rows


def check_name_tables(repo, overlay):
    jp_rows = parse_name_header(repo / "src/jp_species_names.h", 6)
    check("jp species table header shape", len(jp_rows) == 496,
          f"{len(jp_rows)} rows")
    jp_ok = all(
        row[-1] == 0xFFFF
        and 0xFFFF not in row[:row.index(0xFFFF)]
        and all(c == 0xFFFF for c in row[row.index(0xFFFF):])
        and row[0] != 0xFFFF
        for row in jp_rows)
    check("jp species table EOS padding", jp_ok)
    check("jp species names unique", len(set(jp_rows)) == len(jp_rows))
    blob = b"".join(struct.pack("<6H", *row) for row in jp_rows)
    check("jp species table bytes in overlay exactly once",
          overlay.count(blob) == 1, f"{len(blob)} bytes")

    preset_text = (repo / "src/preset_names.h").read_text(encoding="utf-8")
    pairs = []
    for jp_body, cn_body in re.findall(
            r"\{\s*\{\s*((?:0x[0-9A-Fa-f]{4},\s*)+0x[0-9A-Fa-f]{4})\s*\},"
            r"\s*\{\s*((?:0x[0-9A-Fa-f]{4},\s*)+0x[0-9A-Fa-f]{4})\s*\}\s*\}",
            preset_text):
        pairs.append(tuple(
            tuple(int(c, 16) for c in re.findall(r"0x[0-9A-Fa-f]{4}", body))
            for body in (jp_body, cn_body)))
    check("preset table header shape", len(pairs) == 48
          and all(len(jp) == 8 and len(cn) == 8 for jp, cn in pairs),
          f"{len(pairs)} pairs")
    jp_set = {jp for jp, _ in pairs}
    cn_set = {cn for _, cn in pairs}
    check("preset names unique + cross-disjoint",
          len(jp_set) == len(pairs) and len(cn_set) == len(pairs)
          and not jp_set & cn_set)
    blob = b"".join(struct.pack("<16H", *(jp + cn)) for jp, cn in pairs)
    check("preset table bytes in overlay exactly once",
          overlay.count(blob) == 1, f"{len(blob)} bytes")


if __name__ == "__main__":
    main()
