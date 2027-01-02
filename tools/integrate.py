#!/usr/bin/env python3
"""Integrate the name-display module into a clone of
Xzonn/PokemonChineseTranslationRevise (Platinum only).

Run inside GitHub Actions (or any environment where executing the
Xzonn build is approved). This script only copies our sources into
the clone and applies small, anchored text patches; every patch
asserts its anchor exists exactly once, so upstream changes fail
loudly instead of silently mis-building.

--dry-run: check anchors and print the plan, write nothing.
"""
import argparse
import hashlib
import re
import shutil
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify_patch import MODULE_IMPORT_DEFS, parse_symbols_ld  # noqa: E402

ARM9_BASE = 0x02000000
# Record entry trampolines: symbol -> JP entry address.
REPLAY_EXPECTED = {
    0x0202DD9C: "f8b5051c0e1c171c1c1c002d",
    0x0202BCC4: "f8b5071c06980d1c00921e1c",
    0x0202BD94: "f8b5071c06980d1c00921e1c",
}
REPLAY_ENTRIES = {
    "HallOfFame_GetEntryPokemonData_Orig": 0x0202DD9C,
    "JournalEntry_CreateEventGotPokemonFromTrade_Orig": 0x0202BCC4,
    "JournalEntry_CreateEventGotPokemonGTS_Orig": 0x0202BD94,
}

SYMBOLS_Pt_EXTRA = """
/* Name-display module imports (JP Platinum, see ADDRESSES.md and
   RECORD_ADDRESSES.md in the name-display repository).
   CRITICAL: addr|1 here AND naked STT_FUNC definitions in
   src/imports.c, exactly like Xzonn's own imports above.
   Build #5 (even + plain extern) and build #9 (addr|1 + plain
   extern) BOTH encoded all 17 module calls as BLX-immediate,
   switching the CPU to ARM state inside Thumb game code
   (black screen on continue, freeze after naming): parity
   alone does not decide BL vs BLX. A plain extern is NOTYPE,
   the absolute assignment stays NOTYPE, and GNU ld --use-blx
   treats NOTYPE as ARM; Xzonn's naked-defined STT_FUNC
   imports in the same link encode as BL. Do not drop either
   half (addr|1 or imports.c) - verify_patch.py asserts both. */
MessageLoader_GetSpeciesName = 0x0200B1B4|1;
String_CopyChars = 0x0202391C|1;
String_ToChars = 0x020239E4|1;
CharCode_Compare = 0x0200220C|1;
HallOfFame_AddEntry_Orig = 0x0202DB50|1;
CopyPokemonToFrontierMon_Orig = 0x0204A5D8|1;
PhotoPokemon_SetDataFromMon_Orig = 0x020294DC|1;
FieldSystem_SaveTVSegment = 0x0206C638|1;
TVSegment_LoadMessage_RateThatNameChange_Orig = 0x0206CEF8|1;
JournalEntry_GetOnlineEventTrade_Orig = 0x0202C0F4|1;
SetStringTemplateArg = 0x0200B384|1;
"""

# Code appended to scripts/gen4_binaries.py. Writes the arm9-side
# trampolines / call-site rewrites after install_keyboard(), verifying
# original bytes/targets first and printing an audit line per write.
GEN4_BINARIES_EXTRA = '''

# ---- name-display module integration (Platinum only) ----
def _nd_thumb_bl_target(data, offset):
  hw1, hw2 = struct.unpack_from("<HH", data, offset)
  if hw1 >> 11 != 0b11110 or hw2 >> 11 != 0b11111:
    raise ValueError(f"expected Thumb BL at {ARM9_BASE + offset:#010x}, got {hw1:04x} {hw2:04x}")
  imm = ((hw1 & 0x7FF) << 12) | ((hw2 & 0x7FF) << 1)
  if imm & (1 << 22):
    imm -= 1 << 23
  return ARM9_BASE + offset + 4 + imm


def _nd_thumb_bl(source, target):
  imm = target - (source + 4)
  if imm % 2 or not -(1 << 22) <= imm < (1 << 22):
    raise ValueError(f"Thumb BL out of range {source:#x} -> {target:#x}")
  imm &= (1 << 23) - 1
  return struct.pack("<HH", 0xF000 | (imm >> 12), 0xF800 | ((imm >> 1) & 0x7FF))


def install_name_display(group, game, main, table):
  if game != "Pt":
    return
  arm9 = main.sections[0].data
  _, symbols, _ = keyboard_module("pt_overlay_0000")
  _, loader_symbols, loader = keyboard_module("pt_overlay_ldr")
  print(f"[name-display] loader+stub size {len(loader)} / 0x12C")
  if len(loader) > 0x12C:
    raise ValueError("loader+stub exceeds the 0x12C zero area")
  # Stub structure assertions: entry points, fallback offset table
  # and state byte must exist and decode inside the zero area,
  # in selector order, so a stub layout change fails the build
  # instead of shipping a broken fallback path.
  for symbol in ("NameDisplay_StubGet", "NameDisplay_StubSet",
                 "NameDisplay_StubRivalName", "NameDisplay_StubRivalSetter",
                 "NameDisplay_StubPlayerSetter",
                 "NameDisplay_StubPlayerTemplate",
                 "NameDisplay_StubJournalGet",
                 "NameDisplay_StubFallbackOffsets", "NameDisplay_StubState",
                 "NameDisplay_StubFallbackBase", "NameDisplay_StubEnd",
                 "Pinyin_LoadOnce"):
    if symbol not in loader_symbols:
      raise ValueError(f"loader symbol {symbol} missing")
  table_addr = loader_symbols["NameDisplay_StubFallbackOffsets"] & ~1
  # State byte is at table+7 (odd address): do not mask the symbol
  # value, masking would turn +7 into +6 and fail the check below.
  state_addr = loader_symbols["NameDisplay_StubState"]
  if state_addr != table_addr + 7:
    raise ValueError("stub state byte is not at fallback table + 7")
  loader_base = 0x020F8834
  table_off = table_addr - loader_base
  offsets = loader[table_off:table_off + 7]
  targets = [table_addr + b for b in offsets]
  if any(not b & 1 for b in offsets) or \
          any(not loader_base <= (t & ~1) < loader_base + len(loader)
              for t in targets) or len(set(targets)) != 7:
    raise ValueError(f"stub fallback offsets do not decode: {offsets.hex()}")
  print("[name-display] stub fallback targets "
        + " ".join(f"{t:#010x}" for t in targets))

  def write(offset, payload, what):
    print(f"[name-display] {what} at {ARM9_BASE + offset:#010x}: "
          f"{arm9[offset:offset + len(payload)].hex()} -> {payload.hex()}")
    arm9[offset:offset + len(payload)] = payload

  # Main hooks: 8-byte trampolines to the arm9 loading stub.
  for addr, stub, expect in (
    (0x02073E58, "NameDisplay_StubGet", bytes.fromhex("f0b583b00191011c")),
    (0x02074560, "NameDisplay_StubSet", bytes.fromhex("f8b594b00191011c")),
  ):
    offset = addr - ARM9_BASE
    if bytes(arm9[offset:offset + 8]) != expect:
      raise ValueError(f"unexpected entry bytes at {addr:#010x}: {bytes(arm9[offset:offset + 8]).hex()}")
    write(offset, struct.pack("<HHI", 0x4B00, 0x4718, loader_symbols[stub] | 1),
          f"main trampoline -> {stub}")

  # Trainer-name trampolines (8 bytes, r3 clobbered; none of these
  # functions takes an argument in r3): rival getter/setter, player
  # setter and player-name dialogue all go through the arm9 loading
  # stub (selectors 2-5), never straight into the overlay, so using
  # a preset name before the module is loaded cannot crash.
  # Original entry bytes verified first.
  for addr, stub, expect in (
    (0x02027420, "NameDisplay_StubRivalName", "014940187047c046"),
    (0x0202742C, "NameDisplay_StubRivalSetter", "021c081c0249034b"),
    (0x02025A94, "NameDisplay_StubPlayerSetter", "024b021c081c111c"),
    (0x0200B3D4, "NameDisplay_StubPlayerTemplate", "38b5051c101c0c1c"),
  ):
    offset = addr - ARM9_BASE
    if bytes(arm9[offset:offset + 8]) != bytes.fromhex(expect):
      raise ValueError(f"unexpected entry bytes at {addr:#010x}: {bytes(arm9[offset:offset + 8]).hex()}")
    write(offset, struct.pack("<HHI", 0x4B00, 0x4718,
                              loader_symbols[stub] | 1),
          f"trainer-name trampoline -> {stub}")

  # Record entry trampolines: 12 bytes, push {r3,lr} preserves the
  # live r3 argument; prologue in the overlay pops and branches.
  # Original entry bytes verified first (JP arm9, see
  # RECORD_ADDRESSES.md). These enter the overlay directly: their
  # callers are only reachable in-game, after the main-menu
  # continue render has loaded the module through the stub (see
  # AUDIT.md residual-risk note).
  for addr, prologue, expect in (
    (0x0202DD9C, "NameDisplay_HallGetPrologue", "f8b5051c0e1c171c1c1c002d"),
    (0x0202BCC4, "NameDisplay_JournalTradePrologue", "f8b5071c06980d1c00921e1c"),
    (0x0202BD94, "NameDisplay_JournalGTSPrologue", "f8b5071c06980d1c00921e1c"),
  ):
    offset = addr - ARM9_BASE
    if bytes(arm9[offset:offset + 12]) != bytes.fromhex(expect):
      raise ValueError(f"unexpected record entry bytes at {addr:#010x}: "
                       f"{bytes(arm9[offset:offset + 12]).hex()}")
    write(offset, struct.pack("<HHHHI", 0xB508, 0x4B01, 0x4718, 0x46C0,
                              symbols[prologue] | 1),
          f"record trampoline -> {prologue}")

  # Call-site BL rewrites: verify the original target first.
  for site, orig, wrapper in (
    (0x0205256C, 0x0202DB50, "NameDisplay_HallOfFameAddEntry"),
    (0x0204A734, 0x0204A5D8, "NameDisplay_CopyToFrontierMon"),
    (0x02029568, 0x020294DC, "NameDisplay_PhotoSetData"),
    (0x02029F92, 0x020294DC, "NameDisplay_PhotoSetData"),
    (0x0206CEF0, 0x0206C638, "NameDisplay_TVSaveSegment"),
  ):
    offset = site - ARM9_BASE
    target = _nd_thumb_bl_target(arm9, offset)
    if target != orig:
      raise ValueError(f"BL at {site:#010x} targets {target:#010x}, expected {orig:#010x}")
    write(offset, _nd_thumb_bl(site, symbols[wrapper] & ~1),
          f"call site -> {wrapper}")

  # Journal online-event unpack: BL site rewritten to the arm9
  # loading stub (selector 6), not straight into the overlay. The
  # journal auto-display on continue can reach this unpack before
  # any party/box read (pret FieldTask_LoadSavedGameMap opens the
  # journal before loading the map), so it needs the stub's
  # load-or-retail-fallback guarantee like the main hooks. The
  # wrapper signature matches the original (r3 unused), so the
  # stub fallback is a plain tail jump to the original entry.
  site, orig = 0x0202BFF4, 0x0202C0F4
  offset = site - ARM9_BASE
  target = _nd_thumb_bl_target(arm9, offset)
  if target != orig:
    raise ValueError(f"BL at {site:#010x} targets {target:#010x}, expected {orig:#010x}")
  write(offset, _nd_thumb_bl(site, loader_symbols["NameDisplay_StubJournalGet"] & ~1),
        "call site -> NameDisplay_StubJournalGet (selector 6)")

  # TV display: program-table pointer rewrite.
  offset = 0x020EF67C - ARM9_BASE
  current = struct.unpack_from("<I", arm9, offset)[0]
  if current != 0x0206CEF9:
    raise ValueError(f"TV table pointer is {current:#010x}, expected 0x0206cef9")
  write(offset, struct.pack("<I", symbols["NameDisplay_TVLoadMessage"] | 1),
        "TV program table -> NameDisplay_TVLoadMessage")
'''


def patch_text(path: Path, old: str, new: str, dry: bool) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"anchor found {count} times in {path}: {old[:80]!r}")
    print(f"[integrate] patch {path.name}: {old.splitlines()[0][:70]}")
    if not dry:
        path.write_text(text.replace(old, new), encoding="utf-8")


def gen_replay(xzonn: Path, dest: Path, dry: bool) -> None:
    """Generate replay stubs from the original 12 entry bytes of the
    three record functions, extracted from the JP arm9 in the clone.
    Fails if any halfword looks like BL / PC-relative / branch, since
    replaying those at a different address would be wrong."""
    if dry:
        print("[integrate] dry-run: skip replay_gen.S generation (needs ndspy)")
        return
    from ndspy import code  # provided by the Xzonn build dependencies

    data = (xzonn / "original_files/Pt/Pt/arm9.bin").read_bytes()
    main = code.MainCodeFile(data[:-12], ARM9_BASE)
    arm9 = main.sections[0].data
    if len(arm9) < 0x0202DD9C - ARM9_BASE + 12:
        raise SystemExit("JP arm9 section too small for record entries")
    out = [
        "@ replay_gen.S - GENERATED by tools/integrate.py from the JP",
        "@ arm9 entry bytes. Do not edit by hand.",
        "    .syntax unified",
        "    .thumb",
        '    .section .text.name_display_replay_gen, "ax", %progbits',
        "    .align 2",
    ]
    for symbol, addr in REPLAY_ENTRIES.items():
        entry = bytes(arm9[addr - ARM9_BASE: addr - ARM9_BASE + 12])
        expected = REPLAY_EXPECTED[addr]
        if entry.hex() != expected:
            raise SystemExit(
                f"record entry bytes at {addr:#010x} are {entry.hex()}, "
                f"expected {expected}; JP arm9 changed, manual review")
        halfwords = struct.unpack("<6H", entry)
        for hw in halfwords:
            top5 = hw >> 11
            # Anything PC-relative, branching, or control-transfer
            # cannot be replayed at a different address: BL/BLX/B,
            # ldr-literal, adr, conditional branch, bx/blx register
            # (01000111x), pop {pc} / add sp+pop-pc forms
            # (1011110x with P bit), mov/add to pc (01000110x with
            # Rd=pc or 01000100x with Rd=pc), svc/bkpt.
            if top5 in (0b11110, 0b11111, 0b11100, 0b01001, 0b10100) \
                    or hw >> 12 == 0b1101 \
                    or hw >> 7 == 0b010001111 or hw >> 7 == 0b010001110 \
                    or (hw >> 9 == 0b1011110 and hw & 0x100) \
                    or (hw & 0xFF87) == 0x4687 or (hw & 0xFF87) == 0x4487 \
                    or hw >> 8 == 0b11011111 or hw >> 8 == 0b10111110:
                raise SystemExit(
                    f"unsafe instruction {hw:04x} in entry of {symbol} "
                    f"at {addr:#010x}; manual replay needed")
        print(f"[integrate] replay {symbol} entry {addr:#010x}: {entry.hex()}")
        out += [
            "    .align 2",
            f"    .global {symbol}",
            "    .thumb_func",
            f"{symbol}:",
            "    .hword " + ", ".join(f"0x{hw:04x}" for hw in halfwords),
            "    ldr r3, .L" + symbol,
            "    bx r3",
            "    .align 2",
            ".L" + symbol + ":",
            f"    .word {addr + 12 + 1:#010x}",
        ]
    dest.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"[integrate] wrote {dest}")


def check_symbols_extra(xzonn: Path) -> None:
    """SYMBOLS_Pt_EXTRA must define exactly the module imports as
    addr|1 (even = BLX bug, build #5; see SYMBOLS_Pt_EXTRA), and none
    of the names may already be defined in Xzonn's symbols_Pt.ld
    (a duplicate definition would silently win/lose by link order).
    Runs in dry-run too."""
    imports = parse_symbols_ld(SYMBOLS_Pt_EXTRA)
    if imports != MODULE_IMPORT_DEFS:
        raise SystemExit(
            f"[integrate] SYMBOLS_Pt_EXTRA {imports} != module imports "
            f"{MODULE_IMPORT_DEFS}; Thumb imports must be addr|1 "
            "(even addresses encode calls as BLX)")
    symbols = xzonn / "asm/pinyin_keyboard/common/symbols_Pt.ld"
    existing = parse_symbols_ld(symbols.read_text(encoding="utf-8"))
    clash = sorted(set(imports) & set(existing))
    if clash:
        raise SystemExit(
            f"[integrate] symbols_Pt.ld already defines {clash}; "
            "refusing to append duplicate definitions")
    print(f"[integrate] symbols extra OK: {len(imports)} addr|1 imports, "
          "no clash with symbols_Pt.ld")


def copy_verified(src: Path, dest: Path, dry: bool) -> None:
    print(f"[integrate] copy {src.name} -> {dest.parent.name}/")
    if dry:
        if not src.exists():
            raise SystemExit(f"[integrate] source {src} missing")
        return
    if not dest.parent.is_dir():
        raise SystemExit(f"[integrate] destination dir {dest.parent} missing")
    shutil.copyfile(src, dest)
    if hashlib.sha256(src.read_bytes()).digest() != \
            hashlib.sha256(dest.read_bytes()).digest():
        raise SystemExit(f"[integrate] copy of {src} corrupted at {dest}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--xzonn", required=True, help="path to Xzonn clone")
    ap.add_argument("--repo", required=True, help="path to this repository")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    xzonn, repo, dry = Path(args.xzonn), Path(args.repo), args.dry_run

    overlay_src = xzonn / "asm/pinyin_keyboard/overlay/src"
    loader_src = xzonn / "asm/pinyin_keyboard/overlay_ldr/src"

    # Refuse to integrate twice into the same clone: a second run
    # would double-append symbols/code and fail later with confusing
    # anchor errors. Fresh clones (CI) never trip this.
    for marker in (overlay_src / "name_display.c", loader_src / "stub.S"):
        if marker.exists():
            raise SystemExit(
                f"[integrate] {marker} already exists: this Xzonn clone "
                "was already integrated; use a fresh clone instead of "
                "re-running integrate.py")

    check_symbols_extra(xzonn)
    # The loader Makefile must actually pick stub.S up (wildcard);
    # if upstream switches to an explicit source list, copying the
    # file would silently build a stub-less loader.
    loader_mk = (xzonn / "asm/pinyin_keyboard/overlay_ldr/Makefile") \
        .read_text(encoding="utf-8")
    if "wildcard src/*.S" not in loader_mk and "stub.S" not in loader_mk:
        raise SystemExit(
            "[integrate] loader Makefile neither wildcards src/*.S "
            "nor names stub.S; stub would not be built")

    # 1. Copy module sources into the pinyin overlay / loader.
    for name in ("name_display.c", "record_hooks.c", "trainer_name.c",
                 "imports.c", "hooks.S", "jp_species_names.h",
                 "preset_names.h"):
        copy_verified(repo / "src" / name, overlay_src / name, dry)
    copy_verified(repo / "src/stub.S", loader_src / "stub.S", dry)
    gen_replay(xzonn, overlay_src / "replay_gen.S", dry)

    # 2. Overlay Makefile: add module objects for Platinum only.
    patch_text(
        xzonn / "asm/pinyin_keyboard/overlay/Makefile",
        "ASM_SRCS:= $(PINYIN_SOURCE_DIR)/embedded_resources.S $(PINYIN_SOURCE_DIR)/misc.S\n",
        "ASM_SRCS:= $(PINYIN_SOURCE_DIR)/embedded_resources.S $(PINYIN_SOURCE_DIR)/misc.S\n"
        "ifeq ($(GAME),Pt)\n"
        "C_SRCS  += src/name_display.c src/record_hooks.c src/trainer_name.c src/imports.c\n"
        "ASM_SRCS+= src/hooks.S src/replay_gen.S\n"
        "endif\n",
        dry)

    # 3. JP function addresses for the overlay link.
    symbols = xzonn / "asm/pinyin_keyboard/common/symbols_Pt.ld"
    if "Name-display module imports" in symbols.read_text(encoding="utf-8"):
        raise SystemExit(
            "[integrate] symbols_Pt.ld already patched: this Xzonn clone "
            "was already integrated; use a fresh clone instead of "
            "re-running integrate.py")
    if not dry:
        with symbols.open("a", encoding="utf-8") as fh:
            fh.write(SYMBOLS_Pt_EXTRA)
        print("[integrate] append symbols to symbols_Pt.ld")
        merged = symbols.read_text(encoding="utf-8")
        names = re.findall(r"(?m)^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=", merged)
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise SystemExit(
                f"[integrate] duplicate symbol definitions after "
                f"append: {dupes}")

    # 4. Text: keep 369 (NPC trade preset nicknames) Japanese in the
    #    normal build; 408 (species names) stays Chinese for display.
    patch_text(
        xzonn / "scripts/merge_messages.py",
        '          if is_japanese and f"{game}-{file_id}" in {"DP-324", "DP-356", "Pt-369", "Pt-408", "HGSS-198", "HGSS-232"}:',
        '          if f"{game}-{file_id}" == "Pt-369" or (is_japanese and f"{game}-{file_id}" in {"DP-324", "DP-356", "Pt-369", "Pt-408", "HGSS-198", "HGSS-232"}):',
        dry)

    # 5. Loader: split out idempotent Pinyin_LoadOnce for the stub,
    #    drop the Platinum-dead LazyMain to fit stub in the zero area.
    patch_text(
        loader_src / "overlay_ldr.c",
        "void LoadOverlay() {\n"
        "    /* Keep this in .data so the tiny loader needs no extra ARM9 BSS section. */\n"
        "    static u32 loadCookie = 0x50494E59;\n"
        "    if (loadCookie == 0x50494E59) {\n"
        "        FS_LoadOverlay(0, OVERLAY_ID);\n"
        "        loadCookie = 0;\n"
        "    }\n",
        "/* Idempotent overlay-0 load, shared by the overlay-60 static-init\n"
        " * wrapper below and the name-display stub (stub.S). Returns 2\n"
        " * when the overlay is loaded (the stub stores the return value\n"
        " * directly as its loaded state), 0 otherwise. Cookie states\n"
        " * are small integers, not the stock magic word, so the loader\n"
        " * needs no literal-pool compare in the 300-byte zero area:\n"
        " *   2        not loaded, no failed attempt yet\n"
        " *   1        loading (stored before FS_LoadOverlay, so a\n"
        " *            concurrent stub/static-init caller cannot start\n"
        " *            a second load of overlay 0)\n"
        " *   0        loaded (the other path must not reload)\n"
        " *   3, 4     failed attempts (failure restores the cookie to\n"
        " *            this state, so a later call may retry); at 5 the\n"
        " *            failure is latched and no further FS attempt is\n"
        " *            made, preventing a retry storm on every hooked\n"
        " *            call. Three FS attempts total, as before. */\n"
        "int Pinyin_LoadOnce() {\n"
        "    /* Keep this in .data so the tiny loader needs no extra ARM9 BSS section. */\n"
        "    static u32 loadCookie = 2;\n"
        "    u32 cookie = loadCookie;\n"
        "    if (cookie == 0) {\n"
        "        return 2;\n"
        "    }\n"
        "    if (cookie == 1 || cookie >= 5) {\n"
        "        return 0;\n"
        "    }\n"
        "    loadCookie = 1;\n"
        "    cookie = FS_LoadOverlay(0, OVERLAY_ID) ? 0 : cookie + 1;\n"
        "    loadCookie = cookie;\n"
        "    return cookie ? 0 : 2;\n"
        "}\n"
        "\n"
        "void LoadOverlay() {\n"
        "    Pinyin_LoadOnce();\n",
        dry)
    # The original static-init range for Platinum is exactly one
    # function pointer (Orig_OverlayStaticInitBegin 0x02228224,
    # End 0x02228228 in symbols_Pt.ld), so the stock loop over the
    # range is replaced by the single call it always performs;
    # this frees zero-area bytes for the stub's journal selector.
    patch_text(
        loader_src / "overlay_ldr.c",
        "    if (Orig_OverlayStaticInitBegin && Orig_OverlayStaticInitEnd) {\n"
        "        for (void (**func)() = Orig_OverlayStaticInitBegin; func < Orig_OverlayStaticInitEnd; func++) {\n"
        "            if (*func)\n"
        "                (*func)();\n"
        "        }\n"
        "    }\n",
        "    if (*Orig_OverlayStaticInitBegin) {\n"
        "        (*Orig_OverlayStaticInitBegin)();\n"
        "    }\n",
        dry)
    patch_text(
        loader_src / "overlay_ldr.c",
        '__attribute__((section(".text.loader_entry")))\n'
        "int NativeNameIn_LazyMain(u32 proc, int *seq)\n",
        "#ifndef ND_PLATINUM\n"
        '__attribute__((section(".text.loader_entry")))\n'
        "int NativeNameIn_LazyMain(u32 proc, int *seq)\n",
        dry)
    patch_text(
        loader_src / "overlay_ldr.c",
        "    return NameInProc_Main(proc, seq);\n}\n",
        "    return NameInProc_Main(proc, seq);\n}\n#endif\n",
        dry)
    patch_text(
        xzonn / "asm/pinyin_keyboard/overlay_ldr/Makefile",
        "LDFLAGS := -nostartfiles -nodefaultlibs -Ttext=$(OVERLAY_LDR_ADDR) -T linker.ld -T $(SYMBOLS_LD) -Wl,--use-blx\n",
        "LDFLAGS := -nostartfiles -nodefaultlibs -Ttext=$(OVERLAY_LDR_ADDR) -T linker.ld -T $(SYMBOLS_LD) -Wl,--use-blx\n"
        "ifeq ($(GAME),Pt)\n"
        "CFLAGS += -DND_PLATINUM\n"
        "endif\n",
        dry)

    # 6. Binary splicing: arm9 trampolines / call sites / TV table.
    binaries = xzonn / "scripts/gen4_binaries.py"
    patch_text(
        binaries,
        "  install_keyboard(group, game, main, table)\n",
        "  install_keyboard(group, game, main, table)\n"
        "  install_name_display(group, game, main, table)\n",
        dry)
    if "def install_name_display" in binaries.read_text(encoding="utf-8"):
        raise SystemExit(
            "[integrate] gen4_binaries.py already has install_name_display: "
            "this Xzonn clone was already integrated; use a fresh clone "
            "instead of re-running integrate.py")
    if not dry:
        with binaries.open("a", encoding="utf-8") as fh:
            fh.write(GEN4_BINARIES_EXTRA)
        print("[integrate] append install_name_display to gen4_binaries.py")

    # 7. Embed the build commit in the patch metadata so a built
    #    Patch-Pt.xzp can be traced to this repository's commit
    #    (XZ_PATCH_VERSION is set by the workflow / Xzonn Makefile).
    patch_text(
        xzonn / "scripts/gen4_build.py",
        "import argparse\nimport io\nimport zipfile\n",
        "import argparse\nimport io\nimport json\nimport os\nimport zipfile\n",
        dry)
    patch_text(
        xzonn / "scripts/gen4_build.py",
        '  for name in ("md5.txt", "metadata.json", "README.md"):\n'
        '    write_bytes(f"{output}/{name}", read_bytes(f"{original}/{name}"))\n',
        '  for name in ("md5.txt", "metadata.json", "README.md"):\n'
        '    data = read_bytes(f"{original}/{name}")\n'
        '    if name == "metadata.json" and game == "Pt":\n'
        '      metadata = json.loads(data.decode("utf-8"))\n'
        '      metadata["nameDisplayCommit"] = os.environ.get(\n'
        '          "XZ_PATCH_VERSION", "UNKNOWN")\n'
        '      metadata["nameDisplayPatch"] = "platinum-cn-display"\n'
        '      data = json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8")\n'
        '    write_bytes(f"{output}/{name}", data)\n',
        dry)

    print("[integrate] done" + (" (dry-run, nothing written)" if dry else ""))


if __name__ == "__main__":
    main()
