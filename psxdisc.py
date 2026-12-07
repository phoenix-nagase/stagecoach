#!/usr/bin/env python3
"""Read files out of a raw PlayStation 1 disc image (MODE2/2352 or MODE1/2048).

No game data is distributed with this project; this reads the user's own disc dump.

    tools/psxdisc.py <image>                      # volume id, date and files
    tools/psxdisc.py --mkiso <out> --volume-id ID [--date YYYYMMDD] FILE...

The listing gives what a new game's stagecoach.toml takes from its disc: the
volume id ([disc] volume_id), the creation date (a release's `date`), the
file names ([disc] files) and the boot file SYSTEM.CNF names (a release's
`boot`), with its PS-X EXE header (the boot program's load address, entry,
$gp and size). --mkiso writes a MODE1/2048 image
with the files in its root directory, which this module reads back: the
stand-in game's disc (examples/standin/) and the tests use it.
"""
import argparse
import os
import struct
import sys

FORM1_USER = 2048


class Disc:
    """ISO9660 reader that understands raw 2352-byte CD sectors."""

    def __init__(self, path):
        self.f = open(path, "rb")
        size = os.path.getsize(path)
        # Detect sector layout from the sync pattern of a raw sector.
        self.f.seek(0)
        head = self.f.read(16)
        if head[:12] == b"\x00\xff\xff\xff\xff\xff\xff\xff\xff\xff\xff\x00":
            self.sector_size = 2352
            # Mode 2 (Form 1) carries an 8-byte subheader after the 16-byte header.
            self.user_offset = 24 if head[15] == 2 else 16
        elif size % FORM1_USER == 0:
            self.sector_size, self.user_offset = FORM1_USER, 0
        else:
            raise ValueError(f"unrecognised sector layout in {path}")

    def close(self):
        self.f.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def sector(self, lba):
        self.f.seek(lba * self.sector_size + self.user_offset)
        return self.f.read(FORM1_USER)

    def read(self, lba, size):
        out = bytearray()
        while len(out) < size:
            out += self.sector(lba)
            lba += 1
        return bytes(out[:size])

    def extract(self, lba, size, dest):
        os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
        remaining = size
        with open(dest, "wb") as o:
            while remaining > 0:
                chunk = self.sector(lba)
                o.write(chunk[:remaining] if remaining < FORM1_USER else chunk)
                remaining -= FORM1_USER
                lba += 1

    # -- ISO9660 ---------------------------------------------------------
    @property
    def pvd(self):
        pvd = self.sector(16)
        if pvd[1:6] != b"CD001":
            raise ValueError("no ISO9660 primary volume descriptor at LBA 16")
        return pvd

    def volume_info(self):
        p = self.pvd
        return {
            "volume_id": p[40:72].decode("latin1").strip(),
            "publisher": p[318:446].decode("latin1").strip(),
            "sectors": struct.unpack_from("<I", p, 80)[0],
            "created": p[813:830].decode("latin1").strip(),
        }

    def files(self):
        """Return [(path, lba, size)] for every file on the disc."""
        root = self.pvd[156:190]
        lba = struct.unpack_from("<I", root, 2)[0]
        size = struct.unpack_from("<I", root, 10)[0]
        found = []
        self._walk(lba, size, "", found)
        return found

    def _walk(self, lba, size, path, out):
        data = self.read(lba, size)
        i = 0
        while i < len(data):
            length = data[i]
            if length == 0:
                # Records never straddle a logical sector; skip the padding.
                i = (i // FORM1_USER + 1) * FORM1_USER
                if i >= len(data):
                    return
                continue
            rec = data[i : i + length]
            ex_lba, ex_len = struct.unpack_from("<I", rec, 2)[0], struct.unpack_from("<I", rec, 10)[0]
            flags, nlen = rec[25], rec[32]
            name = rec[33 : 33 + nlen]
            if not (nlen == 1 and name in (b"\x00", b"\x01")):
                full = f"{path}/{name.decode('latin1').split(';')[0]}"
                if flags & 2:
                    out.append((full + "/", ex_lba, ex_len))
                    self._walk(ex_lba, ex_len, full, out)
                else:
                    out.append((full, ex_lba, ex_len))
            i += length


def boot_name(cnf):
    """The boot file SYSTEM.CNF names (`BOOT = cdrom:\\<NAME>;1`), or None."""
    for line in cnf.decode("ascii", "replace").splitlines():
        key, _, value = line.partition("=")
        if key.strip().upper() == "BOOT":
            name = value.strip().split("\\")[-1].split(":")[-1]
            return name.split(";")[0] or None
    return None


# -- writing -------------------------------------------------------------
def _both16(v):
    return struct.pack("<H", v) + struct.pack(">H", v)


def _both32(v):
    return struct.pack("<I", v) + struct.pack(">I", v)


def _record(name, lba, size, flags=0):
    """An ISO9660 directory record (dates zero: nothing here reads them)."""
    rec = bytearray(33 + len(name) + (len(name) + 1) % 2)
    rec[0] = len(rec)
    rec[2:10] = _both32(lba)
    rec[10:18] = _both32(size)
    rec[25] = flags
    rec[28:32] = _both16(1)
    rec[32] = len(name)
    rec[33:33 + len(name)] = name
    return bytes(rec)


def write_iso(path, volume_id, files, created="19970101000000", publisher=""):
    """Write a MODE1/2048 ISO9660 image of `files` ({name: bytes}, in the
    root directory, names upper case 8.3) that Disc reads: the volume id and
    creation date (YYYYMMDD[HHMMSS]) as given."""
    sectors = lambda n: max(1, -(-n // FORM1_USER))  # noqa: E731
    root_lba, lba = 20, 21
    placed = []
    for name in sorted(files):
        placed.append((name, lba, files[name]))
        lba += sectors(len(files[name]))
    root = _record(b"\x00", root_lba, FORM1_USER, 2) + _record(b"\x01", root_lba, FORM1_USER, 2)
    for name, at, data in placed:
        root += _record(f"{name};1".encode("ascii"), at, len(data))
    if len(root) > FORM1_USER:
        raise ValueError("write_iso: more files than one directory sector holds")
    pvd = bytearray(FORM1_USER)
    pvd[0:7] = b"\x01CD001\x01"
    pvd[8:40] = b"PLAYSTATION".ljust(32)
    pvd[40:72] = volume_id.encode("ascii").ljust(32)
    pvd[80:88] = _both32(lba)
    pvd[120:124] = _both16(1)
    pvd[124:128] = _both16(1)
    pvd[128:132] = _both16(FORM1_USER)
    pvd[132:140] = _both32(10)
    struct.pack_into("<I", pvd, 140, 18)
    struct.pack_into(">I", pvd, 148, 19)
    pvd[156:190] = _record(b"\x00", root_lba, FORM1_USER, 2)
    pvd[318:446] = publisher.encode("ascii").ljust(128)
    pvd[813:830] = created.ljust(16, "0").encode("ascii")[:16] + b"\x00"
    pvd[881] = 1
    term = bytearray(FORM1_USER)
    term[0:7] = b"\xffCD001\x01"
    ltable = bytes([1, 0]) + struct.pack("<I", root_lba) + struct.pack("<H", 1) + b"\x00\x00"
    mtable = bytes([1, 0]) + struct.pack(">I", root_lba) + struct.pack(">H", 1) + b"\x00\x00"
    with open(path, "wb") as f:
        f.write(bytes(16 * FORM1_USER) + pvd + term)
        for blob in (ltable, mtable, root):
            f.write(blob.ljust(FORM1_USER, b"\x00"))
        for _, _, data in placed:
            f.write(data.ljust(sectors(len(data)) * FORM1_USER, b"\x00"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("image", help="the disc image to list, or with --mkiso the one to write")
    ap.add_argument("files", nargs="*", help="with --mkiso: the files to put in its root")
    ap.add_argument("--mkiso", action="store_true", help="write an image of FILES")
    ap.add_argument("--volume-id", default="", help="with --mkiso: the volume id")
    ap.add_argument("--date", default="19970101", help="with --mkiso: the creation date")
    args = ap.parse_args(argv)
    if args.mkiso:
        if not args.volume_id or not args.files:
            ap.error("--mkiso needs --volume-id and the files")
        data = {os.path.basename(p).upper(): open(p, "rb").read() for p in args.files}
        write_iso(args.image, args.volume_id, data, args.date)
        print(f"{args.image}: {len(data)} file(s), volume {args.volume_id}")
        return 0
    with Disc(args.image) as disc:
        return list_disc(disc)


def list_disc(disc):
    info = disc.volume_info()
    print(f"volume id  {info['volume_id']}\ncreated    {info['created'][:8]}\n"
          f"publisher  {info['publisher']}")
    files = {}
    for p, lba, size in disc.files():
        print(f"  {p.lstrip('/'):<24} lba {lba:>7}  {size:>10,} bytes")
        files[p.lstrip("/")] = (lba, size)
    boot = boot_name(disc.read(*files["SYSTEM.CNF"])) if "SYSTEM.CNF" in files else None
    if boot in files:
        import psxexe
        head = disc.read(files[boot][0], psxexe.HEADER_SIZE)
        print(f"boot file  {boot}")
        try:
            print(psxexe.describe(head))
        except ValueError as e:
            print(f"  {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
