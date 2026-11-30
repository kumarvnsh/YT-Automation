"""Small, dependency-free syntax highlighter for Debug and Chill code snippets.

It only has to make short snippets (C#, Python, JS, shell, Rust, Go) look like they sit in an editor, so it
colours comments, strings, numbers, keywords, types and calls. Wrong colours are harmless; the text is
never changed.
"""
from __future__ import annotations

import re
from html import escape

KEYWORDS = set('''
abstract as async await base bool break byte case catch char class const continue def default delegate do
double elif else enum event except export extends false final finally float fn for foreach from func function
get go if impl implements import in int interface internal is lambda let long match mod mut namespace new nil
None not null object operator or out override package pass private protected pub public raise readonly ref
return sealed self set static string struct super switch this throw true True False try type typeof use using
var virtual void while with yield echo sudo
'''.split())
TOKEN = re.compile(r'(?P<com>//[^\n]*|#(?!\w*\()[^\n]*|/\*.*?\*/|--[^\n]*)'
                   r'|(?P<str>"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\'|`[^`]*`)'
                   r'|(?P<num>\b\d+(?:\.\d+)?[fFdDmMuUlL]?\b)'
                   r'|(?P<word>[A-Za-z_][A-Za-z0-9_]*)'
                   r'|(?P<space>[ \t]+)'
                   r'|(?P<nl>\n)'
                   r'|(?P<other>.)', re.S)
COLOURS = {'com': '#8b949e', 'str': '#a5d6ff', 'num': '#79c0ff', 'kw': '#ff7b72', 'type': '#ffa657',
           'fn': '#d2a8ff', 'prompt': '#3fb950', 'plain': '#e6edf3', 'punct': '#c9d1d9'}


def tokens(code: str) -> list[list[tuple[str, str]]]:
    """Lines of (kind, text) pairs."""
    lines: list[list[tuple[str, str]]] = [[]]
    for m in TOKEN.finditer(code.replace('\r\n', '\n').replace('\t', '    ')):
        kind, text = m.lastgroup, m.group()
        if kind == 'nl':
            lines.append([])
            continue
        if kind == 'word':
            after = code[m.end():m.end() + 1]
            kind = 'kw' if text in KEYWORDS else 'fn' if after == '(' else 'type' if text[0].isupper() else 'plain'
        elif kind == 'other':
            kind = 'prompt' if text == '$' and not lines[-1] else 'punct'
        elif kind == 'space':
            kind = 'plain'
        # a comment that spans lines is split so every line keeps its colour
        parts = text.split('\n')
        for i, part in enumerate(parts):
            if i:
                lines.append([])
            if part:
                lines[-1].append((kind, part))
    return lines


def html(code: str, numbers: bool = True) -> str:
    """Static highlighted HTML (image posts and carousels)."""
    rows = []
    for i, line in enumerate(tokens(code), 1):
        body = ''.join(f'<span style="color:{COLOURS[k]}">{escape(t)}</span>' for k, t in line) or '&nbsp;'
        gutter = f'<span class="ln">{i}</span>' if numbers else ''
        rows.append(f'<div class="cl">{gutter}<span class="cc">{body}</span></div>')
    return ''.join(rows)
