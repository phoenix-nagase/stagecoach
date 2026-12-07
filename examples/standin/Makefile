# The stand-in game (docs/new-game.md): its C, crt0 included, built with the period
# toolchain into a PS-X EXE, and the EXE with SYSTEM.CNF into a disc image
# that tools/extract.py reads. Nothing here comes from a commercial game.
#
#   make -C tools/examples/standin [OUT=/some/dir]   # $(OUT)/standin.iso
#
# Run from a game repository's tools/ (or a Stagecoach checkout with the
# toolchain built by get_toolchain.sh): it needs tools/toolchain, maspsx and
# GNU binutils for mipsel-linux-gnu.

TOOLS     := $(abspath ../..)
OUT       ?= build
# The game repository's .venv (maspsx needs Python 3.10 or later), else python3.
PYTHON    ?= $(firstword $(wildcard $(TOOLS)/../.venv/bin/python) python3)
CROSS     := mipsel-linux-gnu-
CPP       := $(TOOLS)/toolchain/gcc-2.7.2-psx/cpp
CC1       := $(TOOLS)/toolchain/gcc-2.7.2-psx/cc1
MASPSX    := $(PYTHON) $(TOOLS)/maspsx/maspsx.py
ASFLAGS   := -EL -march=r3000 -mabi=32 -no-pad-sections -O0 -G0
BOOT      := SLUS_999.99
LOAD      := 0x80010000

all: $(OUT)/standin.iso

# cpp -> cc1 -> maspsx -> gas, as a game repository's Makefile builds a unit.
$(OUT)/%.o: %.c
	@mkdir -p $(OUT)
	$(CPP) -lang-c -undef -D__GNUC__=2 $< $(OUT)/$*.i
	$(CC1) -quiet -O2 -G0 $(OUT)/$*.i -o $(OUT)/$*.s
	$(MASPSX) --aspsx-version=2.34 -G0 < $(OUT)/$*.s > $(OUT)/$*.masm
	$(CROSS)as $(ASFLAGS) -o $@ $(OUT)/$*.masm

$(OUT)/standin.elf: $(OUT)/crt0.o $(OUT)/game.o game.ld
	cd $(OUT) && $(CROSS)ld -EL -T $(CURDIR)/game.ld -o standin.elf crt0.o game.o

$(OUT)/$(BOOT): $(OUT)/standin.elf
	$(CROSS)objcopy -O binary -j .image $< $(OUT)/standin.text
	$(PYTHON) $(TOOLS)/padimage.py $(OUT)/standin.text
	$(PYTHON) $(TOOLS)/mkexe.py $(OUT)/standin.text $@ --region SLUS --addr $(LOAD) \
	    --entry 0x$$($(CROSS)nm $< | awk '$$3 == "_start" {print $$1}')

$(OUT)/standin.iso: $(OUT)/$(BOOT) SYSTEM.CNF
	cp SYSTEM.CNF $(OUT)/SYSTEM.CNF
	$(PYTHON) $(TOOLS)/psxdisc.py --mkiso $@ --volume-id STANDIN --date 19990101 \
	    $(OUT)/SYSTEM.CNF $(OUT)/$(BOOT)

clean:
	rm -rf $(OUT)

.PHONY: all clean
