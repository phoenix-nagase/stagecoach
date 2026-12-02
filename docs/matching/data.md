# Data: declarations, `$gp`, volatile and read-only data

How a global is declared decides how every access to it compiles: through
`$gp` or `lui`, with its address cse'd into a register or not, reloaded or
not. Record layouts are best recovered with `tools/dataref.py --structs`,
which proposes typedefs for strided records and runs.

## <a id="gp"></a>`$gp` or `lui`: what the assembler decides

**Seen.** A global reached with `lui`/`lw` where the build uses `$gp`, or the
reverse; or a global that one function reaches through `$gp` and another
through `lui`.

**Why.** ASPSX (and maspsx imitating it) uses `$gp` only for small data defined
or common in the same file, ignoring `.extern` sizes; a plain `extern int` of an
address outside small data still gets a 4-byte `.extern` and so `$gp` from
maspsx. An access at `sym+N` into a small struct or array is `lui` anyway
(`docs/toolchain.md`).

**Change it.**
- A global defined with an initialiser in one unit and declared `extern` in the
  others: declare it as a plain scalar (`extern char *D_800B71A8;`), not an
  array (an array reference keeps its address in a register, and a member
  access reloads after every store), and list it in
  `config/usa/plain_externs.txt`, which makes `ungpopt.py` and `trycc.py` drop
  its `.extern` line. An entry `NAME @dat00/51B54` applies to that unit only
  (`trycc.py`/`asmdiff.py` take `--unit` or use the unit holding the address). If loads of other globals are scheduled above stores
  through it, it points to a struct: access fields as members
  ([alias.md](alias.md)).
- Do not list a field of a small struct or array: declare the object with its
  real type (`extern RECT D_800B8390;`). A static in `.sbss` is the exception:
  retail reaches its fields through `$gp`, so declare those fields as separate
  scalars for now.
- A scalar global retail loads with `lui` every time (no address cse) goes in
  `plain_externs.txt`, including words of a `.bss` array that the C reaches as
  scalars; a `.bss` word read-modify-written through `lui`/`%lo` is a plain
  `int` listed there (`D_800BC5BC`, `D_800BC5C0` in `func_8008977C`). A volatile
  cast instead takes the address into a register (`func_80095F6C`).
- An array outside small data is declared as an array (`extern int
  D_800B8C48[];`), not as one scalar per element; scalar globals retail reaches
  with `lui` are declared `int X[]`.
- An 8-byte object whose first word goes through `$gp` and whose second goes
  through `lui` is an array of two (`D_800B8428[2]`); adjacent words all reached
  with `lui` are one unsized array. Three consecutive string pointers read in
  turn (`D_800AD530`, `534`, `538`) are one array, `extern char *D_800AD530[];`:
  as separate scalars their loads were hoisted above the stores before them.
- One declaration of a global per file. Declaring a symbol as a struct in one
  function's block and as `int` in another's silently changes the access width.
- When one unit's functions disagree, first suspect maspsx
  ([assembler.md](assembler.md#indexed-gp)), not an object boundary.

- A loop that walks down from `lui X; addiu -4` indexes an array whose base symbol is its last element: `X[j - 6]`, using the symbol the assembly names rather than an earlier one.

## <a id="per-unit"></a>A global seen sized in one place and unsized in another

**Seen.** A global one unit reaches as a scalar through `$gp` and others index
with `lui` (`D_800B83E8`, `D_800B8040`); or one function needs it sized and the
others unsized.

**Change it.** Declare it per unit, with a comment saying why, rather than in
`variables.h`. A pair of pointers that one function reaches as a sized scalar
(`$gp` for the first, `lui` for `(&x)[1]`) and others as an unsized array takes
a block-scope `extern` in the function that differs. Within one function, use
an asm-label view ([asm-label](#asm-label)).

*Earlier belief:* a symbol reached both ways in one unit needed
`plain_externs.txt` or a unit split (`func_8008A1F4`); and `func_8008C2F0`
"matches only with two globals sized, which breaks two other functions". Both
were settled by the asm-label view.

**Examples.** `func_8008A1F4` (dat00/70DCC), `func_8008C2F0` (dat00/70DCC).

## <a id="asm-label"></a>A per-function view through an asm label

**Why.** A block-scope `extern int D_800BD1F8[2];` shares the RTL of the unit's
unsized file-scope declaration, so it changes nothing. A declaration with an
asm label is a separate symbol to cc1.

**Change it.** `extern int bd1f8[2] __asm__("D_800BD1F8");` gives the sized
(`$gp`) access in that one function only; comment it as the one symbol seen
sized in one function and unsized elsewhere. A separate asm-label declaration
also keeps a store off a cached address: cse put `sw $0,0(la)` through the
address it later used for a copy; `extern int bd208[] __asm__("D_800BD208");`
for the store alone gives retail's `lui at; sw` and the later `la`.

An asm label cannot give `lui` for a symbol another function of the unit
reaches through `$gp` (`D_800B8104` in `func_8006A290`): a sized view writes
`.extern sym, 4` (file-wide `$gp`), an unsized one `la` for a
read-modify-write, and a label with an offset (`"D_800B8100+4"`) writes an
`.extern` line the assembler rejects.
The two functions were in different files (`docs/toolchain.md`, "`$gp` only at
offset zero of an external"); a tentative definition in the unit (`int
D_800B8104;`) does not link. With the two names dropped from the `.extern`
lines the draft is 4 words off.

**Examples.** `func_8008C2F0` (dat00/70DCC).

## <a id="gp-offset-name"></a>A `$gp` symbol at an offset needs its own name

**Change it.** `func_80095C14` matches with `D_800B81BC` and `D_800B81BE`
declared as two `unsigned short` scalars, but the split names only
`D_800B81BC` (retail `%gp_rel(D_800B81BC + 0x2)`), so the link needs
`D_800B81BE` added to the symbol file and a new split.

## <a id="volatile"></a>Which globals are volatile

**Seen.** A value re-read right after being stored or tested; a halfword loaded
unsigned and then sign-extended by hand (`lhu; sll 16; sra 16`) rather than
with a signed load; an argument register set unexpectedly early before a call;
a branch delay slot filled with a load that no statement order explains; a
load whose value nobody uses.

**Why.** A volatile access is never cse'd, hoisted or folded into `lh`, and a
volatile store is a scheduling barrier and never goes in a delay slot. Most of
libgpu's, libspu's and libcd's globals were written `volatile` in Sony's
source, and a store or load that retail keeps in place (not hoisted, not sunk,
not cse'd with a nearby read) is usually one: libgpu's queue (`_qin`, the
entries, the last-run func/param/cbdata), libspu's request words and masks
(`SpuSetKey`), the CD read state (`sectsize`, `ltime`). A volatile *array*
element 0 is reached as `la` + `0(reg)`; a volatile *scalar* as `lui` + `%lo`.
GPU, timer or DMA register pointers compared signed (`(s0 ^ *p) >= 0` in
`VSync`) are `volatile int *`, not `unsigned`; libgpu's `get_alarm` reads
`D_801DCEFC` as a volatile array. `x++` (and `++x`, `--x`) on a volatile reads
it again after the store even when the value is unused; `x += 1` and `x = x -
1` do not. A dead volatile read in one arm (retail's `lhu v0, 0(a0)` never used)
is `else (void)hdr[0];`, which also makes the pointer reload at the join.

**Change it.** Search, do not guess: write the candidate with each global on
its own `extern` line, none marked, and run `tools/volsearch.py candidate.c
0x801CDDE8 112 -G 8`; it tries marking subsets volatile, smallest first, and
reports the first that matches. It tests the given variables on top of any
`volatile` already in the candidate, so start from a candidate without trial
qualifiers. Write a volatile decrement as `x = x - 1`: with `x--`
`volsearch.py` finds no match at all. Mind that a qualifier applies to every
name in a declaration (`extern volatile int a, b, c;`): declare one per line.

Volatility is per variable, not per unit, and belongs to the unit's
declaration:
- In the CD-ROM loader nine variables are volatile and their neighbours are
  not; making three neighbours volatile breaks a function that otherwise
  matches. Prefer one set that every function in the unit agrees with.
- A global that only one function needs volatile is probably not volatile:
  `tools/integrate.py` puts the declaration in the program's header, where it
  changes every other reader (making `D_801ECF30` and `D_801ECF34` volatile for
  `StGetNext` broke `StFreeRing` and `StCdInterrupt`). A cast at the use,
  `*(volatile int *)&D_801ECF30`, is not the same thing: it takes the address
  into a register first. Look for the other cause first
  ([alias.md](alias.md#plain-store-holds-load)).
- A `volatile` can be wrong without breaking anything yet: `D_800B7AD0` and
  `D_800B7AD4` were made volatile for `func_80072380`, which matches without
  it, and `func_800724D8`, which reads `D_800B7AD4` twice with one load, could
  not match with it. When a draft's only difference is a reload of a volatile
  global, take the `volatile` off in the header and rebuild: if the build stays
  identical, the qualifier was never needed.
- A local volatile read at one use is sometimes right: retail's `li v0,1; lw
  v0,G` for `G == 1` (where the build loaded first) is `*(volatile int *)&G ==
  1` in the one place it occurs; the global stays non-volatile
  (`func_8009D22C`). `func_8008BD88` needed the `D_800B7EBC` store and the
  `D_800B7EFC` load after it as volatile casts to keep the load below the
  store; either alone, or a `do { } while (0)` between them, did not.
- A function that takes the variable's address (`p = &X; ... *p`) reads it once
  per access either way; what breaks is the `-Werror` qualifier check. Keep the
  variable volatile and declare the pointer `volatile T *`: the CD-ROM status
  bytes `D_801DD29C..E` (dat00 `D_800B55B8..A`, dat01 `D_80181024..6`) are
  volatile for the reset function (`CD_flush`) and the interrupt loop
  (`callback`) reaches the second through a `volatile unsigned char *`. The
  first of the three is written as an array element (`D_801DD29C[0] = 2`,
  declared `[]`): as a scalar the reset is a word short. Fix the declaration in
  all three programs at once so `tools/twins.py --transplant` carries it.
- A store whose value is reloaded straight after means the store and the read
  came from separate statements or macros; a `volatile` store reproduces it for
  testing but is not the reading (`func_80061D14`). A dead store that survives
  only as `*(volatile int *)&D_800B8008 = ...` is a stand-in, to be read
  properly (`func_8006EB0C`).
- An argument register set unexpectedly early before a call can be a
  neighbouring global that is volatile; `D_801DEC84` was found by a load in a
  delay slot. A poll flag set by a callback is volatile, and so is its clear
  before the call (`func_8007B95C`). A store to a `volatile` global is a
  scheduling barrier, which can fix a delay slot. Volatile `++x;` re-reads
  (`D_80182A78` in `func_8016221C`).

*Earlier belief:* `D_800B82A0` and `D_800B8100` were volatile because retail
re-reads them after a store to another `$gp` word and in each loop iteration
(a local `#define V (*(volatile int *)&D_800B82A0)` gave the right code). They
are plain: the reload came from per-arm stores and from `D_800B82A0++` (the
volatile cast had moved the increment's scheduling). Check the plain form
again once the rest matches.

**Examples.** `StGetNext` (dat01/A7A4), `StCdInterrupt` (dat01/A7A4), `func_800724D8` (dat00/588E8), `CD_flush`,
`func_8009D22C` (dat00/70DCC), `func_8008BD88` (dat00/70DCC), `func_8008E4C0` (dat00/70DCC), `func_8007B95C` (dat00/62720).

## <a id="rodata"></a>Strings, literals and jump tables

**Why.** The compiler emits a literal into `.rdata` when the first function
that uses it is compiled, aligned to four bytes, and reuses it for later uses,
so literals come out in the order of the functions that first use them. A
file-scope `const char name[] = "..."` is emitted where it is defined. Each
jump table is aligned to 8 bytes from the start of its object's slice, so a
4-byte zero word just before a table is that padding. maspsx turns `.rdata`
into `.rodata`, which merges with the attached tables in source order.

**Change it.** While a unit's read-only data is assembly, reach it by name
(`extern char D_801CA930[];`): a literal would be emitted a second time. For
data still reached by name from an assembly function, use a file-scope `const
char name[] = "..."`. How units are cut by these rules is process: see "Two
jump tables, two units" and "Strings and other read-only data" in
`docs/workflow.md`.
