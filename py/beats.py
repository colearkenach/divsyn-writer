"""Beats: the brief split into ordered steps, so the scene is written one step at a time.

Asked for in one go, the local models write the mood of the opening for as long as they are allowed
and never reach a turn the brief puts at the end (Dec 2026: "spiral into a fight, MC walks off" came
back as 330 lines of warm reminiscing). Writing beat by beat, each beat announced by a marker line
right where the model writes, keeps every turn of the brief in the scene.

- A brief that is already a numbered or bulleted list is used as it is, one beat per item.
- Otherwise a short planner call turns it into 3-6 beats (no lore or examples: just the brief).
- generate() (yarn_writer.py) writes the beats; marker lines are removed from the draft.
"""
from __future__ import annotations

import datetime as _dt
import json
import re
from pathlib import Path

MARKER = "// Beat"
MARKER_RE = re.compile(r"^[ \t]*//[ \t]*(?:Beat|Ending)\b[^\n]*(?:\n|$)", re.M)
LIST_ITEM = re.compile(r"^\s*(?:\d{1,2}[.):]|[-*•])\s+(\S.*)$")

PLANNER_SYSTEM = (
    "You plan scenes for a visual novel. You turn the author's brief into an ordered list of beats. "
    "You follow the brief exactly: every event, turn of mood and the ending it asks for are kept, in its order. "
    "You never soften a conflict, never add a reconciliation, apology or happy ending the brief does not ask for, "
    "and never add events it does not imply. Output only the numbered list."
)


def beats_from_brief(brief: str) -> list[str]:
    """The items of a brief written as a list (2 or more items), else []."""
    items, current = [], None
    for line in brief.splitlines():
        m = LIST_ITEM.match(line)
        if m:
            if current:
                items.append(current)
            current = m.group(1).strip()
        elif current and line.strip():
            current += " " + line.strip()      # an item that runs over several lines
    if current:
        items.append(current)
    return items if len(items) >= 2 else []


def planner_messages(brief: str, characters: list[str], target_lines: str) -> list[dict]:
    who = ", ".join(characters) if characters else "as the brief says"
    user = (
        f"Brief:\n{brief.strip()}\n\n"
        f"Characters: {who}.\n"
        f"The whole scene is about {target_lines} lines.\n\n"
        "Split this brief into 3 to 6 beats, in the order they happen. One line each: `1. what happens, and the mood`.\n"
        "- Keep the brief's own events and wording. Where the brief names a turn (a fight, a reveal, someone leaving), "
        "that turn gets its own beat.\n"
        "- When the mood changes, it stays changed until the brief says otherwise.\n"
        "- The last beat is exactly how the brief says the scene ends. Nothing comes after it.\n"
        "Output only the numbered list."
    )
    return [{"role": "system", "content": PLANNER_SYSTEM}, {"role": "user", "content": user}]


def parse_plan(text: str) -> list[str]:
    text = re.sub(r"<think>.*?</think>\s*", "", text, flags=re.S)
    out = []
    for line in text.splitlines():
        line = line.replace("**", "").replace("`", "")
        m = re.match(r"^\s*(?:Beat\s*)?\d{1,2}[.):]\s*(\S.*)$", line, re.I)
        if m:
            out.append(m.group(1).strip())
    return [b for b in out if len(b) > 3][:8]


def plan_beats(brief: str, characters: list[str], target_lines: str, client, *, cancel=None, log=None) -> tuple[list[str], str]:
    """Returns (beats, where they came from: 'brief' | 'planned' | 'whole brief')."""
    if not brief.strip():
        return [], "none"
    own = beats_from_brief(brief)
    if own:
        return own, "brief"
    try:
        text, _ = client.stream_chat(planner_messages(brief, characters, target_lines), 500, 0.4, cancel=cancel)
        beats = parse_plan(text)
    except Exception as e:  # noqa: BLE001 - fall back to writing the brief as one beat
        if e.__class__.__name__ == "Cancelled":
            raise
        if log:
            log(f"Beat plan failed ({e}); writing the brief as one beat.")
        beats = []
    if len(beats) >= 2:
        return beats, "planned"
    return [" ".join(brief.split())], "whole brief"


def lines_per_beat(target_lines: str, n: int) -> tuple[int, int]:
    nums = [int(x) for x in re.findall(r"\d+", target_lines or "")] or [70, 120]
    lo, hi = nums[0], nums[-1]
    n = max(1, n)
    return max(4, round(lo / n)), max(6, round(hi / n))


def marker(i: int, n: int, beat: str, lines: tuple[int, int]) -> str:
    beat = " ".join(beat.split())
    return f"{MARKER} {i} of {n} (about {lines[0]}-{lines[1]} lines): {beat}"


def user_note(beats: list[str]) -> str:
    """Added to the user message: the plan, and what the marker lines mean."""
    listing = "\n".join(f"{i}. {b}" for i, b in enumerate(beats, 1))
    return (
        "\nBeats (the scene follows these in order; write every one of them, keep each turn of mood once it "
        "happens, and end exactly as the last beat says, with no reconciliation the brief does not ask for):\n"
        f"{listing}\n"
        "The draft is written one beat at a time. A line starting with \"// Beat\" is the author's marker: write that "
        "beat next, in the given length, then stop. Do not write the next beat's marker or later beats yourself.\n"
    )


def strip_markers(text: str) -> str:
    return MARKER_RE.sub("", text)


# ---- beats of a finished scene (the Image tab's "A beat of the scene") ---------------------------
# Saved per scene in YarnDrafts/.beats/<scene>.json as {"beats": [{"text", "anchor"}], "source", "saved"}.
# The anchor is the beat's first line of text; the beat is found again in the editor by that line, so
# edits elsewhere in the scene don't move it. Beats whose anchor is gone are placed between their neighbours.
_LINE_TAG = re.compile(r"\s*#line:\w+")
_SPEAKER = re.compile(r"^[A-Za-z][\w .'-]{0,30}:\s*")


def is_text_line(s: str) -> bool:
    s = s.strip()
    return bool(s) and not s.startswith(("<<", "//", "===", "---", "->", "title:", "tags:", "position:", "#"))


def _norm(line: str) -> str:
    s = _LINE_TAG.sub("", line).strip()
    s = _SPEAKER.sub("", s)
    return re.sub(r"\s+", " ", s.strip('"').strip()).lower()


def first_text_line(chunk: str) -> str:
    return next((l.strip() for l in chunk.split("\n") if is_text_line(l) and not l.startswith((" ", "\t"))), "")


def _same(line: str, anchor: str) -> bool:
    a, b = _norm(line), _norm(anchor)
    if not a or not b:
        return False
    if a == b:
        return True
    k = min(50, len(a), len(b))
    return k >= 12 and a[:k] == b[:k]     # tidy() may have split or joined the line


def body_lines(lines: list[str]) -> list[int]:
    out, inside = [], False
    for i, raw in enumerate(lines):
        s = raw.strip()
        if s == "---":
            inside = True
            continue
        if s.startswith("==="):
            inside = False
            continue
        if inside:
            out.append(i)
    return out


def locate(text: str, beats: list[dict]) -> list[dict]:
    """[{n, text, start, end, found}] with 0-based line indices into text (start..end inclusive)."""
    lines = text.replace("\r\n", "\n").split("\n")
    body = body_lines(lines)
    if not body or not beats:
        return []
    starts: list[int | None] = []
    pos = 0
    for b in beats:
        hit = None
        for j in range(pos, len(body)):
            if b.get("anchor") and _same(lines[body[j]], b["anchor"]):
                hit = j
                break
        starts.append(hit)
        if hit is not None:
            pos = hit + 1
    found = [s is not None for s in starts]
    starts[0] = 0                                  # the first beat includes the opening staging
    n = len(beats)
    for k in range(n):                             # place lost anchors between their neighbours
        if starts[k] is None:
            prev = max(i for i in range(k) if starts[i] is not None)
            nxt = next((i for i in range(k + 1, n) if starts[i] is not None), None)
            lo, hi = starts[prev], (starts[nxt] if nxt is not None else len(body))
            starts[k] = lo + round((hi - lo) * (k - prev) / ((nxt if nxt is not None else n) - prev))
    for k in range(1, n):
        starts[k] = max(starts[k], starts[k - 1] + 1) if starts[k - 1] + 1 < len(body) else len(body) - 1
        # Staging commands right before a beat's first line belong to that beat.
        while starts[k] - 1 > starts[k - 1] and lines[body[starts[k] - 1]].strip().startswith("<<"):
            starts[k] -= 1
    out = []
    for k, b in enumerate(beats):
        end = (starts[k + 1] - 1) if k + 1 < n else len(body) - 1
        out.append({"n": k + 1, "text": b["text"], "start": body[starts[k]], "end": body[max(end, starts[k])],
                    "found": found[k] or k == 0})
    return out


def anchors_for(text: str, raw_anchors: list[str]) -> list[str]:
    """The finished draft's line for each beat's first raw line (tidy() may have changed it a little)."""
    lines = text.replace("\r\n", "\n").split("\n")
    out = []
    for a in raw_anchors:
        line = next((l for l in lines if a and _same(l, a)), "")
        out.append(_LINE_TAG.sub("", line).strip() if line else a)
    return out


def store_path(drafts_dir: Path, rel: str) -> Path:
    p = (Path(drafts_dir) / ".beats" / (rel + ".json")).resolve()
    if (Path(drafts_dir) / ".beats").resolve() not in p.parents:
        raise ValueError("beats path escapes the drafts folder")
    return p


def save_scene_beats(drafts_dir: Path, rel: str, items: list[dict], source: str) -> Path:
    p = store_path(drafts_dir, rel)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = {"scene": rel, "source": source, "saved": _dt.datetime.now().isoformat(timespec="seconds"),
            "beats": [{"text": b["text"], "anchor": b.get("anchor", "")} for b in items]}
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    return p


def load_scene_beats(drafts_dir: Path, rel: str) -> dict | None:
    p = store_path(drafts_dir, rel)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


FIND_SYSTEM = (
    "You read visual novel scenes and split them into beats: the turns of the story (a new topic, a change of "
    "mood, a reveal, someone arriving or leaving, a fight starting, the ending). Output only the list."
)


def find_messages(text: str) -> tuple[list[dict], dict[int, str]]:
    """Messages asking the chat model to split a scene into beats; the text lines are numbered with their
    editor line numbers (staging commands left out)."""
    lines = text.replace("\r\n", "\n").split("\n")
    numbered = {}
    for i in body_lines(lines):
        if is_text_line(lines[i]):
            numbered[i + 1] = _LINE_TAG.sub("", lines[i]).strip()
    listing = "\n".join(f"{k}: {v}" for k, v in numbered.items())
    if len(listing) > 60000:
        raise ValueError("this scene is too long to split into beats in one go")
    user = (f"Scene (line number: line):\n{listing}\n\n"
            "Split the scene into 3 to 7 beats, in order. One line per beat, exactly like this:\n"
            "<number of the beat's first line> | what happens in it, and the mood\n"
            "The first beat starts at the first line. Output only those lines.")
    return [{"role": "system", "content": FIND_SYSTEM}, {"role": "user", "content": user}], numbered


def parse_found(reply: str, numbered: dict[int, str]) -> list[dict]:
    reply = re.sub(r"<think>.*?</think>\s*", "", reply, flags=re.S).replace("**", "")
    keys = sorted(numbered)
    out, last = [], 0
    for line in reply.splitlines():
        m = re.match(r"^\s*(?:\d{1,2}[.)]\s*)?(?:line\s*)?(\d+)\s*[|:\-]\s*(\S.*)$", line, re.I)
        if not m:
            continue
        num = int(m.group(1))
        num = next((k for k in keys if k >= num), None)        # a command line number: the next text line
        if num is None or num <= last:
            continue
        out.append({"text": m.group(2).strip(), "anchor": numbered[num]})
        last = num
    if out and keys:
        out[0]["anchor"] = numbered[keys[0]]
    return out
