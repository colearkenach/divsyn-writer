"""Divinity Syndrome Yarn scene writer.

  python yarn_writer.py "Bonus Scenes/Trolley_at_Claws" --brief "MC and Gaz go shopping at Claw's"
  python yarn_writer.py --title Diner_Talk --out "Bonus Scenes/Diner_Talk" --brief "..."
  python yarn_writer.py --lint "C:/.../YarnDrafts/Bonus Scenes/Trolley_at_Claws.yarn"
  python yarn_writer.py --lint-project
  python yarn_writer.py --list
  python yarn_writer.py --publish "Bonus Scenes/Trolley_at_Claws"   (draft -> the project's scene file)
  python yarn_writer.py --serve          (helper for the SillyTavern extension / web panel)

Drafts go to <repo>/YarnDrafts/<same relative path>.yarn, outside Assets, so
Unity and Yarn Spinner never import an unfinished draft. Only Publish writes
under Assets (the scene's file, backed up first; see publish.py).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import difflib
import json
import os
import re
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from llm_client import Cancelled, KoboldClient, KoboldError  # noqa: E402
from project_index import YARN_BUILTIN_COMMANDS, ProjectIndex  # noqa: E402
from characters import CharacterLibrary, build_cards, install_cards  # noqa: E402
from prompt_builder import Lorebook, PromptBuilder  # noqa: E402
import yarn_colons  # noqa: E402
from yarn_checker import YarnChecker, format_problems  # noqa: E402
import beats  # noqa: E402
import branches  # noqa: E402


def load_config() -> dict:
    cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
    local = HERE / "config.local.json"
    if local.exists():
        cfg.update(json.loads(local.read_text(encoding="utf-8")))
    other = os.environ.get("DIVSYN_WRITER_CONFIG")          # a test copy: settings that point at another project
    if other:
        cfg.update(json.loads(Path(other).read_text(encoding="utf-8")))
    return cfg


class Workspace:
    """Project index, lorebook, prompt builder and checker, rebuilt on demand so edits
    to the Unity project or the lorebook are picked up without restarting."""

    def __init__(self, cfg: dict | None = None):
        self.cfg = cfg or load_config()
        self.repo = Path(self.cfg["repo"])
        self.drafts_dir = self.repo / self.cfg.get("drafts_dir", "YarnDrafts")
        self.reload()

    def reload(self) -> None:
        self.index = ProjectIndex(self.repo, self.cfg.get("scenes_dir", "Assets/Resources/Yarn/Yarn Scenes"))
        self.lore = Lorebook(self.default_lorebooks())
        self.builder = PromptBuilder(self.index, self.lore, self.cfg.get("examples", []))
        st = Path(self.cfg.get("sillytavern", str(HERE.parents[1] / "SillyTavern"))) / "data" / self.cfg.get("sillytavern_user", "default-user")
        self.st_characters = st / "characters"
        self.st_worlds = st / "worlds"
        self.characters = CharacterLibrary(self.index, Lorebook(self.cfg["lorebook"]), self.st_characters)
        extra = set()
        sp = HERE / "speakers.txt"
        if sp.exists():
            extra = {l.strip() for l in sp.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")}
        for c in self.characters.custom_refs():
            extra |= {c.name, c.speaker}
        self.checker = YarnChecker(self.index, lore_names=self.lore.person_names(), extra_speakers=extra,
                                   draft_titles=self._draft_titles())

    # ---- lorebooks and characters --------------------------------------------
    def default_lorebooks(self) -> list[str]:
        return list(self.cfg.get("lorebooks") or [self.cfg["lorebook"]])

    def lorebook_catalog(self) -> list[dict]:
        """Lorebooks in LocalAI/Lorebooks and SillyTavern's own lorebooks (read only)."""
        out = []
        folders = [("Lorebooks folder", Path(self.cfg["lorebook"]).parent), ("SillyTavern", self.st_worlds)]
        default = {str(Path(p).resolve()).lower() for p in self.default_lorebooks()}
        for label, folder in folders:
            if not folder.exists():
                continue
            for f in sorted(folder.glob("*.json")):
                out.append({"id": str(f), "name": f.stem, "source": label,
                            "default": str(f.resolve()).lower() in default})
        return out

    def resolve_characters(self, wanted: list[str] | None, scan_text: str) -> list:
        refs = self.characters.all()
        if wanted is None:
            wanted = self.characters.suggest(refs, scan_text)
        by_id = {r.id: r for r in refs}
        out = []
        for w in wanted:
            r = by_id.get(w) or next((x for x in refs if x.name.lower() == w.lower()), None)
            if r and r not in out:
                out.append(r)
        return out

    def _draft_titles(self) -> dict[str, str]:
        out = {}
        if self.drafts_dir.exists():
            for f in self.drafts_dir.rglob("*.yarn"):
                if ".history" in f.parts:
                    continue
                for m in re.finditer(r"^title:\s*(\S+)", f.read_text(encoding="utf-8-sig", errors="replace"), re.M):
                    out.setdefault(m.group(1), f.relative_to(self.repo).as_posix())
        return out

    # ---- paths -----------------------------------------------------------
    @staticmethod
    def clean_rel(rel: str) -> str:
        rel = rel.replace("\\", "/").strip().strip("/")
        if rel.lower().endswith(".yarn"):
            rel = rel[:-5]
        for prefix in ("Assets/Resources/Yarn/Yarn Scenes/", "YarnDrafts/"):
            if rel.lower().startswith(prefix.lower()):
                rel = rel[len(prefix):]
        parts = [p for p in rel.split("/") if p not in ("", ".", "..")]
        if not parts:
            raise ValueError("empty scene path")
        return "/".join(parts)

    def draft_path(self, rel: str) -> Path:
        p = (self.drafts_dir / (self.clean_rel(rel) + ".yarn")).resolve()
        if self.drafts_dir.resolve() not in p.parents:
            raise ValueError(f"draft path escapes {self.drafts_dir}")
        return p

    def stub_path(self, rel: str) -> Path:
        return self.index.scenes_dir / (self.clean_rel(rel) + ".yarn")

    def scenes(self) -> list[dict]:
        out = self.index.scene_files()
        for s in out:
            d = self.draft_path(s["path"])
            s["draft"] = d.exists()
        known = {s["path"] for s in out}
        if self.drafts_dir.exists():
            for f in sorted(self.drafts_dir.rglob("*.yarn")):
                if ".history" in f.parts:
                    continue
                rel = f.relative_to(self.drafts_dir).with_suffix("").as_posix()
                if rel not in known:
                    out.append({"path": rel, "titles": [], "empty": True, "lines": 0, "draft": True, "new": True})
        return out

    # ---- drafts ------------------------------------------------------------
    def save_draft(self, rel: str, text: str) -> tuple[Path, Path | None]:
        """Writes the draft (UTF-8 with BOM, CRLF like the project's scenes). An existing draft
        is first copied to YarnDrafts/.history/ so nothing is ever lost."""
        path = self.draft_path(rel)
        backup = None
        if path.exists():
            old = path.read_bytes()
            new_bytes = self._encode(text)
            if old == new_bytes:
                return path, None
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = self.drafts_dir / ".history" / (self.clean_rel(rel) + f".{stamp}.yarn")
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(old)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self._encode(text))
        return path, backup

    @staticmethod
    def _encode(text: str) -> bytes:
        body = "\r\n".join(text.replace("\r\n", "\n").split("\n"))
        return ("\ufeff" + body).encode("utf-8")

    def lint(self, text: str, path: Path | None = None, draft: bool | None = None, rel: str | None = None):
        if draft is None and path is not None:
            draft = self.drafts_dir.resolve() in path.resolve().parents or "assets" not in [
                x.lower() for x in path.resolve().parts]
        return self.checker.check(text, path, draft=draft, stub_rel=rel)


# ---- turning model output into a clean node ------------------------------------
def finalize(text: str, title: str, index: ProjectIndex) -> tuple[str, list[str]]:
    """Cleans model output into one Yarn node. Returns (text, list of automatic fixes)."""
    fixes = []
    t = text.replace("\r\n", "\n")
    t = re.sub(r"<think>.*?</think>\s*", "", t, flags=re.S)
    t = re.sub(r"^```[a-zA-Z]*\s*$", "", t, flags=re.M)
    m = re.search(r"^title:", t, re.M)
    if m:
        t = t[m.start():]
    else:
        t = f"title: {title}\ntags:\n---\n" + t
    n_tags = len(re.findall(r"#line:\w+", t))
    if n_tags:
        t = re.sub(r"[ \t]*#line:\w+", "", t)
        fixes.append(f"removed {n_tags} #line tag(s) the model wrote")
    lines = [l.rstrip() for l in t.split("\n")]
    # Keep only the first node.
    out, in_body, ended = [], False, False
    for l in lines:
        if not in_body and l.strip() == "---":
            in_body = True
        elif in_body and l.strip().startswith("==="):
            out.append("===")
            ended = True
            break
        out.append(l)
    if not ended:
        while out and not out[-1].strip():
            out.pop()
        out.append("===")
        fixes.append("added the closing === (the model stopped before writing it)")
    # Title header must match the node being written.
    for i, l in enumerate(out):
        if l.startswith("title:"):
            if l.split(":", 1)[1].strip() != title:
                out[i] = f"title: {title}"
                fixes.append(f"set the title header back to {title}")
            break
    # Stray brackets the model leaves after a closing quote: Gaz: "...")
    for i, l in enumerate(out):
        m = re.match(r'^(\s*[^:"<>#]{1,40}:\s*"[^"]*")\s*[)\]]+\s*$', l)
        if m:
            out[i] = m.group(1)
            fixes.append(f"line {i + 1}: removed a stray bracket after the closing quote")
    out, more = _auto_fix(out, index)
    fixes += more
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text, more = branches.tidy(text, index, known_speakers(index))
    fixes += more
    # Colons Yarn would read as a speaker's name ("It's 5:30" -> speaker "It's 5"): see yarn_colons.py.
    low = {k.lower() for k in known_speakers(index)}
    text, more = yarn_colons.fix_yarn(text, lambda label: label.lower() in low or branches.looks_like_name(label))
    if more:
        fixes.append(f"rewrote the colons in {len(more)} line(s) that Yarn would have read as a speaker's name: "
                     + "; ".join(more[:4]) + (" ..." if len(more) > 4 else ""))
    return text.strip("\n") + "\n", fixes


def known_speakers(index: ProjectIndex) -> set[str]:
    """Speaker labels the game already uses, and each character's label: these are never renamed or turned into
    narration by the tidy-up (unquoted lines like MC: (thought) are deliberate)."""
    out = set(index.speakers) | {"MC"}
    for c in index.characters:
        out.add(index.speaker_for(c))
    return out


SPEAKER_RE = re.compile(r'^(\s*)([^:"<>#\[\]{}]{1,40}?):\s*"')
FREE_SLOTS = ("right", "left", "center", "far_right", "far_left")


def fix_command_name(name: str, known: set[str]) -> str | None:
    """The real command a misspelled one stands for, only when that is unambiguous: the same name apart from
    doubled underscores or case (Artemis writes set_portrait__emotion), or a near-identical spelling that matches
    exactly one command (set_portait_emotion). None when the name is known or no single command fits."""
    if name in known:
        return None

    def norm(s: str) -> str:
        return re.sub(r"_+", "_", s.lower()).strip("_")
    same = [k for k in known if norm(k) == norm(name)]
    if len(same) == 1:
        return same[0]
    close = difflib.get_close_matches(norm(name), [norm(k) for k in known], n=2, cutoff=0.9)
    if len(close) == 1:
        hit = [k for k in known if norm(k) == close[0]]
        return hit[0] if len(hit) == 1 else None
    return None


def _auto_fix(lines: list[str], index: ProjectIndex) -> tuple[list[str], list[str]]:
    """Fixes mistakes models make often: a character name where a slot belongs, a bare
    background name without its folder, and a character who speaks (or gets an expression)
    without ever being shown with show_portrait."""
    fixes = []
    slots: dict[str, str] = {}          # slot -> character asset name
    by_name = {}
    for c in index.characters:
        for n in c.names() | {c.character_name.split(" ")[0]}:
            by_name[n.lower()] = c.asset_name
    # Speaker labels used in the scenes (Gwen -> Gwendolyn) also resolve to their character.
    for c in index.characters:
        for label in index.speakers:
            if label.lower() not in by_name and c.asset_name.lower().startswith(label.lower()) and len(label) >= 3:
                by_name[label.lower()] = c.asset_name
    bg_by_base = {}
    for p in index.sprites.values():
        bg_by_base.setdefault(p.split("/")[-1].lower(), []).append(p)
    known_cmds = set(index.commands) | set(YARN_BUILTIN_COMMANDS)

    def next_unshown_speaker(start: int) -> str | None:
        for later in lines[start:start + 8]:
            m = SPEAKER_RE.match(later)
            if m:
                asset = by_name.get(m.group(2).strip().lower())
                return asset if asset and asset not in slots.values() else None
            if later.strip().startswith(("->", "===")):
                return None
        return None

    out: list[str] = []
    in_body = False
    on_cg = False                       # a full-screen CG is showing: portraits are optional there
    for ln, line in enumerate(lines, 1):
        if not in_body:
            in_body = line.strip() == "---"
            out.append(line)
            continue
        m = re.match(r"^(\s*)<<(\w+)\s*(.*?)>>\s*$", line)
        if not m:
            sm = SPEAKER_RE.match(line)
            asset = by_name.get(sm.group(2).strip().lower()) if sm else None
            if asset and asset not in slots.values() and not on_cg:
                free = [s for s in (("left",) if asset == "MC" else ()) + FREE_SLOTS if s not in slots]
                if free:
                    slots[free[0]] = asset
                    out.append(f"{sm.group(1)}<<show_portrait {free[0]} {asset} Normal>>")
                    fixes.append(f"line {len(out)}: showed {asset} in slot '{free[0]}' before their first line")
            out.append(line)
            continue
        indent, cmd, rest = m.groups()
        args = re.findall(r'"[^"]*"|\S+', rest)
        before = list(args)
        written = cmd
        real = fix_command_name(cmd, known_cmds)
        if real:
            cmd = real
            fixes.append(f"line {len(out) + 1}: command '{written}' -> '{real}'")
        if cmd in ("set_scene", "clear_portraits", "reset_stage"):
            slots.clear()
        if cmd in ("set_scene", "set_background", "crossfade_background") and args:
            raw = args[0].strip('"')
            on_cg = "vn cgs/" in raw.lower()
            if not index.find_sprite(raw):
                cands = bg_by_base.get(raw.split("/")[-1].lower(), [])
                vn = [c for c in cands if c.startswith("Art/VN ")]
                if len(vn) == 1:
                    args[0] = f'"{vn[0]}"'
                    fixes.append(f"line {len(out) + 1}: background '{raw}' -> '{vn[0]}'")
        if cmd == "show_portrait" and len(args) >= 2:
            slots[args[0].lower()] = by_name.get(args[1].strip('"').lower(), args[1])
        elif cmd in ("set_portrait_emotion", "set_portrait_tag", "hide_portrait", "focus_portrait",
                     "shake_portrait", "flip_portrait", "tint_portrait", "bring_portrait_front") and args:
            slot = args[0].lower()
            if slot not in slots and slot not in ("all", "none"):
                asset = by_name.get(slot)
                owners = [s for s, a in slots.items() if asset and a == asset]
                if len(owners) == 1:
                    fixes.append(f"line {len(out) + 1}: slot '{args[0]}' -> '{owners[0]}' (that is where {asset} is shown)")
                    args[0] = owners[0]
                elif cmd == "set_portrait_emotion" and len(args) >= 2 and not asset:
                    # An expression for an empty slot right before someone unshown speaks: show them there.
                    speaker = next_unshown_speaker(ln)
                    if speaker:
                        slots[slot] = speaker
                        out.append(f"{indent}<<show_portrait {args[0]} {speaker} {args[1]}>>")
                        fixes.append(f"line {len(out)}: showed {speaker} in slot '{args[0]}' (the model set an "
                                     "expression there without showing anyone)")
                        continue
            if cmd == "hide_portrait":
                slots.pop(args[0].lower(), None)
        if args == before and cmd == written:
            out.append(line)
        else:
            out.append(f"{indent}<<{cmd}{' ' + ' '.join(args) if args else ''}>>")
    return out, fixes


def node_complete(text: str) -> bool:
    after = text.split("\n---\n", 1)
    return len(after) == 2 and re.search(r"^===\s*$", after[1], re.M) is not None


def _merge_continuation(existing: str, chunk: str) -> str:
    """If a continuation repeats the end of the existing text, drop the repeated part."""
    if chunk.lstrip().startswith("title:"):
        return ""   # the model restarted the scene; ignore this pass
    tail = existing[-400:]
    for k in range(min(len(tail), len(chunk)), 20, -1):
        if tail.endswith(chunk[:k]):
            return chunk[k:]
    return chunk


def make_plan(ws: Workspace, rel: str | None, brief: str, title: str | None = None, *, target_lines: str = "70-120",
              extra_keywords: str = "", examples: list[str] | None = None, characters: list[str] | None = None,
              lorebooks: list[str] | None = None, token_budget: int | None = None, count_tokens=None):
    """Builds the prompt. characters=None picks the characters named in the brief; lorebooks=None
    uses the configured default (Divinity Syndrome)."""
    builder = ws.builder
    if lorebooks is not None:
        builder = PromptBuilder(ws.index, Lorebook(lorebooks), ws.cfg.get("examples", []))
    scan = " ".join([brief, re.sub(r"[_/]+", " ", (rel or "") + " " + (title or "")), extra_keywords])
    chars = ws.resolve_characters(characters, scan)
    plan = builder.build(rel, brief, title=title, target_lines=target_lines, extra_keywords=extra_keywords,
                         token_budget=token_budget, count_tokens=count_tokens, examples=examples, characters=chars,
                         example_budget=int(ws.cfg.get("example_tokens", 8000)) or None)
    plan.characters = [c.name for c in chars]
    return plan


def _cut_partial_line(chunk: str, finish: str) -> str:
    """A beat cut off by the token limit ends mid-line; drop that half line."""
    if finish == "length" and "\n" in chunk and not chunk.endswith("\n"):
        return chunk[: chunk.rfind("\n") + 1]
    return chunk


def generate(ws: Workspace, rel: str | None, brief: str, title: str | None = None, *,
             target_lines: str = "70-120", extra_keywords: str = "", examples: list[str] | None = None,
             characters: list[str] | None = None, lorebooks: list[str] | None = None,
             temperature: float | None = None, on_event=None, cancel: threading.Event | None = None,
             save: bool = True, branch_mode: str | None = None) -> dict:
    """Generates one scene. on_event(dict) receives {'type': 'status'|'token'|'prompt', ...}."""
    emit = on_event or (lambda e: None)
    cfg = ws.cfg
    ws.reload()
    if rel:
        rel = ws.clean_rel(rel)
        if not ws.stub_path(rel).exists() and not title:
            title = re.sub(r"\W", "_", Path(rel).name)
    elif title:
        rel = title
    else:
        raise ValueError("give a scene path (e.g. 'Bonus Scenes/Trolley_at_Claws') or a --title")

    client = KoboldClient(cfg["kobold_url"], cfg.get("retry_seconds", 180),
                          log=lambda msg: emit({"type": "status", "message": msg}))
    st = client.wait_until_up(cancel)
    ctx = st["ctx"] or 16384
    max_new = int(cfg.get("max_new_tokens", 3000))
    hi_lines = max([int(x) for x in re.findall(r"\d+", target_lines or "")] or [120])
    # Room for the whole scene written so far plus the next beat (about 20 tokens a line).
    reserve = max(max_new, hi_lines * 22 + 1500) + 512
    plan = make_plan(ws, rel, brief, title, target_lines=target_lines, extra_keywords=extra_keywords,
                     examples=examples, characters=characters, lorebooks=lorebooks,
                     token_budget=ctx - reserve, count_tokens=client.count_tokens)

    temp = temperature if temperature is not None else float(cfg.get("temperature", 0.8))
    use_beats = cfg.get("beats", True) is not False
    beat_list, source = ([], "off")
    if use_beats:
        emit({"type": "status", "message": "Planning the beats of the brief..."})
        beat_list, source = beats.plan_beats(brief, plan.characters, target_lines, client, cancel=cancel,
                                             log=lambda m: emit({"type": "status", "message": m}))
    if beat_list:
        plan.user += beats.user_note(beat_list)
        origin = {"brief": "taken from your list", "planned": "planned from the brief",
                  "whole brief": "the planner gave no list; the whole brief is one beat"}.get(source, source)
        emit({"type": "status", "message": f"Beats ({origin}):\n" +
              "\n".join(f"{i}. {b}" for i, b in enumerate(beat_list, 1))})

    prompt_tokens = client.count_tokens(plan.system + plan.user + plan.prefill)
    emit({"type": "prompt", "model": st["model"], "ctx": st["ctx"], "prompt_tokens": prompt_tokens,
          "title": plan.title, "lore": plan.lore_titles, "examples": plan.examples, "trimmed": plan.trimmed,
          "characters": plan.characters, "beats": beat_list})

    text = plan.prefill
    emit({"type": "token", "text": text})
    base = plan.messages()[:2]
    on_token = lambda p: emit({"type": "token", "text": p})  # noqa: E731
    passes = 0

    def room() -> int:
        """Tokens left for the next call within the context."""
        used = prompt_tokens + client.count_tokens(text[len(plan.prefill):])
        return max(256, min(max_new, ctx - used - 64))

    if beat_list:
        # One call per beat. The marker line right before the model writes says which beat comes next; the
        # model stops when it starts the next marker itself (stop string) or reaches the beat's token limit.
        n = len(beat_list)
        span = beats.lines_per_beat(target_lines, n)
        # About 20 tokens a line (measured with Artemis); the models fill whatever they are given, so this
        # limit is what keeps the scene near the chosen length. A cut beat ends at its last full line.
        beat_tokens = max(300, min(2000, span[1] * 21 + 60))
        raw_anchors: list[str] = []      # each beat's first line, so the Image tab can find the beat again
        for i, beat in enumerate(beat_list, 1):
            last = i == n
            mark = beats.marker(i, n, beat, span) + ("  This is the last beat: end the scene here, then === on its own line."
                                                     if last else "")
            add = ("" if text.endswith("\n") else "\n") + mark + "\n"
            text += add
            on_token(add)
            emit({"type": "status", "message": f"Writing beat {i} of {n}..."})
            stop = ["\n// Beat", "// Beat"] + ([] if last else ["\n==="])
            passes += 1
            chunk, finish = client.stream_chat(base + [{"role": "assistant", "content": text}],
                                               min(beat_tokens, room()), temp, on_token=on_token, cancel=cancel, stop=stop)
            chunk = _merge_continuation(text, chunk)
            chunk = _cut_partial_line(chunk, finish)
            if not last:
                chunk = re.sub(r"\n?^===\s*$.*", "", chunk, flags=re.M | re.S)   # closed too early: keep going
            text += chunk if chunk.endswith("\n") or not chunk else chunk + "\n"
            raw_anchors.append(beats.first_text_line(chunk))
            if not chunk.strip():
                emit({"type": "status", "message": f"Beat {i} came back empty; going on with the next one."})
        if not node_complete(text):
            add = "// Ending: finish the last beat in a few lines, then close the node with === on its own line.\n"
            text += add
            on_token(add)
            passes += 1
            chunk, finish = client.stream_chat(base + [{"role": "assistant", "content": text}],
                                               min(600, room()), temp, on_token=on_token, cancel=cancel,
                                               stop=["\n// Beat", "// Beat"])
            text += _cut_partial_line(_merge_continuation(text, chunk), finish)
        text = beats.strip_markers(text)
    else:
        for attempt in range(1 + int(cfg.get("max_continuations", 4))):
            passes += 1
            if attempt:
                emit({"type": "status", "message": f"Scene not finished yet; continuing (pass {attempt + 1})..."})
            chunk, finish = client.stream_chat(base + [{"role": "assistant", "content": text}], room(), temp,
                                               on_token=on_token, cancel=cancel)
            if attempt:
                merged = _merge_continuation(text, chunk)
                if merged != chunk:
                    emit({"type": "status", "message": "Dropped text the model repeated while continuing."})
                chunk = merged
            text += chunk
            if node_complete(text):
                break
            if finish not in ("length", "dropped"):
                break   # the model ended its turn without ===; finalize() closes the node

    final, fixes = finalize(text, plan.title, ws.index)
    if beat_list:
        emit({"type": "text", "text": final})
    # What follows each option, written in full (see branches.py)
    mode = branch_mode or cfg.get("branches", "full")
    if mode in branches.BRANCH_LINES and re.search(r"^\s*->", final, re.M):
        emit({"type": "text", "text": final})
        expanded, notes = branches.expand(final, plan.system, brief, client, mode=mode, temperature=temp, emit=emit,
                                          cancel=cancel)
        final, more = finalize(expanded, plan.title, ws.index)
        fixes += notes + [f for f in more if f not in fixes]
        emit({"type": "text", "text": final})
    result = {"title": plan.title, "rel": rel, "text": final, "fixes": fixes, "passes": passes,
              "characters": plan.characters,
              "model": st["model"], "lore": plan.lore_titles, "examples": plan.examples}
    path = ws.draft_path(rel)
    if beat_list:
        result["beats"] = beat_list
    if save:
        path, backup = ws.save_draft(rel, final)
        result["saved_to"] = str(path)
        result["backup"] = str(backup) if backup else None
        if beat_list:
            try:
                anchors = beats.anchors_for(final, raw_anchors)
                beats.save_scene_beats(ws.drafts_dir, rel, [{"text": b, "anchor": a} for b, a in zip(beat_list, anchors)],
                                       source)
            except (OSError, ValueError) as e:
                emit({"type": "status", "message": f"Couldn't save the scene's beats for the Image tab ({e})."})
    problems = ws.lint(final, path, draft=True, rel=rel)
    result["problems"] = [p.to_dict() for p in problems]
    return result


def install_extension(cfg: dict) -> int:
    """Copies the SillyTavern loader into a new folder under SillyTavern's user extensions.
    Only that folder is written; no SillyTavern settings are touched."""
    import shutil
    st = Path(cfg.get("sillytavern", str(HERE.parents[1] / "SillyTavern")))
    user_ext = st / "data" / cfg.get("sillytavern_user", "default-user") / "extensions"
    if not user_ext.parent.exists():
        print(f"SillyTavern user folder not found: {user_ext.parent}", file=sys.stderr)
        return 1
    dest = user_ext / "yarn-writer"
    dest.mkdir(parents=True, exist_ok=True)
    for f in (HERE / "st-extension").iterdir():
        if f.is_file():
            shutil.copy2(f, dest / f.name)
    print(f"Installed the SillyTavern extension to {dest}")
    print("Reload SillyTavern in the browser (F5); DivSyn Writer appears in the Extensions (magic wand) menu.")
    return 0


# ---- CLI ---------------------------------------------------------------------
def _print_result(res: dict) -> None:
    print()
    for f in res["fixes"]:
        print(f"  auto-fix: {f}")
    probs = res["problems"]
    shown = res.get("saved_to") or res["rel"]
    from yarn_checker import Problem
    print(format_problems([Problem(**p) for p in probs], shown))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Divinity Syndrome Yarn scene writer (local LLM via KoboldCpp)")
    ap.add_argument("scene", nargs="?", help='scene path under Yarn Scenes, e.g. "Bonus Scenes/Trolley_at_Claws"')
    ap.add_argument("--brief", "-b", default="", help="what should happen in the scene")
    ap.add_argument("--brief-file", help="read the brief from a text file")
    ap.add_argument("--title", help="node title (for a new scene that has no stub)")
    ap.add_argument("--out", help="relative draft path for a new scene (default: the title)")
    ap.add_argument("--lines", default="70-120", help="target length in lines (default 70-120)")
    ap.add_argument("--keywords", default="", help="extra lorebook keywords to pull in")
    ap.add_argument("--characters", help="comma-separated characters to reference (default: those named in the brief)")
    ap.add_argument("--lorebook", action="append", help="lorebook .json to use (repeatable; default: Divinity Syndrome)")
    ap.add_argument("--list-characters", action="store_true", help="list characters the writer can reference")
    ap.add_argument("--build-cards", action="store_true", help="build SillyTavern cards for the main cast into cards/")
    ap.add_argument("--install-cards", action="store_true", help="copy cards/ into SillyTavern (never overwrites)")
    ap.add_argument("--temperature", type=float)
    ap.add_argument("--branches", choices=["full", "long", "short"], help="what follows each option of a choice: written in full (default full) or as drafted (short)")
    ap.add_argument("--prompt-only", action="store_true", help="print the assembled prompt and exit")
    ap.add_argument("--lint", metavar="FILE", nargs="+", help="check Yarn file(s) and exit")
    ap.add_argument("--draft-rules", action="store_true", help="with --lint: apply draft rules (no #line tags) even under Assets")
    ap.add_argument("--lint-project", action="store_true", help="check every scene in the Unity project")
    ap.add_argument("--list", action="store_true", help="list scenes, which are empty stubs, and which have drafts")
    ap.add_argument("--publish", metavar="SCENE", help="publish the saved draft of SCENE into the project's Yarn Scenes folder")
    ap.add_argument("--force", action="store_true", help="with --publish: publish even if the checker reports errors")
    ap.add_argument("--no-tags", action="store_true", help="with --publish: don't add #line tags")
    ap.add_argument("--serve", action="store_true", help="run the helper for the SillyTavern extension / web panel")
    ap.add_argument("--install-extension", action="store_true",
                    help="copy st-extension/ into SillyTavern's data/default-user/extensions/yarn-writer")
    ap.add_argument("--port", type=int)
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    if args.serve:
        from server import serve
        return serve(args.port)
    if args.install_extension:
        return install_extension(load_config())
    if args.build_cards or args.install_cards:
        ws = Workspace()
        if args.build_cards:
            for r in build_cards(ws.index, Lorebook(ws.cfg["lorebook"]), ws.st_characters,
                                 Path(ws.cfg.get("sillytavern", str(HERE.parents[1] / "SillyTavern"))) / "public" / "img" / "ai4.png"):
                print(f"{r['name']:<28} {r['status']}")
        if args.install_cards:
            for r in install_cards(ws.st_characters):
                print(f"{r['name']:<28} {r['status']}")
            print("Reload SillyTavern (F5) to see the new cards.")
        return 0

    ws = Workspace()
    if ws.index.problems:
        for p in ws.index.problems:
            print(f"warning: {p}", file=sys.stderr)

    if args.publish:
        import publish as PB
        d = ws.draft_path(args.publish)
        if not d.exists():
            print(f"no saved draft for {args.publish} ({d})", file=sys.stderr)
            return 2
        res = PB.publish(ws, args.publish, d.read_text(encoding="utf-8-sig"), force=args.force,
                         tags=not args.no_tags, log=print)
        if not res["published"]:
            print(res["message"])
            print(format_problems([p for p in ws.lint(d.read_text(encoding="utf-8-sig"), d, draft=True,
                                                     rel=ws.clean_rel(args.publish)) if p.severity == "error"]))
            return 1
        print(f"Published {res['file']}" + (" (unchanged)" if res["unchanged"] else "") +
              (f", {res['tags_added']} line tag(s) added" if res["tags_added"] else ""))
        if res["backup"]:
            print(f"Previous version: {res['backup']}")
        if res.get("bridge"):
            print(res["bridge"])
        print(PB.unity_message(res))
        for e in (res.get("unity") or {}).get("errors", []):
            print("  " + e)
        return 0 if not res.get("unity") or res["unity"].get("ok") else 1
    if args.list_characters:
        for r in ws.characters.all():
            print(f"{r.source:<7} {r.name:<30} speaker={r.speaker or '-':<10} portrait={r.portrait or '-'}"
                  + ("  (minor)" if r.minor else ""))
        return 0

    if args.list:
        for s in ws.scenes():
            state = "new draft" if s.get("new") else ("empty stub" if s["empty"] else f"{s['lines']} lines")
            print(f"{s['path']:<45} {state:<12} {'draft' if s['draft'] else ''}")
        return 0

    if args.lint or args.lint_project:
        files = [Path(f) for f in (args.lint or [])]
        if args.lint_project:
            files += ws.index.yarn_files
        worst = 0
        for f in files:
            if not f.exists() and not f.is_absolute():
                cand = ws.draft_path(str(f)) if not str(f).lower().endswith(".yarn") else ws.drafts_dir / f
                f = cand if cand.exists() else f
            if not f.exists():
                print(f"{f}: file not found", file=sys.stderr)
                worst = 2
                continue
            text = f.read_text(encoding="utf-8-sig")
            rel = None
            try:
                rel = f.resolve().relative_to(ws.drafts_dir.resolve()).with_suffix("").as_posix()
            except ValueError:
                pass
            probs = ws.lint(text, f, draft=True if args.draft_rules else None, rel=rel)
            print(format_problems(probs, str(f)))
            if any(p.severity == "error" for p in probs):
                worst = max(worst, 1)
        return worst

    brief = args.brief
    if args.brief_file:
        brief = Path(args.brief_file).read_text(encoding="utf-8")
    rel = args.scene or args.out
    if args.prompt_only:
        plan = make_plan(ws, ws.clean_rel(rel) if rel else None, brief, title=args.title,
                         target_lines=args.lines, extra_keywords=args.keywords,
                         characters=[c.strip() for c in args.characters.split(",")] if args.characters else None,
                         lorebooks=args.lorebook)
        for m in plan.messages():
            print(f"===== {m['role']} =====\n{m['content']}\n")
        return 0
    if not rel and not args.title:
        ap.error("give a scene path, or --title for a new scene")

    def on_event(e):
        if e["type"] == "token":
            print(e["text"], end="", flush=True)
        elif e["type"] == "status":
            print(f"\n[{e['message']}]", file=sys.stderr, flush=True)
        elif e["type"] == "prompt":
            print(f"[characters: {', '.join(e.get('characters') or []) or 'none'}]", file=sys.stderr)
            print(f"[model {e['model']}, context {e['ctx']}, prompt {e['prompt_tokens']} tokens; lore: "
                  f"{', '.join(e['lore'])}; examples: {', '.join(e['examples'])}"
                  + (f"; trimmed: {'; '.join(e['trimmed'])}" if e["trimmed"] else "") + "]",
                  file=sys.stderr, flush=True)

    try:
        res = generate(ws, rel, brief, title=args.title, target_lines=args.lines, extra_keywords=args.keywords,
                       characters=[c.strip() for c in args.characters.split(",")] if args.characters else None,
                       lorebooks=args.lorebook,
                       temperature=args.temperature, on_event=on_event, branch_mode=args.branches)
    except (KoboldError, ValueError) as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 2
    except (Cancelled, KeyboardInterrupt):
        KoboldClient(ws.cfg["kobold_url"]).abort()
        print("\ncancelled", file=sys.stderr)
        return 130
    _print_result(res)
    print(f"\nDraft written to: {res['saved_to']}")
    if res.get("backup"):
        print(f"Previous draft kept at: {res['backup']}")
    return 1 if any(p["severity"] == "error" for p in res["problems"]) else 0


if __name__ == "__main__":
    sys.exit(main())
