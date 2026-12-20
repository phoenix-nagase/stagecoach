# The stand-in game, cut down from Bellissima's Makefile to one program and
# one release. The tools read some of these lines; keep their form
# (docs/new-game.md, "The split and the build").
#
#   make setup DISC=/path/to/standin.iso   # extract (tools/extract.py)
#   make split                             # asm/ and the linker script
#   make                                   # build and verify
#   make progress
REGION      ?= usa
# The boot file's name, its entry point and the header's region string.
include config/$(REGION)/region.mk
LOAD_ADDR   := 0x80010000
SP_ADDR     := 0x801FFFF0
REGION_DEF  := -DREGION_$(shell echo $(REGION) | tr a-z A-Z)

PYTHON      := ./.venv/bin/python
CROSS       := mipsel-linux-gnu-
TOOLCHAIN   := tools/toolchain/gcc-2.7.2-psx
CPP         := $(TOOLCHAIN)/cpp
CC1         := $(TOOLCHAIN)/cc1
MASPSX_DIR  ?= tools/maspsx
MASPSX      := $(PYTHON) $(MASPSX_DIR)/maspsx.py

# The same options as [build] in stagecoach.toml: the tools compile a
# candidate with those.
SDATA_G     ?= 0
MASPSXFLAGS = --aspsx-version=2.34 -G$(SDATA_G)
CC1FLAGS    = -quiet -O2 -G$(SDATA_G)
CPPFLAGS    := -lang-c -undef -D__GNUC__=2 -Iinclude -Ibuild/$(REGION) $(REGION_DEF)
# A syntax-only pass with the host compiler first: cc1 2.7.2 crashes on an
# undeclared name where clang says what it is. SYNTAX_CHECK= skips it.
SYNTAX_CHECK = clang --target=mipsel-unknown-none-elf -std=gnu89 -fsyntax-only \
               -Iinclude -Ibuild/$(REGION) -D__GNUC__=2 $(REGION_DEF) -Wno-everything \
               -Werror=implicit-function-declaration -Werror=implicit-int \
               -Werror=incompatible-pointer-types -Werror=int-conversion
# The units maspsx expands division in (--expand-div): none here.
EXPAND_DIV :=
AS          := $(CROSS)as
LD          := $(CROSS)ld
OBJCOPY     := $(CROSS)objcopy
ASFLAGS      = -EL -march=r3000 -mabi=32 -I. -Iinclude -no-pad-sections -O0 -G0

CONFIG      := config/$(REGION)/main.yaml
LD_SCRIPT   := config/$(REGION)/main.ld
BUILD       := build/$(REGION)
ELF         := $(BUILD)/main.elf
IMAGE       := $(BUILD)/main.text
EXE         := $(BUILD)/$(VERSION)
UNDEF_LD    := $(BUILD)/undefined.ld
GP_LD       := config/$(REGION)/gp.ld

# Top-level assembly and the C units; nonmatchings/ comes in through the
# stubs. A piece of data named after a C unit is that unit's own: its C
# supplies the bytes, so the split's assembly of it is left out.
C_FILES     := $(shell find src -maxdepth 1 -name '*.c' 2>/dev/null | sort)
OWNED_RODATA = $(foreach c,$(2),$(foreach s,rodata data sdata sbss bss,asm/$(REGION)/$(1)/data/$(basename $(notdir $(c))).$(s).s))
S_FILES     := $(filter-out $(call OWNED_RODATA,main,$(C_FILES)),\
               $(shell find asm/$(REGION)/main -name '*.s' -not -path '*/nonmatchings/*' 2>/dev/null | sort))
O_FILES     := $(addprefix $(BUILD)/,$(addsuffix .o,$(S_FILES) $(C_FILES)))

HEADERS     := $(shell find include -name '*.h' 2>/dev/null)
STUB_ASM    := $(shell find asm/$(REGION)/main -path '*/nonmatchings/*' -name '*.s' 2>/dev/null)
$(addprefix $(BUILD)/,$(addsuffix .o,$(C_FILES))): $(HEADERS) $(STUB_ASM)

.PHONY: all setup split build verify clean distclean diff progress
.DEFAULT_GOAL := all

# make 3.81 compares timestamps to the second: before a verified build,
# tools/stale.py removes what could be stale (not in a dry run).
ifneq ($(filter all verify,$(or $(MAKECMDGOALS),all)),)
ifeq ($(findstring n,$(firstword -$(MAKEFLAGS))),)
STALE := $(shell $(PYTHON) tools/stale.py $(REGION) >/dev/null || echo failed)
ifneq ($(STALE),)
$(error stale.py failed for $(REGION))
endif
endif
endif

all: verify

setup:
	@test -n "$(DISC)" || { echo "usage: make setup DISC=/path/to/disc.bin"; exit 1; }
	$(PYTHON) tools/extract.py "$(DISC)"

split: $(CONFIG)
	rm -rf asm/$(REGION)/main $(LD_SCRIPT)
	$(PYTHON) -m splat split $(CONFIG)

$(BUILD)/%.s.o: %.s
	@mkdir -p $(dir $@)
	$(AS) $(ASFLAGS) -o $@ $<

# cpp -> cc1 -> maspsx (Sony's ASPSX) -> gas.
$(BUILD)/%.c.o: %.c
	@mkdir -p $(dir $@)
	@$(if $(SYNTAX_CHECK),$(SYNTAX_CHECK) $<)
	$(CPP) $(CPPFLAGS) $< $(BUILD)/$*.i
	$(CC1) $(CC1FLAGS) $(BUILD)/$*.i -o $(BUILD)/$*.s
	@if [ "$(SDATA_G)" != 0 ]; then \
	    $(PYTHON) tools/ungpopt.py $(BUILD)/$*.s $(BUILD)/$*.s.tmp && \
	    mv $(BUILD)/$*.s.tmp $(BUILD)/$*.s; fi
	$(MASPSX) $(MASPSXFLAGS) < $(BUILD)/$*.s > $(BUILD)/$*.masm
	$(AS) $(ASFLAGS) -o $@ $(BUILD)/$*.masm

$(UNDEF_LD): config/$(REGION)/undefined_funcs_auto.txt config/$(REGION)/undefined_syms_auto.txt
	@mkdir -p $(dir $@)
	cat $^ > $@

$(ELF): $(O_FILES) $(UNDEF_LD) $(GP_LD) $(LD_SCRIPT)
	$(LD) -EL --no-check-sections -T $(GP_LD) -T $(UNDEF_LD) -T $(LD_SCRIPT) \
	      -Map $(BUILD)/main.map -o $@ $(O_FILES)

$(IMAGE): $(ELF)
	$(OBJCOPY) -O binary $< $@
	$(PYTHON) tools/padimage.py $@

$(EXE): $(IMAGE)
	$(PYTHON) tools/mkexe.py $< $@ --entry $(ENTRY) --addr $(LOAD_ADDR) \
	          --sp $(SP_ADDR) --region $(REGION_TAG)

build: $(EXE)

verify: $(EXE)
	@$(PYTHON) tools/verify.py $(REGION)

progress:
	@$(PYTHON) tools/progress.py $(REGION)

diff: $(IMAGE)
	@$(PYTHON) tools/verify.py $(REGION) --verbose

clean:
	rm -rf build

distclean: clean
	rm -rf asm disc config/*/main.ld config/*/undefined_*_auto*.txt
