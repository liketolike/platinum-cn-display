#!/usr/bin/env python3
"""Generate a candidate golden manifest for one game from a
bootstrap-built Patch-<game>.xzp.

Usage:
  python3 gen_golden.py --game D --xzp Patch-D.xzp --xzonn <clone>
      [--stock-xzp Patch-D-stock.xzp] [--out candidate.json]

The candidate is NOT pinned automatically: a human reviews it
(especially allowed_arm9_diff_extra and changed_overlay_entries,
which must be derived against a stock Xzonn build of the same
game, not from the integrated artifact alone) and copies it to
tools/golden/<game>.json in a separate commit. CI must never pin
golden data from the same run that produced the artifact.

Without --stock-xzp, allowed_arm9_diff_extra is emitted empty and
the arm9 diff ranges against the Japanese original are printed
for review; pinning that candidate without the stock comparison
would make verify's confinement check meaningless.
"""
import argparse
import hashlib
import json
import struct
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import game_config as gc  # noqa: E402
from verify_patch import narc_files, parse_arm9  # noqa: E402


def diff_ranges(a: bytes, b: bytes, base: int):
    ranges = []
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            addr = base + i
            if ranges and addr == ranges[-1][1]:
                ranges[-1][1] = addr + 1
            else:
                ranges.append([addr, addr + 1])
    return ranges


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", required=True, choices=sorted(gc.GAMES))
    ap.add_argument("--xzp", required=True)
    ap.add_argument("--xzonn", required=True)
    ap.add_argument("--stock-xzp",
                    help="stock Xzonn Patch-<game>.xzp (no name-display "
                         "integration) for upstream diff derivation")
    ap.add_argument("--out", help="candidate JSON path (default stdout)")
    args = ap.parse_args()
    cfg, group = gc.load_game(args.game)

    zf = zipfile.ZipFile(args.xzp)
    names = sorted(zf.namelist())
    # Files that change every build (version field, module bytes,
    # Windows-rendered font) are excluded from golden_files; the
    # msg archive is pinned per-bank below instead, and the font
    # hash is recorded as a reference only. Paths are exact zip
    # paths (overlay/overlay_XXXX.bin, not overlay_XXXX.bin):
    # a bare filename here silently pinned the module overlay
    # hash, which changes with every module build (B6).
    volatile = {"metadata.json", "arm9.bin", "overarm9.bin",
                f"data/{group.msg_archive}",
                f"data/{group.font_archive}",
                f"overlay/overlay_{group.overlay_id:04d}.bin"}
    golden_files = {
        name: hashlib.sha256(zf.read(name)).hexdigest()
        for name in names if name not in volatile
    }
    banks = narc_files(zf.read(f"data/{group.msg_archive}"))
    golden_banks = {
        str(bank): hashlib.sha256(banks[bank]).hexdigest()
        for bank in (group.fld_trade_bank, group.monsname_bank,
                     group.opening_bank)
    }
    arm9, _ = parse_arm9(zf.read("arm9.bin"))
    orig_arm9, _ = parse_arm9(
        (Path(args.xzonn) / "original_files" / group.group / cfg.game
         / "arm9.bin").read_bytes())
    ranges = diff_ranges(arm9, orig_arm9, gc.ARM9_BASE)
    print(f"[gen-golden] arm9 diff vs JP original: "
          + ", ".join(f"{a:#x}-{b:#x}" for a, b in ranges),
          file=sys.stderr)

    allowed_extra = []
    changed_entries = []
    table = zf.read("overarm9.bin")
    orig_table = (Path(args.xzonn) / "original_files" / group.group
                  / cfg.game / "overarm9.bin").read_bytes()
    for off in range(0, len(table), 32):
        entry = struct.unpack_from("<8I", table, off)
        orig = struct.unpack_from("<8I", orig_table, off)
        if entry != orig:
            changed_entries.append(entry[0])
    if args.stock_xzp:
        stock = zipfile.ZipFile(args.stock_xzp)
        stock_arm9, _ = parse_arm9(stock.read("arm9.bin"))
        # Upstream ranges: stock-vs-original diff, minus ranges
        # already covered by our own sites (verify derives those
        # from game_config). Emit the stock ranges verbatim for
        # review; overlapping our sites is harmless.
        allowed_extra = [
            [f"{a:#x}", f"{b:#x}"]
            for a, b in diff_ranges(stock_arm9, orig_arm9, gc.ARM9_BASE)
        ]
        stock_table = stock.read("overarm9.bin")
        stock_changed = []
        for off in range(0, len(stock_table), 32):
            entry = struct.unpack_from("<8I", stock_table, off)
            orig = struct.unpack_from("<8I", orig_table, off)
            if entry != orig:
                stock_changed.append(entry[0])
        print(f"[gen-golden] stock changed overlay entries: "
              f"{stock_changed}; integrated: {changed_entries}",
              file=sys.stderr)
    else:
        print("[gen-golden] WARNING no --stock-xzp: "
              "allowed_arm9_diff_extra left empty; do not pin "
              "without deriving upstream ranges from a stock build",
              file=sys.stderr)

    candidate = {
        "source": [
            f"Candidate generated by tools/gen_golden.py from "
            f"{Path(args.xzp).name}; review before pinning to "
            f"tools/golden/{args.game}.json.",
            "version_bank/field must be set by hand after locating "
            "the commit-version text bank in this game's msg "
            "archive (Platinum: bank 4).",
        ],
        "expected_files": names,
        "golden_files": golden_files,
        "golden_banks": golden_banks,
        "msg_bank_count": len(banks),
        "msg_per_bank_sha256": "".join(
            hashlib.sha256(bank).hexdigest() for bank in banks),
        "version_bank": None,
        "version_field": None,
        "version_bank_len": None,
        "version_bank_masked_sha256": None,
        "font_sha256_reference": hashlib.sha256(
            zf.read(f"data/{group.font_archive}")).hexdigest(),
        "changed_overlay_entries": changed_entries,
        "allowed_arm9_diff_extra": allowed_extra,
    }
    text = json.dumps(candidate, indent=1, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"[gen-golden] wrote {args.out}", file=sys.stderr)
    else:
        print(text)


if __name__ == "__main__":
    main()
