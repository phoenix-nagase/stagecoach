#!/usr/bin/env python3
"""Extract the files the build needs from your own dump of the game's disc.

Usage:  tools/extract.py [--region TAG] /path/to/disc.bin

The release tag follows from the boot file SYSTEM.CNF names, looked up in
the project file's [[releases]]; a release that keeps another's boot file
name is told apart by the volume's creation date (its `date`). --region
overrides either.

Writes disc/<release>/ with the boot executable, SYSTEM.CNF (if present) and the files the
project file lists under [disc] `files`, and the boot executable's image
without its header as <boot program>.text, what splat targets. A game whose
other programs are packed inside a file names a hook under [disc]
`extract_hook`: a Python file in the game repository whose
`extract(region_dir)` writes each such program as <name>.text (and
returns {name: {"size": ..., "sha1": ...}} for the manifest).
No game data is redistributed with this project.
"""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402
import psxdisc  # noqa: E402
import psxexe  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
P = project.load()

# Boot executable name -> release tag, for the releases a boot file names alone.
REGIONS = {r.boot: r.tag for r in P.releases.values() if not r.date}

# A revision that keeps its boot file name: (name, volume date) -> tag.
REVISIONS = {(r.boot, r.date): r.tag for r in P.releases.values() if r.date}


def region_of(boot, created):
    """The release tag of a disc by its boot file and volume creation date."""
    return P.release_of(boot, created)


boot_name = psxdisc.boot_name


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

    files = {p.lstrip("/"): (l, s) for p, l, s in disc.files() if not p.endswith("/")}
    boot = None
    if "SYSTEM.CNF" in files:
        boot = boot_name(disc.read(*files["SYSTEM.CNF"]))
    if boot not in files:
        boot = next((n for n in files if n in P.boot_files()), None)
    region = args.region or region_of(boot, info.get("created"))
    if not region:
        sys.exit(f"could not identify region; disc holds {sorted(files)}")

    release = P.release(region)
    if release.volume_id and info["volume_id"] != release.volume_id:
        sys.exit(f"not a {P.name} disc (volume id {info['volume_id']!r})")
    # Early discs can rely on the BIOS default instead of a boot directive.
    if boot == "PSX.EXE" and "SYSTEM.CNF" not in files:
        selected = (boot,) + release.files
    else:
        selected = (boot, "SYSTEM.CNF") + release.files
    for name in selected:
        if name not in files:
            sys.exit(f"missing {name} on {region} disc")
    out = os.path.join(REPO, "disc", region)
    os.makedirs(out, exist_ok=True)
    print(f"{P.name} [{region}]  {info['publisher']}  built {info['created'][:8]}")

    manifest = {"region": region, "boot": boot, "volume": info, "files": {}}

    for name in selected:
        lba, size = files[name]
        dest = os.path.join(out, name)
        disc.extract(lba, size, dest)
        manifest["files"][name] = {"lba": lba, "size": size, "sha1": sha1(dest)}
        print(f"  {name:<14} {size:>10,} bytes  {manifest['files'][name]['sha1']}")

    with open(os.path.join(out, boot), "rb") as f:
        hdr = psxexe.parse(f.read(0x800))
    print(psxexe.describe(open(os.path.join(out, boot), "rb").read(0x800)))
    manifest["exe"] = {k: v for k, v in hdr.items()}

    # The game's own step: programs packed inside its files.
    hook = P.hook("extract_hook")
    if hook:
        manifest["programs"] = hook.extract(out)
        for name, p in manifest["programs"].items():
            print(f"    {name}.exe    {p['size']:>10,} bytes  {p['sha1']}")

    # The loadable image without the 2 KB PS-EXE header; splat targets this.
    with open(os.path.join(out, boot), "rb") as f:
        f.seek(0x800)
        payload = f.read()
    text = P.boot.name + ".text"
    with open(os.path.join(out, text), "wb") as f:
        f.write(payload)
    manifest["files"][text] = {
        "size": len(payload), "sha1": sha1(os.path.join(out, text))
    }
    print(f"  {text:<14} {len(payload):>10,} bytes  "
          f"{manifest['files'][text]['sha1']}")

    with open(os.path.join(out, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    print(f"\nwrote {os.path.relpath(out, REPO)}/manifest.json")


if __name__ == "__main__":
    import _venv
    _venv.reexec()
    main()
