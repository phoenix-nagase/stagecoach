"""Read files out of a raw PlayStation 1 disc image (MODE2/2352 or MODE1/2048).

No game data is distributed with this project; this reads the user's own disc dump.
"""
import os
import struct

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
