#!/bin/bash
# Build the period GCC (2.7.2 with the PlayStation patches) from source.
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
#   tools/get_toolchain.sh              # build the project file's compiler
#                                       # ([build] compiler; 2.7.2-psx if none)
#   tools/get_toolchain.sh 2.8.1-psx    # build another version
#   tools/get_toolchain.sh 2.7.2.1      # GCC 2.7.2.1 (also 2.7.0, 2.7.1, 2.7.2.2, 2.7.2.3)
#   tools/get_toolchain.sh 2.95.2-psx   # and 2.91.66-psx
#   tools/get_toolchain.sh binutils-2.9.1   # a period gas (macOS; also 2.7, 2.8.1) in
#                                       # tools/toolchain/binutils-2.9.1/bin
#   tools/get_toolchain.sh --dry-run <version>   # say what would be built, build nothing
set -euo pipefail

case "${1:-}" in -h|--help) sed -n '2,20p' "$0" | sed 's/^# *//'; exit 0;; esac
DRY_RUN=""
if [ "${1:-}" = "--dry-run" ]; then DRY_RUN=1; shift; fi

# Pinned so a rebuild years from now produces the same compiler.
OLD_GCC_URL="https://github.com/decompals/old-gcc.git"
OLD_GCC_REF="0.17"
MASPSX_URL="https://github.com/mkst/maspsx.git"
# Used unmodified at this commit (docs/toolchain.md, "Small data and $gp").
MASPSX_REF="4ffa8b5106f9780d5d4aa7609f184949433ddbbc"
PERMUTER_URL="https://github.com/simonlindholm/decomp-permuter.git"
PERMUTER_REF="860b6d95b5350c2677c89b0c195c7bf3bb6bad0b"

ROOT="$(cd "$(dirname "$0")" && pwd)"
# The game's compiler, when its project file can be read yet (it needs the
# repository's .venv or a Python with tomllib).
COMPILER="$(python3 "$ROOT/project.py" compiler 2>/dev/null || true)"
COMPILER="${COMPILER%% *}"
if [ -z "${1:-}" ] && [ -z "$COMPILER" ] && [ -f "$ROOT/../stagecoach.toml" ]; then
    echo "note: could not read [build] compiler from stagecoach.toml (it needs Python" \
         "3.11 or the .venv); building 2.7.2-psx, or name the version" >&2
fi
VERSION="${1:-${COMPILER#gcc-}}"
VERSION="${VERSION:-2.7.2-psx}"
SRC="$ROOT/src-old-gcc"
DEST="$ROOT/toolchain/gcc-$VERSION"

# The native macOS build scripts: old-gcc's own (gcc-<version>-macos.sh) for a
# few versions, ours in tools/patches for the rest. GET_TOOLCHAIN_OS stands in
# for `uname -s` (a test).
BUILD_ARGS=""
case "${GET_TOOLCHAIN_OS:-$(uname -s)}" in
    Darwin)
        case "$VERSION" in
            2.7.0|2.7.1|2.7.2.1|2.7.2.2|2.7.2.3) BUILD_SCRIPT="gcc-2.7.x-macos.sh"; BUILD_ARGS="$VERSION" ;;
            2.91.66-psx|2.95.2-psx) BUILD_SCRIPT="gcc-2.9x-psx-macos.sh"; BUILD_ARGS="${VERSION%-psx}" ;;
            *) BUILD_SCRIPT="gcc-$VERSION-macos.sh" ;;
        esac ;;
    *)      BUILD_SCRIPT="" ;;
esac

# A period gas: binutils-<version> (macOS only; elsewhere take the
# distribution's mipsel binutils or build it as in docs/toolchain.md).
case "$VERSION" in
    binutils-*)
        BV="${VERSION#binutils-}"
        if [ -n "$DRY_RUN" ]; then
            echo "would run: bash patches/binutils-old-macos.sh $BV (OUTDIR toolchain/$VERSION)"; exit 0
        fi
        if [ "${GET_TOOLCHAIN_OS:-$(uname -s)}" != Darwin ]; then
            echo "$VERSION: the build script is for macOS; see docs/toolchain.md" >&2; exit 1
        fi
        if [ ! -x "$ROOT/toolchain/$VERSION/bin/as" ]; then
            OUTDIR="$ROOT/toolchain/$VERSION" bash "$ROOT/patches/binutils-old-macos.sh" "$BV"
        fi
        echo "as: $ROOT/toolchain/$VERSION/bin/as"
        exit 0 ;;
esac

if [ -n "$DRY_RUN" ]; then
    if [ -n "$BUILD_SCRIPT" ]; then
        echo "would run: (in old-gcc) bash $BUILD_SCRIPT $BUILD_ARGS -> toolchain/gcc-$VERSION"
    else
        echo "would run: (in old-gcc) make VERSION=$VERSION -> toolchain/gcc-$VERSION"
    fi
    exit 0
fi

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
        # shellcheck disable=SC2086  # BUILD_ARGS is empty or one word
        ( cd "$SRC" && bash "$BUILD_SCRIPT" $BUILD_ARGS )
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
fi
# Unmodified at the pinned commit. A checkout from before the build declared
# small globals as commons carries a local patch (maspsx-extern-sdata); drop it.
if [ "$(git -C "$MASPSX" rev-parse HEAD)" != "$MASPSX_REF" ] \
        || ! git -C "$MASPSX" diff --quiet; then
    echo "resetting maspsx to $MASPSX_REF, unmodified"
    git -C "$MASPSX" checkout -q -f "$MASPSX_REF"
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
