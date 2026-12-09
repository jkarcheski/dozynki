// DOZYNKI label comparison: confusion matrix of two label sources (labelers, ALeRCE classifiers, Fink CATS, Lasair Sherlock, TNS types, SELDON fits by model version). Plain JS, no build step.

const STORE_KEY = "dozynki.compare.v1";

let CFG = null;
let state = null;
let result = null;
let selected = null; // {row, col} or null for every disagreement
let evalToken = 0;

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const num = (v, d = 3) => (v === null || v === undefined ? "—" : v.toFixed(d));
const srcLabel = (id) => CFG.sources.find((s) => s.id === id)?.label ?? id;

function toast(msg, ms = 3000) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), ms);
}

async function api(path, body) {
  const r = await fetch(path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
  if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 300)}`);
  return r.json();
}

// ---------- state ----------

function defaultState() {
  const labels = CFG.sources.filter((s) => s.kind === "label");
  const alerce = CFG.sources.filter((s) => s.kind === "alerce").sort((a, b) => b.n - a.n || b.id.localeCompare(a.id));
  const ref = labels[0]?.id ?? CFG.sources[0]?.id;
  const comp = alerce[0]?.id ?? CFG.sources.find((s) => s.id !== ref)?.id;
  return { ref, comp, view: "class", norm: "row", min_prob: 0, include_alt: false, all_sources: false, object_list: "", vetted: "", survey: "lsst" };
}

function loadState() {
  const ids = new Set(CFG.sources.map((s) => s.id));
  try {
    const saved = JSON.parse(localStorage.getItem(STORE_KEY));
    if (saved) {
      const s = { ...defaultState(), ...saved };
      if (ids.has(s.ref) && ids.has(s.comp)) return s;
    }
  } catch (e) { /* storage blocked or corrupt: start fresh */ }
  return defaultState();
}

function saveState() {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(state)); } catch (e) { /* not essential */ }
}

const request = () => ({
  ref: state.ref, comp: state.comp, view: state.view, min_prob: state.min_prob,
  include_alt: state.include_alt, ...Population.params(state),
});

// ---------- settings ----------

function renderSettings() {
  const opts = (cur) => CFG.sources.map((s) =>
    `<option value="${esc(s.id)}" ${s.id === cur ? "selected" : ""}>${esc(s.label)} (${s.n})</option>`).join("");
  $("#ref").innerHTML = opts(state.ref);
  $("#comp").innerHTML = opts(state.comp);
  document.querySelectorAll("#view button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.view));
  document.querySelectorAll("#norm button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.norm));
  $("#min-prob").value = state.min_prob;
  $("#include-alt").checked = state.include_alt;
}

let debounce = null;
function changed() {
  saveState();
  renderSettings();
  selected = null;
  clearTimeout(debounce);
  debounce = setTimeout(run, 150);
}

async function run() {
  const token = ++evalToken;
  const cards = [[$("#matrix"), "Comparing the two sources…"], [$("#summary"), "Scoring every source against the reference…"]]
    .map(([el, msg]) => { const card = el.closest(".card"); Harvest.wait(card, msg); return card; });
  try {
    const [res, summary] = await Promise.all([api("/api/compare", request()), api("/api/compare/summary", request())]);
    if (token !== evalToken) return; // a newer request superseded this one
    result = res;
    $("#err").textContent = "";
    renderAll();
    renderSummary(summary);
  } catch (e) {
    if (token !== evalToken) return;
    result = null;
    $("#err").textContent = e.message;
    for (const id of ["#matrix", "#metrics", "#per-class", "#cell", "#pop", "#summary"]) $(id).innerHTML = "";
  } finally {
    if (token === evalToken) cards.forEach(Harvest.done);
  }
}

// ---------- rendering ----------

function renderAll() {
  const excl = Object.entries(result.excluded).map(([k, n]) => `${n} ${k}`).join(", ");
  $("#pop").innerHTML = `<b>${result.n}</b> objects classified by both` + (excl ? ` · excluded ${esc(excl)}` : "");
  renderMatrix();
  renderMetrics();
  renderPerClass();
  renderCell();
}

function axisLabel(key, mapsTo) {
  const m = mapsTo[key];
  return `${esc(key)}${m && m !== key ? `<span class="maps">→ ${esc(m)}</span>` : ""}`;
}

function renderMatrix() {
  const { rows, cols, matrix, row_maps_to: rmap, col_maps_to: cmap } = result;
  const rowTot = matrix.map((r) => r.reduce((a, b) => a + b, 0));
  const colTot = cols.map((_, j) => matrix.reduce((a, r) => a + r[j], 0));
  const max = Math.max(1, ...matrix.flat());
  const head = `<tr><th class="axis" colspan="2" style="text-align:right" title="rows: ${esc(srcLabel(result.ref))} · columns: ${esc(srcLabel(result.comp))}">compared →<br>↓ reference</th>
    ${cols.map((c) => `<th>${axisLabel(c, cmap)}</th>`).join("")}<th class="axis">total</th></tr>`;
  const body = rows.map((r, i) => `<tr><th colspan="2" style="text-align:right">${axisLabel(r, rmap)}</th>` + cols.map((c, j) => {
    const n = matrix[i][j];
    const frac = state.norm === "row" ? n / (rowTot[i] || 1) : state.norm === "col" ? n / (colTot[j] || 1) : n / max;
    const pct = Math.round(frac * 85);
    const agree = rmap[r] === cmap[c];
    const sel = selected && selected.row === r && selected.col === c;
    const sub = state.norm === "count" ? "" : `<span class="sub">${n ? (100 * frac).toFixed(0) + "%" : ""}</span>`;
    const tip = `${r} → ${c}: ${n} objects · ${(100 * n / (rowTot[i] || 1)).toFixed(1)}% of row, ${(100 * n / (colTot[j] || 1)).toFixed(1)}% of column`;
    return `<td class="c ${agree ? "agree" : ""} ${sel ? "sel" : ""} ${pct > 50 ? "dark" : ""}" data-r="${esc(r)}" data-c="${esc(c)}" title="${esc(tip)}"
      style="background:color-mix(in srgb, var(--series-1) ${pct}%, var(--card));${pct > 50 ? "color:#fff" : ""}">${n || ""}${sub}</td>`;
  }).join("") + `<td class="tot">${rowTot[i]}</td></tr>`).join("");
  const foot = `<tr><th colspan="2" class="axis" style="text-align:right">total</th>${colTot.map((n) => `<td class="tot">${n}</td>`).join("")}<td class="tot">${result.n}</td></tr>`;
  $("#matrix").innerHTML = head + body + foot;
  $("#matrix").querySelectorAll("td.c").forEach((td) => (td.onclick = () => {
    selected = { row: td.dataset.r, col: td.dataset.c };
    renderMatrix();
    renderCell();
  }));
}

function metricCell(m) {
  if (!m || m.value === null) return `<td class="num">— <span class="ci">(${m ? `${m.k}/${m.n}` : ""})</span></td>`;
  return `<td class="num">${num(m.value)} <span class="ci">[${num(m.ci95[0])}, ${num(m.ci95[1])}] (${m.k}/${m.n})</span></td>`;
}

function renderMetrics() {
  const r = result;
  $("#metrics").innerHTML = `
    <tr><th title="objects whose classes map to the same thing">Accuracy (agreement)</th>${metricCell(r.accuracy)}</tr>
    ${state.include_alt ? `<tr><th title="also agree when a could-also-be class matches">… incl. could-also-be</th>${metricCell(r.accuracy_alt)}</tr>` : ""}
    <tr><th title="agreement beyond what the two class distributions give by chance; 0 = chance, 1 = perfect">Cohen's κ</th><td class="num">${num(r.kappa)}</td></tr>`;
}

function renderPerClass() {
  const entries = Object.entries(result.per_class);
  $("#per-class").innerHTML = `<tr><th>class</th><th class="num" title="reference objects in this class">ref n</th><th class="num" title="compared objects in this class">comp n</th>
    <th class="num" title="of the reference's objects in this class, the share the compared source also puts there">recall</th>
    <th class="num" title="of the compared source's objects in this class, the share the reference agrees with">precision</th><th class="num">F1</th></tr>` +
    entries.map(([k, c]) => `<tr><td>${esc(k)}</td><td class="num">${c.n_ref}</td><td class="num">${c.n_comp}</td>
      ${metricCell(c.recall)}${metricCell(c.precision)}<td class="num">${num(c.f1)}</td></tr>`).join("");
}

function renderSummary(all) {
  const rows = all.filter((s) => s.n);
  const none = all.length - rows.length;
  $("#summary").innerHTML = `<tr><th>source</th><th class="num">n shared</th><th class="num">accuracy</th>
    ${state.include_alt ? `<th class="num">incl. could-also-be</th>` : ""}<th class="num">κ</th></tr>` +
    rows.map((s) => `<tr class="clickable ${s.id === state.comp ? "chosen" : ""}" data-id="${esc(s.id)}"><td>${esc(s.label)}</td><td class="num">${s.n}</td>
      ${s.n ? metricCell(s.accuracy) : "<td class='num'>—</td>"}${state.include_alt ? (s.n ? metricCell(s.accuracy_alt) : "<td></td>") : ""}
      <td class="num">${num(s.kappa)}</td></tr>`).join("") +
    (none ? `<tr><td colspan="5" class="hint">${none} other source${none > 1 ? "s" : ""} share no comparable objects with the reference.</td></tr>` : "");
  $("#summary").querySelectorAll("tr[data-id]").forEach((tr) => (tr.onclick = () => { state.comp = tr.dataset.id; changed(); }));
}

const topProbs = (probs) => probs
  ? Object.entries(probs).sort((a, b) => b[1] - a[1]).slice(0, 3).map(([k, p]) => `${esc(k)} ${p.toFixed(2)}`).join(", ")
  : "";

function renderCell() {
  const objs = result.objects.filter((o) => selected ? o.row === selected.row && o.col === selected.col : !o.agree);
  // most confident broker calls first: those are the disagreements most worth a second look
  objs.sort((a, b) => (b.comp_p ?? b.ref_p ?? 0) - (a.comp_p ?? a.ref_p ?? 0) || a.object_id.localeCompare(b.object_id));
  $("#cell-title").textContent = selected
    ? `${selected.row} → ${selected.col} (${objs.length})`
    : `All disagreements (${objs.length})`;
  const hasProbs = result.objects.some((o) => o.comp_probs || o.ref_probs);
  const lab = (cls, sub, alt) => esc(cls) + (sub ? ` · ${esc(sub)}` : "") + (alt?.length ? ` <span class="muted">(or ${esc(alt.join(", "))})</span>` : "");
  $("#cell").innerHTML = objs.length
    ? `<tr><th>object</th><th>reference</th><th>compared</th>${hasProbs ? "<th>top probabilities</th>" : ""}</tr>` + objs.map((o) =>
        `<tr><td><a href="/vet?object=${encodeURIComponent(o.object_id)}" target="_blank">${esc(o.object_id)}</a></td>
          <td>${lab(o.row, o.ref_subclass, o.ref_alt)}</td><td>${lab(o.col, null, o.comp_alt)}</td>
          ${hasProbs ? `<td>${topProbs(o.comp_probs || o.ref_probs)}</td>` : ""}</tr>`).join("")
    : `<tr><td class="hint">${selected ? "No objects in this cell." : "The two sources agree on every object."}</td></tr>`;
}

// ---------- setup ----------

async function init() {
  CFG = await api("/api/compare/config");
  if (CFG.sources.length < 2) {
    $("#err").textContent = "Need at least two label sources: label some objects first.";
    return;
  }
  state = loadState();
  renderSettings();
  $("#ref").onchange = (e) => { state.ref = e.target.value; changed(); };
  $("#comp").onchange = (e) => { state.comp = e.target.value; changed(); };
  $("#swap").onclick = () => { [state.ref, state.comp] = [state.comp, state.ref]; changed(); };
  document.querySelectorAll("#view button").forEach((b) => (b.onclick = () => { state.view = b.dataset.v; changed(); }));
  document.querySelectorAll("#norm button").forEach((b) => (b.onclick = () => {
    state.norm = b.dataset.v;
    saveState();
    renderSettings();
    if (result) renderMatrix();
  }));
  $("#min-prob").oninput = (e) => {
    const v = Number(e.target.value);
    if (e.target.value === "" || !Number.isFinite(v)) return;
    state.min_prob = v;
    saveState();
    clearTimeout(debounce);
    debounce = setTimeout(run, 250);
  };
  $("#include-alt").onchange = (e) => { state.include_alt = e.target.checked; changed(); };
  Population.mount($("#population"), state, (p) => { Object.assign(state, p); changed(); runRedshift(); });
  for (const [sel, key] of [["#rz-ref", "rz_ref"], ["#rz-version", "rz_version"], ["#rz-fit", "rz_fit"], ["#rz-grade", "rz_grade"]]) {
    $(sel).onchange = (e) => { state[key] = e.target.value; saveState(); runRedshift(); };
  }
  runRedshift();
  $("#show-all-dis").onclick = () => { selected = null; if (result) { renderMatrix(); renderCell(); } };
  // the tab bar's search box: select the matrix cell the object is in, and mark it in the cell's list
  window.onFind = (hit) => {
    const o = result?.objects.find((x) => x.object_id === hit.object_id);
    if (!o) return "isn't among the objects both sources label here";
    selected = { row: o.row, col: o.col };
    renderMatrix();
    renderCell();
    Find.mark(o.object_id);
    return null;
  };
  await run();
}

init().catch((e) => ($("#err").textContent = e.message));


// ---------- SELDON's redshift against a measured one (compare.redshifts) ----------

let rzToken = 0;
const pct = (m) => (m && m.value != null ? `${(100 * m.value).toFixed(0)}%` : "—");
const pctCi = (m) => (m && m.value != null ? `${pct(m)} <span class="ci">[${(100 * m.ci95[0]).toFixed(0)}–${(100 * m.ci95[1]).toFixed(0)}%] (${m.k}/${m.n})</span>` : "—");
const signed = (v) => (v == null ? "—" : `${v >= 0 ? "+" : ""}${v.toFixed(3)}`);

async function runRedshift() {
  const token = ++rzToken;
  const card = $("#rz-card");
  Harvest.wait(card, "Comparing SELDON's redshifts…");
  try {
    const out = await api("/api/compare/redshift", {
      version: state.rz_version || null, fit: state.rz_fit || "all", reference: state.rz_ref || "spec", grade: state.rz_grade || "any",
      ...Population.params(state),
    });
    if (token !== rzToken) return;
    $("#rz-err").textContent = "";
    renderRedshift(out);
  } catch (e) {
    if (token === rzToken) $("#rz-err").textContent = e.message;
  } finally {
    if (token === rzToken) Harvest.done(card);
  }
}

function rzStatsRow(label, s) {
  if (!s.n) return `<tr><td>${esc(label)}</td><td class="num">0</td><td colspan="4"></td></tr>`;
  return `<tr><td>${esc(label)}</td><td class="num">${s.n}</td><td class="num">${signed(s.bias)}</td><td class="num">${s.nmad.toFixed(3)}</td>`
    + `<td class="num">${pct(s.outliers)}</td><td class="num">${pct(s.in68)}</td></tr>`;
}
const RZ_HEAD = `<tr><th></th><th class="num">n</th><th class="num" title="median dz">bias</th><th class="num" title="robust scatter of dz">NMAD</th>`
  + `<th class="num" title="|dz| > 0.15">outliers</th><th class="num" title="ref within SELDON's 68% range; 68% if its uncertainty were right">in 68%</th></tr>`;

function renderRedshift(out) {
  const opt = (pairs, cur) => pairs.map(([v, l]) => `<option value="${esc(v)}"${v === cur ? " selected" : ""}>${esc(l)}</option>`).join("");
  $("#rz-ref").innerHTML = opt(Object.entries(out.references), out.reference);
  $("#rz-version").innerHTML = opt(out.versions.map((v) => [v, v]), out.version);
  $("#rz-fit").innerHTML = opt(Object.entries(out.fits).map(([k, l]) => [k, `${l} fit`]), out.fit);
  $("#rz-grade").innerHTML = opt([["any", "any"], ["good_fair", "good or fair"], ["good", "good only"]], out.grade);
  const cuts = out.grade_cuts;
  $("#rz-grade-note").textContent = `(detections' median |r|: good ≤ ${cuts.good}, fair ≤ ${cuts.poor}, poor above; every grade, whatever "fits" keeps)`;
  $("#rz-grades").innerHTML = RZ_HEAD + out.by_grade.map((b) => rzStatsRow(b.label, b)).join("");
  const s = out.stats, ref = out.references[out.reference];
  if (!out.version) { $("#rz-summary").innerHTML = `<span class="muted">No SELDON fits yet.</span>`; return; }
  $("#rz-summary").innerHTML = !s.n
    ? `<span class="muted">None of the ${out.n_fitted} objects with a SELDON ${esc(out.version)} redshift ${esc(Population.phrase(state))} has a ${esc(ref)}${out.grade !== "any" ? " and a fit that grade" : ""}.</span>`
    : `<b>${s.n}</b> of ${out.n_fitted} objects with a SELDON redshift have a ${esc(ref)}${out.grade !== "any" ? ` and a ${out.grade === "good" ? "good" : "good or fair"} fit` : ""} · `
      + `bias <b>${signed(s.bias)}</b> · NMAD <b>${s.nmad.toFixed(3)}</b> · outliers (|dz| &gt; ${out.outlier}) <b>${pctCi(s.outliers)}</b> · `
      + `${esc(ref)} inside SELDON's 68% range <b>${pctCi(s.in68)}</b> · median z: ${s.median_ref.toFixed(3)} measured, ${s.median_seldon.toFixed(3)} SELDON`;
  $("#rz-points").innerHTML = RZ_HEAD + out.by_points.map((b) => rzStatsRow(b.label, b)).join("");
  $("#rz-labels").innerHTML = RZ_HEAD + out.by_label.map((b) => rzStatsRow(b.label, b)).join("");
  $("#rz-objects").innerHTML = `<tr><th>object</th><th>label</th><th>TNS</th><th class="num">measured z</th><th>from</th><th class="num">SELDON z [68%]</th><th class="num">dz</th><th class="num">points</th>`
    + `<th>fit</th><th class="num" title="median |residual| of the detections, in their own errors">med |r|</th><th class="num" title="detections within 3σ of the curve">≤3σ</th>`
    + `<th class="num" title="detections inside SELDON's 68% band">in band</th><th class="num" title="chi-squared per point, over every point given">χ²/pt</th></tr>`
    + out.objects.slice(0, 300).map((o) => `<tr><td><a href="/vet?object=${encodeURIComponent(o.object_id)}" target="_blank">${esc(o.object_id)}</a></td>`
      + `<td>${esc(o.klass ?? "—")}</td><td>${o.tns_name ? `${esc(o.tns_name)} ${esc(o.tns_type ?? "")}` : ""}</td><td class="num">${o.ref.toFixed(3)}</td>`
      + `<td>${esc(out.references[o.ref_source] || o.ref_source)}</td><td class="num">${o.z.toFixed(3)} <span class="ci">[${o.lo?.toFixed(2) ?? "—"}–${o.hi?.toFixed(2) ?? "—"}]</span></td>`
      + `<td class="num">${signed(o.dz)}</td><td class="num">${o.n_points ?? "—"}</td>${rzFitCells(o)}</tr>`).join("")
    + (out.objects.length > 300 ? `<tr><td colspan="13" class="hint">the 300 farthest off of ${out.objects.length}</td></tr>` : "");
  renderRedshiftPlot(out);
}

const GRADE_PILL = { good: "", fair: "warn", poor: "bad" };
const rzPill = (g) => (g ? `<span class="pill ${GRADE_PILL[g]}">${g}</span>` : `<span class="muted" title="its light curve has grown since the fit">—</span>`);
const share = (v) => (v == null ? "—" : `${Math.round(100 * v)}%`);
function rzFitCells(o) {
  const q = o.quality || {};
  return `<td>${rzPill(o.grade)}</td><td class="num">${q.med_abs_r_det != null ? q.med_abs_r_det.toFixed(1) : "—"}</td>`
    + `<td class="num">${share(q.within3_det)}</td><td class="num">${share(q.in_band_det)}</td><td class="num">${o.chi2 != null ? fmtBig(o.chi2) : "—"}</td>`;
}
const fmtBig = (v) => (v >= 1000 ? v.toExponential(1) : v >= 10 ? v.toFixed(0) : v.toFixed(1));

function renderRedshiftPlot(out) {
  const css = getComputedStyle(document.documentElement);
  const v = (n) => css.getPropertyValue(n).trim();
  const objs = out.objects;
  if (!objs.length) { Plotly.purge("rz-plot"); $("#rz-plot").innerHTML = ""; $("#rz-off").textContent = ""; return; }
  // the axes fit 97% of the redshifts, not SELDON's 68% ranges or a few far-off guesses, which would squash every
  // point into a corner; the rest are counted under the plot (zoom out, or double-click, to see them)
  const zs = objs.flatMap((o) => [o.ref, o.z]).sort((a, b) => a - b);
  const top = Math.max(zs[Math.min(zs.length - 1, Math.floor(0.97 * zs.length))], 0.1) * 1.15;
  const off = objs.filter((o) => o.ref > top || o.z > top);
  $("#rz-off").textContent = off.length ? `${off.length} object${off.length > 1 ? "s" : ""} off the plot (SELDON z up to ${Math.max(...off.map((o) => o.z)).toFixed(2)}, measured up to ${Math.max(...off.map((o) => o.ref)).toFixed(2)}): zoom out to see ${off.length > 1 ? "them" : "it"}.` : "";
  const far = Math.max(...zs) * 1.1;  // the guide lines run past the plot, for zooming out
  const line = (f, dash, name) => ({ x: [0, far], y: [f(0), f(far)], mode: "lines", type: "scatter", hoverinfo: "skip", name,
                                     line: { color: v("--muted"), width: 1, dash }, showlegend: false });
  const traces = [line((z) => z, "solid", "equal"), line((z) => z + out.outlier * (1 + z), "dot", "+0.15"), line((z) => z - out.outlier * (1 + z), "dot", "−0.15")];
  const groups = {};
  // poor fits last in each group: Plotly's legend shows the first point's symbol
  for (const o of [...objs].sort((a, b) => (a.grade === "poor") - (b.grade === "poor"))) (groups[o.klass ?? "unlabeled"] ||= []).push(o);
  for (const [k, os] of Object.entries(groups)) {
    traces.push({
      type: "scatter", mode: "markers", name: `${k} (${os.length})`, x: os.map((o) => o.ref), y: os.map((o) => o.z),
      customdata: os.map((o) => o.object_id),
      error_y: { type: "data", symmetric: false, array: os.map((o) => (o.hi != null ? o.hi - o.z : 0)),
                 arrayminus: os.map((o) => (o.lo != null ? o.z - o.lo : 0)), thickness: 1, width: 0, color: v(`--cls-${k}`) || v("--muted") },
      text: os.map((o) => `${o.object_id}${o.tns_name ? ` · ${o.tns_name} ${o.tns_type ?? ""}` : ""}<br>measured ${o.ref.toFixed(3)} (${out.references[o.ref_source] || o.ref_source})`
        + `<br>SELDON ${o.z.toFixed(3)} [${o.lo?.toFixed(2)}–${o.hi?.toFixed(2)}] · dz ${signed(o.dz)} · ${o.n_points ?? "?"} points`
        + `<br>fit ${o.grade ?? "not graded"}${o.quality ? `: detections' median |r| ${o.quality.med_abs_r_det?.toFixed(1)}, ${share(o.quality.within3_det)} within 3σ, ${share(o.quality.in_band_det)} in its 68% band` : ""}`),
      hovertemplate: "%{text}<extra></extra>",
      marker: { color: v(`--cls-${k}`) || v("--muted"), size: objs.length > 300 ? 5 : 8, opacity: 0.8,
                symbol: os.map((o) => (o.grade === "poor" ? "circle-open" : "circle")), line: { width: 1.5, color: v(`--cls-${k}`) || v("--muted") } },
    });
  }
  Plotly.react("rz-plot", traces, {
    margin: { l: 55, r: 10, t: 10, b: 45 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { size: 11, color: v("--ink") }, legend: { orientation: "h", y: 1.02, yanchor: "bottom", x: 0 },
    xaxis: { title: `measured z (${out.references[out.reference]})`, range: [0, top], gridcolor: v("--line"), zeroline: false, constrain: "domain" },
    yaxis: { title: `SELDON ${out.version} z`, range: [0, top], gridcolor: v("--line"), zeroline: false, scaleanchor: "x", constrain: "domain" },
    hoverlabel: { bgcolor: v("--card"), font: { color: v("--ink") } },
  }, { displaylogo: false, responsive: true });
  const el = $("#rz-plot");
  if (!el._clicks) {
    el.on("plotly_click", (ev) => { const id = ev.points[0]?.customdata; if (id) window.open(`/vet?object=${encodeURIComponent(id)}`, "_blank"); });
    el._clicks = true;
  }
}
