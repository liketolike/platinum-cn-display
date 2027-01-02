#!/usr/bin/env python3
"""After the pinyin overlay (with the name-display module) is linked,
extract the module magic address from its ELF symbol table and
generate nd_addrs.h for the loader stub build. The hook dispatch
table follows the magic word in the overlay (hooks.S), so only the
magic address is needed by the stub itself. With --symbols-out, all
module symbol addresses are also written as JSON so that
tools/verify_patch.py can compare every trampoline / call-site /
dispatch-table target in the built patch against the exact linked
addresses (in dispatch order), instead of only range-checking them.

Fails loudly if any required symbol is missing, duplicated, not
STT_FUNC in an executable section (functions), outside the overlay
RAM range (base 0x0226FFC0, the pinyin overlay load address), not
Thumb where a function is expected, or duplicated where distinct
targets are required, so a placeholder address can never ship
silently (stub.S also #errors without the generated header). The
magic + dispatch words are read back from the ELF section bytes,
undefined symbols must be linker-script imports (--symbols-ld)
or the ENTRY(_start) placeholder (ELF_UNDEFINED_OK),
and every module import must be defined as addr|1: GNU ld treats
an even absolute symbol as ARM and encodes Thumb calls to it as
BLX-immediate, switching to ARM state in Thumb game code (build
#5 black screen / freeze; Xzonn's addr|1 imports encode as BL). The ELF SHA-256 is recorded in the JSON
so verify can bind the JSON to the exact ELF it came from."""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from elf_min import Elf, ElfError, SHF_EXECINSTR, SHN_ABS, STT_FUNC  # noqa: E402
from verify_patch import (  # noqa: E402
    ELF_UNDEFINED_OK, MODULE_IMPORTS, parse_symbols_ld)

OVERLAY_LO = 0x0226FFC0
OVERLAY_HI = 0x02400000
ARM9_BASE = 0x02000000
MAGIC = 0x4E445350

# Dispatch-table order (stub selectors 0..6). verify_patch.py
# compares the table in the built overlay against this order.
HOOKS = [
    "NameDisplay_GetValue",
    "NameDisplay_SetValue",
    "NameDisplay_RivalName",
    "NameDisplay_SetRivalName",
    "NameDisplay_SetPlayerNameFromString",
    "NameDisplay_SetPlayerNameTemplate",
    "NameDisplay_JournalGetOnlineEventTrade",
]
PROLOGUES = [
    "NameDisplay_HallGetPrologue",
    "NameDisplay_JournalTradePrologue",
    "NameDisplay_JournalGTSPrologue",
]
WRAPPERS = [
    "NameDisplay_HallOfFameAddEntry",
    "NameDisplay_CopyToFrontierMon",
    "NameDisplay_PhotoSetData",
    "NameDisplay_TVSaveSegment",
    "NameDisplay_TVLoadMessage",
    "NameDisplay_JournalGetOnlineEventTrade",
    "NameDisplay_HallOfFameGetEntry",
    "NameDisplay_JournalCreateTrade",
    "NameDisplay_JournalCreateGTS",
]


def check_function(elf, globals_, name):
    if name not in globals_:
        raise SystemExit(f"symbol {name} not in overlay ELF; module not linked?")
    sym = globals_[name]
    addr = sym["value"]
    if sym["type"] != STT_FUNC:
        raise SystemExit(
            f"{name} symbol type {sym['type']} is not STT_FUNC; "
            "a data/absolute symbol at a function address has no "
            "Thumb marking and calls to it encode as BLX")
    sec = elf.sections[sym["shndx"]] if sym["shndx"] < len(elf.sections) else None
    if sec is None or not sec["flags"] & SHF_EXECINSTR:
        raise SystemExit(
            f"{name} is not defined in an executable section "
            f"(shndx={sym['shndx']})")
    if not addr & 1:
        raise SystemExit(f"{name} address {addr:#010x} is not Thumb (odd)")
    if not OVERLAY_LO <= (addr & ~1) < OVERLAY_HI:
        raise SystemExit(
            f"{name} address {addr:#010x} outside overlay RAM range "
            f"{OVERLAY_LO:#010x}..{OVERLAY_HI:#010x}")
    print(f"[stub-addrs] {name} = {addr:#010x}")
    return addr


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--overlay-elf", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--symbols-out", help="optional JSON of all module symbols")
    ap.add_argument("--symbols-ld",
                    help="integrated symbols_Pt.ld; undefined ELF symbols "
                         "must be defined there")
    args = ap.parse_args()

    elf_bytes = Path(args.overlay_elf).read_bytes()
    try:
        elf = Elf(elf_bytes)
        globals_ = elf.global_symbols()
    except ElfError as exc:
        raise SystemExit(f"[stub-addrs] {exc}") from exc

    result = {"hooks": {}, "prologues": {}, "wrappers": {}}
    for name in HOOKS:
        result["hooks"][name] = check_function(elf, globals_, name)
    for name in PROLOGUES:
        result["prologues"][name] = check_function(elf, globals_, name)
    for name in WRAPPERS:
        result["wrappers"][name] = check_function(elf, globals_, name)
    for group in ("hooks", "prologues", "wrappers"):
        addrs = list(result[group].values())
        if len(set(addrs)) != len(addrs):
            raise SystemExit(f"{group} addresses are not distinct: {addrs}")

    if "NameDisplay_Magic" not in globals_:
        raise SystemExit("symbol NameDisplay_Magic not in overlay ELF")
    magic_sym = globals_["NameDisplay_Magic"]
    if magic_sym["shndx"] in (0, SHN_ABS):
        raise SystemExit("NameDisplay_Magic is not defined in a section")
    magic = magic_sym["value"] & ~1
    print(f"[stub-addrs] NameDisplay_Magic = {magic:#010x}")
    if magic % 4:
        raise SystemExit(f"NameDisplay_Magic address {magic:#010x} is not 4-aligned")
    if not OVERLAY_LO <= magic < OVERLAY_HI:
        raise SystemExit(
            f"NameDisplay_Magic address {magic:#010x} outside overlay RAM range")
    words = elf.bytes_at(magic, 32)
    expected = struct.pack(
        "<8I", MAGIC, *[result["hooks"][name] for name in HOOKS])
    if words != expected:
        raise SystemExit(
            "magic + dispatch table in ELF bytes do not match the "
            f"hook symbols: {words.hex() if words else None} "
            f"!= {expected.hex()}")
    result["magic"] = magic
    result["hook_order"] = HOOKS
    result["elf_sha256"] = hashlib.sha256(elf_bytes).hexdigest()

    # Scoped to our imports: they must be addr|1 like Xzonn's own
    # symbols_Pt.ld imports, which encode as BL in the artifact;
    # even definitions encode as BLX (build #5, 17 sites).
    wrong_abs = sorted(
        name for name, addr in MODULE_IMPORTS.items()
        if name in globals_ and globals_[name]["shndx"] == SHN_ABS
        and globals_[name]["value"] != addr | 1)
    if wrong_abs:
        raise SystemExit(
            f"module imports not defined as addr|1 {wrong_abs}: "
            "define Thumb imports as addr|1 or calls "
            "encode as BLX")
    if args.symbols_ld:
        ld_imports = parse_symbols_ld(
            Path(args.symbols_ld).read_text(encoding="utf-8"))
        # ELF_UNDEFINED_OK: Xzonn's ENTRY(_start) placeholder, never
        # defined or called (see verify_patch.py). Build #7 failed
        # here on exactly ['_start'].
        undef = [name for name in elf.undefined()
                 if name not in ld_imports
                 and name not in ELF_UNDEFINED_OK]
        if undef:
            raise SystemExit(
                f"undefined overlay symbols not in symbols_Pt.ld: {undef}")

    lines = ["/* GENERATED by tools/gen_stub_addrs.py - do not edit. */",
             f"#define ND_MODULE_MAGIC_ADDR {magic:#010x}"]
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[stub-addrs] wrote {args.out}")
    if args.symbols_out:
        Path(args.symbols_out).write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"[stub-addrs] wrote {args.symbols_out}")


if __name__ == "__main__":
    main()
