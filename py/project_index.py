"""Reads the Divinity Syndrome Unity project so the writer and checker know the
real Yarn commands, characters, emotions and asset names.

Everything is derived from the project files on every run (nothing is cached),
so new commands, characters, backgrounds or music show up automatically.
"""
from __future__ import annotations

import collections
import re
from dataclasses import dataclass, field
from pathlib import Path

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".psd", ".tga", ".bmp", ".gif", ".tif", ".tiff", ".exr", ".hdr"}
AUDIO_EXTS = {".wav", ".mp3", ".ogg", ".aif", ".aiff", ".flac", ".mod", ".it", ".s3m", ".xm"}

# Yarn Spinner 2.4 statements and built-in commands (not registered by the project).
YARN_BUILTIN_COMMANDS = {
    "if", "elseif", "else", "endif", "set", "declare", "jump", "stop", "wait",
}
# Yarn Spinner 2.4 built-in functions: name -> (min args, max args).
YARN_BUILTIN_FUNCTIONS = {
    "visited": (1, 1), "visited_count": (1, 1), "random": (0, 0), "random_range": (2, 2),
    "dice": (1, 1), "round": (1, 1), "round_places": (2, 2), "floor": (1, 1), "ceil": (1, 1),
    "inc": (1, 1), "dec": (1, 1), "decimal": (1, 1), "int": (1, 1),
    "string": (1, 1), "number": (1, 1), "bool": (1, 1),
}


@dataclass
class Param:
    name: str
    type: str          # string | float | int | bool
    optional: bool
    default: str = ""   # as written in the script, without quotes or the f


@dataclass
class CommandSig:
    name: str
    method: str
    params: list[Param]

    @property
    def min_args(self) -> int:
        return sum(1 for p in self.params if not p.optional)

    @property
    def max_args(self) -> int:
        return len(self.params)

    def usage(self) -> str:
        parts = [self.name]
        for p in self.params:
            parts.append(f"[{p.name}:{p.type}]" if p.optional else f"<{p.name}:{p.type}>")
        return "<<" + " ".join(parts) + ">>"


@dataclass
class FunctionSig:
    name: str
    param_types: list[str]
    return_type: str


@dataclass
class Character:
    asset_name: str               # m_Name, e.g. "Gwendolyn"
    character_name: str           # characterName, e.g. "Gwendolyn Fredrickson"
    path: str
    emotions_with_art: set[str] = field(default_factory=set)
    has_default_portrait: bool = False
    tags: dict[str, set[str]] = field(default_factory=dict)   # tag -> emotions with art
    age: str = ""
    portrait_guid: str = ""
    emotion_guids: dict[str, str] = field(default_factory=dict)
    tag_guids: dict[str, dict] = field(default_factory=dict)  # tag -> {"default": guid, "emotions": {e: guid}}

    def portrait_guid_for(self, emotion: str = "Normal", tag: str = "") -> str:
        """Same fallback order as the game: tagged emotion, tagged default, emotion, default portrait."""
        e = emotion.lower()
        if tag and tag.lower() != "standard":
            t = next((v for k, v in self.tag_guids.items() if k.lower() == tag.lower()), None)
            if t:
                hit = next((g for k, g in t["emotions"].items() if k.lower() == e), None)
                if hit or t["default"]:
                    return hit or t["default"]
        hit = next((g for k, g in self.emotion_guids.items() if k.lower() == e), None)
        return hit or self.portrait_guid

    def names(self) -> set[str]:
        out = {self.asset_name, self.character_name}
        return {n for n in out if n}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig", errors="replace")


def _split_params(text: str) -> list[str]:
    parts, depth, cur = [], 0, []
    for ch in text:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return [p.strip() for p in parts]


def _csharp_type(t: str) -> str:
    t = t.strip()
    return {"Single": "float", "Int32": "int", "Boolean": "bool", "String": "string",
            "double": "float", "System.Single": "float"}.get(t, t)


class ProjectIndex:
    def __init__(self, repo: str | Path, scenes_dir: str = "Assets/Resources/Yarn/Yarn Scenes"):
        self.repo = Path(repo)
        self.assets = self.repo / "Assets"
        self.scenes_dir = self.repo / scenes_dir
        self.vn_manager = self.assets / "Scripts" / "Game Managers" / "VNSystemManager.cs"
        self.problems: list[str] = []   # things the index itself could not read
        self._load_commands()
        self._load_emotions()
        self._load_positions()
        self._load_resources()
        self._load_characters()
        self._load_ids()
        self._load_yarn()

    # ---- C# -----------------------------------------------------------
    def _load_commands(self) -> None:
        self.commands: dict[str, CommandSig] = {}
        self.functions: dict[str, FunctionSig] = {}
        if not self.vn_manager.exists():
            self.problems.append(f"VNSystemManager.cs not found at {self.vn_manager}")
            return
        src = _read(self.vn_manager)
        self._vn_src = src
        for m in re.finditer(r'AddCommandHandler(?:<([^>]*)>)?\(\s*"(\w+)"\s*,\s*([^)]*?)\s*\)\s*;', src):
            generic, name, target = m.group(1), m.group(2), m.group(3).strip()
            types = [_csharp_type(t) for t in _split_params(generic)] if generic else []
            params = self._method_params(src, target) if re.fullmatch(r"\w+", target) else None
            if params is None or len(params) != len(types):
                params = [Param(f"arg{i + 1}", t, False) for i, t in enumerate(types)]
            else:
                params = [Param(p.name, types[i] or p.type, p.optional, p.default) for i, p in enumerate(params)]
            self.commands[name] = CommandSig(name, target, params)
        for m in re.finditer(r'AddFunction<([^>]*)>\(\s*"(\w+)"', src):
            types = [_csharp_type(t) for t in _split_params(m.group(1))]
            self.functions[m.group(2)] = FunctionSig(m.group(2), types[:-1], types[-1])

    @staticmethod
    def _method_params(src: str, method: str) -> list[Param] | None:
        m = re.search(r"(?:public|private|protected|internal)[\w\s<>\[\],.]*?\b" + re.escape(method) + r"\s*\(", src)
        if not m:
            return None
        i, depth = m.end(), 1
        start = i
        while i < len(src) and depth:
            if src[i] == "(":
                depth += 1
            elif src[i] == ")":
                depth -= 1
            i += 1
        params = []
        for raw in _split_params(src[start:i - 1]):
            if not raw:
                continue
            decl, _, default = raw.partition("=")
            bits = decl.split()
            if len(bits) < 2:
                continue
            params.append(Param(bits[-1], _csharp_type(bits[-2]), bool(default.strip()),
                                re.sub(r"(?<=\d)f$", "", default.strip()).strip('"')))
        return params

    def _load_emotions(self) -> None:
        self.emotions = ["Normal", "Happy", "Blush", "Sad", "Angry", "Surprised", "Scared", "Disgusted", "Thinking", "Hurt"]
        path = self.assets / "Scripts" / "Scriptable Objects" / "CharacterScriptable.cs"
        if path.exists():
            m = re.search(r"enum\s+Emotion\s*\{([^}]*)\}", _read(path))
            if m:
                names = [re.sub(r"//.*", "", x).strip().split("=")[0].strip() for x in m.group(1).split(",")]
                self.emotions = [n for n in (re.sub(r"//.*$", "", n, flags=re.M).strip() for n in names) if n]
        else:
            self.problems.append("CharacterScriptable.cs not found; using the default emotion list")

    def _load_positions(self) -> None:
        self.positions = {"far_left", "left", "center_left", "left_center", "center", "centre", "middle",
                          "center_right", "right_center", "right", "far_right"}
        self.layouts = {"", "normal", "wide", "tight"}
        src = getattr(self, "_vn_src", "")
        m = re.search(r"bool\s+IsKnownPortraitPosition\s*\(.*?\n\s{4}\}", src, re.S)
        if m:
            found = set(re.findall(r'case\s+"(\w+)"\s*:', m.group(0)))
            if found:
                self.positions = found
        found = set(re.findall(r'"(\w+)"\s*=>', src))
        if {"wide", "tight"} <= found:
            self.layouts = {"", "normal", "wide", "tight"}

    @staticmethod
    def normalise_position(pos: str) -> str:
        return pos.strip().lower().replace("-", "_").replace(" ", "_")

    def is_valid_position(self, pos: str) -> bool:
        try:
            v = float(pos)
            return 0.0 <= v <= 1.0
        except ValueError:
            return self.normalise_position(pos) in self.positions

    # ---- Resources -------------------------------------------------------
    def _load_resources(self) -> None:
        """Every file Resources.Load can see, keyed by lower-case path without extension."""
        self.sprites: dict[str, str] = {}
        self.audio: dict[str, str] = {}
        for res_dir in self.assets.rglob("Resources"):
            if not res_dir.is_dir() or "Editor" in res_dir.relative_to(self.assets).parts:
                continue
            for f in res_dir.rglob("*"):
                ext = f.suffix.lower()
                if ext not in IMAGE_EXTS and ext not in AUDIO_EXTS:
                    continue
                rel = f.relative_to(res_dir).with_suffix("").as_posix()
                (self.sprites if ext in IMAGE_EXTS else self.audio).setdefault(rel.lower(), rel)
        self.music_folder = "Sound/Music"
        ms = list(self.assets.rglob("MusicSettings.cs"))
        if ms:
            m = re.search(r'MusicFolder\s*=\s*"([^"]+)"', _read(ms[0]))
            if m:
                self.music_folder = m.group(1)

    @staticmethod
    def normalise_resource(path: str) -> str:
        p = path.strip().replace("\\", "/")
        if p.lower().startswith("assets/resources/"):
            p = p[len("assets/resources/"):]
        dot, slash = p.rfind("."), p.rfind("/")
        if dot > slash:
            p = p[:dot]
        return p

    def find_sprite(self, path: str) -> str | None:
        return self.sprites.get(self.normalise_resource(path).lower())

    def find_music(self, path: str) -> str | None:
        p = self.normalise_resource(path)
        return self.audio.get(p.lower()) or self.audio.get(f"{self.music_folder}/{p}".lower())

    def find_audio(self, path: str) -> str | None:
        return self.audio.get(self.normalise_resource(path).lower())

    def backgrounds(self) -> list[str]:
        return sorted(v for v in self.sprites.values() if v.startswith("Art/VN Backgrounds/"))

    def cgs(self, include_adult: bool = False) -> list[str]:
        out = []
        for v in self.sprites.values():
            if not v.startswith("Art/VN CGs/"):
                continue
            if not include_adult and "/H-Scenes/" in v:
                continue
            out.append(v)
        return sorted(out)

    def music(self) -> list[str]:
        prefix = self.music_folder.lower() + "/"
        return sorted(v for k, v in self.audio.items() if k.startswith(prefix))

    def sfx(self) -> list[str]:
        prefix = self.music_folder.lower() + "/"
        return sorted(v for k, v in self.audio.items() if not k.startswith(prefix))

    # ---- Characters --------------------------------------------------------
    def _load_characters(self) -> None:
        self.characters: list[Character] = []
        meta = self.assets / "Scripts" / "Scriptable Objects" / "CharacterScriptable.cs.meta"
        guid = None
        if meta.exists():
            m = re.search(r"guid:\s*(\w+)", _read(meta))
            guid = m.group(1) if m else None
        char_dir = self.assets / "Resources" / "Characters"
        for f in sorted(char_dir.rglob("*.asset")) if char_dir.exists() else []:
            text = _read(f)
            if guid and f"guid: {guid}" not in text.split("m_Name:")[0]:
                continue
            c = self._parse_character(f, text)
            if c:
                self.characters.append(c)
        if not self.characters:
            self.problems.append("no Character assets found under Assets/Resources/Characters")

    def _parse_character(self, f: Path, text: str) -> Character | None:
        name = re.search(r"^  m_Name: (.*)$", text, re.M)
        cname = re.search(r"^  characterName: (.*)$", text, re.M)
        if not name:
            return None
        c = Character(name.group(1).strip(), (cname.group(1).strip() if cname else ""),
                      f.relative_to(self.assets).as_posix())
        portrait = re.search(r"^  characterPortrait: \{fileID: (\d+)(?:, guid: (\w+))?", text, re.M)
        c.has_default_portrait = bool(portrait and portrait.group(1) != "0")
        c.portrait_guid = (portrait.group(2) or "") if portrait else ""
        age = re.search(r"^  age: (\S+)", text, re.M)
        c.age = age.group(1) if age else ""
        section, tag = None, None
        pending_emotion = None
        for line in text.splitlines():
            if re.match(r"^  \w", line):
                section = line.strip().split(":")[0]
                tag = None
                continue
            if section == "emotionPortraits":
                m = re.match(r"^  - emotion: (\d+)", line)
                if m:
                    pending_emotion = int(m.group(1))
                m = re.match(r"^    portrait: \{fileID: (\d+)(?:, guid: (\w+))?", line)
                if m and pending_emotion is not None and m.group(1) != "0":
                    if pending_emotion < len(self.emotions):
                        c.emotions_with_art.add(self.emotions[pending_emotion])
                        c.emotion_guids[self.emotions[pending_emotion]] = m.group(2) or ""
            elif section == "taggedPortraitSets":
                m = re.match(r"^  - tag: (.*)$", line)
                if m:
                    tag = m.group(1).strip()
                    c.tags[tag] = set()
                    c.tag_guids[tag] = {"default": "", "emotions": {}}
                    continue
                m = re.match(r"^    defaultPortrait: \{fileID: (\d+)(?:, guid: (\w+))?", line)
                if m and tag and m.group(1) != "0":
                    c.tag_guids[tag]["default"] = m.group(2) or ""
                m = re.match(r"^    - emotion: (\d+)", line)
                if m:
                    pending_emotion = int(m.group(1))
                m = re.match(r"^      portrait: \{fileID: (\d+)(?:, guid: (\w+))?", line)
                if m and tag and pending_emotion is not None and m.group(1) != "0":
                    if pending_emotion < len(self.emotions):
                        c.tags[tag].add(self.emotions[pending_emotion])
                        c.tag_guids[tag]["emotions"][self.emotions[pending_emotion]] = m.group(2) or ""
        return c

    def path_for_guid(self, guid: str) -> Path | None:
        """Image file for a Unity asset guid (portraits), from the .meta files under Art."""
        if not hasattr(self, "_guid_map"):
            self._guid_map: dict[str, Path] = {}
            self._guid_scanned: set[Path] = set()
        if guid in self._guid_map or not guid:
            return self._guid_map.get(guid)
        art = self.assets / "Resources" / "Art"
        for folder in (art / "VN Portraits", art):        # portraits first; the whole Art folder is slow
            if folder in self._guid_scanned or not folder.exists():
                continue
            self._guid_scanned.add(folder)
            for meta in folder.rglob("*.meta"):
                img = meta.with_suffix("")
                if img.suffix.lower() not in IMAGE_EXTS:
                    continue
                with open(meta, encoding="utf-8", errors="replace") as fh:
                    for _ in range(4):
                        m = re.match(r"guid:\s*(\w+)", fh.readline())
                        if m:
                            self._guid_map[m.group(1)] = img
                            break
            if guid in self._guid_map:
                break
        return self._guid_map.get(guid)

    def find_character(self, name: str) -> Character | None:
        """Same lookup as VNSystemManager.GetCharacterByName: characterName, then asset name."""
        n = name.strip().lower()
        for c in self.characters:
            if c.character_name.lower() == n:
                return c
        for c in self.characters:
            if c.asset_name.lower() == n:
                return c
        return None

    # ---- IDs ------------------------------------------------------------
    def _load_ids(self) -> None:
        self.battle_ids: set[str] = set()
        for f in (self.assets / "Resources" / "Battle Scenarios").rglob("*.asset"):
            self.battle_ids.add(f.stem)
            m = re.search(r"^  scenarioId: (.*)$", _read(f), re.M)
            if m and m.group(1).strip():
                self.battle_ids.add(m.group(1).strip())
        self.note_ids: set[str] = set()
        for f in (self.assets / "Resources" / "Notes").rglob("*.asset"):
            m = re.search(r"^  noteId: (.*)$", _read(f), re.M)
            if m and m.group(1).strip():
                self.note_ids.add(m.group(1).strip())
        self.map_nodes: set[str] = set()
        for f in (self.assets / "Scenes").rglob("*.unity"):
            text = _read(f)
            if "nodeId:" in text:
                self.map_nodes.update(x.strip() for x in re.findall(r"^\s*nodeId: (\S.*)$", text, re.M))
        self.tutorial_ids: set[str] = set()
        tut = self.assets / "Resources" / "Tutorials"
        if tut.exists():
            for f in tut.rglob("*.asset"):
                self.tutorial_ids.add(f.stem)
                m = re.search(r"^  (?:tutorialId|id): (.*)$", _read(f), re.M)
                if m and m.group(1).strip():
                    self.tutorial_ids.add(m.group(1).strip())
        self.progress_keys: dict[str, int] = {}
        reg = self.assets / "Resources" / "Progression" / "ProgressionRegistry.asset"
        if reg.exists():
            text = _read(reg)
            for m in re.finditer(r"^  - id: (.*)\n    kind: (\d+)", text, re.M):
                self.progress_keys[m.group(1).strip()] = int(m.group(2))
            for m in re.finditer(r"^    previousIds:\n((?:    - .*\n)+)", text, re.M):
                for old in re.findall(r"^    - (.*)$", m.group(1), re.M):
                    self.progress_keys.setdefault(old.strip(), -1)
        self.conditions: set[str] = set()
        cond = self.assets / "Resources" / "Progression" / "Conditions"
        if cond.exists():
            self.conditions = {f.stem for f in cond.rglob("*.asset")}

    # ---- Yarn ---------------------------------------------------------------
    def _load_yarn(self) -> None:
        # The project's DivSyn.yarnproject compiles **/*.yarn under its own folder.
        projects = [p for p in sorted(self.assets.rglob("*.yarnproject"))
                    if p.parent in self.scenes_dir.parents or p.parent == self.scenes_dir]
        self.yarn_root = projects[0].parent if projects else self.scenes_dir
        self.yarn_files: list[Path] = sorted(f for f in self.yarn_root.rglob("*.yarn") if "~" not in f.as_posix())
        self.node_titles: dict[str, str] = {}
        self.speakers: collections.Counter[str] = collections.Counter()
        for f in self.yarn_files:
            text = _read(f)
            for m in re.finditer(r"^title:\s*(\S+)", text, re.M):
                self.node_titles.setdefault(m.group(1), f.relative_to(self.repo).as_posix())
            for line in text.splitlines():
                s = re.sub(r"\s#line:\w+\s*$", "", line.strip())
                m = re.match(r'^(?:->\s*)?([^:"<>#\[\]{}]{1,40}?):\s*\S', s)
                if m and m.group(1) not in ("title", "tags", "position", "color", "group"):
                    self.speakers[m.group(1).strip()] += 1

    def scene_files(self) -> list[dict]:
        """All scenes under the scenes folder, with whether they are still empty stubs."""
        out = []
        for f in sorted(self.scenes_dir.rglob("*.yarn")):
            text = _read(f)
            rel = f.relative_to(self.scenes_dir).with_suffix("").as_posix()
            titles = re.findall(r"^title:\s*(\S+)", text, re.M)
            body_lines = 0
            in_body = False
            for line in text.splitlines():
                s = line.strip()
                if s == "---":
                    in_body = True
                    continue
                if s.startswith("==="):
                    in_body = False
                    continue
                if in_body and s:
                    body_lines += 1
            out.append({"path": rel, "titles": titles, "empty": body_lines == 0, "lines": body_lines})
        return out

    def speaker_for(self, c: Character, lore_keys: list[str] | None = None) -> str:
        """The speaker label existing scenes use for a character (e.g. Gwendolyn -> Gwen)."""
        candidates = {c.asset_name, c.character_name, c.character_name.split(" ")[0]}
        candidates |= set(lore_keys or [])
        used = [(self.speakers[s], s) for s in candidates if s and self.speakers[s]]
        if used:
            return max(used)[1]
        return c.character_name.split(" ")[0] if c.character_name else c.asset_name
