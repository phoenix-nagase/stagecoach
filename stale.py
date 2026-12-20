#!/usr/bin/env python3
"""Remove what make could take for up to date when it is not, before a build
whose result is believed.

    tools/stale.py [region ...]     # the reference release when none is named

make 3.81 (macOS's) compares timestamps to the second: an object built in
the same second as its source was edited, or an image linked in the same
second as an object was rebuilt, looks up to date, and the check that
follows passes or fails on a stale image. For each release's build
directory (build/<region>/) this removes

  - every object (`X.c.o`, `X.s.o`) whose source, or for C any header under
    the include directory, is not older than it by a whole second;
  - every file at the top of the build directory: the linked programs, their
    images, maps and the linker scripts the build writes there, so the link
    always runs again (a few seconds).

tools/allregions.sh runs it before each release's make; a Makefile can run
it as it parses a verifying goal, but not in a dry run (`make -n` must
change nothing).
"""
import argparse
import glob
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import project  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def second(path):
    return int(os.stat(path).st_mtime)


def stale(build, root, include):
    """The files to remove under build (a release's build directory): the
    objects whose source or headers are in the same second or later, and
    every file at the top."""
    out = sorted(p for p in glob.glob(os.path.join(build, "*")) if os.path.isfile(p))
    headers = [p for p in glob.glob(os.path.join(root, include, "**", "*"), recursive=True)
               if os.path.isfile(p)]
    newest_header = max((second(h) for h in headers), default=0)
    for obj in sorted(glob.glob(os.path.join(build, "**", "*.o"), recursive=True)):
        src = os.path.join(root, os.path.relpath(obj, build)[:-2])
        if not os.path.exists(src):
            continue
        made = second(obj)
        if second(src) >= made or (src.endswith(".c") and newest_header >= made):
            if os.path.dirname(obj) != build:
                out.append(obj)
    return out


def main(argv=None):
    P = project.load()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("regions", nargs="*", help="releases (default: the reference)")
    args = ap.parse_args(argv)
    regions = args.regions or [P.reference]
    for region in regions:
        if region not in P.release_tags() or region in ("", ".", "..") or "/" in region:
            ap.error(f"invalid release {region!r}")
    for region in regions:
        build = os.path.join(REPO, "build", region)
        if not os.path.isdir(build):
            continue
        gone = stale(build, REPO, P.include_root)
        for p in gone:
            os.remove(p)
        objects = sum(1 for p in gone if p.endswith(".o"))
        print(f"{region}: {objects} object(s) and {len(gone) - objects} linked file(s) removed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
