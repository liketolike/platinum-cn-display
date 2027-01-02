#!/usr/bin/env python3
"""Verify a built Patch-<game>.xzp (default Platinum) (static checks only - not a substitute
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
  encode as BL, never BLX-immediate. Build #5 (imports at even
  addresses, plain externs) encoded all 17 module calls as BLX
  and switched to ARM state in Thumb code (black screen on
  continue, freeze after naming). Parity alone is NOT the fix:
  build #9 defined the imports addr|1 and still got 17 BLX,
  while Xzonn's imports in the same link encode as BL. The
  difference is symbol type: Xzonn defines imports as naked
  Thumb functions (STT_FUNC) whose value symbols_Pt.ld overrides
  to addr|1; a plain extern is NOTYPE, the absolute assignment
  stays NOTYPE, and GNU ld --use-blx treats NOTYPE as ARM.
  src/imports.c therefore naked-defines all 11 module imports
  exactly like Xzonn, and the overlay-ELF gate below asserts
  each import symbol is present, STT_FUNC, SHN_ABS, exact
  addr|1 - a missing/NOTYPE import fails here, not on hardware.
  The even FS_LoadOverlay (ARM) correctly encodes as BLX in
  the loader. Generalized: no BLX-immediate anywhere in overlay 0 may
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
  Xzonn/module ones identical to the original table, module
  overlay size exact and field 7 (compressed size) cleared,
  upstream field 7 matching the retail compression mode
  (uncompressed DP/Pt: field7 == size; compressed HGSS:
  0x01000000 | compressed file length), static-init pointers
  land where they must. Zip members are looked up by exact
  path, never by suffix.
- Repository gates: imports.c naked-defines exactly the game's
  module imports (conditional guards honoured), and
  integrate.py inserts the variant define only after the
  upstream Makefile CFLAGS := assignment (B1).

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
import game_config as gc  # noqa: E402


# Per-game configuration (tools/game_config.py) and golden
# manifest (tools/golden/<game>.json). Module-level values default
# to Platinum so existing imports (mutation harness) keep working;
# main() rebinds them from --game.
CFG, GROUP = gc.load_game("Pt")
GOLDEN = gc.load_golden(Path(__file__).resolve().parent.parent, "Pt")

ARM9_BASE = gc.ARM9_BASE
MAGIC = gc.MAGIC


def _derive(cfg, group, golden):
    """Config-derived verify constants for one game."""
    d = {}
    d["LOADER_LO"] = group.loader_addr
    d["LOADER_HI"] = group.loader_addr + group.loader_cap
    d["OVERLAY_LO"] = group.overlay_addr
    d["OVERLAY_HI"] = 0x02400000
    d["STUB_TRAMPOLINES"] = tuple(
        (addr, symbol) for addr, symbol, _ in cfg.stub_trampolines)
    d["RECORD_TRAMPOLINES"] = tuple(
        (addr, prologue, wrapper)
        for addr, prologue, wrapper, _ in cfg.record_trampolines)
    d["CALL_SITES"] = cfg.call_sites
    d["JOURNAL_BL_SITE"] = cfg.journal_bl_site
    d["ORIG_ENTRY8"] = cfg.orig_entry8
    d["MODULE_IMPORTS"] = dict(cfg.module_imports)
    d["THUMB_IMPORTS"] = set(cfg.module_imports.values())
    d["MODULE_IMPORT_DEFS"] = {name: addr | 1
                               for name, addr in cfg.module_imports.items()}
    d["ARM_IMPORTS"] = {cfg.fs_load_overlay}
    d["RECORD_ENTRY_BYTES"] = {
        addr: entry for addr, _, _, entry in cfg.record_trampolines}
    allowed = ([(addr, addr + 8) for addr, _ in d["STUB_TRAMPOLINES"]]
               + [(addr, addr + 12)
                  for addr, _, _ in d["RECORD_TRAMPOLINES"]]
               + [(site, site + 4) for site, _, _ in cfg.call_sites])
    if cfg.journal_bl_site:
        allowed.append((cfg.journal_bl_site[0],
                        cfg.journal_bl_site[0] + 4))
    if cfg.tv_table_ptr:
        allowed.append((cfg.tv_table_ptr, cfg.tv_table_ptr + 4))
    if group.loader_kind == "arm9_zero_sinit":
        allowed.append((group.loader_addr,
                        group.loader_addr + group.loader_cap))
    allowed.append((cfg.arena_lo_addr, cfg.arena_lo_addr + 4))
    if golden:
        allowed += [tuple(int(x, 16) for x in r)
                    for r in golden.get("allowed_arm9_diff_extra", [])]
    d["ALLOWED_ARM9_DIFF"] = tuple(allowed)
    d["EXPECTED_FILES"] = (set(golden["expected_files"])
                           if golden else set())
    d["GOLDEN_FILES"] = golden["golden_files"] if golden else {}
    d["GOLDEN_BANKS"] = ({int(k): v for k, v in
                          golden["golden_banks"].items()}
                         if golden else {})
    d["CHANGED_OVERLAY_ENTRIES"] = (
        set(golden["changed_overlay_entries"]) if golden else set())
    return d


globals().update(_derive(CFG, GROUP, GOLDEN))
ELF_UNDEFINED_OK = {"_start"}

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


def overlay_e7_ok(entry, original, file_len):
    """Overlay-table field 7 (compressed-size) semantics.

    Retail DP/Pt entries carry 0 (uncompressed); ndspy's
    saveOverlayTable rewrites patched uncompressed overlays with
    field7 == ram_size == file length. Retail HGSS entries are
    compressed: field7 == 0x01000000 | compressed_file_length,
    and the .xzp overlay file holds exactly that many compressed
    bytes (< ram_size). The module overlay is written by
    install_keyboard with field7 == 0 and an uncompressed file
    (checked separately at the module-entry gate). Anything else
    means the loader would decompress the wrong byte count."""
    e7, ram_size = entry[7], entry[2]
    if original[7] >> 24 == 1:
        return (e7 >> 24 == 1
                and (e7 & 0xFFFFFF) == file_len
                and file_len < ram_size)
    return e7 == ram_size == file_len


def imports_c_defined(text, features):
    """IMPORT-defined names in src/imports.c for one variant,
    honouring the #if ND_HAS_FRONTIER/TV/JOURNAL guards, plus
    whether the IMPORT macro really is naked+used. A plain
    regex over the file finds all 11 names for every game and
    cannot prove the per-game set is exact."""
    guard_feature = {"ND_HAS_FRONTIER": "frontier",
                     "ND_HAS_TV": "tv",
                     "ND_HAS_JOURNAL": "journal"}
    defined = set()
    active = [True]
    for line in text.splitlines():
        stripped = line.strip()
        m = re.match(r"#if\s+(\w+)$", stripped)
        if m and m.group(1) in guard_feature:
            active.append(active[-1]
                          and guard_feature[m.group(1)] in features)
            continue
        if stripped == "#endif" and len(active) > 1:
            active.pop()
            continue
        if active[-1]:
            m = re.match(r"IMPORT\b[^;{]*?\b([A-Za-z_]\w*)\s*\(",
                         stripped)
            if m:
                defined.add(m.group(1))
    macro = re.search(r"(?m)^#define IMPORT\s+(.+)$", text)
    naked = bool(macro and "naked" in macro.group(1)
                 and "used" in macro.group(1))
    return defined, naked


def integrate_cflags_order_ok(text):
    """B1 gate: in tools/integrate.py, each Makefile variant
    define (CFLAGS += -D{variant_define}) must be inserted by a
    patch anchored on the upstream CFLAGS := line itself, never
    with the C_SRCS/ASM_SRCS additions before it (the upstream
    CFLAGS := assignment overwrote the define, so DP/HGSS
    overlay code compiled with Platinum defaults)."""
    anchors = ('"CFLAGS  := -g', '"CFLAGS\\t:= -g')
    for anchor in anchors:
        at = text.find(anchor)
        if at < 0:
            return False
        # The insertion following this anchor must add the define.
        if "CFLAGS" not in text[at:at + 900] or \
                "+= -D{variant_define}" not in text[at:at + 900]:
            return False
    # The ASM_SRCS source-addition patch must not carry CFLAGS.
    at = text.find('"ASM_SRCS:= $(PINYIN_SOURCE_DIR)')
    if at < 0:
        return False
    segment = text[at:text.find("\n        dry)", at)]
    return "CFLAGS" not in segment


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


def blz_decompress(data: bytes):
    """NitroSDK BLZ decompression; None when data is not compressed.

    Footer (last 8 bytes): u24 compressed length, u8 header
    length, u32 extra size. The compressed stream is stored
    backwards and only covers the tail of the file; the head
    passes through uncompressed.
    """
    if len(data) < 8 or data[-4:] == b"\x00\x00\x00\x00":
        return None
    word, extra = struct.unpack_from("<2I", data, len(data) - 8)
    header_len = word >> 24
    compressed_len = word & 0xFFFFFF
    if header_len < 8 or compressed_len > len(data) \
            or compressed_len < header_len:
        return None
    if any(b != 0xFF for b in data[-header_len:-8]):
        return None
    passthrough = len(data) - compressed_len
    comp = data[passthrough:len(data) - header_len]
    out = bytearray(len(data) + extra - passthrough)
    written = 0
    read = 0
    while written < len(out):
        if read >= len(comp):
            raise ValueError("BLZ stream underrun")
        flags = comp[-1 - read]
        read += 1
        for bit in range(7, -1, -1):
            if written >= len(out):
                break
            if flags & (1 << bit):
                if read + 1 >= len(comp) + 1:
                    raise ValueError("BLZ stream underrun")
                b0 = comp[-1 - read]
                b1 = comp[-2 - read]
                read += 2
                length = (b0 >> 4) + 3
                disp = (((b0 & 0x0F) << 8) | b1) + 3
                if disp > written:
                    disp = 2
                for i in range(length):
                    if written >= len(out):
                        break
                    out[-1 - written] = out[-1 - (written - disp)]
                    written += 1
            else:
                if read >= len(comp):
                    raise ValueError("BLZ stream underrun")
                out[-1 - written] = comp[-1 - read]
                read += 1
                written += 1
    return data[:passthrough] + bytes(out)


def parse_arm9(data: bytes):
    """Split an arm9.bin into (main section bytes, sections).

    sections is a list of (ram_address, data, bss_size) including
    the main section first. Handles the compressed HGSS arm9 and
    autoload sections (DP/HGSS loader), so callers never assume
    file offset == RAM offset. Layout follows ndspy code.py:
    12-byte tail, whole-file BLZ decompression, code-settings
    block before the 21 06 C0 DE DE C0 06 21 magic, autoload
    table inside the main section, autoload payloads after the
    settings block.
    """
    if len(data) < 12 or data[-12:-8] != bytes.fromhex("2106c0de"):
        raise ValueError("arm9 code-settings tail missing")
    body = data[:-12]
    decompressed = blz_decompress(body)
    if decompressed is not None:
        body = decompressed
    magic = bytes.fromhex("2106c0dedec00621")
    at = body.find(magic, 0, 0x8000)
    if at < 0x1C:
        raise ValueError("arm9 code settings magic not found")
    settings = at - 0x1C
    (table_begin, table_end, data_begin) = struct.unpack_from(
        "<3I", body, settings)
    main = body[:data_begin - ARM9_BASE]
    sections = [(ARM9_BASE, main, 0)]
    payload = data_begin - ARM9_BASE
    for off in range(table_begin - ARM9_BASE,
                     table_end - ARM9_BASE, 12):
        ram, size, bss = struct.unpack_from("<3I", body, off)
        sections.append((ram, body[payload:payload + size], bss))
        payload += size
    return main, sections

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default="Pt", choices=sorted(gc.GAMES),
                    help="game to verify (default Pt)")
    ap.add_argument("--golden-mode", choices=("require", "bootstrap"),
                    default="require",
                    help="require: fail when no golden manifest is "
                         "pinned for --game; bootstrap: structural "
                         "checks only and print candidate golden "
                         "data (artifact NOT releasable)")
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

    global CFG, GROUP, GOLDEN
    CFG, GROUP = gc.load_game(args.game)
    GOLDEN = gc.load_golden(
        args.repo or Path(__file__).resolve().parent.parent, args.game)
    globals().update(_derive(CFG, GROUP, GOLDEN))
    cfg, group, golden = CFG, GROUP, GOLDEN
    bootstrap = golden is None
    if bootstrap:
        print(f"[verify] BOOTSTRAP: no golden manifest for {args.game}; "
              "structural checks only, artifact NOT releasable")
        if args.golden_mode == "require":
            check(f"golden manifest pinned for {args.game}", False,
                  f"tools/golden/{args.game}.json missing; bootstrap, "
                  "review gen_golden output, pin it, re-verify")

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
        for sym_group in ("hooks", "prologues", "wrappers"):
            addrs = list(symbols.get(sym_group, {}).values())
            check(f"symbols JSON {sym_group} sane",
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
    if bootstrap:
        core = {"arm9.bin", "overarm9.bin", "metadata.json",
                f"data/{group.msg_archive}",
                f"data/{group.font_archive}",
                f"overlay/overlay_{group.overlay_id:04d}.bin"}
        print(f"[verify] candidate expected_files: {sorted(set(names))}")
        duplicates = sorted({n for n in names if names.count(n) > 1})
        check("file list exact, no duplicates",
              core <= set(names) and len(names) == len(set(names)),
              f"bootstrap core missing={sorted(core - set(names))} "
              f"duplicates={duplicates}")
    else:
        check("file list exact, no duplicates",
              set(names) == EXPECTED_FILES
              and len(names) == len(EXPECTED_FILES),
              f"missing={sorted(EXPECTED_FILES - set(names))} "
              f"extra={sorted(set(names) - EXPECTED_FILES)} "
              f"entries={len(names)}")
    bad_golden = []
    for n, digest in GOLDEN_FILES.items():
        actual = (hashlib.sha256(zf.read(n)).hexdigest()
                  if n in names else "missing")
        if actual != digest:
            bad_golden.append(f"{n} actual={actual} golden={digest}")
    check("golden file manifest", not bad_golden,
          "bootstrap: not pinned" if bootstrap
          else "mismatch=" + "; ".join(bad_golden))
    # msg archive: per-bank golden (whole-archive hash changes
    # every commit via the version-bank field). Report the actual
    # archive hash and exactly which banks differ.
    try:
        msg_data = zf.read(f"data/{group.msg_archive}")
        banks = narc_files(msg_data)
        if bootstrap:
            print(f"[verify] candidate msg banks={len(banks)} "
                  f"archive sha256={hashlib.sha256(msg_data).hexdigest()}")
            check("msg per-bank golden (version field masked)", True,
                  "bootstrap: not pinned")
        else:
            differing = []
            for i, bank in enumerate(banks):
                if i == golden["version_bank"]:
                    masked = bytearray(bank)
                    lo, hi = golden["version_field"]
                    masked[lo:hi] = b"\0" * (hi - lo)
                    if (len(bank) != golden["version_bank_len"]
                            or hashlib.sha256(
                                bytes(masked)).hexdigest()
                            != golden["version_bank_masked_sha256"]):
                        differing.append(i)
                elif hashlib.sha256(bank).hexdigest() != \
                        golden["msg_per_bank_sha256"][i * 64:(i + 1) * 64]:
                    differing.append(i)
            check("msg per-bank golden (version field masked)",
                  len(banks) == golden["msg_bank_count"]
                  and not differing,
                  f"archive sha256={hashlib.sha256(msg_data).hexdigest()} "
                  f"banks={len(banks)} differing={differing}")
    except Exception as exc:  # noqa: BLE001
        check("msg per-bank golden (version field masked)",
              False, repr(exc))

    def find(exact):
        # Exact zip path only: suffix matching would let
        # "overarm9.bin" answer for "arm9.bin" (and a same-named
        # file in another directory answer for the real one).
        return exact if exact in names else None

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
              metadata.get("nameDisplayPatch") == cfg.patch_name
              and metadata.get("id") == cfg.metadata_id,
              f"id={metadata.get('id')!r} "
              f"patch={metadata.get('nameDisplayPatch')!r}")
    except Exception as exc:  # noqa: BLE001
        check("metadata commit embedded", False, repr(exc))

    arm9_name = find("arm9.bin")
    check("arm9.bin present", arm9_name is not None)
    if arm9_name is None:
        print(f"[verify] {len(failures)} FAILURES: {failures}")
        sys.exit(1)
    arm9_file = zf.read(arm9_name)
    arm9, arm9_sections = parse_arm9(arm9_file)
    if group.loader_kind == "autoload_lazy":
        loader_secs = [s for s in arm9_sections
                       if s[0] == group.loader_addr]
        check("loader autoload section present",
              len(loader_secs) == 1
              and 0 < len(loader_secs[0][1]) <= group.loader_cap,
              str([(hex(r), len(d)) for r, d, _ in arm9_sections]))
        loader_bytes = loader_secs[0][1] if loader_secs else b""
        loader_bytes = loader_bytes.ljust(group.loader_cap, b"\0")
    else:
        loader_bytes = arm9[group.loader_addr - ARM9_BASE:
                            group.loader_addr - ARM9_BASE
                            + group.loader_cap]

    def at(addr, size):
        return arm9[addr - ARM9_BASE: addr - ARM9_BASE + size]

    def loader_at(addr, size):
        off = addr - group.loader_addr
        return loader_bytes[off:off + size]

    loader_symbols = {}
    if loader_elf:
        # Exact addresses come from the trampolines themselves; the
        # ELF check then proves type/definedness at those addresses.
        expected = {}
        for addr, symbol in STUB_TRAMPOLINES:
            expected[symbol] = (struct.unpack_from("<I", at(addr, 8), 4)[0],
                                True)
        if JOURNAL_BL_SITE:
            journal_decoded = bl_target(
                arm9, JOURNAL_BL_SITE[0] - ARM9_BASE)
            if journal_decoded:
                expected[JOURNAL_BL_SITE[2]] = (journal_decoded[0] | 1,
                                               True)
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
            check("Pinyin_LoadOnce is Thumb func in loader area",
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
        entry = loader_at(target & ~1, 4)
        hw1, hw2 = struct.unpack_from("<HH", entry, 0)
        sel_ok = hw1 == 0x2300 | selector
        # stub.S entry order ends with the journal entry
        # (selector 6) when the game has one, else with Get
        # (selector 0): that entry falls through into the common
        # path, every other entry branches to it. (Selector
        # count - 1 is the template entry, which branches.)
        fallthrough_selector = 6 if "journal" in cfg.features else 0
        if selector == fallthrough_selector:
            branch_ok = hw2 == 0xB51F
            if branch_ok:
                common_targets.add((target & ~1) + 2)
        else:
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

    if JOURNAL_BL_SITE:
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
            entry = loader_at(journal_target, 4)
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

    overlay_name = find(f"overlay/overlay_{group.overlay_id:04d}.bin")
    check(f"overlay/overlay_{group.overlay_id:04d}.bin present",
          overlay_name is not None)
    if overlay_name is None:
        print(f"[verify] {len(failures)} FAILURES: {failures}")
        sys.exit(1)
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

    if cfg.tv_table_ptr:
        tv = struct.unpack_from(
            "<I", arm9, cfg.tv_table_ptr - ARM9_BASE)[0]
        tv_ok = (tv != cfg.tv_table_orig and tv & 1
                 and OVERLAY_LO <= (tv & ~1) < overlay_end)
        if symbols:
            tv_ok = tv_ok and tv == symbols["wrappers"][
                "NameDisplay_TVLoadMessage"]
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
        table = struct.unpack_from(
            f"<{cfg.selector_count}I", overlay, magic_off + 4)
        table_ok = (all(t & 1 and OVERLAY_LO <= (t & ~1) < overlay_end
                        for t in table) and len(set(table)) == cfg.selector_count)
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
         cfg.stub_trampolines[0][2] + "004b1847"
         + struct.pack("<I", cfg.orig_entry8[0] | 1).hex()),
        ("set replay wrapper",
         cfg.stub_trampolines[1][2] + "004b1847"
         + struct.pack("<I", cfg.orig_entry8[1] | 1).hex()),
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
    # Xzonn imports come from its symbols ld (integrated clone:
    # our appended block is in there too, addr|1 like Xzonn's).
    xzonn = Path(args.xzonn)
    ld_imports = {}
    symbols_ld = (xzonn / "asm/pinyin_keyboard/common"
                  / cfg.symbols_ld)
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
        for sym_group in ("hooks", "prologues", "wrappers"):
            for name, addr in symbols.get(sym_group, {}).items():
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
        # Every import must be present as STT_FUNC at exact
        # addr|1 (SHN_ABS from the linker-script override). A
        # NOTYPE/missing import is the build #5/#9 BLX bug: ld
        # --use-blx encodes calls to NOTYPE symbols as BLX even
        # at addr|1. src/imports.c naked-defines them (STT_FUNC)
        # like Xzonn's imports; this gate proves it survived.
        bad_imports = []
        for name, want in sorted(MODULE_IMPORT_DEFS.items()):
            sym = globals_.get(name)
            if sym is None:
                bad_imports.append(f"{name}=missing")
            elif (sym["type"] != STT_FUNC or sym["shndx"] != SHN_ABS
                    or sym["value"] != want):
                bad_imports.append(
                    f"{name} type={sym['type']} shndx={sym['shndx']} "
                    f"value={sym['value']:#010x}")
        check("overlay ELF module imports STT_FUNC exact addr|1",
              not bad_imports, "; ".join(bad_imports))
        if symbols.get("elf_sha256") and args.overlay_elf:
            digest = hashlib.sha256(
                Path(args.overlay_elf).read_bytes()).hexdigest()
            check("symbols JSON bound to overlay ELF hash",
                  digest == symbols["elf_sha256"], digest)

    # Loading stub in the loader area (arm9 zero area for Pt,
    # autoload section for DP/HGSS).
    zero = loader_bytes
    nonzero = [i for i, byte in enumerate(zero) if byte]
    extent = (max(nonzero) + 1) if nonzero else 0
    check("loader+stub fits loader area",
          0 < extent <= group.loader_cap,
          f"nonzero extent {extent} / {group.loader_cap}")
    pool_words = [("full magic value", MAGIC),
                  ("rival offset", cfg.rival_offset),
                  ("String_ToChars", cfg.string_to_chars + 1)]
    if "journal" in cfg.features:
        pool_words.append(
            ("journal unpack original",
             cfg.module_imports["JournalEntry_GetOnlineEventTrade_Orig"]
             + 1))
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
    for off in range(0, group.loader_cap - 3, 2):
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
        check(f"stub state byte at fallback table + {cfg.selector_count}",
              table_addr != 0 and state_addr == table_addr + cfg.selector_count,
              f"table {table_addr:#010x} state {state_addr:#010x}")
        if LOADER_LO <= table_addr < LOADER_HI:
            n = cfg.selector_count
            # Table (n bytes) + state byte, then alignment padding
            # to 4 (1 byte for 6-selector HGSS, none for 7): the
            # replay blocks must start 4-aligned at table+8, or
            # HGSS Thumb replay code sits at an odd address (B2).
            pad = (-(n + 1)) % 4
            offsets = zero[table_addr - LOADER_LO:
                           table_addr - LOADER_LO + n + 1 + pad]
            targets = [table_addr + b for b in offsets[:n]]
            check("stub fallback offsets decode + state starts 0",
                  len(offsets) == n + 1 + pad
                  and all(b & 1 for b in offsets[:n])
                  and all(LOADER_LO <= (t & ~1) < LOADER_HI for t in targets)
                  and len(set(targets)) == n
                  and offsets[n:n + 1] == b"\0"
                  and offsets[n + 1:] == b"\0" * pad
                  and targets[0] == table_addr + n + 1 + pad + 1,
                  " ".join(f"{t:#010x}" for t in targets)
                  + f" state {offsets[n:n + 1].hex()} pad {pad}")
            # Fallback replay blocks, in selector order. Literal-
            # load immediates are wildcarded (layout-dependent);
            # everything else, incl. push lists and stack adjust,
            # must match the replayed original entry exactly.
            fallback_templates = tuple(
                (label, template, set(wild))
                for label, template, wild in cfg.fallback_templates)
            for (label, template_hex, wild), target in zip(
                    fallback_templates, targets):
                body = loader_at(target & ~1, len(template_hex) // 2)
                check(f"stub fallback block {label} template",
                      template_match(body, 0, template_hex, wild),
                      f"{target:#010x} {body.hex()}")

    # arm9 confinement vs the Japanese original.
    try:
        original_arm9, original_sections = parse_arm9(
            (xzonn / "original_files" / group.group / cfg.game
             / "arm9.bin").read_bytes())
        check("arm9 length equals original",
              len(arm9) == len(original_arm9),
              f"{len(arm9)} vs {len(original_arm9)}")
        if group.loader_kind == "autoload_lazy":
            check("autoload sections = original + loader",
                  [r for r, _, _ in arm9_sections]
                  == [r for r, _, _ in original_sections]
                  + [group.loader_addr],
                  str([hex(r) for r, _, _ in arm9_sections]))
        stray = []
        ranges = []
        for i in range(min(len(arm9), len(original_arm9))):
            if arm9[i] != original_arm9[i]:
                addr = ARM9_BASE + i
                if ranges and addr == ranges[-1][1]:
                    ranges[-1][1] = addr + 1
                else:
                    ranges.append([addr, addr + 1])
                if not any(lo <= addr < hi
                           for lo, hi in ALLOWED_ARM9_DIFF):
                    stray.append(addr)
        if bootstrap:
            print("[verify] candidate arm9 diff ranges: "
                  + ", ".join(f"{a:#x}-{b:#x}" for a, b in ranges))
            check("arm9 diff confined to allowed ranges", True,
                  "bootstrap: candidate ranges printed, pin after "
                  "review against a stock Xzonn build")
        else:
            check("arm9 diff confined to allowed ranges", not stray,
                  " ".join(f"{a:#010x}" for a in stray[:16])
                  + (f" (+{len(stray) - 16} more)"
                     if len(stray) > 16 else ""))
    except Exception as exc:  # noqa: BLE001
        check("arm9 confinement check ran", False, repr(exc))

    # Overlay table: all entries sane; untouched entries identical
    # to the original; overlay 0 size exact; sinit pointers land
    # where the loader/static-init contract requires.
    try:
        table_data = zf.read("overarm9.bin")
        original_table = (xzonn / "original_files" / group.group
                          / cfg.game / "overarm9.bin").read_bytes()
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
        changed_entries = {i for i in entries
                           if entries[i] != original_entries.get(i)}
        if bootstrap:
            print("[verify] candidate changed_overlay_entries: "
                  f"{sorted(changed_entries)}")
            check("untouched overlay entries identical to original",
                  True, "bootstrap: candidate set printed")
        else:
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
                            or i == group.inject_overlay_id):
                insane.append(i)
        check("overlay table entries sane", not insane, f"{insane}")
        e0 = entries[group.overlay_id]
        # Field 7 must be 0: install_keyboard writes the module
        # overlay uncompressed and clears the compressed-size
        # field (HGSS retail overlay 11 carries 0x01000014; if
        # that survived, the loader would try to decompress the
        # plain module image).
        check(f"overlay {group.overlay_id} table entry exact size",
              e0[1] == OVERLAY_LO and e0[2] == len(overlay)
              and e0[6] == group.overlay_id and e0[7] == 0
              and e0[1] <= e0[4] < e0[5] <= e0[1] + e0[2],
              f"ram {e0[1]:#010x} size {e0[2]:#x} bss {e0[3]:#x} "
              f"sinit {e0[4]:#010x}..{e0[5]:#010x} file {e0[6]} "
              f"field7 {e0[7]:#x}")
        sinit_words = [struct.unpack_from("<I", overlay, a - OVERLAY_LO)[0]
                       for a in range(e0[4], e0[5], 4)]
        check(f"overlay {group.overlay_id} sinit pointers into overlay",
              bool(sinit_words)
              and all(OVERLAY_LO <= (w & ~1) < overlay_end
                      for w in sinit_words),
              " ".join(f"{w:#010x}" for w in sinit_words))
        # Arena-low (bumped by install_keyboard) must sit exactly
        # at the 16-aligned end of module overlay RAM+BSS: lower
        # would let the heap overwrite the module, higher wastes
        # heap. Build #5: end 0x02277688, arena-low 0x02277690.
        arena_lo = struct.unpack_from(
            "<I", arm9, cfg.arena_lo_addr - ARM9_BASE)[0]
        arena_expected = (e0[1] + e0[2] + e0[3] + 15) & ~15
        check(f"arena-low == align16(overlay {group.overlay_id} "
              "ram+size+bss)",
              arena_lo == arena_expected,
              f"arena-low {arena_lo:#010x} expected "
              f"{arena_expected:#010x}")
        if group.inject_overlay_id >= 0:
            e60 = entries[group.inject_overlay_id]
            sinit60 = struct.unpack_from(
                "<I", arm9, e60[4] - ARM9_BASE)[0] \
                if ARM9_BASE <= e60[4] < ARM9_BASE + len(arm9) else 0
            check(f"overlay {group.inject_overlay_id} table entry + "
                  "sinit word in loader area",
                  e60[6] == group.inject_overlay_id
                  and LOADER_LO <= e60[4] < LOADER_HI
                  and e60[5] == e60[4] + 4
                  and sinit60 & 1
                  and LOADER_LO <= (sinit60 & ~1) < LOADER_HI,
                  f"sinit {e60[4]:#010x}..{e60[5]:#010x} "
                  f"word {sinit60:#010x}")
        for i in sorted(group.upstream_overlay_indices.values()):
            e, o = entries[i], original_entries[i]
            # Field 7 follows the retail compression mode (see
            # overlay_e7_ok): e[7] == e[2] only for uncompressed
            # DP/Pt; HGSS entries are 0x01000000 | compressed
            # file length, bound to the actual .xzp file size.
            upstream_name = f"overlay/overlay_{i:04d}.bin"
            file_len = (len(zf.read(upstream_name))
                        if upstream_name in names else -1)
            check(f"overlay {i} ram/sinit/file unchanged vs original",
                  e[1] == o[1] and e[4] == o[4] and e[5] == o[5]
                  and e[6] == o[6]
                  and overlay_e7_ok(e, o, file_len),
                  f"size {e[2]:#x} field7 {e[7]:#x} "
                  f"orig field7 {o[7]:#x} file {file_len:#x}")
    except Exception as exc:  # noqa: BLE001
        check("overlay table checks ran", False, repr(exc))

    # Font archive hash: recorded, not asserted (Windows rendering).
    font_name = find(f"data/{group.font_archive}")
    if font_name:
        font_hash = hashlib.sha256(zf.read(font_name)).hexdigest()
        ref = golden.get("font_sha256_reference") if golden else None
        print(f"[verify] INFO font sha256={font_hash} "
              f"reference={ref} match={font_hash == ref}")

    # Text banks: counts, golden hashes, fld_trade stays
    # Japanese. (The golden manifest above additionally pins the
    # whole archive, so every other bank is covered too.)
    try:
        msg_name = find(f"data/{group.msg_archive}")
        built_files = narc_files(zf.read(msg_name))
        original_files = narc_files(
            (xzonn / "original_files" / group.group / "data"
             / group.msg_archive).read_bytes())
        fld = group.fld_trade_bank
        check(f"text {fld} stays Japanese",
              built_files[fld] == original_files[fld])
        for bank, entries_count in (
                (fld, group.fld_trade_entries),
                (group.monsname_bank, 496),
                (group.opening_bank, group.opening_entries)):
            data = built_files[bank]
            count = struct.unpack_from("<H", data, 0)[0]
            digest = hashlib.sha256(data).hexdigest()
            if bootstrap:
                print(f"[verify] candidate golden bank {bank}: {digest}")
                check(f"text {bank} golden hash + {entries_count} entries",
                      count == entries_count,
                      f"bootstrap {len(data)} bytes count {count}")
            else:
                check(f"text {bank} golden hash + {entries_count} entries",
                      count == entries_count
                      and digest == GOLDEN_BANKS[bank],
                      f"{len(data)} bytes count {count} sha256={digest}")
        check(f"text {group.monsname_bank}/{group.opening_bank} differ "
              "from Japanese original",
              built_files[group.monsname_bank]
              != original_files[group.monsname_bank]
              and built_files[group.opening_bank]
              != original_files[group.opening_bank])
    except Exception as exc:  # noqa: BLE001 - report, do not hide
        check("text bank check ran", False, repr(exc))

    # Repository-side gates: name tables valid + present in the
    # overlay bytes; integrate.py imports match THUMB_IMPORTS.
    if args.repo:
        repo = Path(args.repo)
        try:
            check_name_tables(repo, overlay, cfg, group)
            integrate_text = (repo / "tools/integrate.py").read_text(
                encoding="utf-8")
            assert "symbols_extra_text" in integrate_text
            imports = parse_symbols_ld(gc.symbols_extra_text(cfg))
            check("integrate.py imports == MODULE_IMPORT_DEFS (addr|1)"
                  " + CFLAGS variant define after CFLAGS :=",
                  imports == MODULE_IMPORT_DEFS
                  and integrate_cflags_order_ok(integrate_text),
                  " ".join(f"{k}={v:#010x}"
                           for k, v in sorted(imports.items()))
                  + f" cflags_order="
                    f"{integrate_cflags_order_ok(integrate_text)}")
            imports_c = (repo / "src/imports.c").read_text(
                encoding="utf-8")
            defined, naked = imports_c_defined(imports_c,
                                               cfg.features)
            check("src/imports.c naked-defines exactly module imports",
                  defined == set(MODULE_IMPORTS) and naked,
                  f"defined={sorted(defined)} naked={naked}")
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


def check_name_tables(repo, overlay, cfg, group):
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

    preset_text = (repo / "src" / group.preset_header).read_text(
        encoding="utf-8")
    pairs = []
    for jp_body, cn_body in re.findall(
            r"\{\s*\{\s*((?:0x[0-9A-Fa-f]{4},\s*)+0x[0-9A-Fa-f]{4})\s*\},"
            r"\s*\{\s*((?:0x[0-9A-Fa-f]{4},\s*)+0x[0-9A-Fa-f]{4})\s*\}\s*\}",
            preset_text):
        pairs.append(tuple(
            tuple(int(c, 16) for c in re.findall(r"0x[0-9A-Fa-f]{4}", body))
            for body in (jp_body, cn_body)))
    check("preset table header shape", len(pairs) == group.preset_pairs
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
