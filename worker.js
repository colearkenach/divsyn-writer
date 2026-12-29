// DivSyn Writer, hosted (Dec 2026): the page's helper, in a Web Worker.
//
// Reads the project's text files from GitHub (the user's own branch, writer/<login>, else main) into Pyodide's memory,
// answers the page's /api/... requests with the local helper's own Python (py/hosted_api.py runs server.py's handlers),
// and commits whatever a request changed to the user's branch. File contents are kept in IndexedDB by git blob id, so a
// later visit only downloads what changed. The token stays in this worker and is only ever sent to the GitHub API.
'use strict';

const PYODIDE = 'https://cdn.jsdelivr.net/pyodide/v0.29.5/full/';
const ROOT = '/project';
const PYDIR = '/local/tools/yarn-writer';
const HISTORY = 'YarnDrafts/.history/';           // the local writer's backups: GitHub keeps every version anyway
// Requests that change files: after each one, what it wrote is committed.
const MUTATING = new Set(['/api/save', '/api/publish', '/api/data/save', '/api/data/new']);

// Which of the project's files the writer needs, and how:
//   text   fetched now (scripts, data assets, scenes, the .meta files that give guids and sprite sheets)
//   lazy   fetched the first time the writer reads one (prefabs: only for the prefab picker)
//   art    a picture: here as an empty file (the pickers list it); the page fetches it when it shows it
//   empty  only listed (the writer looks for it, never reads it)
const SKIP_DIRS = /^Assets\/(Plugins|Modern UI Pack|TextMesh Pro|External)\//;
const IMAGE = /\.(png|jpe?g|gif)$/i;
const OBJECT = /\.(prefab|wav|mp3|ogg|aif|aiff|flac|controller|overrideController|mat|anim|txt|json|bytes|csv|psd|tga)$/i;
const BIG_SCENE = 1000000;          // .unity files bigger than this are battle maps (tiles): the world map's nodes are in a small one
function kindOf(p, size) {
    if (p === 'ProjectSettings/EditorBuildSettings.asset' || p === '.gitattributes') return 'text';
    if (p.startsWith('YarnDrafts/')) return /\.yarn$/i.test(p) && !p.startsWith(HISTORY) ? 'text' : null;
    if (!p.startsWith('Assets/')) return null;
    if (/\.asmdef$/i.test(p)) return 'text';
    if (/^Assets\/(Scripts|DivinitySyndrome)\/.*\.cs(\.meta)?$/i.test(p) || /\/MusicSettings\.cs$/.test(p)) return 'text';
    if (IMAGE.test(p)) return 'art';
    if (/\.unity$/i.test(p)) return size <= BIG_SCENE ? 'text' : 'empty';
    if (/\.prefab$/i.test(p)) return 'lazy';
    if (p.startsWith('Assets/Resources/')) {
        if (/\.meta$/i.test(p)) return 'text';
        if (!/^Assets\/Resources\/(Art|Fonts)\//.test(p) && /\.(asset|yarn|yarnproject)$/i.test(p)) return 'text';
        return 'empty';
    }
    if (/\.meta$/i.test(p) && !SKIP_DIRS.test(p)) {
        const base = p.slice(0, -5);
        if (IMAGE.test(base) || OBJECT.test(base)) return 'text';
    }
    return 'empty';
}

let cfg = null;          // { owner, repo, base, api, token, dryRun, version }
let me = null;           // { login, canPush }
let py = null;
let handleFn = null;     // hosted_api.handle
let readyResolve;
const ready = new Promise(r => { readyResolve = r; });
const S = {
    branch: '', exists: false, head: '', tree: '', loadedFrom: '', mainHead: '',
    files: new Map(),        // path -> text, as committed on the branch (what a change is compared with)
    art: new Map(),          // picture path -> blob id
    lazy: new Map(),         // path -> blob id, of files fetched when first read
    pending: new Set(),      // files changed here but not yet on GitHub (a commit failed)
    saves: 0,
    lf: false,               // the repository keeps text files with LF line endings (.gitattributes: * text=auto)
};

const post = (msg, transfer) => self.postMessage(msg, transfer || []);
let quiet = false;
const progress = (text, done, total) => { if (!quiet) post({ type: 'progress', text, done, total }); };

// ---- GitHub ---------------------------------------------------------------------------------
const R = () => `/repos/${cfg.owner}/${cfg.repo}`;

async function gh(method, path, body, { accept, raw, full } = {}) {
    const headers = { Accept: accept || 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28' };
    if (cfg.token) headers.Authorization = `Bearer ${cfg.token}`;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let res;
    try {
        res = await fetch(cfg.api + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), cache: 'no-store' });
    } catch (e) {
        throw new Error(`couldn't reach GitHub (${e.message})`);
    }
    if (full) {
        const text = await res.text();
        let json = null;
        try { json = text ? JSON.parse(text) : null; } catch { /* not JSON */ }
        return { status: res.status, json };
    }
    if (!res.ok) {
        let msg = '';
        try { msg = (await res.json()).message || ''; } catch { /* no body */ }
        const e = new Error(`GitHub said ${res.status}${msg ? ': ' + msg : ''} (${method} ${path.split('?')[0]})`);
        e.status = res.status;
        throw e;
    }
    if (raw) return new Uint8Array(await res.arrayBuffer());
    if (res.status === 204) return {};
    return res.json();
}

async function gql(query) {
    const r = await gh('POST', '/graphql', { query });
    if (r.errors && r.errors.length) throw new Error('GitHub: ' + r.errors[0].message);
    return r.data;
}

// ---- IndexedDB: file texts by blob id --------------------------------------------------------
let dbp = null;
function db() {
    if (!dbp) dbp = new Promise((resolve, reject) => {
        const rq = indexedDB.open('divsyn-writer-hosted', 1);
        rq.onupgradeneeded = () => rq.result.createObjectStore('blobs');
        rq.onsuccess = () => resolve(rq.result);
        rq.onerror = () => reject(rq.error);
    });
    return dbp;
}
async function dbGetMany(keys) {
    const d = await db();
    return new Promise((resolve, reject) => {
        const out = new Map();
        const st = d.transaction('blobs', 'readonly').objectStore('blobs');
        let left = keys.length;
        if (!left) return resolve(out);
        for (const k of keys) {
            const rq = st.get(k);
            rq.onsuccess = () => { if (rq.result !== undefined) out.set(k, rq.result); if (--left === 0) resolve(out); };
            rq.onerror = () => reject(rq.error);
        }
    });
}
async function dbPutMany(entries) {
    if (!entries.length) return;
    const d = await db();
    await new Promise((resolve, reject) => {
        const tx = d.transaction('blobs', 'readwrite');
        const st = tx.objectStore('blobs');
        for (const [k, v] of entries) st.put(v, k);
        tx.oncomplete = resolve;
        tx.onerror = () => reject(tx.error);
    });
}

// ---- reading the project ----------------------------------------------------------------------
async function refInfo() {
    S.branch = `writer/${me.login}`;
    const main = (await gh('GET', `${R()}/git/ref/heads/${cfg.base}`)).object.sha;
    let head = null;
    try { head = (await gh('GET', `${R()}/git/ref/heads/${S.branch}`)).object.sha; } catch (e) { if (e.status !== 404) throw e; }
    if (head && !cfg.dryRun) {
        // A branch whose pull request was merged, with nothing saved since: start again from main.
        const prs = await gh('GET', `${R()}/pulls?state=all&head=${cfg.owner}:${S.branch}&per_page=5`);
        const pr = prs[0];
        if (pr && pr.merged_at && pr.head.sha === head) {
            await gh('DELETE', `${R()}/git/refs/heads/${S.branch}`);
            head = null;
        }
    }
    S.exists = !!head;
    S.mainHead = main;
    S.head = head || main;
    S.loadedFrom = head ? S.branch : cfg.base;
}

// Every file of the commit (one recursive tree: about 21,000 entries), sorted by what the writer needs of it.
async function listFiles(commitSha) {
    const commit = await gh('GET', `${R()}/git/commits/${commitSha}`);
    const t = await gh('GET', `${R()}/git/trees/${commit.tree.sha}?recursive=1`);
    if (t.truncated) throw new Error('GitHub cut the project’s file list short (it has grown past what GitHub lists in one go); the writer can’t read it whole.');
    const files = [];
    S.art = new Map();
    for (const x of t.tree) {
        if (x.type !== 'blob') continue;
        const kind = kindOf(x.path, x.size || 0);
        if (!kind) continue;
        if (kind === 'art') S.art.set(x.path, x.sha);
        files.push({ path: x.path, oid: x.sha, kind });
    }
    if (!files.some(f => f.path.startsWith('Assets/Resources/'))) throw new Error(`no Assets/Resources on ${S.loadedFrom}`);
    return { files, tree: commit.tree.sha };
}

// The texts of these blobs: from IndexedDB, else GitHub (GraphQL, 250 a query, 4 queries at a time; a file GraphQL
// cuts short, about 500 KB or more, comes whole from the REST API).
async function fetchTexts(oids) {
    const have = await dbGetMany(oids);
    const need = oids.filter(o => !have.has(o));
    let done = oids.length - need.length;
    const total = oids.length;
    progress(`Reading the project: ${done.toLocaleString()} of ${total.toLocaleString()} files (the first visit downloads them all; later ones only what changed)`, done, total);
    const batches = [];
    for (let i = 0; i < need.length; i += 250) batches.push(need.slice(i, i + 250));
    const whole = [];
    const run = async batch => {
        const q = `query { repository(owner: ${JSON.stringify(cfg.owner)}, name: ${JSON.stringify(cfg.repo)}) { `
            + batch.map((o, i) => `b${i}: object(oid: "${o}") { ... on Blob { isTruncated isBinary text } }`).join(' ') + ' } }';
        let data;
        for (let attempt = 0; ; attempt++) {
            try { data = await gql(q); break; } catch (e) {
                if (attempt >= 2) throw e;
                await new Promise(r => setTimeout(r, 1500 * (attempt + 1)));
            }
        }
        const rep = data.repository;
        const got = [];
        batch.forEach((o, i) => {
            const b = rep[`b${i}`];
            if (b && !b.isTruncated && !b.isBinary && typeof b.text === 'string') { have.set(o, b.text); got.push([o, b.text]); }
            else whole.push(o);
        });
        await dbPutMany(got);
        done += batch.length;
        progress(`Reading the project: ${done.toLocaleString()} of ${total.toLocaleString()} files`, done, total);
    };
    let next = 0;
    await Promise.all(Array.from({ length: Math.min(4, batches.length) }, async () => {
        while (next < batches.length) await run(batches[next++]);
    }));
    for (const o of whole) {
        const bytes = await gh('GET', `${R()}/git/blobs/${o}`, undefined, { accept: 'application/vnd.github.raw+json', raw: true });
        const text = new TextDecoder('utf-8', { ignoreBOM: true }).decode(bytes);      // keep a BOM: the file is written back as it was
        have.set(o, text);
        await dbPutMany([[o, text]]);
    }
    return have;
}

const dirsMade = new Set();
function writeFile(rel, data, oid) {
    const p = `${ROOT}/${rel}`;
    const d = p.slice(0, p.lastIndexOf('/'));
    if (!dirsMade.has(d)) { py.FS.mkdirTree(d); dirsMade.add(d); }
    py.FS.writeFile(p, data);
    if (oid) {
        // A stable time per content: caches see the same file as unchanged.
        const t = parseInt(oid.slice(0, 7), 16) * 1000;
        py.FS.utime(p, t, t);
    }
}

function writeProject(files, texts) {
    S.files = new Map();
    S.lazy = new Map();
    const empty = new Uint8Array(0);
    for (const f of files) {
        if (f.kind === 'text') {
            const text = texts.get(f.oid);
            if (text === undefined) continue;
            writeFile(f.path, text, f.oid);
            S.files.set(f.path, text);
        } else {
            writeFile(f.path, empty, f.oid);
            if (f.kind === 'lazy') S.lazy.set(f.path, f.oid);
        }
    }
}

// Files the writer asked for (NeedFiles): fetched, put in place, and the Python side told.
async function fetchLazy(paths) {
    const want = paths.filter(p => S.lazy.has(p));
    if (!want.length) throw new Error(`the writer read ${paths.join(', ')}, which this page doesn't have`);
    quiet = true;
    let texts;
    try { texts = await fetchTexts([...new Set(want.map(p => S.lazy.get(p)))]); } finally { quiet = false; }
    for (const p of want) {
        const oid = S.lazy.get(p);
        const text = texts.get(oid);
        if (text === undefined) continue;
        writeFile(p, text, oid);
        S.files.set(p, text);
        S.lazy.delete(p);
    }
    py.globals.get('hosted_api_loaded')(py.toPy(want));
}

async function startPython() {
    progress('Starting Python in the browser…', 0, 0);
    importScripts(PYODIDE + 'pyodide.js');
    py = await loadPyodide({ indexURL: PYODIDE });
    const v = encodeURIComponent(cfg.version || '');
    const names = await (await fetch(`py/manifest.json?v=${v}`, { cache: 'no-store' })).json();
    py.FS.mkdirTree(PYDIR);
    await Promise.all(names.map(async n => {
        const r = await fetch(`py/${n}?v=${v}`);
        if (!r.ok) throw new Error(`couldn't load py/${n} (${r.status})`);
        py.FS.writeFile(`${PYDIR}/${n}`, await r.text());
    }));
    py.runPython(`import sys\nsys.path.insert(0, '${PYDIR}')`);
}

// One request through the helper's code; files it reads that aren't here yet are fetched first.
async function run(method, path, body) {
    for (let round = 0; ; round++) {
        const out = JSON.parse(handleFn(method, path, body === undefined ? null : JSON.stringify(body)));
        if (!out.need) return out;
        if (round >= 20) throw new Error(`the writer kept asking for more files (${out.need.join(', ')})`);
        await fetchLazy(out.need);
    }
}

// ---- operations the page asks for ---------------------------------------------------------------
const OPS = {
    async init(c) {
        cfg = c;
        const user = await gh('GET', '/user');
        let repo;
        try { repo = await gh('GET', R()); } catch (e) {
            if (e.status === 404) throw new Error(`Signed in as ${user.login}, but this token can't see ${cfg.owner}/${cfg.repo}. Ask for access, and give the token access to that repository.`);
            throw e;
        }
        me = { login: user.login, canPush: !!(repo.permissions && repo.permissions.push) };
        cfg.base = cfg.base || repo.default_branch;
        return { login: me.login, canPush: me.canPush, base: cfg.base, session: user.session };
    },

    async load() {
        const pyReady = startPython();
        progress('Asking GitHub for the project…', 0, 0);
        await refInfo();
        const { files, tree: treeSha } = await listFiles(S.head);
        S.tree = treeSha;
        const texts = await fetchTexts([...new Set(files.filter(f => f.kind === 'text').map(f => f.oid))]);
        await pyReady;
        progress('Putting the files in place…', 0, 0);
        writeProject(files, texts);
        // Git turns CRLF into LF when a file is committed from a PC; commits made through GitHub's API don't, so the
        // page does it itself (else the scenes it publishes would reach the repository with CRLF).
        S.lf = /^\*\s+text(=auto)?\b/m.test(S.files.get('.gitattributes') || '');
        progress('Reading the scenes, scripts and data assets…', 0, 0);
        py.globals.set('hosted_lazy', JSON.stringify([...S.lazy.keys()]));
        const counts = JSON.parse(py.runPython("import json, hosted_api\njson.dumps(hosted_api.setup('/project', json.loads(hosted_lazy)))"));
        py.runPython('import hosted_api\nhosted_api_handle = hosted_api.handle\nhosted_api_loaded = hosted_api.loaded');
        handleFn = py.globals.get('hosted_api_handle');
        readyResolve();
        return { counts, branch: S.branch, exists: S.exists, loadedFrom: S.loadedFrom, files: files.length };
    },

    async call(path, body) {
        const out = await run(body === undefined ? 'GET' : 'POST', path, body);
        let data;
        try { data = JSON.parse(out.body); } catch { data = { error: out.body }; }
        const result = { status: out.status, data };
        const route = path.split('?')[0];
        for (const p of JSON.parse(py.runPython('import json, hosted_api\njson.dumps(hosted_api.touched())'))) S.pending.add(p);
        if (MUTATING.has(route) && S.pending.size) {
            try { result.commit = await commitPending(commitMessage(route, body, data)); }
            catch (e) { result.commitError = e.message; }
        }
        result.pending = S.pending.size;
        return result;
    },

    async retry() { return commitPending('Writer: save changes'); },

    async status() {
        const out = { branch: S.branch, exists: S.exists, loadedFrom: S.loadedFrom, saves: S.saves, login: me.login,
            pending: S.pending.size, base: cfg.base, dryRun: !!cfg.dryRun, guest: !!cfg.guest, owner: cfg.owner, repo: cfg.repo };
        if (S.exists && !cfg.dryRun) {
            try {
                const cmp = await gh('GET', `${R()}/compare/${cfg.base}...${S.branch}`);
                out.ahead = cmp.ahead_by;
                out.behind = cmp.behind_by;
            } catch { /* leave it out */ }
            try {
                const prs = await gh('GET', `${R()}/pulls?state=open&head=${cfg.owner}:${S.branch}`);
                if (prs[0]) out.pr = { url: prs[0].html_url, number: prs[0].number };
            } catch { /* leave it out */ }
        }
        return out;
    },

    async review(title, body) {
        if (!S.exists) throw new Error('Nothing has been saved yet: there is nothing to send.');
        if (cfg.dryRun) return { url: '', number: 0, dry: true };
        const open = await gh('GET', `${R()}/pulls?state=open&head=${cfg.owner}:${S.branch}`);
        if (open[0]) return { url: open[0].html_url, number: open[0].number, existed: true };
        const pr = await gh('POST', `${R()}/pulls`, { title, body, head: S.branch, base: cfg.base });
        return { url: pr.html_url, number: pr.number };
    },

    async updateFromMain() {
        if (!S.exists) return { nothing: true, note: `You are reading ${cfg.base} itself: reload the page to see its latest version.` };
        if (S.pending.size) throw new Error('Some changes are not on GitHub yet: retry saving them first.');
        if (cfg.dryRun) return { nothing: true, note: 'dry run' };
        const r = await gh('POST', `${R()}/merges`, { base: S.branch, head: cfg.base, commit_message: `Merge ${cfg.base} into ${S.branch}` }, { full: true });
        if (r.status === 204) return { nothing: true, note: `Your branch already has everything in ${cfg.base}.` };
        if (r.status === 409) throw new Error(`${cfg.base} changed some of the same lines as your branch, so GitHub can't combine them by itself. Send your work for review as it is, and ask Cole to merge it.`);
        if (r.status >= 400) throw new Error(`GitHub said ${r.status}${r.json && r.json.message ? ': ' + r.json.message : ''}`);
        return { merged: true };
    },

    // A picture the page shows, by the local helper's URL for it (/api/asset?..., /api/portrait?...,
    // /api/data/picture?...): the helper's code finds the file, and its bytes come from GitHub (kept in the Cache API).
    async image(apiPath) {
        await ready;
        const out = await run('GET', apiPath);
        const oid = out.file && S.art.get(out.file);
        if (!oid) return null;
        const type = /\.png$/i.test(out.file) ? 'image/png' : /\.gif$/i.test(out.file) ? 'image/gif' : 'image/jpeg';
        const key = `https://divsyn-art.invalid/${oid}`;
        let cache = null;
        try { cache = await caches.open('divsyn-writer-art'); } catch { /* no Cache API */ }
        const hit = cache && await cache.match(key);
        if (hit) return { buf: await hit.arrayBuffer(), type };
        const bytes = await gh('GET', `${R()}/git/blobs/${oid}`, undefined, { accept: 'application/vnd.github.raw+json', raw: true });
        if (cache) await cache.put(key, new Response(bytes, { headers: { 'Content-Type': type } }));
        return { buf: bytes.buffer, type };
    },
};

function commitMessage(route, body, data) {
    const b = body || {};
    const short = p => String(p || '').replace(/^Assets\/Resources\//, '').replace(/\.asset$/, '');
    switch (route) {
        case '/api/save': return `Writer: draft ${b.path}`;
        case '/api/publish': return `Writer: scene ${b.path}`;
        case '/api/data/save': return `Writer: ${short(b.path)}`;
        case '/api/data/new': return `Writer: new ${String(b.type || '').split('.').pop()} ${b.name}${data && data.path ? ` (${short(data.path)})` : ''}`;
        default: return 'Writer: save changes';
    }
}

function readProjectFile(rel) {
    const p = `${ROOT}/${rel}`;
    // (decoded here: FS.readFile's own utf8 decoding drops a BOM, and the project's scenes start with one)
    return py.FS.analyzePath(p).exists ? new TextDecoder('utf-8', { ignoreBOM: true }).decode(py.FS.readFile(p)) : null;
}

// Commits every pending file that differs from the branch (backups under YarnDrafts/.history stay here).
async function commitPending(message) {
    const entries = [], changed = [];
    for (const rel of [...S.pending].sort()) {
        if (rel.startsWith(HISTORY)) { S.pending.delete(rel); continue; }
        let now = readProjectFile(rel);
        if (now !== null && S.lf) now = now.replace(/\r\n/g, '\n');
        const was = S.files.has(rel) ? S.files.get(rel) : null;
        if (now === was) { S.pending.delete(rel); continue; }
        entries.push(now === null ? { path: rel, mode: '100644', type: 'blob', sha: null } : { path: rel, mode: '100644', type: 'blob', content: now });
        changed.push({ path: rel, change: now === null ? 'removed' : was === null ? 'added' : 'changed', text: now });
    }
    if (!entries.length) return { files: [] };
    let sha;
    if (cfg.dryRun) {
        const r = await fetch('dev/record', { method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ branch: S.branch, parent: S.head, exists: S.exists, message, entries }) });
        if (!r.ok) throw new Error(`dev server: ${r.status}`);
        sha = (await r.json()).sha;
    } else {
        const t = await gh('POST', `${R()}/git/trees`, { base_tree: S.tree, tree: entries });
        const c = await gh('POST', `${R()}/git/commits`, { message, tree: t.sha, parents: [S.head] });
        try {
            if (S.exists) await gh('PATCH', `${R()}/git/refs/heads/${S.branch}`, { sha: c.sha, force: false });
            else await gh('POST', `${R()}/git/refs`, { ref: `refs/heads/${S.branch}`, sha: c.sha });
        } catch (e) {
            if (e.status === 422) throw new Error(`your branch ${S.branch} changed on GitHub after this page read it (another tab or computer?). Reload the page; this change is not saved on GitHub.`);
            throw e;
        }
        sha = c.sha;
        S.tree = t.sha;
    }
    S.exists = true;
    S.head = sha;
    S.saves++;
    for (const ch of changed) {
        if (ch.text === null) S.files.delete(ch.path); else S.files.set(ch.path, ch.text);
        S.pending.delete(ch.path);
    }
    return { sha, branch: S.branch, files: changed.map(({ path, change }) => ({ path, change })) };
}

// One operation at a time (Python is single-threaded, and commits must follow one another); pictures don't wait.
let chain = Promise.resolve();
self.onmessage = e => {
    const { id, op, args } = e.data;
    const go = async () => {
        try {
            const r = await OPS[op](...(args || []));
            post({ id, ok: true, r }, r && r.buf instanceof ArrayBuffer ? [r.buf] : []);
        } catch (err) {
            post({ id, ok: false, error: err && err.message ? err.message : String(err) });
        }
    };
    if (op === 'image') go();
    else chain = chain.then(go);
};
