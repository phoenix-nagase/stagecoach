/* hostlint.py test cases (tests/test_hostlint.py): each BAD line should be reported, each OK line not. */
#include <stddef.h>
#include <stdint.h>
#include <string.h>

typedef struct {
    char style, mode, state, bright;
    short x, y, w, h;
    char *text;
    short after;
} Rec;

extern Rec *recs;
extern Rec table[8];
extern char *names[4];

void cases(int i)
{
    short *q = (short *)recs;
    char *p;
    q[2] = 1;                                           /* OK: x, before the pointer */
    q[0x68] = 0x140;                                    /* BAD offset: past the pointer */
    *((unsigned char *)&recs[3] + 0x2E) = 3;            /* BAD offset */
    *((unsigned char *)&recs[3] + 2) = 3;               /* OK: state */
    *((char *)&recs[3] + offsetof(Rec, state)) = 1;     /* OK: from the type */
    *(short *)((char *)table + 0x18) = 4;               /* BAD offset: after the pointer */
    *(char *)((intptr_t)recs + i * 0x1C + 2) = 0;       /* BAD stride */
    *(char *)((intptr_t)recs + i * sizeof(Rec) + 2) = 0; /* OK */
    p = (char *)recs;
    p[0x1C] = 0;                                        /* BAD offset: the next record */
    ((int *)names)[i] = 0;                              /* BAD ptrtab */
    memset(recs, 0, 0x1C);                              /* BAD memop */
    memset(recs, 0, sizeof(Rec));                       /* OK */
}

extern void *alloc(int);
void cases2(int n)
{
    int off;
    int i;
    Rec *r;
    for (off = 0, i = 0; i < n; i++, off += 0x1C)
        *(char *)((intptr_t)recs + off + 2) = 0;        /* BAD stride: off steps by a number */
    r = (Rec *)((char *)recs + 0x1C);                   /* BAD offset: the next record */
    r = (Rec *)((char *)recs + sizeof(Rec));            /* OK */
    r = (Rec *)alloc(n * 0x1C);                         /* BAD alloc */
    r = (Rec *)alloc(n * sizeof(Rec));                  /* OK */
}

typedef struct {
    short m[3][3];
    int t[3];
} Mat;
extern Mat *mats;
void cases3(void)
{
    *(int *)&mats->m[1] = 0;                            /* OK: a row of shorts, not pointers */
}
