// Design Fixation Analyzer: single-page front end (no build step).
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 2) => v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(d);
const MODEL_ORDER = ['gpt4o', 'claude', 'grok'];
const MODEL_NAMES = { gpt4o: 'GPT-4o', claude: 'Claude', grok: 'Grok' };
const DIM_NAMES = { structural_fixation: 'Structural fixation', functional_fixation: 'Functional fixation',
                    surface_fixation: 'Surface fixation', overall_fixation: 'Overall fixation level' };

let status = null, sketches = [], evaluations = {}, current = null, stopRequested = false;

async function api(url, options = {}) {
    if (options.json) {
        options = { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options.json) };
    }
    const response = await fetch(url, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `${response.status} ${response.statusText}`);
    return body;
}

function toast(message, kind = '') {
    const el = document.createElement('div');
    el.className = `toast ${kind}`;
    el.textContent = message;
    $('#toasts').appendChild(el);
    setTimeout(() => el.remove(), kind === 'bad' ? 8000 : 4000);
}

// ---------------------------------------------------------------- status
async function loadStatus() {
    status = await api('/api/status');
    const missing = MODEL_ORDER.filter(m => !status.models[m].api_key);
    const pill = $('#apiPill');
    pill.className = `pill ${missing.length ? 'bad' : 'good'}`;
    pill.textContent = missing.length ? `API key missing: ${missing.map(m => MODEL_NAMES[m]).join(', ')}` : 'APIs connected';
    const counted = status.inventory.filter(e => !e.essential);
    $('#inventorySummary').textContent = `Counted features (${counted.length})`;
    $('#inventoryList').innerHTML = status.inventory.map(e =>
        `<li><b>${esc(e.name)}</b>${e.essential ? ' <span class="muted">(essential, not counted)</span>' : ''}: ${esc(e.definition)}</li>`).join('');
    $('#inventorySource').textContent = `From ${status.inventory_source}. "Modified" counts as fixed: ${status.count_modified_as_fixed ? 'yes' : 'no'}.`;
}

async function loadSketches(select) {
    const data = await api('/api/sketches');
    sketches = data.sketches;
    evaluations = await api('/api/evaluations');
    $('#sketchSelect').innerHTML = sketches.length
        ? '<option value="">Choose an anonymized sketch…</option>' + sketches.map(s =>
            `<option value="${esc(s.sketch_id)}">${esc(s.sketch_id)}${s.evaluated_at ? (s.changed_since_evaluation ? ' (re-anonymized)' : ' ✓') : ''}</option>`).join('')
        : '<option value="">No anonymized sketches yet</option>';
    const notice = $('#unanonNotice');
    notice.classList.toggle('hidden', !data.not_anonymized.length);
    notice.innerHTML = `${data.not_anonymized.length} sketch file(s) in <code>stimuli/</code> were never anonymized
        (${esc(data.not_anonymized.slice(0, 4).join(', '))}${data.not_anonymized.length > 4 ? ', …' : ''}) and cannot be sent.
        Drop each original scan here; a file named like <code>sketch_01.png</code> keeps its id.`;
    $('#runAllBtn').textContent = `Evaluate all sketches (${sketches.length})`;
    $('#runAllBtn').disabled = !sketches.length;
    selectSketch(select ?? current ?? '');
}

function selectSketch(id) {
    current = sketches.some(s => s.sketch_id === id) ? id : null;
    $('#sketchSelect').value = current || '';
    $('#dropEmpty').classList.toggle('hidden', !!current);
    $('#sketchPreview').classList.toggle('hidden', !current);
    if (current) $('#sketchPreview img').src = `/images/${encodeURIComponent(current)}.png?t=${Date.now()}`;
    $('#sketchLabel').textContent = current ? `Sketch: ${current}` : 'No sketch';
    $('#runBtn').disabled = !current;
    $('#reanonBtn').classList.toggle('hidden', !current);
    renderEvaluation(current ? evaluations[current] : null);
}

// ---------------------------------------------------------------- evaluation view
const yesNo = present => present ? '<span class="tag yes">YES</span>' : '<span class="tag no">NO</span>';
const statusTag = s => `<span class="tag st-${esc(s)}">${esc(s)}</span>`;

function modelCard(key, answer, inventory) {
    const dims = answer.dimensions, feats = answer.features;
    let html = `<div class="model"><div class="model-head"><div class="avatar ${key}">${MODEL_NAMES[key][0]}</div>
        <div><div class="model-name">${MODEL_NAMES[key]}</div><div class="model-id">${esc(answer.provider)} · ${esc(answer.model_id)}</div></div></div>`;

    html += '<div class="section-label">Fixation dimensions</div>';
    if (dims.status === 'success') {
        html += ['structural_fixation', 'functional_fixation', 'surface_fixation'].map(k =>
            `<div class="kv" title="${esc(dims.data[k].justification)}">${DIM_NAMES[k].replace(' fixation', '')}${yesNo(dims.data[k].present)}</div>`).join('');
        const level = dims.data.overall_fixation.level;
        html += `<div class="kv" title="${esc(dims.data.overall_fixation.justification)}">Overall level<span class="tag level-${esc(level)}">${esc(level.toUpperCase())}</span></div>`;
    } else html += `<div class="error">Failed: ${esc(dims.error)}</div>`;

    html += '<div class="section-label">Reference features</div>';
    if (feats.status === 'success') {
        html += inventory.map(e => {
            const code = feats.data.elements[e.key];
            return code ? `<div class="kv" title="${esc(code.evidence)}">${esc(e.name)}${e.essential ? '*' : ''}${code.annotation_used ? ' ✎' : ''}${statusTag(code.status)}</div>` : '';
        }).join('');
        const c = feats.counts, others = feats.data.other_reused_elements;
        html += `<div class="count"><b>${c.reused}</b><span class="muted">of ${c.n_counted} features reused</span></div>`;
        if (others.length) html += `<div class="small muted">+ ${others.map(o => `<span title="${esc(o.evidence)}">${esc(o.element)} (${esc(o.status)})</span>`).join(', ')}</div>`;
        html += `<div class="small" style="margin-top:6px">${c.total_fixed >= 1
            ? `<span class="tag yes">FIXATED</span> ${c.total_fixed} fixed feature(s) in total`
            : '<span class="tag no">NOT FIXATED</span> no fixed features'}</div>`;
    } else html += `<div class="error">Failed: ${esc(feats.error)}</div>`;
    return html + '</div>';
}

function evidenceBlock(key, answer, inventory) {
    const dims = answer.dimensions, feats = answer.features;
    let body = '';
    if (dims.status === 'success')
        body += Object.keys(DIM_NAMES).map(k => `<p><b>${DIM_NAMES[k]}:</b> ${esc(dims.data[k].justification)}</p>`).join('');
    if (feats.status === 'success') {
        body += inventory.filter(e => feats.data.elements[e.key]).map(e =>
            `<p><b>${esc(e.name)}</b> (${esc(feats.data.elements[e.key].status)}): ${esc(feats.data.elements[e.key].evidence)}</p>`).join('');
        body += feats.data.other_reused_elements.map(o => `<p><b>${esc(o.element)}</b> (other, ${esc(o.status)}): ${esc(o.evidence)}</p>`).join('');
    }
    const raw = [['dimensions', dims], ['features', feats]].filter(([, p]) => p.raw)
        .map(([name, p]) => `<details><summary class="small">Raw ${name} response</summary><pre class="raw">${esc(p.raw)}</pre></details>`).join('');
    return `<details><summary>${MODEL_NAMES[key]}</summary>${body}${raw}</details>`;
}

function renderEvaluation(evaluation) {
    const box = $('#evaluation');
    if (!current) { box.innerHTML = '<p class="empty">Choose or drop a sketch, then run the evaluation.</p>'; return; }
    if (!evaluation) { box.innerHTML = '<p class="empty">Not evaluated yet. Click <b>Run three-model evaluation</b>.</p>'; return; }
    const inventory = evaluation.inventory;
    const sketch = sketches.find(s => s.sketch_id === current);
    box.innerHTML = `
        ${sketch && sketch.changed_since_evaluation ? '<div class="notice" style="margin:0 0 12px">This sketch was re-anonymized after this evaluation. Run it again.</div>' : ''}
        <div class="models">${MODEL_ORDER.map(k => modelCard(k, evaluation.models[k], inventory)).join('')}</div>
        <div class="evidence"><div class="section-label" style="margin-top:0">Evidence summary</div>
            ${MODEL_ORDER.map(k => evidenceBlock(k, evaluation.models[k], inventory)).join('')}
            <p class="small muted" style="margin:8px 0 0">Evaluated ${esc(evaluation.finished.replace('T', ' '))} ·
            ${esc(evaluation.prompt_versions.dimensions)} · ${esc(evaluation.prompt_versions.features)} · hover a row for its evidence · ✎ relied on handwritten notes</p>
        </div>`;
}

// ---------------------------------------------------------------- running
function setBusy(busy) {
    ['#runBtn', '#runAllBtn', '#sketchSelect'].forEach(s => $(s).disabled = busy || (s === '#runBtn' && !current));
}

async function evaluateOne(id) {
    const evaluation = await api(`/api/evaluate/${encodeURIComponent(id)}`, { method: 'POST' });
    evaluations[id] = evaluation;
    const failed = MODEL_ORDER.flatMap(k => ['dimensions', 'features'].filter(p => evaluation.models[k][p].status !== 'success').map(p => `${MODEL_NAMES[k]} ${p}`));
    return failed;
}

async function runSelected() {
    if (!current) return;
    setBusy(true);
    $('#runBtn').textContent = 'Evaluating… (six model calls)';
    try {
        const failed = await evaluateOne(current);
        failed.length ? toast(`Some calls failed: ${failed.join(', ')}`, 'bad') : toast(`${current} evaluated.`, 'good');
        await loadSketches(current);
        loadAgreement();
    } catch (e) { toast(e.message, 'bad'); }
    $('#runBtn').textContent = 'Run three-model evaluation';
    setBusy(false);
}

async function runAll() {
    const todo = sketches.map(s => s.sketch_id);
    if (!confirm(`Evaluate all ${todo.length} sketches? That is ${todo.length * 6} model calls (3 models × 2 prompts each). Earlier evaluations are kept in the results file.`)) return;
    stopRequested = false;
    setBusy(true);
    $('#progress').classList.remove('hidden');
    let done = 0, failures = 0;
    for (const id of todo) {
        if (stopRequested) break;
        $('#progressText').textContent = `Evaluating ${id} (${done + 1} of ${todo.length})…`;
        try { if ((await evaluateOne(id)).length) failures++; }
        catch (e) { failures++; toast(`${id}: ${e.message}`, 'bad'); if (/API key|anonymized/.test(e.message)) break; }
        done++;
        $('#progressBar').style.width = `${100 * done / todo.length}%`;
        if (id === current || !current) selectSketch(id);
    }
    $('#progressText').textContent = `${done} of ${todo.length} evaluated${failures ? `, ${failures} with failures` : ''}${stopRequested ? ' (stopped)' : ''}.`;
    setBusy(false);
    await loadSketches(current);
    loadAgreement();
}

// ---------------------------------------------------------------- agreement
function tile(label, stat, extra = '') {
    return `<div class="tile"><div class="label">${label}</div>
        <div class="value">κ = ${fmt(stat.kappa, 3)}<span class="interp">${esc(stat.interpretation)}</span></div>
        <div class="sub">95% CI ${stat.ci95 ? `${fmt(stat.ci95[0])} to ${fmt(stat.ci95[1])}` : '—'} · unanimous ${fmt(stat.unanimous_pct, 0)}%${extra}</div></div>`;
}

async function loadAgreement() {
    let report;
    try { report = await api('/api/agreement'); } catch (e) { $('#agreement').innerHTML = `<p class="error">${esc(e.message)}</p>`; return; }
    const d = report.dimensions, f = report.features;
    $('#agreementSub').textContent = `Fleiss' κ across ${d.n_sketches} sketch(es) and three models · bootstrap 95% CI, ${report.bootstrap.iterations} resamples of sketches`;
    if (!d.n_sketches && !f.n_sketches) { $('#agreement').innerHTML = '<p class="empty" style="padding:24px 0">No evaluated sketches yet.</p>'; return; }
    const names = Object.fromEntries((status?.inventory || []).map(e => [e.key, e.name]));
    $('#agreement').innerHTML = `
        <div class="tiles">${['structural_fixation', 'functional_fixation', 'surface_fixation', 'overall_fixation']
            .map(k => tile(DIM_NAMES[k].replace(' level', ''), d.items[k])).join('')}</div>
        <div class="section-label" style="margin-top:18px">Feature counting · ${f.n_sketches} sketch(es) × ${f.n_elements} features</div>
        <div class="tiles">
            ${tile('Feature codes', f.elements)}
            <div class="tile"><div class="label">Feature codes, ordinal</div><div class="value">α = ${fmt(f.elements.alpha_ordinal, 3)}</div><div class="sub">Krippendorff, absent < modified < copied</div></div>
            <div class="tile"><div class="label">Features reused per sketch</div><div class="value">α = ${fmt(f.count_alpha_interval, 3)}</div><div class="sub">Krippendorff, interval, on the counts</div></div>
            <div class="tile"><div class="label">Sketches</div><div class="value">${f.n_sketches}</div><div class="sub">${report.excluded_other_inventory ? `${report.excluded_other_inventory} coded with an older feature list, excluded` : 'all coded with the current feature list'}</div></div>
        </div>
        <div class="two">
            <table><tr><th>Model</th><th class="num">Mean features reused</th><th class="num">Mean fixed features</th><th class="num">Fixation score</th></tr>
                ${MODEL_ORDER.map(m => { const p = f.per_model[m]; return `<tr><td>${MODEL_NAMES[m]}</td><td class="num">${fmt(p.mean_reused)}</td>
                    <td class="num">${fmt(p.mean_total_fixed)}</td><td class="num">${fmt(p.fixation_score_pct, 1)}%</td></tr>`; }).join('')}
                <tr><td colspan="4" class="muted small">Fixation score = sketches with at least one fixed feature ÷ all sketches × 100</td></tr></table>
            <table><tr><th>Feature</th><th class="num">Fleiss' κ across the three models</th></tr>
                ${Object.entries(f.per_element_kappa).map(([k, v]) => `<tr><td>${esc(names[k] || k)}</td><td class="num">${fmt(v, 3)}</td></tr>`).join('')}</table>
        </div>
        <div class="section-label" style="margin-top:18px">Prevalence: % of sketches coded “yes”</div>
        <table><tr><th>Dimension</th>${MODEL_ORDER.map(m => `<th class="num">${MODEL_NAMES[m]}</th>`).join('')}</tr>
            ${['structural_fixation', 'functional_fixation', 'surface_fixation'].map(k => `<tr><td>${DIM_NAMES[k]}</td>
                ${MODEL_ORDER.map(m => `<td class="num">${fmt(d.items[k].prevalence_pct[m], 1)}%</td>`).join('')}</tr>`).join('')}</table>`;
}

// ---------------------------------------------------------------- anonymization
const canvas = $('#canvas'), ctx = canvas.getContext('2d');
let image = null, rawFile = null, boxes = [], drag = null;

async function uploadFile(file) {
    const form = new FormData();
    form.append('file', file);
    try { openRedaction(await api('/api/upload', { method: 'POST', body: form })); }
    catch (e) { toast(e.message, 'bad'); }
}

async function reanonymize() {
    try { openRedaction(await api(`/api/sketches/${encodeURIComponent(current)}/raw`)); }
    catch (e) { toast(e.message, 'bad'); }
}

function openRedaction(raw) {
    rawFile = raw.raw_file; boxes = []; drag = null;
    $('#confirmCheck').checked = false;
    $('#initials').value = localStorage.getItem('initials') || '';
    image = new Image();
    image.onload = () => { canvas.width = raw.width; canvas.height = raw.height; draw(); $('#redactModal').classList.remove('hidden'); };
    image.onerror = () => toast('This browser cannot display the image. Convert it to PNG or JPG.', 'bad');
    image.src = `/api/raw/${encodeURIComponent(rawFile)}?t=${Date.now()}`;
}

function closeRedaction() { $('#redactModal').classList.add('hidden'); image = null; $('#fileInput').value = ''; }

function draw() {
    if (!image) return;
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    ctx.fillStyle = '#000';
    boxes.forEach(b => ctx.fillRect(b.x, b.y, b.w, b.h));
    if (drag && drag.w) {
        ctx.strokeStyle = '#e34948'; ctx.lineWidth = Math.max(2, canvas.width / 400);
        ctx.strokeRect(drag.x, drag.y, drag.w, drag.h);
    }
    $('#boxCount').textContent = `${boxes.length} box${boxes.length === 1 ? '' : 'es'}`;
}

function point(e) {
    const r = canvas.getBoundingClientRect();
    return { x: (e.clientX - r.left) * canvas.width / r.width, y: (e.clientY - r.top) * canvas.height / r.height };
}
canvas.addEventListener('mousedown', e => { const p = point(e); drag = { x0: p.x, y0: p.y }; });
window.addEventListener('mousemove', e => {
    if (!drag) return;
    const p = point(e);
    Object.assign(drag, { x: Math.min(drag.x0, p.x), y: Math.min(drag.y0, p.y), w: Math.abs(p.x - drag.x0), h: Math.abs(p.y - drag.y0) });
    draw();
});
window.addEventListener('mouseup', () => {
    if (drag && drag.w > 3 && drag.h > 3) boxes.push({ x: Math.round(drag.x), y: Math.round(drag.y), w: Math.round(drag.w), h: Math.round(drag.h) });
    drag = null; draw();
});

async function saveRedaction() {
    const initials = $('#initials').value.trim();
    if (!boxes.length && !confirm('No areas are blacked out. Save only if the scan has no identifying marks at all.')) return;
    localStorage.setItem('initials', initials);
    $('#saveAnonBtn').disabled = true;
    try {
        const entry = await api('/api/anonymize', { json: { raw_file: rawFile, boxes, checked_by: initials, confirmed: $('#confirmCheck').checked } });
        closeRedaction();
        toast(`Saved as ${entry.sketch_id}. Only this anonymized copy is sent to the models.`, 'good');
        await loadSketches(entry.sketch_id);
    } catch (e) { toast(e.message, 'bad'); }
    $('#saveAnonBtn').disabled = false;
}

// ---------------------------------------------------------------- drop zone, lightbox, keys
const drop = $('#drop');
$('#fileInput').addEventListener('change', e => e.target.files[0] && uploadFile(e.target.files[0]));
['dragenter', 'dragover'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.add('over'); }));
['dragleave', 'drop'].forEach(t => drop.addEventListener(t, e => { e.preventDefault(); drop.classList.remove('over'); }));
drop.addEventListener('drop', e => e.dataTransfer.files[0] && uploadFile(e.dataTransfer.files[0]));

document.addEventListener('click', e => {
    const img = e.target.closest('img[data-zoom]');
    if (img) { e.preventDefault(); $('#lightbox img').src = img.src; $('#lightbox').classList.remove('hidden'); }
    if (!e.target.closest('.menu')) document.querySelectorAll('.menu.open').forEach(m => m.classList.remove('open'));
});
document.addEventListener('keydown', e => {
    if (e.key === 'Escape') { $('#lightbox').classList.add('hidden'); if (image) closeRedaction(); }
    if ((e.ctrlKey || e.metaKey) && e.key === 'z' && image && document.activeElement.tagName !== 'INPUT') { e.preventDefault(); boxes.pop(); draw(); }
});

(async () => {
    try { await loadStatus(); await loadSketches(); loadAgreement(); }
    catch (e) { toast(e.message, 'bad'); }
})();
