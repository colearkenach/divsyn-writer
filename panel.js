// DivSyn Writer page (http://127.0.0.1:5056/), formerly the Yarn Writer. SillyTavern's wand menu opens it in its
// own tab. Scenes (Yarn drafts) plus the game's data tabs (data.js). All project work happens in the local helper
// (server.py); this file is only the interface.
import { createDataTabs } from './data.js?v=4df05a0340';     // (the hosted build fills in its version)

export const VERSION = '2.0.0';

// The writing aids for Yarn scenes (yarn_tools.js, shared with the B&S Writer). A helper started before they were added
// doesn't serve that file: the page then works as it did, without them.
let YT = null;
try { YT = await import('./yarn_tools.js?v=4df05a0340'); } catch { YT = null; }

const DATA_TABS = [['characters', 'Characters'], ['classes', 'Classes'], ['manifests', 'Manifests'], ['weapons', 'Weapons'],
    ['powers', 'Powers'], ['status', 'Status Effects'], ['notes', 'Notes'], ['battles', 'Battles'], ['more', 'More']];
const TABS = [['scenes', 'Scenes'], ...DATA_TABS, ['help', 'Help']];

const LENGTHS = [
    ['40-70', 'Short (40-70 lines)'],
    ['70-120', 'Medium (70-120 lines)'],
    ['120-180', 'Long (120-180 lines)'],
];

function h(tag, attrs = {}, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
        if (v === undefined || v === null || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
        else if (k === 'text') el.textContent = v;
        else el.setAttribute(k, v === true ? '' : v);
    }
    for (const c of children.flat()) {
        if (c === null || c === undefined || c === false) continue;
        el.append(c instanceof Node ? c : document.createTextNode(String(c)));
    }
    return el;
}

function store(key, value) {
    try {
        if (value === undefined) return localStorage.getItem('yw.' + key);
        if (value === null) localStorage.removeItem('yw.' + key);
        else localStorage.setItem('yw.' + key, value);
    } catch { /* storage may be unavailable */ }
    return null;
}

function splitArgs(text) {
    const out = [];
    const re = /"((?:\\.|[^"\\])*)"|(\S+)/g;
    let m;
    while ((m = re.exec(text))) out.push(m[1] !== undefined ? m[1] : m[2]);
    return out;
}

// hosted (Dec 2026): the GitHub Pages version (pages/hosted.js) passes { call, artUrl, picture, bar }: requests go to its
// worker, pictures come from GitHub, and generation, the Image tab and Unity are left out.
export function mount(root, { baseUrl = '', hosted = null } = {}) {
    if (!document.getElementById('yw-css')) {
        document.head.append(h('link', { id: 'yw-css', rel: 'stylesheet', href: `${baseUrl}/ui/panel.css?v=${VERSION}` }));
    }
    const state = {
        scenes: [], status: null, savedText: '', generating: false, problems: [],
        showNotes: store('showNotes') !== '0', characters: [], portraits: [], charSel: new Set(),
        charManual: false, showAllCards: store('allCards') === '1', lorebooks: [], loreSel: null,
        view: 'edit', jobPoll: null,
    };
    // A picture by the helper's URL for it; a project path as the hosted page shows it ("/project/YarnDrafts/..." -> "YarnDrafts/...").
    const artUrl = path => hosted ? hosted.artUrl(path) : baseUrl + path;
    const shortPath = p => hosted ? String(p || '').replace(/^\/project\//, '') : p;

    // ---- layout -------------------------------------------------------------
    const kPill = h('span', { class: 'yw-pill', title: 'KoboldCpp status' }, h('span', { class: 'yw-dot' }), h('span', { text: 'checking…' }));
    const offline = h('div', { class: 'yw-offline' },
        h('strong', { text: 'The DivSyn Writer helper is not running.' }),
        h('div', {}, 'Double-click ', h('code', { text: 'LocalAI\\tools\\yarn-writer\\Start Yarn Writer.bat' }), ', then press Retry.'),
        h('div', {}, h('button', { class: 'yw-btn', onclick: () => init() }, 'Retry')));

    // Scene
    const sceneSel = h('select', { 'aria-label': 'Scene' });
    const newFolder = h('input', { type: 'text', placeholder: 'Folder, e.g. Bonus Scenes (optional)', list: 'yw-folders' });
    const newTitle = h('input', { type: 'text', placeholder: 'Node title, e.g. Diner_With_Sam' });
    const folderList = h('datalist', { id: 'yw-folders' });
    const newBox = h('div', { class: 'yw-col', style: 'display:none' }, newFolder, newTitle, folderList);
    const sceneInfo = h('div', { class: 'yw-sub', style: 'font-size:12px' });

    // Brief + options
    const brief = h('textarea', { rows: 8, placeholder: 'What happens in this scene? Who is in it, where, the mood, how it ends. Characters and lore named here are pulled in automatically.' });
    const lengthSel = h('select', {}, LENGTHS.map(([v, t]) => h('option', { value: v, text: t })));
    lengthSel.value = store('length') || '70-120';
    // After the draft, each option of a choice menu gets its aftermath written in full (others react, push back).
    const branchSel = h('select', { title: 'After the draft, what follows each option of a choice is written in full: the others react to that choice and push back' },
        [['full', 'Choices: full aftermath (8-16 lines each)'], ['long', 'Choices: long aftermath (16-28 lines)'], ['short', 'Choices: as drafted (faster)']].map(([v, t]) => h('option', { value: v, text: t })));
    branchSel.value = store('branches') || 'full';
    branchSel.addEventListener('change', () => store('branches', branchSel.value));
    const temp = h('input', { type: 'number', min: '0', max: '2', step: '0.05', value: store('temp') || '0.8' });
    const keywords = h('input', { type: 'text', placeholder: 'Extra lore keywords (comma separated)' });
    const examplesBox = h('div', { class: 'yw-examples' });

    // Characters
    const charFilter = h('input', { type: 'text', placeholder: 'Filter characters…' });
    const charAllToggle = h('input', { type: 'checkbox' });
    charAllToggle.checked = state.showAllCards;
    const charList = h('div', { class: 'yw-checklist' });
    const charHint = h('div', { class: 'yw-sub', style: 'font-size:12px' });
    const charForm = h('div', { class: 'yw-col yw-charform', style: 'display:none' });

    // Lorebooks
    const loreList = h('div', { class: 'yw-checklist short' });

    const btnGen = h('button', { class: 'yw-btn primary', onclick: () => doGenerate() }, 'Generate');
    const btnStop = h('button', { class: 'yw-btn danger', onclick: () => api('/api/cancel', { method: 'POST', body: '{}' }).catch(() => {}), disabled: true }, 'Stop');
    const btnPrompt = h('button', { class: 'yw-btn', onclick: () => doPreviewPrompt(), title: 'Show the exact prompt that will be sent' }, 'Preview prompt');
    const log = h('div', { class: 'yw-log', 'aria-live': 'polite' });

    // Editor / preview
    const pathLabel = h('div', { class: 'yw-path yw-grow' });
    const dirtyLabel = h('span', { class: 'yw-dirty' });
    const tabEdit = h('button', { class: 'yw-tab active', onclick: () => setView('edit') }, 'Edit');
    const tabPreview = h('button', { class: 'yw-tab', onclick: () => setView('preview') }, 'Preview');
    const tabImage = h('button', { class: 'yw-tab', onclick: () => setView('image'), title: 'Make a picture of a moment of this scene (ComfyUI or KoboldCpp\'s image model)' }, 'Image');
    const editor = h('textarea', { class: 'yw-editor', spellcheck: 'false', placeholder: hosted ? 'Choose a scene, then write it here: Open scene loads the project\u2019s version, Open draft your saved draft; Load file\u2026 opens a .yarn file from your PC.' : 'The draft appears here as it is written. Or open a scene, a saved draft or a file from your PC.' });
    const preview = h('div', { class: 'yw-preview', style: 'display:none' });
    const imagePane = h('div', { class: 'yw-imgpane', style: 'display:none' });
    const fileInput = h('input', { type: 'file', accept: '.yarn,.txt', style: 'display:none' });
    const btnOpenDraft = h('button', { class: 'yw-btn', onclick: () => loadDraft(false), title: 'Load the saved draft from YarnDrafts' }, 'Open draft');
    const btnOpenScene = h('button', { class: 'yw-btn', onclick: () => loadProjectScene(), title: 'Load the real scene from the Unity project (read only; saving writes a copy to YarnDrafts)' }, 'Open scene');
    const btnLoadFile = h('button', { class: 'yw-btn', onclick: () => fileInput.click(), title: 'Load any .yarn file from your PC' }, 'Load file…');
    const btnCheck = h('button', { class: 'yw-btn', onclick: () => doCheck() }, 'Check');
    const btnSave = h('button', { class: 'yw-btn', onclick: () => doSave(), title: hosted ? 'Save the draft to YarnDrafts on your branch (Ctrl+S)' : 'Save to YarnDrafts (Ctrl+S)' }, 'Save');
    const btnPublish = h('button', { class: 'yw-btn primary', onclick: () => doPublish(), title: hosted ? 'Save the draft and write it into the project as Assets/Resources/Yarn/Yarn Scenes/<scene>.yarn on your branch, with #line tags' : 'Save the draft and write it into the project as Assets/Resources/Yarn/Yarn Scenes/<scene>.yarn (the current file is backed up first), with #line tags. If Unity is open, it imports it and reports Yarn Spinner errors here.' }, hosted ? 'Publish' : 'Publish to Unity');
    const btnFolder = h('button', { class: 'yw-btn', onclick: () => api('/api/open-folder', { method: 'POST', body: JSON.stringify({ path: target()?.path }) }).catch(e => addLog(e.message, 'err')), title: 'Open the YarnDrafts folder in Explorer' }, 'Open folder');
    const summary = h('div', { class: 'yw-summary yw-grow' });
    const notesToggle = h('input', { type: 'checkbox' });
    notesToggle.checked = state.showNotes;
    const problemsList = h('div', { class: 'yw-problems' });

    // ---- writing aids (Dec 2026): who is speaking and whether they are in the game, autocomplete, + Insert ----------
    // yarn_tools.js is shared with the B&S Writer; this is what it needs to know about this game (/api/scene-kit).
    const kit = { data: null, byId: new Map(), byName: new Map() };
    async function loadKit() {
        if (!YT) return;
        try { kit.data = await api('/api/scene-kit'); } catch (e) { addLog('The command list could not be read: ' + e.message, 'err'); return; }
        kit.byId.clear(); kit.byName.clear();
        for (const c of kit.data.characters) {
            const p = { id: c.id, name: c.name, speaker: c.speaker, emotions: c.emotions, tags: c.tags, badge: 'Character', cls: 'other', noStage: !c.art || c.id === 'MC',
                icon: c.art ? artUrl(`/api/portrait?name=${encodeURIComponent(c.id)}&emotion=Normal&tag=`) : '', detail: [c.id, c.art ? '' : 'no portraits'].filter(Boolean).join(' \u00b7 ') };
            kit.byId.set(c.id.toLowerCase(), p);
            for (const n of [c.id, c.name, c.name.split(' ')[0], c.speaker, ...c.aliases]) if (n && !kit.byName.has(n.toLowerCase())) kit.byName.set(n.toLowerCase(), p);
        }
        aids?.refresh();
        if (state.view === 'preview') renderPreview();
    }
    const person = id => kit.byId.get(String(id).toLowerCase()) || kit.byName.get(String(id).toLowerCase()) || null;
    const isMinor = label => (kit.data?.speakers || []).some(([s]) => s.toLowerCase() === label.toLowerCase());
    function whoIs(label, here) {
        const low = label.trim().toLowerCase(), p = kit.byName.get(low);
        if (p) return { person: p, how: here.some(id => person(id) === p) ? 'stage' : 'name' };
        const guesses = isMinor(label.trim()) ? [] : [...new Set([...kit.byName].filter(([n]) => low.length > 2 && (n.startsWith(low) || low.split(/\s+/).includes(n))).map(([, q]) => q))].slice(0, 2);
        return { person: null, how: 'none', guesses: guesses.map(q => ({ ...q, name: q.speaker || q.name })), known: isMinor(label.trim()) };
    }
    const names = (list, more = () => ({})) => (list || []).map(value => ({ value, ...more(value) }));
    const game = {
        indent: '    ',
        openSlots: true,
        searchHint: 'Find a command, e.g. portrait, flag, music\u2026',
        commands: () => kit.data?.commands || [],
        functions: () => kit.data?.functions || [],
        person,
        resolve: whoIs,
        speakers(here) {
            const on = new Set(here.map(person));
            return [...(kit.data?.characters || []).map(c => person(c.id)).map(p => ({ ...p, value: p.speaker || p.name, label: p.name, detail: p.detail + (on.has(p) ? ' \u00b7 on stage' : ''), rank: on.has(p) ? 0 : isMinor(p.speaker || p.name) ? 2 : 6 })),
                ...(kit.data?.speakers || []).filter(([s]) => !kit.byName.has(s.toLowerCase())).map(([s, n]) => ({ value: s, badge: 'not in the game', cls: 'none', detail: `${n} line${n === 1 ? '' : 's'} in other scenes`, rank: 7 }))];
        },
        stage(cmd, a, slots) {
            const s = String(a[0] || '').toLowerCase();
            if (cmd === 'show_portrait' && a.length > 1) slots.set(s, new Set([person(a[1])?.id || a[1]]));
            else if (cmd === 'hide_portrait') { if (s === 'all') slots.clear(); else slots.delete(s); }
            else if (['clear_portraits', 'set_scene', 'reset_stage'].includes(cmd)) slots.clear();
        },
        items(kind, ctx) {
            const d = kit.data;
            if (!d) return [];
            const slots = ctx.slots || new Map(), args = ctx.args || [];
            const inSlot = s => [...(slots.get(String(s || '').toLowerCase()) || [])].map(person).filter(Boolean);
            const shown = () => ctx.name === 'show_portrait' ? [person(args[1] || '')].filter(Boolean) : inSlot(args[0]);
            const file = v => ({ label: v.split('/').pop(), show: v.split('/').pop(), detail: v });
            if (kind === 'slot') {
                const all = [...new Set([...slots.keys(), ...d.slots, 'left', 'center', 'right'])].filter(s => s !== 'all');
                return [...all.map(s => ({ value: s, label: inSlot(s).map(p => p.name).join(' or ') || 'free', rank: slots.has(s) === (ctx.name !== 'show_portrait') ? 0 : 5 })), ...(ctx.name === 'hide_portrait' ? [{ value: 'all', label: 'everyone' }] : [])];
            }
            if (kind === 'character') return d.characters.map(c => person(c.id)).map(p => ({ ...p, value: p.id, label: p.name, show: p.name, rank: isMinor(p.speaker || p.name) ? 2 : 6 }));
            if (kind === 'speaker') return this.speakers(ctx.onStage || []);
            if (kind === 'emotion') { const who = shown(); return names(d.emotions, e => ({ detail: who.length ? who.some(p => p.emotions.includes(e)) ? 'has a picture' : 'no picture of it: shows the usual one' : '' })); }
            if (kind === 'tag') return [...new Set(shown().flatMap(p => Object.keys(p.tags)))].map(value => ({ value }));
            if (kind === 'option') return names(d.options[args[0]]);
            if (kind === 'background') return names(d.backgrounds, file);
            if (kind === 'music') return names(d.music, file);
            if (kind === 'sfx') return names(d.sfx, file);
            return names({ position: d.positions, layout: d.layouts, allegiance: d.allegiances, flag: d.flags, choice_key: d.choices, counter: d.counters, battle: d.battles, note: d.notes,
                place: d.places, tutorial: d.tutorials, condition: d.conditions, node: d.nodes }[kind]);
        },
        actions(c, tools) {
            const p = c.person;
            if (!p || !p.icon) return [];
            const show = side => ({ label: `Put on stage ${side}`, title: c.offStage ? `Adds the line above their first line without a portrait (line ${c.offLine})` : 'Adds the line after the cursor',
                run: () => { const line = `<<show_portrait ${side} ${/\s/.test(p.id) ? `"${p.id}"` : p.id} Normal>>`; if (c.offStage) tools.insertAbove(c.offLine, [line]); else tools.insertLines([line]); } });
            return ['left', 'center', 'right'].map(show);
        },
    };
    const btnInsert = h('button', { class: 'yw-btn', title: 'Add a command, a line or a condition on a new line: pick it, fill in its variables', onclick: () => { setView('edit'); aids.toggleInsert(); } }, '+ Insert');
    const aids = YT ? YT.attach(editor, game, { host: root, onInsertToggle: on => btnInsert.classList.toggle('primary', on) }) : null;

    const main = h('div', { class: 'yw-main' },
        hosted ? h('div', { class: 'yw-col yw-left' },
            h('div', { class: 'yw-card' }, h('div', { class: 'yw-label', text: 'Scene' }), sceneSel, newBox, sceneInfo),
            h('div', { class: 'yw-card' }, h('div', { class: 'yw-label', text: 'Log' }), log),
            h('div', { class: 'yw-card yw-sub', style: 'font-size:12.5px' },
                'Write the scene by hand: Check finds Yarn mistakes, Save keeps the draft in YarnDrafts, Publish writes it into the game\u2019s Yarn Scenes. Both go to your branch on GitHub (see Help).'))
        : h('div', { class: 'yw-col yw-left' },
            h('div', { class: 'yw-card' }, h('div', { class: 'yw-label', text: 'Scene' }), sceneSel, newBox, sceneInfo),
            h('div', { class: 'yw-card' },
                h('div', { class: 'yw-label', text: 'Brief' }), brief,
                h('div', { class: 'yw-row' }, btnGen, btnStop, h('span', { class: 'yw-spacer' }), btnPrompt)),
            h('div', { class: 'yw-card' }, h('div', { class: 'yw-label', text: 'Progress' }), log),
            h('div', { class: 'yw-card' },
                h('div', { class: 'yw-row' }, h('div', { class: 'yw-label yw-grow', text: 'Characters to reference' }),
                    h('button', { class: 'yw-link', onclick: () => resetCharsToAuto(), title: 'Tick the characters named in the brief' }, 'auto'),
                    h('button', { class: 'yw-link', onclick: () => openCharForm(null) }, '+ add')),
                charHint, charForm, charFilter, charList,
                h('label', { class: 'yw-row', style: 'font-size:12px' }, charAllToggle, 'show all SillyTavern cards')),
            h('div', { class: 'yw-card' }, h('div', { class: 'yw-label', text: 'Lorebooks' }), loreList),
            h('details', { class: 'yw-card' },
                h('summary', { text: 'Options' }),
                h('div', { class: 'yw-col' },
                    h('div', { class: 'yw-row' }, h('span', { class: 'yw-grow' }, lengthSel), h('label', { class: 'yw-row', title: 'Higher = more surprising, lower = safer' }, 'Temp', temp)),
                    branchSel,
                    keywords,
                    h('div', { class: 'yw-label', text: 'Example scenes shown to the model' }),
                    examplesBox))),
        h('div', { class: 'yw-col yw-right' },
            h('div', { class: 'yw-card grow' },
                h('div', { class: 'yw-row' }, tabEdit, tabPreview, hosted ? null : tabImage, aids ? btnInsert : null, pathLabel, dirtyLabel),
                aids?.strip, aids?.insertPanel, editor, aids?.status, preview, hosted ? null : imagePane, fileInput,
                h('div', { class: 'yw-row' }, btnOpenDraft, btnOpenScene, btnLoadFile, h('span', { class: 'yw-spacer' }), btnCheck, btnSave, btnPublish, hosted ? null : btnFolder)),
            h('div', { class: 'yw-card' },
                h('div', { class: 'yw-row' }, summary, h('label', { class: 'yw-row', style: 'font-size:12px' }, notesToggle, 'show notes')),
                problemsList)));

    // ---- tabs: Scenes, the data tabs, Help ------------------------------------------------------------------
    const data = createDataTabs({
        h, api: (path, opts) => api(path, opts), store: (k, v) => store(k, v),
        picUrl: guid => `${baseUrl}/api/data/picture?guid=${encodeURIComponent(guid)}`,
        picture: hosted ? guid => hosted.picture(`/api/data/picture?guid=${encodeURIComponent(guid)}`) : null,
        goTab: id => switchTab(id), hosted,
    });
    data.el.style.display = 'none';
    const helpView = h('div', { class: 'yw-help', style: 'display:none' }, helpText());
    const tabBtns = {};
    const tabBar = h('nav', { class: 'yw-tabs' }, TABS.map(([id, label]) => (tabBtns[id] = h('button', { class: 'yw-ttab', onclick: () => switchTab(id) }, label))));
    const views = h('div', { class: 'yw-views' }, main, data.el, helpView);

    function switchTab(id) {
        if (!tabBtns[id]) id = 'scenes';
        state.tab = id;
        store('tab', id);
        for (const [k, b] of Object.entries(tabBtns)) b.classList.toggle('on', k === id);
        main.style.display = id === 'scenes' ? '' : 'none';
        helpView.style.display = id === 'help' ? '' : 'none';
        const isData = DATA_TABS.some(([k]) => k === id);
        data.el.style.display = isData ? '' : 'none';
        if (isData && state.status) data.show(id);
    }

    function helpText() {
        const p = (...c) => h('p', {}, ...c);
        const b = t => h('b', { text: t });
        return h('div', { class: 'yw-helpbody' },
            h('h3', { text: 'DivSyn Writer' }),
            p('Writes and edits Divinity Syndrome: Yarn scenes on the ', b('Scenes'), ' tab, and the game\'s data (the ScriptableObject assets under ',
                h('code', { text: 'Assets/Resources' }), ') on the others.'),
            hosted ? [h('h4', { text: 'Saving on GitHub' }),
                p('Every ', b('Save'), ', ', b('Publish'), ' and ', b('+ New'), ' is a commit to your own branch, ', h('code', { text: 'writer/<your login>' }),
                    ' (shown at the top right; your first save makes it). Nothing reaches the game until Cole merges it: ', b('Send for review'),
                    ' opens a pull request for him, and later saves are added to it. GitHub keeps every earlier version in your branch\'s history.'),
                p('⋯ > ', b('Bring in main\u2019s latest changes'), ' merges Cole\'s newest work into your branch; ', b('Reload the project'),
                    ' reads it again. Not here: generating scenes, making pictures and Unity (the game loads your changes once Cole merges them).')] : null,
            h('h4', { text: 'Scenes' }),
            hosted ? p('Pick a scene (or ＋ New scene…) and write it by hand: ', b('Open scene'), ' loads the game\'s version, ', b('Open draft'), ' your saved draft, ',
                b('Load file…'), ' a .yarn file from your PC. ', b('Check'), ' finds Yarn mistakes (unknown commands, characters, nodes). ', b('Save'), ' keeps the draft in ',
                h('code', { text: 'YarnDrafts' }), '; ', b('Publish'), ' writes it into ', h('code', { text: 'Assets/Resources/Yarn/Yarn Scenes' }), ' with #line tags. ',
                b('Preview'), ' shows it with the game\'s pictures.')
            : p('Pick a scene, write a brief, Generate (KoboldCpp writes the draft), then edit it, Check, Save (to ', h('code', { text: 'YarnDrafts' }),
                ') and Publish to Unity (writes the real .yarn file, with #line tags; the old one is backed up first).'),
            YT ? [h('h4', { text: 'Writing a scene by hand' }),
                p('The row above the text lists ', b('who is in the scene'), ', marked Character or not in the game; click someone to write a line for them or put them on the stage. The line under the text says who speaks on the cursor\u2019s line and who is on the stage there.'),
                p(b('+ Insert'), ': pick a command (show_portrait, set_flag, play_bgm\u2026), a line, an option or a condition, fill in its variables, and it goes on a new line under the cursor. The commands come from the game\u2019s scripts. With the cursor on a command, Change\u2026 under the text opens it in the same form.'),
                p('Suggestions come up as you type a name at the start of a line, a command after ', h('code', { text: '<<' }), ', or a character, expression, background, flag\u2026 in one: Tab or Enter takes the marked one (a name only with Tab), Esc closes the list, Ctrl+Space opens it. ',
                    'Tab and Shift+Tab indent lines (Esc, then Tab, leaves the box), Ctrl+/ turns them into comments, Alt+\u2191 and Alt+\u2193 move them.')] : null,
            h('h4', { text: 'Characters, Classes, Manifests, Weapons, Powers, Status Effects, Notes, Battles, More' }),
            p('Each tab lists the assets of that kind, by folder. Click one to edit it. The form is built from the game\'s scripts, so it shows the same fields as Unity\'s Inspector, with the same names, tooltips (hover ⓘ), groups and show/hide rules. ',
                b('More'), ' holds the rest: Cases, Tutorial Pages, Story Flags, AI Profiles, Cell Types, Combat Config and Music Settings.'),
            hosted ? p(b('Save'), ' (or Ctrl+S) writes only the fields you changed into the .asset file; the rest of the file stays exactly as Unity wrote it.')
            : p(b('Save'), ' (or Ctrl+S) writes only the fields you changed into the .asset file; the rest of the file stays exactly as Unity wrote it. The previous file is copied to ',
                h('code', { text: 'YarnDrafts/.history/project/' }), ' first. If Unity is open it loads the change right away (or when you switch to it).'),
            hosted ? null : p('If the file changed since you opened it (you saved it in Unity), saving stops and asks you to reload, so nothing of Unity\'s is overwritten.'),
            p(b('+ New'), ' makes a new asset: blank (the script\'s defaults) or a copy of the open one. Characters, Powers, Manifests, Weapons and Notes get the next free ID (U…, P…, M…, W…, Note…), as Unity would give them. A copy gets fresh battle-dialogue keys.'),
            p('Fields marked ', h('span', { class: 'yw-fnew', text: 'new' }), ' are in the script but not in the file yet (Unity adds them the next time it saves the asset); they show the default. Pickers list Yarn nodes, story keys, scenes, characters, notes, battles, music, sprites, prefabs and other assets; text pickers still accept anything you type.'),
            p('Some fields can only be edited in Unity (curves, gradients and a few object types); the form says so. Renaming or moving an asset is done in Unity too.'),
            p('↻ rescan reads the project again, for example after you added assets in Unity.'));
    }

    root.classList.add('yw-root');
    root.replaceChildren(
        h('div', { class: 'yw-header' },
            h('h2', { class: 'yw-brand', text: 'DivSyn Writer' }), tabBar,
            h('span', { class: 'yw-spacer' }), hosted ? hosted.bar : kPill),
        offline, views);

    // ---- helpers ------------------------------------------------------------
    // Opened through SillyTavern (baseUrl set): its server wants a CSRF token on POSTs.
    let csrfToken = null;
    async function stHeaders() {
        if (!baseUrl) return {};
        if (!csrfToken) {
            try { csrfToken = (await (await fetch('/csrf-token')).json()).token; } catch { /* not behind SillyTavern */ }
        }
        return csrfToken ? { 'X-CSRF-Token': csrfToken } : {};
    }

    async function api(path, opts = {}) {
        if (hosted) return hosted.call(path, opts.body ? JSON.parse(opts.body) : undefined);
        const res = await fetch(baseUrl + path, { headers: { 'Content-Type': 'application/json', ...(await stHeaders()) }, ...opts });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.error || `${res.status} ${res.statusText}`);
        return data;
    }

    function addLog(msg, cls = '') {
        log.append(h('div', { class: cls, text: msg }));
        log.scrollTop = log.scrollHeight;
    }

    function isDirty() { return editor.value !== state.savedText; }
    function updateDirty() {
        aids?.refresh(true);
        dirtyLabel.textContent = isDirty() ? '● unsaved' : '';
        const t = target();
        if (!t) return;
        clearTimeout(updateDirty.timer);
        updateDirty.timer = setTimeout(() => {
            if (isDirty() && editor.value.trim()) store('buf.' + t.path, JSON.stringify({ text: editor.value, ts: Date.now() }));
            else store('buf.' + t.path, null);
        }, 600);
    }

    function setGenerating(on) {
        state.generating = on;
        for (const b of [btnGen, btnSave, btnCheck, btnPublish, btnOpenDraft, btnOpenScene, btnLoadFile]) b.disabled = on;
        btnStop.disabled = !on;
        sceneSel.disabled = on;
        editor.readOnly = on;
        btnInsert.disabled = on;
    }

    function target() {
        if (sceneSel.value === '__new__') {
            const title = newTitle.value.trim().replace(/\W+/g, '_');
            const folder = newFolder.value.trim().replace(/^\/+|\/+$/g, '');
            if (!title) return null;
            return { path: folder ? `${folder}/${title}` : title, title };
        }
        return sceneSel.value ? { path: sceneSel.value, title: null } : null;
    }
    function currentScene() { return state.scenes.find(x => x.path === sceneSel.value); }
    function briefKey() { const t = target(); return t ? 'brief.' + t.path : null; }

    function setView(v) {
        state.view = v;
        tabEdit.classList.toggle('active', v === 'edit');
        tabPreview.classList.toggle('active', v === 'preview');
        tabImage.classList.toggle('active', v === 'image');
        editor.style.display = v === 'edit' ? '' : 'none';
        preview.style.display = v === 'preview' ? '' : 'none';
        imagePane.style.display = v === 'image' ? '' : 'none';
        if (aids) { aids.strip.style.display = v === 'image' ? 'none' : ''; aids.status.style.display = v === 'edit' ? '' : 'none'; if (v !== 'edit') aids.toggleInsert(false); }
        if (v === 'preview') renderPreview();
        if (v === 'image') images.show();
    }

    // The line the cursor is on (or the line clicked in Preview): the moment the Image tab pictures.
    function caretLine() { return editor.value.slice(0, editor.selectionStart).split('\n').length; }
    for (const ev of ['click', 'keyup', 'select']) editor.addEventListener(ev, () => { state.pickLine = caretLine(); });

    // ---- status / scenes ----------------------------------------------------------
    async function refreshStatus() {
        try {
            const st = await api('/api/status');
            offline.style.display = 'none';
            const first = !state.status;
            views.style.display = '';
            state.status = st;
            if (first) switchTab(state.tab || store('tab') || 'scenes');
            const k = st.kobold;
            kPill.firstChild.className = 'yw-dot ' + (st.busy ? 'busy' : k.up ? 'up' : 'down');
            kPill.lastChild.textContent = k.up ? `${k.model.replace(/^koboldcpp\//, '')} · ${k.ctx} ctx${st.busy ? ' · writing' : ''}` : 'KoboldCpp offline';
            kPill.title = k.up ? `KoboldCpp ${k.version} at ${k.url}` : `KoboldCpp not reachable at ${k.url}: ${k.error}`;
            return st;
        } catch {
            offline.style.display = 'flex';
            views.style.display = 'none';
            state.status = null;
            kPill.firstChild.className = 'yw-dot down';
            kPill.lastChild.textContent = 'helper offline';
            return null;
        }
    }

    async function loadScenes(keep) {
        const { scenes } = await api('/api/scenes');
        state.scenes = scenes;
        const prev = keep ?? sceneSel.value;
        const groups = new Map();
        for (const s of scenes) {
            const i = s.path.lastIndexOf('/');
            const folder = i < 0 ? '(top level)' : s.path.slice(0, i);
            if (!groups.has(folder)) groups.set(folder, []);
            groups.get(folder).push(s);
        }
        const opts = [h('option', { value: '', text: '— choose a scene —' })];
        for (const [folder, list] of groups) {
            opts.push(h('optgroup', { label: folder }, list.map(s => {
                const name = s.path.split('/').pop();
                const bits = [s.new ? 'new' : s.empty ? 'empty stub' : `written, ${s.lines} lines`];
                if (s.draft) bits.push('draft');
                return h('option', { value: s.path, text: `${name}  ·  ${bits.join(' · ')}` });
            })));
        }
        opts.push(h('option', { value: '__new__', text: '＋ New scene…' }));
        sceneSel.replaceChildren(...opts);
        folderList.replaceChildren(...[...groups.keys()].filter(f => f !== '(top level)').map(f => h('option', { value: f })));
        if (prev && [...sceneSel.options].some(o => o.value === prev)) sceneSel.value = prev;
    }

    function renderExamples(st) {
        const chosen = JSON.parse(store('examples') || 'null') || st.examples_default;
        examplesBox.replaceChildren(...st.written_scenes.map(p => {
            const cb = h('input', { type: 'checkbox', value: p });
            cb.checked = chosen.includes(p);
            cb.addEventListener('change', () => store('examples', JSON.stringify(selectedExamples())));
            return h('label', {}, cb, p);
        }));
    }
    function selectedExamples() { return [...examplesBox.querySelectorAll('input:checked')].map(i => i.value); }

    function describeScene() {
        const s = currentScene();
        const t = target();
        pathLabel.textContent = t ? `YarnDrafts/${t.path}.yarn` : '';
        btnOpenScene.disabled = state.generating || !s || s.new || s.empty;
        if (sceneSel.value === '__new__') sceneInfo.textContent = 'A new scene. The draft is saved under YarnDrafts; add a matching .yarn to the project when you are happy with it.';
        else if (!s) sceneInfo.textContent = '';
        else if (s.new) sceneInfo.textContent = 'A draft that has no stub in the project yet.';
        else if (s.empty) sceneInfo.textContent = 'Empty stub in the project. The draft goes to YarnDrafts; the stub itself is never changed.';
        else sceneInfo.textContent = `Already written in the project (${s.lines} lines). "Open scene" loads it for editing; saving writes a copy to YarnDrafts and the project file is never changed.`;
    }

    // ---- loading text -----------------------------------------------------------
    function offerBuffer(t, diskText) {
        const raw = store('buf.' + t.path);
        if (!raw) return false;
        try {
            const b = JSON.parse(raw);
            if (b.text && b.text !== diskText && confirm(`You have unsaved edits for ${t.path} from ${new Date(b.ts).toLocaleString()}. Restore them?`)) {
                editor.value = b.text;
                addLog('Restored your unsaved edits (not saved yet).');
                return true;
            }
        } catch { /* ignore */ }
        store('buf.' + t.path, null);
        return false;
    }

    async function loadDraft(silent) {
        const t = target();
        describeScene();
        if (!t) { editor.value = ''; state.savedText = ''; updateDirty(); showProblems(null); renderPreview(); return; }
        if (!silent && isDirty() && !confirm('Discard unsaved changes in the editor?')) return;
        try {
            const d = await api('/api/draft?path=' + encodeURIComponent(t.path));
            editor.value = d.text;
            state.savedText = d.text;
            showProblems(d.exists ? d.problems : null);
            if (!silent && !d.exists) addLog(`No saved draft for ${t.path} yet.`);
            if (offerBuffer(t, d.text)) doCheck();
        } catch (e) { addLog(e.message, 'err'); }
        updateDirty();
        renderPreview();
    }

    async function loadProjectScene() {
        const t = target();
        if (!t) return;
        if (isDirty() && !confirm('Replace the editor contents with the project scene? Unsaved changes are lost.')) return;
        try {
            const d = await api('/api/scene?path=' + encodeURIComponent(t.path));
            if (!d.exists) { addLog('That scene is not in the project.', 'err'); return; }
            editor.value = d.text;
            updateDirty();
            addLog(hosted ? `Loaded the project scene ${shortPath(d.file)}. Save keeps your copy in YarnDrafts/${t.path}.yarn; Publish writes it back into the game.`
                : `Loaded the project scene ${d.file}. Saving writes a copy to YarnDrafts/${t.path}.yarn; the project file is never changed.`);
            await doCheck();
            renderPreview();
        } catch (e) { addLog(e.message, 'err'); }
    }

    fileInput.addEventListener('change', async () => {
        const f = fileInput.files?.[0];
        fileInput.value = '';
        if (!f) return;
        if (isDirty() && !confirm(`Replace the editor contents with ${f.name}? Unsaved changes are lost.`)) return;
        const text = (await f.text()).replace(/^\uFEFF/, '').replace(/\r\n/g, '\n');
        const title = (text.match(/^title:\s*(\S+)/m) || [])[1];
        if (!target() && title) {
            const scene = state.scenes.find(s => s.titles.includes(title)) || state.scenes.find(s => s.path.split('/').pop() === title);
            if (scene) sceneSel.value = scene.path;
            else { sceneSel.value = '__new__'; newBox.style.display = 'flex'; newTitle.value = title; }
            describeScene();
        }
        editor.value = text;
        updateDirty();
        addLog(`Loaded ${f.name}.` + (target() ? ` Save writes it to YarnDrafts/${target().path}.yarn.` : ' Choose a scene to save it under.'));
        await doCheck();
        renderPreview();
    });

    // ---- characters and lorebooks -------------------------------------------------
    async function loadCharacters() {
        const text = [brief.value, target()?.path || '', keywords.value].join(' ');
        const r = await api('/api/characters?text=' + encodeURIComponent(text));
        state.characters = r.characters;
        state.portraits = r.portraits;
        const saved = JSON.parse(store('chars.' + (target()?.path || '')) || 'null');
        if (saved) { state.charSel = new Set(saved); state.charManual = true; }
        else if (!state.charManual) state.charSel = new Set(r.suggested);
        renderCharacters();
    }

    let suggestTimer = null;
    function scheduleSuggest() {
        if (state.charManual) return;
        clearTimeout(suggestTimer);
        suggestTimer = setTimeout(async () => {
            const text = [brief.value, target()?.path || '', keywords.value].join(' ');
            try {
                const r = await api('/api/characters?text=' + encodeURIComponent(text));
                state.characters = r.characters;
                if (!state.charManual) state.charSel = new Set(r.suggested);
                renderCharacters();
            } catch { /* helper offline */ }
        }, 700);
    }

    function resetCharsToAuto() {
        state.charManual = false;
        store('chars.' + (target()?.path || ''), null);
        scheduleSuggest();
        addLog('Characters follow the brief again.');
    }

    function renderCharacters() {
        const f = charFilter.value.trim().toLowerCase();
        const visible = state.characters.filter(c => {
            if (state.charSel.has(c.id)) return true;
            if (f && !c.name.toLowerCase().includes(f)) return false;
            if (c.source === 'card' && !state.showAllCards && !c.portrait && !c.tags.includes('Divinity Syndrome')) return false;
            return true;
        }).sort((a, b) => (state.charSel.has(b.id) - state.charSel.has(a.id)) || a.name.localeCompare(b.name));
        charList.replaceChildren(...visible.map(c => {
            const cb = h('input', { type: 'checkbox' });
            cb.checked = state.charSel.has(c.id);
            cb.addEventListener('change', () => {
                if (cb.checked) state.charSel.add(c.id); else state.charSel.delete(c.id);
                state.charManual = true;
                store('chars.' + (target()?.path || ''), JSON.stringify([...state.charSel]));
                renderCharacters();
            });
            const src = { card: 'card', game: 'game', custom: 'custom' }[c.source];
            const row = h('label', { class: 'yw-checkrow', title: c.description.slice(0, 400) },
                cb, h('span', { class: 'yw-grow', text: c.name }),
                c.speaker ? h('span', { class: 'yw-tag', text: c.speaker }) : null,
                h('span', { class: `yw-tag src-${src}`, text: src }));
            if (c.source === 'custom') {
                row.append(h('button', { class: 'yw-link', onclick: e => { e.preventDefault(); openCharForm(c); } }, 'edit'));
            }
            return row;
        }));
        const n = state.charSel.size;
        charHint.textContent = (n ? `${n} selected` : 'None selected') + (state.charManual ? ' (your choice)' : ' (from the brief)') + '. Ticked characters are described to the model.';
    }

    function customList() {
        return state.characters.filter(c => c.source === 'custom').map(c => ({ name: c.name, speaker: c.speaker, portrait: c.portrait, description: c.description }));
    }

    function openCharForm(existing) {
        const name = h('input', { type: 'text', placeholder: 'Name, e.g. Officer Danvers', value: existing?.name || '' });
        const speaker = h('input', { type: 'text', placeholder: 'Speaker label in Yarn, e.g. Danvers', value: existing?.speaker || '' });
        const portrait = h('select', {}, h('option', { value: '', text: 'No portrait in the game yet' }),
            state.portraits.map(p => h('option', { value: p, text: `Portrait: ${p}` })));
        portrait.value = existing?.portrait || '';
        const desc = h('textarea', { rows: 6, placeholder: 'Who they are, how they look and talk, how they relate to MC…' });
        desc.value = existing?.description || '';
        const save = async () => {
            if (!name.value.trim()) { name.focus(); return; }
            const list = customList().filter(c => c.name !== existing?.name);
            list.push({ name: name.value.trim(), speaker: speaker.value.trim(), portrait: portrait.value, description: desc.value.trim() });
            await saveCustom(list, `custom:${name.value.trim()}`);
        };
        const remove = async () => {
            if (!confirm(`Remove ${existing.name}?`)) return;
            state.charSel.delete(existing.id);
            await saveCustom(customList().filter(c => c.name !== existing.name));
        };
        charForm.replaceChildren(
            h('div', { class: 'yw-label', text: existing ? `Edit ${existing.name}` : 'New character (no card needed)' }),
            name, speaker, portrait, desc,
            h('div', { class: 'yw-row' },
                h('button', { class: 'yw-btn primary', onclick: save }, 'Save'),
                h('button', { class: 'yw-btn', onclick: () => { charForm.style.display = 'none'; } }, 'Cancel'),
                existing ? h('button', { class: 'yw-btn danger', onclick: remove }, 'Remove') : null));
        charForm.style.display = 'flex';
        name.focus();
    }

    async function saveCustom(list, selectId) {
        try {
            const r = await api('/api/characters/custom', { method: 'POST', body: JSON.stringify({ characters: list, text: brief.value }) });
            state.characters = r.characters;
            if (selectId) { state.charSel.add(selectId); state.charManual = true; store('chars.' + (target()?.path || ''), JSON.stringify([...state.charSel])); }
            charForm.style.display = 'none';
            renderCharacters();
            addLog('Saved your characters (tools/yarn-writer/characters.json).', 'ok');
        } catch (e) { addLog(e.message, 'err'); }
    }

    async function loadLorebooks() {
        const { lorebooks } = await api('/api/lorebooks');
        state.lorebooks = lorebooks;
        const saved = JSON.parse(store('lorebooks') || 'null');
        state.loreSel = new Set(saved || lorebooks.filter(l => l.default).map(l => l.id));
        loreList.replaceChildren(...lorebooks.map(l => {
            const cb = h('input', { type: 'checkbox' });
            cb.checked = state.loreSel.has(l.id);
            cb.addEventListener('change', () => {
                if (cb.checked) state.loreSel.add(l.id); else state.loreSel.delete(l.id);
                store('lorebooks', JSON.stringify([...state.loreSel]));
            });
            return h('label', { class: 'yw-checkrow', title: l.id }, cb, h('span', { class: 'yw-grow', text: l.name }), h('span', { class: 'yw-tag', text: l.source === 'SillyTavern' ? 'ST' : 'folder' }));
        }));
    }

    function requestBody(t) {
        return {
            path: t?.path, title: t?.title, brief: brief.value, lines: lengthSel.value,
            temperature: parseFloat(temp.value) || undefined, keywords: keywords.value, examples: selectedExamples(),
            characters: [...state.charSel], lorebooks: state.loreSel ? [...state.loreSel] : undefined,
            branches: branchSel.value,
        };
    }

    // ---- checker results ------------------------------------------------------
    function showProblems(list) {
        state.problems = list || [];
        if (list === null) {
            summary.replaceChildren(h('span', { text: 'No draft yet.' }));
            problemsList.replaceChildren();
            return;
        }
        const n = s => state.problems.filter(p => p.severity === s).length;
        const e = n('error'), w = n('warning'), notes = n('note');
        summary.replaceChildren(
            e || w ? h('span', {}, h('span', { class: e ? 'error' : '', text: `${e} error(s)` }), ', ', h('span', { class: w ? 'warning' : '', text: `${w} warning(s)` }), `, ${notes} note(s)`)
                : h('span', { class: 'clean', text: `Checker: clean${notes ? ` (${notes} note(s))` : ''}` }));
        problemsList.replaceChildren(...state.problems
            .filter(p => state.showNotes || p.severity !== 'note')
            .map(p => h('button', { class: 'yw-problem', onclick: () => gotoLine(p.line), title: p.code },
                h('span', { class: `yw-sev ${p.severity}`, text: p.severity }),
                h('span', { class: 'yw-ln', text: `L${p.line}` }),
                h('span', { text: p.message }))));
        if (state.view === 'preview') renderPreview();
    }

    function gotoLine(n) {
        setView('edit');
        const lines = editor.value.split('\n');
        let start = 0;
        for (let i = 0; i < n - 1 && i < lines.length; i++) start += lines[i].length + 1;
        const end = start + (lines[n - 1] || '').length;
        editor.focus();
        editor.setSelectionRange(start, end);
        const lh = parseFloat(getComputedStyle(editor).lineHeight) || 19;
        editor.scrollTop = Math.max(0, (n - 1) * lh - editor.clientHeight / 3);
    }

    // ---- preview ---------------------------------------------------------------
    function renderPreview() {
        if (state.view !== 'preview') return;
        const text = editor.value;
        if (!text.trim()) { preview.replaceChildren(h('div', { class: 'yw-sub', text: 'Nothing to preview yet.' })); return; }
        const byLine = new Map();
        for (const p of state.problems) {
            const prev = byLine.get(p.line);
            if (!prev || ['error', 'warning', 'note'].indexOf(p.severity) < ['error', 'warning', 'note'].indexOf(prev.severity)) byLine.set(p.line, p);
        }
        const speakerToPortrait = new Map();
        for (const c of state.characters) if (c.speaker && c.portrait) speakerToPortrait.set(c.speaker.toLowerCase(), c.portrait);
        const slots = new Map();
        const portraitUrl = (name, emotion, tag) => artUrl(`/api/portrait?name=${encodeURIComponent(name)}&emotion=${encodeURIComponent(emotion || 'Normal')}&tag=${encodeURIComponent(tag || '')}`);
        const out = [];
        let inBody = false;
        text.split('\n').forEach((raw, i) => {
            const ln = i + 1;
            const s = raw.replace(/\s+#line:\w+/g, '').trim();
            const depth = Math.floor((raw.length - raw.trimStart().length) / 4);
            let el = null;
            if (!inBody) {
                if (s === '---') inBody = true;
                const m = s.match(/^title:\s*(\S+)/);
                if (m) el = h('h3', { class: 'yw-pv-title', text: m[1] });
            } else if (!s || s.startsWith('//')) {
                return;
            } else if (s.startsWith('===')) {
                el = h('div', { class: 'yw-pv-end', text: 'End of scene' });
                inBody = false;
            } else if (s.startsWith('<<')) {
                const m = s.match(/^<<\s*(\w+)\s*(.*?)>>/);
                const cmd = m ? m[1] : '';
                const a = m ? splitArgs(m[2]) : [];
                if (['set_scene', 'set_background', 'crossfade_background'].includes(cmd) && a[0]) {
                    if (cmd === 'set_scene') slots.clear();
                    el = h('div', { class: 'yw-pv-bg' },
                        h('img', { loading: 'lazy', src: artUrl(`/api/asset?path=${encodeURIComponent(a[0])}`), alt: '', onerror: e => { e.target.style.display = 'none'; } }),
                        h('span', { text: `${cmd === 'set_scene' ? 'Scene' : 'Background'}: ${a[0].split('/').pop()}` }));
                } else if (cmd === 'show_portrait' && a.length >= 2) {
                    slots.set(a[0].toLowerCase(), { name: a[1], emotion: a[2] || 'Normal', tag: a[5] || '' });
                    el = h('div', { class: 'yw-pv-stage' },
                        h('img', { loading: 'lazy', class: 'yw-pv-face', src: portraitUrl(a[1], a[2], a[5]), alt: '', onerror: e => { e.target.style.display = 'none'; } }),
                        h('span', { text: `${a[1]} appears (${a[0]}${a[2] ? ', ' + a[2] : ''}${a[5] ? ', ' + a[5] : ''})` }));
                } else if (cmd === 'set_portrait_emotion' && a.length >= 2) {
                    const slot = slots.get(a[0].toLowerCase());
                    if (slot) slot.emotion = a[1];
                    el = h('div', { class: 'yw-pv-stage small' },
                        slot ? h('img', { loading: 'lazy', class: 'yw-pv-face', src: portraitUrl(slot.name, a[1], slot.tag), alt: '', onerror: e => { e.target.style.display = 'none'; } }) : null,
                        h('span', { text: `${slot ? slot.name : a[0]} → ${a[1]}` }));
                } else if (cmd === 'hide_portrait' && a[0]) {
                    const slot = slots.get(a[0].toLowerCase());
                    if (a[0].toLowerCase() === 'all') slots.clear(); else slots.delete(a[0].toLowerCase());
                    el = h('div', { class: 'yw-pv-stage small' }, h('span', { text: a[0].toLowerCase() === 'all' ? 'Everyone leaves the stage' : `${slot ? slot.name : a[0]} leaves` }));
                } else {
                    el = h('div', { class: 'yw-pv-cmd', text: s });
                }
            } else if (s.startsWith('->')) {
                el = h('div', { class: 'yw-pv-choice', text: '▸ ' + s.slice(2).replace(/\s#\S+/g, '').trim() });
            } else {
                const m = s.match(/^([^:"<>#[\]{}]{1,40}?):\s*(.*)$/);
                if (m) {
                    const asset = speakerToPortrait.get(m[1].trim().toLowerCase());
                    const slot = asset ? [...slots.values()].find(x => x.name.toLowerCase() === asset.toLowerCase()) : null;
                    el = h('div', { class: 'yw-pv-say' },
                        slot ? h('img', { loading: 'lazy', class: 'yw-pv-face tiny', src: portraitUrl(slot.name, slot.emotion, slot.tag), alt: '', onerror: e => { e.target.style.display = 'none'; } }) : null,
                        h('div', {}, h('div', { class: 'yw-pv-name' }, m[1].trim(), ' ', !kit.data ? null : kit.byName.has(m[1].trim().toLowerCase()) ? h('span', { class: 'yt-badge other', text: 'Character' }) : h('span', { class: 'yt-badge none', text: 'not in the game' })), h('div', { text: m[2] })));
                } else {
                    el = h('div', { class: 'yw-pv-narr', text: s });
                }
            }
            if (!el) return;
            el.dataset.line = ln;
            el.style.marginLeft = `${depth * 18}px`;
            const p = byLine.get(ln);
            if (p) { el.classList.add('yw-pv-' + p.severity); el.title = `L${ln} ${p.severity}: ${p.message}`; }
            el.addEventListener('dblclick', () => gotoLine(ln));
            el.addEventListener('click', () => {
                state.pickLine = ln;
                for (const x of preview.querySelectorAll('.yw-pv-picked')) x.classList.remove('yw-pv-picked');
                el.classList.add('yw-pv-picked');
            });
            if (ln === state.pickLine) el.classList.add('yw-pv-picked');
            out.push(el);
        });
        preview.replaceChildren(h('div', { class: 'yw-sub', style: 'font-size:12px', text: hosted ? 'Double-click a line to edit it. Lines the checker flagged are outlined.' : 'Double-click a line to edit it. Click a line to pick it as the moment for the Image tab. Lines the checker flagged are outlined.' }), ...out);
    }

    // ---- actions --------------------------------------------------------------
    async function doGenerate() {
        const t = target();
        if (!t) { addLog('Choose a scene (or give the new scene a title) first.', 'err'); return; }
        if (isDirty() && editor.value.trim() && !confirm('The editor has unsaved changes. Generate a new draft anyway? (Your unsaved text is kept in this browser; the saved draft goes to YarnDrafts/.history.)')) return;
        if (!state.status?.kobold?.up) addLog('KoboldCpp looks offline; the helper will wait for it for a few minutes.');
        store(briefKey(), brief.value);
        store('temp', temp.value);
        store('length', lengthSel.value);
        setGenerating(true);
        setView('edit');
        editor.value = '';
        log.replaceChildren();
        addLog(`Writing ${t.path}… (it keeps going even if you close this tab)`);
        let streamed = 0;
        try {
            const res = await fetch(baseUrl + '/api/generate', { method: 'POST', headers: { 'Content-Type': 'application/json', ...(await stHeaders()) }, body: JSON.stringify(requestBody(t)) });
            if (!res.ok) {
                const j = await res.json().catch(() => ({}));
                throw new Error(j.error || `${res.status} ${res.statusText}`);
            }
            const reader = res.body.getReader();
            const dec = new TextDecoder();
            let buf = '';
            for (;;) {
                const { value, done } = await reader.read();
                if (done) break;
                buf += dec.decode(value, { stream: true });
                let i;
                while ((i = buf.indexOf('\n')) >= 0) {
                    const line = buf.slice(0, i).trim();
                    buf = buf.slice(i + 1);
                    if (line) { const ev = JSON.parse(line); if (ev.type === 'token') streamed += ev.text.length; handleEvent(ev); }
                }
            }
        } catch (e) {
            addLog(`Connection to the helper dropped (${e.message}); following the job instead.`);
            if (await followJob(streamed)) return;
        }
        setGenerating(false);
        updateDirty();
        refreshStatus();
    }

    // Picks up a generation started earlier (e.g. before this tab was reloaded).
    async function followJob(since = 0) {
        const first = await api('/api/job?since=0').catch(() => null);
        if (!first?.job || (!first.job.running && first.job.result?.type !== 'done')) return false;
        setGenerating(true);
        editor.value = first.job.text;
        since = first.job.text_len;
        if (first.job.running) addLog(`A draft for ${first.job.path} is being written; following it.`);
        return new Promise(resolve => {
            const tick = async () => {
                try {
                    const r = await api('/api/job?since=' + since);
                    const j = r.job;
                    if (j && j.text) { editor.value += j.text; editor.scrollTop = editor.scrollHeight; }
                    if (j) since = j.text_len;
                    if (j && !j.running) {
                        if (j.result) handleEvent(j.result);
                        setGenerating(false);
                        updateDirty();
                        refreshStatus();
                        resolve(true);
                        return;
                    }
                } catch { /* helper restarting; keep trying */ }
                setTimeout(tick, 1000);
            };
            tick();
        });
    }

    function handleEvent(ev) {
        switch (ev.type) {
            case 'token': {
                const atBottom = editor.scrollTop + editor.clientHeight >= editor.scrollHeight - 40;
                editor.value += ev.text;
                if (atBottom) editor.scrollTop = editor.scrollHeight;
                break;
            }
            case 'status': addLog(ev.message); break;
            case 'text': editor.value = ev.text; editor.scrollTop = editor.scrollHeight; break;
            case 'prompt':
                addLog(`${ev.model.replace(/^koboldcpp\//, '')}: prompt ${ev.prompt_tokens} of ${ev.ctx} tokens.`);
                addLog(`Characters: ${(ev.characters || []).join(', ') || 'none'}`);
                addLog(`Lore: ${ev.lore.join('; ')}`);
                addLog(`Examples: ${ev.examples.join(', ') || 'none'}`);
                for (const t of ev.trimmed) addLog(`To fit the context: ${t}`);
                break;
            case 'done':
                if (ev.rel && target()?.path !== ev.rel && [...sceneSel.options].some(o => o.value === ev.rel)) sceneSel.value = ev.rel;
                editor.value = ev.text;
                state.savedText = ev.text;
                if (target()) store('buf.' + target().path, null);
                for (const f of ev.fixes) addLog(`Auto-fix: ${f}`);
                addLog(`Saved ${ev.saved_to}${ev.passes > 1 ? ` (${ev.passes} passes)` : ''}`, 'ok');
                if (ev.backup) addLog(`Previous draft kept as ${ev.backup}`);
                showProblems(ev.problems);
                loadScenes(sceneSel.value).then(describeScene).catch(() => {});
                break;
            case 'cancelled': addLog('Stopped.'); break;
            case 'error': addLog(`Error: ${ev.message}`, 'err'); break;
        }
    }

    async function doCheck() {
        const t = target();
        try {
            const r = await api('/api/lint', { method: 'POST', body: JSON.stringify({ path: t?.path, text: editor.value }) });
            showProblems(r.problems);
        } catch (e) { addLog(e.message, 'err'); }
    }

    async function doSave() {
        const t = target();
        if (!t) { addLog('Choose a scene first.', 'err'); return; }
        try {
            const r = await api('/api/save', { method: 'POST', body: JSON.stringify({ path: t.path, text: editor.value }) });
            state.savedText = editor.value;
            store('buf.' + t.path, null);
            updateDirty();
            showProblems(r.problems);
            addLog(hosted ? `Saved ${shortPath(r.saved_to)} on your branch.` : `Saved ${r.saved_to}`, 'ok');
            loadKit();
            if (r.backup && !hosted) addLog(`Previous version kept as ${r.backup}`);
            loadScenes(sceneSel.value).then(describeScene).catch(() => {});
        } catch (e) { addLog(e.message, 'err'); }
    }

    async function doPublish(force = false) {
        const t = target();
        if (!t) { addLog('Choose a scene first.', 'err'); return; }
        if (!editor.value.trim()) { addLog('Nothing to publish: the editor is empty.', 'err'); return; }
        if (!force && !confirm(hosted ? `Publish: save this draft and write it to Assets/Resources/Yarn/Yarn Scenes/${t.path}.yarn on your branch?\n\nGitHub keeps the earlier version in the branch's history.`
            : `Publish to Unity: save this draft and write it to Assets/Resources/Yarn/Yarn Scenes/${t.path}.yarn?\n\nThe project's current file is backed up to YarnDrafts/.history/published first.`)) return;
        btnPublish.disabled = true;
        addLog('Publishing\u2026');
        try {
            const r = await api('/api/publish', { method: 'POST', body: JSON.stringify({ path: t.path, text: editor.value, force }) });
            showProblems(r.problems);
            if (!r.published) {
                addLog(r.message, 'err');
                if (!r.blocked && confirm(r.message + '\n\nPublish anyway?')) return await doPublish(true);
                return;
            }
            state.savedText = editor.value;
            store('buf.' + t.path, null);
            updateDirty();
            addLog(`Published ${shortPath(r.file)}` + (r.unchanged ? ' (unchanged)' : '') + (r.tags_added ? ` with ${r.tags_added} new #line tag(s)` : '') + (hosted ? ' on your branch.' : ''), 'ok');
            if (r.backup && !hosted) addLog(`Previous version kept as ${r.backup}`);
            if (r.bridge) addLog(`Also ${r.bridge}.`);
            addLog(r.unity_message, r.unity ? (r.unity.ok ? 'ok' : 'err') : '');
            for (const e of (r.unity?.errors || [])) addLog(e, 'err');
            loadScenes(sceneSel.value).then(describeScene).catch(() => {});
        } catch (e) { addLog(e.message, 'err'); }
        finally { btnPublish.disabled = state.generating; }
    }

    async function doPreviewPrompt() {
        const t = target();
        addLog('Building the prompt…');
        try {
            const r = await api('/api/prompt', { method: 'POST', body: JSON.stringify(requestBody(t)) });
            const close = () => modal.remove();
            const modal = h('div', { class: 'yw-modal yw-root', onclick: e => { if (e.target === modal) close(); } },
                h('div', { class: 'yw-modal-box' },
                    h('div', { class: 'yw-row' }, h('strong', { class: 'yw-grow', text: `Prompt for ${r.title} (${r.chars.toLocaleString()} characters; characters: ${r.characters.join(', ') || 'none'})` }),
                        h('button', { class: 'yw-btn', onclick: () => navigator.clipboard?.writeText(r.prompt) }, 'Copy'),
                        h('button', { class: 'yw-btn', onclick: close }, 'Close')),
                    h('pre', { text: r.prompt })));
            document.body.append(modal);
        } catch (e) { addLog(e.message, 'err'); }
    }

    // ---- Image tab: pictures of a moment of the scene (image_gen.py) ---------------------
    const images = (() => {
        const S = { status: null, moment: null, promptCast: null, gallery: [], selected: null, job: null, poll: null, seq: -1, busy: false, looks: null, beats: [] };
        const imgUrl = (name, thumb) => `${baseUrl}/api/image/file?scene=${encodeURIComponent(scenePath())}&name=${encodeURIComponent(name)}${thumb ? '&thumb=1' : ''}`;
        function scenePath() { return target()?.path || ''; }
        const key = k => 'img.' + k + '.' + scenePath();

        // Top row: backend + model settings
        const comfyPill = h('span', { class: 'yw-pill' }, h('span', { class: 'yw-dot' }), h('span', { text: 'checking…' }));
        const btnStartComfy = h('button', { class: 'yw-btn', onclick: () => startComfy(), title: 'Start ComfyUI (minimized, like Start ComfyUI.bat)' }, 'Start ComfyUI');
        const btnFree = h('button', { class: 'yw-btn', onclick: () => freeGpu(), title: 'Ask ComfyUI to unload its models, to give the GPU back to the chat AI' }, 'Free GPU');
        const profileSel = h('select', { title: 'Image model' });
        const sizeSel = h('select', { title: 'Picture size' });
        const countIn = h('input', { type: 'number', min: '1', max: '4', step: '1', value: store('img.count') || '2', title: 'Pictures per run' });
        const seedIn = h('input', { type: 'text', placeholder: 'random', value: '', title: 'Seed (empty = random). Reuse a picture\'s seed to change its prompt but keep its layout.', style: 'width:120px' });
        const gpuNote = h('div', { class: 'yw-sub yw-img-note', style: 'display:none' });

        // Moment
        const modeSel = h('select', {},
            h('option', { value: 'cursor', text: 'At the cursor' }), h('option', { value: 'start', text: 'Opening of the scene' }),
            h('option', { value: 'beat', text: 'A beat of the scene' }), h('option', { value: 'whole', text: 'Whole scene (AI picks the moment)' }));
        modeSel.value = store('img.mode') || 'cursor';
        // Beat: the scene's beats (saved by the writer, or found by the chat AI with "Find beats")
        const beatSel = h('select', { title: 'Which beat of the scene the picture shows' });
        const btnFindBeats = h('button', { class: 'yw-link', onclick: () => findBeats(), title: 'The chat AI (KoboldCpp) splits the scene in the editor into beats; they are saved for this scene' }, 'find beats');
        const beatRow = h('div', { class: 'yw-row', style: 'display:none' }, h('span', { class: 'yw-label', text: 'Beat' }), h('span', { class: 'yw-grow' }, beatSel), btnFindBeats);
        const momentInfo = h('div', { class: 'yw-img-moment' });
        // Outfits: as the scene shows them (a portrait tagged Casual wears its casual outfit), or everyone in one set
        const outfitSel = h('select', { title: 'Which outfit the people in the picture wear (each look has a standard and a casual outfit, under Looks)' },
            h('option', { value: 'scene', text: 'Outfits as the scene shows them' }), h('option', { value: 'standard', text: 'Everyone in their standard outfit' }),
            h('option', { value: 'casual', text: 'Everyone in their casual outfit' }));
        const direction = h('textarea', { rows: 2, placeholder: 'Optional: what you want in the picture. E.g. "close-up of Gwen yanking MC through the door by her coat". Names are fine.' });
        const btnAI = h('button', { class: 'yw-btn primary', onclick: () => buildPrompt(true), title: 'The chat model (KoboldCpp) reads the scene around the moment and writes the picture description' }, 'Write prompt with AI');
        const btnQuick = h('button', { class: 'yw-btn', onclick: () => buildPrompt(false), title: 'Assemble a prompt straight from the stage: who is shown, their looks and expressions, the background' }, 'Quick prompt');
        const positive = h('textarea', { rows: 8, class: 'yw-img-prompt', placeholder: 'The prompt appears here. Edit freely before drawing.' });
        const negative = h('textarea', { rows: 3, class: 'yw-img-prompt' });
        const notes = h('div', { class: 'yw-img-notes' });
        const baseSel = h('select', { title: 'Draw on top of an existing picture (img2img) to keep its layout' },
            h('option', { value: 'none', text: 'Start from nothing' }), h('option', { value: 'background', text: 'Start from this moment\'s background' }), h('option', { value: 'picture', text: 'Start from the selected picture' }));
        const denoiseIn = h('input', { type: 'number', min: '0.1', max: '1', step: '0.05', value: store('img.denoise') || '0.65', title: 'How much to change the base picture (0.3 = small touch-ups, 0.65 = new picture with the same layout, 1 = ignore it)' });
        const denoiseRow = h('label', { class: 'yw-row', style: 'display:none; font-size:12px' }, 'Change', denoiseIn);
        const btnDraw = h('button', { class: 'yw-btn primary', onclick: () => draw() }, 'Draw picture');
        const btnStop = h('button', { class: 'yw-btn danger', onclick: () => api('/api/image/cancel', { method: 'POST', body: '{}' }).catch(() => {}), disabled: true }, 'Stop');
        const jobLine = h('div', { class: 'yw-sub', style: 'font-size:12px' });
        const bar = h('div', { class: 'yw-img-bar' }, h('div'));
        const looksBox = h('div', { class: 'yw-col', style: 'gap:6px' });

        // Result + gallery
        const bigImg = h('img', { class: 'yw-img-big', alt: '' });
        const bigLink = h('a', { target: '_blank', rel: 'noopener', title: 'Open full size' }, bigImg);
        const bigEmpty = h('div', { class: 'yw-sub yw-img-empty', text: 'Pictures for this scene show up here.' });
        const bigCaption = h('div', { class: 'yw-sub', style: 'font-size:12px' });
        const btnUsePrompt = h('button', { class: 'yw-btn', onclick: () => usePrompt(), title: 'Put this picture\'s prompt and seed back into the fields' }, 'Use its prompt');
        const btnUseBase = h('button', { class: 'yw-btn', onclick: () => { baseSel.value = 'picture'; baseChanged(); }, title: 'Draw the next picture on top of this one' }, 'Use as base');
        const btnDelete = h('button', { class: 'yw-btn danger', onclick: () => delSelected(), title: 'Move to the .trash folder next to it' }, 'Delete');
        const btnFolder = h('button', { class: 'yw-btn', onclick: () => api('/api/image/open-folder', { method: 'POST', body: JSON.stringify({ scene: scenePath() }) }).catch(e => say(e.message, 'err')) }, 'Open folder');
        const selActions = h('div', { class: 'yw-row' }, btnUsePrompt, btnUseBase, btnDelete, h('span', { class: 'yw-spacer' }), btnFolder);
        const galleryGrid = h('div', { class: 'yw-img-gallery' });

        imagePane.append(
            h('div', { class: 'yw-row' }, comfyPill, btnStartComfy, btnFree, h('span', { class: 'yw-spacer' }),
                h('label', { class: 'yw-row', style: 'font-size:12px' }, profileSel),
                sizeSel, h('label', { class: 'yw-row', style: 'font-size:12px' }, '×', countIn),
                h('label', { class: 'yw-row', style: 'font-size:12px' }, 'Seed', seedIn)),
            gpuNote,
            h('div', { class: 'yw-img-grid' },
                h('div', { class: 'yw-col' },
                    h('div', { class: 'yw-row' }, h('span', { class: 'yw-label', text: 'Moment' }), h('span', { class: 'yw-grow' }, modeSel),
                        h('button', { class: 'yw-link', onclick: () => refreshMoment(true), title: 'Read the scene again' }, 'refresh')),
                    beatRow,
                    momentInfo,
                    h('div', { class: 'yw-row' }, h('span', { class: 'yw-label', text: 'Outfits' }), h('span', { class: 'yw-grow' }, outfitSel)),
                    h('div', { class: 'yw-label', text: 'Direction' }), direction,
                    h('div', { class: 'yw-row' }, btnAI, btnQuick),
                    h('div', { class: 'yw-label', text: 'Prompt' }), positive,
                    h('details', {}, h('summary', { text: 'Negative prompt' }), negative),
                    notes,
                    h('div', { class: 'yw-row' }, h('span', { class: 'yw-grow' }, baseSel), denoiseRow),
                    h('div', { class: 'yw-row' }, btnDraw, btnStop, h('span', { class: 'yw-grow' }, jobLine)),
                    bar,
                    h('details', { class: 'yw-img-looks' }, h('summary', { text: 'Looks (how the people and place here are described)' }), looksBox)),
                h('div', { class: 'yw-col' },
                    h('div', { class: 'yw-img-view' }, bigEmpty, bigLink),
                    bigCaption, selActions,
                    h('div', { class: 'yw-label', text: 'Pictures of this scene' }), galleryGrid)));

        function say(msg, cls = '') { addLog(msg, cls); }

        // ---- status ----
        async function refreshStatus() {
            try {
                const st = await api('/api/image/status');
                S.status = st;
                const c = st.comfy;
                comfyPill.firstChild.className = 'yw-dot ' + (st.busy ? 'busy' : c.up ? 'up' : 'down');
                const vram = c.up && c.vram_total ? ` · ${(c.vram_free / 2 ** 30).toFixed(1)} of ${(c.vram_total / 2 ** 30).toFixed(0)} GB free` : '';
                comfyPill.lastChild.textContent = c.up ? `ComfyUI${vram}` : c.stuck ? 'ComfyUI not answering' : (st.kobold_images.up ? 'ComfyUI off · KoboldCpp can draw' : 'ComfyUI off');
                comfyPill.title = c.up ? `ComfyUI ${c.version} at ${c.url}`
                    : c.stuck ? 'ComfyUI is open but not answering. If it isn\'t busy drawing, find its window ("ComfyUI (close to stop)" on the taskbar), click into it and press Esc.'
                    : `ComfyUI not reachable at ${c.url}`;
                btnStartComfy.style.display = c.up || c.stuck ? 'none' : '';
                btnFree.style.display = c.up ? '' : 'none';
                if (!store('img.profile.v2')) { if (store('img.profile') === 'anima') store('img.profile', null); store('img.profile.v2', '1'); }
                const prev = profileSel.value || store('img.profile') || st.default_profile;
                profileSel.replaceChildren(...st.profiles.map(p => h('option', { value: p.id, text: p.label + (p.ready ? '' : ' (not ready)'), title: p.why || '' })));
                if (![...profileSel.options].some(o => o.value === prev)) profileSel.value = st.default_profile; else profileSel.value = prev;
                if (!sizeSel.options.length) {
                    sizeSel.replaceChildren(...st.sizes.map(([w, hh]) => h('option', { value: `${w}x${hh}`, text: `${w}×${hh}` + (w === 1920 ? ' (CG)' : w === 1344 ? ' (faster)' : '') })));
                    sizeSel.value = store('img.size') || '1344x768';
                }
                const kUp = state.status?.kobold?.up;
                const notesTxt = [];
                if (c.up && kUp && st.profiles.find(p => p.id === profileSel.value)?.backend === 'comfy') notesTxt.push('The chat AI (KoboldCpp) and ComfyUI share the GPU right now: pictures take longer. Close KoboldCpp after writing the prompt for full speed.');
                if (!c.up && !c.stuck && !st.kobold_images.up) notesTxt.push('Nothing to draw with yet: press Start ComfyUI (close the chat AI first for full speed), or start KoboldCpp with "Start Roleplay AI (with images).bat".');
                gpuNote.textContent = notesTxt.join(' ');
                gpuNote.style.display = notesTxt.length ? '' : 'none';
                if (st.busy && !S.poll) follow();
                if (!st.busy) setDrawing(false);
                return st;
            } catch (e) {
                comfyPill.firstChild.className = 'yw-dot down';
                comfyPill.lastChild.textContent = 'image status unavailable';
                return null;
            }
        }

        async function startComfy() {
            try {
                const r = await api('/api/image/start-comfy', { method: 'POST', body: '{}' });
                say(r.message);
                for (let i = 0; i < 30; i++) {
                    await new Promise(res => setTimeout(res, 2000));
                    const st = await refreshStatus();
                    if (st?.comfy?.up) { say('ComfyUI is up.', 'ok'); break; }
                }
            } catch (e) { say(e.message, 'err'); }
        }
        async function freeGpu() {
            try { say((await api('/api/image/free', { method: 'POST', body: '{}' })).message); setTimeout(refreshStatus, 2500); } catch (e) { say(e.message, 'err'); }
        }

        // ---- moment ----
        function momentRequest() {
            return { text: editor.value, line: state.pickLine || caretLine(), mode: modeSel.value, scene: scenePath(), beat: parseInt(beatSel.value, 10) || 1, outfits: outfitSel.value };
        }
        // ---- beats ----
        function fillBeats(r) {
            S.beats = r.beats || [];
            const want = store(key('beat')) || beatSel.value || '1';
            beatSel.replaceChildren(...S.beats.map(b => h('option', { value: String(b.n), title: b.text + (b.found ? '' : ' (its first line was edited away: placed between its neighbours)'),
                text: `${b.n}. ${b.text.length > 70 ? b.text.slice(0, 68) + '…' : b.text}  (lines ${b.start}-${b.end})` })));
            if (S.beats.length) beatSel.value = S.beats.some(b => String(b.n) === want) ? want : '1';
            btnFindBeats.textContent = S.beats.length ? 'find again' : 'find beats';
            btnFindBeats.title = (S.beats.length ? `Saved ${r.source === 'found' ? 'by Find beats' : 'by the writer'}${r.saved ? ' on ' + r.saved.replace('T', ' ') : ''}. ` : '')
                + 'The chat AI (KoboldCpp) splits the scene in the editor into beats; they are saved for this scene';
        }
        async function loadBeats() {
            if (!scenePath()) { fillBeats({ beats: [] }); return; }
            fillBeats(await api('/api/image/beats', { method: 'POST', body: JSON.stringify({ scene: scenePath(), text: editor.value }) }));
        }
        async function findBeats() {
            if (!editor.value.trim() || !scenePath()) { say('Open a scene first.', 'err'); return; }
            const was = btnFindBeats.textContent;
            btnFindBeats.disabled = true; btnFindBeats.textContent = 'finding…';
            momentInfo.replaceChildren(h('div', { class: 'yw-sub', text: 'The chat AI is reading the scene and splitting it into beats (10-30 s)…' }));
            try {
                fillBeats(await api('/api/image/find-beats', { method: 'POST', body: JSON.stringify({ scene: scenePath(), text: editor.value }) }));
                say(`Found ${S.beats.length} beats in ${scenePath()}; saved for this scene.`, 'ok');
                await refreshMoment();
            } catch (e) { say(e.message, 'err'); momentInfo.replaceChildren(h('div', { class: 'yw-sub err', text: e.message })); }
            finally { btnFindBeats.disabled = false; if (btnFindBeats.textContent === 'finding…') btnFindBeats.textContent = was; }
        }
        let momentSeq = 0;      // only the latest refresh may draw (an older, slower answer is dropped)
        async function refreshMoment(reload) {
            const my = ++momentSeq;
            outfitSel.value = store(key('outfits')) || 'scene';
            beatRow.style.display = modeSel.value === 'beat' ? '' : 'none';
            if (!editor.value.trim()) { momentInfo.replaceChildren(h('div', { class: 'yw-sub', text: 'Open or write a scene first.' })); S.moment = null; renderLooks(); return; }
            try {
                if (modeSel.value === 'beat') {
                    await loadBeats();
                    if (my !== momentSeq) return;
                    if (!S.beats.length) {
                        S.moment = null; renderLooks();
                        momentInfo.replaceChildren(h('div', { class: 'yw-sub', style: 'font-size:12px' },
                            scenePath() ? 'No beats saved for this scene yet (scenes written by the writer from now on have them). ' : 'Choose a scene first. ',
                            scenePath() ? h('button', { class: 'yw-btn', onclick: () => findBeats() }, 'Find beats with AI') : ''));
                        return;
                    }
                }
                const r = await api('/api/image/moment', { method: 'POST', body: JSON.stringify({ ...momentRequest(), reload: !!reload }) });
                if (my !== momentSeq) return;
                S.moment = r.moment;
                renderMoment();
                renderLooks();
            } catch (e) { if (my === momentSeq) momentInfo.replaceChildren(h('div', { class: 'yw-sub err', text: e.message })); }
        }
        function renderMoment() {
            const m = S.moment;
            if (!m) return;
            const where = m.mode === 'whole' ? 'Whole scene' : m.mode === 'beat' ? `Beat ${m.beat.n} of ${m.beat.of}, lines ${m.beat.start_line}-${m.beat.end_line}` : `Line ${m.line}`;
            const bg = m.background ? h('img', { class: 'yw-img-bgthumb', src: `${baseUrl}/api/asset?path=${encodeURIComponent(m.background)}`, alt: '', onerror: e => { e.target.style.display = 'none'; } }) : null;
            momentInfo.replaceChildren(...[
                h('div', { class: 'yw-sub', style: 'font-size:12px' }, `${where}${m.focus && m.mode !== 'whole' ? ': ' : ''}`, m.mode !== 'whole' ? h('em', { text: m.focus.slice(0, m.mode === 'beat' ? 300 : 140) }) : ''),
                h('div', { class: 'yw-row', style: 'align-items:flex-start' }, bg,
                    h('div', { class: 'yw-col', style: 'gap:4px' },
                        h('div', { style: 'font-size:12px' }, h('span', { class: 'yw-sub', text: 'Place: ' }), m.place || 'no background'),
                        h('div', { class: 'yw-row', style: 'gap:4px' }, m.cast.length ? m.cast.map(c => h('span', { class: 'yw-tag' + (c.minor ? ' yw-minor' : ''), title: c.look }, `${c.name} · ${c.emotion}${c.tag && !(c.tag.toLowerCase() === 'casual' && c.wearing) ? ' · ' + c.tag : ''}${c.wearing ? ' · ' + c.wearing + ' outfit' : ''}${c.minor ? ' · under 18' : ''}`))
                            : h('span', { class: 'yw-sub', style: 'font-size:12px', text: 'Nobody on stage (MC may still be there, narrating).' })))),
                state.pickLine || m.mode === 'beat' || m.mode === 'whole' ? null : h('div', { class: 'yw-sub', style: 'font-size:12px', text: 'Tip: put the cursor on a line in Edit, or click a line in Preview, to pick the moment.' })].filter(Boolean));
        }

        // ---- looks ----
        async function renderLooks() {
            const m = S.moment;
            if (!m) { looksBox.replaceChildren(); return; }
            try { S.looks = (await api('/api/image/looks')).looks; } catch { return; }
            const rows = [];
            const fields = [];
            for (const c of m.cast) {
                const entry = S.looks.characters[c.key] || {};
                const look = h('textarea', { rows: 2, placeholder: 'Body, face, hair, eyes…' }); look.value = entry.look || (c.known_look ? c.look : '');
                const outfit = h('input', { type: 'text', placeholder: 'Standard outfit' }); outfit.value = entry.outfit || '';
                const casual = h('input', { type: 'text', placeholder: 'Casual outfit (when the scene shows them in Casual)' }); casual.value = entry.casual || '';
                if (c.key.includes('#')) casual.style.display = 'none';
                const count = h('select', {}, ['1girl', '1boy', '1other'].map(v => h('option', { value: v, text: v })));
                count.value = entry.count || '1girl';
                fields.push({ key: c.key, look, outfit, casual, count });
                rows.push(h('div', { class: 'yw-col', style: 'gap:4px' }, h('div', { style: 'font-size:12px; font-weight:600' }, `${c.name}${c.key.includes('#') ? ' (' + c.key.split('#')[1] + ')' : ''}`), look, h('div', { class: 'yw-row' }, h('span', { class: 'yw-grow' }, outfit), count), casual));
            }
            let place = null;
            if (m.background) {
                place = h('input', { type: 'text', placeholder: 'How this place looks' });
                place.value = S.looks.places[m.background] || m.place;
                rows.push(h('div', { class: 'yw-col', style: 'gap:4px' }, h('div', { style: 'font-size:12px; font-weight:600', text: `Place: ${m.background.split('/').pop()}` }), place));
            }
            const save = async () => {
                const characters = {};
                for (const f of fields) characters[f.key] = { look: f.look.value, outfit: f.outfit.value, count: f.count.value, ...(f.key.includes('#') ? {} : { casual: f.casual.value }) };
                const places = place ? { [m.background]: place.value } : {};
                try {
                    await api('/api/image/looks', { method: 'POST', body: JSON.stringify({ characters, places }) });
                    say('Saved the looks (tools/yarn-writer/looks.json).', 'ok');
                    refreshMoment();
                } catch (e) { say(e.message, 'err'); }
            };
            looksBox.replaceChildren(...rows, rows.length ? h('div', { class: 'yw-row' }, h('button', { class: 'yw-btn', onclick: save }, 'Save looks'),
                h('span', { class: 'yw-sub', style: 'font-size:12px', text: 'Used by every picture from now on.' })) : h('div', { class: 'yw-sub', text: 'Nobody on stage at this moment.' }));
        }

        // ---- prompt ----
        async function buildPrompt(ai) {
            if (!editor.value.trim()) { say('Open or write a scene first.', 'err'); return; }
            store(key('dir'), direction.value);
            btnAI.disabled = btnQuick.disabled = true;
            const was = btnAI.textContent;
            if (ai) btnAI.textContent = 'Writing…';
            try {
                const r = await api('/api/image/prompt', { method: 'POST', body: JSON.stringify({ ...momentRequest(), ai, direction: direction.value, profile: profileSel.value }) });
                positive.value = r.positive;
                negative.value = r.negative;
                S.moment = r.moment;
                S.promptCast = r.moment.cast.map(c => c.key);
                S.caption = r.caption;
                S.promptMoment = { mode: r.moment.mode, line: r.moment.line, focus: r.moment.focus, ...(r.moment.mode === 'beat' ? { beat: r.moment.beat } : {}) };
                store(key('pos'), positive.value);
                store(key('neg'), negative.value);
                renderMoment();
                notes.replaceChildren(...r.notes.map(n => h('div', { text: n })));
            } catch (e) {
                notes.replaceChildren(h('div', { class: 'err', text: e.message }));
            } finally {
                btnAI.disabled = btnQuick.disabled = S.busy;
                btnAI.textContent = was;
            }
        }

        // ---- drawing ----
        function setDrawing(on) {
            S.busy = on;
            btnDraw.disabled = on;
            btnStop.disabled = !on;
            btnAI.disabled = btnQuick.disabled = on;
            bar.style.visibility = on ? 'visible' : 'hidden';
        }
        function baseChanged() {
            denoiseRow.style.display = baseSel.value === 'none' ? 'none' : '';
            if (baseSel.value === 'picture' && !S.selected) say('Select a picture in the gallery first.', 'err');
        }
        async function draw() {
            if (!positive.value.trim()) { say('Build a prompt first (Write prompt with AI, or Quick prompt).', 'err'); return; }
            const [w, hh] = sizeSel.value.split('x').map(Number);
            store('img.profile', profileSel.value); store('img.size', sizeSel.value); store('img.count', countIn.value); store('img.denoise', denoiseIn.value);
            store(key('pos'), positive.value); store(key('neg'), negative.value);
            let base = null;
            if (baseSel.value === 'background') {
                if (!S.moment?.background) { say('This moment has no background to start from.', 'err'); return; }
                base = { kind: 'background', resource: S.moment.background };
            } else if (baseSel.value === 'picture') {
                if (!S.selected) { say('Select a picture in the gallery first.', 'err'); return; }
                base = { kind: 'picture', scene: scenePath(), name: S.selected };
            }
            const body = {
                scene: scenePath(), positive: positive.value, negative: negative.value, profile: profileSel.value,
                width: w, height: hh, count: parseInt(countIn.value, 10) || 1, seed: seedIn.value.trim(),
                base, denoise: parseFloat(denoiseIn.value) || 0.65, cast: S.promptCast || (S.moment?.cast || []).map(c => c.key),
                caption: S.caption || '', direction: direction.value, moment: S.promptMoment || null,
            };
            try {
                const r = await api('/api/image/generate', { method: 'POST', body: JSON.stringify(body) });
                S.job = r.job;
                say(`Drawing ${body.count} picture(s) with ${r.job.label}${r.job.safe ? ' (kept non-sexual)' : ''}…`);
                follow();
            } catch (e) { say(e.message, 'err'); notes.replaceChildren(h('div', { class: 'err', text: e.message })); }
        }
        function follow() {
            setDrawing(true);
            clearTimeout(S.poll);
            S.seq = -1;
            const tick = async () => {
                try {
                    const { job } = await api('/api/image/job');
                    if (job) {
                        jobLine.textContent = `${job.message} (${Math.round(((job.finished || Date.now() / 1000) - job.started))}s)`;
                        const p = job.progress;
                        bar.firstChild.style.width = p && p.max ? `${Math.round(100 * p.value / p.max)}%` : '0%';
                        if (job.preview_seq !== S.seq && job.status === 'drawing' && job.preview_seq > 0) {
                            S.seq = job.preview_seq;
                            bigImg.src = `${baseUrl}/api/image/preview?seq=${job.preview_seq}`;
                            bigLink.removeAttribute('href');
                            bigEmpty.style.display = 'none';
                            bigLink.style.display = '';
                        }
                        if (!['starting', 'queued', 'loading', 'drawing', 'saving'].includes(job.status)) {
                            S.poll = null;
                            setDrawing(false);
                            if (job.status === 'error') say(job.message, 'err');
                            else say(job.message, job.status === 'done' ? 'ok' : '');
                            await loadGallery(job.images[0]);
                            refreshStatus();
                            return;
                        }
                    }
                } catch { /* helper restarting; keep trying */ }
                S.poll = setTimeout(tick, 800);
            };
            tick();
        }

        // ---- gallery ----
        async function loadGallery(select) {
            if (!scenePath()) { galleryGrid.replaceChildren(h('div', { class: 'yw-sub', text: 'Choose a scene to keep pictures with it.' })); return; }
            try {
                const r = await api('/api/image/list?scene=' + encodeURIComponent(scenePath()));
                S.gallery = r.images;
                galleryGrid.replaceChildren(...(r.images.length ? r.images.map(it => {
                    const im = h('img', { loading: 'lazy', src: imgUrl(it.name, true), alt: it.meta.caption || it.name, title: (it.meta.caption ? it.meta.caption + '\n' : '') + new Date(it.time * 1000).toLocaleString() });
                    const b = h('button', { class: 'yw-img-thumb' + (it.name === S.selected ? ' sel' : ''), onclick: () => selectPic(it.name) }, im);
                    b.dataset.name = it.name;
                    return b;
                }) : [h('div', { class: 'yw-sub', style: 'font-size:12px', text: `None yet. They are kept in ${r.folder}` })]));
                if (select || !S.gallery.some(x => x.name === S.selected)) selectPic(select || S.gallery[0]?.name || null);
            } catch (e) { galleryGrid.replaceChildren(h('div', { class: 'yw-sub err', text: e.message })); }
        }
        function selectPic(name) {
            S.selected = name;
            for (const b of galleryGrid.querySelectorAll('.yw-img-thumb')) b.classList.toggle('sel', b.dataset.name === name);
            const it = S.gallery.find(x => x.name === name);
            const has = !!it;
            for (const b of [btnUsePrompt, btnUseBase, btnDelete]) b.disabled = !has;
            bigEmpty.style.display = has ? 'none' : '';
            bigLink.style.display = has ? '' : 'none';
            if (!has) { bigCaption.textContent = ''; return; }
            bigImg.src = imgUrl(name, false);
            bigLink.href = imgUrl(name, false);
            const m = it.meta || {};
            bigCaption.textContent = [m.caption, m.profile && `${m.profile}`, m.width && `${m.width}×${m.height}`, m.seed !== undefined && `seed ${m.seed}`, m.base && `from ${m.base.split('/').pop()}`].filter(Boolean).join(' · ');
        }
        function usePrompt() {
            const m = S.gallery.find(x => x.name === S.selected)?.meta;
            if (!m) return;
            if (m.positive) positive.value = m.positive;
            if (m.negative) negative.value = m.negative;
            if (m.seed !== undefined) seedIn.value = String(m.seed);
            if (m.profile && [...profileSel.options].some(o => o.value === m.profile)) profileSel.value = m.profile;
            if (m.width && [...sizeSel.options].some(o => o.value === `${m.width}x${m.height}`)) sizeSel.value = `${m.width}x${m.height}`;
            say('Loaded that picture\'s prompt and seed. Change the prompt and draw again to vary it with the same layout; clear the seed for a new layout.');
        }
        async function delSelected() {
            if (!S.selected || !confirm('Move this picture to the .trash folder next to it?')) return;
            try {
                await api('/api/image/delete', { method: 'POST', body: JSON.stringify({ scene: scenePath(), name: S.selected }) });
                S.selected = null;
                loadGallery();
            } catch (e) { say(e.message, 'err'); }
        }

        baseSel.addEventListener('change', baseChanged);
        modeSel.addEventListener('change', () => { store('img.mode', modeSel.value); refreshMoment(); });
        outfitSel.addEventListener('change', () => { store(key('outfits'), outfitSel.value); refreshMoment(); });
        beatSel.addEventListener('change', () => { store(key('beat'), beatSel.value); refreshMoment(); });
        direction.addEventListener('input', () => store(key('dir'), direction.value));
        positive.addEventListener('input', () => { store(key('pos'), positive.value); S.promptCast = null; });
        profileSel.addEventListener('change', () => { store('img.profile', profileSel.value); refreshStatus(); });
        setDrawing(false);

        let statusTimer = null;
        return {
            async show() {
                direction.value = store(key('dir')) || '';
                if (!positive.value) { positive.value = store(key('pos')) || ''; negative.value = store(key('neg')) || ''; }
                await refreshStatus();
                refreshMoment();
                loadGallery();
                clearInterval(statusTimer);
                statusTimer = setInterval(() => { if (state.view === 'image' && root.isConnected && !S.busy) refreshStatus(); }, 15000);
            },
            sceneChanged() {
                S.selected = null; S.promptCast = null; S.caption = '';
                positive.value = store(key('pos')) || ''; negative.value = store(key('neg')) || '';
                direction.value = store(key('dir')) || '';
                notes.replaceChildren();
                if (state.view === 'image') { refreshMoment(); loadGallery(); }
            },
        };
    })();

    // ---- events ---------------------------------------------------------------
    async function onSceneChanged() {
        newBox.style.display = sceneSel.value === '__new__' ? 'flex' : 'none';
        if (sceneSel.value !== '__new__') store('scene', sceneSel.value);
        brief.value = store(briefKey()) || '';
        state.charManual = false;
        state.pickLine = 0;
        await loadDraft(true);
        loadCharacters().catch(() => {});
        images.sceneChanged();
    }
    let prevScene = '';
    sceneSel.addEventListener('focus', () => { prevScene = sceneSel.value; });
    sceneSel.addEventListener('change', async () => {
        if (isDirty() && editor.value.trim() && !confirm('Switch scenes? Your unsaved edits stay in this browser and are offered again when you come back.')) {
            sceneSel.value = prevScene;
            return;
        }
        prevScene = sceneSel.value;
        await onSceneChanged();
    });
    for (const el of [newFolder, newTitle]) el.addEventListener('input', () => { describeScene(); scheduleSuggest(); });
    brief.addEventListener('input', () => { const k = briefKey(); if (k) store(k, brief.value); scheduleSuggest(); });
    keywords.addEventListener('input', scheduleSuggest);
    charFilter.addEventListener('input', renderCharacters);
    charAllToggle.addEventListener('change', () => { state.showAllCards = charAllToggle.checked; store('allCards', charAllToggle.checked ? '1' : '0'); renderCharacters(); });
    editor.addEventListener('input', updateDirty);
    notesToggle.addEventListener('change', () => { state.showNotes = notesToggle.checked; store('showNotes', notesToggle.checked ? '1' : '0'); showProblems(state.problems); });
    // Ctrl+S anywhere on the page (focus may be on the page itself after a pick list closes)
    document.addEventListener('keydown', e => {
        if (!root.isConnected || !(e.ctrlKey || e.metaKey) || e.key.toLowerCase() !== 's') return;
        e.preventDefault();
        if (DATA_TABS.some(([k]) => k === state.tab)) data.save();
        else if (state.tab === 'scenes' && !state.generating) doSave();
    });
    root.addEventListener('keydown', e => {
        if (!aids && e.key === 'Tab' && e.target === editor && !e.shiftKey) {
            e.preventDefault();
            editor.setRangeText('    ', editor.selectionStart, editor.selectionEnd, 'end');
            updateDirty();
        }
    });
    window.addEventListener('beforeunload', e => {
        if ((isDirty() && editor.value.trim()) || data.isDirty()) { e.preventDefault(); e.returnValue = ''; }
    });

    async function init() {
        const st = await refreshStatus();
        if (!st) return;
        renderExamples(st);
        await loadScenes(st.job?.path || store('scene'));
        if (!hosted) await loadLorebooks().catch(e => addLog(e.message, 'err'));
        brief.value = store(briefKey()) || '';
        describeScene();
        if (st.busy && st.job) {
            followJob(0);
        } else {
            await loadDraft(true);
        }
        loadCharacters().catch(e => addLog(e.message, 'err'));
        loadKit();
    }
    init();
    const timer = hosted ? null : setInterval(() => { if (root.isConnected && !state.generating) refreshStatus(); }, 15000);

    return { element: root, isDirty: () => isDirty() || data.isDirty(), isGenerating: () => state.generating, refresh: () => init(), destroy: () => clearInterval(timer) };
}
