"""Parse and rebuild the 2048-byte PS-X EXE header.

Reproducing this header exactly is part of matching the retail executable, so it
is generated from fields rather than copied as an opaque blob.
"""
import struct

MAGIC = b"PS-X EXE"
HEADER_SIZE = 0x800

# The region string Sony's linker stamped at 0x4C. Anything after it is zero.
REGION_STRINGS = {
    "SLUS": b"Sony Computer Entertainment Inc. for North America area",
    "SLPS": b"Sony Computer Entertainment Inc. for Japan area",
    "SCES": b"Sony Computer Entertainment Inc. for Europe area",
    "SLES": b"Sony Computer Entertainment Inc. for Europe area",
    "SCUS": b"Sony Computer Entertainment Inc. for North America area",
    "SCPS": b"Sony Computer Entertainment Inc. for Japan area",
    "SLPM": b"Sony Computer Entertainment Inc. for Japan area",
}

FIELDS = (
    ("pc", 0x10), ("gp", 0x14), ("text_addr", 0x18), ("text_size", 0x1C),
    ("data_addr", 0x20), ("data_size", 0x24), ("bss_addr", 0x28), ("bss_size", 0x2C),
    ("sp_addr", 0x30), ("sp_size", 0x34),
)


def parse(data):
    if data[:8] != MAGIC:
        raise ValueError("not a PS-X EXE")
    out = {name: struct.unpack_from("<I", data, off)[0] for name, off in FIELDS}
    out["region"] = data[0x4C:0x800].split(b"\x00")[0].decode("latin1")
    return out


def build(info, region_string):
    """Rebuild the header. Byte-for-byte identical to Sony's linker output."""
    h = bytearray(HEADER_SIZE)
    h[0:8] = MAGIC
    for name, off in FIELDS:
        struct.pack_into("<I", h, off, info.get(name, 0))
    rs = region_string.encode("latin1") if isinstance(region_string, str) else region_string
    h[0x4C : 0x4C + len(rs)] = rs
    return bytes(h)


def describe(data):
    i = parse(data)
    return (
        f"  entry      0x{i['pc']:08X}\n"
        f"  gp         0x{i['gp']:08X}\n"
        f"  text       0x{i['text_addr']:08X} + 0x{i['text_size']:X}"
        f" ({i['text_size']} bytes)\n"
        f"  bss        0x{i['bss_addr']:08X} + 0x{i['bss_size']:X}\n"
        f"  stack      0x{i['sp_addr']:08X}\n"
        f"  region     {i['region']}"
    )
