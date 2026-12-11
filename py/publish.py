"""Publish to Unity: writes a draft into the project's Yarn Scenes folder.

The draft is checked first (errors stop it unless forced; a node title already used by another scene file always stops
it, because Yarn Spinner would then fail to compile every scene). The project's file is backed up to
YarnDrafts/.history/published/ first, and the new text gets Yarn Spinner's #line tags like the other written scenes
(lines unchanged since the last publish keep their tag). If Unity has the project open and its WriterBridge is running,
Unity imports the file at once and reports Yarn Spinner's compile errors.
"""
from __future__ import annotations

import datetime as _dt
import random
import re
from pathlib import Path

import unity_bridge as UB

BRIDGE_REL = "Assets/DivinitySyndrome/Editor/WriterBridge.cs"   # Assets/Editor is in an asmdef; this folder isn't
LINE_TAG = re.compile(r"(?<!\\)#line:(\w+)")
_HASHTAG = re.compile(r"\s*(?<!\\)#[^\s#]+")


def _key(line: str) -> str:
    """A line's text without its hashtags and indentation (to recognise unchanged lines)."""
    return _HASHTAG.sub("", line).strip()


def _new_tag(used: set[str]) -> str:
    # Same shape as Yarn Spinner's own tags in this project: 7 hex digits, e.g. 0e56cba.
    while True:
        tag = format(random.randrange(0x1000000), "07x")
        if tag not in used:
            used.add(tag)
            return tag


def _with_tag(line: str, tag: str) -> str:
    body, comment = line.rstrip(), ""
    m = re.search(r"\s//(?![^\"]*\"[^\"]*$)", body)      # a trailing // comment (not inside quotes)
    if m and not body.lstrip().startswith("//"):
        body, comment = body[:m.start()].rstrip(), " " + body[m.start():].strip()
    return f"{body} #line:{tag}{comment}"


def add_line_tags(text: str, taken: set[str], previous: str = "") -> tuple[str, int]:
    """Adds a #line tag to every dialogue line and option that has none, as Yarn Spinner's "Add Line Tags to
    Scripts" does. taken = tags used by other files. Lines whose text matches a line of `previous` (the version being
    replaced) get that line's old tag back. A tag that is duplicated or used elsewhere is replaced.
    Returns (text, number of new tags)."""
    reuse: dict[str, str] = {}
    for l in previous.split("\n"):
        m = LINE_TAG.search(l)
        if m:
            reuse.setdefault(_key(l), m.group(1))
    used = set(taken) | set(LINE_TAG.findall(text))
    seen: set[str] = set()
    out, added, in_body = [], 0, False
    for line in text.split("\n"):
        s = line.strip()
        if not in_body:
            in_body = s == "---"
            out.append(line)
            continue
        if s == "===":
            in_body = False
            out.append(line)
            continue
        if not s or s.startswith(("<<", "//", "#")):
            out.append(line)
            continue
        m = LINE_TAG.search(line)
        if m:
            if m.group(1) not in seen and m.group(1) not in taken:
                seen.add(m.group(1))
                out.append(line)
                continue
            line = line[:m.start()].rstrip() + line[m.end():]          # a copied tag: give it a new one
        tag = reuse.get(_key(line))
        if not tag or tag in seen or tag in taken:
            tag = _new_tag(used)
            added += 1
        seen.add(tag)
        used.add(tag)
        out.append(_with_tag(line, tag))
    return "\n".join(out), added


def publish(ws, rel: str, text: str, *, force: bool = False, tags: bool = True, wait_unity: bool = True,
            log=None) -> dict:
    """ws: yarn_writer.Workspace. Returns {"published": bool, ...}."""
    rel = ws.clean_rel(rel)
    text = text.lstrip("﻿").replace("\r\n", "\n")
    if not text.strip():
        raise ValueError("nothing to publish: the draft is empty")
    ws.reload()
    scenes = ws.index.scenes_dir.resolve()
    target = (scenes / (rel + ".yarn")).resolve()
    if scenes not in target.parents:
        raise ValueError(f"{rel} is outside the Yarn Scenes folder")
    probs = ws.lint(text, ws.draft_path(rel), draft=True, rel=rel)
    problems = [p.to_dict() for p in probs]

    titles = re.findall(r"^title:\s*(\S+)", text, re.M)
    if not titles:
        return {"published": False, "blocked": True, "problems": problems,
                "message": "the draft has no node (no 'title:' line)"}
    clashes = []
    for t in titles:
        owner = ws.index.node_titles.get(t)
        if owner and (ws.repo / owner).resolve() != target:
            clashes.append(f"'{t}' is already a node in {owner}")
    if clashes:
        return {"published": False, "blocked": True, "problems": problems,
                "message": "Can't publish: " + "; ".join(clashes) + ". Node titles must be unique in the Yarn project "
                           "(Yarn Spinner would stop compiling every scene). Rename the node, or publish the draft "
                           "under that scene."}
    errors = [p for p in probs if p.severity == "error" and p.code != "line-tag"]
    if errors and not force:
        return {"published": False, "problems": problems,
                "message": f"{len(errors)} error(s) in the draft: fix them first (or publish anyway)"}

    draft_path, draft_backup = ws.save_draft(rel, text)
    previous = target.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n") if target.exists() else ""
    out, added = text, 0
    if tags:
        taken = set()
        for f in ws.index.yarn_files:
            if f.resolve() != target:
                taken |= set(LINE_TAG.findall(f.read_text(encoding="utf-8-sig", errors="replace")))
        out, added = add_line_tags(text, taken, previous)
    data = ws._encode(out)                       # UTF-8 with BOM, CRLF, like the project's scenes
    backup = None
    unchanged = target.exists() and target.read_bytes() == data
    if not unchanged:
        if target.exists():
            stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = ws.drafts_dir / ".history" / "published" / (rel + f".{stamp}.yarn")
            backup.parent.mkdir(parents=True, exist_ok=True)
            backup.write_bytes(target.read_bytes())
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    ws.reload()

    res = {"published": True, "file": str(target), "rel": rel, "new": not previous and not backup,
           "unchanged": unchanged, "backup": str(backup) if backup else None, "draft": str(draft_path),
           "tags_added": added, "problems": problems, "forced": bool(errors)}
    installed = UB.install(ws.repo, BRIDGE_REL)
    if installed:
        res["bridge"] = installed
    st = UB.state(ws.repo, BRIDGE_REL)
    res["unity_state"] = st
    res["unity"] = None
    if wait_unity and st["bridge"] and not st["playing"]:
        r = UB.request(ws.repo, check_yarn=True, files=[target.relative_to(ws.repo.resolve()).as_posix()],
                       emit=log or (lambda m: None), timeout=90)
        r["errors"] = [l[len("YARN ERROR "):] for l in r.get("log", []) if l.startswith("YARN ERROR ")]
        res["unity"] = r
    return res


def unity_message(res: dict) -> str:
    """One line on what Unity did (or will do) with a published file."""
    u, st = res.get("unity"), res.get("unity_state") or {}
    if u:
        return "Unity: " + u.get("message", "")
    if st.get("playing"):
        return "Unity is in Play mode: it imports the scene when you stop playing."
    if st.get("open"):
        if res.get("bridge") or not st.get("bridge"):
            return ("Unity imports it when you switch to it. (Once Unity has loaded the small WriterBridge editor "
                    "script, publishing also reports Yarn Spinner's compile errors here.)")
        return "Unity imports it when you switch to it."
    return "Unity imports it the next time the project is opened."
