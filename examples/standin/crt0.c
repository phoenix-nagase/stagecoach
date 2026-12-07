/* The stand-in game's entry: clear the cleared data, call main, and stop.
 * A real program's crt0 is hand-written assembly; this one is C (a public
 * repository holds no assembly files, tools/audit.py), and the split keeps
 * it assembly all the same, as a decompilation of a real crt0 would.
 */

extern int _bss_start[];
extern int _bss_end[];
extern int main(void);

void halt(void)
{
    for (;;) {
    }
}

/* GCC's main calls __main first (constructors); there are none. */
void __main(void)
{
}

void _start(void)
{
    int *p;

    for (p = _bss_start; p < _bss_end; p++) {
        *p = 0;
    }
    main();
    halt();
}
