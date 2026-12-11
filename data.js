// DivSyn Writer data tabs (Dec 2026): Characters, Classes, Manifests, Weapons, Powers, Status Effects, Notes,
// Battles and More. The forms are built from the game's scripts (the helper reads them, see cs_schema.py), the
// values come from the .asset files, and saving changes only the fields you edited (data_assets.py, unity_doc.py).
//
// Values are kept as the helper reads them: numbers and enums as strings ("3"), bools as "0"/"1", references
// as {fileID, guid, type}, [SerializeReference] fields as {rid} with the objects under values.references.RefIds.

const SHOW_HIDDEN = new Set(['battleDialogue']);       // [HideInInspector] but it is writing: shown like any field
const LABEL_KEYS = ['title', 'displayName', 'name', 'topic', 'id', 'text', 'line', 'speaker', 'key', 'label', 'caption', 'description'];
const OBJECT_FILE_IDS = { audio: '8300000', material: '2100000', animation: '7400000', text: '4900000', texture: '2800000' };
const NAMED_PICKERS = { YarnNode: 'yarnNode', Scene: 'scene', Battle: 'battleScenario' };
const PICKER_NAMES = { yarnNode: 'Yarn node', scene: 'Unity scene', progressKey: 'story key', characterId: 'character',
    worldMap: 'map location', battleScenario: 'battle', noteId: 'note', music: 'music track' };

// picUrl(guid): a picture's URL on the local helper. picture(guid): instead, a Promise of one (the hosted page fetches
// pictures from GitHub, and only once they are on screen).
export function createDataTabs({ h, api, store, picUrl, picture = null, goTab, hosted = null, onDirty = () => {} }) {
    const S = { catalog: null, loading: null, tab: null, docs: {}, sprites: null, spritesLoading: null, popup: null };

    // ---- layout ------------------------------------------------------------------------------------------------
    const moreSel = h('select', { 'aria-label': 'Data type', style: 'display:none' });
    const search = h('input', { type: 'search', placeholder: 'Search by name, file or ID…' });
    const list = h('div', { class: 'yw-dlist' });
    const btnNew = h('button', { class: 'yw-btn', onclick: () => openNew() }, '+ New');
    const btnRescan = h('button', { class: 'yw-link', title: 'Read the project again (after changes in Unity)', onclick: () => reload() }, '↻ rescan');
    const countLabel = h('span', { class: 'yw-sub yw-grow', style: 'font-size:12px' });
    const newName = h('input', { type: 'text', placeholder: 'File name, e.g. Rogue Lancer' });
    const newFolder = h('input', { type: 'text', list: 'yw-dfolders', placeholder: 'Folder under Assets/Resources' });
    const folderList = h('datalist', { id: 'yw-dfolders' });
    const btnBlank = h('button', { class: 'yw-btn primary', onclick: () => doCreate(false) }, 'Create blank');
    const btnCopy = h('button', { class: 'yw-btn', onclick: () => doCreate(true) }, 'Copy');
    const newBox = h('div', { class: 'yw-card yw-dnew', style: 'display:none' },
        h('div', { class: 'yw-label', text: 'New' }), newName, newFolder, folderList,
        h('div', { class: 'yw-sub', style: 'font-size:12px', text: 'Blank starts from the script\'s defaults. Copy starts from the one that is open. A new ID is given automatically where the game uses them.' }),
        h('div', { class: 'yw-row' }, btnBlank, btnCopy, h('span', { class: 'yw-spacer' }),
            h('button', { class: 'yw-link', onclick: () => { newBox.style.display = 'none'; } }, 'cancel')));

    const title = h('h3', { class: 'yw-dtitle' });
    const subline = h('div', { class: 'yw-sub yw-dpath' });
    const dirtyLabel = h('span', { class: 'yw-dirty' });
    const btnRevert = h('button', { class: 'yw-btn', onclick: () => revert(), title: 'Throw away unsaved changes and read the file again' }, 'Revert');
    const btnSave = h('button', { class: 'yw-btn primary', onclick: () => save(), title: hosted ? 'Save to your branch (Ctrl+S)' : 'Save into the Unity project (Ctrl+S); the old file is kept in YarnDrafts/.history' }, 'Save');
    const btnExpand = h('button', { class: 'yw-link', onclick: () => expandAll(true) }, 'expand all');
    const btnCollapse = h('button', { class: 'yw-link', onclick: () => expandAll(false) }, 'collapse all');
    const msg = h('div', { class: 'yw-dmsg', 'aria-live': 'polite' });
    const form = h('div', { class: 'yw-dform' });
    const empty = h('div', { class: 'yw-sub yw-dempty' });

    const mainCol = h('div', { class: 'yw-col yw-dmain' },
        h('div', { class: 'yw-row yw-dhead' },
            h('div', { class: 'yw-grow' }, title, subline),
            dirtyLabel, btnRevert, btnSave),
        h('div', { class: 'yw-row', style: 'font-size:12px' }, msg, h('span', { class: 'yw-spacer' }), btnExpand, btnCollapse),
        empty, form);
    const el = h('div', { class: 'yw-data' },
        h('div', { class: 'yw-col yw-dside' },
            moreSel,
            h('div', { class: 'yw-row' }, search),
            h('div', { class: 'yw-row' }, countLabel, btnRescan),
            list,
            h('div', { class: 'yw-row' }, btnNew),
            newBox),
        mainCol);

    search.addEventListener('input', () => { if (S.tab) store('dsearch.' + S.tab, search.value || null); renderList(); });
    moreSel.addEventListener('change', () => {
        const d = doc();
        if (d && isDirty(d) && !confirm(`Leave ${d.file} without saving?`)) { moreSel.value = d.type; return; }
        if (d) delete S.docs.more;
        store('dmore', moreSel.value);
        renderList();
        renderDoc();
    });

    // ---- catalog -----------------------------------------------------------------------------------------------
    async function load() {
        if (S.catalog) return S.catalog;
        if (!S.loading) {
            S.loading = api('/api/data/catalog').then(c => {
                S.catalog = c;
                S.enumByName = {};
                for (const [full, en] of Object.entries(c.enums)) S.enumByName[en.name] = full;
                S.refByName = {};
                for (const [full, r] of Object.entries(c.refTypes)) S.refByName[`${r.ns}|${r.class}`] = full;
                return c;
            }).finally(() => { S.loading = null; });
        }
        return S.loading;
    }

    async function reload() {
        const dirty = Object.values(S.docs).filter(isDirty);
        S.catalog = null;
        msg.textContent = 'Reading the project…';
        try {
            await load();
            msg.textContent = '';
            for (const [tab, d] of Object.entries(S.docs)) if (!isDirty(d)) delete S.docs[tab];
            if (dirty.length) msg.textContent = 'Read the project again (your unsaved changes are kept).';
            await show(S.tab);
        } catch (e) { msg.textContent = e.message; msg.className = 'yw-dmsg err'; }
    }

    function typesFor(tab) { return (S.catalog?.types || []).filter(t => t.tab === tab); }
    function currentType() {
        if (S.tab !== 'more') return typesFor(S.tab)[0] || null;
        const more = typesFor('more');
        return more.find(t => t.type === moreSel.value) || more[0] || null;
    }
    function typeInfo(full) { return (S.catalog?.types || []).find(t => t.type === full); }
    function doc() { return S.tab ? S.docs[S.tab] : null; }
    function isDirty(d) { return !!d && JSON.stringify(d.values) !== d.snap; }
    function anyDirty() { return Object.values(S.docs).some(isDirty); }

    // ---- showing a tab -----------------------------------------------------------------------------------------
    async function show(tab) {
        if (S.tab !== tab) { msg.textContent = ''; msg.className = 'yw-dmsg'; }
        S.tab = tab;
        search.value = store('dsearch.' + tab) || '';
        moreSel.style.display = tab === 'more' ? '' : 'none';
        newBox.style.display = 'none';
        if (!S.catalog) {
            list.replaceChildren(h('div', { class: 'yw-sub', style: 'padding:8px', text: 'Reading the project…' }));
            form.replaceChildren();
            empty.textContent = '';
            try { await load(); } catch (e) {
                list.replaceChildren(h('div', { class: 'yw-sub err', style: 'padding:8px', text: e.message }));
                return;
            }
            if (S.tab !== tab) return;
        }
        if (tab === 'more') {
            const more = typesFor('more');
            const keep = doc()?.type || store('dmore') || moreSel.value;
            moreSel.replaceChildren(...more.map(t => h('option', { value: t.type, text: `${t.label} (${t.count})` })));
            if (more.some(t => t.type === keep)) moreSel.value = keep;
        }
        renderList();
        const d = doc();
        if (d) renderDoc();
        else {
            const last = store('dopen.' + tab + (tab === 'more' ? '.' + moreSel.value : ''));
            const a = last && assetByPath(last);
            if (a && a.type === currentType()?.type) await open(last);
            else renderDoc();
        }
    }

    function assetsOf(type) {
        return Object.entries(S.catalog.assets).filter(([, a]) => a.type === type).map(([guid, a]) => ({ guid, ...a }));
    }
    function assetByPath(path) {
        for (const [guid, a] of Object.entries(S.catalog?.assets || {})) if (a.path === path) return { guid, ...a };
        return null;
    }

    function renderList() {
        const t = currentType();
        if (!t) { list.replaceChildren(); countLabel.textContent = ''; return; }
        const q = search.value.trim().toLowerCase();
        const items = assetsOf(t.type).filter(a => !q || `${a.name} ${a.file} ${a.id}`.toLowerCase().includes(q));
        const root = commonFolder(assetsOf(t.type).map(a => folderOf(a.path)));
        const groups = new Map();
        for (const a of items) {
            const f = folderOf(a.path).slice(root.length).replace(/^\//, '');
            if (!groups.has(f)) groups.set(f, []);
            groups.get(f).push(a);
        }
        const d = doc();
        const out = [];
        for (const f of [...groups.keys()].sort((x, y) => x.localeCompare(y))) {
            if (groups.size > 1 || f) out.push(h('div', { class: 'yw-dgroup', text: f || '(main folder)' }));
            for (const a of groups.get(f).sort((x, y) => (x.name || x.file).localeCompare(y.name || y.file))) {
                const on = d && d.path === a.path;
                out.push(h('div', { class: 'yw-ditem' + (on ? ' on' : ''), title: a.path, onclick: () => pick(a.path) },
                    a.id ? h('span', { class: 'yw-did', text: a.id }) : null,
                    h('span', { class: 'yw-dname', text: a.name || a.file }),
                    a.name && a.name !== a.file ? h('span', { class: 'yw-dfile', text: a.file }) : null,
                    on && isDirty(d) ? h('span', { class: 'yw-dirty', text: '●' }) : null));
            }
        }
        if (!out.length) out.push(h('div', { class: 'yw-sub', style: 'padding:8px', text: q ? 'Nothing matches.' : 'None yet.' }));
        list.replaceChildren(...out);
        countLabel.textContent = `${t.count} ${t.count === 1 ? t.single : t.label}`.replace(/\(.*\)/, '').trim();
        list.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
    }

    async function pick(path) {
        const d = doc();
        if (d && d.path === path) return;
        if (d && isDirty(d) && !confirm(`Leave ${d.file} without saving? Your changes to it will be lost.`)) return;
        await open(path);
        // One column (a phone): the form is under the list, so bring it into view.
        if (getComputedStyle(el).gridTemplateColumns.trim().split(/\s+/).length === 1) mainCol.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }

    async function open(path, keepMsg = false) {
        if (!keepMsg) { msg.textContent = ''; msg.className = 'yw-dmsg'; }
        form.classList.add('loading');
        try {
            const r = await api('/api/data/asset?path=' + encodeURIComponent(path));
            const a = assetByPath(path);
            S.docs[S.tab] = { path: r.path, type: r.type, values: r.values, snap: JSON.stringify(r.values), hash: r.hash,
                file: path.split('/').pop(), guid: r.guid, open: new Set() };
            if (S.tab === 'more' && r.type) moreSel.value = r.type;
            store('dopen.' + S.tab + (S.tab === 'more' ? '.' + r.type : ''), path);
            renderList();
            renderDoc();
            if (!a) await reload();
        } catch (e) {
            msg.textContent = e.message;
            msg.className = 'yw-dmsg err';
        } finally { form.classList.remove('loading'); }
    }

    // ---- the form ----------------------------------------------------------------------------------------------
    function renderDoc() {
        const d = doc();
        const t = currentType();
        btnSave.disabled = btnRevert.disabled = !d;
        btnExpand.style.display = btnCollapse.style.display = d ? '' : 'none';
        if (!d) {
            title.textContent = t ? t.label : '';
            subline.textContent = '';
            form.replaceChildren();
            empty.textContent = t ? `Pick ${article(t.single)} from the list, or make a new one.` : 'No data of this kind in the project.';
            updateDirty();
            return;
        }
        empty.textContent = '';
        const cls = S.catalog.classes[d.type];
        const ti = typeInfo(d.type) || {};
        const scrollTop = form.dataset.path === d.path ? form.scrollTop : 0;     // same asset again: stay where you were
        const ctx = { root: d.values, doc: d, path: '', onChange: () => updateDirty() };
        form.replaceChildren(!cls ? h('div', { class: 'yw-sub', text: 'This type has no script the writer could read.' })
            : !cls.fields.length ? h('div', { class: 'yw-sub', text: 'Nothing to edit here: this type\'s script has no fields (it is used by name only).' })
            : objectForm(cls, d.values, ctx));
        form.dataset.path = d.path;
        form.scrollTop = scrollTop;
        updateTitle();
        updateDirty();
        function updateTitle() {
            const name = (ti.nameField && d.values[ti.nameField]) || d.file.replace(/\.asset$/, '');
            title.textContent = name;
            const id = ti.idField ? d.values[ti.idField] : '';
            subline.replaceChildren(id ? h('span', { class: 'yw-did', text: id }) : '', ' ', d.path.replace(/^Assets\/Resources\//, ''));
        }
        ctx.onChange = () => { updateDirty(); updateTitle(); };
    }

    function updateDirty() {
        const d = doc();
        const dirty = isDirty(d);
        dirtyLabel.textContent = dirty ? '● unsaved' : '';
        btnSave.disabled = !d || !dirty;
        btnRevert.disabled = !d || !dirty;
        const on = list.querySelector('.yw-ditem.on');
        if (on) {
            const dot = on.querySelector('.yw-dirty');
            if (dirty && !dot) on.append(h('span', { class: 'yw-dirty', text: '●' }));
            if (!dirty && dot) dot.remove();
        }
        onDirty(anyDirty());
    }

    function expandAll(open) {
        for (const det of form.querySelectorAll('details')) if (det.open !== open) { det.open = open; det.dispatchEvent(new Event('toggle')); }
    }

    // A class's fields: [Header] sections run on until the next header, Odin groups hold only their own fields;
    // [HideInInspector] fields go in a closed box at the end.
    function objectForm(cls, obj, ctx) {
        const box = h('div', { class: 'yw-fields' });
        const rows = [];
        const sections = new Map();
        const hidden = [];
        let section = null;
        let fromHeader = false;
        const update = () => {
            for (const r of rows) {
                const shown = visible(r.fd, obj, cls);
                r.row.style.display = shown ? '' : 'none';
                const enabled = editable(r.fd, obj, cls);
                r.row.classList.toggle('off', !enabled);
                for (const x of r.row.querySelectorAll(':scope > .yw-fval input, :scope > .yw-fval select, :scope > .yw-fval textarea, :scope > .yw-fval button')) {
                    if (!r.fd.readonly) x.disabled = !enabled;
                }
            }
            for (const s of sections.values()) s.el.style.display = [...s.body.children].some(c => c.style.display !== 'none') ? '' : 'none';
        };
        const sub = { ...ctx, onChange: () => { update(); ctx.onChange(); } };
        for (const fd of cls.fields) {
            if (fd.hidden && !SHOW_HIDDEN.has(fd.name)) { hidden.push(fd); continue; }
            if (fd.group) {
                if (!sections.has(fd.group)) {
                    const key = `${ctx.path}/§${fd.group}`;
                    const body = h('div', { class: 'yw-fields' });
                    const det = h('details', { class: 'yw-section', open: !closedSections.has(cls.name + '/' + fd.group) },
                        h('summary', { text: fd.group }), body);
                    det.addEventListener('toggle', () => {
                        if (det.open) closedSections.delete(cls.name + '/' + fd.group); else closedSections.add(cls.name + '/' + fd.group);
                        store('dclosed', JSON.stringify([...closedSections]));
                    });
                    sections.set(fd.group, { el: det, body, key });
                    box.append(det);
                }
                section = sections.get(fd.group);
                fromHeader = !!fd.header;
            } else if (!fromHeader) section = null;
            const row = fieldRow(fd, obj, cls, sub);
            rows.push({ fd, row });
            (section ? section.body : box).append(row);
        }
        if (hidden.length) {
            const body = h('div', { class: 'yw-fields' });
            const det = h('details', { class: 'yw-section hiddenf' },
                h('summary', { text: `Hidden in Unity's Inspector (${hidden.length})` }), body);
            lazy(det, () => { for (const fd of hidden) { const row = fieldRow(fd, obj, cls, sub); rows.push({ fd, row }); body.append(row); } update(); });
            box.append(det);
        }
        update();
        return box;
    }

    const closedSections = new Set(JSON.parse(store('dclosed') || '[]'));

    function lazy(det, build) {
        let built = false;
        const go = () => { if (det.open && !built) { built = true; build(); } };
        det.addEventListener('toggle', go);
        go();
    }

    function fieldRow(fd, obj, cls, ctx) {
        const has = Object.prototype.hasOwnProperty.call(obj, fd.name);
        const def = fieldDefault(cls, fd);
        const acc = {
            get: () => (Object.prototype.hasOwnProperty.call(obj, fd.name) ? obj[fd.name] : def),
            set: v => { obj[fd.name] = v; ctx.onChange(); },
            // nested objects and lists edit in place: put the default into obj the first time they change
            attach: v => { if (!Object.prototype.hasOwnProperty.call(obj, fd.name)) obj[fd.name] = v; ctx.onChange(); },
        };
        const label = h('label', { class: 'yw-flabel', title: fd.tooltip || '' }, fd.label,
            fd.tooltip ? h('span', { class: 'yw-tip', text: ' ⓘ' }) : null,
            !has ? h('span', { class: 'yw-fnew', title: 'New in the script: Unity hasn\'t saved this field into the file yet. It shows the default.', text: ' new' }) : null);
        const sctx = { ...ctx, path: `${ctx.path}/${fd.name}`, fd, sibling: obj, ownerCls: cls };
        const val = h('div', { class: 'yw-fval' }, widget(fd.type, acc, sctx));
        const wide = ['class', 'list', 'reference'].includes(fd.type.kind) || (fd.type.kind === 'string' && (fd.multiline || String(acc.get() ?? '').length > 70));
        const row = h('div', { class: 'yw-frow' + (wide ? ' wide' : '') + (fd.readonly ? ' ro' : '') }, label, val);
        if (fd.readonly) for (const x of val.querySelectorAll('input, select, textarea, button')) x.disabled = true;
        return row;
    }

    function fieldDefault(cls, fd) {
        const d = S.catalog.defaults[cls.full];
        if (d && Object.prototype.hasOwnProperty.call(d, fd.name)) return clone(d[fd.name]);
        return zero(fd.type);
    }

    function zero(t) {
        switch (t.kind) {
            case 'int': case 'float': case 'enum': return '0';
            case 'bool': return '0';
            case 'string': return '';
            case 'list': return [];
            case 'vector': return Object.fromEntries(t.keys.map(k => [k, '0']));
            case 'asset': case 'object': return { fileID: '0' };
            case 'class': return clone(S.catalog.defaults[t.type] || {});
            case 'reference': return { rid: '-2' };
            default: return '';
        }
    }

    // ---- widgets -----------------------------------------------------------------------------------------------
    function widget(t, acc, ctx) {
        switch (t.kind) {
            case 'int': case 'float': return numberInput(t, acc, ctx);
            case 'bool': {
                const c = h('input', { type: 'checkbox' });
                c.checked = truthy(acc.get());
                c.addEventListener('change', () => acc.set(c.checked ? '1' : '0'));
                return c;
            }
            case 'string': return textInput(acc, ctx);
            case 'enum': return enumInput(t, acc);
            case 'vector': return vectorInput(t, acc);
            case 'asset': return assetInput(t, acc);
            case 'object': return objectInput(t, acc, ctx);
            case 'class': return classInput(t, acc, ctx);
            case 'list': return listInput(t, acc, ctx);
            case 'reference': return referenceInput(t, acc, ctx);
            default: {
                const v = acc.get();
                return h('span', { class: 'yw-sub', title: JSON.stringify(v), text: `${t.name || t.kind}: edit this one in Unity` });
            }
        }
    }

    function numberInput(t, acc, ctx) {
        const fd = ctx.fd || {};
        const n = h('input', { type: 'number', class: 'yw-num', step: t.kind === 'int' ? '1' : 'any', min: fd.min, max: fd.max });
        n.value = acc.get() ?? '0';
        n.addEventListener('input', () => {
            if (n.value === '' || Number.isNaN(Number(n.value))) return;
            const v = t.kind === 'int' ? String(Math.trunc(Number(n.value))) : String(Number(n.value));
            acc.set(v);
            if (range) range.value = v;
        });
        n.addEventListener('blur', () => { if (n.value === '') { n.value = '0'; acc.set('0'); } });
        let range = null;
        if (fd.min !== undefined && fd.max !== undefined) {
            range = h('input', { type: 'range', min: fd.min, max: fd.max, step: t.kind === 'int' ? '1' : 'any' });
            range.value = n.value;
            range.addEventListener('input', () => { n.value = range.value; acc.set(t.kind === 'int' ? String(Math.trunc(Number(range.value))) : String(Number(range.value))); });
            return h('span', { class: 'yw-row yw-nowrap' }, n, range);
        }
        return n;
    }

    function textInput(acc, ctx) {
        const fd = ctx.fd || {};
        const v = String(acc.get() ?? '');
        if (fd.picker) return comboInput(acc, ctx);
        const long = fd.multiline || v.length > 70 || v.includes('\n');
        const box = long ? h('textarea', { rows: Math.min(14, Math.max(fd.multiline ? 3 : 2, Math.ceil(v.length / 90) + v.split('\n').length - 1)) })
            : h('input', { type: 'text' });
        box.value = v;
        box.addEventListener('input', () => acc.set(box.value));
        return box;
    }

    // A text field with a list to pick from (Yarn nodes, story keys, scenes…): you can still type anything.
    function comboInput(acc, ctx) {
        const fd = ctx.fd;
        const inp = h('input', { type: 'text', class: 'yw-grow' });
        inp.value = String(acc.get() ?? '');
        const note = h('span', { class: 'yw-fnote' });
        const options = () => {
            const kind = interactionKind(fd, ctx) || fd.picker;
            return (S.catalog.pickers[kind] || []).map(([value, label]) => ({ value, label: value, sub: label && label !== value ? label : '' }));
        };
        const check = () => {
            const kind = interactionKind(fd, ctx) || fd.picker;
            const opts = S.catalog.pickers[kind];
            const v = inp.value.trim();
            note.textContent = v && opts && !opts.some(([x]) => x === v) ? `no ${PICKER_NAMES[kind] || kind} called that` : '';
        };
        inp.addEventListener('input', () => { acc.set(inp.value); check(); });
        const btn = h('button', { class: 'yw-btn small', title: 'Pick from the list', onclick: e => {
            e.preventDefault();
            popup(btn, options(), { current: inp.value, onPick: v => { inp.value = v; acc.set(v); check(); }, allowNone: true });
        } }, '▾');
        check();
        return h('span', { class: 'yw-combo' }, h('span', { class: 'yw-row yw-nowrap' }, inp, btn), note);
    }

    function interactionKind(fd, ctx) {
        if (fd.picker !== 'interactionTarget') return null;
        const sib = ctx.sibling || {};
        const ownerCls = ctx.ownerCls;
        const typeFd = ownerCls?.fields.find(f => f.name === fd.pickerField);
        const en = typeFd?.type.kind === 'enum' ? S.catalog.enums[typeFd.type.enum] : null;
        const raw = sib[fd.pickerField];
        const name = en ? (en.values.find(([, val]) => Number(val) === Number(raw)) || [])[0] : null;
        return name in NAMED_PICKERS ? NAMED_PICKERS[name] : (name ? '' : 'yarnNode');
    }

    function enumInput(t, acc) {
        const en = S.catalog.enums[t.enum] || { values: [] };
        const cur = Number(acc.get() ?? 0);
        if (en.flags) {
            const box = h('span', { class: 'yw-flags' });
            const bits = en.values.filter(([, v]) => v !== 0 && (v & (v - 1)) === 0);
            for (const [name, v, label] of bits) {
                const c = h('input', { type: 'checkbox' });
                c.checked = (cur & v) === v;
                c.addEventListener('change', () => {
                    let x = Number(acc.get() ?? 0);
                    x = c.checked ? (x | v) : (x & ~v);
                    acc.set(String(x));
                });
                box.append(h('label', { class: 'yw-flag' }, c, label || words(name)));
            }
            return box;
        }
        const sel = h('select', {}, en.values.map(([name, v, label]) => h('option', { value: String(v), text: label || words(name) })));
        if (!en.values.some(([, v]) => v === cur)) sel.append(h('option', { value: String(cur), text: `(value ${cur})` }));
        sel.value = String(cur);
        sel.addEventListener('change', () => acc.set(sel.value));
        return sel;
    }

    function vectorInput(t, acc) {
        const v = acc.get() || {};
        const box = h('span', { class: 'yw-row yw-vec' });
        const isColor = t.name === 'Color' || t.name === 'Color32';
        const max = t.name === 'Color32' ? 255 : 1;
        const toHex = c => '#' + ['r', 'g', 'b'].map(k => Math.round(Math.max(0, Math.min(1, Number(c[k] || 0) / max)) * 255).toString(16).padStart(2, '0')).join('');
        const swatch = isColor ? h('input', { type: 'color' }) : null;
        const inputs = {};
        for (const k of t.keys) {
            const n = h('input', { type: 'number', step: t.int ? '1' : 'any', class: 'yw-num small' });
            n.value = v[k] ?? '0';
            n.addEventListener('input', () => {
                if (n.value === '' || Number.isNaN(Number(n.value))) return;
                const cur = { ...(acc.get() || {}) };
                cur[k] = t.int ? String(Math.trunc(Number(n.value))) : String(Number(n.value));
                acc.set(cur);
                if (swatch) swatch.value = toHex(cur);
            });
            inputs[k] = n;
            box.append(h('label', { class: 'yw-veck' }, k, n));
        }
        if (swatch) {
            swatch.value = toHex(v);
            swatch.addEventListener('input', () => {
                const cur = { ...(acc.get() || {}) };
                ['r', 'g', 'b'].forEach((k, i) => {
                    const x = parseInt(swatch.value.slice(1 + i * 2, 3 + i * 2), 16) / 255;
                    cur[k] = max === 255 ? String(Math.round(x * 255)) : String(Math.round(x * 1000) / 1000);
                    inputs[k].value = cur[k];
                });
                acc.set(cur);
            });
            box.prepend(swatch);
        }
        return box;
    }

    // A reference to another data asset (a Class, a Power, a Manifest…)
    function assetInput(t, acc) {
        const box = h('span', { class: 'yw-row yw-nowrap yw-ref' });
        const show = () => {
            const v = acc.get() || {};
            const a = v.guid ? S.catalog.assets[v.guid] : null;
            const name = !v.guid || v.fileID === '0' || v.fileID === 0 ? '(none)' : a ? a.name : `(missing ${v.guid.slice(0, 8)}…)`;
            const btn = h('button', { class: 'yw-btn small yw-refbtn' + (a || !v.guid ? '' : ' warn'), title: a ? a.path : 'Pick', onclick: e => {
                e.preventDefault();
                const opts = Object.entries(S.catalog.assets).filter(([, x]) => x.type === t.type || (S.catalog.bases[x.type] || []).includes(t.type))
                    .map(([guid, x]) => ({ value: guid, label: x.name, sub: [x.id, folderOf(x.path).replace(/^Assets\/Resources\//, '')].filter(Boolean).join(' · ') }))
                    .sort((x, y) => x.label.localeCompare(y.label));
                popup(btn, opts, { current: v.guid, allowNone: true, onPick: guid => {
                    acc.set(guid ? { fileID: '11400000', guid, type: '2' } : { fileID: '0' });
                    show();
                } });
            } }, name);
            const go = a ? h('button', { class: 'yw-link', title: `Open ${a.name}`, onclick: e => { e.preventDefault(); openAsset(a.path, a.type); } }, 'open →') : null;
            box.replaceChildren(btn, go || '');
        };
        show();
        return box;
    }

    // A sprite, prefab, sound or animator in the project
    function objectInput(t, acc, ctx) {
        const box = h('span', { class: 'yw-row yw-nowrap yw-ref' });
        const kind = t.object;
        const big = ctx.fd?.preview;
        const show = () => {
            const v = acc.get() || {};
            const none = !v.guid || String(v.fileID) === '0';
            let label = '(none)';
            let thumb = null;
            if (!none && kind === 'sprite') {
                thumb = spriteThumb(v, big ? 96 : 40);
                label = '…';
                resolveSprite(v).then(sp => { btn.textContent = sp ? sp[2] : `(not found ${v.guid.slice(0, 8)}…)`; btn.title = sp ? sp[3] : 'Pick'; });
            } else if (!none) {
                const o = Object.values(S.catalog.objects).flat().find(x => x[0] === v.guid);
                label = o ? o[1] : `(${v.guid.slice(0, 8)}…)`;
            }
            const pickable = ['sprite', 'prefab', 'audio', 'animator', 'material', 'animation', 'text'].includes(kind);
            const btn = h('button', { class: 'yw-btn small yw-refbtn', disabled: !pickable, title: pickable ? 'Pick' : 'Change this one in Unity', onclick: async e => {
                e.preventDefault();
                if (kind === 'sprite') {
                    const set = val => {
                        if (!val) acc.set({ fileID: '0' });
                        else { const [guid, fid] = val.split(':'); acc.set({ fileID: String(fid), guid, type: '3' }); }
                        show();
                    };
                    await loadSprites();
                    const inSheet = !none && S.bigSheets.find(x => x[0] === v.guid);
                    if (inSheet) sheetPicker(btn, inSheet, `${v.guid}:${v.fileID}`, set);
                    else spritePicker(btn, `${v.guid}:${v.fileID}`, set);
                    return;
                }
                const opts = (S.catalog.objects[kind] || []).map(([guid, name, path]) => ({ value: guid, label: name, sub: path }));
                popup(btn, opts, { current: v.guid, allowNone: true, onPick: async guid => {
                    if (!guid) { acc.set({ fileID: '0' }); show(); return; }
                    try {
                        let fileID = OBJECT_FILE_IDS[kind];
                        if (kind === 'prefab') fileID = (await api(`/api/data/prefab?guid=${guid}&type=${encodeURIComponent(t.name || 'GameObject')}`)).fileID;
                        if (kind === 'animator') {
                            const path = (S.catalog.objects.animator.find(x => x[0] === guid) || [])[2] || '';
                            fileID = /\.overrideController$/i.test(path) ? '22100000' : '9100000';
                        }
                        acc.set({ fileID: String(fileID), guid, type: '3' });
                    } catch (err) { msg.textContent = err.message; msg.className = 'yw-dmsg err'; }
                    show();
                } });
            } }, label);
            box.replaceChildren(...[thumb, btn].filter(Boolean));
        };
        show();
        return box;
    }

    function classInput(t, acc, ctx) {
        const cls = S.catalog.classes[t.type];
        if (!cls) return h('span', { class: 'yw-sub', text: 'unknown type' });
        let v = acc.get();
        if (!v || typeof v !== 'object') v = clone(S.catalog.defaults[t.type] || {});
        const sub = { ...ctx, ownerCls: cls, onChange: () => acc.attach(v) };
        const body = h('div', { class: 'yw-nested' });
        if (cls.fields.length <= 3) { body.append(objectForm(cls, v, sub)); return body; }
        const det = h('details', { class: 'yw-nestbox', open: ctx.path.split('/').length <= 2 },
            h('summary', { text: cls.label }), body);
        lazy(det, () => body.append(objectForm(cls, v, sub)));
        return det;
    }

    function listInput(t, acc, ctx) {
        const of = t.of;
        const box = h('div', { class: 'yw-list' });
        const items = h('div', { class: 'yw-litems' });
        let arr = acc.get();
        if (!Array.isArray(arr)) arr = [];
        const changed = () => { acc.attach(arr); };
        const counter = h('span', { class: 'yw-sub', style: 'font-size:12px' });
        const add = h('button', { class: 'yw-btn small', onclick: e => {
            e.preventDefault();
            const item = of.kind === 'reference' ? newReference(of, ctx.root, firstChoice(of)) : zero(of);
            arr.push(item);
            changed();
            render(arr.length - 1);
        } }, '+ Add');
        const render = openIndex => {
            items.replaceChildren(...arr.map((item, i) => listItem(i, openIndex === i)));
            counter.textContent = arr.length ? `${arr.length} item${arr.length === 1 ? '' : 's'}` : 'empty';
        };
        const move = (i, d) => {
            const j = i + d;
            if (j < 0 || j >= arr.length) return;
            [arr[i], arr[j]] = [arr[j], arr[i]];
            changed();
            render(j);
        };
        const listItem = (i, forceOpen) => {
            const itemAcc = {
                get: () => arr[i],
                set: v => { arr[i] = v; changed(); },
                attach: v => { arr[i] = v; changed(); },
            };
            const tools = h('span', { class: 'yw-ltools' },
                h('button', { class: 'yw-link', title: 'Move up', onclick: e => { e.preventDefault(); move(i, -1); } }, '▲'),
                h('button', { class: 'yw-link', title: 'Move down', onclick: e => { e.preventDefault(); move(i, 1); } }, '▼'),
                of.kind !== 'reference' ? h('button', { class: 'yw-link', title: 'Duplicate', onclick: e => { e.preventDefault(); arr.splice(i + 1, 0, freshCopy(clone(arr[i]))); changed(); render(i + 1); } }, '⧉') : null,
                h('button', { class: 'yw-link danger', title: 'Remove', onclick: e => {
                    e.preventDefault();
                    if (of.kind === 'reference') dropReference(ctx.root, arr[i]);
                    arr.splice(i, 1);
                    changed();
                    render();
                } }, '✕'));
            const ictx = { ...ctx, path: `${ctx.path}/${i}`, fd: { ...ctx.fd, readonly: false, multiline: ctx.fd?.multiline } };
            if (of.kind === 'class' || of.kind === 'reference') {
                const body = h('div', { class: 'yw-litembody' });
                const sum = h('span', { class: 'yw-lsum' });
                const label = () => { sum.textContent = `${i + 1}. ${itemLabel(of, arr[i], ctx.root)}`; };
                label();
                const det = h('details', { class: 'yw-litem', open: forceOpen || arr.length <= 2 }, h('summary', {}, sum, tools), body);
                const inner = { ...ictx, onChange: () => { label(); changed(); } };
                lazy(det, () => body.append(of.kind === 'class' ? classBody(of, itemAcc, inner) : referenceInput(of, itemAcc, inner)));
                return det;
            }
            return h('div', { class: 'yw-litem flat' }, h('span', { class: 'yw-lnum', text: `${i + 1}.` }), widget(of, itemAcc, ictx), tools);
        };
        render();
        box.append(items, h('div', { class: 'yw-row' }, add, counter));
        return box;
    }

    function classBody(t, acc, ctx) {
        const cls = S.catalog.classes[t.type];
        let v = acc.get();
        if (!v || typeof v !== 'object') { v = clone(S.catalog.defaults[t.type] || {}); }
        return objectForm(cls, v, { ...ctx, ownerCls: cls, onChange: () => { acc.attach(v); ctx.onChange(); } });
    }

    function itemLabel(t, v, root) {
        if (t.kind === 'reference') {
            const ref = findRef(root, v);
            if (!ref) return '(empty)';
            const full = S.refByName[`${ref.type?.ns}|${ref.type?.class}`];
            const cls = full && S.catalog.classes[full];
            const inner = cls ? objectLabel(cls, ref.data || {}) : '';
            return (cls ? cls.label : ref.type?.class || '?') + (inner ? `: ${inner}` : '');
        }
        const cls = S.catalog.classes[t.type];
        return (cls && objectLabel(cls, v || {})) || cls?.label || 'item';
    }

    function objectLabel(cls, v) {
        for (const k of LABEL_KEYS) {
            const fd = cls.fields.find(f => f.name.toLowerCase() === k.toLowerCase() && f.type.kind === 'string');
            if (fd && v[fd.name]) return clip(String(v[fd.name]), 70);
        }
        for (const fd of cls.fields) {
            const x = v[fd.name];
            if (fd.type.kind === 'string' && x) return clip(String(x), 70);
            if (fd.type.kind === 'asset' && x?.guid && S.catalog.assets[x.guid]) return S.catalog.assets[x.guid].name;
        }
        const en = cls.fields.find(f => f.type.kind === 'enum');
        if (en && v[en.name] !== undefined) {
            const e = S.catalog.enums[en.type.enum];
            const m = e?.values.find(([, val]) => val === Number(v[en.name]));
            if (m) return m[2] || words(m[0]);
        }
        return '';
    }

    // [SerializeReference]: the value is {rid}; the object is in values.references.RefIds
    function referenceInput(t, acc, ctx) {
        const box = h('div', { class: 'yw-refobj' });
        const render = () => {
            const ref = findRef(ctx.root, acc.get());
            const full = ref ? S.refByName[`${ref.type?.ns}|${ref.type?.class}`] : null;
            const sel = h('select', {}, h('option', { value: '', text: '(none)' }),
                t.choices.map(c => h('option', { value: c, text: S.catalog.classes[c]?.label || c })));
            sel.value = full || '';
            if (ref && !full) { sel.append(h('option', { value: '?', text: ref.type?.class || '?' })); sel.value = '?'; }
            sel.addEventListener('change', () => {
                const old = acc.get();
                if (old && findRef(ctx.root, old)) dropReference(ctx.root, old);
                acc.set(sel.value ? newReference(t, ctx.root, sel.value) : { rid: '-2' });
                ctx.onChange?.();
                render();
            });
            const kids = [h('div', { class: 'yw-row' }, h('span', { class: 'yw-sub', text: 'Kind' }), sel)];
            if (ref && full) {
                const cls = S.catalog.classes[full];
                if (!ref.data || typeof ref.data !== 'object') ref.data = {};
                kids.push(objectForm(cls, ref.data, { ...ctx, ownerCls: cls, path: `${ctx.path}/rid${ref.rid}`, onChange: () => ctx.onChange() }));
            }
            box.replaceChildren(...kids);
        };
        render();
        return box;
    }

    function firstChoice(t) { return t.choices?.[0] || ''; }

    function newReference(t, root, full) {
        if (!full) return { rid: '-2' };
        if (!root.references || typeof root.references !== 'object') root.references = { version: '2', RefIds: [] };
        if (!Array.isArray(root.references.RefIds)) root.references.RefIds = [];
        const taken = new Set(root.references.RefIds.map(r => String(r.rid)));
        let rid;
        do {
            const b = new Uint32Array(2);
            crypto.getRandomValues(b);
            rid = ((BigInt(b[0] & 0x7fffffff) << 32n) | BigInt(b[1])).toString();
        } while (taken.has(rid) || rid === '0');
        root.references.RefIds.push({ rid, type: { ...S.catalog.refTypes[full] }, data: clone(S.catalog.defaults[full] || {}) });
        return { rid };
    }

    function findRef(root, v) {
        if (!v || v.rid === undefined || String(v.rid) === '-2') return null;
        return (root.references?.RefIds || []).find(r => String(r.rid) === String(v.rid)) || null;
    }

    function dropReference(root, v) {
        const ids = root.references?.RefIds;
        if (!Array.isArray(ids) || !v) return;
        const i = ids.findIndex(r => String(r.rid) === String(v.rid));
        if (i >= 0) ids.splice(i, 1);
    }

    // ---- Odin conditions: ShowIf / HideIf / EnableIf / DisableIf -----------------------------------------------
    function visible(fd, obj, cls) {
        if (fd.showIf) { const r = cond(fd.showIf, obj, cls); if (r === false) return false; }
        if (fd.hideIf) { const r = cond(fd.hideIf, obj, cls); if (r === true) return false; }
        return true;
    }
    function editable(fd, obj, cls) {
        if (fd.enableIf) { const r = cond(fd.enableIf, obj, cls); if (r === false) return false; }
        if (fd.disableIf) { const r = cond(fd.disableIf, obj, cls); if (r === true) return false; }
        return true;
    }

    // true / false, or null when the writer can't tell (then the field is shown)
    function cond(c, obj, cls) {
        try {
            let src = c.field.startsWith('@') ? c.field.slice(1) : c.field;
            if (c.value !== undefined) src = `${src} == ${c.value}`;
            const r = evaluate(src, obj, cls, 0);
            return typeof r === 'boolean' ? r : truthy(r);
        } catch { return null; }
    }

    function evaluate(src, obj, cls, depth) {
        if (depth > 6) throw new Error('too deep');
        const toks = src.match(/\(\s*int\s*\)|&&|\|\||==|!=|>=|<=|[<>!()]|[A-Za-z_][\w.]*|-?\d+(?:\.\d+)?[fFdD]?|"[^"]*"/g) || [];
        let i = 0;
        const peek = () => toks[i];
        const next = () => toks[i++];
        const primary = () => {
            const t = next();
            if (t === undefined) throw new Error('end');
            if (/^\(\s*int\s*\)$/.test(t)) return num(primary());
            if (t === '(') { const v = or(); if (next() !== ')') throw new Error(')'); return v; }
            if (t === '!') return !truthy(primary());
            if (t === 'true') return true;
            if (t === 'false') return false;
            if (t === 'null') return null;
            if (/^-?\d/.test(t)) return Number(t.replace(/[fFdD]$/, ''));
            if (t.startsWith('"')) return t.slice(1, -1);
            return ident(t);
        };
        const ident = name => {
            const plain = name.replace(/^this\./, '');
            const fd = cls.fields.find(f => f.name === plain);
            if (fd) {
                const v = Object.prototype.hasOwnProperty.call(obj, plain) ? obj[plain] : fieldDefault(cls, fd);
                if (fd.type.kind === 'bool') return truthy(v);
                if (['int', 'float', 'enum'].includes(fd.type.kind)) return Number(v);
                if (fd.type.kind === 'asset' || fd.type.kind === 'object') return v && v.guid && String(v.fileID) !== '0' ? v : null;
                if (fd.type.kind === 'list') return v;
                return v;
            }
            if (cls.props && cls.props[plain] !== undefined) return evaluate(cls.props[plain], obj, cls, depth + 1);
            const dot = plain.lastIndexOf('.');
            if (dot > 0) {
                const enumName = plain.slice(0, dot).split('.').pop();
                const member = plain.slice(dot + 1);
                const full = S.enumByName[enumName];
                const m = full && S.catalog.enums[full].values.find(([n]) => n === member);
                if (m) return m[1];
                if (member === 'Count' || member === 'Length') { const arr = ident(plain.slice(0, dot)); if (Array.isArray(arr)) return arr.length; }
            }
            throw new Error('unknown ' + name);
        };
        const cmp = () => {
            let a = primary();
            while (['==', '!=', '>=', '<=', '>', '<'].includes(peek())) {
                const op = next();
                const b = primary();
                const x = typeof a === 'boolean' || typeof b === 'boolean' ? [truthy(a), truthy(b)] : [num(a), num(b)];
                a = op === '==' ? x[0] === x[1] : op === '!=' ? x[0] !== x[1] : op === '>=' ? x[0] >= x[1] : op === '<=' ? x[0] <= x[1] : op === '>' ? x[0] > x[1] : x[0] < x[1];
            }
            return a;
        };
        const and = () => { let a = cmp(); while (peek() === '&&') { next(); const b = cmp(); a = truthy(a) && truthy(b); } return a; };
        const or = () => { let a = and(); while (peek() === '||') { next(); const b = and(); a = truthy(a) || truthy(b); } return a; };
        const v = or();
        if (i < toks.length) throw new Error('left over');
        return v;
    }

    // ---- pictures ----------------------------------------------------------------------------------------------
    async function loadSprites() {
        if (S.sprites) return S.sprites;
        if (!S.spritesLoading) {
            S.spritesLoading = api('/api/data/sprites').then(r => { S.bigSheets = r.sheets || []; return (S.sprites = r.items); })
                .finally(() => { S.spritesLoading = null; });
        }
        return S.spritesLoading;
    }
    // The sprites of a big sheet (an icon set): [guid, fileID, name, path, rect + size]
    function loadSheet(guid) {
        S.sheetCache = S.sheetCache || {};
        if (!S.sheetCache[guid]) {
            S.sheetCache[guid] = api('/api/data/sheet?guid=' + encodeURIComponent(guid))
                .then(r => r.sprites.map(([fid, name, rect]) => [guid, fid, name, r.path, r.size ? rect.concat(r.size) : rect]))
                .catch(e => { delete S.sheetCache[guid]; throw e; });
        }
        return S.sheetCache[guid];
    }
    async function resolveSprite(v) {
        if (!v || !v.guid) return null;
        await loadSprites();
        const hit = S.sprites.find(s => s[0] === v.guid && String(s[1]) === String(v.fileID)) || S.sprites.find(s => s[0] === v.guid && !s[4]);
        if (hit) return hit;
        if (S.bigSheets.some(x => x[0] === v.guid)) return (await loadSheet(v.guid)).find(s => String(s[1]) === String(v.fileID)) || null;
        return null;
    }

    const picOf = guid => picture ? picture(guid) : Promise.resolve(picUrl(guid));
    const sizes = new Map();
    function naturalSize(url) {           // [width, height] of a picture (a sheet whose size the helper couldn't read)
        if (!sizes.has(url)) sizes.set(url, new Promise(res => {
            const im = new Image();
            im.onload = () => res([im.naturalWidth, im.naturalHeight]);
            im.onerror = () => res(null);
            im.src = url;
        }));
        return sizes.get(url);
    }
    // fn() once el is on screen: the hosted page fetches a picture only when it is shown (long picker lists)
    const whenSeen = (() => {
        if (!picture) return (el, fn) => fn();
        const fns = new WeakMap();
        const io = new IntersectionObserver(es => {
            for (const e of es) {
                if (!e.isIntersecting) continue;
                io.unobserve(e.target);
                const fn = fns.get(e.target);
                fns.delete(e.target);
                if (fn) fn();
            }
        }, { rootMargin: '150px' });
        return (el, fn) => { fns.set(el, fn); io.observe(el); };
    })();

    // A sprite drawn at size px: the whole picture, or its piece of a sprite sheet
    function spriteThumb(v, size, sprite) {
        const box = h('span', { class: 'yw-thumb', style: `width:${size}px;height:${size}px` });
        const draw = async sp => {
            if (!sp) { box.classList.add('missing'); return; }
            const url = await picOf(sp[0]);
            if (!url) { box.classList.add('missing'); return; }
            let r = sp[4];
            if (!r) {
                box.replaceChildren(h('img', { src: url, loading: 'lazy', alt: '' }));
                return;
            }
            if (r.length < 6) {
                const wh = await naturalSize(url);
                if (!wh) { box.classList.add('missing'); return; }
                r = r.slice(0, 4).concat(wh);
            }
            const [x, y, w, hgt, W, H] = r;
            const k = size / Math.max(w, hgt);
            const inner = h('span', { class: 'yw-crop' });
            inner.style.cssText = `width:${w * k}px;height:${hgt * k}px;background-image:url("${url}");background-size:${W * k}px ${H * k}px;background-position:${-x * k}px ${-(H - y - hgt) * k}px`;
            box.replaceChildren(inner);
        };
        whenSeen(box, () => (sprite ? Promise.resolve(sprite) : resolveSprite(v)).then(draw).catch(() => box.classList.add('missing')));
        return box;
    }

    // Pictures: single sprites and small sheets in a list; the big icon sheets open as a grid
    function spritePicker(anchor, current, onPick) {
        const sheets = S.bigSheets.map(([guid, path, count]) => ({ value: 'sheet:' + guid, label: `${path.split('/').pop()}: ${count} sprites ▸`, sub: path.replace(/^Resources\/Art\//, ''), sheet: true }));
        const opts = S.sprites.map(s => ({ value: `${s[0]}:${s[1]}`, label: s[2], sub: s[3].replace(/^Resources\/Art\//, ''), sprite: s }));
        popup(anchor, sheets.concat(opts), { current, allowNone: true, thumbs: true, onPick: val => {
            if (val && val.startsWith('sheet:')) { const sh = S.bigSheets.find(x => x[0] === val.slice(6)); sheetPicker(anchor, sh, current, onPick); return; }
            onPick(val);
        } });
    }
    async function sheetPicker(anchor, sheet, current, onPick) {
        let sprites;
        try { sprites = await loadSheet(sheet[0]); } catch (e) { msg.textContent = e.message; msg.className = 'yw-dmsg err'; return; }
        const opts = sprites.map(s => ({ value: `${s[0]}:${s[1]}`, label: s[2], sprite: s }));
        popup(anchor, opts, { current, allowNone: true, grid: true, title: sheet[1].split('/').pop(), back: () => spritePicker(anchor, current, onPick), onPick });
    }

    // ---- the pick list -----------------------------------------------------------------------------------------
    function popup(anchor, options, { current, onPick, allowNone = false, thumbs = false, grid = false, title = '', back = null }) {
        closePopup();
        const q = h('input', { type: 'search', placeholder: `Search ${options.length}…` });
        const body = h('div', { class: 'yw-poplist' + (grid ? ' grid' : '') });
        const head = title || back ? h('div', { class: 'yw-row' },
            back ? h('button', { class: 'yw-link', onclick: () => back() }, '◂ all pictures') : null,
            h('span', { class: 'yw-sub', text: title })) : null;
        const box = h('div', { class: 'yw-popup' + (thumbs || grid ? ' thumbs' : '') }, head, q, body);
        let limit = grid ? 600 : thumbs ? 240 : 400;
        const render = () => {
            const s = q.value.trim().toLowerCase();
            const hits = options.filter(o => !s || `${o.label} ${o.sub || ''}`.toLowerCase().includes(s));
            const at = hits.findIndex(o => o.value === current);
            if (at >= limit) limit = at + 200;              // the current one is always in the list
            const shown = hits.slice(0, limit);
            const rows = [];
            if (allowNone && !s) rows.push(h('div', { class: 'yw-popitem none', title: 'None', onclick: () => { closePopup(); onPick(null); } }, grid ? '∅' : '(none)'));
            for (const o of shown) {
                const pick = () => { if (!o.sheet) closePopup(); onPick(o.value); };
                rows.push(grid
                    ? h('div', { class: 'yw-popitem tile' + (o.value === current ? ' on' : ''), title: o.label, onclick: pick }, spriteThumb(null, 40, o.sprite))
                    : h('div', { class: 'yw-popitem' + (o.value === current ? ' on' : ''), title: o.sub || o.label, onclick: pick },
                        thumbs && o.sprite ? spriteThumb(null, 48, o.sprite) : null,
                        h('span', { class: 'yw-poplabel', text: o.label }),
                        o.sub ? h('span', { class: 'yw-popsub', text: o.sub }) : null));
            }
            if (hits.length > shown.length) {
                rows.push(h('div', { class: 'yw-sub yw-popmore', style: 'padding:6px' }, `${hits.length - shown.length} more `,
                    h('button', { class: 'yw-link', onclick: () => { limit += grid ? 1200 : 400; render(); } }, 'show more')));
            }
            if (!hits.length) rows.push(h('div', { class: 'yw-sub', style: 'padding:6px', text: 'Nothing matches.' }));
            body.replaceChildren(...rows);
        };
        q.addEventListener('input', render);
        q.addEventListener('keydown', e => {
            if (e.key === 'Escape') closePopup();
            if (e.key === 'Enter') { const first = body.querySelector('.yw-popitem:not(.none)'); if (first) first.click(); }
        });
        render();
        (el.closest('.yw-root') || document.body).append(box);
        const r = anchor.getBoundingClientRect();
        const w = Math.min(grid ? 560 : thumbs ? 460 : 380, window.innerWidth - 16);      // (a phone: the screen's width)
        box.style.left = Math.max(8, Math.min(window.innerWidth - w - 8, r.left)) + 'px';
        const below = window.innerHeight - r.bottom;
        if (below > 320 || below > r.top) { box.style.top = (r.bottom + 4) + 'px'; box.style.maxHeight = (below - 16) + 'px'; }
        else { box.style.bottom = (window.innerHeight - r.top + 4) + 'px'; box.style.maxHeight = (r.top - 16) + 'px'; }
        box.style.width = w + 'px';
        q.focus();
        body.querySelector('.on')?.scrollIntoView({ block: 'nearest' });
        const outside = e => { if (!box.contains(e.target) && e.target !== anchor) closePopup(); };
        setTimeout(() => document.addEventListener('mousedown', outside), 0);
        S.popup = { box, outside };
    }
    function closePopup() {
        if (!S.popup) return;
        document.removeEventListener('mousedown', S.popup.outside);
        S.popup.box.remove();
        S.popup = null;
    }

    // ---- saving, reverting, new --------------------------------------------------------------------------------
    async function save() {
        const d = doc();
        if (!d || !isDirty(d) || d.saving) return;
        d.saving = true;
        btnSave.disabled = true;
        msg.className = 'yw-dmsg';
        msg.textContent = 'Saving…';
        try {
            const r = await api('/api/data/save', { method: 'POST', body: JSON.stringify({ path: d.path, values: d.values, hash: d.hash }) });
            d.hash = r.hash;
            d.snap = JSON.stringify(d.values);
            const a = S.catalog.assets[d.guid];
            const ti = typeInfo(d.type) || {};
            if (a) {
                if (ti.nameField) a.name = d.values[ti.nameField] || a.file;
                if (ti.idField) a.id = d.values[ti.idField] || '';
            }
            const n = r.changed?.length || 0;
            msg.textContent = n ? `Saved ${d.file} (${n} field${n === 1 ? '' : 's'}: ${r.changed.map(words).join(', ')}).${r.unity ? ' ' + r.unity : ''}` : `Nothing changed in ${d.file}.`;
            msg.className = 'yw-dmsg ok';
            renderList();
        } catch (e) {
            msg.textContent = e.message;
            msg.className = 'yw-dmsg err';
        } finally {
            d.saving = false;
            updateDirty();
        }
    }

    async function revert() {
        const d = doc();
        if (!d) return;
        if (isDirty(d) && !confirm(`Throw away your changes to ${d.file}?`)) return;
        delete S.docs[S.tab];
        await open(d.path);
    }

    function openNew() {
        const t = currentType();
        if (!t) return;
        const d = doc();
        newBox.style.display = '';
        newName.value = '';
        const root = commonFolder(assetsOf(t.type).map(a => folderOf(a.path))).replace(/^Assets\/Resources\/?/, '');
        const folders = [...new Set(assetsOf(t.type).map(a => folderOf(a.path).replace(/^Assets\/Resources\//, '')))].sort();
        folderList.replaceChildren(...folders.map(f => h('option', { value: f })));
        newFolder.value = d ? folderOf(d.path).replace(/^Assets\/Resources\//, '') : root;
        btnCopy.disabled = !d;
        btnCopy.textContent = d ? `Copy ${clip(title.textContent, 24)}` : 'Copy';
        newName.focus();
    }

    async function doCreate(copy) {
        const t = currentType();
        const d = doc();
        const name = newName.value.trim();
        if (!t || !name) { newName.focus(); return; }
        if (d && isDirty(d) && !confirm(`Leave ${d.file} without saving?`)) return;
        try {
            const r = await api('/api/data/new', { method: 'POST', body: JSON.stringify({ type: t.type, name, folder: newFolder.value.trim(), copy: copy && d ? d.path : '' }) });
            newBox.style.display = 'none';
            delete S.docs[S.tab];
            S.catalog = null;
            await load();
            await show(S.tab);
            await open(r.path, true);
            msg.textContent = `Made ${r.path.replace(/^Assets\/Resources\//, '')}.${r.unity ? ' ' + r.unity : ''}`;
            msg.className = 'yw-dmsg ok';
        } catch (e) {
            msg.textContent = e.message;
            msg.className = 'yw-dmsg err';
        }
    }

    // Jump to another asset (a Character's Class, a Power…), in its own tab
    async function openAsset(path, type) {
        const ti = typeInfo(type);
        if (!ti) return;
        const tab = ti.tab;
        const cur = S.docs[tab];
        if (cur && cur.path !== path && isDirty(cur) && !confirm(`Leave ${cur.file} without saving?`)) return;
        if (cur && cur.path !== path) delete S.docs[tab];
        if (tab === 'more') { store('dmore', type); moreSel.value = type; }
        store('dopen.' + tab + (tab === 'more' ? '.' + type : ''), path);
        goTab(tab);
    }

    // ---- small helpers -----------------------------------------------------------------------------------------
    function folderOf(path) { return path.slice(0, path.lastIndexOf('/')); }
    function commonFolder(folders) {
        if (!folders.length) return '';
        let parts = folders[0].split('/');
        for (const f of folders.slice(1)) {
            const p = f.split('/');
            let i = 0;
            while (i < parts.length && i < p.length && parts[i] === p[i]) i++;
            parts = parts.slice(0, i);
        }
        return parts.join('/');
    }
    function freshCopy(v) {
        // battle dialogue keys "Play once" on persistentId: a copied line set needs its own
        if (v && typeof v === 'object') {
            for (const k of Object.keys(v)) {
                if (k === 'persistentId' && typeof v[k] === 'string' && v[k]) v[k] = crypto.randomUUID().replace(/-/g, '');
                else freshCopy(v[k]);
            }
        }
        return v;
    }

    return {
        el,
        show,
        save,
        isDirty: anyDirty,
        reload,
    };
}

function truthy(v) {
    if (v === null || v === undefined) return false;
    if (typeof v === 'boolean') return v;
    if (typeof v === 'number') return v !== 0;
    if (typeof v === 'string') return v !== '' && v !== '0';
    if (Array.isArray(v)) return v.length > 0;
    if (typeof v === 'object') return !!v.guid && String(v.fileID) !== '0';
    return !!v;
}
function num(v) { return typeof v === 'boolean' ? (v ? 1 : 0) : Number(v); }
function clone(v) { return v === undefined ? v : JSON.parse(JSON.stringify(v)); }
function clip(s, n) { s = s.replace(/\s+/g, ' ').trim(); return s.length > n ? s.slice(0, n - 1) + '…' : s; }
function article(w) { return /^[aeiou]/i.test(w) ? `an ${w}` : `a ${w}`; }
export function words(name) {
    let n = String(name).replace(/^_+|_+$/g, '');
    if (n.startsWith('m_') && n.length > 2) n = n.slice(2);
    return n.replace(/(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])/g, ' ').replace(/_/g, ' ')
        .split(/\s+/).filter(Boolean).map(w => w[0].toUpperCase() + w.slice(1)).join(' ');
}
