/* The stand-in game: a few functions written for Stagecoach's new-game
 * dry run (docs/new-game.md, "The stand-in, from nothing to a match"),
 * built with the period toolchain into a PS-X EXE. It does nothing useful;
 * it holds the shapes a real program has (read-only strings, a jump table,
 * initialised and cleared data, calls) and no byte of any commercial game.
 */

typedef struct Unit {
    short x;
    short y;
    int hp;
} Unit;

extern void halt(void);

Unit units[4] = {
    { 10, 20, 100 },
    { 30, 40, 80 },
    { 50, 60, 60 },
    { 70, 80, 40 },
};

int score_table[6] = { 1, 2, 4, 8, 16, 32 };

const char *names[3] = { "ALPHA", "BRAVO", "CHARLIE" };

int frame_count;
int score;

/* A switch dense enough for a jump table in .rodata. */
int unit_step(int kind, int v)
{
    switch (kind) {
    case 0:
        return v + 1;
    case 1:
        return v - 1;
    case 2:
        return v * 2;
    case 3:
        return v >> 1;
    case 4:
        return -v;
    case 5:
        return v ^ 0x55;
    case 6:
        return 0;
    default:
        return v;
    }
}

void unit_move(Unit *u, int dx, int dy)
{
    u->x += dx;
    u->y += dy;
    if (u->x < 0) {
        u->x = 0;
    }
    if (u->y < 0) {
        u->y = 0;
    }
}

int units_hp(void)
{
    int i;
    int sum = 0;

    for (i = 0; i < 4; i++) {
        sum += units[i].hp;
    }
    return sum;
}

int name_len(int i)
{
    const char *s = names[i];
    int n = 0;

    while (*s++ != '\0') {
        n++;
    }
    return n;
}

void game_tick(void)
{
    int i;

    frame_count++;
    for (i = 0; i < 4; i++) {
        unit_move(&units[i], unit_step(i, 1), unit_step(i + 2, 1));
        units[i].hp = unit_step(frame_count % 7, units[i].hp);
    }
    score += score_table[frame_count % 6] + name_len(frame_count % 3);
}

int main(void)
{
    while (units_hp() > 0) {
        game_tick();
    }
    halt();
    return 0;
}
