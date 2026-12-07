/* The stand-in game's link: read-only data first, then code, then
 * initialised data, as Sony's linker laid out a PS-X EXE; the cleared data
 * after the image. Every input section on a word, as the PsyQ linker
 * placed them (modern gas asks for 16). */
ENTRY(_start)
SECTIONS
{
    . = 0x80010000;
    .image : SUBALIGN(4) {
        *(.rodata*)
        . = ALIGN(4);
        _text_start = .;
        crt0.o(.text)
        *(.text)
        _text_end = .;
        *(.data*)
        *(.sdata*)
    }
    . = ALIGN(4);
    _bss_start = .;
    .bss (NOLOAD) : SUBALIGN(4) {
        *(.sbss*)
        *(.bss*)
        *(COMMON)
    }
    . = ALIGN(4);
    _bss_end = .;
    /DISCARD/ : { *(.reginfo) *(.MIPS.abiflags) *(.pdr) *(.comment) *(.gnu.attributes) *(.mdebug*) }
}
