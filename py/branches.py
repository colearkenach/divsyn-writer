"""Second pass for Divinity Syndrome drafts: what follows each option, written in full, and tidier prose.

Local models give a choice menu one or two lines per option ("you chose X, stuff happened"). A visual novel needs
the aftermath played out: the others react to that particular choice, push back, tease, argue or approve, and MC
answers. So after the draft is written, each option's aftermath is written on its own (one short call per option),
seeing the scene up to the menu (without the other options' aftermaths, which are never played together), the
choice taken, the other options, and who is on screen in which slot. Commands already under an option are kept.

tidy() fixes what models do to the prose: lines hard-wrapped at ~70 characters, walls of text (each line is one text
box), commands written in other brackets (《set_portrait_emotion ...》), *markdown*, a colon in narration (Yarn reads
the text before it as a speaker) and a character's full name used where the game uses a speaker label (Gwen).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

CMD_LINE = re.compile(r"^\s*<<.*>>\s*$")
DIALOGUE = re.compile(r'^(\s*)([^:"<>#\[\]{}]{1,40}?):\s+(.*)$')
ODD_CMD = re.compile(r"[<«《‹〈]{1,2}\s*[a-z]+_[a-z_]+(?:\s[^>»》›〉]*)?[>»》›〉]{1,2}")   # command names have an underscore
NOT_NAME = {"a", "an", "the", "this", "that", "these", "those", "it", "he", "she", "they", "we", "i", "you", "his", "her",
            "their", "our", "my", "but", "and", "then", "now", "here", "there", "one", "some", "all", "every", "no",
            "what", "when", "where", "why", "how", "in", "on", "at", "for", "with", "as", "if", "so", "just", "only"}


@dataclass
class Option:
    text: str
    head: str                                   # the "-> text" line as written (keeps #req: tags)
    body: list = field(default_factory=list)


@dataclass
class Menu:
    lead: list = field(default_factory=list)
    options: list = field(default_factory=list)


try:
    from prompt_builder import STAGING_COMMANDS
except ImportError:  # pragma: no cover
    STAGING_COMMANDS = []
STAGING = set(STAGING_COMMANDS) | {"wait", "play_sfx", "set_portrait_tag", "clear_portraits", "reset_stage"}


def _command(line: str) -> str:
    m = re.match(r"\s*<<\s*(\w+)", line)
    return m.group(1) if m else ""


def _indent(line: str) -> int:
    e = line.expandtabs(4)
    return len(e) - len(e.lstrip())


def split_menus(body: list[str]) -> list[Menu]:
    """Body lines -> menus (lead lines, then a choice menu). Options are '->' lines at the shallowest option indent."""
    opt_lines = [l for l in body if l.strip().startswith("->")]
    if not opt_lines:
        return [Menu(lead=list(body))]
    oi = min(_indent(l) for l in opt_lines)
    menus = [Menu()]
    cur = None
    for line in body:
        s = line.strip()
        if s.startswith("->") and _indent(line) == oi:
            text = re.sub(r"\s*#\S+.*$", "", s[2:]).strip()
            cur = Option(text=text, head=line.rstrip())
            menus[-1].options.append(cur)
        elif cur is not None and (not s or _indent(line) > oi):
            cur.body.append(line)
        else:
            if menus[-1].options:
                menus.append(Menu())
            cur = None
            menus[-1].lead.append(line)
    return menus


def on_screen(lines: list[str]) -> dict[str, str]:
    """slot -> character asset after these lines (show_portrait / hide_portrait / set_scene)."""
    slots: dict[str, str] = {}
    for l in lines:
        m = re.match(r"\s*<<\s*(\w+)\s*(.*?)\s*>>", l)
        if not m:
            continue
        cmd, args = m.group(1), [a.strip('"') for a in re.findall(r'"[^"]*"|\S+', m.group(2))]
        if cmd in ("set_scene", "clear_portraits", "reset_stage"):
            slots.clear()
        elif cmd == "show_portrait" and len(args) >= 2:
            slots[args[0]] = args[1]
        elif cmd == "hide_portrait" and args:
            if args[0].lower() == "all":
                slots.clear()
            else:
                slots.pop(args[0], None)
    return slots


# ---- tidying ----------------------------------------------------------------------------------------
def _sentences(text: str) -> list[str]:
    out, buf = [], ""
    for piece in re.split(r"(?<=[.!?…])(\s+)", text):
        buf += piece
        if piece.strip() and re.search(r"[.!?…][\"”’)]?$", piece.strip()) and not re.search(
                r"\b(Mr|Mrs|Ms|Dr|St|Jr|Sr|vs|etc)\.$", piece.strip()):
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def boxes(text: str, limit: int = 260) -> list[str]:
    """One long line -> lines of one or two sentences."""
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for s in _sentences(text):
        if cur and (len(cur) + 1 + len(s) > limit or len(_sentences(cur)) >= 2):
            out.append(cur)
            cur = s
        else:
            cur = f"{cur} {s}".strip()
    if cur:
        out.append(cur)
    return out


def looks_like_name(label: str) -> bool:
    words = label.replace(".", " ").split()
    if not words or len(words) > 4 or words[0].lower() in NOT_NAME or any(ch.isdigit() for ch in label):
        return False
    return all(w[:1].isupper() or w.lower() in ("de", "van", "von", "der", "la", "le", "of") for w in words)


def tidy(text: str, ix, known_speakers: set[str]) -> tuple[str, list[str]]:
    """Cleans the prose of a node; commands and options are left as they are. Returns (text, fixes)."""
    fixes: list[str] = []
    lines = text.replace("\r\n", "\n").split("\n")
    try:
        body_start = lines.index("---") + 1
    except ValueError:
        return text, fixes
    head, body = lines[:body_start], lines[body_start:]

    # 1. Join prose the model hard-wrapped.
    joined: list[str] = []
    n_joined = 0
    for line in body:
        s = line.strip()
        prev = joined[-1] if joined else None
        if (prev is not None and s and prev.strip() and not CMD_LINE.match(prev) and not CMD_LINE.match(line)
                and not s.startswith(("->", "//", "===")) and not prev.strip().startswith(("->", "//"))
                and _indent(prev) == _indent(line) and not re.search(r"[.!?…\"”’)*:—-]$", prev.strip())
                and not (DIALOGUE.match(s) and looks_like_name(DIALOGUE.match(s).group(2)))):
            joined[-1] = prev.rstrip() + " " + s
            n_joined += 1
        else:
            joined.append(line.rstrip())
    if n_joined:
        fixes.append(f"joined {n_joined} line(s) the model had broken mid-sentence")

    out: list[str] = []
    n_odd = n_md = n_split = n_colon = 0
    renamed: dict[str, str] = {}
    for line in joined:
        s = line.strip()
        if not s or CMD_LINE.match(line) or s.startswith(("->", "//", "===")):
            out.append(line)
            continue
        ind = line[:len(line) - len(line.lstrip())]
        t, n = ODD_CMD.subn("", s)
        n_odd += n
        t2 = re.sub(r"\*\*?([^*\n]+?)\*\*?", r"\1", t)
        n_md += t2 != t
        t = t2.strip()
        if not t:
            continue
        m = DIALOGUE.match(t)
        if m:
            label, said = m.group(2).strip(), m.group(3)
            if label in known_speakers:
                pass
            else:
                c = ix.find_character(label) if ix is not None else None
                if c is None and ix is not None:
                    first = [x for x in ix.characters if x.character_name.split(" ")[0].lower() == label.lower()]
                    c = first[0] if len(first) == 1 else None
                if c is not None:
                    new = ix.speaker_for(c)
                    if new and new != label:
                        renamed[label] = new
                        label = new
                elif not looks_like_name(label) and not said.startswith('"'):
                    # A colon in narration: Yarn would read the text before it as a speaker's name.
                    t = f"{label} - {said}"
                    n_colon += 1
                    m = None
            if m:
                q = re.match(r'^"(.*)"\s*$', said)
                if q and len(said) > 260:
                    parts = boxes(q.group(1))
                    n_split += len(parts) > 1
                    out += [f'{ind}{label}: "{p}"' for p in parts]
                else:
                    out.append(f"{ind}{label}: {said}")
                continue
        parts = boxes(t)
        n_split += len(parts) > 1
        out += [f"{ind}{p}" for p in parts]
    if n_odd:
        fixes.append(f"removed {n_odd} command(s) written in the wrong brackets inside text")
    if n_md:
        fixes.append(f"removed markdown emphasis from {n_md} line(s)")
    if n_split:
        fixes.append(f"split {n_split} long line(s) into text boxes of one or two sentences")
    if n_colon:
        fixes.append(f"replaced {n_colon} colon(s) in narration with a dash (Yarn would read them as speakers)")
    for a, b in renamed.items():
        fixes.append(f"speaker '{a}' -> '{b}' (the label the game uses)")
    return "\n".join(head + out), fixes


# ---- option aftermaths --------------------------------------------------------------------------------
BRANCH_LINES = {"full": "8-16", "long": "16-28"}


def branch_task(seen: list[str], chosen: str, others: list[str], slots: dict[str, str], lines: str, brief: str) -> str:
    screen = ", ".join(f"{s} = {a}" for s, a in slots.items()) or "nobody"
    return "\n\n".join(x for x in [
        "Here is the scene so far, up to a choice:\n" + "\n".join(seen),
        f'The player chose: "{chosen}"' + (f" (the other options were: {'; '.join(others)})" if others else "") + ".",
        f"On screen now: {screen}. Use these slots for <<set_portrait_emotion SLOT Emotion>>; show anyone else with "
        "<<show_portrait SLOT Name Emotion>> before they speak.",
        f"Write what happens right after this choice, about {lines} lines, in the same voice and tense as the scene. "
        "The others react to THIS choice, in character: they push back, tease, argue, refuse, approve grudgingly or press "
        "for more, and MC answers, with her inner monologue reacting. Let the choice change something between them. "
        "Change expressions with set_portrait_emotion where the mood shifts. End on the immediate consequence, so the scene "
        "can carry on.",
        "Format: narration lines plain; dialogue as Speaker: \"words\"; one line per text box; no colon in narration; no "
        "#, {, }, [, ] or // in text.",
        "Write only those lines: no options (->), no title, no ===, nothing indented. Then write END on its own line.",
        f"The author's brief for the scene: {brief.strip()}" if brief.strip() else "",
    ] if x)


def clean_branch(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").split("\n")
    out = []
    for l in lines:
        s = l.strip()
        if s.upper() == "END" or s.startswith("==="):
            break
        if not s or s.startswith(("title:", "tags:", "---", "```", "->")):
            continue
        out.append(s)
    return out


def expand(text: str, system: str, brief: str, client, *, mode: str, temperature: float, emit=None, cancel=None,
           max_tokens: int = 900) -> tuple[str, list[str]]:
    """Writes each option's aftermath in full. Returns (text, notes)."""
    emit = emit or (lambda e: None)
    lines = BRANCH_LINES.get(mode)
    if not lines:
        return text, []
    all_lines = text.replace("\r\n", "\n").split("\n")
    try:
        start = all_lines.index("---") + 1
    except ValueError:
        return text, []
    end = next((i for i in range(len(all_lines) - 1, start - 1, -1) if all_lines[i].strip().startswith("===")), len(all_lines))
    head, body, tail = all_lines[:start], all_lines[start:end], all_lines[end:]
    menus = split_menus(body)
    if not any(m.options for m in menus):
        return text, []
    notes: list[str] = []
    seen: list[str] = []
    out: list[str] = []
    n_menus = sum(1 for m in menus if m.options)
    k = 0
    for menu in menus:
        out += menu.lead
        seen += menu.lead
        if not menu.options:
            continue
        k += 1
        emit({"type": "status", "message": f"Writing what follows each option of choice {k} of {n_menus} "
                                           f"({len(menu.options)} options)..."})
        slots = on_screen(head + seen)
        for i, o in enumerate(menu.options):
            ind = next((l[:len(l) - len(l.lstrip())] for l in o.body if l.strip()), "    ") or "    "
            # Story commands (flags, affinity, unlocks) stay; staging (emotions, portraits) belonged to the old lines.
            cmds = [l.rstrip() for l in o.body if CMD_LINE.match(l) and _command(l) not in STAGING]
            others = [x.text for j, x in enumerate(menu.options) if j != i]
            task = branch_task([l for l in seen if l.strip()], o.text, others, slots, lines, brief)
            msgs = [{"role": "system", "content": system}, {"role": "user", "content": task}]
            chunk, _finish = client.stream_chat(msgs, max_tokens, temperature, cancel=cancel,
                                                stop=["\nEND", "\n===", "\n->", "\ntitle:"])
            new = clean_branch(chunk)
            out.append(o.head)
            if new:
                # Commands the option had stay at the top (flags, affinity); the new lines replace the old prose.
                out += cmds + [ind + l for l in new]
                notes.append(f"choice {k}: wrote {len(new)} lines after '{o.text}'")
                emit({"type": "status", "message": f"  '{o.text}': {len(new)} lines"})
            else:
                out += o.body
                notes.append(f"choice {k}: nothing came back for '{o.text}'; kept what was there")
        seen += [o.head for o in menu.options]
    return "\n".join(head + out + tail), notes
