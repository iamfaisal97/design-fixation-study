// Design Fixation Analyzer: single-page front end (no build step).
const $ = s => document.querySelector(s);
const esc = v => String(v ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const fmt = (v, d = 2) => v == null || Number.isNaN(v) ? '—' : Number(v).toFixed(d);
const MODEL_ORDER = ['gpt4o', 'claude', 'grok'];
const MODEL_NAMES = { gpt4o: 'GPT-4o', claude: 'Claude', grok: 'Grok' };
const DIM_NAMES = { structural_fixation: 'Structural fixation', functional_fixation: 'Functional fixation',
                    surface_fixation: 'Surface fixation', overall_fixation: 'Overall fixation level' };

const TYPE_NAMES = { component: 'Component', shape: 'Shape', style: 'Style', unspecified: 'Unspecified' };

let status = null, sketches = [], evaluations = {}, current = null, stopRequested = false;
let humanRatings = {}, currentRater = null, agreementReport = null;

async function api(url, options = {}) {
    if (options.json) {
        options = { method: options.method || 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(options.json) };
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
    const ref = status.reference;
    $('#referenceSelect').innerHTML = status.references.map(r =>
        `<option value="${esc(r.id)}">${esc(r.name)}${r.confirmed ? '' : ' (features not confirmed)'}</option>`).join('');
    $('#referenceSelect').value = ref.id;
    $('#referenceImage').src = `/images/reference.png?ref=${encodeURIComponent(ref.id)}&t=${Date.now()}`;
    const counted = ref.inventory.filter(e => !e.essential);
    $('#inventorySummary').textContent = `Counted features (${counted.length})`;
    $('#inventoryList').innerHTML = ref.inventory.map(e =>
        `<li><b>${esc(e.name)}</b> <span class="muted">${esc(TYPE_NAMES[e.category] || 'no type')}${e.essential ? ', essential, not counted' : ''}</span>: ${esc(e.definition)}</li>`).join('');
    $('#inventorySource').textContent = `${ref.product ? `Product: ${ref.product}. ` : ''}Feature list: ${ref.source}${ref.detected_by ? ` (proposed by ${ref.detected_by})` : ''}. "Modified" counts as fixed: ${status.count_modified_as_fixed ? 'yes' : 'no'}.`;
    $('#referenceNotice').classList.toggle('hidden', !ref.problem);
    $('#referenceNotice').innerHTML = ref.problem ? `${esc(ref.problem)} <button class="link" onclick="openFeatureEditor()">Edit features</button>` : '';
}

async function changeReference(id) {
    try {
        await api(`/api/references/${encodeURIComponent(id)}/activate`, { method: 'POST' });
        await refreshAll();
    } catch (e) { toast(e.message, 'bad'); }
}

async function refreshAll(select) {
    await loadStatus();
    await loadHuman();
    await loadSketches(select);
    loadAgreement();
}

async function loadHuman() {
    humanRatings = await api('/api/human/ratings');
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
    if (!evaluation) { box.innerHTML = `<p class="empty">Not evaluated yet. Click <b>Run three-model evaluation</b>.</p>${humanPanel(null)}`; return; }
    const inventory = evaluation.inventory;
    const sketch = sketches.find(s => s.sketch_id === current);
    box.innerHTML = `
        ${sketch && sketch.changed_since_evaluation ? '<div class="notice" style="margin:0 0 12px">This sketch was re-anonymized after this evaluation. Run it again.</div>' : ''}
        <div class="models">${MODEL_ORDER.map(k => modelCard(k, evaluation.models[k], inventory)).join('')}</div>
        ${humanPanel(evaluation)}
        ${aggregatePanel()}
        <div class="evidence"><div class="section-label" style="margin-top:0">Evidence summary</div>
            ${MODEL_ORDER.map(k => evidenceBlock(k, evaluation.models[k], inventory)).join('')}
            <p class="small muted" style="margin:8px 0 0">Evaluated ${esc(evaluation.finished.replace('T', ' '))} ·
            ${esc(evaluation.prompt_versions.dimensions)} · ${esc(evaluation.prompt_versions.features)} · hover a row for its evidence · ✎ relied on handwritten notes</p>
        </div>`;
}

// ---------------------------------------------------------------- human rater vs models
const isFixed = s => s === 'copied' || (s === 'modified' && status.count_modified_as_fixed);

function humanPanel(evaluation) {
    const records = humanRatings[current] || {};
    const raters = Object.keys(records).sort();
    if (!raters.includes(currentRater)) currentRater = raters[0] || null;
    const head = `<div class="card-head"><div><div class="section-label" style="margin:0">Human rater vs models</div>
        <div class="small muted">${raters.length ? 'Each model cell shows ✓ when it matches the human code.' : 'No human codes for this sketch yet.'}</div></div>
        <div class="row small" style="margin:0">
            ${raters.length > 1 ? `<select onchange="currentRater = this.value; renderEvaluation(evaluations[current])">${raters.map(r => `<option ${r === currentRater ? 'selected' : ''}>${esc(r)}</option>`).join('')}</select>` : ''}
            <button class="link" onclick="openHuman()">${raters.length ? 'Edit codes' : 'Enter codes'}</button>
            <button class="link" onclick="$('#humanFile').click()">Import CSV</button>
            <a class="link-a" href="/api/human/template.csv">Template</a></div></div>`;
    if (!currentRater) return `<div class="human">${head}</div>`;
    const record = records[currentRater];
    const inventory = status.reference.inventory;
    const nCounted = inventory.filter(e => !e.essential).length;
    if (!inventory.filter(e => !e.essential).every(e => record.features[e.key])) {
        const modelCount = k => evaluation?.models[k].features.status === 'success' ? evaluation.models[k].features.counts.reused : null;
        return `<div class="human">${head}
            <table><tr><th></th><th>Human (${esc(currentRater)})</th>${MODEL_ORDER.map(k => `<th>${MODEL_NAMES[k]}</th>`).join('')}</tr>
            <tr class="total"><td><b>Features reused</b></td><td><b>${record.fixation_count}</b> of ${nCounted}</td>
                ${MODEL_ORDER.map(k => { const c = modelCount(k); return c == null ? '<td class="muted">—</td>'
                    : `<td><b>${c}</b>${c === record.fixation_count ? '<span class="match" title="same count as the human">✓</span>' : '<span class="miss" title="differs from the human count">✗</span>'}</td>`; }).join('')}</tr></table>
            <p class="small muted" style="margin:6px 0 0">The rater gave only a total, so features are not compared one by one. Source: ${esc(record.source)} · saved ${esc(record.saved_at.replace('T', ' '))}${record.notes ? ` · ${esc(record.notes)}` : ''}</p></div>`;
    }
    const cell = (k, value, humanValue, tagFn) => {
        if (value == null) return '<td class="muted">—</td>';
        const same = humanValue == null ? '' : (value === humanValue ? '<span class="match" title="matches the human code">✓</span>' : '<span class="miss" title="differs from the human code">✗</span>');
        return `<td>${tagFn(value)}${same}</td>`;
    };
    const models = MODEL_ORDER.map(k => ({ key: k, answer: evaluation?.models[k] }));
    let rows = inventory.filter(e => record.features[e.key]).map(e => `<tr><td>${esc(e.name)}${e.essential ? '*' : ''}</td>
        <td>${statusTag(record.features[e.key])}</td>
        ${models.map(m => cell(e.key, m.answer?.features.status === 'success' ? m.answer.features.data.elements[e.key]?.status : null, record.features[e.key], statusTag)).join('')}</tr>`).join('');
    const dims = record.dimensions || {};
    rows += ['structural_fixation', 'functional_fixation', 'surface_fixation'].filter(k => k in dims).map(k => `<tr><td>${DIM_NAMES[k]}</td><td>${yesNo(dims[k])}</td>
        ${models.map(m => cell(k, m.answer?.dimensions.status === 'success' ? m.answer.dimensions.data[k].present : null, dims[k], yesNo)).join('')}</tr>`).join('');
    if (dims.overall_fixation) {
        const lv = l => `<span class="tag level-${esc(l)}">${esc(l.toUpperCase())}</span>`;
        rows += `<tr><td>Overall level</td><td>${lv(dims.overall_fixation)}</td>${models.map(m => cell('o', m.answer?.dimensions.status === 'success' ? m.answer.dimensions.data.overall_fixation.level : null, dims.overall_fixation, lv)).join('')}</tr>`;
    }
    const counted = inventory.filter(e => !e.essential);
    const hReused = counted.filter(e => isFixed(record.features[e.key])).length;
    const hOther = Object.values(record.other || {}).reduce((a, b) => a + b, 0);
    const summary = m => {
        if (m.answer?.features.status !== 'success') return '<td class="muted">—</td>';
        const agree = counted.filter(e => m.answer.features.data.elements[e.key]?.status === record.features[e.key]).length;
        return `<td><b>${m.answer.features.counts.reused}</b> reused · ${agree}/${counted.length} codes agree</td>`;
    };
    rows += `<tr class="total"><td><b>Features reused</b></td><td><b>${hReused}</b> of ${counted.length}${hOther ? ` · +${hOther} other` : ''}</td>${models.map(summary).join('')}</tr>`;
    return `<div class="human">${head}
        <table><tr><th>Feature</th><th>Human (${esc(currentRater)})</th>${MODEL_ORDER.map(k => `<th>${MODEL_NAMES[k]}</th>`).join('')}</tr>${rows}</table>
        <p class="small muted" style="margin:6px 0 0">Source: ${esc(record.source)} · saved ${esc(record.saved_at.replace('T', ' '))}${record.notes ? ` · ${esc(record.notes)}` : ''}</p></div>`;
}

function selectHtml(name, options, value, blank) {
    return `<select data-key="${esc(name)}">${blank ? `<option value="">${blank}</option>` : ''}${options.map(o => `<option value="${esc(o)}" ${o === value ? 'selected' : ''}>${esc(o)}</option>`).join('')}</select>`;
}

function openHuman() {
    if (!current) return;
    const record = (humanRatings[current] || {})[currentRater] || { features: {}, other: {}, dimensions: {} };
    $('#humanSub').textContent = `Sketch ${current} · reference: ${status.reference.name}`;
    $('#humanRater').value = currentRater || localStorage.getItem('rater') || '';
    $('#humanCount').value = record.fixation_count ?? '';
    $('#humanFeatures').innerHTML = status.reference.inventory.map(e =>
        `<label>${esc(e.name)}${e.essential ? '*' : ''} ${selectHtml(e.key, ['absent', 'modified', 'copied'], record.features[e.key], e.essential ? '(not coded)' : 'choose…')}</label>`).join('');
    $('#humanOther').innerHTML = status.categories.map(c =>
        `<label>${TYPE_NAMES[c]} <input type="number" min="0" step="1" data-key="other_${c}" value="${record.other?.[c] ?? 0}"></label>`).join('');
    const d = record.dimensions || {};
    const yn = v => v === true ? 'yes' : v === false ? 'no' : '';
    $('#humanDims').innerHTML = ['structural_fixation', 'functional_fixation', 'surface_fixation'].map(k =>
        `<label>${DIM_NAMES[k].replace(' fixation', '')} ${selectHtml(k, ['yes', 'no'], yn(d[k]), '—')}</label>`).join('')
        + `<label>Overall level ${selectHtml('overall_fixation', ['none', 'low', 'moderate', 'high'], d.overall_fixation, '—')}</label>`;
    $('#humanNotes').value = record.notes || '';
    $('#humanModal').classList.remove('hidden');
}

async function saveHuman() {
    const payload = { sketch_id: current, rater: $('#humanRater').value.trim(), notes: $('#humanNotes').value };
    document.querySelectorAll('#humanModal [data-key]').forEach(el => payload[el.dataset.key] = el.value);
    try {
        const record = await api('/api/human/ratings', { json: payload });
        localStorage.setItem('rater', record.rater);
        currentRater = record.rater;
        $('#humanModal').classList.add('hidden');
        toast('Human codes saved.', 'good');
        await loadHuman();
        renderEvaluation(evaluations[current]);
        loadAgreement();
    } catch (e) { toast(e.message, 'bad'); }
}

$('#humanFile').addEventListener('change', async e => {
    const file = e.target.files[0];
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    try {
        const result = await api('/api/human/import', { method: 'POST', body: form });
        toast(`Imported ${result.imported} human rating(s).`, 'good');
        await loadHuman();
        renderEvaluation(current ? evaluations[current] : null);
        loadAgreement();
    } catch (err) { toast(err.message, 'bad'); }
    e.target.value = '';
});

// ---------------------------------------------------------------- reference designs
let editRows = [];

function openNewReference() {
    $('#newRefName').value = ''; $('#newRefFile').value = ''; $('#newRefCheck').checked = false;
    $('#newRefModal').classList.remove('hidden');
}

async function saveNewReference() {
    const file = $('#newRefFile').files[0];
    if (!file) { toast('Choose an image', 'bad'); return; }
    const form = new FormData();
    form.append('file', file);
    form.append('name', $('#newRefName').value);
    form.append('no_personal_data', $('#newRefCheck').checked ? 'true' : 'false');
    $('#newRefBtn').disabled = true;
    try {
        await api('/api/references', { method: 'POST', body: form });
        $('#newRefModal').classList.add('hidden');
        await refreshAll();
        openFeatureEditor();
        detectFeatures();
    } catch (e) { toast(e.message, 'bad'); }
    $('#newRefBtn').disabled = false;
}

function openFeatureEditor() {
    const ref = status.reference;
    editRows = ref.inventory.map(e => ({ ...e }));
    $('#featureSub').textContent = `${ref.name}${ref.builtin ? ' · built-in' : ''} · ${ref.source}`;
    $('#featureImage').src = $('#referenceImage').src;
    $('#productInput').value = ref.product || '';
    $('#featureInitials').value = localStorage.getItem('initials') || '';
    const withKey = MODEL_ORDER.filter(m => status.models[m].api_key);
    $('#detectModel').innerHTML = withKey.map(m => `<option value="${m}">${MODEL_NAMES[m]} (${esc(status.models[m].model_id)})</option>`).join('');
    renderFeatureRows();
    $('#featureModal').classList.remove('hidden');
}

function renderFeatureRows() {
    $('#featureRows').innerHTML = editRows.map((e, i) => `<tr>
        <td class="muted">${i + 1}</td>
        <td><input type="text" value="${esc(e.name)}" oninput="editRows[${i}].name = this.value"></td>
        <td class="lbl"><input type="text" value="${esc(e.label)}" oninput="editRows[${i}].label = this.value"></td>
        <td><select onchange="editRows[${i}].category = this.value">${status.categories.map(c => `<option value="${c}" ${c === e.category ? 'selected' : ''}>${TYPE_NAMES[c]}</option>`).join('')}${e.category ? '' : '<option value="" selected>—</option>'}</select></td>
        <td style="text-align:center"><input type="checkbox" ${e.essential ? 'checked' : ''} onchange="editRows[${i}].essential = this.checked"></td>
        <td><textarea rows="2" oninput="editRows[${i}].definition = this.value">${esc(e.definition)}</textarea></td>
        <td><button class="link" title="Remove" onclick="editRows.splice(${i}, 1); renderFeatureRows()">✕</button></td></tr>`).join('')
        || '<tr><td colspan="7" class="muted">No features yet. Detect them with AI or add them by hand.</td></tr>';
}

async function detectFeatures() {
    const model = $('#detectModel').value;
    if (!model) { toast('No model with an API key', 'bad'); return; }
    $('#detectBtn').disabled = true;
    $('#detectBtn').textContent = 'Detecting…';
    try {
        const proposal = await api(`/api/references/${encodeURIComponent(status.reference.id)}/detect`, { json: { model } });
        editRows = proposal.inventory.map(e => ({ ...e, key: '' }));
        if (!$('#productInput').value.trim()) $('#productInput').value = proposal.product;
        renderFeatureRows();
        $('#detectNote').textContent = `${MODEL_NAMES[model]} proposed ${editRows.length} features (${editRows.filter(e => e.essential).length} essential). Check every row before you confirm.`;
    } catch (e) { toast(e.message, 'bad'); }
    $('#detectBtn').disabled = false;
    $('#detectBtn').textContent = 'Detect features with AI';
}

async function saveFeatures() {
    const initials = $('#featureInitials').value.trim();
    localStorage.setItem('initials', initials);
    $('#saveFeaturesBtn').disabled = true;
    try {
        await api(`/api/references/${encodeURIComponent(status.reference.id)}/features`, {
            method: 'PUT', json: { product: $('#productInput').value, inventory: editRows, confirmed_by: initials } });
        $('#featureModal').classList.add('hidden');
        toast('Feature list confirmed.', 'good');
        await refreshAll(current);
    } catch (e) { toast(e.message, 'bad'); }
    $('#saveFeaturesBtn').disabled = false;
}

// ---------------------------------------------------------------- running
function setBusy(busy) {
    ['#runBtn', '#runAllBtn', '#sketchSelect', '#referenceSelect'].forEach(s => $(s).disabled = busy || (s === '#runBtn' && !current));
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
        catch (e) { failures++; toast(`${id}: ${e.message}`, 'bad'); if (/API key|anonymized|feature list/.test(e.message)) break; }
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
    agreementReport = report.empty ? null : report;
    if (current && evaluations[current]) renderEvaluation(evaluations[current]);
    if (report.empty) { $('#agreement').innerHTML = `<p class="empty" style="padding:24px 0">${esc(report.reason)}</p>`; return; }
    const d = report.dimensions, f = report.features;
    const n = report.sketch_ids.length;
    $('#agreementSub').textContent = `All ${n} sketches evaluated against this reference (not only the selected one) · Fleiss' κ across three models · bootstrap 95% CI, ${report.bootstrap.iterations} resamples of sketches`;
    if (n < report.min_sketches) {
        const older = report.excluded_other_inventory
            ? ` ${report.excluded_other_inventory} older evaluation(s) used an earlier feature list; run those sketches again to include them.` : '';
        $('#agreementSub').textContent = 'Pools every sketch evaluated against this reference';
        $('#agreement').innerHTML = `<p class="empty" style="padding:24px 0">Study-level statistics appear once at least ${report.min_sketches} sketches are evaluated
            (now ${n}${n ? `: ${esc(report.sketch_ids.join(', '))}` : ''}).${older}</p>`;
        return;
    }
    const names = Object.fromEntries((status?.reference.inventory || []).map(e => [e.key, e.name]));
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
                ${MODEL_ORDER.map(m => `<td class="num">${fmt(d.items[k].prevalence_pct[m], 1)}%</td>`).join('')}</tr>`).join('')}</table>
        ${humanSection(report.human)}
        ${typesSection(report.types, names)}`;
}

const ci = c => c ? `${fmt(c[0])} to ${fmt(c[1])}` : '—';
const kcell = s => s ? `<td class="num" title="95% CI ${ci(s.ci95)} · n = ${s.n}">${fmt(s.kappa, 3)} <span class="muted small">${esc(s.interpretation)}</span></td>` : '<td class="num muted">—</td>';

function humanSection(human) {
    const raters = Object.keys(human || {});
    const head = `<div class="section-label" style="margin-top:22px">Models vs human rater</div>`;
    if (!raters.length) return `${head}<p class="small muted">No human ratings for this reference yet. Use <b>Export results ▾ → Human ratings</b> to download the template and import the rater's codes, or enter them under a sketch.</p>`;
    return head + raters.map(rater => {
        const h = human[rater];
        const dimKeys = ['structural_fixation', 'functional_fixation', 'surface_fixation', 'overall_fixation']
            .filter(k => MODEL_ORDER.some(m => h.models[m].dimensions[k]));
        return `<p class="small" style="margin:6px 0">Rater <b>${esc(rater)}</b>: ${h.n_sketches} sketch(es) rated and evaluated${h.n_rated > h.n_sketches ? ` (${h.n_rated - h.n_sketches} rated but not evaluated yet)` : ''} ·
            human fixation score ${fmt(h.human.fixation_score_pct, 1)}%, mean ${fmt(h.human.mean_reused)} features reused ·
            Fleiss' κ of all four on feature codes ${fmt(h.all_four.kappa, 3)} (${esc(h.all_four.interpretation)}, ${h.all_four.n_sketches} sketches)</p>
        <table><tr><th>Model vs ${esc(rater)}</th><th class="num">Feature codes κ</th><th class="num">Codes agree</th><th class="num">Fixated yes/no κ</th>
            <th class="num">Count α</th><th class="num">Mean |Δ count|</th>${dimKeys.map(k => `<th class="num">${DIM_NAMES[k].replace(' fixation', '').replace(' level', '')} κ</th>`).join('')}</tr>
            ${MODEL_ORDER.map(m => { const r = h.models[m]; return `<tr><td>${MODEL_NAMES[m]} <span class="muted small">(${r.n_sketches})</span></td>
                ${kcell(r.features)}<td class="num">${fmt(r.features.agree_pct, 1)}%</td>${kcell(r.fixated)}
                <td class="num">${fmt(r.count_alpha_interval, 3)}</td><td class="num">${fmt(r.count_mean_abs_diff)}</td>
                ${dimKeys.map(k => kcell(r.dimensions[k])).join('')}</tr>`; }).join('')}
            <tr><td colspan="${6 + dimKeys.length}" class="muted small">Cohen's κ between each model and the rater (hover for the 95% CI); feature codes pooled over sketches × features; count α = Krippendorff interval on features reused per sketch.</td></tr></table>`;
    }).join('');
}

function typesSection(types, names) {
    if (!types || !types.sources.some(s => s.n_sketches)) return '';
    const label = s => s.kind === 'human' ? `Human (${esc(s.key)})` : MODEL_NAMES[s.key];
    const sources = types.sources.filter(s => s.n_sketches);
    const bar = (s, pct) => `<div class="barline"><span>${label(s)}</span><div class="track"><div class="fill ${s.kind === 'human' ? 'rater' : s.key}" style="width:${pct ?? 0}%"></div></div><span class="num">${fmt(pct, 0)}%</span></div>`;
    return `<div class="section-label" style="margin-top:22px">Types of fixed features per tool</div>
        <p class="small muted" style="margin:0 0 8px">Fixed features (reference features and other reused elements) grouped by type: component, shape, style. "Modified" counts as fixed: ${status.count_modified_as_fixed ? 'yes' : 'no'}.</p>
        <table><tr><th>Type</th>${sources.map(s => `<th class="num">${label(s)} <span class="muted">(n=${s.n_sketches})</span></th>`).join('')}</tr>
            ${types.categories.map(c => `<tr><td>${esc(TYPE_NAMES[c] || c)}</td>${sources.map(s => { const v = types.by_type[c][s.key];
                return `<td class="num" title="${v.total} in total">${fmt(v.mean)} <span class="muted small">per sketch · ${fmt(v.sketches_pct, 0)}% of sketches</span></td>`; }).join('')}</tr>`).join('')}</table>
        <div class="section-label" style="margin-top:14px">How often each feature was coded fixed (% of sketches)</div>
        <div class="two" style="margin-top:4px">${Object.entries(types.by_feature).map(([k, per]) => `<div><div class="small"><b>${esc(names[k] || k)}</b></div>
            <div class="bars">${sources.map(s => bar(s, per[s.key])).join('')}</div></div>`).join('')}</div>`;
}

// ---------------------------------------------------------------- aggregate agreement (per sketch + all sketches)
function aggregatePanel() {
    if (!agreementReport) return '';
    const all = agreementReport.aggregate.all, mine = agreementReport.aggregate.sketches[current];
    const head = '<div class="section-label" style="margin:0 0 6px">Average agreement</div>';
    if (!mine) return `<div class="human">${head}<p class="small muted" style="margin:0">This evaluation used an earlier feature list. Run the sketch again to include it.</p></div>`;
    const pct = s => s.agree_pct == null ? '<td class="num muted">—</td>' : `<td class="num"><b>${fmt(s.agree_pct, 0)}%</b></td>`;
    return `<div class="human">${head}
        <table class="aggregate"><tr><th></th><th class="num">This sketch</th><th class="num">All sketches</th></tr>
            <tr><td>Between the three models</td>${pct(mine.models)}${pct(all.models)}</tr>
            <tr><td>Between the models and the human</td>${pct(mine.human)}${pct(all.human)}</tr></table>
        <p class="small muted" style="margin:6px 0 0">Share of pairs that give the same fixation count (features reused out of ${status.reference.inventory.filter(e => !e.essential).length}).
            All sketches: ${all.models.n_sketches} evaluated, ${all.human.n_sketches} with human ratings.</p></div>`;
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
    if (e.key === 'Escape') {
        if (!$('#lightbox').classList.contains('hidden')) { $('#lightbox').classList.add('hidden'); return; }
        if (image) closeRedaction();
        ['#newRefModal', '#featureModal', '#humanModal'].forEach(m => $(m).classList.add('hidden'));
    }
    if ((e.ctrlKey || e.metaKey) && e.key === 'z' && image && document.activeElement.tagName !== 'INPUT') { e.preventDefault(); boxes.pop(); draw(); }
});

(async () => {
    try { await refreshAll(); }
    catch (e) { toast(e.message, 'bad'); }
})();
