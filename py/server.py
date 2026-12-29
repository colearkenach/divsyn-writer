"""Local helper for the DivSyn Writer (the SillyTavern "Yarn Writer" extension) and its standalone web page.

Listens on 127.0.0.1 only. It reads the Unity project, builds prompts, talks to
KoboldCpp, checks drafts and writes them to <repo>/YarnDrafts. Under Assets it writes
only what you ask it to: a published scene, or a data asset saved or made on a data tab
(the previous file is kept in YarnDrafts/.history/ first).
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from llm_client import Cancelled, KoboldClient, KoboldError  # noqa: E402
from characters import CharacterLibrary  # noqa: E402
from yarn_writer import Workspace, generate, load_config, make_plan  # noqa: E402
import unity_bridge as UB  # noqa: E402
import image_gen as IG  # noqa: E402
import data_assets as DA  # noqa: E402
import scene_kit as SK  # noqa: E402

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "[::1]"}
WEB_FILES = {"index.html": "text/html", "panel.js": "text/javascript", "panel.css": "text/css",
             "data.js": "text/javascript", "yarn_tools.js": "text/javascript"}
VERSION = "2.0.0"
BRIDGE_REL = "Assets/DivinitySyndrome/Editor/WriterBridge.cs"     # as publish.py


class App:
    def __init__(self):
        self.cfg = load_config()
        self.ws = Workspace(self.cfg)
        self.lock = threading.Lock()          # one generation at a time (KoboldCpp runs one anyway)
        self.cancel: threading.Event | None = None
        self.job: dict | None = None
        self.last_job: dict | None = None
        self.images = IG.ImageJobs(self)
        self.lock_data = threading.Lock()     # one data save at a time
        self.data = DA.DataStore(self.ws.repo, self.ws.drafts_dir / ".history", unity=self.unity_import)
        self._imports: list[str] = []
        self._import_lock = threading.Lock()
        self._importing = False

    def unity_import(self, rels: list[str]) -> str:
        """Asks an open Unity to import saved data assets now (in the background), else says when it will."""
        st = UB.state(self.ws.repo, BRIDGE_REL)
        if st["playing"]:
            return "Unity is in Play mode: it loads the change when you stop playing."
        if not st["open"]:
            return "Unity loads it the next time the project is opened."
        if not st["bridge"]:
            return "Unity loads it when you switch to it."
        with self._import_lock:
            self._imports.extend(r for r in rels if r not in self._imports)
            if not self._importing:
                self._importing = True
                threading.Thread(target=self._run_imports, daemon=True).start()
        return "Unity is loading it now."

    def _run_imports(self) -> None:
        while True:
            with self._import_lock:
                files, self._imports = self._imports, []
                if not files:
                    self._importing = False
                    return
            try:
                UB.request(self.ws.repo, files=files, import_only=True, emit=lambda m: None, timeout=60)
            except Exception:  # noqa: BLE001 (Unity reloads it on focus anyway)
                traceback.print_exc()

    def kobold(self) -> KoboldClient:
        return KoboldClient(self.cfg["kobold_url"], self.cfg.get("retry_seconds", 180))


APP: App | None = None


class Handler(BaseHTTPRequestHandler):
    server_version = f"DivSynWriter/{VERSION}"
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):  # keep the console quiet; errors are printed separately
        pass

    # ---- security / CORS ---------------------------------------------------
    def _origin(self) -> str | None:
        return self.headers.get("Origin")

    def _origin_ok(self) -> bool:
        origin = self._origin()
        if not origin or origin == "null":
            return origin is None
        host = urllib.parse.urlparse(origin).hostname or ""
        return host in LOCAL_HOSTS

    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return host in LOCAL_HOSTS

    def _cors_headers(self) -> None:
        origin = self._origin()
        if origin and self._origin_ok():
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors_headers()
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, code: int, msg: str) -> None:
        self._json({"error": msg}, code)

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 5_000_000:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def _guard(self) -> bool:
        if not self._host_ok():
            self._error(403, "bad Host header")
            return False
        if not self._origin_ok():
            self._error(403, f"origin {self._origin()} is not allowed (only pages on this PC)")
            return False
        return True

    # ---- routing -------------------------------------------------------------
    def do_OPTIONS(self):
        self.send_response(204 if self._origin_ok() else 403)
        self._cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        if not self._host_ok():
            return self._error(403, "bad Host header")
        url = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()}
        path = url.path
        try:
            if path in ("/", "/index.html"):
                return self._static("index.html")
            if path.startswith("/ui/"):
                return self._static(path[4:])
            if not self._origin_ok():
                return self._error(403, "origin not allowed")
            if path == "/api/status":
                return self._json(self._status())
            if path == "/api/scenes":
                APP.ws.reload()
                return self._json({"scenes": APP.ws.scenes()})
            if path == "/api/draft":
                return self._read_scene(q.get("path", ""), draft=True)
            if path == "/api/scene":
                return self._read_scene(q.get("path", ""), draft=False)
            if path == "/api/characters":
                return self._characters(q.get("text", ""))
            if path == "/api/scene-kit":             # what the editor's autocomplete and Insert button offer
                return self._json(SK.kit(APP.ws))
            if path == "/api/lorebooks":
                return self._json({"lorebooks": APP.ws.lorebook_catalog()})
            if path == "/api/unity":
                import publish as PB
                return self._json(UB.state(APP.ws.repo, PB.BRIDGE_REL))
            if path == "/api/job":
                return self._job(int(q.get("since", "0") or 0))
            if path == "/api/asset":
                return self._image(APP.ws.index.find_sprite(q.get("path", "")), q.get("path", ""))
            if path == "/api/portrait":
                return self._portrait(q.get("name", ""), q.get("emotion", "Normal"), q.get("tag", ""))
            if path.startswith("/api/image/"):
                return self._image_get(path[len("/api/image/"):], q)
            if path.startswith("/api/data/"):
                return self._data_get(path[len("/api/data/"):], q)
            return self._error(404, "not found")
        except FileNotFoundError as e:
            return self._error(404, f"not found: {e}")
        except ValueError as e:
            return self._error(400, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, str(e))

    def do_POST(self):
        if not self._guard():
            return
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self._body()
            if path == "/api/generate":
                return self._generate(body)
            if path == "/api/cancel":
                if APP.cancel:
                    APP.cancel.set()
                    APP.kobold().abort()
                return self._json({"ok": True})
            if path == "/api/lint":
                return self._lint(body)
            if path == "/api/save":
                return self._save(body)
            if path == "/api/publish":
                return self._publish(body)
            if path == "/api/prompt":
                return self._prompt(body)
            if path == "/api/characters/custom":
                CharacterLibrary.save_custom(body.get("characters", []))
                APP.ws.reload()
                return self._characters(body.get("text", ""))
            if path == "/api/open-folder":
                return self._open_folder(body)
            if path.startswith("/api/image/"):
                return self._image_post(path[len("/api/image/"):], body)
            if path == "/api/data/save":
                with APP.lock_data:
                    return self._json(APP.data.save(body.get("path", ""), body.get("values"), body.get("hash")))
            if path == "/api/data/new":
                with APP.lock_data:
                    return self._json(APP.data.create(body.get("type", ""), body.get("name", ""), body.get("folder", ""),
                                                      body.get("copy", "")))
            return self._error(404, "not found")
        except IG.ImageError as e:
            return self._error(502, str(e))
        except (KoboldError, Cancelled) as e:
            return self._error(502, str(e) or "cancelled")
        except FileNotFoundError as e:
            return self._error(404, f"not found: {e}")
        except ValueError as e:
            return self._error(400, str(e))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self._error(500, str(e))

    # ---- handlers ------------------------------------------------------------
    def _data_get(self, what: str, q: dict):
        d = APP.data
        if what == "catalog":
            ix = APP.ws.index
            extra = {"yarnNode": sorted(([t, Path(f).stem] for t, f in ix.node_titles.items()), key=lambda x: x[0].lower()),
                     "worldMap": sorted([n, ""] for n in ix.map_nodes)}
            with APP.lock_data:
                return self._json(d.catalog(extra))
        if what == "asset":
            return self._json(d.read(q.get("path", "")))
        if what == "sprites":
            return self._json(d.sprites())
        if what == "sheet":
            return self._json(d.sheet(q.get("guid", "")))
        if what == "prefab":
            return self._json({"fileID": str(d.prefab_ref(q.get("guid", ""), q.get("type") or "GameObject"))})
        if what == "picture":
            f = d.picture_file(q.get("guid", ""))
            if not f or f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif"):
                return self._error(404, "no browser-viewable picture for that guid")
            return self._file(f)
        return self._error(404, "not found")

    def _static(self, name: str):
        if name not in WEB_FILES:
            return self._error(404, "not found")
        data = (HERE / "web" / name).read_bytes()
        self._send(200, data, WEB_FILES[name] + "; charset=utf-8")

    def _status(self) -> dict:
        ws = APP.ws
        k = APP.kobold().status()
        written = [s["path"] for s in ws.index.scene_files() if not s["empty"]]
        return {
            "version": VERSION,
            "repo": str(ws.repo),
            "drafts_dir": str(ws.drafts_dir),
            "kobold": {**k, "url": APP.cfg["kobold_url"]},
            "busy": APP.job is not None,
            "job": {k: APP.job[k] for k in ("id", "path", "title")} if APP.job else None,
            "examples_default": APP.cfg.get("examples", []),
            "written_scenes": written,
            "index_problems": ws.index.problems,
        }

    def _characters(self, text: str):
        ws = APP.ws
        refs = ws.characters.all()
        return self._json({"characters": [r.to_dict() for r in refs],
                           "suggested": ws.characters.suggest(refs, text),
                           "portraits": sorted(c.asset_name for c in ws.index.characters)})

    def _job(self, since: int):
        job = APP.job or APP.last_job
        if not job:
            return self._json({"job": None})
        out = {k: v for k, v in job.items() if k != "text"}
        out["text_len"] = len(job["text"])
        out["text"] = job["text"][since:] if since <= len(job["text"]) else job["text"]
        return self._json({"job": out})

    def _image(self, resource: str | None, asked: str):
        """Serves a background/CG image that exists under a Resources folder (nothing else)."""
        if not resource:
            return self._error(404, f"no image for {asked}")
        ix = APP.ws.index
        for res_dir in [ix.assets / "Resources"] + [d for d in ix.assets.rglob("Resources") if d.is_dir()]:
            for f in (res_dir / resource).parent.glob((res_dir / resource).name + ".*"):
                if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".gif"):
                    return self._file(f)
        return self._error(404, f"no browser-viewable image for {asked}")

    def _portrait(self, name: str, emotion: str, tag: str):
        ix = APP.ws.index
        c = ix.find_character(name)
        if not c:
            return self._error(404, f"no character {name}")
        f = ix.path_for_guid(c.portrait_guid_for(emotion, tag))
        if not f or f.suffix.lower() not in (".png", ".jpg", ".jpeg", ".gif"):
            return self._error(404, f"no portrait image for {name} {emotion}")
        return self._file(f)

    def _file(self, f: Path):
        data = f.read_bytes()
        ctype = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif"}[f.suffix.lower()]
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")
        self._cors_headers()
        self.end_headers()
        self.wfile.write(data)

    def _read_scene(self, rel: str, draft: bool):
        ws = APP.ws
        rel = ws.clean_rel(rel)
        f = ws.draft_path(rel) if draft else ws.stub_path(rel)
        if not f.exists():
            return self._json({"path": rel, "exists": False, "text": "", "file": str(f)})
        text = f.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        out = {"path": rel, "exists": True, "text": text, "file": str(f)}
        if draft:
            out["problems"] = [p.to_dict() for p in ws.lint(text, f, draft=True, rel=rel)]
        return self._json(out)

    def _lint(self, body: dict):
        ws = APP.ws
        ws.reload()
        rel = ws.clean_rel(body["path"]) if body.get("path") else None
        path = ws.draft_path(rel) if rel else None
        probs = ws.lint(body.get("text", ""), path, draft=True, rel=rel)
        return self._json({"problems": [p.to_dict() for p in probs]})

    def _save(self, body: dict):
        ws = APP.ws
        rel = ws.clean_rel(body["path"])
        text = body.get("text", "")
        if not text.strip():
            raise ValueError("nothing to save")
        path, backup = ws.save_draft(rel, text)
        probs = ws.lint(text, path, draft=True, rel=rel)
        return self._json({"saved_to": str(path), "backup": str(backup) if backup else None,
                           "problems": [p.to_dict() for p in probs]})

    def _publish(self, body: dict):
        import publish as PB
        if APP.job and APP.job.get("running") and APP.job.get("path") == APP.ws.clean_rel(body["path"]):
            raise ValueError("a draft for this scene is still being written; wait for it to finish")
        res = PB.publish(APP.ws, body["path"], body.get("text", ""), force=bool(body.get("force")),
                         tags=body.get("tags", True) is not False)
        if res.get("published"):
            res["unity_message"] = PB.unity_message(res)
        return self._json(res)

    def _prompt(self, body: dict):
        ws = APP.ws
        ws.reload()
        rel = ws.clean_rel(body["path"]) if body.get("path") else None
        plan = make_plan(ws, rel, body.get("brief", ""), title=body.get("title") or None,
                         target_lines=body.get("lines") or "70-120", extra_keywords=body.get("keywords", ""),
                         examples=body.get("examples"), characters=body.get("characters"),
                         lorebooks=body.get("lorebooks"))
        text = "\n\n".join(f"===== {m['role']} =====\n{m['content']}" for m in plan.messages())
        return self._json({"prompt": text, "chars": len(text), "lore": plan.lore_titles, "examples": plan.examples,
                           "title": plan.title, "characters": plan.characters})

    # ---- pictures (image_gen.py) -------------------------------------------------
    def _image_get(self, what: str, q: dict):
        imgs = APP.images
        if what == "status":
            return self._json(imgs.status())
        if what == "job":
            job = imgs.job or imgs.last
            return self._json({"job": imgs._public(job) if job else None})
        if what == "preview":
            data = imgs.preview
            if not data or not imgs.job:
                return self._error(404, "no preview")
            ctype = "image/png" if data[:4] == b"\x89PNG" else "image/jpeg"
            return self._send(200, data, ctype)
        if what == "list":
            return self._json({"images": imgs.gallery().list(q.get("scene", "")),
                               "folder": str(imgs.gallery().folder(q.get("scene", "")))})
        if what == "file":
            g = imgs.gallery()
            f = g.thumb(q.get("scene", ""), q.get("name", "")) if q.get("thumb") else g.file(q.get("scene", ""), q.get("name", ""))
            return self._file(f)
        if what == "looks":
            looks = IG.load_looks()
            people = sorted({c.asset_name for c in APP.ws.index.characters} | set(looks["characters"]))
            return self._json({"looks": looks, "characters": people})
        return self._error(404, "not found")

    def _image_post(self, what: str, body: dict):
        imgs = APP.images
        if what == "moment":
            if body.get("reload"):
                APP.ws.reload()
            m = IG.moment_from_request(APP.ws, body)
            return self._json({"moment": m.to_dict()})
        if what == "beats":
            return self._json(IG.scene_beats(APP.ws, body.get("scene") or "", body.get("text", "")))
        if what == "find-beats":
            return self._json(IG.find_beats(APP, body))
        if what == "prompt":
            return self._json(IG.build_prompt(APP, body))
        if what == "generate":
            return self._json({"job": imgs.start(body)})
        if what == "cancel":
            imgs.stop()
            return self._json({"ok": True})
        if what == "looks":
            data = IG.save_looks(body.get("characters"), body.get("places"))
            return self._json({"looks": data})
        if what == "start-comfy":
            cst = imgs.comfy().status()
            if cst["up"]:
                return self._json({"message": "ComfyUI is already running."})
            if cst.get("stuck"):
                return self._json({"message": "ComfyUI is already open but not answering. Find its window (\"ComfyUI "
                                              "(close to stop)\" on the taskbar), click into it and press Esc."})
            return self._json({"message": IG.start_comfy(imgs.icfg)})
        if what == "free":
            imgs.comfy().free()
            return self._json({"message": "Asked ComfyUI to unload its models and free the GPU."})
        if what == "delete":
            imgs.gallery().delete(body.get("scene", ""), body.get("name", ""))
            return self._json({"ok": True})
        if what == "open-folder":
            g = imgs.gallery()
            target = g.folder(body.get("scene", "")) if body.get("scene") else g.root
            if not target.exists():
                target = g.root
            target.mkdir(parents=True, exist_ok=True)
            if hasattr(os, "startfile"):
                os.startfile(str(target))  # noqa: S606 - opens Explorer on the picture folder only
            return self._json({"opened": str(target)})
        return self._error(404, "not found")

    def _open_folder(self, body: dict):
        ws = APP.ws
        target = ws.drafts_dir
        if body.get("path"):
            d = ws.draft_path(body["path"])
            target = d.parent if d.parent.exists() else target
        target.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target))  # noqa: S606 - opens Explorer on the drafts folder only
        return self._json({"opened": str(target)})

    def _generate(self, body: dict):
        if not APP.lock.acquire(blocking=False):
            return self._error(409, "a scene is already being generated; stop it first")
        cancel = threading.Event()
        APP.cancel = cancel
        rel = body.get("path") or None
        job = {"id": int(time.time() * 1000), "path": rel, "title": body.get("title"), "text": "", "log": [],
               "running": True, "result": None}
        APP.job = job
        self.send_response(200)
        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self._cors_headers()
        self.end_headers()
        client = {"gone": False}

        def emit(event: dict):
            # Keep the job state so a reopened page can pick the generation back up.
            if event["type"] == "token":
                job["text"] += event["text"]
            elif event["type"] == "text":
                job["text"] = event["text"]
            elif event["type"] in ("status", "error"):
                job["log"].append(event.get("message", ""))
            elif event["type"] == "prompt":
                job["prompt"] = event
            if client["gone"]:
                return
            try:
                self.wfile.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                # The page was closed or reloaded: keep writing; the draft is saved when it finishes.
                client["gone"] = True

        final = None
        try:
            res = generate(APP.ws, rel, body.get("brief", ""), title=body.get("title") or None,
                           target_lines=body.get("lines") or "70-120", extra_keywords=body.get("keywords", ""),
                           examples=body.get("examples"), temperature=body.get("temperature"),
                           characters=body.get("characters"), lorebooks=body.get("lorebooks"),
                           on_event=emit, cancel=cancel, branch_mode=body.get("branches"))
            final = {"type": "done", **res}
        except Cancelled:
            final = {"type": "cancelled"}
        except (KoboldError, ValueError) as e:
            final = {"type": "error", "message": str(e)}
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            final = {"type": "error", "message": f"{type(e).__name__}: {e}"}
        finally:
            job["running"] = False
            job["result"] = final
            APP.last_job = job
            APP.job = None
            APP.cancel = None
            APP.lock.release()
        emit(final)


class ExclusiveServer(ThreadingHTTPServer):
    """On Windows, Python's servers set SO_REUSEADDR, which lets a second helper bind the same port silently (and
    answer requests with old code). Bind exclusively instead, so a second copy reports the port is taken."""
    allow_reuse_address = False

    def server_bind(self):
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def serve(port: int | None = None) -> int:
    global APP
    APP = App()
    port = port or int(APP.cfg.get("helper_port", 5056))
    try:
        httpd = ExclusiveServer(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"Could not listen on 127.0.0.1:{port} ({e}). Is the helper already running?", file=sys.stderr)
        return 1
    httpd.daemon_threads = True
    k = APP.kobold().status()
    print(f"DivSyn Writer helper {VERSION} on http://127.0.0.1:{port}")
    print(f"  project : {APP.ws.repo}")
    print(f"  drafts  : {APP.ws.drafts_dir}")
    print(f"  KoboldCpp {APP.cfg['kobold_url']}: " + (f"up, {k['model']} ({k['ctx']} ctx)" if k["up"] else "not reachable yet"))
    print("Open SillyTavern > Extensions (magic wand) > DivSyn Writer, or this address in a browser. Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if APP.cancel:
            APP.cancel.set()
        httpd.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(serve(int(sys.argv[1]) if len(sys.argv) > 1 else None))
