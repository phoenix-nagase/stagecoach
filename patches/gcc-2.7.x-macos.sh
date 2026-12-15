#!/bin/bash
# Build GCC 2.7.0, 2.7.1, 2.7.2.1, 2.7.2.2 or 2.7.2.3 (plain FSF, the
# mips-linux-gnu target of old-gcc's Dockerfiles) natively on macOS (x86_64
# and aarch64): Mach-O cpp, cc1 and companions, little-endian MIPS.
#
#   gcc-2.7.x-macos.sh <version> [source tarball]
#
# Run by tools/get_toolchain.sh (`tools/get_toolchain.sh 2.7.2.1`) from a copy
# in old-gcc's checkout (tools/src-old-gcc), whose patches/ and tests/ it
# uses; the result is OUTDIR (default build-gcc-<version> there: cpp, cc1 and
# gcc), which get_toolchain.sh installs as tools/toolchain/gcc-<version>.
#
# Without a tarball the source is fetched from where old-gcc's Dockerfile for
# the version fetches it. CONFIG_DIR may name a directory holding a recent
# config.guess and config.sub (else the pinned gcc-mirror copies are
# fetched, as the other macOS scripts do). With both given nothing is
# downloaded.
set -e

VERSION="$1"
TARBALL="$2"
[ -n "$VERSION" ] || { echo "usage: $0 <version> [tarball]" >&2; exit 1; }

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PATCHES="$SCRIPT_DIR/patches"
TESTS="$SCRIPT_DIR/tests"
OUTDIR="${OUTDIR:-$SCRIPT_DIR/build-gcc-$VERSION}"
WORKDIR="$(mktemp -d)"
trap 'rm -rf "$WORKDIR"' EXIT

echo "Building gcc-$VERSION for macOS in $WORKDIR"

export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
unset CC CXX

case "$VERSION" in
    2.7.0)   URL="http://ftp.fibranet.cat/Linux/historic/slackware-3.0/source/d/gcc/gcc-2.7.0.tar.gz" ;;
    2.7.1)   URL="http://ftp.sunet.se/mirror/archive/ftp.sunet.se/pub/vendor/sun/freeware/SOURCES/gcc-2.7.1.tar.gz" ;;
    2.7.2.1|2.7.2.2) URL="https://ftp.gnu.org/old-gnu/gcc/gcc-$VERSION.tar.gz" ;;
    2.7.2.3) URL="https://ftp.gnu.org/gnu/gcc/gcc-$VERSION.tar.gz" ;;
    *) echo "unknown version $VERSION" >&2; exit 1 ;;
esac

cd "$WORKDIR"
if [ -n "$TARBALL" ]; then tar xzf "$TARBALL"; else curl -fL "$URL" | tar xz; fi
cd "gcc-$VERSION"

# The same patches as the Linux Dockerfile.
grep -rl 'include <varargs\.h>' *.c | xargs chmod u+w
sed -i '' 's/include <varargs\.h>/include <stdarg\.h>/g' *.c
# macOS SDKs declare sys_nerr as 'const int'.
for f in gcc.c cp/g++.c; do
    [ -f "$f" ] && chmod u+w "$f" && sed -i '' 's/^extern int sys_nerr;/extern const int sys_nerr;/' "$f"
done
chmod -R u+w .
patch -u -p1 obstack.h          -i "$PATCHES/obstack-2.7.2.h.patch"
# 2.7.2.3 already has the configure fix (it is where the patch comes from).
[ "$VERSION" = 2.7.2.3 ] || patch -u -p1 configure -i "$PATCHES/configure.patch"
patch -u -p1 config/mips/mips.h -i "$PATCHES/mipsel-2.7.patch"

# macOS: recent config.guess/config.sub (they know aarch64-apple-darwin and
# mips-linux-gnu; the Dockerfiles' config.sub.patch is not needed then).
if [ -n "$CONFIG_DIR" ]; then
    cp "$CONFIG_DIR/config.guess" "$CONFIG_DIR/config.sub" .
else
    curl -fsL "https://raw.githubusercontent.com/gcc-mirror/gcc/74af13c174714dd3b9f1ded4b39955f003c16361/config.guess" -o config.guess
    curl -fsL "https://raw.githubusercontent.com/gcc-mirror/gcc/6fad101f3063d722e3348d07dc93cf737f8709e4/config.sub"   -o config.sub
fi
chmod +x config.guess config.sub

# Add xm-darwin.h and teach configure about *-apple-darwin* hosts.
cp "$PATCHES/xm-darwin.h" config/
awk '/^\t\*\)$/ { buf=$0; next }
     buf != "" { if (!done && /echo.*Configuration.*not supported/) {
       print "\t*-apple-darwin*)"; print "\t\txm_file=xm-darwin.h"
       print "\t\tfixincludes=Makefile.in"; print "\t\t;;"; done=1 }
       print buf; buf="" } { print }' configure > configure.tmp
mv configure.tmp configure
chmod +x configure

./configure \
    --target=mips-linux-gnu \
    --prefix=/opt/cross \
    --with-endian-little \
    --with-gnu-as \
    --disable-gprof \
    --disable-gdb \
    --disable-werror

make --jobs "$(sysctl -n hw.ncpu)" cpp cc1 xgcc \
    CFLAGS="-std=gnu89 -w -Wno-int-conversion -Wno-implicit-function-declaration -Wno-return-mismatch"

# The Dockerfile's tests, and the host-wide-int one of the macOS scripts.
./cc1 -quiet -O2 "$TESTS/little_endian.c" -o little_endian.s
grep -E 'lbu\s\$2,0\(\$4\)' little_endian.s
./cc1 -quiet -O2 "$TESTS/section_attribute.c" -o /dev/null
./cc1 -quiet -O2 "$TESTS/host_wide_int.c" -o host_wide_int.s
grep -E '# 0x80000000$' host_wide_int.s

mkdir -p "$OUTDIR"
cp cpp cc1 xgcc "$OUTDIR/"
mv "$OUTDIR/xgcc" "$OUTDIR/gcc"
echo "Done — $OUTDIR/ ($(file "$OUTDIR/cc1" | cut -d: -f2 | xargs))"
