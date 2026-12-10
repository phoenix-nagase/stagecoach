# Delta time for a decomp port

A console game's logic usually has no time in it. Each frame runs one step
and waits for the display: a speed is the distance of a step, a turn rate
the angle of a step, a timer a count of steps. A native port built from a
matching decompilation can draw at the host display's rate, but the logic
still moves in the console's steps, so the picture either repeats frames
or is placed between the last two steps, a step behind. Delta time runs the
logic itself in steps of the display's length.

This is the method [Alphaville](https://github.com/phoenix-nagase/alphaville)
(the native port of Ace Combat 2) used, written for any PlayStation game
whose decompilation is the port's source. It rests on one rule: **the
game's own step stays whole, and runs at the whole times.** The port adds
a clock that keeps the fraction of a game step, moves what it has
converted in between, and leaves everything else to the game's step. With
logic steps of exactly one game step the port is then the console's game,
state for state, which is the test every change is held to. Alphaville's
[architecture](https://github.com/phoenix-nagase/alphaville/blob/main/docs/architecture.md#the-clock)
is the full worked example; this document names the parts and the
reasons.

The tools: [`tags.py --perframe`](tags.md#logic-per-step-for-a-port-perframe)
for the tags in the decompilation, and `dtcheck.py` for the port's logs.

## 1. Mark what is per step

Before any port code, the decompilation says where the logic counts in
steps. Each such place gets a `PERFRAME` tag ([tags](tags.md)), first in
a comment above it, with its kind and the amount in the code's own numbers:

```c
/* PERFRAME(every): a puff on one step in 8 of the frame count, each
   actor on its own step (its number added). */
if (((obj->id + frame_count) & 7) == 0)
```

The kinds say what the place becomes with a step of `dt` game steps:
`step` (an amount added once a step: times `dt`), `ease` (a share of what
is left: `1 - (1 - k)^dt`), `timer` (a count of steps: it keeps its
fraction, and `count == n` becomes "passed in this step"), `every` (done on
the steps a count picks: a period), `chance` (a draw per step), `emit` (one
thing made per step: a rate) and `pulse` (a flag that lasts one step: once
per event).

Name the game's step counts in `stagecoach.toml` (`[perframe] counts`, the
variables read as a time; `random`, its random number functions) and
`tools/tags.py --perframe --candidates` lists the reads, draws, eases and
timers no tag covers yet; `--perframe --count` shows how far the tagging
has come, by kind and file. Write down, in the game's own docs, what a step
is (a 30th of a second in Ace Combat 2's flight, a 25th in its PAL
releases, which change only the counts a player would time) and which
counts run per frame drawn rather than per step: a HUD that runs from the
drawing counts frames drawn, and on the console those were the same thing.

Tagging is reading: the tag's text is what the port's author needs at that
place (Bellissima has 278, most of them `timer`, `step` and `every`), and
it is done in the decompilation, where the next port finds it too.

## 2. The clock

The clock keeps what the game's counts cannot: the fraction of a game
step. A logic step covers the times `[t, t + dt)`; a count's time is the
count plus the clock's fraction. Keep `dt` a fraction of whole numbers,
`num / den`, so that a rate's steps add up to game steps exactly: 24 steps
of 5/24 (144 a second for a 30-a-second game) are five game steps, with no
drift.

```c
int clock_begin(int num, int den);  /* the game steps this step completes */
void clock_end(void);
int clock_crossed(int count, int n);               /* the game's count == n */
int clock_every(int count, int period, int offset);/* (count + offset) % period == 0 */
```

`clock_begin` returns how many whole times lie in `(t, t + dt]`: 0 or 1
for a step no longer than the game's. `clock_crossed` is true in the one
logic step that holds the time `n`, whatever the steps' length;
`clock_every` counts the times the game's own test would pick in the step.
With steps of 1 the fraction stays 0 and both are the game's own tests.
When `den` changes (the window moved to a display of another rate), put
the fraction in the new parts rounded up but short of the next whole time:
the clock never goes back, so no time is crossed twice and none passed
over.

`dtcheck.Clock` is the same clock in exact fractions, for a port's tests to
work out what its own should say; it agrees with Alphaville's `clock.c`.

## 3. The game's own step at the whole times

What is not converted yet, which at first is everything, runs in the logic
step that completes a game step, and there the game counts it: a count is
always the whole part of its time. A logic step that completes none draws
a frame between. One longer than the game's runs the game's step once for
each game step it completes. So at any step length what is not converted
is still the console's, and systems move from the game's step to the
logic's one at a time, each checked against the console's game.

Three things follow for what is converted:

- a count the game sets (a phase begun: `phase_time = 0`) is set in the
  game's step, which leaves the clock a fraction past a whole time; a test
  for the value set (`count == 0`) belongs with what sets it;
- the fraction is the frame's, not each count's: paused, the counts stand
  while the fraction goes on, and nothing converted runs;
- a time is at `n` up to one logic step before the game's step that reads
  `count == n` would run: within a game step of the console either way.

## 4. Counts and periods: the timed module

A count's test (`PERFRAME(timer)`, `PERFRAME(every)`) moves to the logic
step that holds its time in two parts: the port's code that does, at that
time, what the game's test led to, and a wrapper that keeps the game's step
from doing it again. Around each logic step the port opens the whole time
each count is at in the step:

- in a logic step that completes no game step, before its frame is drawn;
- in one that completes a game step and holds the next whole time too
  (steps that do not divide the game's), after the game's step;
- with steps of 1, never: the game's step does it in its own place and
  order, as on the console.

The converted code asks `timed_crossed(count, n)` and `timed_every(count,
period, offset)` of the time open. A time opened is marked served; when
the game's step reads a served count, the wrapper shows it something that
makes its own test lead nowhere (Alphaville's debriefing track is shown a
log with no room). A time not opened (paused; a count the game just set)
is left to the game's step, so everything is done once. A count that moves
by other than one between two looks was set by the game: its times begin
again, a fraction behind the clock.

## 5. Finer state beside the records

What the game moves by an amount per step (`PERFRAME(step)`) moves, on the
clock, by `dt` times it, and what it has moved within a game step is a
fraction the game's record (whole units at whole steps) cannot hold. Keep
it beside the record: for each thing converted, each value with its rate
and gain, in the game's units with a fraction, at the *fine time*. A game
step then runs in three parts:

1. the things move up to the whole time, by what is left of the game step;
2. the game's own step runs on its records, as on the console;
3. each thing is seated at its record, with the amount of the step that
   begins, and moves on by what the logic step holds past the whole time.

The game's step still decides what hits, what ends and what is made. Where
an amount is the same all through a game step the thing arrives, at the
whole time, exactly where the game's step puts its record: count the
arrivals and the misses, and a miss is a bug. An amount the game changes
each step is a gain (gravity added to a fall after each step): the rate
rises through the step and is the game's at its middle, so the thing moves
along the parabola through the game's places and still arrives on them.
A value the game wraps (an angle) goes on unwrapped here; one it holds at
a limit is held.

Some decisions can be worked out ahead: a missile's turn and velocity for
the step that begins, by running the game's own functions on a copy of the
missile. Do that only for code with no side effects. A decision that plays
a sound, makes a thing, writes a record another reads or draws a random
number cannot run on a copy; for those, go on by the step before's move
(an aircraft that moves first and decides after arrives exactly; one that
decides first arrives off by the change of its move) and give what it was
off back over the following game step in the drawing, so no frame jumps.

Turns are kept as quaternions in doubles: a share of an angle unit neither
rounds away nor drifts.

## 6. Sharing the game's step among logic steps

The thing that cannot be worked out ahead is the one the player drives: its
step reads the controls. Do not write its model again. For each logic step,
run the game's own update functions on the record as the last game step
left it, with the controls read for this logic step; what they leave is
what the game would do in a whole step with those controls. Take the logic
step's share (`dt`) of each amount's change, of the turn and of the move,
and put the record back, so that the rest of the game reads the whole
steps' state as on the console.

The game's step is the last share of each game step:

- if every share of the game step was the same (the controls did not change
  within it, and always with steps of 1), what the game's functions leave
  is the console's result, bit for bit;
- otherwise the record is given the shares' sum, and what is not an amount
  (a state flag, a held count) comes from the last share;
- what cannot be shared is left to the game's step whole: a hit's kick
  (`PERFRAME(pulse)`), a step whose shares were of two kinds (a stall begun
  by a change of the controls).

Read the controls every logic step, and keep a press that came in a logic
step with no game step for the game's next step, so a tap shorter than a
game step is not lost. Counts the game keeps of its reads (auto-repeat,
vibration patterns) stand in the reads between. A change of the controls
within a game step makes the two games part by at most what one game step
of the controls makes; state that bound and test it (below). Latency is
the gain: Alphaville's push of the stick shows in 12 ms at 144 a second,
against 54 with the console's logic.

A recording played back (a replay, a demo) is shared the same way: read the
next recorded frame ahead on a copy of what loading it changes, place each
thing toward it, and check, when the game's step loads it, that it matches
what was read ahead.

## 7. What stays on the game's steps

- **Random numbers.** A shared generator's sequence is the game's state:
  every draw after one moved changes. Whatever draws (a decision, a puff
  placed at random, an effect made every so many steps) stays on the game's
  step, and the drawing must not draw (or must put the seed back).
- **Records other code reads.** The places the other actors aim at, the
  targeting records, the HUD's own reads: they hold the whole steps' values,
  and a converted thing's finer state is only given to the record for a
  frame's drawing.
- **Collisions** tested over a game step's path, and what is made by an
  accumulator (rounds of a gun): moving them would change what hits.
- **Periods and countdowns that decide** (an actor looks again every few
  steps, a maneuver's hold): what they decide is drawn at the logic's time
  through the move shared above, so where a period ends shows within the
  game step its time lies in, as on the console.

The test of a choice is the gate below: if converting something would make
the game's state at a game step differ from the console's, it stays.

## 8. Frames drawn between

A frame drawn between two game steps is the game's frame with its update
left out, as when paused, without the pause's menu. Before drawing any,
find what the drawing writes that the logic reads later: trace every
address the draw writes and sort it into what is built and thrown away
(packets, ordering tables, scratch) and state. In Ace Combat 2 the state
was the camera's smoothing, the HUD's flags and timers, the targeting the
HUD works out as it draws, the random seed (a radar's noise drew from it),
a lock-on that moved a step each frame drawn, a ring of past points kept
one per frame drawn, sounds started when a timer was at a count, and
storm timers counted per frame. Each is moved into the update, kept and
put back around the frames between, or found harmless.

Counts that run per frame drawn are the usual trap: on frames between, a
count that stands makes what is at it happen on every frame, and a timer
that does not heed the pause runs once per frame. Show such code counts
nothing is at, and holds that do not run.

A frame draws each converted thing where its finer state is at the frame's
time: give the record those values for the drawing and put the game's back
after. What is not converted is placed between its last two poses, or
ahead of the last along its move once the logic's time is past it. A cut
(a camera's new view, a thing that took another's slot, a recording's
loop) is drawn where it is now.

Draw the frames between first, with the console's logic: it finds the
drawing's state before any clock exists, and every later step keeps it.

## 9. The display's own steps

Each logic step is as long as the display's last frame took, measured once
a step:

- a frame within a tenth of the display's period is exactly one frame of
  it (30 over its rate for a 30-a-second game: 1/2, 5/24, 2/11), in parts
  of `rate * 64` of a game step, so that the steps add up to game steps
  over a whole number of frames and the swap's early or late return does
  not add a frame now and then;
- any other frame is its time, in those parts (frames dropped, a display
  whose rate varies, vertical sync off);
- one longer than a game step, up to four, is capped at one game step: the
  game slows, as the console's did when its frames ran late, and never runs
  several steps to catch up (no spiral: a frame's work never grows with the
  time behind);
- one longer than four (the window dragged, the program stopped, the first
  frame) is one frame of the display's, the rest let go;
- one shorter than a 32nd of a game step is that (and a frame under 2 ms is
  first held to 2), so a game step has at most 32 logic steps.

`dtcheck.py steps --rate R TIMES` shows how a list of frame times is
stepped; `dtcheck.frame_step` is the rule. Log each frame's time in a
playtest, and a development build can play the times back to reproduce
what the player saw.

## 10. The gate

If the game reads the controls and steps its sound once per call of its
frame function, each call must hold exactly one game step: it begins with
the logic step that completes one and ends before the next that will. With
steps of one length that is known ahead. A display's next step is not, so
take it at the end of each logic step, once its frame is shown, and ask
whether *that* step will complete a game step. Alphaville first asked with
the step just run: over its test flight at a jittered 144 a second, 64
calls ran no game step and 66 ran two, the second with the controls read as
for a frame between. Count the calls with none and with two, and
hold both to zero.

## 11. Tests

By logs and state, not pictures. Every run is paired with the same run on
the console's logic, the same scripted input applied at the game's steps,
and both log what they are at each game step and at each frame drawn.

- **Identical at steps of 1.** A digest of the game's state (the player,
  the objects' table, the random seed) at every game step, the same in
  both: `dtcheck.py same BASE RUN --line 'state: step (?P<step>\d+): .*'`.
  Every conversion keeps this.
- **Identical at other steps** where nothing shared changes within a game
  step (input applied at the game's steps), and **stated bounds**
  otherwise: an attitude within so many angle units, a speed within a
  share, a place within so many steps of its own move
  (`dtcheck.py bounds ... --bound angle=64 --wrap angle=4096 --bound
  x,y,z=12steps`). Count the arrivals of the finer state at the whole
  times; a miss is a failure.
- **Smooth.** Each frame's move from the last, against its time's share of
  the game step's move around it, about 1; no frame that stands and then
  catches up a game step (`dtcheck.py smooth`); the frames' times never go
  back.
- **The clocks agree.** The step counts at the same values in the same
  order, each within a game step of the console's time; the logic steps
  add up to the game steps; no call of the frame function without a game
  step, none with two.
- **Every mission at every rate.** Steps of 1, 1/2, 5/24 and 1/4 and a
  jittered display (on time, early and late frames, dropped frames,
  hitches past a game step, frames of no time, waits), over each
  mission's first seconds of play.
- **The campaign** at every rate, its results at each mission's end (the
  score, the time, the save's record) the same as the console's logic's.
  End a scripted flight by game steps, not milliseconds: Alphaville's
  ending finished a game step later with half steps until it did.
- **Latency**, from the script's time of a push to the end of the logic
  step whose frame shows the answer, printed for each rate.

## The order of the work

What Alphaville did, each step landing with its test:

1. Tag the decompilation (`PERFRAME`).
2. Draw frames between with the console's logic: find and put back what the
   drawing changes; place things between their poses.
3. The clock, with steps of 1: the game's step at every whole time, the
   gate, identical state.
4. Counts and periods (the timed module), then the finer state: the things
   that fly, the other actors, the player's shared step, the recordings,
   the HUD's per-frame state.
5. The display's own steps, the gate decided by the next step's length,
   and every mission and the campaign at every rate.

What the game decides stays the console's throughout, which is why each
step could be checked against it.
