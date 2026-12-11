"""Reads the game's C# scripts and describes what Unity saves in each data asset (DivSyn Writer, Dec 2026).

The data tabs (Characters, Classes, Powers...) build their forms from this, so a field added to a script shows up in
the writer without changing the writer. For every class it lists the fields Unity serializes, in order, with what the
Inspector shows for them: label ([LabelText] or the name in words), tooltip, header / Odin group, range, multi-line,
read-only, hidden, ShowIf / HideIf, and the content pickers ([YarnNodeName], [MusicTrack], ...). Enums come with their
values. It reads the source the way Unity's serializer sees it: public fields and [SerializeField] / [SerializeReference]
ones, not static / const / readonly / [NonSerialized]; a class field only when the class is [Serializable] (or a
UnityEngine.Object, which is saved as a reference).

Not a C# compiler: it understands declarations, attributes and initializers, and skips method and property bodies.
Standard library only.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

PRIMITIVES = {
    "int": "int", "uint": "int", "long": "int", "ulong": "int", "short": "int", "ushort": "int", "byte": "int",
    "sbyte": "int", "float": "float", "double": "float", "decimal": "float", "bool": "bool", "string": "string",
    "char": "string", "System.String": "string", "Int32": "int", "Single": "float", "Boolean": "bool",
}
# Unity value types saved inline as {x: .., y: ..}.
VALUE_STRUCTS = {
    "Vector2": ["x", "y"], "Vector2Int": ["x", "y"], "Vector3": ["x", "y", "z"], "Vector3Int": ["x", "y", "z"],
    "Vector4": ["x", "y", "z", "w"], "Quaternion": ["x", "y", "z", "w"], "Color": ["r", "g", "b", "a"],
    "Color32": ["r", "g", "b", "a"], "Rect": ["x", "y", "width", "height"], "RectInt": ["x", "y", "width", "height"],
}
# UnityEngine.Object types saved as {fileID, guid, type}: what kind of file they point at.
OBJECT_KINDS = {
    "Sprite": "sprite", "Texture": "texture", "Texture2D": "texture", "GameObject": "prefab", "Transform": "prefab",
    "AudioClip": "audio", "RuntimeAnimatorController": "animator", "AnimatorController": "animator",
    "AnimatorOverrideController": "animator", "Material": "material", "TextAsset": "text", "Font": "font",
    "TMP_FontAsset": "font", "ScriptableObject": "asset", "Object": "object", "UnityEngine.Object": "object",
    "Shader": "shader", "Mesh": "mesh", "AnimationClip": "animation", "TileBase": "asset", "Tile": "asset",
    "YarnProject": "asset", "VolumeProfile": "asset",
}
UNSERIALIZED_GENERICS = ("Dictionary", "HashSet", "Queue", "Stack", "Func", "Action", "IEnumerable", "IList",
                         "IReadOnlyList", "IDictionary", "Lazy", "Nullable")
MODIFIERS = {"public", "private", "protected", "internal", "static", "readonly", "const", "new", "volatile", "fixed",
             "unsafe", "virtual", "override", "abstract", "sealed", "extern", "partial", "async", "required"}
PICKERS = {"YarnNodeName": "yarnNode", "SceneName": "scene", "ProgressKey": "progressKey", "CharacterId": "characterId",
           "WorldMapLocation": "worldMap", "BattleScenarioId": "battleScenario", "NoteId": "noteId",
           "MusicTrack": "music", "InteractionTarget": "interactionTarget"}


@dataclass
class Field:
    name: str
    type: str                      # as written, e.g. List<PowerLevelUnlock>
    attrs: dict = field(default_factory=dict)
    init: str = ""                 # initializer text, if any
    order: int = 0


@dataclass
class TypeDef:
    full: str                      # Namespace.Outer.Name
    name: str
    kind: str                      # class / struct / enum / interface
    ns: str
    outer: str                     # full name of the enclosing type, or ""
    bases: list = field(default_factory=list)
    attrs: dict = field(default_factory=dict)
    fields: list = field(default_factory=list)
    members: list = field(default_factory=list)     # enums: [(name, value, label)]
    consts: dict = field(default_factory=dict)
    file: str = ""
    abstract: bool = False
    props: dict = field(default_factory=dict)        # bool Name => expression (for ShowIf / HideIf)


# ---- reading source ----------------------------------------------------------------------------------------------
def _strip(src: str) -> str:
    """Comments and preprocessor lines removed; strings kept (attribute texts live in them)."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif c == "/" and i + 1 < n and src[i + 1] == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
        elif c == '"' or (c == "@" and i + 1 < n and src[i + 1] == '"') or (c == "$" and i + 1 < n and src[i + 1] == '"'):
            j = _string_end(src, i)
            out.append(src[i:j])
            i = j
        elif c == "'":
            j = i + 1
            while j < n and src[j] != "'":
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    text = "".join(out)
    return "\n".join("" if ln.lstrip().startswith("#") else ln for ln in text.split("\n"))


def _string_end(s: str, i: int) -> int:
    verbatim = s[i] == "@" or s.startswith('$@', i) or s.startswith('@$', i)
    while s[i] != '"':
        i += 1
    i += 1
    while i < len(s):
        if verbatim:
            if s[i] == '"':
                if i + 1 < len(s) and s[i + 1] == '"':
                    i += 2
                    continue
                return i + 1
        else:
            if s[i] == "\\":
                i += 2
                continue
            if s[i] == '"':
                return i + 1
        i += 1
    return i


def _skip_ws(s: str, i: int) -> int:
    while i < len(s) and s[i] in " \t\r\n":
        i += 1
    return i


def _match(s: str, i: int, open_c: str, close_c: str) -> int:
    """Index just past the bracket matching s[i] (strings and char literals skipped)."""
    depth = 0
    while i < len(s):
        c = s[i]
        if c == '"' or (c in "@$" and i + 1 < len(s) and s[i + 1] in '"@$'):
            i = _string_end(s, i)
            continue
        if c == "'":
            j = i + 1
            while j < len(s) and s[j] != "'":
                j += 2 if s[j] == "\\" else 1
            i = j + 1
            continue
        if c == open_c:
            depth += 1
        elif c == close_c:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(s)


def _split_top(s: str, sep: str = ",") -> list[str]:
    parts, depth, cur, i = [], 0, [], 0
    while i < len(s):
        c = s[i]
        if c == '"':
            j = _string_end(s, i)
            cur.append(s[i:j])
            i = j
            continue
        if c in "([{<":
            depth += 1
        elif c in ")]}>":
            depth -= 1
        if c == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    if "".join(cur).strip():
        parts.append("".join(cur))
    return [p.strip() for p in parts]


_STR_RE = re.compile(r'@?\$?"((?:[^"\\]|\\.|"")*)"')


def _string_value(expr: str) -> str:
    """"a" + "b" -> ab (the attribute texts are written in pieces); nameof(x) -> x."""
    expr = expr.strip()
    m = re.fullmatch(r"nameof\(\s*([\w.]+)\s*\)", expr)
    if m:
        return m.group(1).split(".")[-1]
    parts = _STR_RE.findall(expr)
    if not parts:
        return expr
    return "".join(p.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\").replace('""', '"') for p in parts)


def _parse_attrs(text: str, into: dict) -> None:
    """[A(...), B] into {"A": [args], "B": []}; a target like field: is dropped (into["_target"])."""
    inner = text.strip()[1:-1].strip()
    m = re.match(r"^(field|property|return|type|method|param|assembly|module)\s*:\s*", inner)
    if m:
        into.setdefault("_targets", []).append(m.group(1))
        inner = inner[m.end():]
    for part in _split_top(inner):
        m = re.match(r"^([\w.]+)\s*(\((.*)\))?$", part, re.S)
        if not m:
            continue
        name = m.group(1).split(".")[-1]
        if name.endswith("Attribute"):
            name = name[:-9]
        args = _split_top(m.group(3)) if m.group(3) is not None else []
        into[name] = args


class Source:
    """Every type declared in the given .cs files."""

    def __init__(self):
        self.types: dict[str, TypeDef] = {}
        self.by_name: dict[str, list[str]] = {}

    def add_file(self, path: Path, rel: str = "") -> None:
        try:
            src = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            return
        s = _strip(src)
        self._body(s, 0, len(s), ns="", outer=None, file=rel or str(path))

    # A namespace or type body from i to end.
    def _body(self, s: str, i: int, end: int, ns: str, outer: TypeDef | None, file: str) -> None:
        order = len(outer.fields) if outer else 0
        while True:
            i = _skip_ws(s, i)
            if i >= end:
                return
            if s[i] == "}":
                i += 1
                continue
            if s[i] == ";":
                i += 1
                continue
            attrs: dict = {}
            while i < end and s[i] == "[":
                j = _match(s, i, "[", "]")
                _parse_attrs(s[i:j], attrs)
                i = _skip_ws(s, j)
            if i >= end:
                return
            if re.match(r"(using|extern alias)\b", s[i:i + 12]) and outer is None:
                j = s.find(";", i)
                i = end if j < 0 else j + 1
                continue
            m = re.match(r"namespace\s+([\w.]+)\s*([;{])", s[i:])
            if m:
                name = (ns + "." if ns else "") + m.group(1)
                if m.group(2) == ";":           # file-scoped namespace
                    i += m.end()
                    ns = name
                    continue
                b = i + m.end() - 1
                close = _match(s, b, "{", "}")
                self._body(s, b + 1, close - 1, name, None, file)
                i = close
                continue
            # header: up to ; { or => at top level
            j, depth, saw_eq, saw_paren = i, 0, False, False
            stop = None
            while j < end:
                c = s[j]
                if c == '"' or (c in "@$" and j + 1 < len(s) and s[j + 1] in '"@$'):
                    j = _string_end(s, j)
                    continue
                if c == "'":
                    k = j + 1
                    while k < end and s[k] != "'":
                        k += 2 if s[k] == "\\" else 1
                    j = k + 1
                    continue
                if c in "([":
                    if depth == 0 and c == "(" and not saw_eq:
                        saw_paren = True
                    depth += 1
                elif c in ")]":
                    depth -= 1
                elif depth == 0:
                    if c == "=" and s[j + 1:j + 2] == ">":
                        stop = "=>"
                        break
                    if c == "=" and s[j + 1:j + 2] != "=" and s[j - 1:j] not in "!<>=":
                        saw_eq = True
                    elif c == ";":
                        stop = ";"
                        break
                    elif c == "{":
                        if saw_eq:          # an initializer with braces: new() { ... }
                            j = _match(s, j, "{", "}")
                            continue
                        stop = "{"
                        break
                j += 1
            header = s[i:j].strip()
            if stop is None:
                return
            tm = re.match(r"^((?:\w+\s+)*?)(class|struct|interface|enum|record)\s+(\w+)\s*(<[^>]*>)?\s*(?::\s*([^{]*?))?\s*(where\b.*)?$",
                          header, re.S)
            if stop == "{" and tm and not saw_paren:
                mods = tm.group(1).split()
                kind = tm.group(2)
                name = tm.group(3)
                full = (outer.full + "." if outer else (ns + "." if ns else "")) + name
                bases = [b.strip() for b in _split_top(tm.group(5) or "")]
                td = self.types.get(full)
                if td is None:
                    td = TypeDef(full=full, name=name, kind=kind, ns=ns, outer=outer.full if outer else "", file=file)
                    self.types[full] = td
                    self.by_name.setdefault(name, []).append(full)
                td.bases = td.bases or bases
                td.attrs.update(attrs)
                td.abstract = td.abstract or "abstract" in mods
                close = _match(s, j, "{", "}")
                if kind == "enum":
                    self._enum(td, s[j + 1:close - 1])
                else:
                    self._body(s, j + 1, close - 1, ns, td, file)
                i = close
                continue
            if stop == "{":
                k = _match(s, j, "{", "}")
                # property { get; set; } (= init;)? -- a [field: SerializeField] auto-property is saved
                if outer and not saw_paren and "_targets" in attrs and "field" in attrs["_targets"] and \
                        ("SerializeField" in attrs or "SerializeReference" in attrs):
                    self._field(outer, header, "", attrs, order, backing=True)
                    order += 1
                k2 = _skip_ws(s, k)
                if k2 < end and s[k2] == "=":
                    e = s.find(";", k2)
                    k = end if e < 0 else e + 1
                i = k
                continue
            if stop == "=>":
                e = j
                depth = 0
                while e < end:
                    c = s[e]
                    if c == '"':
                        e = _string_end(s, e)
                        continue
                    if c in "([{":
                        depth += 1
                    elif c in ")]}":
                        depth -= 1
                    elif c == ";" and depth == 0:
                        break
                    e += 1
                pm = re.match(r"^(?:\w+\s+)*bool\s+(\w+)$", header)
                if outer and pm and not saw_paren:
                    outer.props[pm.group(1)] = re.sub(r"\s+", " ", s[j + 2:e]).strip()
                i = e + 1
                continue
            # ; -> a field, a method declaration without body, an event, a delegate
            if outer and not saw_paren and not re.match(r"^(?:\w+\s+)*(event|delegate|operator)\b", header):
                decl, init = header, ""
                if saw_eq:
                    k = _eq_index(header)
                    decl, init = header[:k].strip(), header[k + 1:].strip()
                self._field(outer, decl, init, attrs, order)
                order += 1
            i = j + 1

    def _field(self, td: TypeDef, decl: str, init: str, attrs: dict, order: int, backing: bool = False) -> None:
        words = decl.split()
        mods = set()
        while words and words[0] in MODIFIERS:
            mods.add(words.pop(0))
        rest = " ".join(words)
        if not rest:
            return
        # Type then declarators (a, b): the type ends at the last top-level space before the first name.
        rest = re.sub(r"\s+(?=[<>\[\]?,])", "", rest)       # List < int > [ ] -> List<int>[] (a space after > stays)
        rest = re.sub(r"(?<=[<\[,])\s+", "", rest)
        parts = _split_top(rest)
        first = parts[0]
        m = re.match(r"^(.*\S)\s+(\w+)$", first)
        if not m:
            return
        typ, names = m.group(1), [m.group(2)] + [p.split("=")[0].strip() for p in parts[1:]]
        if "const" in mods:
            if init:
                td.consts[names[0]] = init
            return
        public = "public" in mods
        serialized = ("SerializeField" in attrs or "SerializeReference" in attrs) or (public and not backing)
        if "static" in mods or "readonly" in mods or "NonSerialized" in attrs or not serialized:
            return
        for k, n in enumerate(names):
            fname = f"<{n}>k__BackingField" if backing else n
            td.fields.append(Field(name=fname, type=typ, attrs=dict(attrs), init=init if k == len(names) - 1 else "",
                                   order=order))

    def _enum(self, td: TypeDef, body: str) -> None:
        value = -1
        for part in _split_top(body):
            part = re.sub(r"^\[[^\]]*\]\s*", "", part.strip())
            if not part:
                continue
            m = re.match(r"^(\w+)\s*(?:=\s*(.+))?$", part, re.S)
            if not m:
                continue
            name, expr = m.group(1), m.group(2)
            if expr is not None:
                v = _eval_int(expr, {k: v for k, v, _ in td.members})
                value = v if v is not None else value + 1
            else:
                value += 1
            td.members.append((name, value, _words(name)))

    # ---- lookups ------------------------------------------------------------------------------------------------
    def resolve(self, name: str, ctx: TypeDef | None) -> TypeDef | None:
        name = name.strip().replace("global::", "")
        if name in self.types:
            return self.types[name]
        scope = ctx
        while scope is not None:
            cand = scope.full + "." + name
            if cand in self.types:
                return self.types[cand]
            for b in scope.bases:                       # nested types of a base class
                bt = self.resolve(b, None) if b != name else None
                if bt and bt.full + "." + name in self.types:
                    return self.types[bt.full + "." + name]
            scope = self.types.get(scope.outer) if scope.outer else None
        if ctx and ctx.ns:
            ns = ctx.ns
            while ns:
                if ns + "." + name in self.types:
                    return self.types[ns + "." + name]
                ns = ns.rpartition(".")[0]
        last = name.split(".")[-1]
        cands = [f for f in self.by_name.get(last, []) if f.endswith(name)]
        if len(cands) == 1:
            return self.types[cands[0]]
        if cands:
            for f in cands:                             # prefer the same namespace
                if ctx and self.types[f].ns == ctx.ns:
                    return self.types[f]
            return self.types[cands[0]]
        return None

    def is_subclass(self, td: TypeDef, base: str, seen=None) -> bool:
        seen = seen or set()
        if td.full in seen:
            return False
        seen.add(td.full)
        for b in td.bases:
            bn = re.sub(r"<.*>$", "", b).split(".")[-1]
            if bn == base:
                return True
            bt = self.resolve(b, self.types.get(td.outer) if td.outer else td)
            if bt and self.is_subclass(bt, base, seen):
                return True
        return False

    def all_fields(self, td: TypeDef, seen=None) -> list[Field]:
        """Base class fields first, as Unity saves them."""
        seen = seen or set()
        if td.full in seen:
            return []
        seen.add(td.full)
        out: list[Field] = []
        for b in td.bases:
            bt = self.resolve(b, self.types.get(td.outer) if td.outer else td)
            if bt and bt.kind in ("class", "struct", "record"):
                out += self.all_fields(bt, seen)
        return out + sorted(td.fields, key=lambda f: f.order)


def _eq_index(header: str) -> int:
    depth = 0
    i = 0
    while i < len(header):
        c = header[i]
        if c == '"':
            i = _string_end(header, i)
            continue
        if c in "([<":
            depth += 1
        elif c in ")]>":
            depth -= 1
        elif c == "=" and depth == 0 and header[i + 1:i + 2] not in ("=", ">") and header[i - 1:i] not in "!<>=":
            return i
        i += 1
    return len(header)


def _eval_int(expr: str, names: dict, consts: dict | None = None):
    expr = expr.strip().rstrip(",")
    if not expr:
        return None
    try:
        e = expr
        for k in sorted(names, key=len, reverse=True):
            e = re.sub(rf"(?<![\w.])(?:\w+\.)?{re.escape(k)}\b", str(names[k]), e)
        if consts:
            for k, v in consts.items():
                e = re.sub(rf"(?<![\w.])(?:\w+\.)*{re.escape(k)}\b", f"({v})", e)
        e = re.sub(r"\(\s*int\s*\)", "", e)
        if not re.fullmatch(r"[\d\s\-+*|&~()<>xXa-fA-F]*", e):
            return None
        return int(eval(e, {"__builtins__": {}}, {}))  # noqa: S307 (digits and operators only)
    except Exception:  # noqa: BLE001
        return None


def _words(name: str) -> str:
    """characterFaction -> Character Faction; maxHPCap -> Max HP Cap; _hp -> Hp (as Unity's Inspector labels)."""
    n = name.strip("_")
    if n.startswith("m_") and len(n) > 2:
        n = n[2:]
    if n.startswith("<") and n.endswith(">k__BackingField"):
        n = n[1:-16]
    n = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", n)
    n = n.replace("_", " ")
    return " ".join(w[:1].upper() + w[1:] for w in n.split())


# ---- the schema the writer uses --------------------------------------------------------------------------------
class Schema:
    """What the page needs: for each data type, its fields as form descriptions, and the enums and classes they use."""

    def __init__(self, src: Source):
        self.src = src
        self.enums: dict[str, dict] = {}
        self.classes: dict[str, dict] = {}

    def so_types(self) -> list[str]:
        out = []
        for full, td in self.src.types.items():
            if td.kind == "class" and not td.abstract and self.src.is_subclass(td, "ScriptableObject"):
                out.append(full)
        return sorted(out)

    def describe(self, full: str) -> dict | None:
        """The type's form, registering the enums and classes its fields use."""
        td = self.src.types.get(full)
        if td is None:
            return None
        if full not in self.classes:
            self.classes[full] = {"name": td.name, "full": full, "fields": []}   # placeholder against recursion
            props, t = {}, td
            for b in [td] + self._bases(td):
                for k, v in b.props.items():
                    props.setdefault(k, v)
            self.classes[full] = {"name": td.name, "full": full, "label": _words(td.name),
                                  "fields": [f for f in (self._field(f, td) for f in self.src.all_fields(td)) if f],
                                  **({"props": props} if props else {})}
        return self.classes[full]

    def _bases(self, td: TypeDef) -> list:
        out, seen = [], {td.full}
        while True:
            nxt = next((b for b in (self.src.resolve(x, td) for x in td.bases) if b and b.kind == "class"), None)
            if nxt is None or nxt.full in seen:
                return out
            out.append(nxt)
            seen.add(nxt.full)
            td = nxt

    def bases(self, full: str) -> list[str]:
        td = self.src.types.get(full)
        return [b.full for b in self._bases(td)] if td else []

    def _type(self, t: str, ctx: TypeDef, polymorphic: bool = False) -> dict | None:
        t = t.strip()
        if t.endswith("?"):
            return None                                 # Nullable<T>: not serialized
        if t.endswith("[]"):
            inner = self._type(t[:-2], ctx, polymorphic)
            return {"kind": "list", "of": inner} if inner else None
        m = re.match(r"^(?:System\.Collections\.Generic\.)?List<(.+)>$", t)
        if m:
            inner = self._type(m.group(1), ctx, polymorphic)
            return {"kind": "list", "of": inner} if inner else None
        base = re.sub(r"<.*>$", "", t)
        if base.split(".")[-1] in UNSERIALIZED_GENERICS or "(" in t:
            return None
        if t in PRIMITIVES:
            return {"kind": PRIMITIVES[t]}
        short = t.split(".")[-1]
        if short in VALUE_STRUCTS and not self.src.resolve(t, ctx):
            return {"kind": "vector", "keys": VALUE_STRUCTS[short], "int": short.endswith("Int") or short == "Color32",
                    "name": short}
        if short in ("AnimationCurve", "Gradient", "LayerMask", "UnityEvent", "Bounds", "BoundsInt") and \
                not self.src.resolve(t, ctx):
            return {"kind": "opaque", "name": short}
        td = self.src.resolve(t, ctx)
        if td is None:
            if short in OBJECT_KINDS:
                return {"kind": "object", "object": OBJECT_KINDS[short], "name": short}
            return {"kind": "opaque", "name": short}
        if td.kind == "enum":
            if td.full not in self.enums:
                self.enums[td.full] = {"name": td.name, "flags": "Flags" in td.attrs,
                                       "values": [[n, v, lab] for n, v, lab in td.members]}
            return {"kind": "enum", "enum": td.full}
        if polymorphic:
            subs = [f for f, x in self.src.types.items() if x.kind == "class" and not x.abstract and
                    (f == td.full or self.src.is_subclass(x, td.name))]
            for f in subs:
                self.describe(f)
            return {"kind": "reference", "base": td.full, "choices": sorted(subs, key=lambda f: f.split(".")[-1])}
        if self.src.is_subclass(td, "ScriptableObject"):
            return {"kind": "asset", "type": td.full, "name": td.name}
        if self.src.is_subclass(td, "MonoBehaviour") or self.src.is_subclass(td, "Component"):
            return {"kind": "object", "object": "prefab", "name": td.name}
        if td.kind in ("class", "struct", "record"):
            if "Serializable" not in td.attrs and td.kind != "struct":
                return None
            if td.kind == "struct" and "Serializable" not in td.attrs:
                return None
            self.describe(td.full)
            return {"kind": "class", "type": td.full}
        return None

    def _field(self, f: Field, owner: TypeDef) -> dict | None:
        a = f.attrs
        typ = self._type(f.type, owner, polymorphic="SerializeReference" in a)
        if typ is None:
            return None
        out: dict = {"name": f.name, "type": typ, "label": _words(f.name)}
        if "LabelText" in a and a["LabelText"]:
            out["label"] = _string_value(a["LabelText"][0])
        if "Tooltip" in a and a["Tooltip"]:
            out["tooltip"] = _string_value(a["Tooltip"][0])
        for g in ("Header", "TitleGroup", "FoldoutGroup", "BoxGroup", "TabGroup"):
            if g in a and a[g]:
                out["group"] = _string_value(a[g][0]).split("/")[0]
                if g == "Header":
                    out["header"] = True          # a Header goes on until the next one; Odin groups hold only their own
                break
        if "Range" in a and len(a["Range"]) == 2:
            lo = _num(a["Range"][0], owner, self.src)
            hi = _num(a["Range"][1], owner, self.src)
            if lo is not None:
                out["min"] = lo
            if hi is not None:
                out["max"] = hi
        if "Min" in a and a["Min"]:
            lo = _num(a["Min"][0], owner, self.src)
            if lo is not None:
                out["min"] = lo
        if any(k in a for k in ("MultiLineProperty", "Multiline", "TextArea")):
            out["multiline"] = True
        if "ReadOnly" in a:
            out["readonly"] = True
        if "HideInInspector" in a:
            out["hidden"] = True
        for k in ("ShowIf", "HideIf", "EnableIf", "DisableIf"):
            if k in a and a[k]:
                cond = {"field": _string_value(a[k][0])}
                if len(a[k]) > 1:
                    cond["value"] = a[k][1].strip()
                out[k[0].lower() + k[1:]] = cond
        for k, v in PICKERS.items():
            if k in a:
                out["picker"] = v
                if k == "InteractionTarget" and a[k]:
                    out["pickerField"] = _string_value(a[k][0])
        if "PreviewField" in a:
            out["preview"] = True
        if f.init:
            out["init"] = f.init
        return out


def _num(expr: str, ctx: TypeDef, src: Source):
    e = expr.strip().rstrip("fFdDmM")
    try:
        return float(e) if "." in e else int(e)
    except ValueError:
        pass
    m = re.fullmatch(r"([\w.]+)\.(\w+)", expr.strip())
    if m:
        td = src.resolve(m.group(1), ctx)
        if td and m.group(2) in td.consts:
            return _num(td.consts[m.group(2)], td, src)
    if expr.strip() in ctx.consts:
        return _num(ctx.consts[expr.strip()], ctx, src)
    return None


def load(project: Path, folders=("Assets/Scripts", "Assets/DivinitySyndrome")) -> Schema:
    """The schema of every data type in the project's scripts (Editor folders skipped)."""
    src = Source()
    for folder in folders:
        root = project / folder
        if not root.is_dir():
            continue
        for f in sorted(root.rglob("*.cs")):
            rel = f.relative_to(project).as_posix()
            if "/Editor/" in "/" + rel or "/Tests/" in rel:
                continue
            src.add_file(f, rel)
    return Schema(src)
