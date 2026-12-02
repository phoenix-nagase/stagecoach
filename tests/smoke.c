/* Toolchain smoke test. Checks the three things the build depends on:
   little-endian loads, 32-bit constant handling, and the reorder/delay-slot
   convention the retail code was assembled under. */
unsigned char load_byte(unsigned char *p) { return *p; }
unsigned int big_constant(void) { return 0x80000000u; }
int sum(int *v, int n) { int i, s = 0; for (i = 0; i < n; i++) s += v[i]; return s; }
