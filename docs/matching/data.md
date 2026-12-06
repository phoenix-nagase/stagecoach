# Data: declarations, `$gp`, volatile and read-only data

How a global is declared decides how every access to it compiles: through
`$gp` or `lui`, with its address cse'd into a register or not, reloaded or
not. Record layouts are best recovered with `tools/dataref.py --structs`,
which proposes typedefs for strided records and runs; for records the C
already reaches through raw offsets, `tools/structs.py` maps them and
rewrites them to fields ([workflow.md](../workflow.md#recovering-a-struct)).

## <a id="gp"></a>`$gp` or `lui`: what the assembler decides

**Seen.** A global reached with `lui`/`lw` where the build uses `$gp`, or the
reverse; or a global that one function reaches through `$gp` and another
through `lui`.

**Why.** ASPSX (and maspsx imitating it) uses `$gp` only for small data defined
or common in the same file, ignoring `.extern` sizes, and GNU as runs at `-G0`.
So a small variable declared as a common (`int x;`, no `extern`) is reached
through `$gp` in a `-G8` unit, and one declared `extern` with `lui`. An access
at `sym+N` into a small common is `lui` anyway (`docs/toolchain.md`, "Small
data and $gp").

**Change it.**
- A variable `-G8` code reaches through `$gp`: a common in the program's
  `variables.h` (`int D_800B8104;`), which `tools/integrate.py` keeps as one and
  turns a header's matching `extern` into.
- A global defined with an initialiser in one unit and read from others:
  `extern`, as a plain scalar (`extern char *game_state;`), not an array (an
  array reference keeps its address in a register, and a member access reloads
  after every store). If loads of other globals are scheduled above stores
  through it, it points to a struct: access fields as members
  ([alias.md](alias.md)).
- A field of a small struct or array: declare the object with its real type
  (`RECT title_wipe_rect;`, a common). A static in `.sbss` is the exception: retail
  reaches its fields through `$gp`, so declare those fields as separate scalar
  commons for now.
- A scalar global retail loads with `lui` every time (no address cse) is a
  plain `extern int`, including words of a `.bss` array that the C reaches as
  scalars; a `.bss` word read-modify-written through `lui`/`%lo` is a plain
  `extern int` (`D_800BC5BC`, `D_800BC5C0` in `msel_map_frame`). A volatile
  cast instead takes the address into a register (`brief_path_frame`).
- An array outside small data is declared as an array (`extern int
  dbg_menu_items[];`), not as one scalar per element; scalar globals retail reaches
  with `lui` are declared `extern int X[]` (unsized, so never a common).
- An 8-byte object whose first word goes through `$gp` and whose second goes
  through `lui` is an array of two (`debrief_bonus_ac[2]`); adjacent words all reached
  with `lui` are one unsized array. Three consecutive string pointers read in
  turn (`demo_end_strings`, `534`, `538`) are one array, `extern char *demo_end_strings[];`:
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

**Change it.** A pair whose first word is `$gp` and second `lui` is one
two-word common (`int D_800B8040[2];` in `variables.h`): element 1 is
`sym+4`, which is `lui`. A variable reached through `$gp` in one unit and with
`lui` in another is `extern` in `variables.h` and a common in the unit that
uses `$gp`, with a comment saying why (`D_800B8104` in `536B0.c`). Within one
function, use an asm-label view ([asm-label](#asm-label)).

*Earlier belief:* a symbol reached both ways in one unit needed an exception
list or a unit split (`msel_grid_init`); and `brief_info_frame` "matches only with
two globals sized, which breaks two other functions". Both were settled by the
asm-label view. Block-scope sized `extern`s for the pairs worked only while an
assembler patch honoured `.extern` sizes; they are file-scope commons now.

**Examples.** `msel_grid_init` (dat00/70DCC), `brief_info_frame` (dat00/70DCC).

## <a id="asm-label"></a>A per-function view through an asm label

**Why.** A block-scope `extern int cam_view_eye[2];` shares the RTL of the unit's
unsized file-scope declaration, so it changes nothing. A declaration with an
asm label is a separate symbol to cc1.

**Change it.** `extern int bd1f8[2] __asm__("cam_view_eye");` gives the sized
(`$gp`) access in that one function only; comment it as the one symbol seen
sized in one function and unsized elsewhere. A separate asm-label declaration
also keeps a store off a cached address: cse put `sw $0,0(la)` through the
address it later used for a copy; `extern int bd208[] __asm__("cam_view_at");`
for the store alone gives retail's `lui at; sw` and the later `la`.

An asm label cannot give `lui` for a symbol another function of the unit
reaches through `$gp` (`D_800B8104` in `demo_draw`): the unit's `.comm`
makes every bare access `$gp`, an unsized view gives `la` for a
read-modify-write. The two functions were in different files
(`docs/toolchain.md`, "`$gp` only at offset zero of an external"), and the
unit is split there. A tentative definition in a unit links now that maspsx
keeps commons as commons (`--use-comm-section`); before that it gave the unit
a private `.sbss` copy that the link discarded.

**Examples.** `brief_info_frame` (dat00/70DCC).

## <a id="gp-offset-name"></a>A `$gp` symbol at an offset needs its own name

**Change it.** `brief_path_step` matches with `D_800B81BC` and `D_800B81BE`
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
`gpu_last_func` as a volatile array. `x++` (and `++x`, `--x`) on a volatile reads
it again after the store even when the value is unused; `x += 1` and `x = x -
1` do not. So a store followed by a discarded read (`x = x + 1;
*(volatile int *)&x;`) is `x++;` (`cdld_vsync`). A dead volatile read in one arm (retail's `lhu v0, 0(a0)` never used)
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
- A `volatile` can be wrong without breaking anything yet: `title_cam_seg_len` and
  `title_cam_roll_path` were made volatile for `title_story_cam_init`, which matches without
  it, and `title_story_cam_step`, which reads `title_cam_roll_path` twice with one load, could
  not match with it. When a draft's only difference is a reload of a volatile
  global, take the `volatile` off in the header and rebuild: if the build stays
  identical, the qualifier was never needed.
- A local volatile read at one use is sometimes right: retail's `li v0,1; lw
  v0,G` for `G == 1` (where the build loaded first) is `*(volatile int *)&G ==
  1` in the one place it occurs; the global stays non-volatile
  (`dmgcost_frame`). `brief_menu_frame` once needed the `menu_page_step` store
  and the `brief_data` load after it as volatile casts to keep the load below
  the store; the store written in each arm of the `if`/`else` that chose its
  value (`menu_page_step = 2; else menu_page_step = 1;`, merged into one store
  by cross-jumping) ends the block at the join and needs neither.
- A flag that a completion callback sets is a volatile global in the header:
  `menu_load_done` (set by `menu_load_done_cb`) as `volatile int` let
  `debrief_frame` and `viewer_load_model` drop their casts with every release
  identical; retail's unfilled slot before its load in `debrief_frame` is the
  volatile read.
- A function that takes the variable's address (`p = &X; ... *p`) reads it once
  per access either way; what breaks is the `-Werror` qualifier check. Keep the
  variable volatile and declare the pointer `volatile T *`: the CD-ROM status
  bytes `cd_intr_status..E` (dat00 `cd_intr_status..A`, dat01 `cd_intr_status..6`) are
  volatile for the reset function (`CD_flush`) and the interrupt loop
  (`callback`) reaches the second through a `volatile unsigned char *`. The
  first of the three is written as an array element (`cd_intr_status[0] = 2`,
  declared `[]`): as a scalar the reset is a word short. Fix the declaration in
  all three programs at once so `tools/twins.py --transplant` carries it.
- A store whose value is reloaded straight after means the store and the read
  came from separate statements or macros; a `volatile` store reproduces it for
  testing but is not the reading (`font_put_char`). A dead store that survives
  only as `*(volatile int *)&D_800B8008 = ...` is a stand-in, to be read
  properly (`title_init_slots`).
- An argument register set unexpectedly early before a call can be a
  neighbouring global that is volatile; `cdq_load_index` was found by a load in a
  delay slot. A poll flag set by a callback is volatile, and so is its clear
  before the call (`viewer_load`). A store to a `volatile` global is a
  scheduling barrier, which can fix a delay slot. Volatile `++x;` re-reads
  (`cdld_frames` in `cdld_vsync`).

*Earlier belief:* `D_800B82A0` and `win_count` were volatile because retail
re-reads them after a store to another `$gp` word and in each loop iteration
(a local `#define V (*(volatile int *)&D_800B82A0)` gave the right code). They
are plain: the reload came from per-arm stores and from `D_800B82A0++` (the
volatile cast had moved the increment's scheduling). Check the plain form
again once the rest matches.

**Examples.** `StGetNext` (dat01/libcd), `StCdInterrupt` (dat01/libcd), `title_story_cam_step` (dat00/title_screens), `CD_flush`,
`dmgcost_frame` (dat00/70DCC), `brief_menu_frame` (dat00/70DCC), `sup_draw_aircraft` (dat00/70DCC), `viewer_load` (dat00/62720).

A counter retail re-reads right after storing it (`lw; addiu; sw; lw`) on a
variable that is already `volatile`: write `x++;` or `x--;`. The statement's
value is read back from the volatile, which `x = x + 1;` does not do; no
discarded `*(volatile int *)&x;` or `(void)x;` after it is needed
(`cdld_vsync`, `mov_watchdog_cb`). A flag a callback sets and the main line
polls (`sys_exec_load_done`) is declared `volatile` at its definition rather
than cast at one store. Before keeping a `volatile` cast, compile without it:
several were left from drafts made before the headers had the variable's
type (`ai_update`'s frame counter read, `title_frame`'s buffer flip, where
`v0 = disp_buf; ...; v0 ^= 1; disp_buf = v0;` keeps the load unraised
instead).

## <a id="define"></a>Defining an object: where the compiler puts it

**Why.** cc1 emits initialised objects in the order they are defined, into
`.data` (or `.sdata` in a `-G8` unit when the object is 8 bytes or less),
including one initialised to zero. An array, struct or union starts on a word
boundary whatever its element type (the MIPS port's `DATA_ALIGNMENT`); a
scalar starts on a multiple of its size. Defining a small variable in a `-G8`
unit makes every access to it in that unit `$gp`-relative.

**Change it.** When moving a unit's data into C
([workflow.md](../workflow.md#moving-data-into-c)): a symbol at an odd address
can only be a `char` scalar or an address inside the object before it; zeros
between two objects that the second's alignment does not explain belong to the
first (it is wider than declared); an array declared for one element so that
its address is taken (`volatile int gpu_last_func[]`) is defined with the size
the next symbol leaves. `(table + 1)[c]` compiles as the access to a symbol
one byte into the table did (`D_8016F971[c]` in dat01's `prnt`), so an
address inside an object needs no symbol of its own.

<a id="unsized-small"></a>**A small array in `.data`, reached with `lui`, in
a `-G8` unit** is an array defined without its size and with a brace list:
`char rows[] = { 0, 1, 2, 6 };`, `char *names[] = { "ON", "OFF" };`. cc1
decides whether an object is small data when it first sees the declarator,
and an array with no size has none yet: it goes to `.data` and every access
in the unit is absolute, whatever size the initialiser gives it. With the
size written (`char rows[4] = ...`), or declared with a size earlier in the
unit or a header, the same object goes to `.sdata` and is reached through
`$gp`. A string initialiser completes the type before that decision
(`char s[] = "abcdef";` is in `.sdata`), so a short run of characters that
retail has in `.data` was written as a brace list, without a terminator.
The zeros after a list that does not fill a word are the next object's
alignment. Only a scalar or a struct of 8 bytes or less in `.data` still
needs a section attribute (`FAKE(section)`); such an object is probably part
of a larger one in the original.

## <a id="rodata"></a>Strings, literals and jump tables

**Why.** The compiler emits a literal into `.rdata` when the first function
that uses it is compiled, aligned to four bytes, and reuses it for later uses,
so literals come out in the order of the functions that first use them. A
file-scope `const char name[] = "..."` is emitted where it is defined. Each
jump table is aligned to 8 bytes from the start of its object's slice, so a
4-byte zero word just before a table is that padding. maspsx turns `.rdata`
into `.rodata`, which merges with the attached tables in source order.

Under `-G` the function bodies are deferred to the end of the compiler's
output and each jump table goes with its body, so a `-G8` unit's tables come
after all its literals and constants whatever the order of the functions
(`tools/ungpopt.py` keeps that when it puts the bodies back).

**Change it.** While a unit's read-only data is assembly, reach it by name
(`extern char D_801CA930[];`): a literal would be emitted a second time. For
data still reached by name from an assembly function, use a file-scope `const
char name[] = "..."`. How units are cut by these rules is process: see "Two
jump tables, two units" and "Strings and other read-only data" in
`docs/workflow.md`.
