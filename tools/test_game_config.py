#!/usr/bin/env python3
"""Config self-checks: Platinum spot values from the shipped
build, DP/HGSS configuration internally consistent, every
nd_game.h variant define agrees with game_config.py, preset
headers match group counts, fallback templates match the
assembled stub replay bytes.

This does NOT verify a built artifact; that is
tools/verify_patch.py (strict) plus the mutation harness.

Run: python3 tools/test_game_config.py [repo]
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import game_config as gc  # noqa: E402

REPO = Path(sys.argv[1]) if len(sys.argv) > 1 else \
    Path(__file__).resolve().parent.parent
failures = []


def check(name, ok, detail=""):
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    if not ok:
        failures.append(name)


# Platinum spot values from the shipped build (build #10).
pt, ptg = gc.load_game("Pt")
check("Pt patch identity", pt.patch_name == "platinum-cn-display"
      and pt.metadata_id == "xzonn-CPUJ")
check("Pt loader/overlay", ptg.loader_addr == 0x020F8834
      and ptg.loader_cap == 0x12C and ptg.overlay_addr == 0x0226FFC0)
check("Pt banks", (ptg.fld_trade_bank, ptg.monsname_bank,
                   ptg.opening_bank) == (369, 408, 421))
check("Pt selector count", pt.selector_count == 7)
check("Pt symbols block: exactly the 11 import lines, addr|1",
      sorted(re.findall(r"(?m)^(\w+) = (0x[0-9A-F]+)\|1;$",
                        gc.symbols_extra_text(pt)))
      == sorted((name, f"0x{addr:08X}")
                for name, addr in pt.module_imports.items()))

# Group/game consistency.
for group in gc.GROUPS.values():
    check(f"{group.group} primary in games",
          group.primary in group.games)
    if group.loader_kind == "autoload_lazy":
        check(f"{group.group} autoload loader region ends at or "
              "before overlay",
              group.loader_addr + group.loader_cap
              <= group.overlay_addr)
    else:
        check(f"{group.group} arm9 zero-area loader cap 0x12C",
              group.loader_cap == 0x12C)
    for game in group.games:
        cfg, g = gc.load_game(game)
        check(f"{game} group backref", g is group)
        check(f"{game} trampoline entry bytes 8B",
              all(len(bytes.fromhex(e)) == 8
                  for _a, _s, e in cfg.stub_trampolines))
        check(f"{game} record entry bytes 12B",
              all(len(bytes.fromhex(e)) == 12
                  for _a, _p, _w, e in cfg.record_trampolines))
        check(f"{game} fallback templates == selectors",
              len(cfg.fallback_templates) == cfg.selector_count)
        check(f"{game} hooks == selectors",
              len(cfg.hooks) == cfg.selector_count)
        check(f"{game} imports even",
              all(a % 2 == 0 for a in cfg.module_imports.values()))
        # Get/set fallback templates start with the exact entry
        # bytes the trampoline overwrote, then ldr/bx tail.
        check(f"{game} get fallback template = entry + ldr/bx",
              cfg.fallback_templates[0][1]
              == cfg.stub_trampolines[0][2] + "004b1847")
        check(f"{game} set fallback template = entry + ldr/bx",
              cfg.fallback_templates[1][1]
              == cfg.stub_trampolines[1][2] + "004b1847")
        # Player-template fallback is the assembled stub replay,
        # which is NOT the original entry bytes: movs encodes as
        # 0500/0c00 (not adds 051c/0c1c), and Pt/HGSS also replay
        # movs r0,r2 (1000). Pin the full template per group.
        want_template = {
            "DP": "30b581b005000c00004b1847",
            "Pt": "38b5050010000c00004b1847",
            "HGSS": "38b5050010000c00004b1847",
        }[cfg.group]
        check(f"{game} template fallback template exact",
              cfg.fallback_templates[5][1] == want_template)

# MON_DATA parameters.
check("DP MON offset -1",
      gc.GAMES["D"].mon_params["nickname"] == 116
      and gc.GAMES["D"].mon_params["species_name"] == 178
      and gc.GAMES["D"].mon_params["param_max"] == 178)
check("HGSS MON max 187",
      gc.GAMES["HG"].mon_params["param_max"] == 187
      and gc.GAMES["HG"].mon_params["nickname"] == 117)
check("DP banks", (gc.GROUPS["DP"].fld_trade_bank,
                   gc.GROUPS["DP"].monsname_bank,
                   gc.GROUPS["DP"].opening_bank) == (324, 356, 368))
check("HGSS banks", (gc.GROUPS["HGSS"].fld_trade_bank,
                     gc.GROUPS["HGSS"].monsname_bank,
                     gc.GROUPS["HGSS"].opening_bank) == (198, 232, 247))

# nd_game.h agreement: parse each variant section and compare
# every define against game_config (token presence proved
# nothing about which section a value sat in).
nd = (REPO / "src/nd_game.h").read_text(encoding="utf-8")
sections = {}
current = None
for line in nd.splitlines():
    m = re.match(r"#if defined\(ND_VARIANT_(\w+)\)", line)
    if m:
        current = m.group(1)
        sections[current] = {}
        continue
    m = re.match(r"#elif defined\(ND_VARIANT_(\w+)\)", line)
    if m:
        current = m.group(1)
        sections[current] = {}
        continue
    if line.startswith("#else"):
        current = "Pt"
        sections[current] = {}
        continue
    if line.startswith("#endif"):
        current = None
        continue
    m = re.match(r"#define (ND_\w+) (0x[0-9A-Fa-f]+|\d+)$", line)
    if m and current:
        sections[current][m.group(1)] = int(m.group(2), 0)
for group_name, game in (("DP", "D"), ("Pt", "Pt"), ("HGSS", "HG")):
    cfg, _g = gc.load_game(game)
    want = {
        "ND_MON_NICKNAME": cfg.mon_params["nickname"],
        "ND_MON_NICKNAME_AND_FLAG":
            cfg.mon_params["nickname_and_flag"],
        "ND_MON_NICKNAME_STRING": cfg.mon_params["nickname_string"],
        "ND_MON_NICKNAME_STRING_AND_FLAG":
            cfg.mon_params["nickname_string_and_flag"],
        "ND_MON_SPECIES_NAME": cfg.mon_params["species_name"],
        "ND_MON_PARAM_MAX": cfg.mon_params["param_max"],
        "ND_GET_ENTRY": cfg.stub_trampolines[0][0],
        "ND_SET_ENTRY": cfg.stub_trampolines[1][0],
        "ND_TEMPLATE_ENTRY": cfg.stub_trampolines[5][0],
        "ND_RIVAL_OFFSET": cfg.rival_offset,
        "ND_STRING_TO_CHARS": cfg.string_to_chars,
        "ND_SELECTOR_COUNT": cfg.selector_count,
        "ND_HAS_FRONTIER": int("frontier" in cfg.features),
        "ND_HAS_TV": int("tv" in cfg.features),
        "ND_HAS_JOURNAL": int("journal" in cfg.features),
    }
    if "journal" in cfg.features:
        want["ND_JOURNAL_GET_ORIG"] = cfg.module_imports[
            "JournalEntry_GetOnlineEventTrade_Orig"]
    check(f"nd_game.h {group_name} defines == game_config",
          sections.get(group_name) == want,
          f"got {sections.get(group_name)} want {want}")

# Preset headers.
for group in gc.GROUPS.values():
    text = (REPO / "src" / group.preset_header).read_text(
        encoding="utf-8")
    m = re.search(r"#define PRESET_NAME_COUNT (\d+)", text)
    check(f"{group.group} preset count {group.preset_pairs}",
          m is not None and int(m.group(1)) == group.preset_pairs)

# Golden: Pt pinned, others not yet (bootstrap until first build).
check("Pt golden pinned", gc.load_golden(REPO, "Pt") is not None)
for game in ("D", "P", "HG", "SS"):
    check(f"{game} golden not pinned yet",
          gc.load_golden(REPO, game) is None)

if failures:
    print(f"FAIL: {failures}")
    sys.exit(1)
print("PASS: game_config self-checks")
