"""Reads and edits the Unity YAML of a ScriptableObject asset, changing only what changed (DivSyn Writer, Dec 2026).

load() turns the asset's MonoBehaviour into plain values (dicts in file order, lists, strings; a reference is
{"fileID", "guid", "type"}) and remembers which lines each value came from. update() takes the edited values and writes
the asset again: a value that didn't change keeps its exact lines (Unity's quoting, line wrapping and number format),
so a save shows in git as just the fields that were edited. Changed values are written the way Unity writes them:
"- " items at the key's indent, {fileID: ..} references and {x: .., y: ..} vectors on one line, empty lists as [],
strings plain when safe, else quoted (non-ASCII escaped, as Unity does).

Numbers sent as JSON numbers are written plain; strings are quoted when they could be read as something else.
Standard library only.
"""
from __future__ import annotations

import math
import re

_KEY_RE = re.compile(r"^((?:[^\s:'\"{}\[\],#][^:]*?)|'[^']*'|\"[^\"]*\"):(?:[ \t]+(.*)|)$")
# Unity writes number- and boolean-looking strings plain (no asset in the project quotes one): only ~ needs quotes.
_RESERVED = re.compile(r"^~$")
FLOW_KEYSETS = [("fileID",), ("fileID", "guid", "type"), ("x", "y"), ("x", "y", "z"), ("x", "y", "z", "w"),
                ("r", "g", "b", "a"), ("x", "y", "width", "height"), ("class", "ns", "asm")]


class YamlError(ValueError):
    pass


# ---- nodes ---------------------------------------------------------------------------------------------------
class Node:
    raw: list[str]                 # the node's own lines (for an entry: from its "key:" line on)


class Scalar(Node):
    def __init__(self, value: str, raw: list[str]):
        self.value, self.raw = value, raw

    def json(self):
        return self.value


class Flow(Node):
    def __init__(self, value, raw: list[str]):
        self.value, self.raw = value, raw

    def json(self):
        return self.value


class Map(Node):
    def __init__(self, entries: list, raw: list[str]):
        self.entries = entries     # [(key, node, raw lines of the entry)]
        self.raw = raw

    def json(self):
        return {k: n.json() for k, n, _ in self.entries}

    def get(self, key):
        for k, n, raw in self.entries:
            if k == key:
                return n, raw
        return None, None


class Seq(Node):
    def __init__(self, items: list, raw: list[str]):
        self.items = items         # [(node, raw lines of the item, starting "- ")]
        self.raw = raw

    def json(self):
        return [n.json() for n, _ in self.items]


# ---- reading ---------------------------------------------------------------------------------------------------
def _ind(line: str) -> int:
    return len(line) - len(line.lstrip(" "))


def _blank(line: str) -> bool:
    return not line.strip()


def _is_item(line: str, indent: int) -> bool:
    return _ind(line) == indent and (line[indent:indent + 2] == "- " or line[indent:].rstrip() == "-")


def _parse_map(L: list[str], i: int, end: int, indent: int) -> tuple[Map, int]:
    """Empty lines before an entry belong to it; empty lines after the last one are left to the caller."""
    entries, start, last = [], i, i
    while i < end:
        s = i
        while i < end and _blank(L[i]):
            i += 1
        if i >= end:
            break
        line = L[i]
        ind = _ind(line)
        if ind < indent or (ind == indent and _is_item(line, indent)):
            break
        if ind > indent:
            raise YamlError(f"line {i + 1}: unexpected indent")
        m = _KEY_RE.match(line[ind:].rstrip("\r"))
        if not m:
            raise YamlError(f"line {i + 1}: expected 'key: value', got {line.strip()[:60]!r}")
        key = m.group(1)
        if key[:1] in "'\"":
            key = key[1:-1]
        node, i = _parse_value(L, i, end, indent, m.group(2) or "")
        entries.append((key, node, L[s:i]))
        last = i
    return Map(entries, L[start:last]), last


def _parse_value(L: list[str], i: int, end: int, indent: int, rest: str) -> tuple[Node, int]:
    """The value of the key on line i (at indent), whose text after the colon is rest."""
    rest = rest.rstrip("\r")
    if rest.strip() == "":
        j = i + 1
        if j < end and _is_item(L[j], indent):
            seq, k = _parse_seq(L, j, end, indent)
            return seq, k
        if j < end and not _blank(L[j]) and _ind(L[j]) > indent:
            if _is_item(L[j], _ind(L[j])):
                return _parse_seq(L, j, end, _ind(L[j]))
            mp, k = _parse_map(L, j, end, _ind(L[j]))
            return mp, k
        return Scalar("", L[i:i + 1]), i + 1
    return _parse_inline(L, i, end, indent, rest)


def _parse_inline(L, i, end, indent, rest) -> tuple[Node, int]:
    """A scalar or flow collection starting on line i, possibly continued on deeper lines."""
    j = i + 1
    first = rest.lstrip()
    if first[:1] in "{[":
        text = first
        while _unbalanced(text) and j < end:
            text += " " + L[j].strip()
            j += 1
        value, _ = _flow(text, 0)
        return Flow(value, L[i:j]), j
    if first[:1] == '"':
        text = first
        while not _closed_double(text) and j < end:
            text += "\n" + L[j].strip()
            j += 1
        return Scalar(_double(text), L[i:j]), j
    if first[:1] == "'":
        text = first
        while not _closed_single(text) and j < end:
            text += "\n" + L[j].strip()
            j += 1
        return Scalar(_single(text), L[i:j]), j
    # plain: continues on deeper-indented lines (an empty line between them is a line break)
    parts = [first.rstrip()]
    k, blanks = j, 0
    while k < end:
        if _blank(L[k]):
            blanks += 1
            k += 1
            continue
        if _ind(L[k]) <= indent:
            break
        parts.extend([""] * blanks)
        blanks = 0
        parts.append(L[k].strip())
        k += 1
        j = k
    return Scalar(_fold("\n".join(parts)), L[i:j]), j


def _parse_seq(L: list[str], i: int, end: int, indent: int) -> tuple[Seq, int]:
    items, start, last = [], i, i
    while i < end:
        s = i
        while i < end and _blank(L[i]):
            i += 1
        if i >= end:
            break
        line = L[i]
        if not _is_item(line, indent):
            break
        rest = line[indent + 2:].rstrip("\r") if line[indent:indent + 2] == "- " else ""
        if rest.strip() == "":
            j = i + 1
            if j < end and not _blank(L[j]) and _ind(L[j]) > indent:
                node, i = _parse_map(L, j, end, _ind(L[j]))
            else:
                node, i = Scalar("", L[i:i + 1]), i + 1
        elif _KEY_RE.match(rest.strip()) and rest.strip()[:1] not in "{['\"":
            # "- key: value" starts a mapping whose keys sit at indent + 2: read it with the dash as spaces
            view = L[:i] + [" " * (indent + 2) + rest] + L[i + 1:end]      # (line i, not s: blank lines may precede)
            node, i = _parse_map(view, i, end, indent + 2)
        else:
            node, i = _parse_inline(L, i, end, indent, rest)
        items.append((node, L[s:i]))
        last = i
    return Seq(items, L[start:last]), last


def _unbalanced(text: str) -> bool:
    depth, quote = 0, None
    for ch in text:
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
    return depth > 0


def _closed_double(text: str) -> bool:
    i = 1
    while i < len(text):
        if text[i] == "\\":
            i += 2
            continue
        if text[i] == '"':
            return True
        i += 1
    return False


def _closed_single(text: str) -> bool:
    i = 1
    while i < len(text):
        if text[i] == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            return True
        i += 1
    return False


def _fold(raw: str) -> str:
    """YAML line folding: one line break becomes a space, an empty line a newline."""
    lines = raw.split("\n")
    if len(lines) == 1:
        return raw
    out = lines[0].rstrip(" ")
    empties = 0
    for ln in lines[1:]:
        s = ln.strip(" ")
        if not s:
            empties += 1
            continue
        if empties:
            out += "\n" * empties
            empties = 0
        else:
            out += " "
        out += s
    return out


_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\", "/": "/", "0": "\0", " ": " ", "a": "\a",
            "b": "\b", "e": "\x1b", "f": "\f", "v": "\v", "N": "\x85", "_": "\xa0", "L": " ", "P": " "}


def _double(text: str) -> str:
    end = 1
    while end < len(text):
        if text[end] == "\\":
            end += 2
            continue
        if text[end] == '"':
            break
        end += 1
    raw = text[1:end]
    raw = re.sub(r"\\\n\s*", "", raw)          # an escaped line break joins the lines without a space
    raw = _fold(raw)
    out, i = [], 0
    while i < len(raw):
        ch = raw[i]
        if ch != "\\" or i + 1 >= len(raw):
            out.append(ch)
            i += 1
            continue
        nxt = raw[i + 1]
        if nxt == "x":
            out.append(chr(int(raw[i + 2:i + 4], 16)))
            i += 4
        elif nxt == "u":
            out.append(chr(int(raw[i + 2:i + 6], 16)))
            i += 6
        elif nxt == "U":
            out.append(chr(int(raw[i + 2:i + 10], 16)))
            i += 10
        else:
            out.append(_ESCAPES.get(nxt, nxt))
            i += 2
    return "".join(out)


def _single(text: str) -> str:
    i, end = 1, len(text)
    while i < len(text):
        if text[i] == "'":
            if i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            end = i
            break
        i += 1
    return _fold(text[1:end]).replace("''", "'")


def _flow(text: str, i: int):
    while i < len(text) and text[i] == " ":
        i += 1
    if i >= len(text):
        return "", i
    ch = text[i]
    if ch == "{":
        out = {}
        i += 1
        while True:
            while i < len(text) and text[i] in " ,":
                i += 1
            if i >= len(text) or text[i] == "}":
                return out, i + 1
            j = i
            while j < len(text) and text[j] not in ":,}":
                j += 1
            key = text[i:j].strip()
            if j < len(text) and text[j] == ":":
                value, i = _flow(text, j + 1)
            else:
                value, i = "", j
            out[key] = value
    if ch == "[":
        out = []
        i += 1
        while True:
            while i < len(text) and text[i] in " ,":
                i += 1
            if i >= len(text) or text[i] == "]":
                return out, i + 1
            value, i = _flow(text, i)
            out.append(value)
    if ch == '"':
        j = i + 1
        while j < len(text):
            if text[j] == "\\":
                j += 2
                continue
            if text[j] == '"':
                break
            j += 1
        return _double(text[i:j + 1]), j + 1
    if ch == "'":
        j = i + 1
        while j < len(text):
            if text[j] == "'":
                if j + 1 < len(text) and text[j + 1] == "'":
                    j += 2
                    continue
                break
            j += 1
        return _single(text[i:j + 1]), j + 1
    j = i
    while j < len(text) and text[j] not in ",}]":
        j += 1
    return text[i:j].strip(), j


# ---- the document ----------------------------------------------------------------------------------------------
class Doc:
    """One .asset file: its header lines, the MonoBehaviour map, and whatever follows (kept as it is)."""

    def __init__(self, text: str):
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.bom = text.startswith("﻿")
        body = text[1:] if self.bom else text
        self.final_newline = body.endswith("\n")
        lines = body.replace("\r\n", "\n").split("\n")
        if self.final_newline:
            lines = lines[:-1]
        start = next((i for i, ln in enumerate(lines) if ln.startswith("--- ")), None)
        if start is None or start + 1 >= len(lines) or not lines[start + 1].rstrip().endswith(":"):
            raise YamlError("not a Unity asset (no '--- !u!' document)")
        end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("--- ")), len(lines))
        self.head = lines[:start + 2]                       # ... "--- !u!114 &11400000", "MonoBehaviour:"
        self.root, stop = _parse_map(lines, start + 2, end, 2)
        if stop < end and any(not _blank(ln) for ln in lines[stop:end]):
            raise YamlError(f"line {stop + 1}: couldn't read the asset from here on")
        self.tail = lines[stop:]                            # empty lines after the fields, other documents

    def values(self) -> dict:
        return self.root.json()

    def update(self, values: dict) -> tuple[str, list[str]]:
        """The asset's text with these values, and the top-level keys that changed."""
        changed = [k for k in values if not _same(self.root.get(k)[0], values[k])]
        missing = [k for k, _, _ in self.root.entries if k not in values]
        if missing:
            raise YamlError(f"the edit leaves out {', '.join(missing[:5])} (refusing to drop fields)")
        body = _render_map_body(values, 2, self.root)
        lines = self.head + body + self.tail
        text = self.newline.join(lines) + (self.newline if self.final_newline else "")
        return ("﻿" if self.bom else "") + text, changed


def load(text: str) -> Doc:
    return Doc(text)


# ---- writing ---------------------------------------------------------------------------------------------------
def _canon(v):
    """Values compared and written the way they read back: numbers as Unity writes them, everything else as is."""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            raise YamlError("not a number")
        if v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return repr(v).replace("e-0", "e-").replace("e+0", "e+")
    if isinstance(v, dict):
        return {k: _canon(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_canon(x) for x in v]
    if v is None:
        return ""
    return v


def _same(node: Node | None, value) -> bool:
    return node is not None and node.json() == _canon(value)


def _is_flow(value: dict, old: Node | None) -> bool:
    if isinstance(old, Flow):
        return True
    if isinstance(old, Map):
        return False
    if not value:
        return True
    return tuple(value.keys()) in FLOW_KEYSETS and all(not isinstance(v, (dict, list)) for v in value.values())


def _scalar(v) -> str:
    """A scalar on one line (flow collections; numbers)."""
    return "\n".join(_emit(v, 0, 0, flow=True, width=10 ** 9))


_INDICATORS = set("#,[]{}&*!|>'\"%@`")


def _style(s: str, flow: bool) -> str:
    """The style libyaml (Unity's YAML writer) picks for a string: plain, single or double (yaml_emitter_analyze_scalar)."""
    if s == "":
        return "single" if flow else "plain"
    flow_ind = block_ind = False
    special = space_break = break_space = False
    n = len(s)
    for i, c in enumerate(s):
        nxt_blank = i + 1 >= n or s[i + 1] in " \t\n"
        if i == 0:
            if c in _INDICATORS:
                flow_ind = block_ind = True
            if c in "?:":
                flow_ind = True
                if nxt_blank:
                    block_ind = True
            if c == "-" and nxt_blank:
                flow_ind = block_ind = True
        else:
            if c in ",?[]{}":
                flow_ind = True
            if c == ":":
                flow_ind = True
                if nxt_blank:
                    block_ind = True
            if c == "#" and s[i - 1] in " \t\n":
                flow_ind = block_ind = True
        if c != "\n" and not (32 <= ord(c) < 127):
            special = True
        if c == " " and i + 1 < n and s[i + 1] == "\n":
            space_break = True
        if c == "\n" and i + 1 < n and s[i + 1] == " ":
            break_space = True
    if n >= 3 and s[:3] in ("---", "...") and (n == 3 or s[3] in " \t\n"):
        flow_ind = block_ind = True
    if special or space_break or break_space:
        return "double"
    plain_ok = not (s[0] in " \n" or s[-1] in " \n" or "\n" in s or (flow_ind if flow else block_ind)
                    or _RESERVED.match(s))
    return "plain" if plain_ok else "single"


_DQ_ESC = {"\0": "0", "\a": "a", "\b": "b", "\t": "t", "\n": "n", "\v": "v", "\f": "f", "\r": "r", "\x1b": "e",
           '"': '"', "\\": "\\", "\x85": "N", "\xa0": "_", "\u2028": "L", "\u2029": "P"}


def _emit(v, col: int, indent: int, flow: bool = False, width: int = 79) -> list[str]:
    """A scalar as libyaml writes it, starting at column col: lines, the first one continuing the current line.
    Long text breaks at a space once the line is 80 characters or longer (measured on the project's assets: Unity
    never breaks before column 80 and always from there on); continuation lines start at indent."""
    if isinstance(v, (bool, int, float)):
        return [_canon(v)]
    s = ("" if v is None else str(v)).replace("\r\n", "\n")
    style = _style(s, flow)
    lines, cur = [], []
    n = len(s)

    def newline(pad=True):
        nonlocal col
        lines.append("".join(cur))
        cur.clear()
        if pad:
            cur.append(" " * indent)
            col = indent
        # a line break that is part of the text doesn't restart Unity's column count (see below)

    if style == "plain":
        spaces = False
        for i, c in enumerate(s):
            if c == " ":
                if not spaces and col > width and not (i + 1 < n and s[i + 1] == " "):
                    newline()
                else:
                    cur.append(c)
                    col += 1
                spaces = True
            else:
                cur.append(c)
                col += 1
                spaces = False
    elif style == "single":
        cur.append("'")
        col += 1
        spaces = breaks = False
        for i, c in enumerate(s):
            if c == " ":
                if not spaces and col > width and 0 < i < n - 1 and s[i + 1] != " ":
                    newline()
                else:
                    cur.append(c)
                    col += 1
                spaces = True
            elif c == "\n":
                if not breaks:
                    newline(pad=False)
                newline(pad=False)
                breaks = True
            else:
                if breaks:
                    # Unity keeps counting columns across the text's own line breaks and adds the indent: the line
                    # after a paragraph break wraps early. This matches the Notes Unity wrote (Dec 2026).
                    cur.append(" " * indent)
                    col += indent
                if c == "'":
                    cur.append("''")
                    col += 2
                else:
                    cur.append(c)
                    col += 1
                spaces = breaks = False
        if breaks:
            cur.append(" " * indent)
            col = indent
        cur.append("'")
    else:
        cur.append('"')
        col += 1
        spaces = False
        for i, c in enumerate(s):
            o = ord(c)
            if c in _DQ_ESC or not (32 <= o < 127):
                if c in _DQ_ESC:
                    e = "\\" + _DQ_ESC[c]
                elif o <= 0xFF:
                    e = f"\\x{o:02X}"
                elif o <= 0xFFFF:
                    e = f"\\u{o:04X}"
                else:
                    e = f"\\U{o:08X}"
                cur.append(e)
                col += len(e)
                spaces = False
            elif c == " ":
                if not spaces and col > width and 0 < i < n - 1:
                    newline()
                    if s[i + 1] == " ":
                        cur.append("\\")
                        col += 1
                else:
                    cur.append(c)
                    col += 1
                spaces = True
            else:
                cur.append(c)
                col += 1
                spaces = False
        cur.append('"')
    lines.append("".join(cur))
    return lines


def _flow_text(v) -> str:
    if isinstance(v, dict):
        return "{" + ", ".join(f"{k}: {_flow_text(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ", ".join(_flow_text(x) for x in v) + "]"
    return _scalar(v)


def _render_entry(key: str, value, indent: int, old: Node | None, old_raw: list[str] | None) -> list[str]:
    if old_raw is not None and _same(old, value):
        return list(old_raw)
    sp = " " * indent
    if isinstance(value, dict):
        if _is_flow(value, old):
            return [f"{sp}{key}: {_flow_text(value)}"]
        return [f"{sp}{key}:"] + _render_map_body(value, indent + 2, old if isinstance(old, Map) else None)
    if isinstance(value, list):
        if not value:
            return [f"{sp}{key}: []"]
        return [f"{sp}{key}:"] + _render_seq(value, indent, old if isinstance(old, Seq) else None)
    head = f"{sp}{key}:"
    lines = _emit(value, len(head) + 1, indent + 2)
    return [head + " " + lines[0]] + lines[1:]


def _render_map_body(values: dict, indent: int, old: Map | None) -> list[str]:
    out: list[str] = []
    for k, v in values.items():
        node, raw = old.get(k) if old is not None else (None, None)
        if raw is not None and _ind(next((r for r in raw if r.strip()), raw[0])) != indent:
            raw = None                                  # lines from another depth can't be reused here
        out += _render_entry(k, v, indent, node, raw)
    return out


def _render_seq(values: list, indent: int, old: Seq | None) -> list[str]:
    out: list[str] = []
    olds = list(old.items) if old is not None else []
    used = set()
    for i, v in enumerate(values):
        # an unchanged item keeps its lines: the one at the same place, else an equal one elsewhere (moved)
        pick = None
        if i < len(olds) and i not in used and _same(olds[i][0], v):
            pick = i
        else:
            pick = next((j for j, (n, _) in enumerate(olds) if j not in used and _same(n, v)), None)
        if pick is not None:
            used.add(pick)
            out += list(olds[pick][1])
            continue
        prev = olds[i][0] if i < len(olds) and i not in used else None
        out += _render_item(v, indent, prev)
    return out


def _render_item(v, indent: int, old: Node | None) -> list[str]:
    sp = " " * indent
    if isinstance(v, dict):
        if _is_flow(v, old) and not isinstance(old, Map):
            return [f"{sp}- {_flow_text(v)}"]
        body = _render_map_body(v, indent + 2, old if isinstance(old, Map) else None)
        if not body:
            return [f"{sp}- {{}}"]
        first = body[0]
        body[0] = sp + "- " + first[indent + 2:]
        return body
    if isinstance(v, list):
        return [f"{sp}- {_flow_text(v)}"]
    lines = _emit(v, indent + 2, indent + 2)
    return [f"{sp}- " + lines[0]] + lines[1:]
