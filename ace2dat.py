#!/usr/bin/env python3
"""Reader for ACE2.DAT, the game's single bulk archive.

Layout (little endian), as the resident module's loader reads it
(func_801CDB08, func_801CF604 and func_801CF53C):

    u32 version        always 1
    u32 count          number of entries
    entry[count]:
        u32 size       low 28 bits: size in 4-byte words; top 4 bits: kind
        u32 offset     offset in 2048-byte CD sectors from the start of the file

The loader adds each offset to the file's first sector and turns it into a CD
position; when it peels the PS-X EXE header off a kind-2 entry it advances the
position by one sector and takes 0x200 off the size, which fixes both units.
With them the table covers the archive exactly, ending at its last byte.

Kind 2 marks the two entries that are PS-X EXE programs (entries 0 and 1); the
rest are data.

Usage:  tools/ace2dat.py disc/<region>    write the programs next to ACE2.DAT
"""
import hashlib
import os
import struct
import sys

SECTOR = 2048
KIND_EXE = 2
EXE_HEADER = 0x800


class Entry:
    __slots__ = ("index", "size", "offset", "kind")

    def __init__(self, index, word, offset_sectors):
        self.index = index
        self.size = (word & 0x0FFFFFFF) * 4
        self.kind = word >> 28
        self.offset = offset_sectors * SECTOR

    @property
    def is_exe(self):
        return self.kind == KIND_EXE

    def __repr__(self):
        return (
            f"Entry({self.index}, off=0x{self.offset:X}, size=0x{self.size:X}, "
            f"kind={self.kind})"
        )


class Archive:
    def __init__(self, path):
        self.path = path
        self.f = open(path, "rb")
        version, count = struct.unpack("<II", self.f.read(8))
        if version != 1:
            raise ValueError(f"unexpected archive version {version}")
        raw = self.f.read(count * 8)
        self.entries = [
            Entry(i, *struct.unpack_from("<II", raw, i * 8)) for i in range(count)
        ]

    def data(self, entry):
        self.f.seek(entry.offset)
        return self.f.read(entry.size)

    def programs(self):
        return [e for e in self.entries if e.is_exe]

    def validate(self):
        """Check no entry runs into the next one. Returns list of problems."""
        problems = []
        for i, e in enumerate(self.entries):
            limit = (
                self.entries[i + 1].offset
                if i + 1 < len(self.entries)
                else os.path.getsize(self.path)
            )
            if e.offset + e.size > limit:
                problems.append(f"entry {i} overruns entry {i + 1}")
        return problems


def _sha1(data):
    return hashlib.sha1(data).hexdigest()


def extract_programs(region_dir):
    """Write each PS-X EXE entry as datNN.exe, and its image without the header
    as datNN.text (what splat targets), next to ACE2.DAT. Returns a manifest
    fragment keyed by name."""
    arch = Archive(os.path.join(region_dir, "ACE2.DAT"))
    out = {}
    for e in arch.programs():
        name = f"dat{e.index:02d}"
        exe = arch.data(e)
        if exe[:8] != b"PS-X EXE":
            raise ValueError(f"entry {e.index} is marked as a program but is not a PS-X EXE")
        text = exe[EXE_HEADER:]
        for suffix, blob in ((".exe", exe), (".text", text)):
            with open(os.path.join(region_dir, name + suffix), "wb") as f:
                f.write(blob)
        out[name] = {
            "index": e.index, "offset": e.offset, "size": e.size,
            "sha1": _sha1(exe), "text_sha1": _sha1(text),
        }
    return out


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    for name, info in extract_programs(sys.argv[1]).items():
        print(f"  {name}.exe  {info['size']:>10,} bytes  {info['sha1']}")
