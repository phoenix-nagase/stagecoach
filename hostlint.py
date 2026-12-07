#!/usr/bin/env python3
"""hostlint.py: C that reaches into records by the console's offsets and sizes,
which a 64-bit host lays out differently.

A native port compiles the game's C for a host. On a 64-bit host a pointer is
8 bytes, so in a record that holds one every member past the first pointer
moves, and the record's size changes; C that names such a member or a stride
by a number written for the console (`(short *)recs + 0x68`, `i * 0x2C`)
then reads or writes the wrong bytes. The forms that hold on both are the
type's: `sizeof`, `OFFSET_OF`, members (see the game's port document).

    hostlint.py BUILD_DIR [FILTER]   a host build's compile_commands.json
                                     (CMake: -DCMAKE_EXPORT_COMPILE_COMMANDS=ON),
                                     the sources whose path contains FILTER
    hostlint.py --file F.c           one file, with the host's defaults
    hostlint.py --baseline FILE BUILD_DIR [FILTER]
                                     leaves out the findings FILE lists (this
                                     tool's output, kept from an earlier run),
                                     matched without line numbers or folders;
                                     exits 1 if any other is left

Runs clang twice per file: -fdump-record-layouts-complete for the host's
layouts and -ast-dump=json for the code. A *view* is a pointer to a record
that holds a pointer, cast to a scalar pointer or an integer
(`(short *)recs`, `(intptr_t)recs`), or a local pointer set from one.
Reported, per function:

  offset   a view read or written at a constant written as a number, past
           the record's first pointer member (or past the record); also a
           view cast back to a record pointer there
  stride   a view offset or indexed by an expression that multiplies by a
           number, or by a local stepped by one
  ptrtab   a table of pointers read through a view 2 or 4 bytes wide
  memop    memcpy, memset, memmove, bcopy or bzero of such a record with a
           size written as a number
  alloc    such a record from a call whose size is written as a number

Offsets from sizeof or offsetof are the host's and not reported. A finding is
a place to read, not a proven bug: a constant before the first pointer of
each record it crosses lands on the same bytes on both.
"""
import json, os, re, shlex, subprocess, sys
from concurrent.futures import ProcessPoolExecutor

SCALAR_W = {'char': 1, 'signed char': 1, 'unsigned char': 1, 'void': 1,
            'short': 2, 'unsigned short': 2,
            'int': 4, 'unsigned int': 4,
            'long': 8, 'unsigned long': 8, 'long long': 8, 'unsigned long long': 8}
MEMOPS = {'memcpy': 2, 'memset': 2, 'memmove': 2, 'bcopy': 2, 'bzero': 1,
          '__builtin___memcpy_chk': 2, '__builtin___memset_chk': 2,
          '__builtin___memmove_chk': 2, '__builtin_memcpy': 2, '__builtin_memset': 2}


def clang_args(entry):
    args = shlex.split(entry['command'])
    out, skip = [], False
    for a in args[1:]:
        if skip:
            skip = False
            continue
        if a in ('-o', '-MF', '-MT', '-MQ'):
            skip = True
            continue
        if a in ('-c', '-MD', '-MMD') or a == entry['file']:
            continue
        out.append(a)
    return out


def norm_key(s):
    m = re.search(r'\(unnamed(?: struct| union)? at (.*?:\d+:\d+)\)', s)
    if m:
        return 'unnamed@' + m.group(1)
    return re.sub(r'^(const |volatile )+', '', s).strip()


def layouts(text):
    """record key -> (host size, offset of the first pointer member or None)"""
    res = {}
    for block in text.split('*** Dumping AST Record Layout')[1:]:
        lines = [l for l in block.split('\n') if '|' in l]
        m = re.match(r'\s*0 \| (.*)$', lines[0]) if lines else None
        if not m:
            continue
        size = first_ptr = None
        for l in lines[1:]:
            off, _, rest = l.partition('|')
            sm = re.search(r'sizeof=(\d+)', rest)
            if sm:
                size = int(sm.group(1))
            elif off.strip().isdigit() and '*' in rest and first_ptr is None:
                first_ptr = int(off.strip())
        res[norm_key(m.group(1).strip())] = (size, first_ptr)
    return res


class FileLint:
    def __init__(self, path, ast, lay):
        self.path, self.lay, self.findings = path, lay, []
        self.annotate(ast)
        self.typedefs, self.decl_keys = {}, {}
        self.collect(ast)

    # ---- locations
    def annotate(self, ast):
        """clang's JSON leaves out a file or line equal to the last one written
        (loc, range.begin, range.end, in preorder; spellingLoc before
        expansionLoc): give each node its own _file and _line"""
        st = {'file': None, 'line': None}

        def bare(l):
            if 'file' in l:
                st['file'] = l['file']
            if 'line' in l:
                st['line'] = l['line']
            return st['file'], st['line']

        def one(l):
            if not l:
                return None
            if 'spellingLoc' in l or 'expansionLoc' in l:
                r = None
                if 'spellingLoc' in l:
                    r = bare(l['spellingLoc'])
                if 'expansionLoc' in l:
                    r = bare(l['expansionLoc'])
                return r
            return bare(l)

        stack = [ast]
        while stack:
            n = stack.pop()
            if not isinstance(n, dict):
                continue
            fl = one(n.get('loc'))
            rb = one(n.get('range', {}).get('begin'))
            one(n.get('range', {}).get('end'))
            here = fl or rb or (st['file'], st['line'])
            n['_file'] = here[0]
            n['_line'] = rb[1] if rb else here[1]
            stack.extend(reversed(n.get('inner', [])))

    # ---- types
    def collect(self, ast):
        def walk(n):
            if not isinstance(n, dict):
                return
            if n.get('kind') == 'RecordDecl':
                name = n.get('name')
                tag = n.get('tagUsed', 'struct')
                self.decl_keys[n['id']] = f'{tag} {name}' if name else \
                    f'unnamed@{n["_file"]}:{n.get("loc", {}).get("line", n["_line"])}:{n.get("loc", {}).get("col")}'
            for c in n.get('inner', []):
                walk(c)
            if n.get('kind') == 'TypedefDecl':
                rt = self.find_kind(n, 'RecordType')
                if rt is not None and rt.get('decl', {}).get('id') in self.decl_keys:
                    self.typedefs[n['name']] = self.decl_keys[rt['decl']['id']]
                else:
                    self.typedefs[n['name']] = n.get('type', {}).get('qualType')
        walk(ast)
        # an unnamed record's loc line may be elided; fall back by matching
        # the layouts' unnamed keys on file:col when the line is unknown

    def find_kind(self, n, kind):
        if isinstance(n, dict):
            if n.get('kind') == kind:
                return n
            for c in n.get('inner', []):
                r = self.find_kind(c, kind)
                if r is not None:
                    return r
        return None

    @staticmethod
    def strip_q(t):
        return re.sub(r'\b(const|volatile)\b\s*', '', t or '').strip()

    def resolve(self, name, depth=0):
        name = self.strip_q(name)
        v = self.typedefs.get(name)
        if v is None or v == name or depth > 10:
            return name
        if v.startswith(('unnamed@', 'struct ', 'union ')):
            return v
        return self.resolve(v, depth + 1)

    def split_ptr(self, qt):
        """'T *' / 'T[N]' (through typedefs) -> 'T' resolved, else None"""
        qt = self.strip_q(qt)
        for t in (qt, self.resolve(qt)):
            m = re.match(r'^(.*?)\s*\(\*\)\s*(\[\d*\])$', t)
            if m:                        # T (*)[N]: its elements are T[N]
                return f'{self.resolve(m.group(1))} {m.group(2)}'
            m = re.match(r'^(.*?)\s*(\*|\[\d*\])$', t)
            if m:
                return self.resolve(m.group(1))
        return None

    def is_ptr(self, t):
        t = self.resolve(t)
        return t.endswith('*') or '(*)' in t

    def rec(self, t):
        """layout of record type t, if it holds a pointer"""
        if t is None:
            return None
        if self.is_ptr(t):
            return (8, 0, 'ptr')
        info = self.lay.get(norm_key(t))
        if info and info[1] is not None:
            return (info[0], info[1], 'rec')
        return None

    def width(self, qt):
        p = self.split_ptr(qt)
        return SCALAR_W.get(self.resolve(p)) if p else None

    # ---- expressions
    @staticmethod
    def ty(n):
        return n.get('type', {}).get('qualType', '')

    def strip(self, n):
        while n.get('kind') in ('ParenExpr', 'ImplicitCastExpr', 'ConstantExpr') and n.get('inner'):
            n = n['inner'][0]
        return n

    def const(self, n):
        """(value or None, uses sizeof/offsetof)"""
        n = self.strip(n)
        k = n.get('kind')
        if k == 'IntegerLiteral':
            return int(n['value']), False
        if k in ('UnaryExprOrTypeTraitExpr', 'OffsetOfExpr'):
            return 0, True
        if k == 'CStyleCastExpr' and n.get('inner'):
            return self.const(n['inner'][0])
        if k == 'UnaryOperator' and n.get('opcode') == '-':
            v, t = self.const(n['inner'][0])
            return (None if v is None else -v), t
        if k == 'BinaryOperator' and len(n.get('inner', [])) == 2:
            a, ta = self.const(n['inner'][0])
            b, tb = self.const(n['inner'][1])
            ops = {'+': lambda: a + b, '-': lambda: a - b, '*': lambda: a * b,
                   '/': lambda: a // b if b else 0, '<<': lambda: a << b,
                   '>>': lambda: a >> b, '|': lambda: a | b, '&': lambda: a & b}
            if a is None or b is None or n.get('opcode') not in ops:
                return None, ta or tb
            return ops[n['opcode']](), ta or tb
        return None, False

    def literal_mul(self, n):
        n = self.strip(n)
        if n.get('kind') == 'DeclRefExpr' and n.get('referencedDecl', {}).get('id') in getattr(self, 'steps', {}):
            return True
        if n.get('kind') in ('UnaryExprOrTypeTraitExpr', 'OffsetOfExpr'):
            return False
        if n.get('kind') == 'BinaryOperator' and n.get('opcode') in ('*', '<<'):
            typed = any(self.const(c)[1] for c in n['inner'])
            for c in n['inner']:
                v, t = self.const(c)
                if v is not None and not t and not typed and v > (0 if n['opcode'] == '<<' else 1):
                    return True
        return any(self.literal_mul(c) for c in n.get('inner', []) if isinstance(c, dict))

    def view(self, n, aliases):
        """a view: dict(rec, info, off (int or None), typed, w, var: [exprs])"""
        n = self.strip(n)
        k = n.get('kind')
        if k == 'DeclRefExpr':
            v = aliases.get(n.get('referencedDecl', {}).get('id'))
            return dict(v) if v else None
        if k == 'CStyleCastExpr' and n.get('inner'):
            inner = n['inner'][0]
            tgt = self.ty(n)
            v = self.view(inner, aliases)
            if v is not None:
                w = self.width(tgt)
                tp = self.split_ptr(tgt)
                if w is None and tp is not None and self.is_ptr(tp):
                    w = 8                    # a pointer-sized element
                if w is not None:
                    v['w'] = w
                elif self.split_ptr(tgt) is not None and self.resolve(self.split_ptr(tgt)) not in SCALAR_W:
                    v['recast'] = self.split_ptr(tgt)   # cast back to a record pointer
                    return v
                return v
            src = self.split_ptr(self.ty(self.strip(inner)))
            info = self.rec(src)
            if info is None:
                return None
            tgt_p = self.split_ptr(tgt)
            if tgt_p is not None:
                w = SCALAR_W.get(self.resolve(tgt_p))
                if w is None:
                    return None
                return dict(rec=src, info=info, off=0, typed=False, w=w, var=[])
            if self.resolve(tgt) in SCALAR_W:          # an integer view
                return dict(rec=src, info=info, off=0, typed=False, w=None, var=[])
            return None
        if k == 'BinaryOperator' and n.get('opcode') in ('+', '-') and len(n['inner']) == 2:
            a, b = n['inner']
            for x, y in ((a, b), (b, a)):
                v = self.view(x, aliases)
                if v is not None:
                    c, t = self.const(y)
                    if c is not None:
                        if n['opcode'] == '-':
                            c = -c
                        if v['off'] is not None:
                            v['off'] += c
                        v['typed'] = v['typed'] or t
                    else:
                        v['var'].append(y)
                    return v
        if k == 'UnaryOperator' and n.get('opcode') == '&':
            # &recs[3] and the like are record pointers, handled by the cast
            return None
        return None

    def report(self, kind, n, func, msg):
        self.findings.append((kind, func, n.get('_line'), msg))

    def access(self, v, n, func, idx=None):
        size, first, what = v['info']
        w = v['w'] or 1
        if what == 'ptr':
            if 1 < w < 8:
                self.report('ptrtab', n, func, f'{v["rec"]} table read {w} bytes at a time')
            elif not v['var'] and not v['typed'] and idx is None and v['off'] % 8:
                self.report('offset', n, func, f'{v["rec"]} table at byte {v["off"]:#x}, not a whole pointer')
            return
        var = list(v['var'])
        off = v['off']
        if idx is not None:
            c, t = self.const(idx)
            if c is None:
                var.append(idx)
            else:
                v['typed'] = v['typed'] or t
                off += c * w
        if any(self.literal_mul(x) for x in var):
            self.report('stride', n, func, f'{v["rec"]}: steps by a number (host size {size:#x})')
            return
        if var or v['typed']:
            return
        if off + w > first:
            self.report('offset', n, func, f'{v["rec"]}: byte {off:#x} (width {w}); host: first pointer at {first:#x}, size {size:#x}')

    def run(self):
        for n in self.ast_top:
            if n.get('kind') == 'FunctionDecl' and n.get('_file') == self.path and any(
                    c.get('kind') == 'CompoundStmt' for c in n.get('inner', [])):
                self.func(n)

    def func(self, fn):
        name = fn.get('name')
        aliases = {}

        def scalar_ptr(qt):
            p = self.split_ptr(qt)
            return p is not None and self.resolve(p) in SCALAR_W

        steps = self.steps = {}

        def literal_only(e):
            c, t = self.const(e)
            return c is not None and not t and abs(c) > 1

        def p1(n):
            if not isinstance(n, dict):
                return
            k = n.get('kind')
            if k == 'VarDecl' and n.get('inner') and not self.split_ptr(self.ty(n)) and \
                    self.resolve(self.ty(n)) in SCALAR_W:
                if self.literal_mul(n['inner'][0]):
                    steps[n['id']] = n.get('_line')
            if k in ('CompoundAssignOperator', 'BinaryOperator') and n.get('opcode') in ('+=', '-=', '=') and \
                    len(n.get('inner', [])) == 2:
                lhs = self.strip(n['inner'][0])
                if lhs.get('kind') == 'DeclRefExpr' and not self.split_ptr(self.ty(lhs)):
                    rhs = n['inner'][1]
                    if (n['opcode'] != '=' and literal_only(rhs)) or self.literal_mul(rhs):
                        steps[lhs['referencedDecl']['id']] = n.get('_line')
            if n.get('kind') == 'VarDecl' and n.get('inner') and scalar_ptr(self.ty(n)):
                v = self.view(n['inner'][0], aliases)
                if v is not None:
                    v['w'] = self.width(self.ty(n))
                    aliases[n['id']] = v
            if n.get('kind') == 'BinaryOperator' and n.get('opcode') == '=':
                lhs = self.strip(n['inner'][0])
                if lhs.get('kind') == 'DeclRefExpr' and scalar_ptr(self.ty(lhs)):
                    v = self.view(n['inner'][1], aliases)
                    if v is not None:
                        v['w'] = self.width(self.ty(lhs))
                        aliases[lhs['referencedDecl']['id']] = v
            for c in n.get('inner', []):
                p1(c)

        def p2(n):
            if not isinstance(n, dict):
                return
            k = n.get('kind')
            if k == 'ArraySubscriptExpr' and len(n.get('inner', [])) == 2:
                v = self.view(n['inner'][0], aliases)
                if v is not None and v['w'] is not None:
                    self.access(v, n, name, idx=n['inner'][1])
            elif k == 'UnaryOperator' and n.get('opcode') == '*':
                v = self.view(n['inner'][0], aliases)
                if v is not None and v['w'] is not None:
                    self.access(v, n, name)
            elif k == 'CStyleCastExpr' and n.get('inner'):
                v = self.view(n, aliases)
                if v is not None and v.get('recast'):
                    v['w'] = 1
                    self.access(v, n, name)
                tgt = self.split_ptr(self.ty(n))
                inner = self.strip(n['inner'][0])
                info = self.rec(tgt) if tgt else None
                if info and info[2] == 'rec' and inner.get('kind') == 'CallExpr' and len(inner.get('inner', [])) > 1:
                    for a in inner['inner'][1:]:
                        c, t = self.const(a)
                        if (c is not None and not t and c > 1) or self.literal_mul(a):
                            self.report('alloc', n, name, f'{tgt} from a call sized by a number; host size {info[0]:#x}')
                            break
            if k == 'CallExpr' and n.get('inner'):
                callee = self.strip(n['inner'][0]).get('referencedDecl', {}).get('name', '')
                if callee in MEMOPS:
                    args = n['inner'][1:]
                    si = MEMOPS[callee]
                    if len(args) > si:
                        c, t = self.const(args[si])
                        if c is not None and not t:
                            for a in args[:si]:
                                a2 = self.strip(a)
                                if a2.get('kind') == 'CStyleCastExpr':
                                    a2 = self.strip(a2['inner'][0])
                                p = self.split_ptr(self.ty(a2))
                                info = self.rec(p)
                                if info and info[2] == 'rec':
                                    self.report('memop', n, name, f'{callee} of {p}, {c:#x} bytes; host size {info[0]:#x}')
                                    break
            for c in n.get('inner', []):
                p2(c)

        p1(fn)
        p2(fn)


def lint(entry):
    args = clang_args(entry)
    d = entry['directory']
    lay = subprocess.run(['clang', '-fsyntax-only', '-w', '-Xclang', '-fdump-record-layouts-complete',
                          *args, entry['file']], capture_output=True, text=True, cwd=d).stdout
    out = subprocess.run(['clang', '-fsyntax-only', '-w', '-Xclang', '-ast-dump=json',
                          *args, entry['file']], capture_output=True, text=True, cwd=d)
    try:
        ast = json.loads(out.stdout)
    except Exception:
        return entry['file'], [('error', '', 0, out.stderr[:300])]
    fl = FileLint(entry['file'], ast, layouts(lay))
    fl.ast_top = ast.get('inner', [])
    fl.run()
    return entry['file'], fl.findings


def shown(path):
    """path relative to the current folder when it is inside it"""
    rel = os.path.relpath(path)
    return path if rel.startswith('..') else rel


def baseline_key(line):
    """a finding's line without its line number and its files' folders"""
    m = re.match(r'^(\S+?):\d+: (.*)$', line.strip())
    if not m:
        return None
    rest = re.sub(r'(?:[^\s:@]*/)+([^/\s:]+)', r'\1', m.group(2))
    return os.path.basename(m.group(1)) + ': ' + rest


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ('-h', '--help'):
        print(__doc__)
        return
    known = None
    if sys.argv[1] == '--baseline':
        with open(sys.argv[2]) as f:
            known = {baseline_key(l) for l in f} - {None}
        del sys.argv[1:3]
    if sys.argv[1] == '--file':
        f = os.path.abspath(sys.argv[2])
        _, finds = lint({'command': f'clang -c {f}', 'file': f, 'directory': os.path.dirname(f)})
        for k, fn, line, msg in finds:
            print(f'{line}: {k}: {fn}: {msg}')
        return
    build = sys.argv[1]
    filt = sys.argv[2] if len(sys.argv) > 2 else ''
    cc = json.load(open(os.path.join(build, 'compile_commands.json')))
    entries, seen_files = [], set()
    for e in cc:
        if filt in e['file'] and e['file'] not in seen_files:
            seen_files.add(e['file'])
            entries.append(e)
    total = left = 0
    with ProcessPoolExecutor() as ex:
        for f, finds in sorted(ex.map(lint, entries)):
            seen = set()
            for k, fn, line, msg in finds:
                if (k, line, msg) in seen:
                    continue
                seen.add((k, line, msg))
                total += 1
                msg = re.sub(r'unnamed@(\S+?)(:\d+:\d+)', lambda m: 'unnamed@' + shown(m.group(1)) + m.group(2), msg)
                out = f'{shown(f)}:{line}: {k}: {fn}: {msg}'
                if known is not None and baseline_key(out) in known:
                    continue
                left += 1
                print(out)
    if known is None:
        print(f'{total} finding(s) in {len(entries)} file(s)', file=sys.stderr)
    else:
        print(f'{left} finding(s) not in the baseline, of {total}, in {len(entries)} file(s)', file=sys.stderr)
        sys.exit(1 if left else 0)


if __name__ == '__main__':
    main()
