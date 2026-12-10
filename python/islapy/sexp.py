"""A reader for Isla's trace text: S-expressions to nested tuples of strings.

Atoms are kept exactly as written, so they stay distinct:
``|x10|`` (quoted symbol), ``nil``, ``v12``, ``#x0003``, ``"riscv_insts.sail:12"``.
Isla writes ``|...|`` and ``"..."`` without escapes. Its ``; file 1:2 - 3:4``
location comments can be followed by closing parens on the same line, so a
comment ends at a newline or a ``)``.

>>> parse('(trace (read-reg |x11| nil v1) (branch 0 "f.sail"))')
(('trace', ('read-reg', '|x11|', 'nil', 'v1'), ('branch', '0', '"f.sail"')),)
"""

import re

type SExp = str | tuple[SExp, ...]

_TOKEN = re.compile(r'\s+|;[^\n)]*|(\()|(\))|("[^"]*"|\|[^|]*\||[^\s()";|]+)')


def parse(text: str) -> tuple[SExp, ...]:
    """Every top-level form in ``text``, e.g. one per ``footprint`` trace."""
    stack: list[list[SExp]] = [[]]
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if m is None:
            raise ValueError(f"unexpected {text[pos : pos + 20]!r} at offset {pos}")
        pos = m.end()
        open_, close, atom = m.groups()
        if open_:
            stack.append([])
        elif close:
            if len(stack) == 1:
                raise ValueError(f"unbalanced ')' at offset {m.start()}")
            form = tuple(stack.pop())
            stack[-1].append(form)
        elif atom:
            stack[-1].append(atom)
    if len(stack) != 1:
        raise ValueError("unbalanced '(' at end of input")
    return tuple(stack[0])
