"""Bounded KiCad S-expression reader shared by board and footprint importers."""
from __future__ import annotations

import re
from typing import Iterator

# A 10k-component, two-pad KiCad board is already close to one million S-expression
# tokens. Keep a finite parser budget, but allow ordinary board-scale designs.
MAX_NODES = 2_000_000
MAX_DEPTH = 200
_TOKEN = re.compile(r'\s*(?:;[^\r\n]*|("(?:\\.|[^"\\])*")|([^\s()"]+)|(\()|(\)))')

class KicadImportError(ValueError):
    """Malformed, unsupported, or excessive KiCad input."""


def _decode_quoted(value: str) -> str:
    """Decode KiCad byte escapes before interpreting the result as UTF-8."""
    source = value[1:-1].encode("utf-8")
    decoded = bytearray()
    index = 0
    simple = {ord('"'): ord('"'), ord('\\'): ord('\\'), ord('a'): 7, ord('b'): 8,
              ord('f'): 12, ord('n'): 10, ord('r'): 13, ord('t'): 9, ord('v'): 11}
    while index < len(source):
        current = source[index]
        if current != ord('\\'):
            decoded.append(current)
            index += 1
            continue
        index += 1
        if index == len(source):
            raise KicadImportError("Unterminated KiCad string escape")
        escape = source[index]
        if escape in simple:
            decoded.append(simple[escape])
            index += 1
        elif escape == ord('x'):
            digits = source[index + 1:index + 3]
            length = 0
            while length < len(digits) and chr(digits[length]) in "0123456789abcdefABCDEF":
                length += 1
            if length == 0:
                raise KicadImportError("Invalid KiCad hex string escape")
            decoded.append(int(digits[:length], 16))
            index += length + 1
        elif ord('0') <= escape <= ord('7'):
            digits = source[index:index + 3]
            length = 0
            while length < len(digits) and ord('0') <= digits[length] <= ord('7'):
                length += 1
            decoded.append(int(digits[:length], 8) & 0xFF)
            index += length
        else:
            raise KicadImportError("Unsupported KiCad string escape")
    try:
        return decoded.decode("utf-8")
    except UnicodeDecodeError as error:
        raise KicadImportError("KiCad string escape does not produce valid UTF-8") from error


def _tokens(text: str) -> Iterator[tuple[str, str]]:
    position = 0
    while position < len(text):
        match = _TOKEN.match(text, position)
        if not match:
            if text[position:].isspace():
                return
            raise KicadImportError("Unexpected token in KiCad board file")
        position = match.end()
        quoted, atom, open_paren, close_paren = match.groups()
        if quoted is not None:
            yield "value", _decode_quoted(quoted)
        elif atom is not None: yield "value", atom
        elif open_paren: yield "open", "("
        elif close_paren: yield "close", ")"


def _parse(text: str) -> list[object]:
    root: list[object] = []
    stack = [root]
    count = 0
    for kind, token in _tokens(text):
        count += 1
        if count > MAX_NODES: raise KicadImportError("KiCad board has too many syntax nodes")
        if kind == "open":
            if len(stack) >= MAX_DEPTH: raise KicadImportError("KiCad board nesting is too deep")
            nested: list[object] = []; stack[-1].append(nested); stack.append(nested)
        elif kind == "close":
            if len(stack) == 1: raise KicadImportError("Unbalanced closing parenthesis")
            stack.pop()
        else: stack[-1].append(token)
    if len(stack) != 1 or len(root) != 1 or not isinstance(root[0], list): raise KicadImportError("Invalid KiCad S-expression")
    return root[0]


def _entries(tree: list[object], name: str) -> list[list[object]]:
    return [item for item in tree[1:] if isinstance(item, list) and item and item[0] == name]


def _one(tree: list[object], name: str) -> list[object] | None:
    return next(iter(_entries(tree, name)), None)


