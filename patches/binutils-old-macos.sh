#!/bin/bash
# Build the assembler of GNU binutils 2.7, 2.8.1 or 2.9.1 natively on macOS
# (x86_64 and aarch64) for a little-endian MIPS ELF target (mipsel-elf):
# a period gas, to compare with today's on code that gas assembled itself.
#
#   binutils-old-macos.sh <version> [source tarball]
#
# Installs bin/as (and objdump, for checking) under OUTDIR (default
# build-binutils-<version> beside this script; tools/get_toolchain.sh
# binutils-<version> installs it as tools/toolchain/binutils-<version>).
# Nothing here is specific to a game. The source tarball may be given (else it
# is fetched from ftp.gnu.org); CONFIG_DIR may name a directory holding a
# recent config.guess and config.sub (else the pinned gcc-mirror copies are
# fetched). With both given nothing is downloaded.
set -e

VERSION="$1"
TARBALL="$2"
[ -n "$VERSION" ] || { echo "usage: $0 <version> [tarball]" >&2; exit 1; }
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
OUTDIR="${OUTDIR:-$SCRIPT_DIR/build-binutils-$VERSION}"
WORKDIR="$(mktemp -d)"
[ -n "$KEEP" ] || trap 'rm -rf "$WORKDIR"' EXIT

echo "Building binutils-$VERSION (gas, mipsel-elf) for macOS in $WORKDIR"

export PATH="/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
unset CC CXX

cd "$WORKDIR"
if [ -n "$TARBALL" ]; then tar xzf "$TARBALL"
else curl -fL "https://ftp.gnu.org/gnu/binutils/binutils-$VERSION.tar.gz" | tar xz; fi
cd "binutils-$VERSION"
chmod -R u+w .

# macOS: recent config.guess/config.sub (they know aarch64-apple-darwin).
if [ -n "$CONFIG_DIR" ]; then
    cp "$CONFIG_DIR/config.guess" "$CONFIG_DIR/config.sub" .
else
    curl -fsL "https://raw.githubusercontent.com/gcc-mirror/gcc/74af13c174714dd3b9f1ded4b39955f003c16361/config.guess" -o config.guess
    curl -fsL "https://raw.githubusercontent.com/gcc-mirror/gcc/6fad101f3063d722e3348d07dc93cf737f8709e4/config.sub"   -o config.sub
fi
chmod +x config.guess config.sub
# macOS SDKs declare sys_nerr/sys_errlist const.
grep -rl 'extern int sys_nerr;' --include='*.c' . | xargs sed -i '' 's/extern int sys_nerr;/extern const int sys_nerr;/' || true

DARWIN_HOST="$(uname -m)-apple-darwin"
export CFLAGS="-std=gnu89 -g -O1 -w -Wno-int-conversion -Wno-implicit-function-declaration -Wno-return-mismatch -Wno-incompatible-pointer-types"
./configure \
    --target=mipsel-elf \
    --host="$DARWIN_HOST" \
    --build="$DARWIN_HOST" \
    --prefix=/opt/cross \
    --disable-nls \
    --disable-shared

# libiberty finds the functions the host lacks by compiling a call to each
# with dummy.c, which modern clang rejects (calls with no arguments against
# the SDK's prototypes). macOS has them all: give it an empty program.
if [ -d libiberty ] && grep -q '^dummy.o:' libiberty/Makefile 2>/dev/null; then
    printf 'int main(){return 0;}\n' > libiberty/dummy-empty.c
    cc -c libiberty/dummy-empty.c -o libiberty/dummy.o
fi

make all-gas all-binutils CFLAGS="$CFLAGS"

# A smoke test: a load and its use, a jump with a filled delay slot.
cat > t.s <<'T'
	.set	noreorder
	.text
f:	lw	$2,0($4)
	nop
	addu	$2,$2,$5
	jr	$31
	nop
T
# gas/as-new since 2.9; as.new before.
AS_NEW=gas/as-new; [ -x "$AS_NEW" ] || AS_NEW=gas/as.new
"./$AS_NEW" -EL -mips1 -o t.o t.s
./binutils/objdump -d t.o | grep -E 'addu|jr'

mkdir -p "$OUTDIR/bin"
cp "$AS_NEW" "$OUTDIR/bin/as"
cp binutils/objdump "$OUTDIR/bin/objdump"
echo "Done — $OUTDIR/bin ($(file "$OUTDIR/bin/as" | cut -d: -f2 | xargs))"
