#!/usr/bin/env python3
"""Single source of truth for the five Gen4 games (D/P/Pt/HG/SS).

Two levels, mirroring Xzonn's own build structure:
  GroupConfig - DP / Pt / HGSS: text/font archives, text banks,
                pinyin overlay identity and loader placement.
  GameConfig  - D / P / Pt / HG / SS: per-game JP addresses, hook
                sites and artifact identity.

Platinum values are moved verbatim from the Platinum-only tools;
tools/test_game_config.py asserts the move is exact and that
verify_patch.py still passes on the shipped Platinum artifact.

Loader placement notes (measured 2027-01-02 with clang -Os
assembly of the real loader+stub sources; the CI compiler is
devkitARM GCC, so treat the byte counts as close estimates, not
guarantees - the build itself asserts the cap):
  Pt   arm9 zero area 0x020F8834, cap 0x12C, measured 292.
  DP   stock loader autoload region is only 0x80 bytes; the
       pinyin overlay is moved up 0x100 (0x02264840 -> 0x02264940)
       so the autoload loader+stub region is 0x180, measured 320.
       All 87 retail overlays end at or below the loader address
       0x022647C0; the move costs 0x100 bytes of main arena heap.
  HGSS stock loader sits in a 0x12C arm9 zero area but must keep
       NativeNameIn_LazyMain; measured loader+stub is 308 even
       after dropping the dead LoadOverlay wrapper, so HGSS uses
       the DP mechanism instead: loader as an autoload section at
       0x0226E140 (the stock overlay address, which is also the
       arena-low original value and the end of the highest retail
       overlay, status 12), pinyin overlay moved up 0x180 to
       0x0226E2C0, cap 0x180. Costs 0x180 bytes of arena heap.
       The arm9 zero area at 0x021082C0 is left untouched.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path

ARM9_BASE = 0x02000000
MAGIC = 0x4E445350

HOOKS_BASE = [
    "NameDisplay_GetValue",
    "NameDisplay_SetValue",
    "NameDisplay_RivalName",
    "NameDisplay_SetRivalName",
    "NameDisplay_SetPlayerNameFromString",
    "NameDisplay_SetPlayerNameTemplate",
]
HOOK_JOURNAL = "NameDisplay_JournalGetOnlineEventTrade"


@dataclass(frozen=True)
class GroupConfig:
    group: str
    games: tuple
    primary: str
    font_archive: str          # under data/ in the xzp / original_files
    msg_archive: str           # under data/
    fld_trade_bank: int
    monsname_bank: int
    opening_bank: int
    fld_trade_entries: int
    opening_entries: int
    preset_pairs: int
    preset_header: str         # under src/
    overlay_id: int
    overlay_addr: int          # as built by this patch (DP/HGSS moved up)
    overlay_addr_stock: int    # Xzonn stock config.mk value
    loader_addr: int
    loader_cap: int
    loader_kind: str           # arm9_zero_sinit | autoload_lazy
    inject_overlay_id: int     # -1 when lazy-slot loading
    upstream_overlay_indices: dict = field(default_factory=dict)


@dataclass(frozen=True)
class GameConfig:
    game: str
    group: str
    metadata_id: str
    patch_name: str
    pinyin_game: str           # GAME= value for the pinyin overlay build
    symbols_ld: str
    overlay_elf: str
    loader_elf: str
    arena_lo_addr: int
    fs_load_overlay: int       # ARM code, even address
    features: frozenset        # hall/photo/frontier/tv/journal
    module_imports: dict       # name -> even JP address
    stub_trampolines: tuple    # (addr, stub symbol, original 8 bytes hex)
    record_trampolines: tuple  # (addr, prologue, wrapper, original 12B hex)
    call_sites: tuple          # (site, original target, wrapper)
    journal_bl_site: tuple     # (site, original target, stub symbol) | None
    tv_table_ptr: int          # 0 when no TV hook
    tv_table_orig: int
    rival_offset: int
    string_to_chars: int
    orig_entry8: tuple         # get/set/template entry+8 (fallback tails)
    fallback_templates: tuple  # (label, template hex, wildcard byte idxs)
    mon_params: dict

    @property
    def hooks(self):
        hooks = list(HOOKS_BASE)
        if "journal" in self.features:
            hooks.append(HOOK_JOURNAL)
        return hooks

    @property
    def prologues(self):
        out = ["NameDisplay_HallGetPrologue"]
        if "journal" in self.features:
            out += ["NameDisplay_JournalTradePrologue",
                    "NameDisplay_JournalGTSPrologue"]
        return out

    @property
    def wrappers(self):
        out = ["NameDisplay_HallOfFameAddEntry"]
        if "frontier" in self.features:
            out.append("NameDisplay_CopyToFrontierMon")
        out.append("NameDisplay_PhotoSetData")
        if "tv" in self.features:
            out += ["NameDisplay_TVSaveSegment",
                    "NameDisplay_TVLoadMessage"]
        if "journal" in self.features:
            out += ["NameDisplay_JournalGetOnlineEventTrade",
                    "NameDisplay_HallOfFameGetEntry",
                    "NameDisplay_JournalCreateTrade",
                    "NameDisplay_JournalCreateGTS"]
        else:
            out.append("NameDisplay_HallOfFameGetEntry")
        return out

    @property
    def selector_count(self):
        return len(self.hooks)


GROUPS = {
    "DP": GroupConfig(
        group="DP", games=("D", "P"), primary="D",
        font_archive="graphic/font.narc",
        msg_archive="msgdata/msg.narc",
        fld_trade_bank=324, monsname_bank=356, opening_bank=368,
        fld_trade_entries=8, opening_entries=90, preset_pairs=46,
        preset_header="preset_names_DP.h",
        overlay_id=0, overlay_addr=0x02264940,
        overlay_addr_stock=0x02264840,
        loader_addr=0x022647C0, loader_cap=0x180,
        loader_kind="autoload_lazy", inject_overlay_id=-1,
        upstream_overlay_indices={"status": 11, "menu": 71,
                                  "gts": 80, "pal_park": 83},
    ),
    "Pt": GroupConfig(
        group="Pt", games=("Pt",), primary="Pt",
        font_archive="graphic/pl_font.narc",
        msg_archive="msgdata/pl_msg.narc",
        fld_trade_bank=369, monsname_bank=408, opening_bank=421,
        fld_trade_entries=8, opening_entries=90, preset_pairs=48,
        preset_header="preset_names.h",
        overlay_id=0, overlay_addr=0x0226FFC0,
        overlay_addr_stock=0x0226FFC0,
        loader_addr=0x020F8834, loader_cap=0x12C,
        loader_kind="arm9_zero_sinit", inject_overlay_id=60,
        upstream_overlay_indices={"status": 16, "search": 62,
                                  "menu": 88, "gts": 94,
                                  "pal_park": 97},
    ),
    "HGSS": GroupConfig(
        group="HGSS", games=("HG", "SS"), primary="HG",
        font_archive="a/0/1/6",
        msg_archive="a/0/2/7",
        fld_trade_bank=198, monsname_bank=232, opening_bank=247,
        fld_trade_entries=26, opening_entries=86, preset_pairs=46,
        preset_header="preset_names_HGSS.h",
        overlay_id=11, overlay_addr=0x0226E2C0,
        overlay_addr_stock=0x0226E140,
        loader_addr=0x0226E140, loader_cap=0x180,
        loader_kind="autoload_lazy", inject_overlay_id=-1,
        upstream_overlay_indices={"field": 1, "status": 12,
                                  "menu": 65, "pal_park": 74,
                                  "pokewalker": 112, "ap": 122},
    ),
}

# Fallback replay templates in stub selector order, as they appear
# in the loader bytes (literal-load immediates wildcarded). The
# get/set/template blocks replay each game's original entry bytes.
_FALLBACK_PT = (
    ("get", "f0b583b00191011c004b1847", (8,)),
    ("set", "f8b594b00191011c004b1847", (8,)),
    ("rival getter", "004940187047", (0,)),
    ("rival setter", "004bc018", (0,)),
    ("player setter", "0300080019000822004b1847", (8,)),
    ("player template", "38b5050010000c00004b1847", (8,)),
    ("journal unpack", "004b1847", (0,)),
)
_FALLBACK_DP = (
    ("get", "f0b583b000900191004b1847", (8,)),
    ("set", "f0b593b000900191004b1847", (8,)),
    ("rival getter", "004940187047", (0,)),
    ("rival setter", "004bc018", (0,)),
    ("player setter", "0300080019000822004b1847", (8,)),
    # Assembled stub replay: push {r4,r5,lr}; sub sp,#4;
    # movs r5,r0 (0500, not the original entry's adds 051c);
    # movs r4,r1 (0c00); ldr r3,[pc,#imm]; bx r3.
    ("player template", "30b581b005000c00004b1847", (8,)),
    ("journal unpack", "004b1847", (0,)),
)
_FALLBACK_HGSS = _FALLBACK_PT[:6]

_MON_PT = {"nickname": 117, "nickname_and_flag": 118,
           "nickname_string": 119, "nickname_string_and_flag": 120,
           "species_name": 179, "param_max": 179}
_MON_DP = {"nickname": 116, "nickname_and_flag": 117,
           "nickname_string": 118, "nickname_string_and_flag": 119,
           "species_name": 178, "param_max": 178}
_MON_HGSS = dict(_MON_PT, param_max=187)

_PT_IMPORTS = {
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
_DP_IMPORTS = {
    "MessageLoader_GetSpeciesName": 0x0200AB00,
    "String_CopyChars": 0x02022CE4,
    "String_ToChars": 0x02022C3C,
    "CharCode_Compare": 0x02002410,
    "HallOfFame_AddEntry_Orig": 0x0202C9FC,
    "PhotoPokemon_SetDataFromMon_Orig": 0x02029220,
    "FieldSystem_SaveTVSegment": 0x020665D0,
    "TVSegment_LoadMessage_RateThatNameChange_Orig": 0x02065E3C,
    "JournalEntry_GetOnlineEventTrade_Orig": 0x0202A0D4,
    "SetStringTemplateArg": 0x0200BDE4,
}
_HGSS_IMPORTS = {
    "MessageLoader_GetSpeciesName": 0x0200BB40,
    "String_CopyChars": 0x02026564,
    "String_ToChars": 0x0202662C,
    "CharCode_Compare": 0x02002054,
    "HallOfFame_AddEntry_Orig": 0x0202DC9C,
    "CopyPokemonToFrontierMon_Orig": 0x0204ADE0,
    "PhotoPokemon_SetDataFromMon_Orig": 0x0202B210,
    "SetStringTemplateArg": 0x0200BD10,
}


def _dp_game(game, metadata_id, arena, fs_load, tv_ptr):
    return GameConfig(
        game=game, group="DP", metadata_id=metadata_id,
        patch_name="gen4-cn-display", pinyin_game=game,
        symbols_ld=f"symbols_{game}.ld",
        overlay_elf=f"{game}_overlay_0000.elf",
        loader_elf=f"{game}_overlay_ldr.elf",
        arena_lo_addr=arena, fs_load_overlay=fs_load,
        features=frozenset({"hall", "photo", "tv", "journal"}),
        module_imports=dict(_DP_IMPORTS),
        stub_trampolines=(
            (0x0206E194, "NameDisplay_StubGet", "f0b583b000900191"),
            (0x0206D960, "NameDisplay_StubSet", "f0b593b000900191"),
            (0x02026160, "NameDisplay_StubRivalName", "014940187047c046"),
            (0x02026148, "NameDisplay_StubRivalSetter", "021c081c02495118"),
            (0x02024BE0, "NameDisplay_StubPlayerSetter", "021c081c111c0822"),
            (0x0200BDAC, "NameDisplay_StubPlayerTemplate",
             "30b581b0051c0c1c"),
        ),
        record_trampolines=(
            (0x0202C8BC, "NameDisplay_HallGetPrologue",
             "NameDisplay_HallOfFameGetEntry",
             "f0b581b0051c0e1c171c1c1c"),
            (0x0202A4DC, "NameDisplay_JournalTradePrologue",
             "NameDisplay_JournalCreateTrade",
             "f0b581b0071c0d1c00921e1c"),
            (0x0202A3F8, "NameDisplay_JournalGTSPrologue",
             "NameDisplay_JournalCreateGTS",
             "f0b581b0071c0d1c00921e1c"),
        ),
        call_sites=(
            (0x0204B55C, 0x0202C9FC, "NameDisplay_HallOfFameAddEntry"),
            (0x02029212, 0x02029220, "NameDisplay_PhotoSetData"),
            (0x020285CC, 0x02029220, "NameDisplay_PhotoSetData"),
            (0x02065ED0, 0x020665D0, "NameDisplay_TVSaveSegment"),
        ),
        journal_bl_site=(0x0202A27E, 0x0202A0D4,
                         "NameDisplay_StubJournalGet"),
        tv_table_ptr=tv_ptr, tv_table_orig=0x02065E3D,
        rival_offset=0x724, string_to_chars=0x02022C3C,
        orig_entry8=(0x0206E19C, 0x0206D968, 0x0200BDB4),
        fallback_templates=_FALLBACK_DP,
        mon_params=dict(_MON_DP),
    )


def _hgss_game(game, metadata_id):
    return GameConfig(
        game=game, group="HGSS", metadata_id=metadata_id,
        patch_name="gen4-cn-display", pinyin_game="HGSS",
        symbols_ld="symbols_HGSS.ld",
        overlay_elf="hgss_overlay_0011.elf",
        loader_elf="hgss_overlay_ldr.elf",
        arena_lo_addr=0x020D24D4, fs_load_overlay=0x020D85D8,
        features=frozenset({"hall", "photo", "frontier"}),
        module_imports=dict(_HGSS_IMPORTS),
        stub_trampolines=(
            (0x0206E0E0, "NameDisplay_StubGet", "f0b583b00191011c"),
            (0x0206E828, "NameDisplay_StubSet", "f8b594b00191011c"),
            (0x0202A534, "NameDisplay_StubRivalName", "2721090140187047"),
            (0x0202A53C, "NameDisplay_StubRivalSetter", "021c081c27210901"),
            (0x02028AE4, "NameDisplay_StubPlayerSetter", "024b021c081c111c"),
            (0x0200BD60, "NameDisplay_StubPlayerTemplate",
             "38b5051c101c0c1c"),
        ),
        record_trampolines=(
            (0x0202DEE8, "NameDisplay_HallGetPrologue",
             "NameDisplay_HallOfFameGetEntry",
             "f8b5051c0e1c171c1c1c002d"),
        ),
        call_sites=(
            (0x02052508, 0x0202DC9C, "NameDisplay_HallOfFameAddEntry"),
            (0x0204AF3C, 0x0204ADE0, "NameDisplay_CopyToFrontierMon"),
            (0x0202B29C, 0x0202B210, "NameDisplay_PhotoSetData"),
        ),
        journal_bl_site=None,
        tv_table_ptr=0, tv_table_orig=0,
        rival_offset=0x270, string_to_chars=0x0202662C,
        orig_entry8=(0x0206E0E8, 0x0206E830, 0x0200BD68),
        fallback_templates=_FALLBACK_HGSS,
        mon_params=dict(_MON_HGSS),
    )


GAMES = {
    "D": _dp_game("D", "xzonn-ADAJ", 0x020CE978, 0x020D4384, 0x020F9790),
    "P": _dp_game("P", "xzonn-APAJ", 0x020CE97C, 0x020D4388, 0x020F9794),
    "Pt": GameConfig(
        game="Pt", group="Pt", metadata_id="xzonn-CPUJ",
        patch_name="platinum-cn-display", pinyin_game="Pt",
        symbols_ld="symbols_Pt.ld",
        overlay_elf="pt_overlay_0000.elf",
        loader_elf="pt_overlay_ldr.elf",
        arena_lo_addr=0x020C27AC, fs_load_overlay=0x020C82F8,
        features=frozenset({"hall", "photo", "frontier", "tv",
                            "journal"}),
        module_imports=dict(_PT_IMPORTS),
        stub_trampolines=(
            (0x02073E58, "NameDisplay_StubGet", "f0b583b00191011c"),
            (0x02074560, "NameDisplay_StubSet", "f8b594b00191011c"),
            (0x02027420, "NameDisplay_StubRivalName", "014940187047c046"),
            (0x0202742C, "NameDisplay_StubRivalSetter", "021c081c0249034b"),
            (0x02025A94, "NameDisplay_StubPlayerSetter", "024b021c081c111c"),
            (0x0200B3D4, "NameDisplay_StubPlayerTemplate",
             "38b5051c101c0c1c"),
        ),
        record_trampolines=(
            (0x0202DD9C, "NameDisplay_HallGetPrologue",
             "NameDisplay_HallOfFameGetEntry",
             "f8b5051c0e1c171c1c1c002d"),
            (0x0202BCC4, "NameDisplay_JournalTradePrologue",
             "NameDisplay_JournalCreateTrade",
             "f8b5071c06980d1c00921e1c"),
            (0x0202BD94, "NameDisplay_JournalGTSPrologue",
             "NameDisplay_JournalCreateGTS",
             "f8b5071c06980d1c00921e1c"),
        ),
        call_sites=(
            (0x0205256C, 0x0202DB50, "NameDisplay_HallOfFameAddEntry"),
            (0x0204A734, 0x0204A5D8, "NameDisplay_CopyToFrontierMon"),
            (0x02029568, 0x020294DC, "NameDisplay_PhotoSetData"),
            (0x02029F92, 0x020294DC, "NameDisplay_PhotoSetData"),
            (0x0206CEF0, 0x0206C638, "NameDisplay_TVSaveSegment"),
        ),
        journal_bl_site=(0x0202BFF4, 0x0202C0F4,
                         "NameDisplay_StubJournalGet"),
        tv_table_ptr=0x020EF67C, tv_table_orig=0x0206CEF9,
        rival_offset=0x724, string_to_chars=0x020239E4,
        orig_entry8=(0x02073E60, 0x02074568, 0x0200B3DC),
        fallback_templates=_FALLBACK_PT,
        mon_params=dict(_MON_PT),
    ),
    "HG": _hgss_game("HG", "xzonn-IPKJ"),
    "SS": _hgss_game("SS", "xzonn-IPGJ"),
}

# Pinyin-overlay build granularity: GAME= values accepted by
# Xzonn's config.mk, mapped to a representative game config.
PINYIN_GAMES = {"D": "D", "P": "P", "Pt": "Pt", "HGSS": "HG"}


def load_game(game):
    if game not in GAMES:
        raise SystemExit(
            f"unknown game {game!r}; expected one of {sorted(GAMES)}")
    return GAMES[game], GROUPS[GAMES[game].group]


def load_pinyin_game(pinyin_game):
    if pinyin_game in GAMES and pinyin_game in ("HG", "SS"):
        pinyin_game = "HGSS"
    if pinyin_game not in PINYIN_GAMES:
        raise SystemExit(
            f"unknown pinyin game {pinyin_game!r}; expected one of "
            f"{sorted(PINYIN_GAMES)} (or HG/SS)")
    return load_game(PINYIN_GAMES[pinyin_game])


def golden_path(repo, game):
    return Path(repo) / "tools" / "golden" / f"{game}.json"


def load_golden(repo, game):
    """Golden manifest dict, or None when not pinned yet."""
    path = golden_path(repo, game)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def symbols_extra_text(cfg):
    """Linker-script import definitions (addr|1) for one game.

    For Platinum this reproduces the historical SYMBOLS_Pt_EXTRA
    block byte for byte (asserted in tools/test_game_config.py).
    """
    header = """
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
"""
    if cfg.game != "Pt":
        header = header.replace("JP Platinum", f"JP {cfg.game}")
    lines = "".join(
        f"{name} = 0x{addr:08X}|1;\n"
        for name, addr in cfg.module_imports.items())
    return header + lines
