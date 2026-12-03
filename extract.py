#!/usr/bin/env python3
"""Extract the files the build needs from your own Ace Combat 2 disc dump.

Usage:  tools/extract.py [--region TAG] /path/to/"Ace Combat 2 (USA).bin"

The region tag (usa, jpn, jpn1, eur, fra, ger) follows from the boot file
SYSTEM.CNF names; Japan's Rev 1 keeps the first release's name and is told
apart by the volume's date (--region overrides either).

Writes disc/<region>/ with the boot executable, SYSTEM.CNF and the archive,
then writes the two programs held in the archive (entries 0 and 1, both PS-X
EXEs) beside it as dat00 and dat01.
No game data is redistributed with this project.
"""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ace2dat
import psxdisc
import psxexe

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Boot executable name -> short region tag used for paths and config.
REGIONS = {
    "SLUS_004.04": "usa",
    "SLPS_008.30": "jpn",
    "SCES_006.99": "eur",
    "SCES_009.01": "fra",
    "SCES_009.02": "ger",
}

# A revision that keeps its boot file name: (name, volume date) -> tag.
# Japan's Rev 1 is dated 1997-07-10, the first release 1997-04-25.
REVISIONS = {
    ("SLPS_008.30", "19970710"): "jpn1",
}


def region_of(boot, created):
    """The region tag of a disc by its boot file and volume creation date."""
    return REVISIONS.get((boot, (created or "")[:8])) or REGIONS.get(boot)


def boot_name(cnf):
    """The boot file SYSTEM.CNF names (`BOOT = cdrom:SLUS_004.04;1`), or None."""
    for line in cnf.decode("ascii", "replace").splitlines():
        key, _, value = line.partition("=")
        if key.strip().upper() == "BOOT":
            name = value.strip().split("\\")[-1].split(":")[-1]
            return name.split(";")[0] or None
    return None


def sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image", help="path to the .bin disc dump")
    ap.add_argument("--region", help="override region tag")
    args = ap.parse_args()

    disc = psxdisc.Disc(args.image)
    info = disc.volume_info()
    if info["volume_id"] != "ACECOMBAT2":
        sys.exit(f"not an Ace Combat 2 disc (volume id {info['volume_id']!r})")

    files = {p.lstrip("/"): (l, s) for p, l, s in disc.files() if not p.endswith("/")}
    boot = None
    if "SYSTEM.CNF" in files:
        boot = boot_name(disc.read(*files["SYSTEM.CNF"]))
    if boot not in files:
        boot = next((n for n in files if n in REGIONS), None)
    region = args.region or region_of(boot, info.get("created"))
    if not region:
        sys.exit(f"could not identify region; disc holds {sorted(files)}")

    out = os.path.join(REPO, "disc", region)
    os.makedirs(out, exist_ok=True)
    print(f"Ace Combat 2 [{region}]  {info['publisher']}  built {info['created'][:8]}")

    manifest = {"region": region, "boot": boot, "volume": info, "files": {}}

    # The streaming audio track is 400 MB of CD-XA and is not needed to build.
    for name in (boot, "SYSTEM.CNF", "ACE2.DAT", "ACE2.STH"):
        lba, size = files[name]
        dest = os.path.join(out, name)
        disc.extract(lba, size, dest)
        manifest["files"][name] = {"lba": lba, "size": size, "sha1": sha1(dest)}
        print(f"  {name:<14} {size:>10,} bytes  {manifest['files'][name]['sha1']}")

    with open(os.path.join(out, boot), "rb") as f:
        hdr = psxexe.parse(f.read(0x800))
    print(psxexe.describe(open(os.path.join(out, boot), "rb").read(0x800)))
    manifest["exe"] = {k: v for k, v in hdr.items()}

    # Write out the archive's programs; the data entries stay in the archive.
    arch = ace2dat.Archive(os.path.join(out, "ACE2.DAT"))
    problems = arch.validate()
    if problems:
        print("  archive warnings:", *problems, sep="\n    ")
    print(f"  {len(arch.entries)} archive entries; extracting the programs")
    manifest["programs"] = ace2dat.extract_programs(out)
    for name, p in manifest["programs"].items():
        print(f"    {name}.exe    {p['size']:>10,} bytes  {p['sha1']}")

    # The loadable image without the 2 KB PS-EXE header; splat targets this.
    with open(os.path.join(out, boot), "rb") as f:
        f.seek(0x800)
        payload = f.read()
    with open(os.path.join(out, "main.text"), "wb") as f:
        f.write(payload)
    manifest["files"]["main.text"] = {
        "size": len(payload), "sha1": sha1(os.path.join(out, "main.text"))
    }
    print(f"  main.text      {len(payload):>10,} bytes  "
          f"{manifest['files']['main.text']['sha1']}")

    with open(os.path.join(out, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    print(f"\nwrote {os.path.relpath(out, REPO)}/manifest.json")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
