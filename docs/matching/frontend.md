# Front end: how the C is written

What the parser, `fold` and RTL expansion make of an expression is fixed
before any optimisation pass runs: operand order, which constant is folded
where, whether a multiply stays a `mult`, how a switch is lowered, how wide a
load is, what a call's prototype implies. Differences here show as the right
instructions with operands in another order, a missing or extra extension, a
`mult` against shifts, or a different compare tree. They are cheap to fix and
should be ruled out before reading the allocator's dumps.

## <a id="add-order"></a>Operand order of an address add

**Seen.** `addu v0,a0,v0` where retail has `addu v0,v0,a0` (or the reverse);
an `addiu` folded into a displacement, or kept apart.

**Why.** `ptr + int` always puts the pointer first (`pointer_int_sum`),
whichever way the source writes it, and `&base[idx]`, `idx * 4 + base` with a
pointer `base` do the same; local-alloc then ties the sum to the base's
register. Integer arithmetic keeps the written order: `(T *)(k + (int)p)` puts
`k` first, unless the target is the variable in the second operand, in which
case `expand_binop` swaps them.
The pointer-first order holds for a sum that is a value. A sum written
inside the dereference, `*(int *)(G + n * 88 + 0x2C)` (also with a struct
type, `((S *)G)[n].f`), is expanded as an address and comes out product
first (`addu v0,v0,v1`, the sum in the product's register); `q = G + n * 88;`
then `*(int *)(q + 0x2C)` gives `addu v1,v1,v0` in the base's register
(`func_8005A6B0`).

**Change it.** For index first, compute in integers and cast: `(int *)(idx * 4
+ (int)base)`, `(char *)(o + (int)base)`, `*(int *)(i + (int)G)`, `(char *)(i *
0x84 + (int)G)`, `(u8 *)(n * 0x6A8 + (int)base)`, `D_800B7E14 * 4 + (int)p`,
`off + (int)G`, `(i << 2) + (int)base`, or scratchpad bases declared `int`. Use
a fresh variable as the target. `(n + i)[k]` and `n[k + i]` give the two orders
of an `addu`; `t0 + (int)D_800B828C` and `(char *)D_800B828C + t0` differ in
which comes first. `o + (k << 3)` put the base first where `o + k * 8` gave
`addu v0,v0,base`. Write the index first and add the offset to the pointer,
`((u8 *)p + i)[0x20]` or `(char *)base + i + off`, not `((u8 *)p)[i + 0x20]`. An
`addiu` kept apart from the displacement is `q = (u8 *)(k + (int)base + C);
q[j] = ...`; `base[k + j + C]` folds the constant into the displacement. A
chain `p->f = (int)p + p->f` is written in ascending offset order, and `+=`
gives the wrong order. For base first: `b + idx` on a struct pointer (`S58 *e =
b + k; b += e->f[1];`), a record reached as a struct (`p->thr[i]`) instead of
`p[0xF + i]`, `ub = base + idx * 28; ub[0x11]` (the single expression adds the
index first). `y = b->w + a->w` (not `a->w + b->w`) for an `addu` operand
order; `(char *)g + (c << 3)`. Macros `B(o) = *(T *)((char *)D_800B863C + o)`
with no parentheses around `o` add `base + a3 + 0x20` in retail's order
(`W((c * 4) + 0x1C0)` when the index comes first). `&((short *)base)[idx +
0xE8]` computes `idx*2 + 0x1D0` before adding the base and keeps a later `q++`
as an `addiu`; `(idx << 1) + base + 0x1D0` folds the offsets into the loads
(`func_8007F328`). `base[-51] = x` with `base` a symbol address folds to an
absolute store; `pp = base - 51; pp[0] = x;` keeps retail's `sw v0,-204(s3)`.

Two globals loaded before the first add: write `tA = (int)filetab_count; tB = (int)filetab_entries;` as ints and then `*(int *)(i + tA)`; the index-first `addu` and the paired loads follow (`filetab_read`).

**Examples.** `func_8009C1E8` (dat00/70DCC), `func_8009B8BC` (dat00/70DCC), `func_80029780` (dat00/3F24, still assembly),
`func_800266B4` (dat00/3F24), `func_8008682C` (dat00/6B530), `filetab_read` (dat01/1CA4), `func_80070C38` (dat00/588E8),
`func_800659DC` (dat00/4D834), `func_80035428` (dat00/1CEC8), `func_80076FE0` (dat00/5BD60), `func_8005AC88` (dat00/41B2C),
`func_8005CABC` (dat00/441E4), `func_8004AF00` (dat00/3296C), `func_8007F548` (dat00/62720), `func_80036190` (dat00/1DF40),
`func_8009AF30` (dat00/70DCC).

## <a id="reassociation"></a>fold moves constants between operands

**Seen.** A constant added to the other operand (`(x + 0x50) + s` for `x + (s
+ 0x50)`), `a - (p->x + 2)` for `(a - 2) - p->x`, `(lim - C) - v` for `lim -
(v + C)`.

**Why.** fold reassociates sums with constants, and pulls constants out of
inner sums (`k + (A + 0xB4)` becomes the giv `k + 0xB4` plus `A`); `x + (w + 2)`
becomes `(x + 2) + w` when `x + 2` is already available.

**Change it.** Hold the inner sum in a single-set block temporary: `{ int y =
g->yo + 0xDD; ... (y + D_800B7994) << 16 ... }`; `off = A + 0xB4;` then `k +
off`; `int d = (t >> 1) - 0xA0; x = v - d;`, `e = v - d - 1; x = e + t;`; for
each `a - 2`, its own block-local temporary (`q = px - 2; D = q - p->x; r = py -
8; D2 = r - p->y`; one temporary reused for both, or a function-level one, took
another register; the same for `y - (q - 0x44)`). `k = 0x1F4000; x = lim - (v
+ k);` keeps the addition (with the constant written in the expression, or via
a local reused in the other branch, it is reassociated). `(a + b - 1) - q` is
`j = a + b; j -= 1; j -= q;`. `negu a0,dx` then `addu x,a0` (not `subu`) is
`ndx = -dx; ... x + ndx` (`func_800424F0`). For `x + (w + 2)` (`func_80063CA0`) a comma-expression
local took a register of its own; the function matched later through its
`int` return, and no plain form for the grouping is recorded.

The written order comes out reversed for a constant inside a difference:
`x - (off - 8)` compiles to `(x + 8) - off` and `x + 8 - off` to `x - (off -
8)` (`addiu v0,off,-8; subu v0,x,v0`); `n - (i - 0x5D)` gives `(n + 0x5D) -
i` (`func_8003B700`, draft).

**Examples.** `func_80035F74` (dat00/1DF40), `func_8002604C` (dat00/3F24), `func_8008682C` (dat00/6B530),
`func_8003EDB4` (dat00/228B0), `func_80054988` (dat00/38640), `func_8003E6BC` (dat00/228B0).

## <a id="split-statements"></a>One statement or two

**Seen.** A product, quotient or masked value in a fresh register where retail
keeps it in one; a `mult` where the build has shifts.

**Why.** Each statement's result is assigned to its variable; an expression's
intermediate is a fresh temporary. A constant multiplier written in the
expression is turned into shifts; one in a variable stays a `mult`.

**Change it.**
- `x = a * b; x /= K;` keeps product and quotient in one register; `s = a *
  100; if (s < 0) s += 0xFFF; s >>= 12;` does the same for a signed shift.
  `x += 0x80000; x >>= 12;` keeps `x` in place where `x = (x + 0x80000) >> 12`
  uses a temporary. `x = g; x <<= 3; x &= 0xFFF;` kept load, shift and mask in
  one register where `x = g * 8 & 0xFFF` did not. `u = q[i]; u += 0x800;` for
  a value loaded and added in place (`u = q[i] + 0x800` took a separate load
  temporary). `b = 0; if (...) b = ...; k = b;` reusing a variable that was
  dead by then (`func_8004E680`). `x = x / 8192; return 15 - x;` keeps the
  quotient in a fresh register (`func_801D0958`).
- The reverse: `a = b / 4` as one expression fixed a register
  (`func_8004F788`), and `f = fine + off * 1536 / range` as one statement
  instead of two moved the result into retail's register (`_spu_pitch2note`);
  `f = x; f &= ~0x30; f |= 0x20; reg = f` gave a read-modify-write register.
- A real `mult` with the product in the variable's register: `a = -3000; a *=
  expr; a >>= 12; a -= 3000;` (`func_8005751C`); `d = -3000; d = q * d; d >>=
  12; d -= 3000;` (`func_800573E8`); `a = -3000 * expr` becomes shifts. A
  multiplier in a block-local variable: `int m = 0x480;` and `x * m`
  (`func_800274A4`).
- `x * 6` written as `x * 4 + x * 2` is retail's `sll 2; sll 1; addu` (the
  constant gives `(x*3)*2`). `<< 4` and `* 16` schedule differently: the shift
  is expanded at once, the multiply later (`_spu_note2pitch`'s index matched
  only as `((s_q % 12) << 4) + s_f`).
- Retail's `x * 0x2AAAAAAB` followed by `sra 1` is a division by 12. A
  division by 15 comes out with `mfhi` only when the product is cast to `int`
  first.
- `w *= 10; w += c - '0';` gives retail's `(w * 10 - 48) + c`; `w * 10 + (c -
  '0')` gives `addiu -48` then `addu`, and without the parentheses the order
  flips.

**Examples.** `func_8004DA70` (dat00/3296C), `func_8009D22C` (dat00/70DCC), `func_8005C718` (dat00/441E4),
`func_8005751C` (dat00/38640), `func_800573E8` (dat00/38640), `func_800274A4` (dat00/3F24), `func_8004E680` (dat00/35F98).

## <a id="bit-tests"></a>Bit tests and booleans

**Seen.** `srav; andi` where retail has `sllv; and`; `beqz` where retail has
`bne v0,s5` against a hoisted 1; `negu/andi` for a multiply by a boolean.

**Why.** fold rewrites bit tests before RTL: `x & (1 << i)` becomes `(x >> i) &
1`, `((w >> 17) & 1) == 1` becomes a plain bit test, `return (x & 4) != 0`
becomes `srl/andi 1`, `x * 240` of a boolean becomes `negu/andi`, and
`(w & ~0x1000) & ~0x2000` one constant.

**Change it.** Put the intermediate in a variable first: `m = 1 << i; if (x &
m)` or `{ int b = 1 << j; if (x & b) ... }`; `f = (w >> 17) & 1; if (f == 1)`;
`id = rectid == 0; ... id * 240`; `m = w & ~0x1000; q[0x13] = m & ~0x2000;`
(keeps both `li`/`and` pairs). `*(int *)(p + 0x4C) &= ~0x1000; *(int *)(p +
0x4C) &= ~0x2000;` gives one load, two `and`s and one store with the word in
`v0`; reading it into a local first swaps the registers. A boolean computed
into its own temporary: `t = pad0 ? h < 0x121 : h < 0x101; if (!t)` gives one
test after `slti` in a delay slot (`PutDispEnv`); `t = v >> 6; t += (v &
0x3F) != 0;` gives `sltu` where the single expression gives a conditional add
(`_spu_t`). `k = 0; if (m & 0xF0) k++;` gives `andi v0; sltu a0,zero,v0`; `k =
(m & 0xF0) != 0` ties the temporary to `k`. A digit test computed apart from
the digit value (`addiu v0,v1,-48; sltiu v0,v0,10` and again `addiu
s2,v1,-48`) is `c >= '0' && c <= '9'`: fold's range test is not cse'd with `c -
'0'`, while `(u32)(c - '0') < 10` is.

`(a1 >= 0xF) << 4` written inline became a branch; through a local it gives retail's `slti/xori/sll` (`func_80073458`).

**Examples.** `func_80052498` (dat00/38640), `func_8009A188` (dat00/70DCC),
`func_80099B2C` (dat00/70DCC), `func_800716DC` (dat00/588E8), `func_80070540` (dat00/55B4C), `func_80060F3C` (dat00/47220).

## <a id="or-chains"></a>Constants in OR chains

**Change it.** A lone `lui` in a branch delay slot is the high half of a
constant OR'd with flags: write `0xE6000000 | flags`, constant first. `lo |
hi` and `hi | lo` differ in register assignment, not only in order. `(a &
0xF0000) | 0x500 | (b & 0x3F)` and `((a & 0xF0000) | ((b & 0x3F) | 0x500))`
both give `ori` on the second operand, but only the first puts the mask in `a0`
and the fields in retail's `v1`/`v0`. `1 | a << 8 | b << 16 | c << 24` gave
retail's `(a | (b | 1)) | c`; the other orders put the `ori` on another
register. `_clr`'s mode word is `0xE1000000 | (*stat & 0x7FF) | ((color >> 31)
<< 10)` in that order. `m = D_X = D_X | m` gives `or`, `move`, `sw`
(`func_8005DE84`). A draw-area word comes out as retail's `x | 0xE3000000` then `| (y << 10)`
only when written `0xE3000000 | (y << 10) | x`; `(y << 10) | (x |
0xE3000000)` is reassociated to `((y << 10) | 0xE3000000) | x`
(`func_8003B700`, draft: 1 word of size and about 100 aligned lines).

**Examples.** `func_80032B00` (dat00/19078), `func_8005DE84` (dat00/441E4), `_clr`.

## <a id="compare-order"></a>A compare's operand order picks the load order

**Change it.** `s2[9] > D_X` loads the field first, `D_X < s2[9]` the global
first. Likewise `Z0 > Z1` against `Z1 < Z0` decides the load order of two
depths, and `TBL[SCR(0x3C0)] > SCR(0x3E0)` (table first) gave retail's
register order where `SCR(0x3E0) < TBL[...]` did not.

## <a id="abs"></a>`abs()` is a builtin with its own shape

**Seen.** One word differing at a `negu`; `bgez r, 1f; nop; negu r, r` or
`bgez r, 1f; move d, r; negu d, d`.

**Why.** cc1 runs without `-fno-builtin`, and `abs(x)` (declared in
`dat00/functions.h`) is one instruction pattern to the delay-slot pass. `if (x
< 0) x = -x;` and `x < 0 ? -x : x` are an ordinary branch whose slot is filled
from what follows, and give `subu t,$0,x` / `negu d, r`. An `ABS()` ternary
macro gives a branchy form that evaluates the expression twice. Whether `abs`
comes out in place (`bgez; nop; negu`) or as a copy (`move v0,a1; bgez a1; negu
v0`) depends on its operand: a function-level variable shared by several cases
(a global pseudo) gives the copy, a block-local one the in-place form.

**Change it.** Use `abs()`, in the expression where retail uses it: `abs(expr)
>> 10` in one expression when retail negates in one register and shifts into
another; `if (abs(work[0]) >= 0xAB) continue;` inside the compare (through a
temporary, or `if (t < 0) t = -t`, adds a move and lets the scheduler fill the
`bgez` slot); `z = 0x200 - (abs(a + 0x3A98000) >> 16)`; `abs(v) < a3 / 16 + 1`
written in both compares rather than through a `lim` local. `t < 0 || t >
lim` as the second of three tests is `abs` followed by a compare also checked
for the INT_MIN case. Where both arms negate in place (`addiu v0,a0,-K`), write
`ABS(K - t)` separately in each arm.

`move t6,a2; bgez t6; move a2,t6; negu a2,a2` (the parameter copied away,
then rebuilt in its own register) is the parameter reassigned with its
magnitude after its sign was saved: `sgn = num; num = abs(num);`, with `sgn`
tested later. A separate variable for the magnitude leaves the parameter in
`a2` (`func_80036F04`).

**Examples.** `func_8005B5C4` (dat00/41B2C), `cdvol_fade` (dat00/4FDA8), `func_8005A39C` (dat00/41B2C),
`func_8005AE78` (dat00/41B2C), `func_8005B3B4` (dat00/41B2C), `func_8005B670` (dat00/41B2C), `func_80059DE4` (dat00/41B2C),
`func_8004AF00` (dat00/3296C), `func_80069CC4` (dat00/51B54), `func_8004FDC4` (dat00/35F98), `func_80055324` (dat00/38640),
`func_8004E680` (dat00/35F98), `func_80042D9C` (dat00/2A064).

## <a id="widths"></a>Narrow types: `short`, `char` and the extensions

**Seen.** A sign or zero extension dropped or added; `lhu` where retail has
`lh`; an extra `move` before a halfword store; `andi 0xff` against `sltu`.

**Change it.**
- Parameters that are only stored with `sh`: `p->x0 = x` with `int x` gave a
  `move v0,a2` per stored parameter; the parameters are `short` (callers
  unchanged) (`func_800809E0`). An `unsigned short` parameter keeps the argument
  registers in place where an `int` cast at the call copies them
  (`func_80037204`). Short locals for values only stored with `sh`
  (`func_8003203C`).
- A halfword loaded with `lh` and stored narrow comes out as `lh` only when
  read into an `int` local first; otherwise `lhu`. A `short` local loaded from a
  `u16` gives `lhu`; `int y = *(s16 *)&G` gives `lh` (`func_8003F50C`). `(*(short
  *)(h + 6) & 0x3F)` is narrowed to `lhu; andi; sll; sra`; `int t = *(short *)(h
  + 6); t & 0x3F` gives retail's `lh; andi`.
- `lhu; ...; andi rX,rY,0xFFFF` on a read through a `volatile unsigned short *` is the read assigned to an `int` local: a volatile MEM is copied to a register before it is widened, and combine does not merge volatile references. An `unsigned short` local gives the bare `lhu` (`setIntr`'s `mask = *I_MASK`).
- Assigning into a `short` local (`w2 = w + w / 4`) gives the sign-extending
  shape; declaring the other operands `short` too does not. A clamp that keeps
  two copies of a value in registers can come from `short` locals
  (`cdvol_mute`).
- `sll v0,v0,16; sra v0,v0,12` before a halfword store of a `short` local
  times 16 is `G = r[0] * 16;`: the front end narrows `G = r[0] << 4` to a
  halfword shift (`sll v0,v0,4`, no extension), but not the multiply
  (`func_800436D8`, draft).
- `mflo v0; nop; move t0,v0` is a quotient stored in a `short` local,
  sign-extended only where used (an `int` gave `mflo t0`). Coordinates retail
  sign-extends at every use are `short` locals; one retail increments without
  re-extending (`addiu t2,t2,1`) is an `int` with an explicit `x = (short)x`.
  `addiu v0,x,0xA0; addu x,v0,zero; sll/sra v0` before each range test is a
  `short` local assigned an `int` sum (`func_80070258`; a separate `int b = q
  >> 16;` base kept the extra copies). An `int` used as `(short)` only in one
  branch is an `int` local with `(short)y` at the second use; a `short` local is
  extended at the assignment and lets loop.c reduce `y << 16`.
- `int` copies of a `short` give the `sra`/`move`/`move` sequence. `short lo =
  t[0]` gave retail's `move t1,v1` copy of an `lbu` (the store uses the load,
  the compare the copy), `u8 lo` gave `andi 0xff`, `int lo` a single register
  (`func_8005F430`).
- `blez` on a byte: `if ((int)a[4] > 0)` tests against zero with `beq` because
  the byte is unsigned; `int n = a[4]; if (n > 0)` gives `blez`. A comparison
  against a byte global matched only with the byte widened into an `int` local
  first (`func_8005CF6C`). The low byte of an `int` global read as `*(unsigned
  char *)&D_800B84E0` into an `int` gives `lbu` and a signed compare, where an
  `unsigned char` local gave `sltu`. `unsigned char idx = type;` gives `move
  s2,a0; andi v1,s2,0xff` where an `int` copy was merged into `type`
  (`func_80099B2C`).
- `signed char d[2]` for retail's `sll 24; sra 24` of a byte read back from the
  stack (`func_80163EB8`).
- `int` colour components read from `u8` tables and stored into two prims
  become `(subreg:QI)` copies, long-lived and shared by cse; `unsigned char r,
  g, b` avoids them (`func_80090D58`).
- A signed `slt` loop test against `sltu`: compare through `(int)` casts
  (`(int)p < (int)q + 12`).
- `G = G + K` on a halfword global reads it once and copies it: retail's `lh
  v0; move v1,v0; slti v0,v0,..` for a clamped add is `if (G < 0x800) G = G +
  0x80;` with no local (`func_80078700`; the `t = G` local was the difference).

- `short` locals are HImode pseudos, not promoted: `x0 = x` with `int x`,
  `short x0` is a plain `move`, and the extension comes at each `int` use of
  the short. A quad whose build ties the first corner to the computed value
  (`subu a0; ...; addu a1,a0,v0`, stores grouped x then y) where retail has
  `subu a1; move a2,a1; ...; addu a1,a1,v0` and the stores in corner order
  wants `int x, y, x1, y2; short x0, y0;` with `x0 = x; y0 = y; x1 = x + w;
  y2 = y + h;` and the eight stores from `x0, y0, x1, y2`
  (`func_8003671C`, dat00/1DF40: this also put a product in `t3`, spilled
  two others and the counter, and gave retail's frame).

## <a id="prototypes"></a>The prototype is part of the caller's code

**Seen.** An extra `andi 0xFF` after calls; a delay slot or register changed
around a call; a stray `lw a3` or `li a0` before a `jal`; a frame 16 bytes
larger around a struct-returning call.

**Why.** After a call to a function declared `void` the compiler treats `$v0`
differently from after one declared `int`, and that moves where the caller's
own values go, even when the caller ignores the value. A callee declared to
return `unsigned char`/`unsigned short` makes every caller mask the result.
The number and types of parameters decide argument setup.

**Change it.**
- A value that crosses a call in `a2` or `a3` (loaded straight into it, saved
  to a caller-save slot in the `jal`'s delay slot, reloaded after) is not an
  argument: a pseudo cannot take an argument register that is set while it is
  live, so the call passes fewer arguments than that. `func_80029780` was
  parked with `func_80028904(h + 0x1A, h + 0x20, w, hh)`; the call has two
  arguments (the callee, defined without a prototype, reads none) and `w`/`hh`
  simply got the first free call-clobbered registers. Check the callee's body
  before believing a draft's argument count.
- Declare a callee with the return type it has, not `void` because no caller
  uses the value. `timeout` (dat01) was parked with its `return 0` set too late
  because `printf` was declared `void`; it returns `int` (Sony's old-style
  definition has no return type), and with `int printf()` `timeout` matches
  while every other caller is unchanged. `_spu_init` matched only once
  `_spu_writeByIO` was declared `int` as in dat01. If any caller uses `$v0`
  after a call, the callee returns a value, even when a `void` version compiles
  to the same bytes. `int f(void) { return G = g(); }` and `void f(void) { G =
  g(); }` compile to the same code, so a definition can be corrected freely
  (`func_8007B1EC` was written `void`, `func_80089044` returns its value).
- Do not apply this by rule. Declaring `ResetRCnt` `void` to `int` changed none
  of dat00's callers; giving all 14 assembly functions in dat00 that
  `tools/ghidra.py dat00 --check-protos` lists an `int` return changed no
  converted caller and moved no parked draft, and for a game function `$v0` set
  at the exit can be a leftover. Only `RotMatrixX`, `TransposeMatrix` and
  `SetMulRotMatrix` (documented to return their matrix) were changed. Check with
  `make`.
- If the callers in retail do not mask a narrow result, the callee returns
  `int` (`GetGraphType`; `CheckCallback` and `CdMode` return `int` because
  their results are compared unmasked). A changed return type whose callers use
  the result unmasked against a narrower definition (`SetIntrMask`: defined
  `unsigned short`, used as `int` in dat01's 5CDC) needs a declaration of its
  own in that unit.
- Parameter types from the published prototype: `CdControlB(u_char com, u_char
  *param, u_char *result)` matched at once, where with `int com` no declaration
  order (840 tried) gave retail's saved registers.
- Argument count from the callee and its other callers. `func_80062F04` and
  `func_8005EEAC` were written `(int pad)` passing the argument through to
  `SpuQuit` and `StopPAD`; their caller `func_80063A08` calls them with none:
  they are `(void)` wrappers. `func_80088DCC` built its mask twice because the
  draft passed it as a second argument to `func_8007F548`, which takes one.
  `func_80094FB8` takes no argument; the `li a0,1` in a branch's slot was the
  other arm's argument. A function declared `(int pad)` because a wrapper only
  passes its argument through may take more: `func_80058900` has four, which
  its wrapper's caller sets up. A callee that takes arguments it never touches
  (a pass-through) is called with the same parameters passed on. In
  `func_80053E40` the "second parameter copied to a2" was the third argument of
  `func_80050640(p, x, a)`, which every sibling passes.
- Call through a cast to pass what retail passes: a stray `lw a3` before the
  `jal` means one more argument than the prototype (`func_8005406C` passes
  `p->vz` to `func_8004B8E0`); `((void (*)(int *))func_8005ED0C)(q)` when retail
  passes `a0` to a `(void)` callee; `((int (*)(Actor *))func_8004A10C)(self)` to
  call a two-parameter function with one argument (the second register left as
  is). A prototype's extra argument also changes spans
  ([local-alloc.md](local-alloc.md#order)).
- A struct-returning callee declared with four parameters is called with five
  registers: the hidden result pointer is `a0`. Call it as `delta =
  func_800944A0(&prev, &cur, t, d)` with `VecS` locals; `*(VecS *)arr = f(..)`
  through a cast allocates a second temporary and a 16-byte larger frame
  (`func_80095C14`). A structure returned by value compiles from `VecI f(VecI
  *a, ...)` with a local result.
- A function that returns its new record: a `move v0,s1` copy of the record
  pointer with the last stores through `v0` is `return (int)p;` (retail callers
  ignore it) (`func_80031C9C`).
- A parameter that must be the right type: a quicksort's parameter has to be the
  `Triple **` itself; a `void *p` copied to a local swapped two entry `move`s
  (`func_801632D0`). A pointer argument used through a cast macro, not a typed
  copy: `func_800570E8` takes `void *` and matched only as `#define AP ((Actor
  *)arg)` with `AP->f` everywhere (through `Actor *p = arg;` the saved registers
  of `p` and a flag swapped). A typed copy of the parameter changes the
  prologue: `q = (ActorW *)p;` saved `s2` before `s0`; using `p` itself gave
  retail's order (`func_8004C5E4`).
- In a candidate, declare a callee the unit defines exactly as defined (`void
  *CdSearchFile(void *, unsigned char *)`); a candidate compiled against its
  own declarations can match in `trycc.py` and break in the unit.

**Examples.** `timeout`, `_spu_init`, `func_80063A08` (dat00/497F0), `func_80088DCC` (dat00/70DCC),
`func_80094FB8` (dat00/70DCC), `func_8005406C` (dat00/38640), `func_80095C14` (dat00/70DCC), `func_801CCD4C` (main/3610).

## <a id="entry-move"></a>An argument copied to another register at entry

**Seen.** A first instruction `move a1, a0`.

**Why.** Not something to fight with register tricks. Ordinary sources:
- The argument is passed on as the *second* argument of the first call, and
  the first argument is a constant: `r[0] = filetab_entry(1, arg);` is `move
  a1,a0` then `jal` with `li a0,1` in the delay slot (`func_80069B54`, the same C
  as its boot-module twin `func_801CFC00`).
- A `switch` on a field of the pointer argument: the switch value is loaded into
  `a0`, so the pointer moves to `a1` first. Written as an if-chain the same
  function is 8 bytes shorter and keeps the pointer in `a0` (`cdld_request_count`).
- The parameter reassigned while a copy carries the original
  ([global-alloc.md](global-alloc.md#param-in-place)).

A constant argument in a variable: `chcr = 0x11000000;` before the `if` that
chooses between `mem2mem` and `dma_execute` put the constant in `$t0` in the
branch's slot, as retail; as a literal it is built in `$v0` inside the call's
arm. Evaluation order of call arguments: GCC loads arguments last-first; where
retail loads them first-to-last, read them into locals in that order first
(`get_alarm`'s second `printf`). An offset like `b * 4 - 4` added to a pointer
argument is folded into the call; computing it in a statement of its own keeps
retail's order. An early local pointer to a stack pair (`q = v;` right after
the stores, `f(q, q + 4, ..)` at the call) made the address computed early and
moved three loads one register up (`func_80042D9C`).

**Examples.** `func_80069B54` (dat00/51B54), `cdld_request_count` (dat00/4FDA8), `func_80042D9C` (dat00/2A064).

## <a id="switch"></a>Switch lowering

**Seen.** A compare tree in another shape or order; a tree where retail has a
table, or the reverse.

**Why.** With fewer than 5 cases, or cases spread over more than 10 values per
case, `switch` is a compare tree, built by `balance_case_nodes` (in `stmt.c`).
It splits a list only with more than two nodes, at node `(n + 1) / 2` counting
from 1, so a two-case `switch` always comes out in ascending order (compare
with the first case, then the second), whatever the operand's type and the
written order: `switch (x) { case 0: case 1: }` tests 0 first; an if-chain tests
in written order. The cost table for character constants is not used when a
case value is a control character (1 to 31). The tree depends only on the case
values. The case blocks are laid out in source order, so the block after the
`bne 1` test is the `case 1:` written first. A switch on a signed `int` with
three or more cases splits its tests with `slt` range checks; on an `unsigned`
value it gives plain `beq` tests.

**Change it.**
- Retail comparing with the *larger* of two values first, then testing which
  side of it the operand is on, came from a switch with at least three cases.
  `0x801CE65C` compares with 1, then "greater than 1", then 0: a third case
  existed and its own comparison was optimised away (the operand's range is
  known to be small).
- Four cases 0..3 split at 1; retail's split at 2 (`beq 2; slti 3; beqz 0; beq 1 |
  beq 3`) was five cases, the fifth far away (`case 0xFF: default: return -1;`:
  5 nodes over 256 values is not a table, and its test, jumping where the
  fall-through goes, is deleted by jump) (`func_80074C2C`).
- An empty `case 2: break;` turns a two-case switch's `beqz`/`beq 1` into
  retail's `beq 1; slti <2; bnez` tree; two loader polls that looked like
  switches missing a case were ordinary switches with an empty `case 2: break;`,
  the cases written in ascending order and the fall-out return after the switch
  (writing `case 1` first lays the blocks out differently).
- A `switch` over cases 2 to 5 gives a compare tree, and adding `case 0` gives a
  jump table.
- `switch ((unsigned int)g)` gave retail's plain `beq` chain for a small switch
  on a signed global; the loader's state switches are `unsigned`.
- Two or three constant-case if-chains whose taken branch goes to the 0 case,
  then the 1 case, are `switch`es (`func_8005751C`, two two-case switches;
  `func_800708E8`, `default` last with case 0 ending `goto dflt`). A two-case
  `switch` fixed a layout that an `if` chain did not (`cdld_request_count`). A
  two-case `switch (p->st[0]) { case 0: ... break; case 1: ... break; }`
  followed by one `return 0;` gives `beqz; beq 1` and the shared return
  (`func_80052D58`, `func_80053B18`). `if (n != 1) { if (n == 0) A } else B`
  gives `beq n,1` to the later block then `bnez n` to the exit, where a
  `switch` tested 0 first.
- Reading a jump table splat attached: a last entry of `.word 0x00000000` is
  the padding before the next table, not a case. `sltiu v0, v1, 6` on the value
  itself with entry 0 going to the exit means an explicit `case 0: break;`; a
  switch without it subtracts 1 first.
- A `switch` with no `return` after it leaves `$v0` as it was on the default
  path, which is how some functions return a value from one.
- Four dense cases 0..3 without a table: a signed selector gives `beq ==1`,
  then `slt v0,x,2` to split off the upper half; an unsigned selector
  (`switch ((unsigned)G)`) gives the plain chain `==1, ==0, ==2, ==3` with the
  case bodies in source order (`func_800436D8`, draft).
- A sparse switch over a large value (`unpack_packet`'s TMD primitive word)
  gets GCC's balanced compare tree from the case values alone.

**Examples.** `func_80074C2C` (dat00/5BD60), `func_8005751C` (dat00/38640), `func_800708E8` (dat00/588E8),
`cdld_request_count` (dat01/1CA4), `func_80052D58` (dat00/38640), `func_80053B18` (dat00/38640), `unpack_packet`.

## <a id="call-args"></a>A memory argument is loaded after the stack arguments are stored

**Seen.** `sw t7,16(sp)` (a fifth argument) above `lw a3,120(v0)` and the jal,
with another argument in the delay slot, where retail has the load first and
the store in the delay slot.

**Why.** Outside a loop `expand_call` leaves a register argument that is a
memory read as a `MEM` until the hard registers are filled, after the stack
arguments are stored; the load then depends on the store and cannot rise
above it.

**Change it.** Read the value into a local before the call (`int rng =
G->f78; f(a, b, c, rng, side)`): the load precedes the store, nothing holds
the store and reorg puts it in the delay slot.

**Examples.** `func_800436D8` (dat00/2A064).

## <a id="switch-on-call"></a>The switch selector and where it is loaded

**Change it.** `i = 0; st = p->st[i]; switch (st)` loads the state into `a0`
next to the other entry loads; `switch (p->st[0])` or `st = p->st[0]` loads it
at the switch, a word longer (`func_800555D0`). A switch on a call result
(`top: ret = CdSearchFile(..); switch (ret) { case -1: puts(); goto cont; case
0: ...exit(0); }`) gives `move v1,v0; li v0,-1; beq`, where a `do` loop hoisted
`-1` into a saved register (`filetab_read`). `switch (CdSearchFile(..)) {
case -1: ...; case 0: ...; default: ... }` gave the `beq -1; beqz; j` dispatch
and let loop.c reduce the conditionally incremented index. A flag declared
without an initialiser can still show `li s0,1`: that is the switch's compare
constant (`func_800570E8`).

**Examples.** `func_800555D0` (dat00/38640), `filetab_read` (dat00/4FDA8), `func_800570E8` (dat00/38640).

## <a id="control-flow"></a>Conditions and branch layout

**Change it.**
- Else-first: when retail puts the decrement arm last, write the condition
  reversed (`if (x <= 0) { ... } else { x--; }`, `func_800543B8`); `if (c > 0)
  { x = c - 1; } else { body }` with retail's `bgtz` over the body is `if (c <=
  0) { body } else { x = c - 1; }` (`func_80059788`). `if (a1 >= 0) { .. } else
  { fail }` puts the fail block last; `if (a1 < 0)` emits it first
  (`func_8004AF00`). `else if (n > 0x10) A else B` put the arms in retail's
  order where `n < 0x11` did not (`func_800424F0`). When retail falls through to
  the `>=` arm, write `if (d >= c0)`.
- `if (A ? B : C)`: `beqz A, Ctest; B-test; beq .., body; j end; Ctest:` with one
  load of the global shared by A and C is a ternary condition, not `(A && B) ||
  C` (`func_8008B8D8`). A branch whose target skips a later, independent test
  means that test is nested inside the block. `if (lim > 0 ? np < lim - q : lim
  + q < np) return 0;` gives two compares (`func_8004D7E0`).
- Re-tests: retail branching on a saved compare result a second time is `else
  if (t < 0x18)` inside the outer `if (t < 0x18)` (`func_80080C38`).
- A value loaded before a branch, adjusted by a constant in each arm and stored
  after it is `x += cond ? 150 : -150;`; as an if/else, or `x = cond ? x + 150 :
  x - 150`, each arm loads for itself.
- `lim = mode ? 0 : -0x20000; if (lim < y)` gives `sltiu; negu; and`; the same
  ternary inside the condition becomes branches.
- A swap of two elements is `int t = a[i]; a[i] = a[j]; a[j] = t;`.
- `list[n] = it; <stores to the next item>; n++;` reproduces a counter whose
  increment retail stores after the next item's fields.
- A local assigned on only some paths (`if (a) hi = ...;`) reproduces retail
  code that leaves a register half-set (`SetDefDispEnv`); retail reading an
  uninitialised variable is reproduced by leaving it uninitialised on that path
  (`func_80057A24` draft).
- Dead code in retail stays: `if (p) f(p);` with `p` still 0 (`func_80069CC4`,
  keep it with a comment); `_dws`'s unused `flag = 0` kept past the wait loop; a
  dead volatile read `else (void)hdr[0];` ([data.md](data.md#volatile)).
- Draw order of calls: in `func_80053B18` the first `rand()` is called before the
  divisor is computed: `t = rand(); base = 0x8000 / d;`, then `x = (t / base) %
  d; half = d >> 1; x -= half;`.
- Small library forms: `CD_datasync`'s wait is `while (!cd_get_alarm()) { if
  (!busy) return 0; if (mode) return 1; } return -1;`.

## <a id="chained"></a>Chained assignments store the innermost target first

**Why.** In `a = b = c = v` the outer target is expanded first but the stores
are emitted innermost first: `c` is stored first.

**Change it.** Retail's `sh 0x4; sh 0x20` is `d->s20 = d->s4 = K`, not `d->s4 =
d->s20 = K`; in a run of such pairs each pair's order is its own. `q->f34 =
q->f38 = i * 2;` and `q->f3C = q->f44 = -i;` gave a last block's store order.
`b->h[i] = a->h[i] = r` for a store order after a `short r = v` copy;
`b->f |= a->f; a->f = b->f;` for the `or` in `b`'s register.

**Examples.** `func_80084E54` (dat00/6B530), `func_8009C1E8` (dat00/70DCC), `func_80028904` (dat00/3F24),
`func_80031C9C` (dat00/19078), `func_8007F548` (dat00/62720).

## <a id="bitfields"></a>Bitfields

**Seen.** A value computed before the word is read, an `lh` for a 9-bit field,
several field stores merged into one; `lw; ori; sw` on flags next to a byte
field.

**Change it.** Declare the record with bitfields instead of masks: the words at
`D_800B7A00` hand-written as `(w & 0x7FFFFFF) | (v << 27)` matched as a struct
of bitfields (`Rec7A00`). An entry word read twice (once per field) with the
loads scheduled before a volatile store is `struct { unsigned len : 28;
unsigned type : 3; }`; masks on an `unsigned int` put the second load after
the store. Word-wide `lw; ori; sw` on flags next to a byte field are 1-bit
bitfields; an 8-bit field compiles to `lbu`/`sb`; two bitfield sets become one
`ori 0x50` and one store only when the statements are adjacent. The SDK's
`addPrim` is bitfield code, which emits the 0xFFFFFF mask before 0xFF000000.

**Examples.** `func_8005C718` (dat00/441E4), `func_8005C1E4` (dat00/441E4, matched on the first compile
with the same struct).

## <a id="addprim"></a>Primitive links: use the SDK macros

**Seen.** The two mask constants of an ordering-table link in each other's
registers or hoisted in the other order; a tag address computed in another
place.

**Change it.** Use `addPrim`, `setaddr`/`getaddr` as shipped; hand-written `&
0xFF000000` / `& 0xFFFFFF` forms give the other mask order (`func_8006F990`).
An inline "set bits 0-23 of the word at X" sequence is libgpu's `addPrim`.
`addPrim(*(u32 **)(D_800B7E14 * 4 + D_800B8008 + 0x178) + K, (T *)p)` matched
`func_80072D20`, `func_80072BF4` and `func_800815A0`. `setaddr(prim,
getaddr(ot))` then `setaddr(ot, prim)` hoists the masks in retail's order; a
global counter increment written after the second `setaddr` lands between its
load and store. The last link in `func_80090660` is `setaddr(p, getaddr(ot));
setaddr(ot, D_800B7F50[idx]);`: the second `setaddr`'s operand is the same
expression, not `p`. Two `setaddr`/`getaddr` pairs on `*(u32 **)(D_800B7E14 * 4
+ D_800B8008 + 0x178)` written out twice (no local) reproduce retail's second
reload of the OT pointer (`func_80082984`). Without a tag pointer: retail
computes `addiu v0,p,0x78` just before the tag store, so write `(u32)(p +
0x78)` in the `*ot` update itself (a `tg` variable was hoisted). A global retail
loads before an addPrim's tag store is read before it in the source (`s5 = b +
0x1F4; cy = ...; cx = ...; addPrim(ot, s5); s5 += 0xC;`). Where retail re-reads
the ot pointer after the tag store, write the tag as a plain word (`p[0] =
(p[0] & 0xFF000000) | (**(u32 **)&s[0x228 / 4] & 0xFFFFFF)`), then
`setaddr(*(u32 **)&s[0x228 / 4], p)` (`func_8001E1CC`). A scalar global store
between two addPrim links stops cse2 forwarding `*tp`. A link word read back
after its store (retail reloads `*p` after `*(int *)p = 0x04000000`): the
colour word written before a `volatile` tag store, then `addPrim`
(`func_80061ED0`, `func_80061D14`, `func_80061B30`). `q = p; p += 0x14;` then
`p = q + 0x28; addPrim(ot, p);` for retail storing the second primitive through
the advanced pointer and the rest through the old one (`func_800223D8`). A
separate write pointer advanced between two linked primitives (`l += 0x10`),
the link pointer advanced on its own, gave retail's unscheduled `lw; nop; sw`
copies (`func_8003B700`, draft). A draft one word short with a coordinate
load lifted over the prim address (`lhu a0` early, no `nop`) and the OT base
and tag in each other's registers had the link written by hand
(`tag = (tag & 0xFF000000) | (ot[3] & 0xFFFFFF)`, an `ot` local); the SDK
`addPrim(OT + 3, poly)` in both places matched (`func_8008AC28`).

**Examples.** `func_8006F990` (dat00/55B4C), `func_80072D20` (dat00/588E8), `func_80090660` (dat00/70DCC),
`func_80082984` (dat00/6991C), `func_8001E1CC` (dat00/3F24), `func_80061ED0` (dat00/497F0), `func_800223D8` (dat00/3F24).

## <a id="copies"></a>Struct copies and block copies

**Seen.** A run of `lw`/`sw` pairs; all loads before the stores; `lwl`/`lwr`
pairs and a final byte.

**Change it.** Four words copied with all loads before the stores are a struct
assignment (`*(struct W *)&A->f134 = *(struct W *)r`), not four element
assignments (`func_800545A4`). Copy a 16-byte vector as a struct (`*(VecI *)dst
= *(VecI *)src`) for the four-register run. `Four m0 = D_80018874[0];` gives the
four `lw`/`sw` pairs (retail's `lw .. lw .. lw .. sw` interleave). `V16 pos =
*(V16 *)&p->vx;` gives four `lw`/`sw` pairs, then `pos.w[i] += ...` read back
from the stack (`func_80051084`). A 0x40-byte copy loop followed by an unrolled
0x20-byte copy from the next symbol is two objects (`V16x4 a = D_8001869C; V16x2
b = D_800186DC;`); one 0x60 struct copies in a single 16-byte loop. A local
array initialised from a string, `char name[21] = "..."`, compiles to a literal
plus a block copy (`lwl`/`lwr` pairs and a final byte); the same copy from a
named object matches before the slice is the file's own. `*(Four *)&t->v0 =
*(Four *)v` in `func_800327F4`. A local array initialised with addresses (`V16
*tab[6] = { a.v, b.v, ... }`) is built in a stack temporary and copied.

## <a id="inline"></a>Inline functions and macros

**Seen.** A function whose body is a callee's body plus more; three identical
arms; saved registers or stack addresses kept across calls that retail
recomputes; a repeated block before a shared call.

**Why.** cc1 at `-O2` inlines only functions declared `inline`. Each inlined
copy has its own locals and its own returns.

**Change it.**
- A library helper that appears expanded in its caller (libcd's timeout check
  inside `CD_datasync`) is a `static __inline__` function; its return value is
  the `bnez v0; li v0,-1` after it.
- Three identical arms are one inline function: `func_80058CE4` repeats table
  copies, a flag set, a call and a result test in three arms; a `static inline`
  helper returning 1 or 0, called in each arm, matched at once (each copy ends in
  its own returns, jump2 merges the later copy into the earlier one, and the
  helper's local arrays get their frame address computed at the use).
- A callee defined just above that retail inlined: marking the earlier
  definition plain `inline` (not `static`) expands the call to retail's bytes and
  still emits the standalone copy (`func_8004BBE8` with `func_8004BB4C`;
  `func_8002F0E0` with `func_8002EF84`, `func_8002F040`). The second half of
  `func_80036F04` is `func_80036E14` inlined; integrating it needs the real
  function made `inline` in its unit.
- Helpers from another unit, expanded inline: copies as `static inline` in the
  caller's unit (the recursive one written as a loop, so no standalone copy is
  emitted). Give each case its own locals (`func_8005EA68` inlining
  `func_8005E634`, `func_8005E6A8`, `func_8005E6F4`).
- Before scheduler work on a long function, look for blocks that are a matched
  function's body elsewhere (`tools/siblings.py` names it; compare the field
  offsets relative to a pointer argument). `func_8004B200` (dat00/3296C) sat at
  11 words with a z load scheduled above a store: its tail is
  `func_80047CC0(&p->x, p->flags2 & 4)` and `func_80047E08(p)` (dat00/2FC60)
  expanded, and as `static inline` copies (argument `flag` evaluated before
  the body, `q[2]` through the parameter) every word matched; the case-3
  `goto` became an inline helper with two returns, and an unused `int
  work[30]` that had sized the frame became the helper's own arrays.
- A quicksort's swaps and comparison were `static inline swap(v, i, j)` and
  `cmp(a, b)`: the arguments are evaluated before the inlined body
  (`func_801632D0`). A repeated clamp-and-scale block in three places is one
  `static inline` helper called three times (`cdvol_fade`).
- An inline allocator gives a copy pseudo: `static inline char *GetPrim(int n) {
  char *p = D_X; D_X = p + n; return p; }` gave retail's extra `move` where an
  open-coded `p = D_X; D_X += n;` did not (`func_8009374C`).
- Values passed to an inline function stay in registers: a helper called with a
  constant divisor still divides by a register, so retail's divide by a register
  can be an inlined helper (`func_80045710`, draft).
- A helper written out in place as a macro with one block-local per argument:
  the declaration order of its locals allocates the registers (`lim, up, ptr,
  down`, found by a search over the 24 orders) (`func_8002E32C`).
- In a `trycc` candidate write a unit helper `extern inline`, or the helper is
  emitted first and trycc compares the wrong function.
- A macro is one expression: libgpu's `getTPage` and `_get_mode` are single
  expressions, written so the two GPU-type arms keep their own registers and
  tails: `return type12 ? (((tp & 3) << 9) | ...) : (...)` for `GetTPage` (as
  `u_short`), and `0xE1000000 | (dtd ? 0x800 : 0) | (dfe ? 0x1000 : 0) | (tpage &
  0x27FF)` in `SetDrawTPage`. With `if`/`else` and temporaries cross-jumping
  merges the final `or`, one word short.

**Examples.** `func_80058CE4` (dat00/38640), `func_8004BBE8` (dat00/3296C), `func_8004B200` (dat00/3296C), `func_8002F0E0` (dat00/13970),
`func_8005EA68` (dat00/46A68), `func_801632D0` (dat01/2FDC), `cdvol_fade` (dat01/1CA4), `func_8009374C` (dat00/70DCC),
`GetTPage`, `SetDrawTPage`.

## <a id="library-forms"></a>Small library and runtime forms

- `strcpy` of a literal inlines as `__builtin_memcpy(dst, &named_string, n)`
  (`lhu`, or `lh` + `lb`).
- libcd's command tables are one array reached as `D_801DD104[com + 64]`.
- `ratan2` needed its two sign flags initialised as `s2 = s1 = 0`.
- Do not name a function `main`: GCC inserts its own `__main` call into `main`,
  so a function that calls `__main` itself keeps its address name.
- Built-in names (`memcpy`, `strlen`, `abs`, ...) can be expanded or folded
  where a call to `func_X` is not; see "Built-in names" in `docs/workflow.md`.
- A wrapper with four fixed `int` parameters that spills all of `a0`-`a3` (a
  `printf` front end) takes the address of each: `(void)&fmt; (void)&a2;`. With
  `...` the compiler spills them in a different place. `va_arg` is a
  comma-expression macro (clang's syntax check rejects lvalue casts), and an
  address-taken scalar local (`(void)&ap;`) gets an 8-byte-aligned slot.
- A store through `char *` that depends on memory: retail storing, reloading
  and storing one global came from a cursor read through itself: `D_801F7974 =
  p + 2; x = *D_801F7974; D_801F7974++;`.
