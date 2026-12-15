#!/bin/bash
# Build gcc-2.91.66-psx (egcs 1.1.2) or gcc-2.95.2-psx natively on macOS
# (x86_64 and aarch64): Mach-O cpp, cc1 and companions targeting
# mips-sony-psx, patched as old-gcc's Dockerfiles patch them.
#
#   gcc-2.9x-psx-macos.sh 2.91.66|2.95.2 [source tarball]
#
# Run by tools/get_toolchain.sh (`tools/get_toolchain.sh 2.95.2-psx`) from a
# copy in old-gcc's checkout (tools/src-old-gcc), whose patches/ and tests/ it
# uses; the result is OUTDIR (default build-gcc-<version>-psx there: cpp, cc1
# and gcc), which get_toolchain.sh installs as tools/toolchain/gcc-<version>-psx.
# GCC 2.95's cpp takes no -undef; the tools leave it out for such a compiler
# (project.cpp_flags), so no wrapper around cpp is needed.
#
# Without a tarball the source is fetched from where old-gcc's Dockerfile
# fetches it. CONFIG_DIR may name a directory holding a recent config.guess
# and config.sub (else the pinned gcc-mirror copies are fetched). With both
# given nothing is downloaded.
set -e

VERSION="$1"
TARBALL="$2"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PATCHES="$SCRIPT_DIR/patches"
TESTS="$SCRIPT_DIR/tests"
OUTDIR="${OUTDIR:-$SCRIPT_DIR/build-gcc-$VERSION-psx}"
WORKDIR="$(mktemp -d)"
[ -n "$KEEP" ] || trap 'rm -rf "$WORKDIR"' EXIT

case "$VERSION" in
    2.91.66) URL="https://gcc.gnu.org/pub/gcc/old-releases/egcs/egcs-1.1.2.tar.bz2"
             OBSTACK=gcc/obstack.h ;;
    2.95.2)  URL="https://ftp.gnu.org/gnu/gcc/gcc-2.95.2.tar.gz"
             OBSTACK=include/obstack.h ;;
    *) echo "usage: $0 2.91.66|2.95.2 [tarball]" >&2; exit 1 ;;
esac

echo "Building gcc-$VERSION-psx for macOS in $WORKDIR"

export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
unset CC CXX

cd "$WORKDIR"
mkdir "gcc-$VERSION"
if [ -z "$TARBALL" ]; then
    TARBALL="$WORKDIR/$(basename "$URL")"
    curl -fL "$URL" -o "$TARBALL"
fi
tar xf "$TARBALL" --strip-components=1 -C "gcc-$VERSION"
cd "gcc-$VERSION"
chmod -R u+w .

# The same patches as the Linux Dockerfile.
sed -i '' 's/include <varargs\.h>/include <stdarg\.h>/g' */*.c
# macOS SDKs declare sys_nerr as 'const int' (gcc.c, libiberty's strerror.c).
grep -l 'extern int sys_nerr;' */*.c */*/*.c 2>/dev/null |
    xargs sed -i '' 's/extern int sys_nerr;/extern const int sys_nerr;/'

patch -u -p1 "$OBSTACK"             -i "$PATCHES/obstack-$VERSION.h.patch"
patch -u -p1 gcc/config/mips/mips.h -i "$PATCHES/mips.patch"
patch -su -p1                       <  "$PATCHES/psx-2.91.patch"

# Apple's arm64 ABI passes the variadic arguments of a call on the stack, so
# a fixed-argument function called through a `(rtx, ...)` pointer reads
# garbage (cc1 crashes in copy_rtx_if_shared: insn_gen_function's
# gen_zero_extendqisi2 got its operand from the stack). Declare those
# pointers without a prototype, as 2.8's expr.h does, so the arguments go
# in registers.
sed -i '' -e 's/PROTO ((rtx, \.\.\.))/()/g' -e 's/rtx (\*) (rtx, \.\.\.)/rtx (*) ()/g' gcc/expr.h gcc/expr.c
! grep -n 'rtx, \.\.\.' gcc/expr.h gcc/expr.c

# macOS: recent config.guess/config.sub, with psx* added to the OS list.
if [ -n "$CONFIG_DIR" ]; then
    cp "$CONFIG_DIR/config.guess" "$CONFIG_DIR/config.sub" .
else
    curl -fsL "https://raw.githubusercontent.com/gcc-mirror/gcc/74af13c174714dd3b9f1ded4b39955f003c16361/config.guess" -o config.guess
    curl -fsL "https://raw.githubusercontent.com/gcc-mirror/gcc/6fad101f3063d722e3348d07dc93cf737f8709e4/config.sub"   -o config.sub
fi
chmod +x config.guess config.sub
sed -i '' 's/| hiux\* | abug | nacl\*/| psx* \\\
'"$(printf '\t')"'     | hiux* | abug | nacl*/' config.sub

# Add xm-darwin.h and teach gcc/configure about *-apple-darwin* hosts.
cp "$PATCHES/xm-darwin.h" gcc/config/
awk '/^\t\*\)$/ { buf=$0; next }
     buf != "" { if (!done && /echo.*Configuration.*not supported/) {
       print "\t*-apple-darwin*)"; print "\t\txm_file=xm-darwin.h"
       print "\t\tfixincludes=Makefile.in"; print "\t\t;;"; done=1 }
       print buf; buf="" } { print }' gcc/configure > gcc/configure.tmp
mv gcc/configure.tmp gcc/configure
chmod +x gcc/configure

DARWIN_HOST="$(uname -m)-apple-darwin"
export CFLAGS="-std=gnu89 -w -Wno-int-conversion -Wno-implicit-function-declaration -Wno-return-mismatch"
for dir in libiberty gcc; do
    (cd "$dir" && ./configure \
        --target=mips-sony-psx \
        --host="$DARWIN_HOST" \
        --build="$DARWIN_HOST" \
        --prefix=/opt/cross \
        --with-endian-little \
        --with-gnu-as \
        --disable-gprof \
        --disable-gdb \
        --disable-werror)
done

make -C libiberty CFLAGS="$CFLAGS"
# The generated insn-*.h first: a parallel build races on them.
make -C gcc insn-config.h insn-flags.h insn-codes.h CFLAGS="$CFLAGS"
make -C gcc --jobs "$(sysctl -n hw.ncpu)" cpp cc1 xgcc CFLAGS="$CFLAGS"

# The Dockerfile's tests (2.95.2's little-endian one passes -mel).
./gcc/cc1 -quiet -O2 $([ "$VERSION" = 2.95.2 ] && echo -mel) "$TESTS/little_endian.c" -o little_endian.s
grep -E 'lbu\s\$2,0\(\$4\)' little_endian.s
./gcc/cc1 -quiet -O2 "$TESTS/section_attribute.c" -o /dev/null
./gcc/cc1 -quiet -O2 "$TESTS/host_wide_int.c" -o host_wide_int.s
grep -E '# 0x80000000$' host_wide_int.s
./gcc/cc1 -version </dev/null 2>&1 | grep -- -msoft-float
./gcc/cc1 -version </dev/null 2>&1 | grep -- -msplit-addresses
./gcc/cc1 -version </dev/null 2>&1 | grep -- -mgpopt

mkdir -p "$OUTDIR"
cp gcc/cpp gcc/cc1 gcc/xgcc "$OUTDIR/"
mv "$OUTDIR/xgcc" "$OUTDIR/gcc"
echo "Done — $OUTDIR/ ($(file "$OUTDIR/cc1" | cut -d: -f2 | xargs))"
