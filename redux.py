#!/usr/bin/env python3
"""Find PCSX-Redux or check that a PS-X EXE reaches a given instruction."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import psxexe


def find_redux():
    override = os.environ.get("PCSX_REDUX")
    if override:
        return shutil.which(os.path.expanduser(override))
    app = Path("PCSX-Redux.app/Contents/MacOS/PCSX-Redux")
    home = Path.home()
    return (shutil.which("pcsx-redux") or shutil.which("PCSX-Redux") or
            next((str(d / app) for d in (Path("/Applications"), home / "Applications",
                                         home / "tools/pcsx-redux-bin")
                  if os.access(d / app, os.X_OK)), None))


def probe(binary, exe, pc, timeout, disc=False):
    marker = f"Stagecoach reached {pc:#010x}"
    lua = (f"stagecoachBP=PCSX.addBreakpoint({pc},'Exec',4,'stagecoach',"
           f"function() print('{marker}'); PCSX.quit(0); return false end)")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=tmp, SDL_AUDIODRIVER="dummy")
        result = subprocess.run(
            [str(Path(binary).resolve()), "-no-ui", "-testmode", "-safe", "-noupdate",
             "-interpreter", "-debugger", "-iso" if disc else "-loadexe",
             str(exe.resolve()), "-run", "-exec", lua],
            cwd=tmp, env=env, timeout=timeout, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if result.returncode or not any(line.strip() == marker.encode() for line in result.stdout.splitlines()):
        raise SystemExit(f"Redux did not confirm {pc:#010x} (exit {result.returncode})")
    print(marker)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", nargs="?", type=Path, help="local PS-X EXE (omit to check discovery)")
    parser.add_argument("--disc", type=Path, help="boot a disc image instead (requires --until)")
    parser.add_argument("--until", type=lambda x: int(x, 0), help="execution address (default: entry)")
    parser.add_argument("--timeout", type=int, default=30, help="seconds per run")
    args = parser.parse_args()
    binary = find_redux()
    if not binary:
        parser.error("set PCSX_REDUX to the PCSX-Redux executable")
    if args.disc and (args.exe or args.until is None or not args.disc.is_file()):
        parser.error("--disc requires a disc file, --until and no executable")
    if not args.exe and not args.disc:
        if args.until is not None:
            parser.error("--until requires an executable")
        print(binary)
        return
    pc = args.until
    if args.exe:
        with args.exe.open("rb") as f:
            header = f.read(psxexe.HEADER_SIZE)
        if len(header) != psxexe.HEADER_SIZE or not header.startswith(psxexe.MAGIC):
            parser.error("expected a PS-X EXE header")
        if pc is None:
            pc = psxexe.parse(header)["pc"]
    if not 0 <= pc <= 0xffffffff or pc % 4 or args.timeout < 1:
        parser.error("expected an aligned 32-bit address and positive timeout")
    try:
        probe(binary, args.exe or args.disc, pc, args.timeout, disc=bool(args.disc))
    except subprocess.TimeoutExpired:
        parser.exit(1, f"Redux timed out waiting for {pc:#010x}\n")


if __name__ == "__main__":
    main()
