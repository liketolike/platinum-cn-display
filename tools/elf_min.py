#!/usr/bin/env python3
"""Minimal ELF32 little-endian parser for the build gates.

Only what tools/gen_stub_addrs.py and tools/verify_patch.py need:
section headers (name, type, flags, addr, offset, size) and the
.symtab symbol table (name, value, size, bind, type, shndx).
Written locally so the gates do not depend on pyelftools being
present in the build environment - a missing optional dependency
must never silently degrade a check to a range check.

Symbol "type" is the STT_* low nibble of st_info, "bind" the high
nibble. shndx 0 (SHN_UNDEF) means undefined; 0xfff1 is SHN_ABS.
"""
import struct

STT_NOTYPE, STT_OBJECT, STT_FUNC, STT_FILE = 0, 1, 2, 4
STB_LOCAL, STB_GLOBAL, STB_WEAK = 0, 1, 2
SHN_UNDEF, SHN_ABS = 0, 0xFFF1
SHT_SYMTAB, SHT_NOBITS = 2, 8
SHF_WRITE, SHF_ALLOC, SHF_EXECINSTR = 0x1, 0x2, 0x4


class ElfError(ValueError):
    pass


class Elf:
    def __init__(self, data: bytes):
        if len(data) < 52 or data[:4] != b"\x7fELF":
            raise ElfError("not an ELF file")
        if data[4] != 1 or data[5] != 1:
            raise ElfError("only ELF32 little-endian is supported")
        (self.machine,) = struct.unpack_from("<H", data, 18)
        (shoff,) = struct.unpack_from("<I", data, 32)
        shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 46)
        if shoff == 0 or shentsize < 40 or shnum == 0:
            raise ElfError("ELF has no section headers")
        raw = []
        for i in range(shnum):
            off = shoff + i * shentsize
            if off + 40 > len(data):
                raise ElfError("section header past end of file")
            raw.append(struct.unpack_from("<IIIIIIIIII", data, off))
        if shstrndx >= shnum:
            raise ElfError("bad section-name string table index")
        str_off, str_size = raw[shstrndx][4], raw[shstrndx][5]
        shstr = data[str_off:str_off + str_size]

        def cstr(tab, off):
            if off >= len(tab):
                return ""
            end = tab.find(b"\0", off)
            return tab[off:end if end >= 0 else len(tab)].decode(
                "utf-8", "replace")

        self.data = data
        self.sections = []
        for (name_off, shtype, flags, addr, offset, size,
             link, _info, _align, entsize) in raw:
            self.sections.append({
                "name": cstr(shstr, name_off), "type": shtype,
                "flags": flags, "addr": addr, "offset": offset,
                "size": size, "link": link, "entsize": entsize,
            })
        self.symbols = []  # list of dicts, symtab order
        for sec in self.sections:
            if sec["type"] != SHT_SYMTAB:
                continue
            if sec["link"] >= len(self.sections):
                raise ElfError("symtab string table link out of range")
            strsec = self.sections[sec["link"]]
            strtab = data[strsec["offset"]:strsec["offset"] + strsec["size"]]
            entsize = sec["entsize"] or 16
            if entsize < 16:
                raise ElfError("bad symtab entry size")
            for off in range(sec["offset"], sec["offset"] + sec["size"],
                             entsize):
                if off + 16 > len(data):
                    raise ElfError("symbol entry past end of file")
                name_off, value, size, info, _other, shndx = \
                    struct.unpack_from("<IIIBBH", data, off)
                self.symbols.append({
                    "name": cstr(strtab, name_off), "value": value,
                    "size": size, "bind": info >> 4, "type": info & 0xF,
                    "shndx": shndx,
                })
        if not self.symbols:
            raise ElfError("ELF has no .symtab (stripped?)")

    def section_bytes(self, sec):
        if sec["type"] == SHT_NOBITS:
            return b""
        return self.data[sec["offset"]:sec["offset"] + sec["size"]]

    def bytes_at(self, addr, size):
        """File bytes for a virtual address range, or None."""
        for sec in self.sections:
            if not sec["flags"] & SHF_ALLOC or sec["type"] == SHT_NOBITS:
                continue
            if sec["addr"] <= addr and addr + size <= sec["addr"] + sec["size"]:
                off = sec["offset"] + (addr - sec["addr"])
                return self.data[off:off + size]
        return None

    def global_symbols(self):
        """name -> symbol for GLOBAL/WEAK symbols. Raises on a
        duplicate global name: silently keeping the last one is how
        a stale/static symbol can shadow the real definition."""
        out = {}
        for sym in self.symbols:
            if sym["bind"] not in (STB_GLOBAL, STB_WEAK) or not sym["name"]:
                continue
            if sym["name"] in out:
                raise ElfError(f"duplicate global symbol {sym['name']}")
            out[sym["name"]] = sym
        return out

    def undefined(self):
        return sorted({s["name"] for s in self.symbols
                       if s["shndx"] == SHN_UNDEF and s["name"]})
