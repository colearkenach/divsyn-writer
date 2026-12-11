"""The game's data assets for the DivSyn Writer's data tabs (Dec 2026): Characters, Classes, Manifests, Weapons,
Powers, Status Effects, Notes, Battles, and every other ScriptableObject under Assets/Resources ("More").

The forms come from the scripts (cs_schema.py), the values from the .asset files (unity_doc.py). Saving changes only
the edited fields; the previous file goes to YarnDrafts/.history/project first. New assets are made blank (the
script's defaults) or as a copy of another, with a fresh .meta guid and, for content with stable IDs (U001, P001,
M001, W001, Note001), the first free ID, as the editor's ContentIdAutoAssignment would give it.

Also lists what the pickers offer: other assets by type, sprites (single sprites and the sprites of small sheets),
prefabs, audio, animators, Yarn nodes, music tracks, story keys, character / note / battle IDs, scenes, map nodes.
Standard library only.
"""
from __future__ import annotations

import collections
import hashlib
import re
import shutil
import time
import uuid
from pathlib import Path

import cs_schema as CS
import unity_doc as UD

# The data tabs, in order: (tab id, label, script class). Every other ScriptableObject type goes under More.
TABS = [("characters", "Characters", "CharacterScriptable"), ("classes", "Classes", "ClassScriptable"),
        ("manifests", "Manifests", "ManifestScriptable"), ("weapons", "Weapons", "WeaponScriptable"),
        ("powers", "Powers", "PowerScriptable"), ("status", "Status Effects", "StatusEffectScriptableObject"),
        ("notes", "Notes", "NoteDefinition"), ("battles", "Battles", "BattleScenarioDefinition")]
# Name and stable-ID fields (ContentIdUtility's prefixes). Other types: the first of NAME_FIELDS they have.
TYPE_INFO = {
    "CharacterScriptable": {"name": "characterName", "id": "characterID", "prefix": "U", "label": "Character"},
    "ClassScriptable": {"name": "className", "label": "Class"},
    "ManifestScriptable": {"name": "manifestName", "id": "manifestID", "prefix": "M", "label": "Manifest"},
    "WeaponScriptable": {"name": "weaponName", "id": "weaponID", "prefix": "W", "label": "Weapon"},
    "PowerScriptable": {"name": "powerName", "id": "powerID", "prefix": "P", "label": "Power"},
    "StatusEffectScriptableObject": {"name": "statusName", "label": "Status Effect"},
    "NoteDefinition": {"name": "topic", "id": "noteId", "prefix": "Note", "label": "Note"},
    "BattleScenarioDefinition": {"name": "displayName", "id": "scenarioId", "label": "Battle"},
    "CaseDefinition": {"name": "title", "label": "Case"},
    "TutorialPage": {"name": "title", "id": "tutorialId", "label": "Tutorial Page"},
    "ProgressionRegistry": {"label": "Story Flags (Progression Registry)"},
    "BattleAIProfile": {"label": "AI Profile"},
}
NAME_FIELDS = ("displayName", "title", "topic", "name")
SKIP_FOLDERS = {"Art", "Fonts"}            # under Resources: pictures, tiles and fonts, no game data
IMAGE_EXTS = (".png", ".jpg", ".jpeg")
SMALL_SHEET = 400          # sheets with more sprites than this (tilesets) aren't listed in the picker
OBJECT_EXTS = {"prefab": (".prefab",), "audio": (".wav", ".mp3", ".ogg", ".aif", ".aiff", ".flac"),
               "animator": (".controller", ".overrideController"), "material": (".mat",), "animation": (".anim",),
               "text": (".txt", ".json", ".bytes", ".csv")}
_GUID_RE = re.compile(r"^guid: (\w+)", re.M)
_SCRIPT_RE = re.compile(r"m_Script: \{fileID: \d+, guid: (\w+)")


class DataError(ValueError):
    pass


def _read(p: Path) -> str:
    return p.read_bytes().decode("utf-8-sig", errors="replace")


def _meta_guid(p: Path) -> str:
    try:
        with open(str(p) + ".meta", encoding="utf-8", errors="replace") as fh:
            m = _GUID_RE.search(fh.read(400))
        return m.group(1) if m else ""
    except OSError:
        return ""


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


class DataStore:
    def __init__(self, repo: str | Path, history: str | Path, unity=None):
        self.repo = Path(repo)
        self.assets = self.repo / "Assets"
        self.res = self.assets / "Resources"
        self.history = Path(history)
        self.unity = unity                  # callable(list of "Assets/..." paths) -> message, or None
        self._schema = None
        self._schema_sig = None
        self._files: dict[str, tuple] = {}   # rel -> (mtime, size, info)
        self._sprites = None

    # ---- scripts ------------------------------------------------------------------------------------------------
    def schema(self) -> CS.Schema:
        """The scripts' schema, re-read when a script changed (checked at most every few seconds)."""
        if self._schema is not None and time.time() - getattr(self, "_schema_checked", 0) < 5:
            return self._schema
        files = [f for d in ("Scripts", "DivinitySyndrome") for f in (self.assets / d).rglob("*.cs")]
        sig = (len(files), max((f.stat().st_mtime for f in files), default=0))
        if self._schema is None or sig != self._schema_sig:
            self._schema, self._schema_sig = CS.load(self.repo), sig
            self._script_names = None
        self._schema_checked = time.time()
        return self._schema

    def script_names(self) -> dict[str, str]:
        """Script guid -> full class name, for every ScriptableObject type."""
        sch = self.schema()
        if getattr(self, "_script_names", None) is None:
            out = {}
            for full in sch.so_types():
                td = sch.src.types[full]
                f = self.repo / td.file
                for cand in (f.with_name(td.name + ".cs"), f):          # Unity needs the file named after the class
                    g = _meta_guid(cand)
                    if g:
                        out[g] = full
                        break
            self._script_names = out
        return self._script_names

    # ---- assets -------------------------------------------------------------------------------------------------
    def scan(self) -> dict[str, dict]:
        """rel path -> {type, guid, name, id, folder}, for every data asset under Resources."""
        names = self.script_names()
        seen = set()
        for f in self.res.rglob("*.asset"):
            rel = f.relative_to(self.repo).as_posix()
            if f.relative_to(self.res).parts[0] in SKIP_FOLDERS:
                continue
            seen.add(rel)
            st = f.stat()
            old = self._files.get(rel)
            if old and old[0] == st.st_mtime and old[1] == st.st_size:
                continue
            text = _read(f)
            m = _SCRIPT_RE.search(text)
            full = names.get(m.group(1)) if m else None
            info = None
            if full:
                short = full.split(".")[-1]
                ti = TYPE_INFO.get(short, {})
                vals = _quick(text)
                name_f = ti.get("name") or next((k for k in NAME_FIELDS if k in vals), None)
                info = {"type": full, "guid": _meta_guid(f), "file": f.stem,
                        "name": (vals.get(name_f) or "").strip() if name_f else "",
                        "id": vals.get(ti["id"], "").strip() if ti.get("id") else "",
                        "folder": f.parent.relative_to(self.res).as_posix()}
            self._files[rel] = (st.st_mtime, st.st_size, info)
        for rel in list(self._files):
            if rel not in seen:
                del self._files[rel]
        return {rel: v[2] for rel, v in self._files.items() if v[2]}

    def catalog(self, extra: dict | None = None) -> dict:
        """Everything the data tabs need up front: types, forms, assets, picker lists (extra: more picker lists,
        such as Yarn nodes and map locations from the project index)."""
        sch = self.schema()
        items = self.scan()
        by_type = collections.defaultdict(list)
        for rel, info in items.items():
            by_type[info["type"]].append(rel)
        types = []
        short = {f.split(".")[-1]: f for f in by_type}
        for tab, label, cls in TABS:
            full = short.get(cls) or next((f for f in sch.so_types() if f.split(".")[-1] == cls), None)
            if full:
                types.append(self._type_entry(full, tab, label, by_type.get(full, [])))
        listed = {t["type"] for t in types}
        for full in sorted(by_type, key=lambda f: f.split(".")[-1]):
            if full not in listed:
                types.append(self._type_entry(full, "more", None, by_type[full]))
        for t in types:
            sch.describe(t["type"])
            t["defaults"] = self.defaults(t["type"])
        assets = {info["guid"]: {"path": rel, "type": info["type"], "name": info["name"] or info["file"],
                                 "file": info["file"], "id": info["id"]}
                  for rel, info in items.items() if info["guid"]}
        classes = dict(sch.classes)
        refs = {}
        for full in list(classes):
            refs[full] = self.ref_type(full)
        defaults = {full: self.defaults(full) for full in classes}
        pickers = self.pickers(items)
        pickers.update(extra or {})
        bases = {full: sch.bases(full) for full in {a["type"] for a in assets.values()}}
        return {"types": types, "classes": classes, "enums": sch.enums, "assets": assets, "defaults": defaults,
                "refTypes": refs, "bases": bases, "pickers": pickers, "objects": self.objects()}

    def ref_type(self, full: str) -> dict:
        """How a [SerializeReference] entry names this class: {class, ns, asm} (nested classes as Outer/Inner)."""
        td = self.schema().src.types[full]
        cls = full[len(td.ns) + 1:] if td.ns and full.startswith(td.ns + ".") else full
        return {"class": cls.replace(".", "/"), "ns": td.ns, "asm": self._assembly(td.file)}

    def _assembly(self, rel: str) -> str:
        if not hasattr(self, "_asmdefs"):
            self._asmdefs = {}
            for f in self.assets.rglob("*.asmdef"):
                m = re.search(r'"name"\s*:\s*"([^"]+)"', _read(f))
                if m:
                    self._asmdefs[f.parent.relative_to(self.repo).as_posix()] = m.group(1)
        d = Path(rel).parent
        while d.as_posix() not in ("", "."):
            if d.as_posix() in self._asmdefs:
                return self._asmdefs[d.as_posix()]
            d = d.parent
        return "Assembly-CSharp"

    def _type_entry(self, full: str, tab: str, label: str | None, rels: list[str]) -> dict:
        short = full.split(".")[-1]
        ti = TYPE_INFO.get(short, {})
        folders = collections.Counter(str(Path(r).parent.relative_to("Assets/Resources").as_posix()) for r in rels)
        return {"type": full, "tab": tab, "label": label or ti.get("label") or CS._words(short),
                "single": ti.get("label", CS._words(short)), "count": len(rels), "nameField": ti.get("name"),
                "idField": ti.get("id"), "idPrefix": ti.get("prefix"),
                "folders": [f for f, _ in folders.most_common()]}

    def read(self, rel: str) -> dict:
        f = self._path(rel)
        text = _read(f)
        doc = UD.load(text)
        info = self.scan().get(self._rel(f)) or {}
        return {"path": self._rel(f), "guid": _meta_guid(f), "type": info.get("type", ""), "values": doc.values(),
                "hash": _hash(text)}

    def save(self, rel: str, values: dict, base_hash: str | None = None) -> dict:
        f = self._path(rel)
        text = _read(f)
        if base_hash and _hash(text) != base_hash:
            raise DataError(f"{f.name} changed since you opened it (saved in Unity?). Reload it; your edits are "
                            "still in the form, so copy what you need first.")
        if not isinstance(values, dict):
            raise DataError("nothing to save")
        doc = UD.load(text)
        old = doc.values()
        if values.get("m_Name", old.get("m_Name")) != old.get("m_Name"):
            raise DataError("the file name (m_Name) can't be changed here: rename the asset in Unity")
        self._check(values, old)
        info = self.scan().get(self._rel(f)) or {}
        if info.get("type"):
            values = self.order(values, info["type"], list(old))
        new, changed = doc.update(values)
        if not changed:
            return {"path": self._rel(f), "changed": [], "hash": _hash(text)}
        UD.load(new)                                      # what was written must read back
        backup = self._backup(f)
        raw = new.encode("utf-8")
        f.write_bytes(("﻿".encode() if False else b"") + raw)
        out = {"path": self._rel(f), "changed": changed, "hash": _hash(new), "backup": backup}
        out["unity"] = self._tell_unity([self._rel(f)])
        return out

    def create(self, type_full: str, name: str, folder: str = "", copy_from: str = "") -> dict:
        """A new asset Assets/Resources/<folder>/<name>.asset: blank (the script's defaults) or a copy of another."""
        sch = self.schema()
        if type_full not in sch.src.types:
            raise DataError(f"no data type {type_full}")
        name = (name or "").strip()
        if not name or re.search(r'[\\/:*?"<>|]', name) or name.startswith("."):
            raise DataError("give it a file name (letters, digits, spaces, - and _; no / \\ : * ? \" < > |)")
        folder = (folder or "").strip().strip("/").replace("\\", "/")
        if ".." in folder.split("/") or (folder and folder.split("/")[0] in SKIP_FOLDERS):
            raise DataError(f"not a data folder: {folder}")
        items = self.scan()
        if not folder:
            fs = [i["folder"].split("/") for i in items.values() if i["type"] == type_full]
            common = []
            for parts in zip(*fs) if fs else []:
                if len(set(parts)) != 1:
                    break
                common.append(parts[0])
            folder = "/".join(common) or (fs[0][0] if fs else type_full.split(".")[-1])
        dest = self.res / folder / f"{name}.asset"
        if dest.exists() or any(Path(r).name.lower() == dest.name.lower() and Path(r).parent == Path(self._rel(dest)).parent
                                for r in items):
            raise DataError(f"{self._rel(dest)} already exists")
        siblings = [r for r, i in items.items() if i["type"] == type_full]
        template = self._path(copy_from) if copy_from else (self.repo / siblings[0] if siblings else None)
        newline = "\r\n"
        if template is not None and b"\r\n" not in template.read_bytes():
            newline = "\n"
        short = type_full.split(".")[-1]
        ti = TYPE_INFO.get(short, {})
        if copy_from:
            doc = UD.load(_read(template))
            values = doc.values()
            _fresh_ids(values)
        else:
            head = UD.load(_read(template)).values() if template is not None else {}
            values = {k: head.get(k, v) for k, v in _HEADER.items()}
            values["m_Script"] = head.get("m_Script") or {"fileID": 11500000, "guid": self._script_guid(type_full),
                                                         "type": 3}
            values["m_EditorClassIdentifier"] = head.get("m_EditorClassIdentifier", "")
            values.update(self.defaults(type_full))
            cls = sch.classes.get(type_full) or sch.describe(type_full)
            if any(_has_reference(fd["type"]) for fd in cls["fields"]):
                values["references"] = {"version": 2, "RefIds": []}
        values["m_Name"] = name
        if ti.get("name") and ti["name"] in values:
            values[ti["name"]] = name
        if ti.get("id") and ti.get("prefix") and ti["id"] in values:
            used = [i["id"] for i in items.values() if i["type"] == type_full]
            values[ti["id"]] = _first_free(ti["prefix"], used)
        elif ti.get("id") and ti["id"] in values and copy_from:
            values[ti["id"]] = ""
        body = UD._render_map_body(values, 2, None)
        text = newline.join(["%YAML 1.1", "%TAG !u! tag:unity3d.com,2011:", "--- !u!114 &11400000", "MonoBehaviour:"]
                            + body) + newline
        UD.load(text)
        dest.parent.mkdir(parents=True, exist_ok=True)
        created = []
        if not Path(str(dest.parent) + ".meta").exists() and dest.parent != self.res:
            Path(str(dest.parent) + ".meta").write_bytes(newline.join(
                ["fileFormatVersion: 2", f"guid: {uuid.uuid4().hex}", "folderAsset: yes", "DefaultImporter:",
                 "  externalObjects: {}", "  userData: ", "  assetBundleName: ", "  assetBundleVariant: "]).encode() +
                newline.encode())
            created.append(self._rel(dest.parent) + ".meta")
        dest.write_bytes(text.encode("utf-8"))
        Path(str(dest) + ".meta").write_bytes(newline.join(
            ["fileFormatVersion: 2", f"guid: {uuid.uuid4().hex}", "NativeFormatImporter:", "  externalObjects: {}",
             "  mainObjectFileID: 11400000", "  userData: ", "  assetBundleName: ", "  assetBundleVariant: "]).encode()
            + newline.encode())
        created += [self._rel(dest), self._rel(dest) + ".meta"]
        return {"path": self._rel(dest), "created": created, "unity": self._tell_unity([self._rel(dest)])}

    def defaults(self, full: str, seen=None) -> dict:
        """A class's fields with their initial values (initializer, else Unity's default)."""
        sch = self.schema()
        seen = (seen or set()) | {full}
        cls = sch.classes.get(full) or sch.describe(full)
        out = {}
        for fd in cls["fields"]:
            v = self._default(fd["type"], fd.get("init", ""), seen, sch.src.types.get(full))
            if v is not None:
                out[fd["name"]] = v
        return out

    def _default(self, t: dict, init: str, seen: set, ctx):
        k = t["kind"]
        init = (init or "").strip()
        if k == "list":
            m = re.match(r"^new\s*(?:\w+(?:<.*>)?)?\s*(?:\[\s*\])?\s*\{(.*)\}$", init, re.S)
            if m and m.group(1).strip() and t["of"]["kind"] in ("int", "float", "string", "enum"):
                return [self._default(t["of"], x, seen, ctx) for x in CS._split_top(m.group(1))]
            return []
        if k in ("int", "float"):
            n = CS._num(init, ctx, self.schema().src) if init else None
            return n if n is not None else 0
        if k == "bool":
            return 1 if init == "true" else 0
        if k == "string":
            return CS._string_value(init) if init.startswith(('"', "@\"", "$\"")) else ""
        if k == "enum":
            en = self.schema().enums.get(t["enum"]) or {}
            vals = {n: v for n, v, _ in en.get("values", [])}
            if init:
                total, ok = 0, False
                for part in re.split(r"\s*\|\s*", init):
                    name = part.split(".")[-1].strip()
                    if name in vals:
                        total |= vals[name]
                        ok = True
                if ok:
                    return total
                n = CS._eval_int(init, vals)
                if n is not None:
                    return n
            return 0
        if k in ("asset", "object"):
            return {"fileID": 0}
        if k == "vector":
            zero = {key: 0 for key in t["keys"]}
            m = re.match(r"^(?:new\s+)?\w+\s*\((.*)\)$", init)
            if m:
                parts = CS._split_top(m.group(1))
                for key, p in zip(t["keys"], parts):
                    n = CS._num(p, ctx, self.schema().src)
                    zero[key] = n if n is not None else 0
            named = {"up": (0, 1), "down": (0, -1), "left": (-1, 0), "right": (1, 0), "one": (1, 1, 1, 1),
                     "white": (1, 1, 1, 1), "black": (0, 0, 0, 1), "clear": (0, 0, 0, 0), "red": (1, 0, 0, 1)}
            m = re.match(r"^\w+\.(\w+)$", init)
            if m and m.group(1) in named:
                for key, n in zip(t["keys"], named[m.group(1)]):
                    zero[key] = n
            return zero
        if k == "class":
            if t["type"] in seen:
                return None
            return self.defaults(t["type"], seen)
        if k == "reference":
            return {"rid": -2}
        return None

    def order(self, values: dict, full: str, old_keys: list | None = None) -> dict:
        """values with keys in the order Unity writes them: the file's own order, and fields the file doesn't have yet
        right after the script field before them (Unity adds them on its next save). Nested classes and
        [SerializeReference] data likewise."""
        sch = self.schema()
        cls = sch.classes.get(full) or sch.describe(full)
        if not cls:
            return values
        fields = {fd["name"]: fd for fd in cls["fields"]}
        names = [fd["name"] for fd in cls["fields"]]
        keys = [k for k in (old_keys or []) if k in values]
        for k in values:
            if k in keys:
                continue
            if k in fields:
                i = names.index(k)
                at = None
                for prev in reversed(names[:i]):
                    if prev in keys:
                        at = keys.index(prev) + 1
                        break
                if at is None:
                    later = [keys.index(n) for n in names[i + 1:] if n in keys]
                    head = [j for j, x in enumerate(keys) if x.startswith("m_")]
                    at = min(later) if later else (max(head) + 1 if head else len(keys))
                if at == len(keys) and "references" in keys:
                    at = keys.index("references")
                keys.insert(at, k)
            else:
                keys.insert(keys.index("references") if "references" in keys else len(keys), k)
        out = {}
        for k in keys:
            v = values[k]
            fd = fields.get(k)
            if fd is not None:
                v = self._order_value(v, fd["type"])
            elif k == "references" and isinstance(v, dict):
                v = dict(v)
                v["RefIds"] = [self._order_ref(r) for r in v.get("RefIds") or []]
            out[k] = v
        return out

    def _order_value(self, v, t: dict):
        if t["kind"] == "class" and isinstance(v, dict):
            return self.order(v, t["type"], list(v))
        if t["kind"] == "list" and isinstance(v, list):
            return [self._order_value(x, t["of"]) for x in v]
        return v

    def _order_ref(self, r):
        if not isinstance(r, dict) or not isinstance(r.get("data"), dict) or not isinstance(r.get("type"), dict):
            return r
        want = (r["type"].get("ns") or "", (r["type"].get("class") or "").replace("/", "."))
        full = ".".join(x for x in want if x)
        if full in self.schema().src.types:
            r = dict(r)
            r["data"] = self.order(r["data"], full, list(r["data"]))
        return r

    def _script_guid(self, full: str) -> str:
        for g, f in self.script_names().items():
            if f == full:
                return g
        raise DataError(f"no script file for {full}")

    def _check(self, values: dict, old: dict) -> None:
        for k in ("m_Script", "m_EditorClassIdentifier"):
            if k in old and values.get(k) != old[k]:
                raise DataError(f"{k} can't be changed")

    def _backup(self, f: Path) -> str:
        rel = f.relative_to(self.repo)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        dest = self.history / "project" / rel.parent / f"{f.stem}.{stamp}{f.suffix}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, dest)
        return dest.relative_to(self.history.parent).as_posix() if self.history.parent in dest.parents else str(dest)

    def _tell_unity(self, rels: list[str]) -> str:
        if self.unity is None:
            return ""
        try:
            return self.unity(rels) or ""
        except Exception as e:  # noqa: BLE001
            return f"(couldn't reach Unity: {e})"

    def _path(self, rel: str) -> Path:
        rel = (rel or "").replace("\\", "/").lstrip("/")
        f = (self.repo / rel).resolve()
        if self.res.resolve() not in f.parents or f.suffix != ".asset":
            raise DataError(f"not a data asset: {rel}")
        if not f.exists():
            raise FileNotFoundError(rel)
        return f

    def _rel(self, f: Path) -> str:
        return Path(f).resolve().relative_to(self.repo.resolve()).as_posix()

    # ---- pickers ------------------------------------------------------------------------------------------------
    def pickers(self, items: dict) -> dict:
        out: dict[str, list] = {"characterId": [], "noteId": [], "battleScenario": [], "progressKey": []}
        for rel, i in sorted(items.items(), key=lambda kv: (kv[1]["name"] or kv[1]["file"]).lower()):
            short = i["type"].split(".")[-1]
            if short == "CharacterScriptable":
                out["characterId"].append([i["id"] or i["file"], i["name"] or i["file"]])
            elif short == "NoteDefinition" and i["id"]:
                out["noteId"].append([i["id"], i["name"] or i["file"]])
            elif short == "BattleScenarioDefinition" and i["id"]:
                out["battleScenario"].append([i["id"], i["name"] or i["file"]])
            elif short == "ProgressionRegistry":
                vals = UD.load(_read(self.repo / rel)).values()
                for key in vals.get("keys") or []:
                    if isinstance(key, dict) and key.get("id"):
                        out["progressKey"].append([key["id"], f"{key.get('category', '')}: {key.get('description', '')}"
                                                   .strip(": ")[:120]])
        out["progressKey"].sort(key=lambda x: x[0].lower())
        build = set()
        bs = self.repo / "ProjectSettings" / "EditorBuildSettings.asset"
        if bs.exists():
            build = {Path(m).stem for m in re.findall(r"^\s*path: (.+\.unity)\s*$", _read(bs), re.M)}
        out["scene"] = sorted(([f.stem, "" if f.stem in build else "not in Build Settings (can't load)"]
                               for f in (self.assets / "Scenes").rglob("*.unity")), key=lambda x: (x[1], x[0].lower()))
        music = []
        for f in self.assets.rglob("*"):
            if f.suffix.lower() not in OBJECT_EXTS["audio"] or any(p in ("Plugins", "Modern UI Pack") for p in f.parts):
                continue
            parts = f.relative_to(self.assets).parts
            if "Resources" not in parts:
                continue
            value = "/".join(parts[parts.index("Resources") + 1:])
            value = value[: -len(f.suffix)]
            music.append([value, value.rsplit("/", 1)[0] if "/" in value else ""])
        out["music"] = sorted(music, key=lambda x: (not x[0].lower().startswith("sound/music"), x[0].lower()))
        return out

    def objects(self) -> dict:
        """Prefabs, audio, animators... by kind: [[guid, name, path]]."""
        out = collections.defaultdict(list)
        ext_kind = {e: k for k, es in OBJECT_EXTS.items() for e in es}
        for f in self.assets.rglob("*"):
            kind = ext_kind.get(f.suffix.lower()) if f.suffix else None
            if not kind or any(p in ("Plugins", "Modern UI Pack", "TextMesh Pro", "External") for p in f.parts):
                continue
            g = _meta_guid(f)
            if g:
                out[kind].append([g, f.stem, f.relative_to(self.assets).as_posix()])
        for v in out.values():
            v.sort(key=lambda x: x[2].lower())
        return dict(out)

    def prefab_ref(self, guid: str, type_name: str = "GameObject", depth: int = 0) -> int:
        """The fileID a field of this type stores for a prefab: its root GameObject, root Transform, or the component
        of that class on the root. A prefab variant's root comes from its source prefab: Unity names it
        (instance id XOR source id), kept to 63 bits."""
        f = next((self.assets / rel for g, _n, rel in self.objects().get("prefab", []) if g == guid), None)
        if f is None or depth > 8:
            raise DataError("no prefab with that guid")
        docs = {}
        for m in re.finditer(r"^--- !u!(\d+) &(-?\d+)([^\n]*)\n(.*?)(?=^--- |\Z)", _read(f).replace("\r\n", "\n"),
                             re.M | re.S):
            if "stripped" not in m.group(3):
                docs[int(m.group(2))] = (int(m.group(1)), m.group(4))
        root_tr = next((fid for fid, (cls, body) in docs.items() if cls in (4, 224) and
                        re.search(r"^  m_Father: \{fileID: 0\}", body, re.M)), None)
        if root_tr is None:
            inst = next(((fid, body) for fid, (cls, body) in docs.items() if cls == 1001 and
                         re.search(r"^    m_TransformParent: \{fileID: 0\}", body, re.M)), None)
            src = re.search(r"^  m_SourcePrefab: \{fileID: \d+, guid: (\w+)", inst[1], re.M) if inst else None
            if not src:
                raise DataError(f"{f.name} has no root object")
            return (inst[0] ^ self.prefab_ref(src.group(1), type_name, depth + 1)) & 0x7FFFFFFFFFFFFFFF
        go = int(re.search(r"^  m_GameObject: \{fileID: (-?\d+)\}", docs[root_tr][1], re.M).group(1))
        if type_name == "GameObject":
            return go
        if type_name in ("Transform", "RectTransform"):
            return root_tr
        names = {v.split(".")[-1]: g for g, v in self.script_names_all().items()}
        want = names.get(type_name)
        for fid, (cls, body) in docs.items():
            if cls == 114 and re.search(rf"^  m_GameObject: {{fileID: {go}}}", body, re.M) and \
                    (want is None or f"guid: {want}," in body):
                return fid
        raise DataError(f"{f.name} has no {type_name} on its root object")

    def script_names_all(self) -> dict[str, str]:
        """Script guid -> class name, for every class (components too)."""
        if getattr(self, "_all_scripts", None) is None:
            sch = self.schema()
            out = {}
            for full, td in sch.src.types.items():
                if td.kind != "class" or td.outer:
                    continue
                g = _meta_guid((self.repo / td.file).with_name(td.name + ".cs"))
                if g:
                    out[g] = full
            self._all_scripts = out
        return self._all_scripts

    def sprites(self) -> dict:
        """Single sprites and the sprites of small sheets: {"items": [[guid, fileID, name, path, rect|None]], ...}."""
        if self._sprites is None:
            items, sheets = [], {}
            for f in sorted(self.assets.rglob("*")):
                if f.suffix.lower() not in IMAGE_EXTS or any(p in ("Plugins", "Modern UI Pack", "TextMesh Pro", "External")
                                                            for p in f.parts):
                    continue
                meta = Path(str(f) + ".meta")
                try:
                    t = _read(meta)
                except OSError:
                    continue
                g = _GUID_RE.search(t)
                mode = re.search(r"^  spriteMode: (\d+)", t, re.M)          # (CRLF: no $ in these patterns)
                if not g or not mode:
                    continue
                rel = f.relative_to(self.assets).as_posix()
                if mode.group(1) == "1":
                    items.append([g.group(1), 21300000, f.stem, rel, None])
                elif mode.group(1) == "2":
                    subs = _sheet(t)
                    size = _png_size(f)
                    sheets[g.group(1)] = (rel, subs, size)
                    if len(subs) <= SMALL_SHEET:
                        for name, fid, rect in subs:
                            items.append([g.group(1), fid, name, rel, rect + size if size else rect])
            self._sprites = {"items": items, "sheets": sheets}
        big = [[g, rel, len(subs), size] for g, (rel, subs, size) in self._sprites["sheets"].items() if len(subs) > SMALL_SHEET]
        return {"items": self._sprites["items"], "sheets": sorted(big, key=lambda x: x[1].lower())}

    def sheet(self, guid: str) -> dict:
        """All sprites of one sprite sheet (the big ones aren't in sprites()): [[fileID, name, rect]]."""
        self.sprites()
        if guid not in self._sprites["sheets"]:
            raise DataError("no sprite sheet with that guid")
        rel, subs, size = self._sprites["sheets"][guid]
        return {"guid": guid, "path": rel, "size": size, "sprites": [[fid, name, rect] for name, fid, rect in subs]}

    def sprite(self, guid: str, file_id) -> dict | None:
        """One sprite, wherever it is (also big sheets)."""
        self.sprites()
        fid = int(file_id)
        if guid in self._sprites["sheets"]:
            rel, subs, size = self._sprites["sheets"][guid]
            for name, f, rect in subs:
                if f == fid:
                    return {"guid": guid, "fileID": fid, "name": name, "path": rel, "rect": rect + size if size else rect}
            return None
        for g, f, name, rel, rect in self._sprites["items"]:
            if g == guid:
                return {"guid": g, "fileID": f, "name": name, "path": rel, "rect": rect}
        return None

    def picture_file(self, guid: str) -> Path | None:
        self.sprites()
        for g, _f, _n, rel, _r in self._sprites["items"]:
            if g == guid:
                return self.assets / rel
        if guid in self._sprites["sheets"]:
            return self.assets / self._sprites["sheets"][guid][0]
        return None


_HEADER = {"m_ObjectHideFlags": 0, "m_CorrespondingSourceObject": {"fileID": 0}, "m_PrefabInstance": {"fileID": 0},
           "m_PrefabAsset": {"fileID": 0}, "m_GameObject": {"fileID": 0}, "m_Enabled": 1, "m_EditorHideFlags": 0,
           "m_Script": None, "m_Name": "", "m_EditorClassIdentifier": ""}


def _quick(text: str) -> dict:
    """Top-level 'key: value' strings of an asset, without reading it fully (names and IDs for the lists)."""
    out = {}
    for m in re.finditer(r"^  (\w+): (.*)$", text, re.M):
        v = m.group(2).strip()
        if v.startswith("'") and v.endswith("'"):
            v = v[1:-1].replace("''", "'")
        elif v.startswith('"') and v.endswith('"'):
            v = UD._double(v)
        out.setdefault(m.group(1), v)
    return out


def _sheet(meta: str) -> list:
    """[(name, internalID, [x, y, w, h])] of a sprite sheet's .meta."""
    out = []
    meta = meta.replace("\r\n", "\n")
    i = meta.find("  spriteSheet:")
    if i < 0:
        return out
    block = meta[i:]
    for m in re.finditer(r"^    - serializedVersion: \d+\n      name: (.*)\n      rect:\n        serializedVersion: \d+\n"
                         r"        x: ([-\d.]+)\n        y: ([-\d.]+)\n        width: ([-\d.]+)\n        height: ([-\d.]+)\n"
                         r"(?:.*\n)*?      internalID: (-?\d+)", block, re.M):
        out.append((m.group(1).strip(), int(m.group(6)), [float(m.group(k)) for k in (2, 3, 4, 5)]))
    return out


def _png_size(f: Path) -> list | None:
    """[width, height] of a PNG (from its header), else None."""
    try:
        with open(f, "rb") as fh:
            head = fh.read(24)
    except OSError:
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
        return [int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")]
    return None


def _first_free(prefix: str, used: list[str]) -> str:
    taken = set()
    for i in used:
        if i and i.lower().startswith(prefix.lower()) and len(i) == len(prefix) + 3 and i[len(prefix):].isdigit():
            taken.add(int(i[len(prefix):]))
    n = next((k for k in range(1, 1000) if k not in taken), None)
    if n is None:
        raise DataError(f"no free {prefix} ID left (all 999 are used)")
    return f"{prefix}{n:03d}"


def _fresh_ids(v) -> None:
    """A copy's battle-dialogue / chatter persistentIds must differ from the original's (Play Once keys on them)."""
    if isinstance(v, dict):
        for k in list(v):
            if k == "persistentId" and isinstance(v[k], str) and v[k]:
                v[k] = uuid.uuid4().hex
            else:
                _fresh_ids(v[k])
    elif isinstance(v, list):
        for x in v:
            _fresh_ids(x)


def _has_reference(t: dict) -> bool:
    return t["kind"] == "reference" or (t["kind"] == "list" and t["of"]["kind"] == "reference")
