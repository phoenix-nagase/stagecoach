#!/bin/bash
# Build the period GCC that Ace Combat 2 was compiled with, from source.
#
# Why 2.7.2: Namco shipped AC2 with Psy-Q whose libapi carries RCS stamps from
# December 1996, and 282 of 340 epilogue delay slots in the retail executable
# are unfilled (83%), which rules out GCC 2.8.x. GCC 2.6.3 is ruled out too:
# it compiles 63 of the 67 units differently from 2.7.2, which matches them
# (docs/toolchain.md). 2.6.3 and 2.8.1 build the same way for such checks.
#
# The sources are patched to build under a modern host compiler and configured
# for the mips-sony-psx target, producing a native cc1 for the host.
#
#   tools/get_toolchain.sh              # build 2.7.2-psx
#   tools/get_toolchain.sh 2.8.1-psx    # build another version
set -euo pipefail

# Pinned so a rebuild years from now produces the same compiler.
OLD_GCC_URL="https://github.com/decompals/old-gcc.git"
OLD_GCC_REF="0.17"
MASPSX_URL="https://github.com/mkst/maspsx.git"
# Pinned to the commit tools/patches/maspsx-extern-sdata.patch was written for.
MASPSX_REF="4ffa8b5106f9780d5d4aa7609f184949433ddbbc"
PERMUTER_URL="https://github.com/simonlindholm/decomp-permuter.git"
PERMUTER_REF="860b6d95b5350c2677c89b0c195c7bf3bb6bad0b"

VERSION="${1:-2.7.2-psx}"
ROOT="$(cd "$(dirname "$0")" && pwd)"
SRC="$ROOT/src-old-gcc"
DEST="$ROOT/toolchain/gcc-$VERSION"

case "$(uname -s)" in
    Darwin) BUILD_SCRIPT="gcc-$VERSION-macos.sh" ;;
    *)      BUILD_SCRIPT="" ;;
esac

if [ -x "$DEST/cc1" ]; then
    echo "gcc-$VERSION already built at $DEST"
else
    if [ ! -d "$SRC/.git" ]; then
        echo "cloning old-gcc @ $OLD_GCC_REF"
        git clone -q --branch "$OLD_GCC_REF" --depth 1 "$OLD_GCC_URL" "$SRC"
    fi

    # old-gcc has native macOS scripts for a few versions only; ours for the
    # others live in tools/patches and build the same way.
    if [ -n "$BUILD_SCRIPT" ] && [ ! -f "$SRC/$BUILD_SCRIPT" ] && [ -f "$ROOT/patches/$BUILD_SCRIPT" ]; then
        cp "$ROOT/patches/$BUILD_SCRIPT" "$SRC/$BUILD_SCRIPT"
    fi
    if [ -n "$BUILD_SCRIPT" ] && [ -f "$SRC/$BUILD_SCRIPT" ]; then
        echo "building gcc-$VERSION natively"
        ( cd "$SRC" && bash "$BUILD_SCRIPT" )
        mkdir -p "$DEST"
        cp "$SRC/build-gcc-$VERSION"/* "$DEST/"
    else
        # Linux and anything without a native script: old-gcc's Dockerfiles.
        echo "building gcc-$VERSION via old-gcc Makefile"
        ( cd "$SRC" && make "VERSION=$VERSION" )
        mkdir -p "$DEST"
        cp "$SRC/build-gcc-$VERSION"/* "$DEST/"
    fi
    echo "built $DEST"
fi

# maspsx stands in for Sony's ASPSX assembler. cc1 fills branch delay slots
# itself; in the .set reorder regions it leaves, aspsx only added a nop after
# each branch, where modern gas would move an instruction in, and it placed
# load-delay nops and expanded macros its own way. See docs/toolchain.md.
MASPSX="$ROOT/maspsx"
if [ ! -d "$MASPSX/.git" ]; then
    echo "cloning maspsx"
    git clone -q "$MASPSX_URL" "$MASPSX"
    git -C "$MASPSX" checkout -q "$MASPSX_REF"
    # maspsx learns which symbols are small data from .comm and .sdata in the
    # same file, and ignores the size on `.extern sym, size`. Every global here
    # is extern, so it missed load-delay slots on $gp-relative accesses that the
    # assembler does make single instructions. The patch also keeps `sym+N` of
    # such an extern off $gp, as ASPSX did. See docs/toolchain.md.
    git -C "$MASPSX" apply "$ROOT/patches/maspsx-extern-sdata.patch"
fi

# decomp-permuter searches small rewrites of a near-matching C draft for the
# one the compiler turns into retail's code. tools/permute.py drives it.
PERMUTER="$ROOT/decomp-permuter"
if [ ! -d "$PERMUTER/.git" ]; then
    echo "cloning decomp-permuter"
    git clone -q "$PERMUTER_URL" "$PERMUTER"
    git -C "$PERMUTER" checkout -q "$PERMUTER_REF"
fi

echo
echo "cc1:    $DEST/cc1"
echo "maspsx: $MASPSX"
# cc1 of this age has no --version: it took the option as an error and then
# compiled its standard input, which on a terminal waits for ever.
"$DEST/cc1" -version </dev/null 2>&1 | head -1 || true
