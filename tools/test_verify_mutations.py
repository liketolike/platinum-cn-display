#!/usr/bin/env python3
"""Mutation self-test for the verify/integrate/gen gates.

Builds mutated copies of a built Patch-Pt.xzp (one deliberate byte
change per gate) and asserts verify_patch.py rejects each mutant
for the expected reason. Also exercises gen_stub_addrs.py,
integrate.py's symbol gate and the name-table generators with
mutated inputs. A gate that stops catching its mutant fails CI
here instead of letting the next build #5 through.

Baseline: synthetic symbols JSON + overlay/loader ELFs are derived
from the artifact itself (dispatch table, trampolines, call sites,
prologue pools), so the harness needs no build-tree files beyond
--xzp/--xzonn/--repo. The unmutated artifact may fail only the
BLX gate (build #5); any other baseline failure is a harness/
artifact mismatch and fails the run.
"""
import argparse
import hashlib
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import game_config as gc  # noqa: E402
import verify_patch as vp  # noqa: E402

ARM9_BASE = vp.ARM9_BASE
# Per-game values, rebound in main() from --game (default Pt).
CFG, GROUP = gc.load_game("Pt")
OVERLAY_LO, LOADER_LO = GROUP.overlay_addr, GROUP.loader_addr
HOOK_ORDER = CFG.hooks
OVERLAY_NAME = f"overlay/overlay_{GROUP.overlay_id:04d}.bin"
MSG_NAME = f"data/{GROUP.msg_archive}"
BOOTSTRAP = False


def make_elf(text_addr, text_bytes, symbols):
    """Minimal ELF32: .text (alloc+exec) + .symtab. symbols:
    (name, value, type, shndx) with shndx 1=.text, 0=undef,
    0xfff1=ABS."""
    strtab = b"\0"
    name_off = {}
    for name, *_ in symbols:
        name_off[name] = len(strtab)
        strtab += name.encode() + b"\0"
    shstr = b"\0.text\0.symtab\0.strtab\0.shstrtab\0"
    symtab = struct.pack("<IIIBBH", 0, 0, 0, 0, 0, 0)
    for name, value, stype, shndx in symbols:
        symtab += struct.pack("<IIIBBH", name_off[name], value, 0,
                              (1 << 4) | stype, 0, shndx)
    ehsize, shentsize = 52, 40
    text_off = ehsize
    sym_off = text_off + len(text_bytes)
    str_off = sym_off + len(symtab)
    shstr_off = str_off + len(strtab)
    shoff = shstr_off + len(shstr)
    shoff += (-shoff) % 4
    header = bytearray(ehsize)
    header[:4] = b"\x7fELF"
    header[4], header[5], header[6] = 1, 1, 1
    struct.pack_into("<HHIIIIIHHHHHH", header, 16,
                     2, 40, 1, text_addr, 0, shoff, 0,
                     ehsize, 0, 0, shentsize, 5, 4)

    def sh(name, shtype, flags, addr, off, size, link, entsize):
        return struct.pack("<IIIIIIIIII", shstr.index(name.encode()),
                           shtype, flags, addr, off, size, link, 0, 4,
                           entsize)
    sections = b"".join([
        bytes(40),
        sh(".text", 1, 0x6, text_addr, text_off, len(text_bytes), 0, 0),
        sh(".symtab", 2, 0, 0, sym_off, len(symtab), 3, 16),
        sh(".strtab", 3, 0, 0, str_off, len(strtab), 0, 0),
        sh(".shstrtab", 3, 0, 0, shstr_off, len(shstr), 0, 0),
    ])
    blob = bytes(header) + text_bytes + symtab + strtab + shstr
    blob += b"\0" * (shoff - len(blob)) + sections
    return blob


def encode_bl(site, target, blx=False):
    pc = site + 4
    if blx:
        pc &= ~3
    imm = target - pc
    assert imm % 2 == 0 and -(1 << 22) <= imm < (1 << 22), (site, target)
    imm &= (1 << 23) - 1
    return struct.pack("<HH", 0xF000 | (imm >> 12),
                       (0xE800 if blx else 0xF800) | ((imm >> 1) & 0x7FF))


class Harness:
    def __init__(self, xzp, xzonn, repo):
        self.xzonn, self.repo = xzonn, repo
        self.zf = zipfile.ZipFile(xzp)
        self.files = {n: self.zf.read(n) for n in self.zf.namelist()}
        self.tmp = Path(tempfile.mkdtemp(prefix="nd-mutations-"))
        self.results = []
        self.derive_baseline()

    def derive_baseline(self):
        # Synthetic uncompressed arm9: decompressed body + tail, so
        # main-section offsets are file offsets for every game
        # (HGSS ships compressed). Loader payload offset is tracked
        # separately for autoload-loader games.
        raw = self.files["arm9.bin"]
        body = vp.blz_decompress(raw[:-12]) or raw[:-12]
        self.files["arm9.bin"] = body + raw[-12:]
        arm9_main, sections = vp.parse_arm9(self.files["arm9.bin"])
        settings = body.find(bytes.fromhex("2106c0dedec00621"),
                             0, 0x8000) - 0x1C
        data_begin = struct.unpack_from("<I", body, settings + 8)[0]
        payload = data_begin - ARM9_BASE
        self.loader_file_off = LOADER_LO - ARM9_BASE
        for ram, data, _bss in sections[1:]:
            if ram == LOADER_LO:
                self.loader_file_off = payload
            payload += len(data)
        arm9, overlay = arm9_main, self.files[OVERLAY_NAME]
        magic_off = overlay.find(struct.pack("<I", vp.MAGIC))
        self.magic = OVERLAY_LO + magic_off
        dispatch = struct.unpack_from(
            f"<{len(HOOK_ORDER)}I", overlay, magic_off + 4)
        hooks = dict(zip(HOOK_ORDER, dispatch))
        journal = hooks.get("NameDisplay_JournalGetOnlineEventTrade", 0)
        if "journal" in CFG.features and (
                not journal & 1
                or not OVERLAY_LO <= (journal & ~1)
                < OVERLAY_LO + len(overlay)):
            # Artifact predates the 7-entry dispatch: recover the
            # journal hook from its (old) direct BL site.
            hooks["NameDisplay_JournalGetOnlineEventTrade"] = \
                vp.bl_target(arm9, CFG.journal_bl_site[0]
                             - ARM9_BASE)[0] | 1
        prologues, wrappers = {}, {}
        for addr, symbol, wrapper in vp.RECORD_TRAMPOLINES:
            target = struct.unpack_from(
                "<I", arm9, addr - ARM9_BASE + 8)[0]
            prologues[symbol] = target
            wrappers[wrapper] = struct.unpack_from(
                "<I", overlay, target - OVERLAY_LO - 1 + 20)[0]
        for site, _orig, wrapper in vp.CALL_SITES:
            wrappers[wrapper] = vp.bl_target(
                arm9, site - ARM9_BASE)[0] | 1
        if "journal" in CFG.features:
            wrappers["NameDisplay_JournalGetOnlineEventTrade"] = \
                hooks["NameDisplay_JournalGetOnlineEventTrade"]
        if CFG.tv_table_ptr:
            wrappers["NameDisplay_TVLoadMessage"] = struct.unpack_from(
                "<I", arm9, CFG.tv_table_ptr - ARM9_BASE)[0]
        self.symbols = {"hooks": hooks, "prologues": prologues,
                        "wrappers": wrappers, "magic": self.magic,
                        "hook_order": HOOK_ORDER}
        self.overlay_symbols = (
            [(n, a, 2, 1) for n, a in
             {**hooks, **prologues, **wrappers}.items()]
            + [("NameDisplay_Magic", self.magic, 0, 1)]
            + [(n, a, 2, 0xFFF1) for n, a in vp.MODULE_IMPORT_DEFS.items()])
        self.write_elfs()
        zero = self.files["arm9.bin"][
            self.loader_file_off:self.loader_file_off
            + GROUP.loader_cap].ljust(GROUP.loader_cap, b"\0")
        self.zero = zero
        # Locate fallback offset table: odd offsets to distinct
        # in-range targets followed by a zero state byte, validated
        # by the get/set replay templates at the first two targets
        # (a bare offset-pattern search finds false tables in code).
        self.table_addr = None
        for count in (CFG.selector_count, CFG.selector_count - 1):
            for off in range(GROUP.loader_cap - count - 1):
                offs = zero[off:off + count]
                targets = [LOADER_LO + off + b for b in offs]
                if not (all(b & 1 for b in offs)
                        and len(set(targets)) == count
                        and all(LOADER_LO <= (x & ~1)
                                < LOADER_LO + GROUP.loader_cap
                                for x in targets)
                        and zero[off + count:off + count + 1] == b"\0"):
                    continue
                def body(target):
                    o = (target & ~1) - LOADER_LO
                    return zero[o:o + 8]
                if body(targets[0])[:8] == bytes.fromhex(
                        CFG.stub_trampolines[0][2]) \
                        and body(targets[1])[:8] == bytes.fromhex(
                            CFG.stub_trampolines[1][2]):
                    self.table_addr = LOADER_LO + off
                    self.fallback_targets = targets
                    self.fallback_count = count
                    break
            if self.table_addr:
                break
        assert self.table_addr, "fallback table not found"
        table = self.files["overarm9.bin"]
        if GROUP.inject_overlay_id >= 0:
            e60 = [struct.unpack_from("<8I", table, o)
                   for o in range(0, len(table), 32)
                   if struct.unpack_from("<I", table, o)[0]
                   == GROUP.inject_overlay_id][0]
            self.load_once = struct.unpack_from(
                "<I", arm9, e60[4] - ARM9_BASE)[0]
        else:
            # LazyMain is the loader entry; LoadOnce follows it.
            # Exact address only needs to be in loader range for
            # the synthetic ELF gate.
            self.load_once = LOADER_LO + 0x21
        self.write_loader_elf()
        self.commit = json.loads(
            self.files["metadata.json"])["nameDisplayCommit"]

    def write_elfs(self, overlay_symbols=None):
        overlay = bytearray(self.files[OVERLAY_NAME])
        # Synthetic ELF carries the current dispatch table even if
        # the artifact predates it, so ELF gates test cleanly.
        struct.pack_into(
            f"<{len(HOOK_ORDER) + 1}I", overlay,
            self.magic - OVERLAY_LO, vp.MAGIC,
            *[self.symbols["hooks"][n] for n in HOOK_ORDER])
        overlay = bytes(overlay)
        blob = make_elf(OVERLAY_LO, overlay,
                        overlay_symbols or self.overlay_symbols)
        (self.tmp / "overlay.elf").write_bytes(blob)
        self.symbols["elf_sha256"] = hashlib.sha256(blob).hexdigest()
        (self.tmp / "symbols.json").write_text(json.dumps(self.symbols))

    def write_loader_elf(self, extra=(), type_override=None):
        arm9, _sections = vp.parse_arm9(self.files["arm9.bin"])
        symbols = []
        for addr, symbol in vp.STUB_TRAMPOLINES:
            target = struct.unpack_from("<I", arm9, addr - ARM9_BASE + 4)[0]
            stype = (type_override or {}).get(symbol, 2)
            symbols.append((symbol, target, stype, 1))
        if vp.JOURNAL_BL_SITE:
            journal_target = vp.bl_target(
                arm9, vp.JOURNAL_BL_SITE[0] - ARM9_BASE)[0]
            symbols.append((vp.JOURNAL_BL_SITE[2],
                            journal_target | 1, 2, 1))
        symbols += [
            ("NameDisplay_StubFallbackOffsets", self.table_addr, 0, 1),
            ("NameDisplay_StubState",
             self.table_addr + CFG.selector_count, 0, 1),
            ("Pinyin_LoadOnce", self.load_once, 2, 1),
        ] + list(extra)
        zero = self.zero
        (self.tmp / "loader.elf").write_bytes(
            make_elf(LOADER_LO, zero, symbols))

    def run_verify(self, files=None, repo=None, symbols=None,
                   extra_args=(), duplicate=None):
        xzp = self.tmp / "mutant.xzp"
        with zipfile.ZipFile(xzp, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in (files or self.files).items():
                z.writestr(name, data)
            if duplicate:
                z.writestr(duplicate, (files or self.files)[duplicate])
        cmd = [sys.executable, str(self.repo / "tools/verify_patch.py"),
               "--strict", "--game", CFG.game,
               "--golden-mode", "bootstrap" if BOOTSTRAP else "require",
               "--xzp", str(xzp), "--xzonn", str(self.xzonn),
               "--symbols", str(symbols or self.tmp / "symbols.json"),
               "--loader-elf", str(self.tmp / "loader.elf"),
               "--overlay-elf", str(self.tmp / "overlay.elf"),
               "--repo", str(repo or self.repo),
               "--expect-commit", self.commit, *extra_args]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        fails = {}
        for line in proc.stdout.splitlines():
            if line.startswith("[verify] FAIL "):
                rest = line[len("[verify] FAIL "):]
                fails[rest] = line
        return proc.returncode, fails, proc.stdout + proc.stderr

    def expect(self, label, expected_substr, **kwargs):
        _rc, fails, out = self.run_verify(**kwargs)
        hit = [line for line in fails.values()
               if expected_substr in line
               and self.baseline_fails.get(
                   line[len("[verify] FAIL "):]) != line]
        ok = bool(hit)
        self.results.append((label, ok))
        print(f"[mutation] {'CAUGHT' if ok else 'MISSED'} {label}"
              + ("" if ok else f"\n  expected FAIL containing "
                 f"{expected_substr!r}; fails={list(fails)}"))
        return ok

    def mutant(self, label, expected, mutate):
        files = {n: bytearray(d) for n, d in self.files.items()}
        mutate(files)
        return self.expect(label, expected,
                           files={n: bytes(d) for n, d in files.items()})


def flip(files, name, offset, xor=0xFF):
    files[name][offset] ^= xor


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--game", default="Pt", choices=sorted(gc.GAMES))
    ap.add_argument("--xzp", required=True)
    ap.add_argument("--xzonn", required=True)
    ap.add_argument("--repo", required=True)
    args = ap.parse_args()
    global CFG, GROUP, OVERLAY_LO, LOADER_LO, HOOK_ORDER
    global OVERLAY_NAME, MSG_NAME, BOOTSTRAP
    CFG, GROUP = gc.load_game(args.game)
    OVERLAY_LO, LOADER_LO = GROUP.overlay_addr, GROUP.loader_addr
    HOOK_ORDER = CFG.hooks
    OVERLAY_NAME = f"overlay/overlay_{GROUP.overlay_id:04d}.bin"
    MSG_NAME = f"data/{GROUP.msg_archive}"
    BOOTSTRAP = gc.load_golden(Path(args.repo), args.game) is None
    vp.CFG, vp.GROUP = CFG, GROUP
    vp.GOLDEN = gc.load_golden(Path(args.repo), args.game)
    vp.__dict__.update(vp._derive(CFG, GROUP, vp.GOLDEN))
    h = Harness(Path(args.xzp), Path(args.xzonn), Path(args.repo))
    loader_off = lambda a: h.loader_file_off + (a - LOADER_LO)  # noqa: E731
    arm9_off = lambda a: a - ARM9_BASE  # noqa: E731
    ov_off = lambda a: a - OVERLAY_LO  # noqa: E731

    rc, h.baseline_fails, out = h.run_verify()
    baseline_names = {line.split(" FAIL ", 1)[1].rsplit(" ", 1)[0]
                      for line in h.baseline_fails.values()}
    # Build #5 predates the current design (BLX imports, 6-entry
    # dispatch, journal call site straight into the overlay, no
    # journal stub selector/pool): those baseline failures are the
    # gates working. In CI verify runs first on the new artifact,
    # so tolerating them here cannot mask a false-firing gate.
    allowed_baseline = {
        "no BLX into Thumb/arm9 code",
        "hook dispatch table after magic",
        "journal BL site",
        "stub pool word journal",
        "stub selector entry NameDisplay_StubGet",
        "stub state byte at fallback table",
        "stub fallback offsets decode",
        "stub fallback block",
        "stub selectors reach one common path",
    }
    unexpected = [n for n in h.baseline_fails
                  if not any(n.startswith(a) for a in allowed_baseline)]
    print(f"[mutation] baseline rc={rc} fails={list(h.baseline_fails)}")
    if unexpected:
        print(f"[mutation] BASELINE MISMATCH: {unexpected}\n{out}")
        sys.exit(1)

    # --- artifact identity ---
    h.expect("duplicate zip entry", "file list exact",
             duplicate="arm9.bin")
    if BOOTSTRAP:
        print("[mutation] NOTE bootstrap: golden-manifest mutants "
              "skipped until golden data is pinned")
    else:
        golden_name = sorted(vp.GOLDEN_FILES)[0]
        h.mutant("golden manifest byte flip", "golden file manifest",
                 lambda f: flip(f, golden_name, 100))
        h.mutant("other text bank byte flip", "msg per-bank",
                 lambda f: flip(f, MSG_NAME, 5000))
        msg = h.files[MSG_NAME]
        bank_off = msg.find(
            vp.narc_files(msg)[vp.GOLDEN["version_bank"]])
        assert bank_off >= 0
        h.mutant("version bank outside version field flip",
                 "msg per-bank",
                 lambda f: flip(f, MSG_NAME, bank_off + 100))
        ver_files = {n: bytearray(d) for n, d in h.files.items()}
        flip(ver_files, MSG_NAME,
             bank_off + vp.GOLDEN["version_field"][0])
        _rc, ver_fails, _out = h.run_verify(
            files={n: bytes(d) for n, d in ver_files.items()})
        ver_ok = not any("msg per-bank" in n for n in ver_fails)
        h.results.append(("version field flip allowed", ver_ok))
        print(f"[mutation] {'CAUGHT' if ver_ok else 'MISSED'} "
              "version field flip allowed")
    def bad_commit(f):
        meta = json.loads(bytes(f["metadata.json"]))
        meta["nameDisplayCommit"] = "0" * 40
        f["metadata.json"] = bytearray(json.dumps(meta).encode())
    h.mutant("metadata commit mismatch", "metadata commit", bad_commit)

    # --- parity / call targets (the build #5 class) ---
    def callsite_blx(f):
        site = vp.CALL_SITES[0][0]
        hw2_off = arm9_off(site) + 2
        hw2 = struct.unpack_from("<H", f["arm9.bin"], hw2_off)[0]
        struct.pack_into("<H", f["arm9.bin"], hw2_off,
                         (hw2 & 0x07FF) | 0xE800)
    h.mutant("call site BL->BLX encoding", "(BL encoding)", callsite_blx)

    overlay = h.files[OVERLAY_NAME]
    bl_sites = []
    for off in range(0, len(overlay) - 3, 2):
        decoded = vp.bl_target(overlay, off, base=OVERLAY_LO)
        if decoded and not decoded[1] and decoded[0] in vp.THUMB_IMPORTS:
            bl_sites.append((OVERLAY_LO + off, decoded[0]))
    if bl_sites:  # build #6+: module imports called via BL
        site, target = bl_sites[0]
        h.mutant("module BL->BLX to import", "no BLX into Thumb",
                 lambda f: f[OVERLAY_NAME].__setitem__(
                     slice(ov_off(site), ov_off(site) + 4),
                     encode_bl(site, target, blx=True)))
        h.mutant("BL to unknown arm9 target", "BL targets whitelisted",
                 lambda f: f[OVERLAY_NAME].__setitem__(
                     slice(ov_off(site), ov_off(site) + 4),
                     encode_bl(site, target + 2)))
        h.mutant("BL into ARM import", "no BL into ARM-state",
                 lambda f: f[OVERLAY_NAME].__setitem__(
                     slice(ov_off(site), ov_off(site) + 4),
                     encode_bl(site, CFG.fs_load_overlay)))
        h.mutant("BL into overlay BSS gap", "no BL/BLX into overlay BSS",
                 lambda f: f[OVERLAY_NAME].__setitem__(
                     slice(ov_off(site), ov_off(site) + 4),
                     encode_bl(site, OVERLAY_LO + len(overlay) + 0x100)))
    else:  # build #5: imports are BLX; retarget one to a non-import
        print("[mutation] NOTE no BL-to-import sites (build #5 shape); "
              "BL-whitelist mutants use a synthetic BL site")
        site = OVERLAY_LO + 0x1000
        for label, expected, target, blx in (
                ("BLX to non-import arm9", "no BLX into Thumb",
                 0x02023920, True),
                ("BL to unknown arm9 target", "BL targets whitelisted",
                 0x02023920, False),
                ("BL into ARM import", "no BL into ARM-state",
                 0x020C82F8, False),
                ("BL into overlay BSS gap", "no BL/BLX into overlay BSS",
                 OVERLAY_LO + len(overlay) + 0x100, False)):
            h.mutant(label, expected,
                     lambda f, t=target, x=blx:
                     f[OVERLAY_NAME].__setitem__(
                         slice(ov_off(site), ov_off(site) + 4),
                         encode_bl(site, t, blx=x)))

    # --- prologues / replay wrappers / dispatch ---
    hall = h.symbols["prologues"]["NameDisplay_HallGetPrologue"] & ~1
    if "NameDisplay_JournalTradePrologue" in h.symbols["prologues"]:
        trade = h.symbols["prologues"][
            "NameDisplay_JournalTradePrologue"] & ~1
        def pool_swap(f):
            a = bytes(f[OVERLAY_NAME][ov_off(hall) + 20:
                                      ov_off(hall) + 24])
            b = bytes(f[OVERLAY_NAME][ov_off(trade) + 20:
                                      ov_off(trade) + 24])
            f[OVERLAY_NAME][ov_off(hall) + 20:ov_off(hall) + 24] = b
            f[OVERLAY_NAME][ov_off(trade) + 20:ov_off(trade) + 24] = a
        h.mutant("prologue wrapper pools swapped", "wrapper pool",
                 pool_swap)
    h.mutant("prologue sequence byte flip", "sequence + wrapper pool",
             lambda f: flip(f, OVERLAY_NAME, ov_off(hall) + 12))
    def pool_drop_thumb(f):
        ov = f[OVERLAY_NAME]
        idx = bytes(ov).find(struct.pack("<I", CFG.orig_entry8[0] | 1))
        ov[idx] &= 0xFE
    h.mutant("replay pool drops Thumb bit", "get replay wrapper",
             pool_drop_thumb)
    def record_pool_drop(f):
        ov = f[OVERLAY_NAME]
        idx = bytes(ov).find(struct.pack("<I", CFG.record_trampolines[0][0] + 13))
        ov[idx] &= 0xFE
    h.mutant("record replay pool drops Thumb bit", "record replay",
             record_pool_drop)
    def dispatch_swap(f):
        ov = f[OVERLAY_NAME]
        off = ov_off(h.magic) + 4
        a, b = bytes(ov[off:off + 4]), bytes(ov[off + 4:off + 8])
        ov[off:off + 4], ov[off + 4:off + 8] = b, a
    h.mutant("dispatch table order swapped", "dispatch table", dispatch_swap)
    if CFG.tv_table_ptr:
        h.mutant("TV pointer even", "TV table pointer",
                 lambda f: f["arm9.bin"].__setitem__(
                     arm9_off(CFG.tv_table_ptr),
                     f["arm9.bin"][arm9_off(CFG.tv_table_ptr)] & 0xFE))

    # --- stub selectors / fallback / pools ---
    sel1 = struct.unpack_from(
        "<I", h.files["arm9.bin"], arm9_off(vp.STUB_TRAMPOLINES[1][0]) + 4)[0]
    h.mutant("stub selector immediate wrong", "loads selector 1",
             lambda f: f["arm9.bin"].__setitem__(
                 loader_off(sel1 & ~1), 2))
    def selector_branch(f):
        hw2 = struct.unpack_from("<H", f["arm9.bin"],
                                 loader_off(sel1 & ~1) + 2)[0]
        struct.pack_into("<H", f["arm9.bin"], loader_off(sel1 & ~1) + 2,
                         hw2 + 1)
    h.mutant("stub selector branch retargeted", "one common path",
             selector_branch)
    # Fallthrough shape (B3): with a journal entry present, Get
    # (selector 0) must branch to common; replacing its branch
    # with the common-path push (fallthrough shape) must fail.
    # Without journal (HGSS) Get is the fallthrough entry and
    # the template entry must branch instead.
    if "journal" in CFG.features:
        sel0 = struct.unpack_from(
            "<I", h.files["arm9.bin"],
            arm9_off(vp.STUB_TRAMPOLINES[0][0]) + 4)[0]
        def get_fallthrough(f):
            struct.pack_into("<H", f["arm9.bin"],
                             loader_off(sel0 & ~1) + 2, 0xB51F)
        h.mutant("stub Get fallthrough shape with journal present",
                 "loads selector 0", get_fallthrough)
    get_block = h.fallback_targets[0] & ~1
    h.mutant("fallback get block push list flip", "fallback block get",
             lambda f: flip(f, "arm9.bin", loader_off(get_block), 0x01))
    h.mutant("fallback state starts nonzero", "state starts 0",
             lambda f: f["arm9.bin"].__setitem__(
                 loader_off(h.table_addr) + CFG.selector_count, 1))
    def fallback_swap(f):
        off = loader_off(h.table_addr)
        f["arm9.bin"][off], f["arm9.bin"][off + 1] = \
            f["arm9.bin"][off + 1], f["arm9.bin"][off]
    h.mutant("fallback offset order swapped", "fallback block",
             fallback_swap)
    def pool_duplicate(f):
        zero_off = h.loader_file_off
        idx = bytes(f["arm9.bin"][
            zero_off:zero_off + GROUP.loader_cap]).find(
            struct.pack("<I", CFG.rival_offset))
        struct.pack_into("<I", f["arm9.bin"], zero_off + idx, vp.MAGIC)
    h.mutant("stub pool word replaced/duplicated", "pool word",
             pool_duplicate)

    # --- arm9 confinement / overlay table ---
    if BOOTSTRAP:
        print("[mutation] NOTE bootstrap: arm9-confinement and "
              "untouched-entry mutants skipped until golden data "
              "is pinned")
    else:
        h.mutant("arm9 stray byte flip", "diff confined",
                 lambda f: flip(f, "arm9.bin", arm9_off(0x02010000)))
        h.mutant("trampoline overwrite runs long", "diff confined",
                 lambda f: flip(
                     f, "arm9.bin",
                     arm9_off(CFG.stub_trampolines[0][0] + 8)))
    if not BOOTSTRAP:
        def untouched_entry(f):
            struct.pack_into("<I", f["overarm9.bin"], 32 * 3 + 4,
                             0x02000000)
        h.mutant("untouched overlay entry changed",
                 "untouched overlay", untouched_entry)
    def overlay0_size(f):
        off = 32 * GROUP.overlay_id + 8
        size = struct.unpack_from("<I", f["overarm9.bin"], off)[0]
        struct.pack_into("<I", f["overarm9.bin"], off, size + 4)
    h.mutant("module overlay size inexact", "exact size",
             overlay0_size)
    def sinit_corrupt(f):
        e0 = struct.unpack_from(
            "<8I", f["overarm9.bin"], 32 * GROUP.overlay_id)
        struct.pack_into("<I", f[OVERLAY_NAME],
                         ov_off(e0[4]), 0x02000000)
    h.mutant("module overlay sinit pointer corrupt",
             "sinit pointers",
             sinit_corrupt)

    # Field 7 compression semantics (B5): module overlay must be
    # 0 (uncompressed), upstream overlays must match their retail
    # mode (Pt/DP e7 == size, HGSS 0x01000000 | compressed len).
    def module_e7(f):
        struct.pack_into("<I", f["overarm9.bin"],
                         32 * GROUP.overlay_id + 28, 0x01000014)
    h.mutant("module overlay field7 compressed flag", "exact size",
             module_e7)
    def upstream_e7(f):
        i = sorted(GROUP.upstream_overlay_indices.values())[0]
        struct.pack_into("<I", f["overarm9.bin"], 32 * i + 28, 0)
    h.mutant("upstream overlay field7 zeroed",
             "ram/sinit/file unchanged", upstream_e7)

    def arena_low_off(f):
        # arm9 word holding arena-low (see verify gate): corrupt it
        # inside the allowed zero-area-adjacent range search is not
        # possible generically, so flip overlay 0 bss size instead:
        # arena-low expectation moves, the arm9 word no longer matches.
        off = 32 * GROUP.overlay_id + 12
        bss = struct.unpack_from("<I", f["overarm9.bin"], off)[0]
        struct.pack_into("<I", f["overarm9.bin"], off, bss + 0x10)
    h.mutant("arena-low/bss mismatch", "arena-low", arena_low_off)

    # --- name tables in overlay ---
    jp_rows = vp.parse_name_header(h.repo / "src/jp_species_names.h", 6)
    jp_blob = b"".join(struct.pack("<6H", *r) for r in jp_rows)
    jp_idx = overlay.find(jp_blob)
    h.mutant("jp name table byte flip", "jp species table bytes",
             lambda f: flip(f, OVERLAY_NAME, jp_idx + 10))
    preset_blob_off = None
    for off in range(len(overlay) - 32):
        if overlay[off:off + 4] == struct.pack(
                "<2H", *vp.parse_name_header(
                    h.repo / "src" / GROUP.preset_header, 8)[0][:2]):
            preset_blob_off = off
            break
    h.mutant("preset name table byte flip", "preset table bytes",
             lambda f: flip(f, OVERLAY_NAME,
                            preset_blob_off + 6))

    # --- symbols JSON / ELF binding ---
    stale = json.loads(json.dumps(h.symbols))
    stale["wrappers"]["NameDisplay_HallOfFameAddEntry"] += 2
    stale_path = h.tmp / "stale-symbols.json"
    stale_path.write_text(json.dumps(stale))
    h.expect("stale symbols JSON", "call site", symbols=stale_path)

    bad_type = [(n, a, 0 if n == "NameDisplay_GetValue" else t, s)
                for n, a, t, s in h.overlay_symbols]
    h.write_elfs(bad_type)
    h.expect("overlay ELF hook not STT_FUNC", "overlay ELF symbol",
             )
    # _start (ENTRY placeholder, build #7) is allowed undefined,
    # but it must not widen the gate: _start + a real missing
    # import is still rejected, in both ELFs.
    h.write_elfs(h.overlay_symbols + [("_start", 0, 0, 0),
                                      ("memcpy", 0, 0, 0)])
    h.expect("overlay ELF undefined memcpy beside _start",
             "undefined symbols are ld")
    even_import = [(n, a & ~1 if n == "String_CopyChars" else a, t, s)
                   for n, a, t, s in h.overlay_symbols]
    h.write_elfs(even_import)
    h.expect("overlay ELF import even (build #5)", "exact addr|1")
    # NOTYPE import at addr|1 is the build #9 shape (plain extern):
    # parity correct, type wrong, ld still encodes BLX.
    notype_import = [(n, a, 0 if n == "String_CopyChars" else t, sh)
                     for n, a, t, sh in h.overlay_symbols]
    h.write_elfs(notype_import)
    h.expect("overlay ELF import NOTYPE (build #9)", "STT_FUNC exact")
    missing_import = [x for x in h.overlay_symbols
                      if x[0] != "String_CopyChars"]
    h.write_elfs(missing_import)
    h.expect("overlay ELF import missing", "STT_FUNC exact")
    h.write_elfs()
    h.write_loader_elf(type_override={"NameDisplay_StubGet": 0})
    h.expect("loader ELF stub not STT_FUNC", "loader ELF symbol")
    h.write_loader_elf(extra=[("_start", 0, 0, 0),
                              ("FS_LoadOverlay", 0, 0, 0)])
    h.expect("loader ELF undefined symbol beside _start",
             "loader ELF no undefined")
    # _start alone in both ELFs (the real build #7 link output)
    # must not trip either undefined gate.
    h.write_elfs(h.overlay_symbols + [("_start", 0, 0, 0)])
    h.write_loader_elf(extra=[("_start", 0, 0, 0)])
    _rc, start_fails, _out = h.run_verify()
    start_ok = not any("undefined" in line
                       for line in start_fails.values())
    h.results.append(("overlay+loader ELF undefined _start only",
                      start_ok))
    print(f"[mutation] {'CAUGHT' if start_ok else 'MISSED'} "
          f"overlay+loader ELF undefined _start only")
    h.write_elfs()
    h.write_loader_elf()

    # --- strict mode cannot degrade ---
    proc = subprocess.run(
        [sys.executable, str(h.repo / "tools/verify_patch.py"),
         "--strict", "--game", CFG.game,
         "--xzp", str(h.tmp / "mutant.xzp"),
         "--xzonn", str(h.xzonn)],
        capture_output=True, text=True)
    ok = proc.returncode != 0 and "strict mode inputs complete" in proc.stdout
    h.results.append(("strict mode missing inputs", ok))
    print(f"[mutation] {'CAUGHT' if ok else 'MISSED'} strict mode missing inputs")

    # --- integrate.py import parity (temp repo copy) ---
    fake_repo = h.tmp / "repo"
    (fake_repo / "src").mkdir(parents=True)
    (fake_repo / "tools").mkdir()
    for name in ("jp_species_names.h", "preset_names.h",
                 "preset_names_DP.h", "preset_names_HGSS.h",
                 "imports.c"):
        shutil.copyfile(h.repo / "src" / name, fake_repo / "src" / name)
    integrate_text = (h.repo / "tools/integrate.py").read_text()
    (fake_repo / "tools/integrate.py").write_text(
        integrate_text.replace("symbols_extra_text", "symbols_REMOVED"))
    h.expect("integrate.py symbols gate removed (build #5 class)",
             "repository gates", repo=fake_repo)
    (fake_repo / "tools/integrate.py").write_text(integrate_text)
    imports_c = (h.repo / "src/imports.c").read_text()
    (fake_repo / "src/imports.c").write_text(
        imports_c.replace("IMPORT void String_CopyChars",
                          "void String_CopyChars"))
    h.expect("imports.c missing naked import (build #9)",
             "imports.c naked-defines", repo=fake_repo)
    # Exactly, not at-least: an extra naked import must fail too.
    (fake_repo / "src/imports.c").write_text(
        imports_c + "\nIMPORT void Extra_Import(void) {}\n")
    h.expect("imports.c extra naked import (exactly gate)",
             "imports.c naked-defines", repo=fake_repo)
    (fake_repo / "src/imports.c").write_text(imports_c)
    # B1: variant define anchored before CFLAGS := (the original
    # ASM_SRCS insertion) must fail the repository gate.
    (fake_repo / "tools/integrate.py").write_text(
        integrate_text.replace('"CFLAGS  := -g', '"ASM_SRCS:= -g', 1))
    h.expect("integrate.py CFLAGS define before CFLAGS := (B1)",
             "CFLAGS variant define", repo=fake_repo)
    (fake_repo / "tools/integrate.py").write_text(integrate_text)

    run_tool_mutations(h)

    missed = [label for label, ok in h.results if not ok]
    print(f"[mutation] {len(h.results) - len(missed)}/{len(h.results)} "
          f"mutants caught")
    if missed:
        print(f"[mutation] MISSED: {missed}")
        sys.exit(1)


def run_tool_mutations(h):
    """gen_stub_addrs / integrate symbol gate / name generators."""
    def record(label, ok, detail=""):
        h.results.append((label, ok))
        print(f"[mutation] {'CAUGHT' if ok else 'MISSED'} {label} {detail}")

    def gen_stub(symbols, label):
        elf_path = h.tmp / "gen-overlay.elf"
        text = bytearray(h.files[OVERLAY_NAME])
        struct.pack_into(
            f"<{len(HOOK_ORDER) + 1}I", text, h.magic - OVERLAY_LO,
            vp.MAGIC, *[h.symbols["hooks"][n] for n in HOOK_ORDER])
        elf_path.write_bytes(make_elf(OVERLAY_LO, bytes(text), symbols))
        proc = subprocess.run(
            [sys.executable, str(h.repo / "tools/gen_stub_addrs.py"),
             "--game", CFG.pinyin_game,
             "--overlay-elf", str(elf_path),
             "--out", str(h.tmp / "nd_addrs.h"),
             "--symbols-out", str(h.tmp / "gen-symbols.json"),
             "--symbols-ld",
             str(h.xzonn / "asm/pinyin_keyboard/common"
                 / CFG.symbols_ld)],
            capture_output=True, text=True)
        return proc

    proc = gen_stub(h.overlay_symbols, "baseline")
    record("gen_stub_addrs baseline accepts", proc.returncode == 0,
           proc.stdout[-200:] + proc.stderr[-200:])
    bad = [(n, a, 0 if n == "NameDisplay_SetValue" else t, s)
           for n, a, t, s in h.overlay_symbols]
    record("gen_stub_addrs rejects non-FUNC hook",
           gen_stub(bad, "type").returncode != 0)
    even = [(n, a & ~1 if n == "String_ToChars" else a, t, s)
            for n, a, t, s in h.overlay_symbols]
    record("gen_stub_addrs rejects even import (build #5)",
           gen_stub(even, "even").returncode != 0)
    record("gen_stub_addrs rejects undefined non-import",
           gen_stub(h.overlay_symbols + [("memset", 0, 0, 0)],
                    "undef").returncode != 0)
    record("gen_stub_addrs accepts undefined _start only (build #7)",
           gen_stub(h.overlay_symbols + [("_start", 0, 0, 0)],
                    "start").returncode == 0)
    record("gen_stub_addrs rejects _start + undefined non-import",
           gen_stub(h.overlay_symbols + [("_start", 0, 0, 0),
                                         ("memset", 0, 0, 0)],
                    "start+undef").returncode != 0)
    dup = h.overlay_symbols + [("NameDisplay_GetValue",
                                h.symbols["hooks"]["NameDisplay_GetValue"],
                                2, 1)]
    record("gen_stub_addrs rejects duplicate global",
           gen_stub(dup, "dup").returncode != 0)

    # integrate.check_symbols_extra with an odd import.
    sys.path.insert(0, str(h.repo / "tools"))
    import integrate  # noqa: E402
    original_fn = integrate.gc.symbols_extra_text
    try:
        def even_symbols(cfg):
            return original_fn(cfg).replace(
                f"String_CopyChars = "
                f"0x{cfg.module_imports['String_CopyChars']:08X}|1;",
                f"String_CopyChars = "
                f"0x{cfg.module_imports['String_CopyChars']:08X};")
        integrate.gc.symbols_extra_text = even_symbols
        try:
            integrate.check_symbols_extra(h.xzonn, GROUP)
            record("integrate rejects even import (build #5)", False)
        except SystemExit:
            record("integrate rejects even import (build #5)", True)
    finally:
        integrate.gc.symbols_extra_text = original_fn

    # Name generators: CharTable one-char-two-codes, duplicate
    # species index, conflicting preset translation.
    chartable = (h.xzonn / "files/CharTable.txt").read_text(encoding="utf-8")
    bad_table = h.tmp / "CharTable.txt"
    first = next(line for line in chartable.splitlines() if "\t" in line)
    code, char = first.split("\t", 1)
    bad_table.write_text(chartable + f"\nFFFF\t{char}\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(h.repo / "tools/gen_jp_names.py"),
         str(h.xzonn / "texts/DP/zh_Hans/monsname.json"),
         str(bad_table), str(h.tmp / "out.h")],
        capture_output=True, text=True)
    record("gen_jp_names rejects CharTable ambiguity",
           proc.returncode != 0)
    monsname = json.loads((h.xzonn / "texts/DP/zh_Hans/monsname.json")
                          .read_text(encoding="utf-8"))
    monsname[1]["index"] = monsname[0]["index"]
    bad_json = h.tmp / "monsname.json"
    bad_json.write_text(json.dumps(monsname, ensure_ascii=False))
    proc = subprocess.run(
        [sys.executable, str(h.repo / "tools/gen_jp_names.py"),
         str(bad_json), str(h.xzonn / "files/CharTable.txt"),
         str(h.tmp / "out.h")], capture_output=True, text=True)
    record("gen_jp_names rejects duplicate index", proc.returncode != 0)
    opening = json.loads((h.xzonn / "texts" / GROUP.group
                          / "zh_Hans/opening_name.json")
                         .read_text(encoding="utf-8"))
    opening.append({"original": opening[0]["original"],
                    "translation": opening[1]["translation"]})
    bad_opening = h.tmp / "opening.json"
    bad_opening.write_text(json.dumps(opening, ensure_ascii=False))
    proc = subprocess.run(
        [sys.executable, str(h.repo / "tools/gen_preset_names.py"),
         "--expected-count", str(GROUP.preset_pairs),
         "--bank", str(GROUP.opening_bank),
         str(bad_opening), str(h.xzonn / "files/CharTable.txt"),
         str(h.tmp / "out.h")], capture_output=True, text=True)
    record("gen_preset_names rejects conflicting translation",
           proc.returncode != 0)


if __name__ == "__main__":
    main()
