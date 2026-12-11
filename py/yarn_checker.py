"""Checks a Yarn file against Yarn Spinner 2.4 syntax and the Divinity Syndrome
project: registered commands and their argument types, real asset names,
characters, emotions, node titles and speakers.

Severities:
  error    - will fail to compile, or the command will not do what was meant
  warning  - very likely a mistake (unknown name, odd structure)
  note     - worth knowing, harmless (e.g. a new story flag that needs registering)
"""
from __future__ import annotations

import copy
import difflib
import re
from dataclasses import dataclass
from pathlib import Path

from project_index import YARN_BUILTIN_COMMANDS, YARN_BUILTIN_FUNCTIONS, ProjectIndex

KNOWN_HEADERS = {"title", "tags", "position", "color", "colorID", "group", "hscene_skip"}
REQ_STATS = {"OC", "DC", "MC", "XC", "PRC", "SPD", "HP"}
ALLEGIANCES = {"player", "ally", "enemy", "neutral", "friendly", "hostile"}
DEFAULT_SPEAKERS = {"???", "Voice", "Narrator"}
# Explicit terms for the draft content guard (scenes with a minor character).
EXPLICIT_RE = re.compile(
    r"\b(sex|sexy|sexual|naked|nude|nudes|tits|boobs|breasts?|nipples?|pussy|cunt|cock|dick|orgasm\w*|"
    r"moan(?:ed|ing|s)?|masturbat\w*|horny|aroused|arousal|grop\w*|fondl\w*|undress\w*|lewd|erotic\w*|"
    r"booty call|make out|making out|kiss(?:ed|es|ing)?)\b", re.I)


@dataclass
class Problem:
    line: int
    severity: str
    code: str
    message: str

    def to_dict(self) -> dict:
        return {"line": self.line, "severity": self.severity, "code": self.code, "message": self.message}


def split_command_args(text: str) -> list[str]:
    """Splits command text the way Yarn's DialogueRunner does: spaces, with "quoted strings" kept whole."""
    out = []
    for m in re.finditer(r'"((?:\\.|[^"\\])*)"|(\{[^}]*\}|\S+)', text):
        out.append(m.group(1).replace('\\"', '"') if m.group(1) is not None else m.group(2))
    return out


def _closest(word: str, options, n: int = 3) -> str:
    opts = list(options)
    lower = {o.lower(): o for o in opts}
    hits = difflib.get_close_matches(word.lower(), list(lower), n=n, cutoff=0.6)
    return (" Did you mean: " + ", ".join(lower[h] for h in hits) + "?") if hits else ""


def _split_top_commas(text: str) -> list[str]:
    parts, depth, cur, in_str = [], 0, [], False
    for ch in text:
        if ch == '"':
            in_str = not in_str
        if not in_str:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
            elif ch == "," and depth == 0:
                parts.append("".join(cur).strip())
                cur = []
                continue
        cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur).strip())
    return parts


def _strip_hashtags(s: str) -> tuple[str, list[str]]:
    """Separates trailing Yarn hashtags (#line:abc, #once...) from the line text."""
    tags = []
    # Hashtags are '#' followed by non-space text, not escaped with a backslash.
    for m in re.finditer(r"(?<!\\)#([^\s#]+)", s):
        tags.append(m.group(1))
    text = re.sub(r"\s*(?<!\\)#[^\s#]+", "", s)
    return text.rstrip(), tags


class _State:
    """Which portrait slots are showing someone, for the 'slot not visible' check."""

    def __init__(self):
        self.visible: dict[str, dict] = {}   # slot -> {"char": Character|None, "tag": str}
        self.cleared_line: int | None = None

    @staticmethod
    def union(states: list["_State"]) -> "_State":
        out = _State()
        for st in states:
            for k, v in st.visible.items():
                out.visible.setdefault(k, v)
        lines = [s.cleared_line for s in states if s.cleared_line is not None]
        out.cleared_line = max(lines) if lines and all(s.cleared_line is not None for s in states) else None
        return out


class YarnChecker:
    def __init__(self, index: ProjectIndex, lore_names: set[str] | None = None,
                 extra_speakers: set[str] | None = None, draft_titles: dict[str, str] | None = None):
        self.ix = index
        self.draft_titles = draft_titles or {}
        names = set(DEFAULT_SPEAKERS) | set(extra_speakers or ()) | set(lore_names or ())
        for c in index.characters:
            names |= c.names()
            if c.character_name:
                names.add(c.character_name.split(" ")[0])
        names |= set(index.speakers)
        self.known_speakers = {n.lower(): n for n in names if n}
        self.minors = [c for c in index.characters if c.age.isdigit() and int(c.age) < 18]

    # ------------------------------------------------------------------
    def check(self, text: str, path: str | Path | None = None, draft: bool | None = None,
              stub_rel: str | None = None) -> list[Problem]:
        """Checks Yarn source. draft=True enables draft-only checks (no #line tags, content guard)."""
        self.problems: list[Problem] = []
        p = Path(path) if path else None
        if draft is None:
            draft = not (p and "assets" in [x.lower() for x in p.resolve().parts])
        self.draft = draft
        self.path = p
        self.stub_rel = stub_rel
        text = text.lstrip("\ufeff")
        lines = text.splitlines()
        self.file_titles: dict[str, int] = {}
        self.unknown_speakers: dict[str, tuple[Problem, list[int]]] = {}
        # A draft that is a copy of a real (already tagged) scene keeps its #line tags; only a
        # few stray tags in otherwise untagged text are "leftovers".
        self.tagged_copy = False
        if draft:
            content = [l for l in lines if l.strip() and not l.strip().startswith(("<<", "//", "title:", "tags:",
                                                                                   "---", "==="))]
            tagged = sum(1 for l in content if "#line:" in l)
            if tagged >= 3 and tagged >= 0.8 * len(content):
                self.tagged_copy = True
                self._add(1, "note", "tagged-copy", "this draft keeps the #line tags of the project scene it was "
                          "copied from; new lines you add still need 'Add Line Tags to Scripts' in Unity")
        nodes = self._split_nodes(lines)
        for node in nodes:
            if node["title"]:
                if node["title"] in self.file_titles:
                    self._add(node["start"], "error", "duplicate-title",
                              f"node title '{node['title']}' is used twice in this file")
                self.file_titles.setdefault(node["title"], node["start"])
        for node in nodes:
            self._check_node(node, lines)
        for prob, more in self.unknown_speakers.values():
            if more:
                prob.message += f" Also on line(s) {', '.join(map(str, more[:12]))}{'...' if len(more) > 12 else ''}."
        self.problems.sort(key=lambda x: (x.line, {"error": 0, "warning": 1, "note": 2}[x.severity]))
        return self.problems

    def _add(self, line: int, severity: str, code: str, message: str) -> None:
        self.problems.append(Problem(line, severity, code, message))

    # ---- structure -------------------------------------------------------
    def _split_nodes(self, lines: list[str]) -> list[dict]:
        nodes, state, node = [], "outside", None
        for i, raw in enumerate(lines, 1):
            s = raw.strip()
            if state == "outside":
                if not s or s.startswith("//"):
                    continue
                if re.match(r"^[A-Za-z_][\w.]*\s*:", s) or s == "---":
                    node = {"start": i, "headers": {}, "title": None, "body": [], "end": None, "body_start": None}
                    nodes.append(node)
                    state = "header"
                else:
                    self._add(i, "error", "outside-node",
                              "text outside a node; every node starts with 'title: Name' and '---'")
                    continue
            if state == "header":
                if s == "---":
                    state, node["body_start"] = "body", i + 1
                    if not node["title"]:
                        self._add(node["start"], "error", "missing-title", "node has no 'title:' header")
                    continue
                if s.startswith("==="):
                    self._add(i, "error", "missing-body-start", "node ends before its '---' line")
                    state = "outside"
                    continue
                if not s or s.startswith("//"):
                    continue
                m = re.match(r"^([A-Za-z_][\w.]*)\s*:\s*(.*)$", s)
                if not m:
                    self._add(i, "error", "bad-header", f"expected a header like 'title: Name' or '---', found: {s[:60]}")
                    continue
                key, val = m.group(1), m.group(2).strip()
                node["headers"][key] = (val, i)
                if key == "title":
                    node["title"] = val
                    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", val):
                        self._add(i, "error", "bad-title",
                                  f"node title '{val}' must be letters, numbers and underscores (no spaces)")
                continue
            if state == "body":
                if s.startswith("==="):
                    node["end"] = i
                    if s != "===":
                        self._add(i, "warning", "node-end",
                                  f"node end marker should be exactly '===' (found '{s}'); Yarn Spinner's lexer "
                                  "may report the extra characters as an error")
                    state = "outside"
                    continue
                node["body"].append((i, raw))
        if state == "header":
            self._add(node["start"], "error", "missing-body-start", "node has no '---' line")
        if state == "body":
            self._add(len(lines), "error", "unterminated-node",
                      f"node '{node['title']}' is not closed with '==='")
        if not nodes:
            self._add(1, "error", "no-nodes", "no Yarn nodes found (expected 'title: Name', '---', body, '===')")
        return nodes

    def _check_node(self, node: dict, lines: list[str]) -> None:
        title = node["title"]
        if title:
            self._check_title_clash(title, node["start"])
        skip = node["headers"].get("hscene_skip")
        if skip and skip[0] and not self._node_exists(skip[0]):
            self._add(skip[1], "warning", "hscene-skip", f"hscene_skip target '{skip[0]}' is not a node in the project")
        body = node["body"]
        if not any(r.strip() and not r.strip().startswith("//") for _, r in body):
            self._add(node["start"], "note", "empty-node", f"node '{title}' has no content yet")
            return

        state = _State()
        if_stack: list[dict] = []
        opt_groups: list[dict] = []     # open option groups: indent, snapshot, results, option line
        self.node_mentions_minor: list[int] = []
        self.node_explicit: list[int] = []
        last_option: dict | None = None

        for idx, (ln, raw) in enumerate(body):
            s = raw.strip()
            if not s or s.startswith("//"):
                continue
            indent = len(raw) - len(raw.lstrip(" \t"))
            if "\t" in raw[:indent] and " " in raw[:indent]:
                self._add(ln, "note", "mixed-indent", "line indentation mixes tabs and spaces")

            # Close option groups this line is no longer inside.
            is_option = s.startswith("->")
            while opt_groups and (indent < opt_groups[-1]["indent"] or
                                  (indent == opt_groups[-1]["indent"] and not is_option)):
                g = opt_groups.pop()
                g["results"].append(state)
                state = _State.union(g["results"])
            if last_option:
                if indent <= last_option["indent"]:
                    self._add(last_option["line"], "note", "empty-option",
                              "option has no indented lines under it; choosing it continues straight on")
                last_option = None

            text, tags = _strip_hashtags(s)
            self._check_tags(ln, tags, is_option)

            if is_option:
                if opt_groups and opt_groups[-1]["indent"] == indent:
                    g = opt_groups[-1]
                    g["results"].append(state)
                    state = copy.deepcopy(g["snapshot"])
                else:
                    opt_groups.append({"indent": indent, "snapshot": copy.deepcopy(state), "results": [],
                                       "depth": len(opt_groups)})
                last_option = {"line": ln, "indent": indent}
                self._check_option(ln, text)
                continue

            if s.startswith("<<"):
                self._check_command_line(ln, text, state, if_stack, len(opt_groups))
                continue
            self._check_text_line(ln, text)

        if last_option:
            self._add(last_option["line"], "note", "empty-option",
                      "option has no indented lines under it; choosing it continues straight on")
        for frame in if_stack:
            self._add(frame["line"], "error", "unclosed-if", "<<if>> is never closed with <<endif>> in this node")
        if self.draft and self.node_mentions_minor and self.node_explicit:
            names = ", ".join(c.character_name for c in self.minors)
            self._add(self.node_explicit[0], "error", "content-rule",
                      f"this node features a character who is a minor or looks like a child ({names}, "
                      f"or MC's Child portraits) and also contains sexual wording (line(s) "
                      f"{', '.join(map(str, self.node_explicit[:6]))}). Rewrite: no sexual content around minors.")

    def _check_title_clash(self, title: str, line: int) -> None:
        owner = self.ix.node_titles.get(title)
        if not owner:
            return
        here = self.path.resolve() if self.path else None
        owner_path = (self.ix.repo / owner).resolve()
        if here and here == owner_path:
            return
        stub = None
        if self.stub_rel:
            stub = (self.ix.scenes_dir / (self.stub_rel + ".yarn")).resolve()
        if self.draft and (stub == owner_path or (here and here.stem == owner_path.stem)):
            return  # the draft is meant to replace that stub
        sev = "warning" if self.draft else "error"
        self._add(line, sev, "title-clash", f"node title '{title}' already exists in {owner}; titles must be unique")

    def _node_exists(self, name: str) -> bool:
        return name in self.ix.node_titles or name in self.file_titles

    # ---- tags --------------------------------------------------------------
    def _check_tags(self, ln: int, tags: list[str], is_option: bool) -> None:
        for t in tags:
            if t.startswith("line:"):
                if self.draft and not self.tagged_copy:
                    self._add(ln, "error", "line-tag",
                              f"leftover '#{t}' tag: drafts must not contain #line tags (Yarn Spinner adds them)")
                continue
            if t == "once" or t == "lastline":
                if t == "once" and not is_option:
                    self._add(ln, "warning", "tag", "#once only works on options (-> lines)")
                continue
            if t.startswith("req:"):
                if not is_option:
                    self._add(ln, "warning", "tag", "#req only works on options (-> lines)")
                self._check_req(ln, t[4:])
                continue
            self._add(ln, "warning", "hashtag",
                      f"'#{t}' will be read as a Yarn tag, not text; write \\# if it is meant to be shown")

    def _check_req(self, ln: int, req: str) -> None:
        parts = req.split(":")
        kind = parts[0]
        shapes = {"affinity": 3, "alignment": 3, "level": 3, "stat": 4, "flag": 2, "noflag": 2,
                  "choice": 3, "counter": 3, "condition": 2, "party": 2, "alive": 2}
        if kind not in shapes:
            self._add(ln, "error", "req", f"unknown requirement '#req:{req}'.{_closest(kind, shapes)}")
            return
        if len(parts) != shapes[kind]:
            self._add(ln, "error", "req", f"'#req:{req}' should have {shapes[kind] - 1} value(s) after '{kind}:'")
            return
        if kind in ("affinity", "alignment", "level", "stat", "party", "alive"):
            self._check_character(ln, parts[1], f"#req:{kind}")
        if kind == "stat" and parts[2].upper() not in REQ_STATS:
            self._add(ln, "error", "req", f"unknown stat '{parts[2]}' (use {', '.join(sorted(REQ_STATS))})")
        if kind in ("affinity", "alignment", "level", "stat", "counter") and not re.fullmatch(r"-?\d+", parts[-1]):
            self._add(ln, "error", "req", f"'#req:{req}' must end with a whole number")
        if kind in ("flag", "noflag", "choice", "counter"):
            self._check_key(ln, parts[1])
        if kind == "condition" and parts[1] not in self.ix.conditions:
            self._add(ln, "warning", "condition", f"no Story Condition asset named '{parts[1]}'")

    # ---- options / text ---------------------------------------------------
    def _check_option(self, ln: int, text: str) -> None:
        body = text[2:].strip()
        cond = re.search(r"<<\s*if\b(.*?)>>\s*$", body)
        if cond:
            self._check_expression(ln, cond.group(1))
            body = body[:cond.start()].strip()
        elif "<<" in body:
            self._add(ln, "error", "option", "options may only end with an '<<if condition>>'; other commands go on their own line")
        if not body:
            self._add(ln, "error", "option", "option '->' has no text")
            return
        self._check_text_line(ln, body, option=True)

    def _check_text_line(self, ln: int, text: str, option: bool = False) -> None:
        cond = re.search(r"<<\s*if\b(.*?)>>\s*$", text)
        if cond and not option:
            self._check_expression(ln, cond.group(1))
            text = text[:cond.start()].strip()
        if "<<" in text or ">>" in text:
            self._add(ln, "error", "inline-command",
                      "commands must be on their own line (found '<<' or '>>' inside a line of text)")
        if re.search(r"(?<!\\)[{}]", text):
            for m in re.finditer(r"(?<!\\)\{([^{}]*)\}", text):
                self._check_expression(ln, m.group(1))
            if text.count("{") != text.count("}"):
                self._add(ln, "error", "braces", "unbalanced '{' '}' in text (Yarn reads {..} as an expression; write \\{ to show it)")
        opens, closes = len(re.findall(r"(?<!\\)\[", text)), len(re.findall(r"(?<!\\)\]", text))
        if opens != closes:
            self._add(ln, "warning", "markup", "unbalanced '[' ']' in text (Yarn reads [..] as markup; write \\[ to show it)")
        if self.draft and re.search(r"(?<![:\\])//", text):
            self._add(ln, "warning", "comment", "'//' starts a comment in Yarn; the rest of this line would be dropped")
        # Speaker: Yarn treats everything before the first ':' as the character name.
        m = re.match(r"^((?:\\.|[^:\\])*?):\s*(.*)$", text)
        if m and option:
            self._add(ln, "warning", "colon-in-text",
                      f"Yarn reads '{m.group(1).strip()[:40]}' as a speaker's name in this option (the text before a "
                      "colon); rephrase without the colon, e.g. write a time out ('five-thirty'). A colon can't be "
                      "escaped: '\\:' doesn't compile in Yarn Spinner 2.4.")
            m = None
        if m:
            speaker = m.group(1).strip()
            self._check_speaker(ln, speaker, m.group(2))
            rest = m.group(2).strip()
            if rest.startswith('"') and rest.count('"') == 2 and not rest.endswith('"'):
                self._add(ln, "warning", "after-quote",
                          f"text after the closing quote: '{rest[rest.rfind(chr(34)) + 1:].strip()[:30]}'")
            elif rest.startswith('"') and rest.count('"') % 2:
                self._add(ln, "warning", "quotes", "unbalanced double quotes in this line of dialogue")
        self._scan_content(ln, text)

    def _check_speaker(self, ln: int, speaker: str, rest: str) -> None:
        if not speaker:
            self._add(ln, "warning", "speaker", "line starts with ':' (empty speaker name)")
            return
        if '"' in speaker or len(speaker) > 40 or len(speaker.split()) > 4 or any(ch.isdigit() for ch in speaker):
            self._add(ln, "warning", "colon-in-text",
                      f"this line has a ':' so Yarn will show '{speaker[:40]}' as the speaker name; if this is "
                      "narration, rephrase without the colon (write a time out: 'five-thirty'). A colon can't be "
                      "escaped: '\\:' doesn't compile in Yarn Spinner 2.4.")
            return
        if speaker.lower() not in self.known_speakers:
            seen = self.unknown_speakers.get(speaker.lower())
            if seen:
                seen[1].append(ln)
                return
            self._add(ln, "warning", "unknown-speaker",
                      f"speaker '{speaker}' is not a Character asset, a lorebook character or a speaker used in "
                      f"existing scenes (fine for a one-off NPC; if this line is narration, the ':' is what makes "
                      f"Yarn read it as a speaker).{_closest(speaker, self.known_speakers.values())}")
            self.unknown_speakers[speaker.lower()] = (self.problems[-1], [])
        if self.draft and rest and not rest.startswith('"'):
            self._add(ln, "note", "dialogue-quotes", f'dialogue is normally written {speaker}: "line" (in double quotes)')

    def _scan_content(self, ln: int, text: str) -> None:
        if not self.draft or self.tagged_copy:
            return
        low = text.lower()
        for c in self.minors:
            first = c.character_name.split(" ")[0].lower()
            if re.search(rf"\b({re.escape(c.asset_name.lower())}|{re.escape(first)})\b", low):
                self.node_mentions_minor.append(ln)
        if EXPLICIT_RE.search(text):
            self.node_explicit.append(ln)

    # ---- commands ------------------------------------------------------------
    def _check_command_line(self, ln: int, s: str, state: _State, if_stack: list, depth: int) -> None:
        cmds = list(re.finditer(r"<<(.*?)>>", s))
        if not cmds:
            self._add(ln, "error", "command", "'<<' without a closing '>>'")
            return
        if len(cmds) > 1:
            self._add(ln, "error", "command", "only one command per line")
        trailing = s[cmds[0].end():].strip()
        if trailing and len(cmds) == 1:
            self._add(ln, "error", "command", f"text after a command on the same line: '{trailing[:40]}'")
        inner = cmds[0].group(1).strip()
        if not inner:
            self._add(ln, "error", "command", "empty command '<<>>'")
            return
        name, _, rest = inner.partition(" ")
        rest = rest.strip()
        if name in YARN_BUILTIN_COMMANDS:
            self._check_builtin(ln, name, rest, state, if_stack, depth)
            return
        sig = self.ix.commands.get(name)
        if not sig:
            self._add(ln, "error", "unknown-command",
                      f"unknown command '{name}' (not registered in VNSystemManager.cs or built into Yarn)."
                      f"{_closest(name, list(self.ix.commands) + list(YARN_BUILTIN_COMMANDS))}")
            return
        args = split_command_args(rest)
        if not (sig.min_args <= len(args) <= sig.max_args):
            want = str(sig.min_args) if sig.min_args == sig.max_args else f"{sig.min_args}-{sig.max_args}"
            self._add(ln, "error", "arg-count", f"'{name}' takes {want} argument(s), got {len(args)}. Usage: {sig.usage()}")
        for arg, param in zip(args, sig.params):
            if arg.startswith("{"):
                continue
            if not self._type_ok(arg, param.type, param.name):
                self._add(ln, "error", "arg-type",
                          f"'{name}' argument '{param.name}' must be {param.type}, got '{arg}'. Usage: {sig.usage()}")
        self._check_semantics(ln, name, args, state)

    @staticmethod
    def _type_ok(arg: str, typ: str, pname: str) -> bool:
        if typ == "float":
            return bool(re.fullmatch(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", arg))
        if typ == "int":
            return bool(re.fullmatch(r"[+-]?\d+", arg))
        if typ == "bool":
            return arg.lower() in ("true", "false") or arg == pname
        return True

    def _check_builtin(self, ln, name, rest, state, if_stack, depth):
        if name == "if":
            if not rest:
                self._add(ln, "error", "if", "<<if>> needs a condition")
            else:
                self._check_expression(ln, rest)
            if_stack.append({"line": ln, "depth": depth, "snapshot": copy.deepcopy(state), "results": [],
                             "has_else": False})
        elif name in ("elseif", "else"):
            if not if_stack:
                self._add(ln, "error", "if", f"<<{name}>> without a matching <<if>>")
                return
            frame = if_stack[-1]
            if frame["has_else"]:
                self._add(ln, "error", "if", f"<<{name}>> after <<else>>")
            if name == "elseif":
                if not rest:
                    self._add(ln, "error", "if", "<<elseif>> needs a condition")
                else:
                    self._check_expression(ln, rest)
            elif rest:
                self._add(ln, "error", "if", "<<else>> takes no condition (use <<elseif ...>>)")
            frame["results"].append(copy.deepcopy(state))
            self._restore(state, frame["snapshot"])
            frame["has_else"] = frame["has_else"] or name == "else"
        elif name == "endif":
            if not if_stack:
                self._add(ln, "error", "if", "<<endif>> without a matching <<if>>")
                return
            frame = if_stack.pop()
            if frame["depth"] != depth:
                self._add(ln, "error", "if", f"<<endif>> is at a different option level than its <<if>> (line {frame['line']})")
            frame["results"].append(copy.deepcopy(state))
            if not frame["has_else"]:
                frame["results"].append(frame["snapshot"])
            self._restore(state, _State.union(frame["results"]))
        elif name == "jump":
            target = rest.strip()
            if not target:
                self._add(ln, "error", "jump", "<<jump>> needs a node title")
            elif target.startswith("{"):
                self._check_expression(ln, target[1:-1])
            elif not self._node_exists(target):
                if target in self.draft_titles:
                    self._add(ln, "note", "jump", f"jump target '{target}' only exists in a draft ({self.draft_titles[target]})")
                else:
                    self._add(ln, "error", "jump", f"jump target '{target}' is not a node in the project or this file."
                                                   f"{_closest(target, list(self.ix.node_titles) + list(self.file_titles))}")
        elif name == "wait":
            args = split_command_args(rest)
            if len(args) != 1 or not self._type_ok(args[0], "float", ""):
                self._add(ln, "error", "arg-type", "<<wait>> takes one number of seconds, e.g. <<wait 1.5>>")
        elif name == "stop":
            if rest:
                self._add(ln, "error", "arg-count", "<<stop>> takes no arguments")
        elif name in ("set", "declare"):
            if not re.match(r"^\$\w+\s*(=|to\b)", rest):
                self._add(ln, "error", name, f"<<{name}>> should look like <<{name} $variable {'to' if name == 'set' else '='} value>>")
            else:
                self._check_expression(ln, re.sub(r"^\$\w+\s*(=|to\b)", "", rest))

    @staticmethod
    def _restore(state: _State, other: _State) -> None:
        state.visible = copy.deepcopy(other.visible)
        state.cleared_line = other.cleared_line

    def _check_expression(self, ln: int, expr: str) -> None:
        if expr.count('"') % 2:
            self._add(ln, "error", "expression", f"unbalanced quotes in expression: {expr.strip()[:60]}")
            return
        bare = re.sub(r'"(?:\\.|[^"\\])*"', '""', expr)
        if bare.count("(") != bare.count(")"):
            self._add(ln, "error", "expression", f"unbalanced parentheses in expression: {expr.strip()[:60]}")
            return
        for m in re.finditer(r"(?<![\w$])([A-Za-z_]\w*)\s*\(", bare):
            fname = m.group(1)
            orig_args = self._args_at(expr, fname, m.start())
            if fname in self.ix.functions:
                sig = self.ix.functions[fname]
                if len(orig_args) != len(sig.param_types):
                    self._add(ln, "error", "function", f"{fname}() takes {len(sig.param_types)} argument(s), got {len(orig_args)}")
                    continue
                self._check_function_values(ln, fname, orig_args)
            elif fname in YARN_BUILTIN_FUNCTIONS:
                lo, hi = YARN_BUILTIN_FUNCTIONS[fname]
                if not lo <= len(orig_args) <= hi:
                    self._add(ln, "error", "function", f"{fname}() takes {lo} argument(s), got {len(orig_args)}")
                if fname in ("visited", "visited_count") and orig_args and orig_args[0].startswith('"'):
                    target = orig_args[0].strip('"')
                    if not self._node_exists(target):
                        self._add(ln, "warning", "function", f"{fname}(\"{target}\"): no node with that title")
            else:
                self._add(ln, "error", "unknown-function",
                          f"unknown function '{fname}()'.{_closest(fname, list(self.ix.functions) + list(YARN_BUILTIN_FUNCTIONS))}")

    @staticmethod
    def _args_at(expr: str, fname: str, approx: int) -> list[str]:
        # Re-find the call in the original text (string contents may contain parentheses).
        for m in re.finditer(rf"(?<![\w$]){re.escape(fname)}\s*\(", expr):
            i, depth, in_str = m.end(), 1, False
            while i < len(expr) and depth:
                ch = expr[i]
                if ch == '"' and expr[i - 1] != "\\":
                    in_str = not in_str
                elif not in_str:
                    depth += {"(": 1, ")": -1}.get(ch, 0)
                i += 1
            inner = expr[m.end():i - 1]
            return _split_top_commas(inner) if inner.strip() else []
        return []

    def _check_function_values(self, ln: int, fname: str, args: list[str]) -> None:
        lit = [a[1:-1] if a.startswith('"') and a.endswith('"') else None for a in args]
        if fname in ("affinity", "alignment", "encroachment", "level", "experience", "alive", "recruited",
                     "in_party", "incapacitated", "allegiance") and lit[0] is not None:
            self._check_character(ln, lit[0], f"{fname}()")
        elif fname in ("flag", "choice", "choice_is", "counter") and lit[0] is not None:
            self._check_key(ln, lit[0])
        elif fname == "note_unlocked" and lit[0] is not None and lit[0].lower() not in {n.lower() for n in self.ix.note_ids}:
            self._add(ln, "warning", "note-id", f"no Note asset with noteId '{lit[0]}'")
        elif fname == "condition" and lit[0] is not None and lit[0] not in self.ix.conditions:
            self._add(ln, "warning", "condition", f"no Story Condition asset named '{lit[0]}'")

    def _check_character(self, ln: int, name: str, where: str):
        c = self.ix.find_character(name)
        if not c:
            names = [x.asset_name for x in self.ix.characters] + [x.character_name for x in self.ix.characters]
            self._add(ln, "error", "unknown-character",
                      f"{where}: no Character asset named '{name}' (use the asset name or full characterName)."
                      f"{_closest(name, names)}")
        return c

    def _check_key(self, ln: int, key: str) -> None:
        if key not in self.ix.progress_keys:
            self._add(ln, "note", "new-key",
                      f"story key '{key}' is not in the Progression Registry yet; register it in "
                      "Divinity Syndrome > Story Progression (the Audit tab lists unregistered keys)")

    def _check_semantics(self, ln: int, name: str, a: list[str], state: _State) -> None:
        ix = self.ix
        slot = a[0].lower() if a else ""
        if name in ("set_scene", "set_background", "crossfade_background") and a:
            if not ix.find_sprite(a[0]):
                self._add(ln, "error", "missing-background",
                          f"no image at Resources/{ix.normalise_resource(a[0])}."
                          f"{_closest(ix.normalise_resource(a[0]), ix.sprites.values())}")
        if name in ("set_scene", "clear_portraits", "reset_stage"):
            state.visible.clear()
            state.cleared_line = ln
        elif name == "play_bgm" and a:
            if not ix.find_music(a[0]):
                self._add(ln, "error", "missing-bgm",
                          f"no music clip '{a[0]}' (looked in Resources/ and Resources/{ix.music_folder}/)."
                          f"{_closest(a[0], ix.music() + [m.split('/')[-1] for m in ix.music()])}")
        elif name == "play_sfx" and a:
            if not ix.find_audio(a[0]):
                self._add(ln, "error", "missing-sfx",
                          f"no audio clip at Resources/{ix.normalise_resource(a[0])}. "
                          f"Audio in Resources: {', '.join(ix.sfx() + ix.music()) or 'none'}")
        elif name == "show_portrait" and len(a) >= 2:
            c = self._check_character(ln, a[1], "show_portrait")
            emotion = a[2] if len(a) > 2 else "Normal"
            tag = a[5] if len(a) > 5 else ""
            self._check_emotion(ln, emotion, c, tag)
            if len(a) > 3 and a[3] and not ix.is_valid_position(a[3]):
                self._add(ln, "error", "position",
                          f"'{a[3]}' is not a portrait position (use {', '.join(sorted(ix.positions))} or 0-1). "
                          "Arguments are positional: slot, character, emotion, position, scale, tag")
            if len(a) > 5 and c and tag and tag.lower() != "standard" and tag.lower() not in {t.lower() for t in c.tags}:
                self._add(ln, "warning", "portrait-tag",
                          f"{c.asset_name} has no '{tag}' portrait set (has: {', '.join(c.tags) or 'none'}); regular portraits will show")
            if c and slot in ("all", "none"):
                self._add(ln, "warning", "slot", f"'{a[0]}' is a reserved slot name")
            state.visible[slot] = {"char": c, "tag": tag}
        elif name == "set_portrait_emotion" and len(a) >= 2:
            info = self._slot_in_use(ln, a[0], state, name)
            self._check_emotion(ln, a[1], info["char"] if info else None, info["tag"] if info else "")
        elif name == "set_portrait_tag" and a:
            info = self._slot_in_use(ln, a[0], state, name)
            tag = a[1] if len(a) > 1 else "Standard"
            c = info["char"] if info else None
            if c and tag.lower() != "standard" and tag.lower() not in {t.lower() for t in c.tags}:
                self._add(ln, "warning", "portrait-tag", f"{c.asset_name} has no '{tag}' portrait set (has: {', '.join(c.tags) or 'none'})")
            if info:
                info["tag"] = tag
        elif name == "hide_portrait" and a:
            if slot == "all":
                state.visible.clear()
                state.cleared_line = ln
            else:
                state.visible.pop(slot, None)
        elif name == "move_portrait" and len(a) >= 2:
            # move/flip/hide/reset work on any existing slot, visible or not (e.g. flip before show).
            if not ix.is_valid_position(a[1]):
                self._add(ln, "error", "position", f"'{a[1]}' is not a portrait position (use {', '.join(sorted(ix.positions))} or 0-1)")
        elif name in ("shake_portrait", "tint_portrait", "bring_portrait_front") and a:
            self._slot_in_use(ln, a[0], state, name)
        elif name == "focus_portrait" and a and slot not in ("none", "all", "clear", ""):
            self._slot_in_use(ln, a[0], state, name)
        elif name == "arrange_portraits" and a and a[0].lower() not in ix.layouts:
            self._add(ln, "warning", "layout", f"arrange_portraits layout '{a[0]}' should be normal, wide or tight")
        elif name == "start_battle" and a:
            if a[0] not in ix.battle_ids:
                self._add(ln, "error", "battle", f"no Battle Scenario with id or name '{a[0]}'.{_closest(a[0], ix.battle_ids)}")
        elif name == "unlock_note" and a:
            if a[0].lower() not in {n.lower() for n in ix.note_ids}:
                self._add(ln, "error", "note-id", f"no Note asset with noteId '{a[0]}' (existing: {min(ix.note_ids, default='')}..{max(ix.note_ids, default='')})")
        elif name == "unlock_world_map_location" and a:
            if a[0] not in ix.map_nodes:
                self._add(ln, "error", "map-node", f"no WorldMapNode with Node ID '{a[0]}'.{_closest(a[0], ix.map_nodes)}")
        elif name == "show_tutorial" and a:
            if a[0] not in ix.tutorial_ids:
                self._add(ln, "warning", "tutorial", f"no Tutorial asset '{a[0]}' (have: {', '.join(sorted(ix.tutorial_ids))})")
        elif name in ("change_affinity", "change_alignment", "grant_exp", "set_recruited", "set_party_member",
                      "set_incapacitated", "set_alive", "set_allegiance", "reset_allegiance") and a:
            self._check_character(ln, a[0], name)
            if name == "set_allegiance" and len(a) > 1 and a[1].lower() not in ALLEGIANCES:
                self._add(ln, "error", "allegiance", f"allegiance must be one of {', '.join(sorted(ALLEGIANCES))}")
        elif name in ("set_flag", "clear_flag", "set_choice", "clear_choice", "add_counter", "set_counter") and a:
            self._check_key(ln, a[0])
        elif name == "return_to_world_map":
            pass

    def _slot_in_use(self, ln: int, slot_raw: str, state: _State, cmd: str):
        slot = slot_raw.lower()
        info = state.visible.get(slot)
        if info is None and state.cleared_line is not None:
            shown = ", ".join(state.visible) or "none"
            self._add(ln, "warning", "slot-not-visible",
                      f"{cmd}: no portrait is showing in slot '{slot_raw}' here, so the game ignores this "
                      f"(slots showing someone: {shown}). Slots are the first argument of show_portrait, "
                      f"not character names")
        return info

    def _check_emotion(self, ln: int, emotion: str, c, tag: str) -> None:
        match = next((e for e in self.ix.emotions if e.lower() == emotion.lower()), None)
        if not match:
            self._add(ln, "error", "emotion", f"'{emotion}' is not an emotion (use {', '.join(self.ix.emotions)})."
                                              f"{_closest(emotion, self.ix.emotions)}")
            return
        if c is None:
            return
        art = c.emotions_with_art
        if tag and tag.lower() != "standard":
            tagged = next((v for k, v in c.tags.items() if k.lower() == tag.lower()), None)
            if tagged is not None:
                art = tagged or art
        if match not in art and match != "Normal":
            self._add(ln, "note", "no-emotion-art",
                      f"{c.asset_name} has no '{match}' portrait yet; the default portrait will show")


def format_problems(problems: list[Problem], path: str = "") -> str:
    out = []
    for p in problems:
        out.append(f"{path}:{p.line}: {p.severity}: [{p.code}] {p.message}")
    counts = {s: sum(1 for p in problems if p.severity == s) for s in ("error", "warning", "note")}
    out.append(f"{path}: {counts['error']} error(s), {counts['warning']} warning(s), {counts['note']} note(s)")
    return "\n".join(out)
