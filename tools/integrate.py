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
import shutil
import struct
import sys
from pathlib import Path

ARM9_BASE = 0x02000000
# Record entry trampolines: symbol -> JP entry address.
REPLAY_ENTRIES = {
    "HallOfFame_GetEntryPokemonData_Orig": 0x0202DD9C,
    "JournalEntry_CreateEventGotPokemonFromTrade_Orig": 0x0202BCC4,
    "JournalEntry_CreateEventGotPokemonGTS_Orig": 0x0202BD94,
}

SYMBOLS_Pt_EXTRA = """
/* Name-display module imports (JP Platinum, see ADDRESSES.md and
   RECORD_ADDRESSES.md in the name-display repository).
   CRITICAL: these Thumb functions must be defined at their EVEN
   addresses, exactly like Xzonn's own imports above. Defining an
   absolute symbol as addr|1 gives it no Thumb marking, so GNU ld
   encodes every call as BLX-immediate, switching the CPU to ARM
   state inside Thumb game code - build #5 black-screened on
   continue and froze after naming for exactly this reason
   (17 BLX call sites in the artifact). Even absolute symbols
   encode as BL and stay in Thumb state. */
MessageLoader_GetSpeciesName = 0x0200B1B4;
String_CopyChars = 0x0202391C;
String_ToChars = 0x020239E4;
CharCode_Compare = 0x0200220C;
HallOfFame_AddEntry_Orig = 0x0202DB50;
CopyPokemonToFrontierMon_Orig = 0x0204A5D8;
PhotoPokemon_SetDataFromMon_Orig = 0x020294DC;
FieldSystem_SaveTVSegment = 0x0206C638;
TVSegment_LoadMessage_RateThatNameChange_Orig = 0x0206CEF8;
JournalEntry_GetOnlineEventTrade_Orig = 0x0202C0F4;
SetStringTemplateArg = 0x0200B384;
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
  # and state halfword must exist and decode inside the zero area,
  # in selector order, so a stub layout change fails the build
  # instead of shipping a broken fallback path.
  for symbol in ("NameDisplay_StubGet", "NameDisplay_StubSet",
                 "NameDisplay_StubRivalName", "NameDisplay_StubRivalSetter",
                 "NameDisplay_StubPlayerSetter",
                 "NameDisplay_StubPlayerTemplate",
                 "NameDisplay_StubFallbackOffsets", "NameDisplay_StubState",
                 "NameDisplay_StubFallbackBase", "NameDisplay_StubEnd",
                 "Pinyin_LoadOnce"):
    if symbol not in loader_symbols:
      raise ValueError(f"loader symbol {symbol} missing")
  table_addr = loader_symbols["NameDisplay_StubFallbackOffsets"] & ~1
  state_addr = loader_symbols["NameDisplay_StubState"] & ~1
  if state_addr != table_addr + 6:
    raise ValueError("stub state halfword is not at fallback table + 6")
  loader_base = 0x020F8834
  table_off = table_addr - loader_base
  offsets = loader[table_off:table_off + 6]
  targets = [table_addr + b for b in offsets]
  if any(not b & 1 for b in offsets) or \
          any(not loader_base <= (t & ~1) < loader_base + len(loader)
              for t in targets) or len(set(targets)) != 6:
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
  # callers are only reachable in-game after the main get hook has
  # loaded the module (see AUDIT.md residual-risk note).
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
    (0x0202BFF4, 0x0202C0F4, "NameDisplay_JournalGetOnlineEventTrade"),
  ):
    offset = site - ARM9_BASE
    target = _nd_thumb_bl_target(arm9, offset)
    if target != orig:
      raise ValueError(f"BL at {site:#010x} targets {target:#010x}, expected {orig:#010x}")
    write(offset, _nd_thumb_bl(site, symbols[wrapper] & ~1),
          f"call site -> {wrapper}")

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
        halfwords = struct.unpack("<6H", entry)
        for hw in halfwords:
            top5 = hw >> 11
            if top5 in (0b11110, 0b11111, 0b11100, 0b01001, 0b10100) or hw >> 12 == 0b1101:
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

    # 1. Copy module sources into the pinyin overlay / loader.
    for name in ("name_display.c", "record_hooks.c", "trainer_name.c",
                 "hooks.S", "jp_species_names.h", "preset_names.h"):
        print(f"[integrate] copy src/{name} -> overlay/src/")
        if not dry:
            shutil.copyfile(repo / "src" / name, overlay_src / name)
    print("[integrate] copy src/stub.S -> overlay_ldr/src/")
    if not dry:
        shutil.copyfile(repo / "src/stub.S", loader_src / "stub.S")
    gen_replay(xzonn, overlay_src / "replay_gen.S", dry)

    # 2. Overlay Makefile: add module objects for Platinum only.
    patch_text(
        xzonn / "asm/pinyin_keyboard/overlay/Makefile",
        "ASM_SRCS:= $(PINYIN_SOURCE_DIR)/embedded_resources.S $(PINYIN_SOURCE_DIR)/misc.S\n",
        "ASM_SRCS:= $(PINYIN_SOURCE_DIR)/embedded_resources.S $(PINYIN_SOURCE_DIR)/misc.S\n"
        "ifeq ($(GAME),Pt)\n"
        "C_SRCS  += src/name_display.c src/record_hooks.c src/trainer_name.c\n"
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
        " * wrapper below and the name-display stub (stub.S). Returns\n"
        " * nonzero when the overlay is loaded. Cookie states:\n"
        " *   0x50494E59        not loaded, no failed attempt yet\n"
        " *   1                 loading (stored before FS_LoadOverlay, so a\n"
        " *                     concurrent stub/static-init caller cannot\n"
        " *                     start a second load of overlay 0)\n"
        " *   0                 loaded (the other path must not reload)\n"
        " *   0x50494E59 + n    n failed attempts (failure restores the\n"
        " *                     cookie to this state, so a later call may\n"
        " *                     retry); at +3 the failure is latched and\n"
        " *                     no further FS attempt is made, preventing\n"
        " *                     a retry storm on every hooked call. */\n"
        "int Pinyin_LoadOnce() {\n"
        "    /* Keep this in .data so the tiny loader needs no extra ARM9 BSS section. */\n"
        "    static u32 loadCookie = 0x50494E59;\n"
        "    u32 cookie = loadCookie;\n"
        "    if (cookie == 0) {\n"
        "        return 1;\n"
        "    }\n"
        "    if (cookie == 1 || cookie >= 0x50494E59 + 3) {\n"
        "        return 0;\n"
        "    }\n"
        "    loadCookie = 1;\n"
        "    cookie = FS_LoadOverlay(0, OVERLAY_ID) ? 0 : cookie + 1;\n"
        "    loadCookie = cookie;\n"
        "    return cookie == 0;\n"
        "}\n"
        "\n"
        "void LoadOverlay() {\n"
        "    Pinyin_LoadOnce();\n",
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
