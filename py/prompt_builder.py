# prompt_builder.py for the hosted page: the lorebook reader, without the prompts (made by build_pages.py).
"""Builds the chat prompt for a Divinity Syndrome Yarn scene: style rules, the
real command reference, real asset names, lore from the SillyTavern lorebook
and finished scenes as examples (with #line tags removed)."""

from __future__ import annotations

import json

import re

from dataclasses import dataclass, field

from pathlib import Path

from project_index import ProjectIndex

STAGING_COMMANDS = [
    "set_scene", "set_background", "crossfade_background", "show_portrait", "set_portrait_emotion",
    "hide_portrait", "flip_portrait", "set_portrait_tag", "arrange_portraits", "focus_portrait",
    "shake_portrait", "fade_out", "fade_in", "fade_stage_out", "fade_stage_in", "shake_stage",
    "flash_stage", "play_bgm", "stop_bgm", "wait",
]

@dataclass
class LoreEntry:
    uid: str
    title: str
    keys: list[str]
    content: str
    constant: bool

class Lorebook:
    """One or more SillyTavern lorebooks ({"entries": {uid: {key, content, comment, constant}}})."""

    def __init__(self, paths):
        if isinstance(paths, (str, Path)):
            paths = [paths]
        self.paths = [Path(p) for p in paths]
        self.entries: list[LoreEntry] = []
        for path in self.paths:
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            for uid, e in data.get("entries", {}).items():
                if e.get("disable"):
                    continue
                keys = [k for k in (e.get("key") or []) + (e.get("keysecondary") or []) if isinstance(k, str) and k.strip()]
                self.entries.append(LoreEntry(f"{path.stem}:{uid}", e.get("comment", ""), keys, e.get("content", ""),
                                              bool(e.get("constant"))))

    @staticmethod
    def _norm(s: str) -> str:
        return re.sub(r"['’´`]", "", s)

    def always(self) -> list[LoreEntry]:
        out = []
        for e in self.entries:
            if e.constant or e.title.startswith("Overview:") or e.title.startswith("Person: MC"):
                out.append(e)
        return out

    def matching(self, text: str) -> list[tuple[LoreEntry, list[str]]]:
        norm_text = self._norm(text)
        out = []
        for e in self.entries:
            hits = []
            for k in e.keys:
                nk = self._norm(k).strip()
                if not nk or "�" in nk:
                    continue
                flags = 0 if len(nk) <= 3 else re.I   # short keys (Vi, CR, MC, Xi) must match case
                if re.search(rf"(?<![\w]){re.escape(nk)}(?![\w])", norm_text, flags):
                    hits.append(k)
            if hits:
                out.append((e, hits))
        return out

    def person_names(self) -> set[str]:
        names = set()
        for e in self.entries:
            if not e.title.startswith("Person:"):
                continue
            title = re.sub(r"\s*\(.*\)", "", e.title.split(":", 1)[1]).strip()
            names.add(title)
            names.add(title.split(" ")[0])
            for k in e.keys:
                words = k.split()
                if 1 <= len(words) <= 3 and all(w[:1].isupper() for w in words) and "�" not in k:
                    names.add(k)
        return {n for n in names if n and not n.startswith("The ")}

    def keys_for(self, names: set[str]) -> list[str]:
        """Lore keys of the Person entry whose keys include any of these names (for speaker labels)."""
        low = {n.lower() for n in names}
        for e in self.entries:
            if e.title.startswith("Person:") and any(k.lower() in low for k in e.keys):
                return e.keys
        return []

def strip_line_tags(text: str) -> str:
    return re.sub(r"[ \t]*#line:\w+", "", text)

class PromptBuilder:
    """Prompts are built by the local writer only (the hosted page doesn't generate)."""

    def __init__(self, index, lorebook, examples):
        self.index, self.lore, self.examples = index, lorebook, examples

    def build(self, *a, **k):
        raise ValueError("the hosted page doesn't generate scenes")
