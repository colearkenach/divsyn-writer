"""The DivSyn Writer helper for the hosted page (GitHub Pages, Dec 2026).

The page runs this in the browser (Pyodide), over a copy of the project's text files that it read from GitHub into
memory (/project). It answers the same /api/... requests as the local helper, with the local helper's own code: a
request goes through server.Handler (its routing, its handlers, its errors), only without a socket. Generation,
pictures made with ComfyUI and Unity are not part of the hosted page; the calls that would reach Unity are switched off.

Every file the writer's code writes is recorded (touched()), so the page can commit exactly those to the user's branch.
Some big files (prefabs) are only fetched when something reads them: they are empty here until then, and reading one
stops the request with NeedFiles; the page fetches them and asks again.
"""
from __future__ import annotations

import builtins
import io
import json
import os
import shutil
import sys
import threading
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

PROJECT = "/project"
_ROOT = os.path.abspath(PROJECT)
_TOUCHED: set[str] = set()
LAZY: set[str] = set()          # project files (paths from the root) that are empty here until the page fetches them


class NeedFiles(BaseException):
    """A request read a file the page hasn't fetched yet. (BaseException: the handlers' `except Exception` let it
    through, so the request stops here and the page asks again once it has the files.)"""

    def __init__(self, paths: list[str]):
        super().__init__(", ".join(paths))
        self.paths = paths


# ---- recording writes, and reads of files not fetched yet -------------------------------------
def _rel(p) -> str | None:
    try:
        a = os.path.abspath(os.fspath(p))
    except TypeError:
        return None
    rel = os.path.relpath(a, _ROOT)
    if rel.startswith("..") or os.path.isabs(rel):
        return None
    return rel.replace(os.sep, "/")


def _mark(p) -> None:
    rel = _rel(p)
    if rel:
        _TOUCHED.add(rel)
        LAZY.discard(rel)


def _wrap(owner, name, which):
    """owner.name, recording the paths in its arguments that `which` picks."""
    orig = getattr(owner, name)

    def wrapper(*a, **k):
        for p in which(a, k):
            _mark(p)
        return orig(*a, **k)
    wrapper.__wrapped__ = orig
    setattr(owner, name, wrapper)


def _install_tracking() -> None:
    first = lambda a, k: a[:1]                       # noqa: E731
    first_two = lambda a, k: a[:2]                   # noqa: E731
    _wrap(Path, "write_text", first)
    _wrap(Path, "write_bytes", first)
    _wrap(Path, "unlink", first)
    _wrap(Path, "rename", first_two)
    _wrap(Path, "replace", first_two)
    _wrap(os, "remove", first)
    _wrap(os, "unlink", first)
    _wrap(os, "rename", first_two)
    _wrap(os, "replace", first_two)
    _wrap(shutil, "copyfile", lambda a, k: a[1:2])
    _wrap(shutil, "copy", lambda a, k: a[1:2])
    _wrap(shutil, "copy2", lambda a, k: a[1:2])
    _wrap(shutil, "move", first_two)
    orig_open = io.open

    def tracked_open(file, mode="r", *a, **k):
        if isinstance(mode, str) and any(c in mode for c in "wax+"):
            _mark(file)
        elif LAZY and isinstance(file, (str, os.PathLike)):
            rel = _rel(file)
            if rel in LAZY:
                raise NeedFiles([rel])
        return orig_open(file, mode, *a, **k)
    tracked_open._divsyn_tracked = True
    builtins.open = tracked_open
    io.open = tracked_open                           # Path.open (read_text, read_bytes...) calls io.open


def touched() -> list[str]:
    """The project files written, renamed or removed since the last call (paths from the project root)."""
    out = sorted(_TOUCHED)
    _TOUCHED.clear()
    return out


def loaded(paths: list[str]) -> None:
    """The page has put these files' contents in place."""
    for p in paths:
        LAZY.discard(p)


# ---- the helper, without a socket ---------------------------------------------------------------
APP = None
HOSTED_UNITY = "On your branch: the game gets it once Cole merges your work."


def setup(repo: str = PROJECT, lazy: list[str] | None = None) -> dict:
    """Reads the project (in memory) and makes the helper's App around it. Returns the index's counts."""
    global APP, _ROOT
    _ROOT = os.path.abspath(repo)
    LAZY.clear()
    LAZY.update(lazy or [])
    if not getattr(builtins.open, "_divsyn_tracked", False):
        _install_tracking()
    import data_assets as DA
    import publish as PB
    import server as S
    import unity_bridge as UB
    from yarn_writer import Workspace

    # Nothing reaches Unity from here: the page commits the files instead.
    UB.install = lambda *a, **k: None
    UB.state = lambda *a, **k: {"open": False, "bridge": False, "playing": False, "installed": False, "hosted": True}
    UB.request = lambda *a, **k: {"ok": False, "message": "no Unity here", "log": []}
    PB.unity_message = lambda res: HOSTED_UNITY

    cfg = {"repo": repo, "drafts_dir": "YarnDrafts", "kobold_url": "", "retry_seconds": 0, "lorebook": "/no-lorebook.json",
           "lorebooks": [], "examples": [], "sillytavern": "/no-sillytavern"}
    app = object.__new__(S.App)
    app.cfg = cfg
    app.ws = Workspace(cfg)
    app.lock = threading.Lock()
    app.cancel = None
    app.job = None
    app.last_job = None
    app.images = None
    app.lock_data = threading.Lock()
    app.data = DA.DataStore(app.ws.repo, app.ws.drafts_dir / ".history", unity=lambda rels: HOSTED_UNITY)
    app._imports, app._import_lock, app._importing = [], threading.Lock(), False
    S.APP = app
    APP = app
    touched()                    # caches are not the project's
    ix = app.ws.index
    return {"scenes": len(ix.scene_files()), "nodes": len(ix.node_titles), "characters": len(ix.characters),
            "assets": len(app.data.scan()), "problems": ix.problems[:20]}


class _Headers(dict):
    def get(self, key, default=None):          # the handler asks for "Content-Length", "Origin", "Host"
        return super().get(key, default)


def handle(method: str, path: str, body: str | None = None) -> str:
    """One request, as the local helper answers it: JSON {"status": code, "body": text}; a picture is
    {"status": 200, "file": its path from the project root}; {"need": [paths]} asks the page for files first."""
    import server as S
    if path.split("?")[0] == "/api/status":
        ix = APP.ws.index
        return json.dumps({"status": 200, "body": json.dumps({
            "version": S.VERSION, "hosted": True, "busy": False, "job": None,
            "kobold": {"up": False, "url": "", "error": "not on the hosted page"},
            "examples_default": [], "written_scenes": [], "index_problems": ix.problems[:20]})})
    raw = (body or "").encode("utf-8")
    h = object.__new__(S.Handler)
    h.path = path
    h.headers = _Headers({"Host": "127.0.0.1", "Content-Length": str(len(raw))})
    h.rfile = io.BytesIO(raw)
    out: dict = {}

    def send(code, data, ctype):
        out["status"] = code
        out["body"] = data.decode("utf-8", errors="replace") if isinstance(data, (bytes, bytearray)) else str(data)

    def file(f):
        out["status"] = 200
        out["file"] = _rel(f)
    h._send = send
    h._file = file
    try:
        if method == "GET":
            h.do_GET()
        else:
            h.do_POST()
    except NeedFiles as e:
        return json.dumps({"need": e.paths})
    if "status" not in out:
        out = {"status": 500, "body": json.dumps({"error": "no answer"})}
    return json.dumps(out)
