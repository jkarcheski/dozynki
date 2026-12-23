// DOZYNKI labeling UI. Plain JS, no build step.

const BAND_COLORS = { u: "#7b3fc4", g: "#2a9d4b", r: "#d1352b", i: "#e08a1e", z: "#8a5a2b", y: "#555" };
const LS_SIZE = 256;            // cutout size in pixels (pixscale follows the zoom level)
const FIELD_PX = 320;           // displayed size
const FOV_LEVELS = [10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360]; // field width, arcsec
const DEFAULT_FOV = 10;

let CFG = null;
let cur = null;                 // current /api/object payload
let lcMode = "mag";  // difference mag first; LSST sci mag is a click (or f) away
let fieldFov = DEFAULT_FOV;
let selectedPoint = null;
let form = blankForm();
const skipped = [];

function blankForm() {
  return { klass: null, alts: new Set(), subclass: null, flags: new Set(), confidence: "medium", host: null, notes: "" };
}

const $ = (s) => document.querySelector(s);
const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v) ? "—" : typeof v === "number" ? v.toFixed(d) : v);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function toast(msg, ms = 2500) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), ms);
}

async function api(path, opts = {}) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    const text = await r.text();
    let detail;
    try { detail = JSON.parse(text).detail; } catch { /* not JSON */ }
    throw new Error(typeof detail === "string" ? detail : `${r.status}: ${text.slice(0, 300)}`);
  }
  return r.json();
}

// ---------- setup ----------

async function init() {
  // the tractor from the first moment: config, the mode's counts and the next object can take a few seconds
  $("#obj-title").textContent = "Loading…";
  $("#lc").innerHTML = Harvest.loading("Opening the vetter…");
  CFG = await api("/api/config");
  $("#sources-open").onclick = openSources;
  $("#sources-save").onclick = saveSources;
  $("#blind").checked = CFG.blind;
  $("#blind").onchange = async (e) => {
    await api("/api/config/blind", { method: "POST", body: { blind: e.target.checked } });
    CFG.blind = e.target.checked;
    if (cur) loadObject(cur.evidence.object_id);
  };
  Harvest.mountStack($("#haystack"));
  buildLabelBar();
  await initMode();
  initFilters();
  $("#fill").onclick = () => fillQueue();
  $("#fill-ztf").onclick = () => fillQueue("ztf_random", "#fill-ztf");
  $("#pull-night").onclick = pullNight;
  $("#run-night").onclick = runNight;
  $("#clear-stack").onclick = clearStack;
  $("#load-list").onclick = openListDialog;
  $("#list-submit").onclick = loadList;
  $("#list-file").onchange = readListFile;
  $("#tns-build").onclick = buildTnsList;
  $("#tools-toggle").onclick = () => setToolbar(!document.querySelector("header").classList.contains("tools-hidden"));
  try { setToolbar(localStorage.getItem(TOOLBAR_KEY) === "hidden"); } catch {}
  $("#list-delete").onclick = deleteList;
  $("#list-name").onkeydown = (e) => { if (e.key === "Enter") e.preventDefault(); };  // not the dialog's submit
  $("#watch-recheck").onclick = recheckWatchlist;
  $("#xmatch-fill").onclick = fillMissingXmatch;
  $("#export").onclick = doExport;
  $("#commit").onclick = commit;
  $("#prev").onclick = previous;
  $("#skip").onclick = skip;
  $("#next").onclick = next;
  $("#hostless").onclick = () => setHost({ hostless: true });
  $("#skybot").onclick = runSkybot;
  $("#xm-radius").value = CFG.xmatch_radius;
  $("#xm-search").onclick = searchXmatch;
  $("#xm-radius").onkeydown = (e) => { if (e.key === "Enter") { e.stopPropagation(); searchXmatch(); } };
  $("#zoom-in").onclick = () => zoom(-1);
  $("#zoom-out").onclick = () => zoom(1);
  $("#field").addEventListener("wheel", (e) => { e.preventDefault(); zoom(e.deltaY > 0 ? 1 : -1); }, { passive: false });
  $("#aladin-survey").onchange = (e) => aladin && setAladinSurvey(e.target.value);
  $("#notes").oninput = (e) => (form.notes = e.target.value);
  document.querySelectorAll("#lc-mode button").forEach((b) => (b.onclick = () => setLcMode(b.dataset.mode)));
  document.addEventListener("keydown", onKey);
  refreshStats();
  // /vet?object=<diaObjectId> opens that object (links from the filter lab), titled with as=<name> when the tab
  // bar's search box (find.js) found it on a page with nothing to mark; /vet?find=<name> is that box without JS
  const url = new URLSearchParams(location.search);
  window.onFind = openFound;
  if (url.get("find")) {
    try { return openFound({ ...(await api(`/api/search?${new URLSearchParams({ q: url.get("find") })}`)), query: url.get("find") }); }
    catch (e) { toast(e.message, 6000); }
  }
  url.get("object") ? loadObject(url.get("object"), url.get("as") || "") : next();
}

// What the search box found, opened here. The title shows the name as typed, not TNS's (its SN prefix
// would give away a classification in blind mode).
function openFound(hit) {
  history.replaceState(null, "", `/vet?object=${encodeURIComponent(hit.object_id)}`);
  const far = hit.sep != null && hit.kind === "tns" ? ` (${hit.sep.toFixed(1)}″ away)` : "";
  loadObject(hit.object_id, hit.object_id === hit.query ? "" : `${hit.query}${far}`);
  return null;
}

function buildLabelBar() {
  $("#classes").innerHTML = CFG.classes
    .map((c) => `<button data-k="${c.key}" style="--c:var(--cls-${c.key})">${esc(c.label)}<kbd>${c.hotkey}</kbd></button>`)
    .join("");
  $("#classes").querySelectorAll("button").forEach((b) => (b.onclick = (e) => (e.shiftKey ? toggleAlt(b.dataset.k) : setClass(b.dataset.k))));
  $("#classes").insertAdjacentHTML("beforeend", `<span class="muted" style="font-size:12px">click = label · shift+click / shift+key = could also be</span>`);
  $("#subclasses").innerHTML =
    `<span class="muted" style="font-size:12px">Transient type (optional):</span>` +
    CFG.transient_subclasses.map((s) => `<button data-k="${s.key}">${esc(s.label)}</button>`).join("");
  $("#subclasses").querySelectorAll("button").forEach(
    (b) => (b.onclick = () => { form.subclass = form.subclass === b.dataset.k ? null : b.dataset.k; renderForm(); })
  );
  $("#flags").innerHTML = CFG.flags
    .map((f) => `<button data-k="${f.key}">${esc(f.label)}${f.hotkey ? `<kbd>${f.hotkey}</kbd>` : ""}</button>`)
    .join("");
  $("#flags").querySelectorAll("button").forEach((b) => (b.onclick = () => toggleFlag(b.dataset.k)));
  $("#confidence").innerHTML = CFG.confidence.map((c) => `<button data-k="${c}">${c}</button>`).join("");
  $("#confidence").querySelectorAll("button").forEach((b) => (b.onclick = () => { form.confidence = b.dataset.k; renderForm(); }));
}

function toggleFlag(k) {
  form.flags.has(k) ? form.flags.delete(k) : form.flags.add(k);
  renderForm();
}

const transientPicked = () => form.klass === "transient" || form.alts.has("transient");

function setClass(k) {
  form.klass = k;
  form.alts.delete(k);
  if (!transientPicked()) form.subclass = null;
  renderForm();
}

function toggleAlt(k) {
  if (k === form.klass) return;
  form.alts.has(k) ? form.alts.delete(k) : form.alts.add(k);
  if (!transientPicked()) form.subclass = null;
  renderForm();
}

function setHost(h) {
  form.host = h;
  if (cur) refreshHostMatches(cur.evidence);
  renderForm();
  if (cur) { renderField(cur.evidence); renderXmatch(cur.evidence); renderEuclid(cur.evidence); updateAladin(cur.evidence); refreshAbsMag(); }
}

function renderForm() {
  $("#classes").querySelectorAll("button").forEach((b) => {
    b.classList.toggle("on", b.dataset.k === form.klass);
    b.classList.toggle("alt", form.alts.has(b.dataset.k));
  });
  $("#subclasses").style.display = transientPicked() ? "" : "none";
  $("#subclasses").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === form.subclass));
  $("#flags").querySelectorAll("button").forEach((b) => b.classList.toggle("on", form.flags.has(b.dataset.k)));
  $("#confidence").querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.k === form.confidence));
  $("#notes").value = form.notes;
  const h = form.host;
  const hz = h && (posZ(h.z_spec) ? `z=${fmt(h.z_spec, 3)}` : posZ(h.z_phot) ? `z≈${fmt(h.z_phot)}` : "");
  const nm = (h?.matches || []).length;
  $("#host-display").textContent = !h ? "host: not set" : h.hostless ? "host: hostless"
    : `host: ${HOST_CATALOGS[h.catalog] || h.catalog} ${/^-?\d+$/.test(String(h.id)) ? String(h.id).slice(-7) : String(h.id).slice(0, 26)} (${fmt(h.sep, 1)}″${hz ? `, ${hz}` : ""})${nm ? ` + ${nm} match${nm === 1 ? "" : "es"}` : ""}`;
  $("#host-display").title = h && !h.hostless ? [h.name, ...(h.matches || []).map((m) => `same galaxy: ${m.name}${m.auto ? " (auto)" : ""}`)].join("\n") : "";
  $("#commit").disabled = !cur || !form.klass;
  $("#commit").title = cur?.pending?.length ? `Not loaded yet: ${cur.pending.join(", ")}` : "";
}

function onKey(e) {
  if ($("#list-dialog").open || $("#sources-dialog").open) return;
  if (committing) {  // nothing else happens to an object while its label is being saved
    if (e.key === "Enter") e.preventDefault();
    return;
  }
  if (e.target.tagName === "SELECT" || e.target.tagName === "TEXTAREA") return;
  if (e.target.tagName === "INPUT" && e.target.type !== "checkbox") {
    if (e.key === "Enter" && e.target.id === "notes") commit();
    if (e.key === "Enter" && e.target.id === "xm-radius") e.preventDefault();
    return;
  }
  if (e.shiftKey && e.code.startsWith("Digit")) {
    const alt = CFG.classes.find((c) => c.hotkey === e.code.slice(5));
    if (alt) return toggleAlt(alt.key);
  }
  const c = CFG.classes.find((c) => c.hotkey === e.key);
  if (c) return setClass(c.key);
  const f = CFG.flags.find((f) => f.hotkey === e.key);
  if (f) return toggleFlag(f.key);
  if (e.key === "Enter") return commit();
  if (e.key === "p") return previous();
  if (e.key === "s") return skip();
  if (e.key === "n") return next();
  if (e.key === "h") return setHost({ hostless: true });
  if (e.key === "f") return setLcMode({ mag: "flux", flux: "sci", sci: "mag" }[lcMode]);
  if (e.key === "+" || e.key === "=") return zoom(-1);
  if (e.key === "-") return zoom(1);
}

// ---------- queue ----------

// The haystack is this mode's queue: random mode's, or what passed the chosen filter.
// (Queue and label counts are on the landing page.)
async function refreshStats() {
  const r = await api("/api/queue/matching?" + filterQuery());
  Harvest.setStack(r.n_pending);
  renderModeStatus(r);
  if (r.n_screening) watchScreening();
}

// ---------- mode: random, filtered (samples screened with a saved filter first), or one object list ----------

const MODE_KEY = "dozynki.mode";
const TOOLBAR_KEY = "dozynki.toolbar";

// The sampling toolbar and filter bar can be folded away (remembered in this browser); vetting carries on as set.
function setToolbar(hidden) {
  document.querySelector("header").classList.toggle("tools-hidden", hidden);
  $("#tools-toggle").textContent = hidden ? "Show toolbar ▾" : "Hide toolbar ▴";
  try { localStorage.setItem(TOOLBAR_KEY, hidden ? "hidden" : "shown"); } catch {}
}
let mode = { mode: "random", filter: "", list: "" };
let LISTS = [];

const screenName = () => (mode.mode === "filtered" && mode.filter) || "";
const listName = () => (mode.mode === "list" && mode.list) || "";

async function initMode() {
  try { mode = { ...mode, ...JSON.parse(localStorage.getItem(MODE_KEY) || "{}") }; } catch {}
  let saved = [];
  try { saved = await api("/api/rejection/saved"); } catch {}
  const sel = $("#mode-filter");
  sel.innerHTML = saved.map((s) => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join("");
  if (!saved.some((s) => s.name === mode.filter)) mode.filter = saved[0]?.name || "";
  if (!mode.filter) mode.mode = "random";
  sel.value = mode.filter;
  const filteredBtn = $('#mode button[data-v="filtered"]');
  filteredBtn.disabled = !saved.length;
  if (!saved.length) filteredBtn.title = "Save a filter in the filter lab first";
  document.querySelectorAll("#mode button").forEach((b) => (b.onclick = () => setMode({ mode: b.dataset.v })));
  sel.onchange = () => setMode({ filter: sel.value });
  await refreshLists();
  if (mode.mode === "list" && !mode.list) mode.mode = "random";
  $("#mode-list").onchange = (e) => setMode({ list: e.target.value });
  renderMode();
}

async function refreshLists() {
  try { LISTS = await api("/api/lists"); } catch { LISTS = []; }
  if (!LISTS.some((l) => l.name === mode.list)) mode.list = LISTS[0]?.name || "";
  $("#mode-list").innerHTML = LISTS.map((l) => `<option value="${esc(l.name)}">${esc(l.name)} (${l.n})</option>`).join("");
  $("#mode-list").value = mode.list;
  $("#list-names").innerHTML = LISTS.filter((l) => l.mine).map((l) => `<option value="${esc(l.name)}">`).join("");
}

function setMode(change) {
  mode = { ...mode, ...change };
  if (mode.mode === "list" && !mode.list) { mode.mode = "random"; openListDialog(); }
  try { localStorage.setItem(MODE_KEY, JSON.stringify(mode)); } catch {}
  renderMode();
  refreshStats();
  skipped.length = 0;
  cur = null;
  refreshMatching();
  next();
}

function renderMode() {
  Harvest.useStack(listName() ? `list:${listName()}` : screenName());
  document.querySelectorAll("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === mode.mode));
  $("#mode-filter").hidden = mode.mode !== "filtered";
  $("#mode-list").hidden = mode.mode !== "list";
  $("#list-delete").disabled = !LISTS.find((l) => l.name === listName())?.mine;
  $(".filterbar").hidden = mode.mode !== "filtered";
  document.body.classList.toggle("filtered-mode", mode.mode === "filtered");
  document.body.classList.toggle("list-mode", mode.mode === "list");
  if (mode.mode === "random") $("#mode-status").textContent = "";
  $("#mode-status").hidden = false;
  $("#run-status").textContent = "";
  watchRuns();
}

// ---------- filtered mode: whole nights run through the saved filter ----------

async function runNight() {
  const night = $("#night").value, name = screenName();
  if (!night) return toast("Pick a night first");
  $("#run-night").disabled = true;
  try {
    await api("/api/nights/run", { method: "POST", body: { night, screen: name } });
    toast(`Running ${night} through "${name}"; the count comes up next to the filter`, 5000);
    watchRuns();
  } catch (e) {
    toast("Couldn't filter the night: " + e.message, 8000);
  } finally {
    $("#run-night").disabled = false;
  }
}

const fmtN = (n) => (n ?? 0).toLocaleString();

function runText(r) {
  if (r.state === "error") return `${r.night}: failed (${r.error})`;
  if (r.state === "counting") return `${r.night}: counting the night…`;
  if (r.state === "listing") return `${r.night}: ${fmtN(r.n_night)} objects, going through ${r.n_listed == null ? "them" : fmtN(r.n_listed)}…`;
  const pass = r.screening ? `${fmtN(r.kept)} to ${fmtN(r.kept + r.screening)}` : fmtN(r.kept);
  return `${r.night}: ${pass} of ${fmtN(r.n_night)} pass` + (r.screening ? ` · checking ${fmtN(r.screening)}` : "")
    + (r.vetted ? ` · ${fmtN(r.vetted)} already vetted` : "")
    + (r.returned ? ` · ${fmtN(r.returned)} back with new alerts` : "")
    + ` · ${fmtN(r.left)} left to vet`
    + (r.set_aside ? ` · ${fmtN(r.set_aside)} skipped, watched or cleared` : "")
    + (r.elsewhere ? ` · ${fmtN(r.elsewhere)} never checked (held by another filter; run the night again)` : "");
}

const runTitle = (r) => r.state === "done"
  ? `${fmtN(r.n_night)} LSST objects first or last alerting on ${r.night}; ${fmtN(r.n_listed)} left after the rules ANTARES applies, `
    + `${fmtN(r.n_passed)} after the rest the listing answers; the full check has thrown out ${fmtN(r.filtered)} of those so far.`
  : "";

// The newest run with this filter, followed while ANTARES is being listed; screening is followed by watchScreening.
let runWatch = null;

async function watchRuns() {
  clearTimeout(runWatch);
  runWatch = null;
  const name = screenName();
  if (!name) return;
  let r;
  try { r = await api("/api/nights/runs?" + new URLSearchParams({ screen: name })); } catch { return; }
  if (screenName() !== name) return;
  const run = r.runs[0];
  $("#run-status").textContent = run ? runText(run) : "No night filtered yet: pick one and press \"Filter whole night\"";
  $("#run-status").title = run ? runTitle(run) : "";
  $("#mode-status").hidden = !!run;  // the run's counts say the same, per night
  $("#run-night").disabled = r.running != null;
  if (r.running != null) runWatch = setTimeout(watchRuns, 3000);
  else if (run?.screening) watchScreening();
  if (r.running == null && wasRunning && !cur) next();  // listing just finished: say so in the empty panel
  wasRunning = r.running != null;
}
let wasRunning = false;

// While objects are being screened, follow them: the stack grows as they pass, the first one
// comes up if nothing is open, and a toast sums up when the batch is done.
let screenWatch = null;

function watchScreening() {
  if (screenWatch) return;
  const name = screenName();
  const tick = async () => {
    let r;
    try { r = await api("/api/queue/matching?" + filterQuery()); } catch { r = null; }
    if (!r || screenName() !== name) { screenWatch = null; return; }  // mode changed: the new mode refreshes itself
    watchRuns();
    Harvest.setStack(r.n_pending);
    renderModeStatus(r);
    if (!cur && r.n_pending) next();
    if (r.n_screening) { screenWatch = setTimeout(tick, 3000); return; }
    screenWatch = null;
    toast(`Screening with "${name}" done: ${r.n_pending} waiting to vet, ${r.n_filtered} filtered out in all`, 6000);
  };
  screenWatch = setTimeout(tick, 3000);
}

// counts from /api/next or /api/queue/matching for the filtered mode's queue
function renderModeStatus(r) {
  if (mode.mode === "list") $("#mode-status").textContent = `${r.n_pending} of ${r.n_list ?? 0} left to vet`;
  if (mode.mode !== "filtered") return;
  $("#mode-status").textContent = (r.n_screening ? `screening ${r.n_screening} · ` : "") + `filtered out ${r.n_filtered ?? 0}`;
}

// ---------- filters (shared by sampling and by which queued object comes next) ----------

const FILTER_KEY = "dozynki.filters";
const FILTER_FIELDS = { min_det: "#f-min-det", date_mode: "#f-date-mode", date_from: "#f-date-from", date_to: "#f-date-to", sort: "#f-sort" };

// Random mode takes everything as drawn, so the filter bar only applies in filtered mode.
const NO_FILTERS = { min_det: 1, date_mode: "first", date_from: "", date_to: "", sort: "" };

function getFilters() {
  if (mode.mode !== "filtered") return { ...NO_FILTERS };
  return {
    min_det: Math.max(1, +$("#f-min-det").value || 1),
    date_mode: $("#f-date-mode").value,
    date_from: $("#f-date-from").value,
    date_to: $("#f-date-to").value,
    sort: $("#f-sort").value,
  };
}

const filterQuery = () => new URLSearchParams({ ...getFilters(), screen: screenName(), object_list: listName() }).toString();
const filtersActive = (f = getFilters()) => f.min_det > 1 || f.date_from || f.date_to;

function initFilters() {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTER_KEY) || "{}");
    for (const [k, sel] of Object.entries(FILTER_FIELDS)) if (saved[k] !== undefined) $(sel).value = saved[k];
  } catch {}
  for (const sel of Object.values(FILTER_FIELDS)) $(sel).onchange = onFiltersChanged;
  $("#f-clear").onclick = () => {
    $("#f-min-det").value = 1; $("#f-date-from").value = ""; $("#f-date-to").value = "";
    onFiltersChanged();
  };
  refreshMatching();
}

function onFiltersChanged() {
  try { localStorage.setItem(FILTER_KEY, JSON.stringify(getFilters())); } catch {}  // only reachable in filtered mode
  refreshMatching();
}

async function refreshMatching() {
  $(".filterbar").classList.toggle("on", !!filtersActive());
  if (!filtersActive()) { $("#f-matching").textContent = ""; return; }
  $("#f-matching").textContent = "counting…";
  try {
    const r = await api("/api/queue/matching?" + filterQuery());
    $("#f-matching").textContent = `${r.n_matching} of ${r.n_pending} pending match`;
    renderModeStatus(r);
  } catch (e) {
    $("#f-matching").textContent = e.message;
  }
}

async function fillQueue(source = "antares_random_lsst", button = "#fill") {
  const n = +$("#fill-n").value;
  $(button).disabled = true;
  try {
    const r = await api("/api/queue/fill", { method: "POST", body: { source, n, ...getFilters(), screen: screenName() || null } });
    if (r.added && !screenName()) Harvest.reap(r.added);  // screened objects join the stack as they pass
    toast(`Sampled ${r.returned} objects (seed ${r.seed}), ${r.added} new` + (r.returned === 0 && filtersActive() ? " — nothing in ANTARES matches these filters" : "")
      + (r.broker === "alerce" ? " — from ALeRCE, since ANTARES's search failed" : "")
      + (r.capped ? "; ALeRCE couldn't count every object, so the sample isn't quite uniform" : "")
      + (screenName() && r.added ? `; screening them with "${screenName()}"` : ""), 5000);
    refreshMatching();
    refreshStats();
    if (!cur) next();
  } catch (e) {
    toast("Fill failed: " + e.message, 5000);
  } finally {
    $(button).disabled = false;
  }
}

async function clearStack() {
  const r = await api("/api/queue/matching?" + filterQuery());
  const n = r.n_pending + (r.n_screening || 0);
  if (!n) return toast("The haystack is already empty");
  const what = r.n_screening ? `${r.n_pending} waiting and ${r.n_screening} still being checked` : `${r.n_pending} waiting`;
  if (!confirm(`Clear this haystack (${what})? They leave your queue only; nothing is deleted.`)) return;
  try {
    const c = await api("/api/queue/clear?" + filterQuery(), { method: "POST" });
    toast(`Cleared ${c.cleared} object${c.cleared === 1 ? "" : "s"} from the haystack`, 4000);
    Harvest.setStack(0, true);
    skipped.length = 0;
    cur = null;
    next();
  } catch (e) {
    toast("Couldn't clear: " + e.message, 6000);
  }
}

async function pullNight() {
  const night = $("#night").value;
  if (!night) return toast("Pick a night first");
  $("#pull-night").disabled = true;
  try {
    const r = await api("/api/queue/night", { method: "POST", body: { night, n: +$("#fill-n").value, ...getFilters(), screen: screenName() || null } });
    const size = r.capped ? "over 10000" : r.n_matching;
    if (r.added && !screenName()) Harvest.reap(r.added);  // screened objects join the stack as they pass
    toast(r.returned
      ? `Night ${r.night}: ${r.returned} objects, ${r.added} new to the queue (${r.taken} of ${size} sampled)`
        + (screenName() && r.added ? `; screening them with "${screenName()}"` : "")
      : `Night ${r.night}: nothing left to sample (${r.taken} of ${size})`, 6000);
    refreshMatching();
    refreshStats();
    if (!cur) next();
  } catch (e) {
    toast("Pull failed: " + e.message, 8000);
  } finally {
    $("#pull-night").disabled = false;
  }
}

// ---------- data sources: which outside sources this labeler has switched off (switches.py) ----------

function openSources() {
  const off = new Set(CFG.data_sources_off);
  const groups = {};
  for (const s of CFG.data_sources) (groups[s.group] ||= []).push(s);
  $("#sources-list").innerHTML = Object.entries(groups).map(([group, items]) => `<fieldset><legend>${esc(group)}</legend>`
    + items.map((s) => `<label><input type="checkbox" data-key="${esc(s.key)}" ${off.has(s.key) ? "" : "checked"}> ${esc(s.label)}</label>`).join("")
    + `</fieldset>`).join("");
  document.querySelectorAll("#fits-draw input[data-draw]").forEach((b) => { b.checked = !!fitsDrawn[b.dataset.draw]; });
  $("#sources-result").textContent = "";
  $("#sources-dialog").showModal();
}

async function saveSources() {
  const off = [...$("#sources-list").querySelectorAll("input[data-key]")].filter((b) => !b.checked).map((b) => b.dataset.key);
  const drawn = Object.fromEntries([...document.querySelectorAll("#fits-draw input[data-draw]")].map((b) => [b.dataset.draw, b.checked]));
  const offBefore = JSON.stringify([...CFG.data_sources_off].sort());
  try {
    CFG.data_sources_off = (await api("/api/config/data-sources", { method: "POST", body: { off } })).off;
  } catch (e) {
    $("#sources-result").textContent = e.message;
    return;
  }
  $("#sources-dialog").close();
  setFitsDrawn(drawn);
  if (cur && JSON.stringify([...CFG.data_sources_off].sort()) !== offBefore) loadObject(cur.evidence.object_id);
}

// ---------- object lists: any objects, by alert ID, diaObjectId, ANTARES locus or position (lists.py) ----------

function openListDialog() {
  $("#list-result").innerHTML = "";
  if (!$("#list-name").value) $("#list-name").value = listName() && LISTS.find((l) => l.name === listName())?.mine ? listName() : "";
  $("#list-dialog").showModal();
  ($("#list-name").value ? $("#list-text") : $("#list-name")).focus();
}

async function readListFile(e) {
  const file = e.target.files[0];
  if (!file) return;
  $("#list-text").value = await file.text();
  if (!$("#list-name").value) $("#list-name").value = file.name.replace(/\.[^.]+$/, "");
}

async function loadList() {
  const name = $("#list-name").value.trim(), text = $("#list-text").value;
  if (!name) return $("#list-name").reportValidity();
  if (!text.trim()) return ($("#list-result").textContent = "Paste or choose some objects first.");
  const n = text.split("\n").filter((l) => l.trim() && !l.trim().startsWith("#")).length;
  $("#list-submit").disabled = true;
  $("#list-result").textContent = `Looking up ${n} line${n === 1 ? "" : "s"}…`;
  try {
    const r = await api("/api/lists", { method: "POST", body: { name, text, radius: +$("#list-radius").value || 1 } });
    const items = (xs, f) => `<ul>${xs.map(f).join("")}</ul>`;
    $("#list-result").innerHTML = `<p>Found <b>${r.found}</b> of ${r.lines} lines: <b>${r.added}</b> new to "${esc(r.name)}"`
      + ` (${r.queued} new to the queue).</p>`
      + (r.missing.length ? `<details open><summary>Not found (${r.missing.length})</summary>`
        + items(r.missing, (m) => `<li><code>${esc(m.entry)}</code>: ${esc(m.reason)}</li>`) + `</details>` : "")
      + (r.crowded.length ? `<details><summary>More than one LSST object within the radius; the nearest was taken (${r.crowded.length})</summary>`
        + items(r.crowded, (c) => `<li><code>${esc(c.entry)}</code>: ${c.n_within} objects, took ${esc(c.object_id)}</li>`) + `</details>` : "")
      + (r.duplicates.length ? `<details><summary>Lines naming the same object (${r.duplicates.length})</summary>`
        + items(r.duplicates, (d) => `<li>${esc(d.object_id)}: ${d.entries.map((x) => `<code>${esc(x)}</code>`).join(", ")}</li>`) + `</details>` : "");
    if (!r.missing.length) $("#list-text").value = "";
    await refreshLists();
    if (r.found) setMode({ mode: "list", list: r.name });
  } catch (e) {
    $("#list-result").textContent = `Couldn't load the list: ${e.message}`;
  } finally {
    $("#list-submit").disabled = false;
  }
}

// The TNS list is built on the server from ANTARES's TNS match (tns.py); this starts it and follows its progress.
function tnsProgress(s) {
  if (s.phase === "error") return `Couldn't build it: ${s.error}`;
  if (s.phase === "listing") return "Listing the LSST objects ANTARES matched to TNS…";
  if (s.phase === "matching") return `Reading their TNS matches: ${s.checked} of ${s.listed}…`;
  const got = `${s.found} on "${s.list}" (${s.added} new to the list, ${s.queued} new to the queue)`
    + (s.match_errors ? `; ${s.match_errors} couldn't be read from ANTARES` : "");
  if (s.phase === "fetching") return `${got}. Fetching light curves: ${s.fetched} of ${s.to_fetch}…`;
  return `${got}.` + (s.to_fetch > s.fetched ? ` ${s.to_fetch - s.fetched} light curves failed to fetch; they load when opened.` : "");
}

async function buildTnsList() {
  $("#tns-build").disabled = true;
  let shownList = false;
  try {
    let s = await api("/api/tns/list", { method: "POST", body: { classified_only: $("#tns-classified").checked } });
    while (true) {
      $("#tns-status").textContent = tnsProgress(s);
      if (s.list && !shownList) {  // the list exists once matching is done: offer it while light curves fetch
        shownList = true;
        await refreshLists();
      }
      if (!s.running) break;
      await new Promise((r) => setTimeout(r, 2000));
      s = await api("/api/tns/list");
    }
    if (s.phase === "done" && s.found) setMode({ mode: "list", list: s.list });
  } catch (e) {
    $("#tns-status").textContent = `Couldn't build it: ${e.message}`;
  } finally {
    $("#tns-build").disabled = false;
  }
}

async function deleteList() {
  const name = listName();
  if (!name || !confirm(`Forget the list "${name}"? Its objects stay queued, with their labels.`)) return;
  try {
    await api(`/api/lists/${encodeURIComponent(name)}`, { method: "DELETE" });
  } catch (e) {
    return toast(`Couldn't delete it: ${e.message}`, 5000);
  }
  await refreshLists();
  setMode({ mode: LISTS.length ? "list" : "random" });
}

async function recheckWatchlist() {
  $("#watch-recheck").disabled = true;
  toast("Rechecking watched objects…", 10000);
  try {
    const r = await api("/api/watch/recheck", { method: "POST" });
    const errs = Object.keys(r.errors).length;
    toast(`${r.requeued.length} watched object(s) have new alerts and are back in the queue; ${r.unchanged} unchanged` + (errs ? `; ${errs} failed` : ""), 6000);
    refreshStats();
    if (!cur && r.requeued.length) next();
  } catch (e) {
    toast("Recheck failed: " + e.message, 5000);
  } finally {
    $("#watch-recheck").disabled = false;
  }
}

async function fillMissingXmatch() {
  $("#xmatch-fill").disabled = true;
  toast("Retrying failed catalogs (up to a minute if a catalog is still down)…", 60000);
  try {
    const r = await api("/api/xmatch/fill-missing", { method: "POST" });
    const n = Object.keys(r.filled).length, errs = Object.keys(r.errors).length;
    toast(`${n} of ${r.checked} crossmatch(es) with failed catalogs filled in` + (errs ? `; ${errs} failed` : "")
      + (r.checked && !n ? " (catalogs still unreachable?)" : ""), 6000);
    if (cur && r.filled[cur.evidence.object_id]) {
      // swap in the new crossmatch without resetting the label form
      cur.evidence.xmatch = (await api(`/api/object/${cur.evidence.object_id}`)).evidence.xmatch;
      renderField(cur.evidence); renderXmatch(cur.evidence); updateAladin(cur.evidence);
    }
  } catch (e) {
    toast("Retry failed: " + e.message, 5000);
  } finally {
    $("#xmatch-fill").disabled = false;
  }
}

async function doExport() {
  try {
    const r = await api("/api/export", { method: "POST" });
    toast(r.error ? r.error : `Exported ${r.n_objects} objects / ${r.n_labels} labels to ${r.dir}`, 6000);
  } catch (e) {
    toast("Export failed: " + e.message, 5000);
  }
}

async function next() {
  $("#lc").innerHTML = Harvest.loading("Finding the next object…");
  try {
    await openNext();
  } catch (e) {
    toast("Couldn't get the next object: " + e.message, 6000);
    if (cur) renderLightcurve(cur.evidence);  // still on this one
    else $("#lc").innerHTML = `<div class="loading err">Couldn't get the next object: ${esc(e.message)}</div>`;
  }
}

async function openNext() {
  const exclude = cur && !cur.labels.length ? [...skipped, cur.evidence.object_id] : skipped;
  const r = await api(`/api/next?exclude=${encodeURIComponent(exclude.join(","))}&${filterQuery()}`);
  if (filtersActive()) $("#f-matching").textContent = `${r.n_matching} of ${r.n_pending} pending match`;
  renderModeStatus(r);
  Harvest.setStack(r.n_pending);
  if (r.n_screening) watchScreening();
  if (!r.object_id) {
    cur = null;
    loadToken++;  // drop an object still loading from before (e.g. the other mode's)
    clearPanels();
    $("#obj-title").textContent = r.n_screening ? "Screening…" : "Queue empty";
    $("#lc").innerHTML = r.n_screening
      ? Harvest.loading(`Screening ${r.n_screening} objects with "${esc(screenName())}"; the first one that passes comes up here.`)
      : r.n_pending && filtersActive()
      ? `<div class="loading">No pending objects match the filters (${r.n_pending} pending don't). Sample with these filters, or loosen them.</div>`
      : listName()
      ? `<div class="loading">You've vetted everything on "${esc(listName())}". Load more into it, or pick another list.</div>`
      : screenName()
      ? `<div class="loading">Nothing left that passed "${esc(screenName())}" (${r.n_filtered} filtered out). Filter another night above.</div>`
      : `<div class="loading">Queue is empty — use "Sample random LSST" above.</div>`;
    renderForm();
    return;
  }
  loadObject(r.object_id);
}

async function skip() {
  if (!cur) return;
  await api(`/api/skip/${cur.evidence.object_id}`, { method: "POST" });
  skipped.push(cur.evidence.object_id);
  cur = null;
  refreshStats();
  next();
}

// Previous: back through the objects opened in this tab, newest last. Going back to a labeled object
// shows its label; committing again adds a revision, as revising does anyway.
const seen = [];

function previous() {
  if (seen.length < 2) return;
  seen.pop();
  loadObject(seen[seen.length - 1]);
}

// ---------- object ----------

let loadToken = 0;

const clearPanels = () => ["#cutouts", "#point-detail", "#xmatch", "#xmatch-notes", "#opinions", "#obj-links", "#obj-pos", "#field", "#field-legend", "#astro", "#astro-info", "#astro-flag"]
  .forEach((s) => ($(s).innerHTML = ""));

// the light curve (CSV/TXT) and every LSST detection's FITS stamps, built by the server per request
function setDownloads(oid) {
  const base = `/api/object/${encodeURIComponent(oid)}`;
  $("#lc-csv").href = `${base}/lightcurve.csv`;
  $("#lc-txt").href = `${base}/lightcurve.txt`;
  $("#lc-stamps").href = `${base}/stamps.zip`;
  $("#lc-dl").hidden = false;
}

async function loadObject(oid, alias = "") {
  $("#lc-dl").hidden = true;
  $("#cutouts-fits").hidden = true;
  window.scrollTo({ top: 0 }); // each new target starts at the cutouts
  if (seen[seen.length - 1] !== oid) seen.push(oid);
  $("#prev").disabled = seen.length < 2;
  $("#obj-title").textContent = `LSST ${oid}${alias ? ` · ${alias}` : ""}`;
  $("#lc").innerHTML = Harvest.loading("Fetching the light curve from ANTARES…");
  clearPanels();
  renderPending([]);
  form = blankForm();
  selectedPoint = null;
  fieldFov = DEFAULT_FOV;
  $("#xm-radius").value = CFG.xmatch_radius;
  renderForm();
  const token = ++loadToken;
  cur = null; // so Commit stays disabled (and can't hit the previous object) until this one arrives
  renderForm();
  // first what is ready at once (the ANTARES light curve and cutouts, anything cached) ...
  let data;
  try {
    data = await api(`/api/object/${oid}?quick=true&start=true`);
  } catch (e) {
    if (token === loadToken) $("#lc").innerHTML = `<div class="loading err">Failed to load: ${esc(e.message)}</div>`;
    return;
  }
  if (token !== loadToken) return; // a newer loadObject started while this one was fetching
  showObject(data, true);
  // ... then each other source as the server finishes it, so a slow one (IRSA) doesn't hold back the rest
  while (data.pending.length) {
    await new Promise((r) => setTimeout(r, 1000));
    if (token !== loadToken) return;
    let next;
    try {
      next = await api(`/api/object/${oid}?quick=true`);
    } catch (e) {
      if (token === loadToken) renderPending(cur.pending, e.message);
      return;
    }
    if (token !== loadToken) return;
    if (next.pending.length < data.pending.length) showObject(next, false);
    if (!next.loading && next.pending.length) {
      renderPending(next.pending, "they failed on the server");
      return;
    }
    data = next;
  }
}

// Under the object's links while some of its sources are still loading (or failed to): what isn't shown yet.
function renderPending(pending, error) {
  const el = $("#obj-pending");
  el.hidden = !pending.length;
  el.className = error ? "pending-note err" : "pending-note";
  el.textContent = !pending.length ? ""
    : error ? `Couldn't load ${pending.join(", ")}: ${error}. Reload to try again.`
    : `Still loading ${pending.join(", ")}. You can label without waiting.`;
}

// Render an object's data: first from the quick response, then again as each other source arrives (first = false),
// keeping the form and the selected point.
function showObject(data, first) {
  if (!first && cur.labels.length > data.labels.length) {
    // committed while the rest was loading: keep that label, and the opinions it revealed unless these are newer
    data.labels = cur.labels;
    if (cur.revealed && !data.opinions) Object.assign(data, { revealed: true, opinions: cur.opinions });
  }
  cur = data;
  const ev = cur.evidence;
  setDownloads(cur.queue.object_id);
  renderPending(cur.pending);
  const last = cur.labels[cur.labels.length - 1];
  if (first && last) {
    form.klass = last.klass;
    form.alts = new Set(JSON.parse(last.alt_classes || "[]"));
    form.subclass = last.subclass;
    form.flags = new Set(JSON.parse(last.flags || "[]"));
    form.confidence = last.confidence || "medium";
    form.host = last.host ? normalizeHost(JSON.parse(last.host)) : null;
    form.notes = last.notes || "";
  }
  $("#obj-links").innerHTML = [
    ev.locus_id ? `<a target="_blank" href="https://antares.noirlab.edu/loci/${ev.locus_id}">ANTARES ${ev.locus_id}</a>`
      : `<span class="muted" title="ANTARES's search was down when this object was fetched">light curve from ALeRCE</span>`,
    ev.object_id.startsWith("ZTF") ? "" : `<a target="_blank" href="https://lsst.alerce.online/object/${ev.object_id}">ALeRCE</a>`,
    ev.ztf_object_id ? `<a target="_blank" href="https://alerce.online/object/${ev.ztf_object_id}">ZTF ${ev.ztf_object_id}</a>` : "",
    `<a target="_blank" href="https://www.legacysurvey.org/viewer?ra=${ev.ra}&dec=${ev.dec}&layer=ls-dr10&zoom=16&mark=${ev.ra},${ev.dec}">LS viewer</a>`,
    // labeled without the transient's name, which the blind pass doesn't show; the page itself has YSE PZ's class
    ev.yse_url ? `<a target="_blank" href="${esc(ev.yse_url)}" title="Its YSE PZ page shows YSE PZ's classification">YSE PZ</a>` : "",
  ].join("");
  $("#obj-pos").innerHTML = `${fmt(ev.ra, 5)}, ${fmt(ev.dec, 5)} <span class="muted">· queued via ${esc(cur.queue.source)}</span>`;
  if (ev.xmatch?.radius_arcsec) $("#xm-radius").value = ev.xmatch.radius_arcsec;
  refreshHostMatches(ev);  // catalogs that loaded since may hold the host's galaxy too
  renderPhase();
  renderLightcurve(ev);
  renderField(ev);
  renderAstrometry(ev);
  updateAladin(ev);
  renderXmatch(ev);
  renderEuclid(ev);
  renderOpinions();
  renderForm();
  const dets = ev.points.filter((p) => p.kind === "detection").sort((a, b) => b.mjd - a.mjd);
  const same = selectedPoint && ev.points.find((p) => p.alert_id === selectedPoint.alert_id && p.mjd === selectedPoint.mjd);
  if (same || dets.length) selectPoint(same || dets[0]);
}

function renderPhase() {
  const el = $("#phase");
  const hasBlind = cur.labels.some((l) => l.phase === "blind");
  const last = cur.labels[cur.labels.length - 1];
  if (last && JSON.parse(last.flags || "[]").includes("watch")) {
    const prev = JSON.parse(last.snapshot || "{}");
    el.textContent = `FOLLOW-UP of watched object (last labeled with ${(prev.n_lsst_det ?? 0) + (prev.n_ztf_det ?? 0)} detections) — untoggle "watch" to finish`;
    el.className = "phase followup";
    $("#commit").textContent = "Commit follow-up";
    return;
  }
  if (!CFG.blind) { el.textContent = "unblinded labeling"; el.className = "phase"; }
  else if (!hasBlind) { el.textContent = "BLIND pass — classifiers hidden"; el.className = "phase blind"; }
  else { el.textContent = "revealed — commit again to revise"; el.className = "phase revealed"; }
  $("#commit").textContent = hasBlind && CFG.blind ? "Commit revision" : "Commit";
}

function setLcMode(m) {
  lcMode = m;
  document.querySelectorAll("#lc-mode button").forEach((b) => b.classList.toggle("on", b.dataset.mode === m));
  if (cur) renderLightcurve(cur.evidence);
}

// Forced photometry in the difference-mag view, as in ZTF's forced-photometry guide: a point at S/N 3 or more
// is a magnitude, anything fainter a 5-sigma upper limit from its flux error. Limits are in nJy, AB zero point 31.4.
const FORCED_DET_SNR = 3, LIMIT_SIGMA = 5;
const njyToMag = (f) => (f > 0 ? 31.4 - 2.5 * Math.log10(f) : null);
const magToNjy = (m) => 10 ** (-0.4 * (m - 31.4));

function forcedSnr(p) {
  return p.snr ?? (p.diff_flux != null && p.diff_flux_err ? p.diff_flux / p.diff_flux_err : null);
}

// The kind a point is drawn as: forced points split into measured ones and limits in the difference-mag view.
function drawnKind(p) {
  if (p.kind !== "forced" || lcMode !== "mag") return p.kind;
  const snr = forcedSnr(p);
  return snr !== null && snr < FORCED_DET_SNR ? "forced_limit" : "forced";
}

// ---------- absolute magnitude, on the light curve's right axis ----------
// The redshift it uses, best first: the transient's spectroscopic one (TNS, then YSE PZ), the host's (TNS), then the
// host galaxy's spectroscopic ones from the host and its matches in other catalogs (Legacy Survey, NED, SIMBAD,
// Milliquas, then Euclid's NISP), and last their photometric ones (Legacy Survey, Euclid, NED), flagged as
// possibly unreliable. The host is the one picked; else the best-ranked Legacy Survey candidate if it's within
// AUTO_HOST_MAX_DDLR light radii, else a Euclid galaxy within EUCLID_HOST_ARCSEC of the alert, each with the matches
// autoMatches finds. Euclid's NISP z is often a wrong line identification, so when it is unsure (below
// EUCLID_SPEC_MIN_PROB) or far from its photo-z (euclidZClash) it is still used but marked doubtful. TNS and YSE PZ
// are opinions, so they count only once revealed. Flat LambdaCDM (H0 70, Om 0.3); M = m - mu(z) + 2.5 log10(1+z), the
// K-correction of a flat-in-f_nu spectrum, and no Milky Way extinction correction.
const EUCLID_HOST_ARCSEC = 1.0, EUCLID_SPEC_MIN_PROB = 0.99;
const AUTO_HOST_MAX_DDLR = 4, H0 = 70, OMEGA_M = 0.3, C_KMS = 299792.458;
const posZ = (v) => { const z = v === null || v === undefined || v === "" ? NaN : Number(v); return Number.isFinite(z) && z > 0 ? z : null; };

function distanceModulus(z) {
  const n = 200, h = z / n, inv = (x) => 1 / Math.sqrt(OMEGA_M * (1 + x) ** 3 + 1 - OMEGA_M);
  let sum = inv(0) + inv(z);
  for (let i = 1; i < n; i++) sum += (i % 2 ? 4 : 2) * inv(i * h);
  const dl = (1 + z) * (C_KMS / H0) * (h / 3) * sum; // Mpc
  return 5 * Math.log10(dl) + 25;
}

// The host galaxy the axis reads redshifts from: your host and its matches, else an automatic one (see above)
function absMagHostGroup() {
  const ev = cur?.evidence;
  if (!ev || form.host?.hostless) return null;
  const h = realHost();
  if (h) return { host: h, matches: h.matches || [], who: "host" };
  const top = (ev.xmatch?.host_candidates || [])[0];
  let host = top && top.d_dlr != null && top.d_dlr <= AUTO_HOST_MAX_DDLR ? entryOf("ls_dr10", top, ev) : null, who = "best-ranked host";
  if (!host) {
    // no Legacy Survey host: Euclid, much deeper, may still see a galaxy right under the alert
    const eu = ev.euclid && !ev.euclid.off ? ev.euclid.sources || [] : [];
    const under = eu.filter((x) => x.phz_class !== "star" && x.sep <= EUCLID_HOST_ARCSEC).sort((a, b) => a.sep - b.sep)[0];
    host = under && entryOf("euclid_dr1", under, ev);
    who = "Euclid galaxy under the alert";
  }
  return host && { host, matches: autoMatches(host, ev), who };
}

const ABSMAG_SPEC_ORDER = ["ls_dr10", "ned", "simbad", "milliquas", "euclid_dr1"];
const ABSMAG_PHOT_ORDER = ["ls_dr10", "euclid_dr1", "ned"];

// Every redshift the axis could use, best first; each photometric one says what kind it is (kind).
function absMagCandidates() {
  const op = cur?.revealed && cur.opinions;
  const tns = op?.tns?.length ? op.tns[0] : null;
  const yseZ = op?.yse?.found ? posZ(yseValue(op.yse.fields?.redshift ?? "")) : null;
  const g = absMagHostGroup(), entries = g ? [g.host, ...g.matches] : [];
  const nameOf = (e) => (e === g.host ? `${g.who} ${e.name}` : `${e.name}, the same galaxy as the host`);
  const s = seldonFits(), [sKey, sFit] = s ? seldonShownFit(s) : [null, null], sz = sFit?.result?.redshift;
  const out = [];
  if (posZ(tns?.redshift)) out.push({ key: "tns", label: "TNS", z: posZ(tns.redshift), spec: true, source: `${tns.name} spec-z (TNS)` });
  if (yseZ) out.push({ key: "yse", label: "YSE PZ", z: yseZ, spec: true, source: "YSE PZ redshift" });
  if (posZ(tns?.host_redshift)) out.push({ key: "tns_host", label: "TNS host", z: posZ(tns.host_redshift), spec: true, source: "host spec-z (TNS)" });
  for (const cat of ABSMAG_SPEC_ORDER) {
    const e = entries.find((x) => x.catalog === cat && posZ(x.z_spec));
    if (!e) continue;
    const z = posZ(e.z_spec), name = HOST_CATALOGS[cat];
    if (cat === "euclid_dr1") {
      const doubt = [(e.z_spec_prob ?? 0) < EUCLID_SPEC_MIN_PROB ? `NISP probability only ${fmt(e.z_spec_prob, 2)}` : "",
                     euclidZClash({ z_spec: e.z_spec, z_phot_70: e.z_phot_lo != null ? [e.z_phot_lo, e.z_phot_hi] : null }) ? `far from its photo-z ${fmt(e.z_phot)}` : ""]
        .filter(Boolean).join("; ");
      out.push({ key: "euclid_dr1_spec", label: `Euclid spec-z${doubt ? "?" : ""}`, z, spec: true, doubt: doubt || null,
        source: `${nameOf(e)}: NISP spec-z, probability ${fmt(e.z_spec_prob, 3)}${doubt ? ` (doubtful: ${doubt})` : ""}` });
      continue;
    }
    const what = cat === "simbad" ? "SIMBAD redshift (usually spectroscopic)" : cat === "milliquas" ? "Milliquas redshift" : "spec-z";
    out.push({ key: `${cat}_spec`, label: `${name} spec-z`, z, spec: true, source: `${nameOf(e)}: ${what}` });
  }
  for (const cat of ABSMAG_PHOT_ORDER) {
    const e = entries.find((x) => x.catalog === cat && posZ(x.z_phot));
    if (!e) continue;
    const kind = cat === "ned" ? (e.z_kind === "unknown" ? "NED z (kind not recorded)" : `NED z (${e.z_kind})`) : e.z_kind || "photo-z";
    out.push({ key: `${cat}_phot`, label: `${HOST_CATALOGS[cat]} ${cat === "ned" ? "z" : "photo-z"}`, kind, z: posZ(e.z_phot),
      spec: false, source: `${nameOf(e)}: ${kind}`, lo: posZ(e.z_phot_lo), hi: posZ(e.z_phot_hi), interval: cat === "euclid_dr1" ? "70%" : undefined });
  }
  if (posZ(sz?.z)) out.push({ key: "seldon", label: "SELDON", kind: "SELDON z", z: posZ(sz.z), spec: false,
    source: `redshift SELDON infers from its ${seldonLabel(s, sKey)} fit (trained on simulated redshifts)`, lo: posZ(sz.lo), hi: posZ(sz.hi) });
  return out;
}

let absMagChoice = { object: null, key: null };  // the redshift picked under the plot, for the object on screen

function absMagRedshift() {
  const all = absMagCandidates();
  const picked = absMagChoice.object === cur?.evidence?.object_id && all.find((c) => c.key === absMagChoice.key);
  return picked || all[0] || null;
}

let absMagKey = null;
// Draw the light curve again when the redshift behind its absolute-mag axis changes (a host picked, opinions revealed).
function refreshAbsMag() {
  if (!cur || lcMode === "flux") return;
  if (JSON.stringify(absMagRedshift()) !== absMagKey) renderLightcurve(cur.evidence);
}

function absMagAxis(r) {
  const mu = distanceModulus(r.z) - 2.5 * Math.log10(1 + r.z);
  const short = r.spec ? `abs mag (spec-z ${fmt(r.z, 3)}${r.doubt ? ", doubtful" : ""})` : `abs mag (${r.kind} ${fmt(r.z, 2)}, unreliable)`;
  const warn = r.spec && !r.doubt ? undefined : { color: "#c0392b" };
  return { mu, axis: { title: { text: short, font: warn }, tickfont: warn, overlaying: "y", side: "right",
                       showgrid: false, zeroline: false, autorange: false } };
}

function renderAbsMagNote(r) {
  const el = $("#lc-absmag");
  if (!r) { el.textContent = ""; return; }
  const all = absMagCandidates();
  const pick = all.length > 1 ? ` <span class="seg">${all.map((c) => `<button class="small${c.key === r.key ? " on" : ""}" data-absmag="${c.key}"`
    + ` title="${esc(c.source)}">${esc(c.label)} ${fmt(c.z, c.spec ? 3 : 2)}</button>`).join("")}</span>` : "";
  const range = r.lo != null && r.hi != null ? ` (${r.interval || "68%"}: ${fmt(r.lo, 3)}–${fmt(r.hi, 3)})` : "";
  // the short line stays visible; how the axis is made, and how far to trust it, is in the info bubble
  const info = `<details class="info"><summary title="How the absolute magnitude is computed">i</summary><div class="info-body">`
    + `Right axis: absolute mag at z = ${fmt(r.z, r.spec ? 4 : 3)}${range}, from the ${esc(r.source)}`
    + (r.doubt ? ` <b style="color:#c0392b">— a doubtful spectroscopic redshift: ${esc(r.doubt)}</b>` : r.spec ? "" : ` <b style="color:#c0392b">— not spectroscopic, so it may be unreliable</b>`)
    + `. M = m − μ(z) + 2.5 log(1+z), flat ΛCDM (H<sub>0</sub> 70, Ω<sub>m</sub> 0.3); no K-correction beyond that and no Milky Way extinction.</div></details>`;
  el.innerHTML = `Right axis: absolute mag at z = ${fmt(r.z, r.spec ? 4 : 3)}${r.doubt ? ` <span class="muted">(doubtful spec-z)</span>` : r.spec ? "" : ` <span class="muted">(photo-z)</span>`}${info}${pick}`;
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-absmag]");
  if (!b || !cur) return;
  absMagChoice = { object: cur.evidence.object_id, key: b.dataset.absmag };
  renderLightcurve(cur.evidence);
});

function syncAbsMagAxis(mu) {
  const [a, b] = $("#lc")._fullLayout.yaxis.range;
  const want = [a - mu, b - mu], have = $("#lc").layout.yaxis2?.range;
  if (!have || Math.abs(have[0] - want[0]) > 1e-9 || Math.abs(have[1] - want[1]) > 1e-9) Plotly.relayout("lc", { "yaxis2.range": want });
}

function renderLightcurve(ev) {
  const groups = {};
  for (const p of ev.points) {
    const key = `${p.survey}|${p.band}|${drawnKind(p)}`;
    (groups[key] ||= []).push(p);
  }
  const traces = [];
  for (const [key, pts] of Object.entries(groups)) {
    const [survey, band, kind] = key.split("|");
    const color = BAND_COLORS[band?.toLowerCase()] || "#888";
    const symbol = { lsst: "circle", ztf: "square" }[survey];
    const limit = kind === "upper_limit" || kind === "forced_limit";
    let xs = [], ys = [], err = [], data = [];
    for (const p of pts) {
      let y = null, e = null;
      if (lcMode === "flux") {
        // a non-detection's limiting magnitude, drawn as the flux it rules out
        if (kind === "upper_limit") y = p.lim_mag != null ? magToNjy(p.lim_mag) : null;
        else { y = p.diff_flux; e = p.diff_flux_err; }
      } else if (lcMode === "mag") {
        if (kind === "upper_limit") y = p.lim_mag;
        else if (kind === "forced_limit") y = p.diff_flux_err ? njyToMag(LIMIT_SIGMA * p.diff_flux_err) : null;
        else if (kind === "forced") {
          y = njyToMag(p.diff_flux);
          e = y !== null && p.diff_flux_err ? 1.0857 * p.diff_flux_err / p.diff_flux : null;
        } else { y = p.mag; e = p.mag_err; }
      } else {
        y = p.sci_mag; // ZTF: approximate ref + diff, only when the ref source is the object
        e = p.sci_mag_err;
      }
      if (y === null || y === undefined) continue;
      xs.push(p.mjd); ys.push(y); err.push(e); data.push(p);
    }
    if (!xs.length) continue;
    const open = kind !== "detection";
    traces.push({
      x: xs, y: ys, customdata: data.map((p) => p.alert_id || ""),
      error_y: limit ? undefined : { array: err, visible: true, thickness: 1, width: 0, color },
      mode: "markers", type: "scatter",
      name: `${survey.toUpperCase()} ${band}${{ forced: " (forced)", upper_limit: " (lim)", forced_limit: " (forced lim)" }[kind] || ""}${lcMode === "sci" && survey === "ztf" ? " (ref+diff)" : ""}`,
      marker: {
        color, size: limit ? 7 : 8,
        symbol: limit ? "triangle-down-open" : open ? `${symbol}-open` : symbol,
        line: { width: 1, color },
      },
      opacity: kind === "detection" ? 1 : limit ? 0.6 : 0.55,
      meta: limit ? "limit" : undefined,
      hovertemplate: `%{x:.3f}<br>${limit ? (lcMode === "flux" ? "below " : "fainter than ") : ""}%{y:.3g}<extra>${survey} ${band} ${{ upper_limit: "non-detection", forced_limit: `forced, S/N < ${FORCED_DET_SNR}` }[kind] || kind}</extra>`,
    });
  }
  traces.push(...yseTraces(ev.yse_photometry), ...archivalTraces(ev.archival), ...seldonTraces(), ...saltTraces());
  renderArchivalNote(ev.archival);
  renderSeldonNote();
  renderSaltNote();
  renderLcFits();
  if (!traces.length) { $("#lc").innerHTML = `<div class="loading">No points in this view.</div>`; renderAbsMagNote(null); return; }
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink"), line = css.getPropertyValue("--line");
  const zr = lcMode === "flux" ? null : absMagRedshift();
  absMagKey = JSON.stringify(zr);
  const abs = zr && absMagAxis(zr);
  renderAbsMagNote(zr);
  // an empty trace on the right axis, so Plotly draws it
  if (abs) traces.push({ x: [], y: [], yaxis: "y2", type: "scatter", mode: "markers", showlegend: false, hoverinfo: "skip" });
  const layout = {
    margin: { l: 55, r: abs ? 60 : 10, t: 10, b: 40 },
    ...(abs ? { yaxis2: abs.axis } : {}),
    paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: ink, size: 11 },
    xaxis: { range: defaultTimeRange(traces), ...timeAxisFormat(defaultTimeRange(traces)), gridcolor: line, zeroline: false },
    yaxis: {
      title: { flux: "difference flux (nJy)", mag: "difference mag (AB)", sci: "total mag (LSST sci; ZTF ref+diff)" }[lcMode],
      autorange: lcMode === "flux" ? true : "reversed", gridcolor: line, zerolinecolor: ink, zeroline: lcMode === "flux",
      ...((lcMode === "flux" || traces.some(isFitTrace)) && yRangeOf(traces)
        ? { autorange: false, range: yRangeOf(traces) } : {}),
    },
    legend: { orientation: "h", y: -0.18 },
    shapes: seldonRangeShapes(),
  };
  $("#lc").innerHTML = "";
  Plotly.newPlot("lc", traces, layout, { displaylogo: false, responsive: true });
  if (abs) syncAbsMagAxis(abs.mu);
  // keep the "Range: (date — date)" title and tick precision in step with zooming
  $("#lc").on("plotly_relayout", (ev) => {
    if (abs && Object.keys(ev).some((k) => k.startsWith("yaxis.") || k === "autosize")) syncAbsMagAxis(abs.mu);
    if ("xaxis.autorange" in ev) {
      // double-click reset: back to the default window, not Plotly's tight autorange
      const r = defaultTimeRange(traces);
      Plotly.relayout("lc", { "xaxis.range": r, ...timeAxisFormat(r, "xaxis.") });
    } else if ("xaxis.range[0]" in ev || "xaxis.range" in ev) {
      Plotly.relayout("lc", timeAxisFormat($("#lc").layout.xaxis.range, "xaxis."));
    }
  });
  $("#lc").on("plotly_click", (d) => {
    const id = d.points[0].customdata;
    const p = cur.evidence.points.find((q) => q.alert_id === id);
    if (p) selectPoint(p);
  });
}

const MIN_TIME_RANGE = 1; // MJD; short light curves are shown in at least a 1-day window, like ANTARES

function defaultTimeRange(traces) {
  const pts = traces.filter((t) => !isFitTrace(t) && t.x.length);
  const xs = (pts.length ? pts : traces).flatMap((t) => t.x);
  const lo = Math.min(...xs), hi = Math.max(...xs);
  const pad = Math.max((hi - lo) * 0.05, (MIN_TIME_RANGE - (hi - lo)) / 2);
  return [lo - pad, hi + pad];
}

const mjdToDate = (mjd) => new Date((mjd - 40587) * 86400000).toISOString().slice(0, 10);

function timeAxisFormat([lo, hi], prefix = "") {
  const decimals = Math.min(3, Math.max(0, Math.ceil(-Math.log10((hi - lo) / 8))));
  return {
    [`${prefix}title`]: { text: `Time (MJD) Range: (${mjdToDate(lo)} — ${mjdToDate(hi)})` },
    [`${prefix}tickformat`]: `,.${decimals}f`,
    [`${prefix}hoverformat`]: ",.4f",
  };
}

async function selectPoint(p) {
  selectedPoint = p;
  const d = [
    `<b>${p.survey.toUpperCase()} ${p.band}</b> MJD ${fmt(p.mjd, 4)}`,
    `diff flux ${fmt(p.diff_flux, 0)} ± ${fmt(p.diff_flux_err, 0)} nJy`,
    p.mag ? `mag ${fmt(p.mag)} ± ${fmt(p.mag_err)}` : p.is_negative ? `<span class="pill warn">negative difference</span>` : "",
    p.snr !== undefined ? `S/N ${fmt(p.snr, 1)}` : "",
    p.pixel_flags?.length ? p.pixel_flags.map((f) => `<span class="pill warn">${esc(f)}</span>`).join("") : "",
    p.ss_object_id ? `<span class="pill warn">Rubin ssObjectId ${p.ss_object_id}</span>` : "",
    p.ss_name ? `<span class="pill warn">ZTF ssnamenr ${esc(p.ss_name)} @ ${fmt(p.ss_dist_arcsec, 1)}″</span>` : "",
    p.distnr !== undefined && p.distnr !== null ? `ZTF distnr ${fmt(p.distnr, 1)}″ magnr ${fmt(p.magnr)}` : "",
    p.sgscore1 !== undefined && p.sgscore1 !== null ? `PS1 sgscore ${fmt(p.sgscore1)} @ ${fmt(p.distpsnr1, 1)}″` : "",
  ].filter(Boolean);
  $("#point-detail").innerHTML = d.join(" · ");
  const fitsLink = $("#cutouts-fits");
  fitsLink.hidden = !p.alert_id?.startsWith("lsst:");
  if (!fitsLink.hidden) fitsLink.href = `/api/stamps/${encodeURIComponent(p.alert_id)}.zip`;
  if (!p.alert_id) { $("#cutouts").innerHTML = `<span class="muted">No cutouts for forced photometry.</span>`; return; }
  let th = cur.evidence.thumbs[p.alert_id];
  if (!th) {
    $("#cutouts").innerHTML = Harvest.loading("loading postage stamps…", true);
    try { th = await api(`/api/thumbs/${encodeURIComponent(p.alert_id)}`); cur.evidence.thumbs[p.alert_id] = th; }
    catch { th = {}; }
  }
  if (selectedPoint !== p) return;
  const order = ["science", "template", "difference"];
  $("#cutouts").innerHTML = order.filter((k) => th[k]).map((k) => `<figure><img src="${th[k]}" alt="${k}"><figcaption>${k}</figcaption></figure>`).join("")
    || `<span class="muted">No cutouts available.</span>`;
}

// ---------- field + crossmatch ----------

function toPx(d_east, d_north) {
  const scale = FIELD_PX / fieldFov; // display px per arcsec
  return [FIELD_PX / 2 - d_east * scale, FIELD_PX / 2 - d_north * scale, scale];
}

function zoom(step) {
  const i = FOV_LEVELS.indexOf(fieldFov);
  const j = Math.min(FOV_LEVELS.length - 1, Math.max(0, (i < 0 ? FOV_LEVELS.indexOf(DEFAULT_FOV) : i) + step));
  if (FOV_LEVELS[j] === fieldFov) return;
  fieldFov = FOV_LEVELS[j];
  if (cur) renderField(cur.evidence);
  if (aladin) aladin.setFoV(fieldFov / 3600);
}

// ---------- source classes (what each catalog reports, not a classifier) ----------

const SRC_CLASSES = {
  star: { color: "#4cc9f0", label: "star" },
  galaxy: { color: "#ff66aa", label: "galaxy" },
  agn: { color: "#b07cff", label: "AGN / QSO" },
  transient: { color: "#ff8c1a", label: "known SN / transient" },
  other: { color: "#b0b0b0", label: "unclassified" },
};
const SAME_SOURCE_ARCSEC = 1.0; // rows from different catalogs this close count as one source
const CLASS_PRIORITY = ["agn", "star", "galaxy"]; // which confident outside class wins for an LS source

const SIMBAD_AGN = new Set(["QSO", "AGN", "AG", "Sy1", "Sy2", "SyG", "Bla", "BLL", "LIN", "LeQ", "Q"]);
const SIMBAD_GALAXY = new Set(["G", "GiG", "GiC", "GiP", "BiC", "IG", "PaG", "SBG", "H2G", "EmG", "LSB", "rG", "bCG", "ClG", "GrG", "CGG", "PoG"]);
const SIMBAD_TRANSIENT = new Set(["SN*", "SN", "No*", "Transient", "ev"]);
// old-style candidate codes drop the trailing * (e.g. "LP?" = long-period variable candidate)
const SIMBAD_STAR_CAND = new Set(["LP", "HS", "WD", "BD", "EB", "CV", "RR", "Ce", "RG", "HB", "Pe", "Ae", "Be", "PM", "HV", "Mi", "TT", "Or", "Em", "pA", "WR", "OH", "Y*"]);
const SIMBAD_CLUSTER = new Set(["GlC", "Gl", "OpC", "Cl*", "*Cl", "As*", "C?*"]);

function simbadClass(otype) {
  const raw = String(otype || "");
  const sure = !/\?|_Candidate$/.test(raw);
  const t = raw.replace(/_Candidate$|\?$/, "");
  const cls = SIMBAD_TRANSIENT.has(t) ? "transient" : SIMBAD_AGN.has(t) ? "agn" : SIMBAD_GALAXY.has(t) ? "galaxy"
    : SIMBAD_CLUSTER.has(t) ? "other" : t.endsWith("*") || SIMBAD_STAR_CAND.has(t) ? "star" : "other";
  return { cls, sure: sure && cls !== "other" };
}

function nedClass(type) {
  const t = String(type || "");
  if (t === "SN" || t === "Nova") return { cls: "transient", sure: true };
  if (/^(QSO|AGN|Q_Lens|BLLac|Sy)/.test(t)) return { cls: "agn", sure: true };
  if (/^G/.test(t)) return { cls: "galaxy", sure: true };
  if (t.endsWith("*")) return { cls: "star", sure: true };
  return { cls: "other", sure: false }; // IrS, VisS, UvS, RadioS ...: unclassified detections
}

// {cls, sure, why} for one catalog row, from that catalog alone
function srcClass(cat, r) {
  const at = `${fmt(r.sep, 1)}″`;
  if (cat === "ls") {
    if (r.type === "PSF") return { cls: "star", sure: false, why: `LS PSF at ${at} (point source: star or QSO)` };
    if (r.type === "REX") return { cls: "galaxy", sure: false, why: `LS REX at ${at} (barely resolved)` };
    if (["EXP", "DEV", "SER"].includes(r.type)) return { cls: "galaxy", sure: true, why: `LS ${r.type} at ${at}` };
    return { cls: "other", sure: false, why: `LS ${r.type} at ${at}` };
  }
  if (cat === "gaia") {
    return r.likely_star
      ? { cls: "star", sure: true, why: `Gaia at ${at}, plx S/N ${fmt(r.plx_snr, 1)}, pm S/N ${fmt(r.pm_snr, 1)}` }
      : { cls: "star", sure: false, why: `Gaia at ${at}, no significant plx/pm` };
  }
  if (cat === "milliquas") {
    const sure = /^[QABKN]/.test(r.Type || ""); // R, X, 2 alone are radio/X-ray candidates
    return { cls: "agn", sure, why: `Milliquas ${r.Type} at ${at}` };
  }
  if (cat === "simbad") return { ...simbadClass(r.otype), why: `SIMBAD ${r.otype} at ${at}` };
  if (cat === "ned") return { ...nedClass(r.type), why: `NED ${r.type} at ${at}` };
  if (cat === "euclid") {
    // PHZ's star/galaxy/QSO class, sure when MER's point-like probability agrees with it
    const cls = { star: "star", galaxy: "galaxy", QSO: "agn" }[r.phz_class] || "other";
    const p = r.point_like_prob;
    const sure = p != null && ((cls === "star" && p > 0.9) || (cls === "galaxy" && p < 0.1) || (cls === "agn" && p > 0.9));
    return { cls, sure, why: `Euclid ${r.phz_class || "mixed/undecided"} at ${at}${p != null ? `, point-like probability ${fmt(p, 2)}` : ""}` };
  }
  return { cls: "other", sure: false, why: `${cat} at ${at}` };
}

function literatureRows(xm) {
  return ["gaia", "milliquas", "simbad", "ned"].flatMap((cat) => (xm[cat] || []).map((r) => ({ cat, r, c: srcClass(cat, r) })));
}

const offsetSep = (a, b) => Math.hypot(a.d_east - b.d_east, a.d_north - b.d_north);

// LS shape says star or galaxy; a confident class from another catalog at the
// same spot (Gaia parallax, Milliquas, SIMBAD/NED type) confirms or overrides it.
function lsClass(s, xm) {
  const own = srcClass("ls", s);
  const near = literatureRows(xm).filter((o) => o.c.sure && CLASS_PRIORITY.includes(o.c.cls) && offsetSep(s, o.r) <= SAME_SOURCE_ARCSEC);
  if (!near.length) return own;
  const best = CLASS_PRIORITY.find((k) => near.some((o) => o.c.cls === k));
  const why = [own.why, ...near.map((o) => o.c.why)].join("; ");
  if (best === own.cls) return { cls: own.cls, sure: true, why };
  if (own.sure) return { cls: own.cls, sure: false, why: `${why} (catalogs disagree)` };
  return { cls: best, sure: true, why };
}

function classChip(c, detail) {
  const k = SRC_CLASSES[c.cls];
  const unsure = !c.sure && c.cls !== "other";
  return `<span class="cls ${unsure ? "unsure" : ""}" style="--c:${k.color}" title="${esc(c.why)}">${esc(k.label)}${unsure ? "?" : ""}${detail ? ` · ${esc(detail)}` : ""}</span>`;
}

// every catalog row within SAME_SOURCE_ARCSEC of the alert, so it's clear what sits underneath: Legacy Survey, Gaia,
// Milliquas, SIMBAD, NED, Euclid DR1 and PS1 (no class: just a detection), and any Euclid strong lens whose own match
// radius takes in the alert
function classSummary(xm, ev) {
  const euOn = !!(ev?.euclid && !ev.euclid.off), eu = euOn ? ev.euclid.sources || [] : [];
  const rows = [
    ...(xm.legacy_survey || []).map((s) => ({ sep: s.sep, c: lsClass(s, xm), name: `LS ${s.type}` })),
    ...literatureRows(xm).map((o) => ({ sep: o.r.sep, c: o.c, name: { gaia: "Gaia", milliquas: "Milliquas", simbad: `SIMBAD ${o.r.otype}`, ned: `NED ${o.r.type}` }[o.cat] })),
    ...eu.map((s) => ({ sep: s.sep, c: srcClass("euclid", s), name: `Euclid ${s.phz_class || "source"}` })),
    // PS1 has no class of its own: it says only that something is detected there
    ...(xm.ps1 || []).map((s) => ({ sep: s.sep, c: { cls: "other", sure: false, why: `PS1 detection at ${fmt(s.sep, 1)}″ (no class)` }, name: "PS1" })),
  ].filter((o) => o.sep !== null && o.sep !== undefined && o.sep <= SAME_SOURCE_ARCSEC).sort((a, b) => a.sep - b.sep);
  // a Euclid strong lens whose own match radius (2-10") takes in the alert
  const lenses = euOn ? (ev.euclid.lenses || []).filter((l) => l.sep <= l.radius_arcsec) : [];
  const lensChips = lenses.map((l) => `<span class="pill warn" title="Euclid DR1 strong lens ${esc(l.name)}, ${fmt(l.sep, 1)}″ away, within its ${fmt(l.radius_arcsec, 0)}″ match radius">Euclid strong lens ${esc(l.name)} ${fmt(l.sep, 1)}″</span>`).join("");
  const waiting = ["Euclid"].filter((k) => cur?.pending?.includes(k));
  const body = rows.map((o) => classChip(o.c, `${o.name} ${fmt(o.sep, 1)}″`)).join("") + lensChips
    || `<span class="muted">no catalog source within ${SAME_SOURCE_ARCSEC}″</span>`;
  const note = waiting.length ? ` <span class="muted">(${waiting.join(" and ")} still loading)</span>` : "";
  return `<h3>At the alert position (≤${SAME_SOURCE_ARCSEC}″)</h3><div>${body}${note}</div>`;
}

// The archival cone search (archival.py) on the field: its radius around the alert position, and once searched,
// the ZTF DR objects (×) and PS1 sources (+) whose points it returned, so it's clear whose light curve that is.
const ARCHIVAL_COLOR = "#22d3ee";

function archivalOverlay(arch, scale, c) {
  if (!arch || arch.off) return "";
  const r = arch.radius_arcsec ?? CFG.archival_radius;
  const what = arch.not_searched ? "not searched yet" : arch.sources ? `${arch.sources.length} source(s) matched` : "searched before sources were recorded";
  let svg = `<circle cx="${c}" cy="${c}" r="${r * scale}" fill="none" stroke="${ARCHIVAL_COLOR}" stroke-width="1.5" stroke-dasharray="5 3" pointer-events="none"><title>archival search radius ${r}″ (${what})</title></circle>`;
  for (const s of arch.sources || []) {
    const [x, y] = toPx(s.d_east, s.d_north), name = ARCHIVAL[s.survey]?.name || s.survey;
    const title = `<title>${esc(name)} ${esc(s.id)}: ${s.n} points (${esc(s.bands)}), ${fmt(s.sep, 2)}″ from the alert</title>`;
    svg += s.survey === "ps1"
      ? `<path d="M${x - 5} ${y}h10M${x} ${y - 5}v10" stroke="${ARCHIVAL_COLOR}" stroke-width="2">${title}</path>`
      : `<path d="M${x - 4} ${y - 4}l8 8M${x + 4} ${y - 4}l-8 8" stroke="${ARCHIVAL_COLOR}" stroke-width="2">${title}</path>`;
  }
  return svg;
}

// Euclid DR1 sources on the field (euclid.py) as triangles in their class color (here and in Aladin), dashed when unsure like the rest,
// and any Euclid strong lens as a dashed orange circle of its match radius
function euclidOverlay(eu, scale, dash) {
  if (!eu || eu.off) return "";
  let svg = "";
  for (const s of eu.sources || []) {
    const [x, y] = toPx(s.d_east, s.d_north), c = srcClass("euclid", s);
    const picked = euclidSpec.object === cur?.evidence.object_id && euclidSpec.picked === s.object_id;
    const z = s.z_spec != null && s.phz_class !== "star" ? ` z_spec=${fmt(s.z_spec, 3)}` : "";
    svg += `<path d="M${x} ${y - (picked ? 9 : 6)}l${picked ? 8 : 5.5} ${picked ? 14 : 9.5}h${picked ? -16 : -11}z" fill="${picked ? SRC_CLASSES[c.cls].color + "55" : "none"}" stroke="${picked ? "#fff" : SRC_CLASSES[c.cls].color}" stroke-width="${picked ? 2.5 : 1.4}" ${picked ? "" : dash(c)}>`
      + `<title>Euclid ${esc(s.survey)} ${esc(String(s.object_id).slice(-7))} VIS=${fmt(s.mag_vis)} z_phot=${fmt(s.z_phot)}${z}: ${esc(c.why)}</title></path>`;
  }
  for (const l of eu.lenses || []) {
    if (l.d_east == null) continue;  // looked up before lens offsets were kept
    const [x, y] = toPx(l.d_east, l.d_north);
    svg += `<circle cx="${x}" cy="${y}" r="${Math.max(l.radius_arcsec * scale, 6)}" fill="none" stroke="#ff8c1a" stroke-width="1.6" stroke-dasharray="6 3"><title>Euclid strong lens ${esc(l.name)}, match radius ${fmt(l.radius_arcsec, 1)}″</title></circle>`;
  }
  return svg;
}

function renderField(ev) {
  const xm = ev.xmatch || {};
  const pixscale = (fieldFov / LS_SIZE).toFixed(4);
  const url = `https://www.legacysurvey.org/viewer/cutout.jpg?ra=${ev.ra}&dec=${ev.dec}&layer=ls-dr10&pixscale=${pixscale}&size=${LS_SIZE}`;
  $("#fov").textContent = `${fieldFov}″`;
  $("#zoom-in").disabled = fieldFov === FOV_LEVELS[0];
  $("#zoom-out").disabled = fieldFov === FOV_LEVELS[FOV_LEVELS.length - 1];
  let svg = "";
  const scale = toPx(0, 0)[2];
  const dash = (c) => (c.sure ? "" : `stroke-dasharray="3 2"`);
  for (const s of xm.legacy_survey || []) {
    const [x, y] = toPx(s.d_east, s.d_north);
    const c = lsClass(s, xm), color = SRC_CLASSES[c.cls].color;
    const title = `<title>${esc(SRC_CLASSES[c.cls].label)}${c.sure ? "" : "?"} r=${fmt(s.mag_r)}: ${esc(c.why)}</title>`;
    if (s.type === "PSF" || !s.a) {
      svg += `<circle class="src" data-ls="${s.ls_id}" cx="${x}" cy="${y}" r="5" fill="none" stroke="${color}" stroke-width="1.4" ${dash(c)}>${title}</circle>`;
    } else {
      const isChosen = hostIs("ls_dr10", s.ls_id);
      svg += `<ellipse class="src" data-ls="${s.ls_id}" cx="${x}" cy="${y}" rx="${Math.max(s.b * scale, 3)}" ry="${Math.max(s.a * scale, 3)}"
        transform="rotate(${-s.pa_deg} ${x} ${y})" fill="${isChosen ? "rgba(255,210,0,.25)" : "none"}" stroke="${isChosen ? "#ffd200" : color}" stroke-width="${isChosen ? 2.5 : 1.4}" ${isChosen ? "" : dash(c)}>
        ${title.replace("</title>", ` zphot=${fmt(s.z_phot_median)} dDLR=${fmt(s.d_dlr)}</title>`)}</ellipse>`;
    }
  }
  // SIMBAD / NED / Milliquas positions as diamonds; unclassified ones (IrS, VisS ...) stay table-only
  for (const o of literatureRows(xm).filter((o) => o.cat !== "gaia" && o.c.cls !== "other")) {
    const [x, y] = toPx(o.r.d_east, o.r.d_north);
    svg += `<path d="M${x} ${y - 6}l6 6l-6 6l-6 -6z" fill="none" stroke="${SRC_CLASSES[o.c.cls].color}" stroke-width="1.4" ${dash(o.c)}><title>${esc(o.c.why)}</title></path>`;
  }
  (xm.host_candidates || []).forEach((h, i) => {
    const [x, y] = toPx(h.d_east, h.d_north);
    svg += `<text class="rank" x="${x + 7}" y="${y - 7}">${i + 1}</text>`;
  });
  // your host, from whichever catalog, as a yellow ring; its matches in other catalogs as small dashed ones
  const host = realHost();
  if (host && host.d_east != null) {
    const [x, y] = toPx(host.d_east, host.d_north);
    svg += `<circle cx="${x}" cy="${y}" r="13" fill="none" stroke="#ffd200" stroke-width="2.5" pointer-events="none"><title>your host: ${esc(host.name)}</title></circle>`;
    for (const m of host.matches || []) {
      if (m.d_east == null) continue;
      const [mx, my] = toPx(m.d_east, m.d_north);
      svg += `<circle cx="${mx}" cy="${my}" r="8" fill="none" stroke="#ffd200" stroke-width="1.2" stroke-dasharray="2 2" pointer-events="none"><title>same galaxy as your host: ${esc(m.name)}</title></circle>`;
    }
  }
  for (const g of xm.gaia || []) {
    const [x, y] = toPx(g.d_east, g.d_north);
    svg += `<path d="M${x - 6} ${y}h12M${x} ${y - 6}v12" stroke="${SRC_CLASSES.star.color}" stroke-width="${g.likely_star ? 2 : 1.2}" stroke-opacity="${g.likely_star ? 1 : 0.6}"><title>Gaia G=${fmt(g.Gmag)} plxSNR=${fmt(g.plx_snr, 1)} pmSNR=${fmt(g.pm_snr, 1)}</title></path>`;
  }
  svg += euclidOverlay(ev.euclid, scale, dash);
  const c = FIELD_PX / 2;
  svg += archivalOverlay(ev.archival, scale, c);
  if (xm.radius_arcsec && xm.radius_arcsec * scale < FIELD_PX * 0.7) {
    svg += `<circle cx="${c}" cy="${c}" r="${xm.radius_arcsec * scale}" fill="none" stroke="#fff" stroke-opacity=".35" stroke-dasharray="2 4"><title>crossmatch radius ${xm.radius_arcsec}″</title></circle>`;
  }
  svg += `<circle cx="${c}" cy="${c}" r="9" fill="none" stroke="#0f0" stroke-width="1.5" stroke-dasharray="3 2"/>`;
  svg += `<text x="8" y="22" fill="#fff" font-size="17" font-weight="600" paint-order="stroke" stroke="#000" stroke-width="3">N↑ E←  ${fieldFov}″</text>`;
  svg += `<circle id="hover-ring" r="12" fill="none" stroke="#fff" stroke-width="1.5" visibility="hidden" pointer-events="none"/>`;
  $("#field").innerHTML = `<img src="${url}" alt="Legacy Survey cutout"><svg viewBox="0 0 ${FIELD_PX} ${FIELD_PX}">${svg}</svg>`;
  attachHostPicker(xm, ev);
  $("#field-legend").innerHTML = `
    <div><i style="border-color:#0f0"></i>alert position</div>
    <div><i style="border-color:#ffd200;background:rgba(255,210,0,.3)"></i>your host</div>
    ${Object.values(SRC_CLASSES).map((k) => `<div><i style="border-color:${k.color}"></i>${k.label}</div>`).join("")}
    ${ev.archival && !ev.archival.off ? `<div><i style="border-color:${ARCHIVAL_COLOR};border-style:dashed"></i>archival search (× ZTF DR, + PS1 source)</div>` : ""}
    <div><i style="border-color:var(--muted);border-style:dashed"></i>dashed = uncertain</div>
    ${(ev.euclid?.lenses || []).some((l) => l.d_east != null) ? `<div><i style="border-color:#ff8c1a;border-style:dashed"></i>Euclid strong lens</div>` : ""}
    <div>○ LS (ellipse = half-light) · ◇ SIMBAD/NED/Milliquas · + Gaia (bold = sig. plx/pm)${(ev.euclid?.sources || []).length ? " · △ Euclid DR1" : ""}</div>`;
}

// ---------- detection offsets (ANTARES-style polar plot) ----------

function renderAstrometry(ev) {
  const dets = ev.points.filter((p) => p.kind === "detection" && p.ra !== undefined && p.ra !== null);
  if (!dets.length) { $("#astro").innerHTML = `<div class="muted" style="font-size:12px">no per-detection positions</div>`; return; }
  // reference = mean LSST position (LSST astrometry is the sharper of the two)
  const ref = dets.some((p) => p.survey === "lsst") ? dets.filter((p) => p.survey === "lsst") : dets;
  const ra0 = ref.reduce((s, p) => s + p.ra, 0) / ref.length, dec0 = ref.reduce((s, p) => s + p.dec, 0) / ref.length;
  const cosd = Math.cos((dec0 * Math.PI) / 180);
  const off = dets.map((p) => {
    const e = (p.ra - ra0) * cosd * 3600, n = (p.dec - dec0) * 3600;
    return { p, e, n, r: Math.hypot(e, n), theta: (Math.atan2(e, n) * 180) / Math.PI }; // PA, north through east
  });
  const rmax = Math.max(1, ...off.map((o) => o.r)) * 1.15;
  const tmin = Math.min(...dets.map((p) => p.mjd)), tmax = Math.max(...dets.map((p) => p.mjd));
  const css = getComputedStyle(document.documentElement);
  const ink = css.getPropertyValue("--ink"), line = css.getPropertyValue("--line");
  const traces = ["lsst", "ztf"].map((s) => {
    const o = off.filter((x) => x.p.survey === s);
    return {
      type: "scatterpolar", mode: "markers", name: s.toUpperCase(),
      r: o.map((x) => x.r), theta: o.map((x) => x.theta), customdata: o.map((x) => x.p.alert_id),
      text: o.map((x) => `MJD ${x.p.mjd.toFixed(4)} · ${x.p.band} · ${x.r.toFixed(2)}″`),
      hovertemplate: "%{text}<extra></extra>",
      marker: {
        size: 6, symbol: s === "lsst" ? "circle" : "square",
        color: o.map((x) => x.p.mjd), cmin: tmin, cmax: tmax === tmin ? tmin + 1 : tmax, colorscale: "Viridis",
        showscale: false,
      },
    };
  }).filter((t) => t.r.length);
  Plotly.newPlot("astro", traces, {
    margin: { l: 24, r: 24, t: 14, b: 14 }, showlegend: false,
    paper_bgcolor: "rgba(0,0,0,0)", font: { color: ink, size: 9 },
    polar: {
      bgcolor: "rgba(0,0,0,0)",
      radialaxis: { range: [0, rmax], angle: 90, ticksuffix: "″", gridcolor: line, linecolor: line, dtick: rmax > 3 ? undefined : 0.5 },
      // north up, east left (sky view): PA increases counterclockwise from the top
      angularaxis: { rotation: 90, direction: "counterclockwise", tickvals: [0, 90, 180, 270], ticktext: ["DEC+", "RA+", "DEC−", "RA−"], gridcolor: line, linecolor: line },
    },
  }, { displaylogo: false, displayModeBar: false, responsive: true });
  $("#astro").on("plotly_click", (d) => {
    const p = cur.evidence.points.find((q) => q.alert_id === d.points[0].customdata);
    if (p) selectPoint(p);
  });
  // the plot stands alone; what its colors and offsets mean is behind the "i", and only a mover warning shows
  const summary = astrometrySummary(off, ref.length);
  $("#astro-info").innerHTML = `${dets.length} detections, offset from the mean ${ref === dets ? "" : "LSST "}position (north up, east left).
    Color is time: dark purple is the first detection (MJD ${fmt(tmin, 1)}), yellow the latest (MJD ${fmt(tmax, 1)}).
    Circles are LSST, squares ZTF. Click a point to see its cutouts.<br><br>${summary}`;
  $("#astro-flag").innerHTML = summary.includes("pill warn") ? `<span class="pill warn">consistent with a mover</span>` : "";
}

function astrometrySummary(off, nRef) {
  const lsst = off.filter((o) => o.p.survey === "lsst");
  const rms = lsst.length > 1 ? Math.sqrt(lsst.reduce((s, o) => s + o.r * o.r, 0) / lsst.length) : null;
  const errs = lsst.map((o) => o.p.pos_err_arcsec).filter((e) => e);
  const medErr = errs.length ? errs.sort((a, b) => a - b)[Math.floor(errs.length / 2)] : null;
  let html = `max offset <b>${fmt(Math.max(...off.map((o) => o.r)), 2)}″</b>`;
  if (rms !== null) html += `<br>LSST rms scatter <b>${fmt(rms, 2)}″</b>` + (medErr ? ` <span class="muted">(median pos. err ${fmt(medErr, 3)}″)</span>` : "");
  // apparent motion: straight-line fit of offset vs time within the same night
  const last = Math.max(...off.map((o) => o.p.mjd));
  const night = off.filter((o) => last - o.p.mjd < 0.5);
  if (night.length >= 2) {
    const fit = (key) => {
      const tm = night.reduce((s, o) => s + o.p.mjd, 0) / night.length, ym = night.reduce((s, o) => s + o[key], 0) / night.length;
      const sxx = night.reduce((s, o) => s + (o.p.mjd - tm) ** 2, 0);
      return sxx > 0 ? night.reduce((s, o) => s + (o.p.mjd - tm) * (o[key] - ym), 0) / sxx : 0;
    };
    const span_h = (Math.max(...night.map((o) => o.p.mjd)) - Math.min(...night.map((o) => o.p.mjd))) * 24;
    if (span_h > 0.05) {
      const rate = Math.hypot(fit("e"), fit("n")) / 24; // arcsec / hour
      const moving = rate * span_h > 3 * (medErr || 0.05) && rate > 0.5;
      html += `<br>same-night motion <b>${fmt(rate, 2)}″/hr</b> over ${fmt(span_h, 2)} h` +
        (moving ? ` <span class="pill warn">consistent with a mover</span>` : "");
    }
  }
  return html;
}

// ---------- Aladin Lite (loaded on first use) ----------

const ALADIN_JS = "https://cdn.jsdelivr.net/npm/aladin-lite@3.8.2/dist/aladin.js";
let aladin = null, aladinReady = null, aladinCats = [];

function loadAladin() {
  // the npm build is an ES module (default export = the "A" API object)
  aladinReady ||= import(ALADIN_JS).then(async (mod) => {
    window.A = mod.default;
    await A.init;
    aladin = A.aladin("#aladin", {
      survey: $("#aladin-survey").value, fov: DEFAULT_FOV / 3600, showReticle: true,
      showCooGrid: false, showProjectionControl: false, showFullscreenControl: true, showLayersControl: true,
    });
    aladin.on("objectClicked", (obj) => {
      const id = obj && obj.data && obj.data.ls_id;
      const s = id && (cur?.evidence.xmatch?.legacy_survey || []).find((q) => String(q.ls_id) === id);
      if (s) setHost(hostFrom(s));
    });
    return aladin;
  });
  return aladinReady;
}

function setAladinSurvey(id) {
  (aladin.setBaseImageLayer || aladin.setImageSurvey).call(aladin, id);
}

async function updateAladin(ev) {
  try { await loadAladin(); } catch (e) {
    $("#aladin").innerHTML = `<div class="err" style="padding:12px">Aladin Lite could not start: ${esc(e.message || e)}.
      It needs WebGL2 (current Chrome / Firefox / Safari). The LS DR10 panel still works.</div>`;
    return;
  }
  if (cur?.evidence !== ev) return;
  aladin.gotoRaDec(ev.ra, ev.dec);
  aladin.setFoV(fieldFov / 3600);
  if (aladin.removeLayers) aladin.removeLayers(); // clears overlays (catalogs), not the image layer
  aladinCats = [];
  const xm = ev.xmatch || {};
  const mk = (name, color, shape, items) => {
    if (!items.length) return;
    const cat = A.catalog({ name, color, shape, sourceSize: 14, onClick: "showPopup" });
    aladin.addCatalog(cat);
    cat.addSources(items);
    aladinCats.push(cat);
  };
  const ls = (xm.legacy_survey || []).filter((s) => !hostIs("ls_dr10", s.ls_id)).map((s) => ({ s, c: lsClass(s, xm) }));
  const lit = literatureRows(xm).filter((o) => o.cat !== "gaia" && o.c.cls !== "other");
  const ra = (r) => r.ra ?? r.RAJ2000, dec = (r) => r.dec ?? r.DEJ2000;
  for (const [k, cls] of Object.entries(SRC_CLASSES)) {
    const label = (c) => `${cls.label}${c.sure || k === "other" ? "" : "?"}`;
    mk(`LS DR10: ${cls.label}`, cls.color, "circle", ls.filter((o) => o.c.cls === k)
      .map(({ s, c }) => A.source(s.ra, s.dec, { name: `LS ${s.type}`, class: label(c), why: c.why, r: fmt(s.mag_r), z_phot: fmt(s.z_phot_median), dDLR: fmt(s.d_dlr), ls_id: String(s.ls_id) })));
    mk(`SIMBAD/NED/Milliquas: ${cls.label}`, cls.color, "rhomb", lit.filter((o) => o.c.cls === k && ra(o.r) !== undefined)
      .map(({ r, c }) => A.source(ra(r), dec(r), { name: c.why, class: label(c) })));
  }
  const eu = ev.euclid && !ev.euclid.off ? ev.euclid : {};
  for (const [k, cls] of Object.entries(SRC_CLASSES)) {
    mk(`Euclid DR1: ${cls.label}`, cls.color, "triangle", (eu.sources || []).map((s) => ({ s, c: srcClass("euclid", s) })).filter((o) => o.c.cls === k)
      .map(({ s, c }) => A.source(s.ra, s.dec, { name: `Euclid ${s.survey} ${s.object_id}`, class: `${cls.label}${c.sure || k === "other" ? "" : "?"}`, why: c.why,
        VIS: fmt(s.mag_vis), H: fmt(s.mag_h), z_phot: fmt(s.z_phot), z_spec: s.z_spec != null && s.phz_class !== "star" ? fmt(s.z_spec, 4) : "—" })));
  }
  mk("Euclid strong lenses", "#ff8c1a", "circle", (eu.lenses || []).filter((l) => l.ra != null).map((l) => A.source(l.ra, l.dec, { name: l.name, match_radius: `${l.radius_arcsec}″` })));
  mk("Gaia DR3", SRC_CLASSES.star.color, "plus", (xm.gaia || []).map((g) => A.source(g.RA_ICRS, g.DE_ICRS, { name: "Gaia", G: fmt(g.Gmag), plx_snr: fmt(g.plx_snr, 1), pm_snr: fmt(g.pm_snr, 1) })));
  const host = realHost();
  if (host) {
    const ra = host.ra ?? ev.ra + host.d_east / 3600 / Math.cos((ev.dec * Math.PI) / 180), dec = host.dec ?? ev.dec + host.d_north / 3600;
    mk("your host", "#ffd200", "square", [A.source(ra, dec, { name: `host: ${host.name}`, catalog: HOST_CATALOGS[host.catalog],
      matches: (host.matches || []).map((m) => m.name).join(", ") || "none" })]);
  }
}

const PICK_RADIUS_PX = 30;
const EUCLID_PICK_BIAS_PX = 4;  // an LS source this much farther than a Euclid one still wins the click

// Click/hover anywhere on the field picks the nearest Legacy Survey source,
// so tiny ellipses don't have to be hit exactly.
function attachHostPicker(xm, ev) {
  const svgEl = $("#field svg");
  const ring = $("#hover-ring");
  // LS sources set the host; Euclid sources (euclidOverlay) only highlight their row in the crossmatch card.
  // An LS source wins a near-tie, so picking a host where Euclid saw the same galaxy works as before.
  const eu = ev?.euclid && !ev.euclid.off ? ev.euclid.sources || [] : [];
  const sources = [
    ...(xm.legacy_survey || []).map((s) => ({ s, px: toPx(s.d_east, s.d_north), bias: EUCLID_PICK_BIAS_PX })),
    ...eu.map((s) => ({ s, euclid: true, px: toPx(s.d_east, s.d_north), bias: 0 })),
  ];
  const nearest = (e) => {
    const r = svgEl.getBoundingClientRect();
    const mx = ((e.clientX - r.left) / r.width) * FIELD_PX, my = ((e.clientY - r.top) / r.height) * FIELD_PX;
    let best = null, bestD = PICK_RADIUS_PX;
    for (const o of sources) {
      const d = Math.hypot(o.px[0] - mx, o.px[1] - my) - o.bias;
      if (d < bestD) { best = o; bestD = d; }
    }
    return best;
  };
  svgEl.onmousemove = (e) => {
    const o = nearest(e);
    if (!o) { ring.setAttribute("visibility", "hidden"); $("#field-hover").innerHTML = "&nbsp;"; return; }
    ring.setAttribute("cx", o.px[0]); ring.setAttribute("cy", o.px[1]); ring.setAttribute("visibility", "visible");
    if (o.euclid) {
      const s = o.s, z = s.z_spec != null && s.phz_class !== "star" ? ` · z_spec ${fmt(s.z_spec, 4)}` : "";
      $("#field-hover").innerHTML = `Euclid <b>${esc(s.phz_class || "source")}</b> (${esc(s.survey)}) · sep ${fmt(s.sep, 1)}″ · VIS ${fmt(s.mag_vis)} · z_phot ${fmt(s.z_phot)}${z} — click to ${euclidSpec.picked === s.object_id ? "unmark" : "find it in the crossmatch"}`;
      return;
    }
    const s = o.s, rank = (xm.host_candidates || []).findIndex((h) => String(h.ls_id) === String(s.ls_id));
    $("#field-hover").innerHTML = `${rank >= 0 ? `<b>#${rank + 1}</b> ` : ""}LS <b>${esc(s.type)}</b> · sep ${fmt(s.sep, 1)}″ · dDLR ${fmt(s.d_dlr)} · r ${fmt(s.mag_r)} · z_phot ${fmt(s.z_phot_median)}${s.z_spec ? ` · z_spec ${fmt(s.z_spec, 4)}` : ""} — click to set host`;
  };
  svgEl.onmouseleave = () => { ring.setAttribute("visibility", "hidden"); $("#field-hover").innerHTML = "&nbsp;"; };
  svgEl.onclick = (e) => {
    const o = nearest(e);
    if (!o) return;
    if (o.euclid) { pickEuclid(ev, o.s.object_id, true); return; }
    setHost(hostIs("ls_dr10", o.s.ls_id) ? null : hostFrom(o.s)); // clicking the chosen host again clears it
  };
}

// ---------- the host, from any galaxy catalog, and its matches in the other catalogs ----------
// The host is one source the labeler picks from a catalog that lists galaxies (HOST_CATALOGS_PICKABLE). The same
// galaxy's entries in the other catalogs are its matches: found on their own when exactly one entry of a catalog lies
// within hostMatchRadius of the host (a non-star; where a catalog has several, a single galaxy- or AGN-typed one, or the
// nearest when clearly nearer, autoMatches),
// and added or dropped by hand with the tables' buttons. The label keeps all of it whole (entryOf), since a labeled
// object's crossmatch keeps only its best-ranked Legacy Survey host. A host saved before matches existed is
// {catalog: "ls_dr10", ls_id, ...} and reads as one with no matches (normalizeHost).
const HOST_CATALOGS = { ls_dr10: "LS", euclid_dr1: "Euclid", ned: "NED", simbad: "SIMBAD", gaia_dr3: "Gaia DR3",
                        milliquas: "Milliquas", ps1: "PS1" };
const HOST_CATALOGS_PICKABLE = new Set(["ls_dr10", "euclid_dr1", "ned", "simbad"]);
const HOST_MATCH_MIN_ARCSEC = 1.0, HOST_MATCH_MAX_ARCSEC = 5.0, HOST_MATCH_SIZE_FRACTION = 0.5, HOST_MATCH_CLEAR = 0.5;

const raOf = (r) => r.ra ?? r.RA_ICRS ?? r.RAJ2000, decOf = (r) => r.dec ?? r.DE_ICRS ?? r.DEJ2000;
// a row's offset from the alert in arcsec (east, north): its own, else from its position
function offsetOf(r, ev) {
  if (r.d_east != null && r.d_north != null) return [r.d_east, r.d_north];
  const ra = raOf(r), dec = decOf(r);
  if (ra == null || dec == null) return null;
  const cosd = Math.cos((ev.dec * Math.PI) / 180);
  return [(((ra - ev.ra + 540) % 360) - 180) * cosd * 3600, (dec - ev.dec) * 3600];
}
const apart = (a, b) => (a && b ? Math.hypot(a[0] - b[0], a[1] - b[1]) : Infinity);

// Every catalog entry the evidence holds, as { catalog, id, r }
function catalogRows(ev) {
  const xm = ev?.xmatch || {}, on = (d) => (d && !d.off ? d.sources || [] : []);
  return [
    ...((xm.legacy_survey || []).length ? xm.legacy_survey : xm.host_candidates || []).map((r) => ({ catalog: "ls_dr10", id: String(r.ls_id), r })),
    ...on(ev?.euclid).map((r) => ({ catalog: "euclid_dr1", id: String(r.object_id), r })),
    ...(xm.ned || []).map((r) => ({ catalog: "ned", id: String(r.name), r })),
    ...(xm.simbad || []).map((r) => ({ catalog: "simbad", id: String(r.main_id), r })),
    ...(xm.gaia || []).map((r) => ({ catalog: "gaia_dr3", id: String(r.Source), r })),
    ...(xm.milliquas || []).map((r) => ({ catalog: "milliquas", id: String(r.Name), r })),
    ...(xm.ps1 || []).map((r) => ({ catalog: "ps1", id: String(r.objID), r })),
  ];
}

// The class a catalog gives an entry (the vetter's star/galaxy/AGN chips)
function entryClass(catalog, r, ev) {
  if (catalog === "ls_dr10") return lsClass(r, ev?.xmatch || {});
  if (catalog === "euclid_dr1") return srcClass("euclid", r);
  if (catalog === "gaia_dr3") return srcClass("gaia", r);
  if (catalog === "ps1") return { cls: "other", sure: false, why: "PS1 detection (no class)" };
  return srcClass(catalog, r);
}

// What the label keeps of an entry: its name, position, class, redshift (z_kind: spec, photo-z, or what the catalog
// calls it) and size, whatever the catalog. Legacy Survey entries keep their own field names too, as hosts always had.
function entryOf(catalog, r, ev) {
  const off = offsetOf(r, ev) || [null, null], c = entryClass(catalog, r, ev);
  const e = { catalog, ra: raOf(r) ?? null, dec: decOf(r) ?? null, sep: r.sep ?? Math.hypot(off[0], off[1]),
              d_east: off[0], d_north: off[1], cls: c.cls, cls_sure: !!c.sure };
  const z = (spec, phot, lo, hi) => Object.assign(e, { z_spec: spec ?? null, z_phot: phot ?? null, z_phot_lo: lo ?? null, z_phot_hi: hi ?? null });
  if (catalog === "ls_dr10") {
    Object.assign(e, { id: String(r.ls_id), name: `LS ${r.ls_id}`, type: r.type, d_dlr: r.d_dlr ?? null, size_arcsec: r.shape_r ?? null,
      ls_id: String(r.ls_id), mag_g: r.mag_g, mag_r: r.mag_r, mag_z: r.mag_z, shape_r: r.shape_r,
      z_phot_median: r.z_phot_median, z_phot_l68: r.z_phot_l68, z_phot_u68: r.z_phot_u68 });
    z(r.z_spec, r.z_phot_median, r.z_phot_l68, r.z_phot_u68);
  } else if (catalog === "euclid_dr1") {
    Object.assign(e, { id: String(r.object_id), name: `Euclid ${r.object_id}`, type: r.survey, phz_class: r.phz_class,
      size_arcsec: r.semimajor_arcsec ?? null, mag_vis: r.mag_vis, mag_h: r.mag_h, z_spec_prob: r.z_spec_prob ?? null });
    z(r.phz_class === "star" ? null : r.z_spec, r.z_phot, r.z_phot_70?.[0], r.z_phot_70?.[1]);
  } else if (catalog === "ned") {
    // NED's redshift flag: it adds PHOT or EST to mark a non-spectroscopic redshift, so no flag reads as spectroscopic;
    // codes its help doesn't define (SLS, ":", "?") stay unconfirmed, and rows cached before the flag was fetched say
    // nothing (z_kind "unknown"). Only a spectroscopic one goes with the spec-z's.
    const flag = r.z_flag === undefined ? null : String(r.z_flag || "").trim();
    const kind = flag === null ? "unknown" : !flag ? "spec" : /^PHOT/i.test(flag) ? "photo-z" : /^EST/i.test(flag) ? "estimate"
      : `flag ${flag}, unconfirmed`;
    Object.assign(e, { id: String(r.name), name: String(r.name), type: r.type, z_kind: posZ(r.z) ? kind : null });
    z(kind === "spec" ? r.z : null, kind === "spec" ? null : r.z);
  } else if (catalog === "simbad") {
    Object.assign(e, { id: String(r.main_id), name: String(r.main_id), type: r.otype });
    z(r.rvz_redshift);
  } else if (catalog === "gaia_dr3") {
    Object.assign(e, { id: String(r.Source), name: `Gaia DR3 ${r.Source}`, mag_g: r.Gmag, plx_snr: r.plx_snr, pm_snr: r.pm_snr });
  } else if (catalog === "milliquas") {
    Object.assign(e, { id: String(r.Name), name: String(r.Name), type: r.Type });
    z(r.z);
  } else if (catalog === "ps1") {
    Object.assign(e, { id: String(r.objID), name: `PS1 ${r.objID}`, mag_g: r.gmag, mag_r: r.rmag, mag_i: r.imag, mag_z: r.zmag });
  }
  return e;
}

function normalizeHost(h) {
  if (!h || h.hostless || h.id) return h ? { matches: [], dropped: [], ...h } : h;
  // saved before hosts came from more than Legacy Survey
  return { ...h, catalog: h.catalog || "ls_dr10", id: String(h.ls_id), name: `LS ${h.ls_id}`, size_arcsec: h.shape_r ?? null,
           z_phot: h.z_phot_median ?? null, z_phot_lo: h.z_phot_l68 ?? null, z_phot_hi: h.z_phot_u68 ?? null, matches: [], dropped: [] };
}

const realHost = () => (form.host && !form.host.hostless && form.host.id ? form.host : null);
const hostIs = (catalog, id) => { const h = realHost(); return !!h && h.catalog === catalog && String(h.id) === String(id); };
const hostMatch = (catalog, id) => (realHost()?.matches || []).find((m) => m.catalog === catalog && String(m.id) === String(id));

// how far a catalog entry may lie from the host and still be the same galaxy: half its size (LS half-light radius,
// Euclid semi-major axis; for a NED or SIMBAD host, those of the LS or Euclid galaxy within 2" of it), within
// HOST_MATCH_MIN_ARCSEC..HOST_MATCH_MAX_ARCSEC
function hostMatchRadius(host, rows) {
  let size = host.size_arcsec;
  if (!size) {
    const at = [host.d_east, host.d_north];
    const twin = rows.filter((o) => (o.catalog === "ls_dr10" || o.catalog === "euclid_dr1") && apart(offsetOf(o.r, cur?.evidence), at) <= 2)
      .sort((a, b) => apart(offsetOf(a.r, cur?.evidence), at) - apart(offsetOf(b.r, cur?.evidence), at))[0];
    size = twin && (twin.r.shape_r ?? twin.r.semimajor_arcsec);
  }
  return Math.min(Math.max(HOST_MATCH_SIZE_FRACTION * (size || 0), HOST_MATCH_MIN_ARCSEC), HOST_MATCH_MAX_ARCSEC);
}

// the entries of the other catalogs that are the host on their own (see the top of this section)
function autoMatches(host, ev) {
  const rows = catalogRows(ev), R = hostMatchRadius(host, rows), at = [host.d_east, host.d_north];
  const byCat = {};
  for (const o of rows) {
    if (o.catalog === host.catalog) continue;
    const off = offsetOf(o.r, ev);
    if (apart(off, at) > R) continue;
    const c = entryClass(o.catalog, o.r, ev);
    if (c.cls === "star" && c.sure) continue;  // a star in front of the galaxy, not the galaxy
    (byCat[o.catalog] ||= []).push({ o, c, d: apart(off, at) });
  }
  const out = [];
  for (const list of Object.values(byCat)) {
    let pick = list.length === 1 ? list : list.filter((x) => x.c.cls === "galaxy" || x.c.cls === "agn");
    // a deeper catalog (Euclid) often splits one Legacy Survey galaxy in two: the nearest still counts when it is at
    // most HOST_MATCH_CLEAR as far as the next
    if (pick.length > 1) {
      pick.sort((a, b) => a.d - b.d);
      pick = pick[0].d <= HOST_MATCH_CLEAR * pick[1].d ? [pick[0]] : [];
    }
    if (pick.length === 1) out.push({ ...entryOf(pick[0].o.catalog, pick[0].o.r, ev), sep_host: pick[0].d, auto: true });
  }
  return out;
}

// the host's matches again, now that more catalogs may have loaded: its hand-made ones and drops stay
function refreshHostMatches(ev) {
  const h = realHost();
  if (!h || !ev) return;
  const key = (m) => `${m.catalog}:${m.id}`, dropped = new Set((h.dropped || []).map(key));
  const manual = (h.matches || []).filter((m) => !m.auto);
  const taken = new Set(manual.map((m) => m.catalog));
  h.matches = [...manual, ...autoMatches(h, ev).filter((m) => !dropped.has(key(m)) && !taken.has(m.catalog))];
}

// a host from a catalog row (setHost then finds its matches)
const hostFrom = (s, catalog = "ls_dr10") => ({ ...entryOf(catalog, s, cur?.evidence), matches: [], dropped: [] });

// The tables' host column: make a source the host, or say whether it is the host's galaxy in its own catalog
function hostCell(catalog, id, canHost = true) {
  const h = realHost(), d = `data-cat="${esc(catalog)}" data-id="${esc(id)}"`;
  if (hostIs(catalog, id)) return `<button class="small on host-act" data-act="unset" ${d} title="Your host; click to unset it">host ✓</button>`;
  if (h && h.catalog !== catalog) {
    const m = hostMatch(catalog, id);
    if (m) return `<button class="small on host-act" data-act="drop" ${d} title="${m.auto
      ? `Found on its own: the one ${esc(HOST_CATALOGS[catalog])} entry within ${fmt(hostMatchRadius(h, catalogRows(cur?.evidence)), 1)}″ of your host`
      : "You marked it as your host's galaxy"}; click if it is not the same galaxy">${m.auto ? "same (auto)" : "same ✓"}</button>`;
    return `<button class="small host-act" data-act="add" ${d} title="Mark it as the same galaxy as your host, ${esc(h.name)} (one per catalog)">same?</button>`;
  }
  if (canHost && HOST_CATALOGS_PICKABLE.has(catalog)) return `<button class="small host-act" data-act="set" ${d} title="Make this the host">set host</button>`;
  return `<span class="muted">—</span>`;
}
// a SIMBAD or NED entry can be the host only when its type is a galaxy (or an AGN, which sits in one)
const litHostable = (cat, r) => ["galaxy", "agn"].includes(srcClass(cat, r).cls);
const hostRowClass = (catalog, idOf) => (r) => (hostIs(catalog, idOf(r)) ? " is-host" : hostMatch(catalog, idOf(r)) ? " is-match" : "");

// the host buttons, in the capture phase so a row's own click (marking a Euclid or Gaia source) doesn't fire too
document.addEventListener("click", (e) => {
  const b = e.target.closest(".host-act");
  if (!b || !cur) return;
  e.stopPropagation();
  const { act, cat, id } = b.dataset, ev = cur.evidence, h = realHost();
  const o = catalogRows(ev).find((x) => x.catalog === cat && x.id === id);
  if (act === "set") { if (o) setHost(hostFrom(o.r, cat)); return; }
  if (act === "unset") { setHost(null); return; }
  if (!h) return;
  const same = (m) => m.catalog === cat && String(m.id) === String(id);
  if (act === "add" && o) {
    h.matches = (h.matches || []).filter((m) => m.catalog !== cat);  // one entry per catalog
    h.dropped = (h.dropped || []).filter((m) => !same(m));
    h.matches.push({ ...entryOf(cat, o.r, ev), sep_host: apart(offsetOf(o.r, ev), [h.d_east, h.d_north]), auto: false });
  } else if (act === "drop") {
    h.matches = (h.matches || []).filter((m) => !same(m));
    (h.dropped ||= []).push({ catalog: cat, id });
  }
  setHost(h);
}, true);

// Crossmatch tables show their first (nearest) XM_SHOWN rows; "show more" opens one for the object on screen,
// and it stays open as the crossmatch re-renders (picking a host). A chosen host row always shows.
const XM_SHOWN = 3;
let xmOpen = { object: null, ids: new Set() };

function table(rows, cols, opts = {}) {
  if (!rows || !rows.length) return `<div class="muted" style="font-size:12px">none within radius</div>`;
  const head = cols.map((c) => `<th>${c[0]}</th>`).join("");
  const body = rows.map((r, i) => {
    const cls = (opts.rowClass ? opts.rowClass(r) : "") + (i >= XM_SHOWN ? " extra" : "");
    return `<tr class="${cls}" data-i="${i}">${cols.map((c) => `<td>${typeof c[1] === "function" ? c[1](r) : esc(fmt(r[c[1]], c[2] ?? 2))}</td>`).join("")}</tr>`;
  }).join("");
  const more = rows.length - XM_SHOWN, open = xmOpen.ids.has(opts.id);
  return `<div class="tablewrap ${more > 0 && !open ? "collapsed" : ""}"><table data-t="${opts.id || ""}"><tr>${head}</tr>${body}</table></div>`
    + (more > 0 ? `<button class="small xm-more" data-t="${opts.id}">${open ? "show fewer" : `show ${more} more`}</button>` : "");
}

// YSE PZ's record of archival imaging at the position: green = has data, ✗ = checked and none, ? = not checked.
const ARCHIVE_NAMES = { hst: "HST", jwst: "JWST", chandra: "Chandra", spitzer: "Spitzer" };

function yseArchivesLine(archives) {
  const order = Object.keys(ARCHIVE_NAMES);
  const rank = (k) => (order.includes(k) ? order.indexOf(k) : order.length);
  const entries = Object.entries(archives || {}).sort(([a], [b]) => rank(a) - rank(b));
  if (!entries.length) return "";
  const pill = ([k, v]) => `<span class="pill ${v ? "ok" : ""}" title="${v ? "has data" : v === false ? "no data" : "not checked"}">`
    + `${esc(ARCHIVE_NAMES[k] || k)}${v ? "" : v === false ? " ✗" : ": ?"}</span>`;
  return `<div style="font-size:12px">Archives (YSE PZ): ${entries.map(pill).join("")}</div>`;
}

// What a "type" means in the Legacy Survey (Tractor's light-profile model) and Euclid DR1 (which catalog) tables:
// each type cell shows it on hover, and the section's info bubble lists them all.
const LS_TYPES = {
  PSF: "point source: unresolved, a star or a QSO (or a very compact galaxy)",
  REX: "round exponential: a small, barely resolved galaxy",
  EXP: "exponential disk: a resolved galaxy, disk-like",
  DEV: "de Vaucouleurs (r<sup>1/4</sup>): a resolved galaxy, elliptical-like",
  SER: "Sérsic: a resolved galaxy, profile in between (index fitted)",
  DUP: "a Gaia source that duplicates another model: no flux of its own",
};
const EUCLID_TYPES = {
  deep: "Euclid Deep Survey stack (the Deep Fields): the deepest catalog",
  deep_mode: "an auxiliary field (COSMOS and the like) stacked at Deep depth",
  wide: "Euclid Wide Survey stack: the main survey",
  wide_mode: "a field stacked at Wide depth outside the main Wide Survey catalog",
};
const typeLegend = (types) => `<br><br><b>type</b>:<br>` + Object.entries(types).map(([k, v]) => `<b>${k}</b>: ${v}`).join("<br>");
const typeTitle = (types, k) => (types[k] || "").replace(/<[^>]+>/g, "");

// A small "i" that opens a note, like the card headings' (its text is HTML).
const info = (html) => `<details class="info"><summary title="More info">i</summary><div class="info-body">${html}</div></details>`;

function renderXmatch(ev) {
  const xm = ev.xmatch;
  if (!xm) { $("#xmatch").innerHTML = `<div class="muted">${cur?.pending?.includes("crossmatch") ? "loading…" : "no crossmatch"}</div>`; $("#xmatch-notes").innerHTML = ""; return; }
  if (xmOpen.object !== ev.object_id) xmOpen = { object: ev.object_id, ids: new Set() };
  const ctx = xm.context || {};
  const sso = ev.sso_associations || {};
  const ssoBits = [
    ...(sso.lsst_ssObjectId || []).map((s) => `<span class="pill warn">Rubin ssObjectId ${s}</span>`),
    ...(sso.ztf_ssnamenr || []).map((s) => `<span class="pill warn">ZTF ssnamenr ${esc(s)}</span>`),
  ];
  let html = `<div style="font-size:12px">
    <span class="pill">radius ${fmt(xm.radius_arcsec, 0)}″</span><span class="pill">b =${fmt(ctx.gal_b, 1)}°</span><span class="pill ${Math.abs(ctx.ecl_lat) < 10 ? "warn" : ""}">ecl. lat = ${fmt(ctx.ecl_lat, 1)}°</span>
    ${ssoBits.join("") || `<span class="pill">no pipeline SSO association</span>`}
    ${ev.ztf_object_id ? `<span class="pill">ANTARES ZTF assoc: ${esc(ev.ztf_object_id)}</span>` : ""}
  </div>`;
  html += yseArchivesLine(ev.yse_archives);
  html += `<div id="skybot-out" style="font-size:12px">${renderSkybot(ev.skybot)}</div>`;
  html += classSummary(xm, ev);
  const clsCol = (cat) => ["class", (r) => classChip(cat === "ls" ? lsClass(r, xm) : srcClass(cat, r))];
  // A catalog with matches gets its table; the rest share two lines: those with nothing within the radius,
  // and those that failed or timed out, grouped by what went wrong.
  const none = [], failed = {}, errors = { ...(xm.errors || {}) };
  const off = new Set(xm.off || []);
  // a catalog someone else had switched off when the object was loaded, kept out since it was labeled (switches.py)
  for (const [k, v] of Object.entries(errors)) if (v === "switched off") errors[k] = "not fetched: switched off by whoever first loaded this object";
  const section = (title, name, errKey, rows, cols, opts) => {
    if (off.has(errKey)) return;
    if (rows?.length) { html += `<h3>${title}</h3>` + table(rows, cols, opts); return; }
    if (errors[errKey]) (failed[errors[errKey]] ||= []).push(name);
    else none.push(name);
    delete errors[errKey];
  };
  section(`Host candidates (Legacy Survey DR10) ${info("Legacy Survey DR10 galaxies, ranked by d<sub>DLR</sub>: separation over the galaxy's light radius in that direction." + typeLegend(LS_TYPES))}`, "LS host", "legacy_survey", xm.host_candidates, [
    clsCol("ls"), ["ls_id", (r) => String(r.ls_id).slice(-7)], ["type", (r) => `<span title="${esc(typeTitle(LS_TYPES, r.type))}">${esc(r.type ?? "")}</span>`], ["sep″", "sep", 1], ["dDLR", "d_dlr", 2],
    ["r", "mag_r", 2], ["z_phot", (r) => `${fmt(r.z_phot_median)} <span class="muted">[${fmt(r.z_phot_l68)}–${fmt(r.z_phot_u68)}]</span>`],
    ["z_spec", "z_spec", 4],
    ["host", (r) => hostCell("ls_dr10", String(r.ls_id))],
  ], { id: "hosts", rowClass: (r) => "clickable" + (hostIs("ls_dr10", r.ls_id) ? " chosen" : hostRowClass("ls_dr10", (x) => String(x.ls_id))(r)) });
  section("Gaia DR3", "Gaia", "gaia", xm.gaia, [
    clsCol("gaia"), ["sep″", "sep", 1], ["G", "Gmag", 2], ["BP-RP", "BP-RP", 2], ["plx S/N", "plx_snr", 1], ["pm S/N", "pm_snr", 1], ["RUWE", "RUWE", 2],
    ["host", (r) => hostCell("gaia_dr3", String(r.Source))],
  ], { id: "gaia", rowClass: hostRowClass("gaia_dr3", (r) => String(r.Source)) });
  const antZ = ev.ztf_object_id;
  if (xm.ztf !== undefined && !off.has("ztf")) {
    const near = (xm.ztf || []).filter((o) => o.sep <= 2);
    if (near.length && !near.some((o) => o.oid === antZ)) html += `<span class="pill warn">ZTF object within 2″ that ANTARES did not associate</span>`;
    if (antZ && xm.ztf && !xm.ztf.some((o) => o.oid === antZ)) html += `<span class="pill warn">ANTARES's ZTF assoc ${esc(antZ)} not found within radius</span>`;
    section(`ZTF objects ${info("ALeRCE position search, up to 30″ whatever the crossmatch radius.")}`, "ZTF", "ztf", xm.ztf, [
      ["sep″", "sep", 1], ["oid", (r) => `<a target="_blank" href="https://alerce.online/object/${esc(r.oid)}">${esc(r.oid)}</a>`],
      ["ndet", "ndet", 0], ["ndethist", "ndethist", 0], ["first", "firstmjd", 1], ["last", "lastmjd", 1],
      ["", (r) => (r.oid === antZ ? `<span class="pill">ANTARES assoc</span>` : "")],
    ], { id: "ztf" });
  }
  section("Milliquas", "Milliquas", "milliquas", xm.milliquas, [clsCol("milliquas"), ["sep″", "sep", 1], ["name", "Name"], ["type", "Type"], ["z", "z", 3], ["Qpct", "Qpct", 0],
    ["host", (r) => hostCell("milliquas", String(r.Name))]], { id: "milliquas", rowClass: hostRowClass("milliquas", (r) => String(r.Name)) });
  section("SIMBAD", "SIMBAD", "simbad", xm.simbad, [clsCol("simbad"), ["sep″", "sep", 1], ["id", "main_id"], ["otype", "otype"], ["z", "rvz_redshift", 4],
    ["host", (r) => hostCell("simbad", String(r.main_id), litHostable("simbad", r))]], { id: "simbad", rowClass: hostRowClass("simbad", (r) => String(r.main_id)) });
  // NED's redshift flag (entryOf says how it's read), on hover
  const nedZ = (r) => r.z == null ? "—" : `<span title="${r.z_flag === undefined ? "kind not recorded (cached before NED's flag was fetched)" : r.z_flag ? `NED flag ${esc(r.z_flag)}: ${/^PHOT/i.test(r.z_flag) ? "photometric" : /^EST/i.test(r.z_flag) ? "estimated" : "not defined in NED's help, so unconfirmed"}` : "no NED flag: spectroscopic"}">${fmt(r.z, 4)}${r.z_flag ? ` <span class="muted">${esc(String(r.z_flag).toLowerCase())}</span>` : ""}</span>`;
  section("NED", "NED", "ned", xm.ned, [clsCol("ned"), ["sep″", "sep", 1], ["name", "name"], ["type", "type"], ["z", nedZ],
    ["host", (r) => hostCell("ned", String(r.name), litHostable("ned", r))]], { id: "ned", rowClass: hostRowClass("ned", (r) => String(r.name)) });
  section("PS1", "PS1", "ps1", xm.ps1, [["sep″", "sep", 1], ["g", "gmag"], ["r", "rmag"], ["i", "imag"], ["z", "zmag"],
    ["host", (r) => hostCell("ps1", String(r.objID))]], { id: "ps1", rowClass: hostRowClass("ps1", (r) => String(r.objID)) });
  for (const [k, v] of Object.entries(errors)) (failed[v] ||= []).push(k);  // any other catalog's error
  // what had nothing, was switched off or failed goes at the bottom of the card, below Euclid (#xmatch-notes)
  let notes = "";
  if (none.length) notes += `<div class="xm-empty"><b>None within ${fmt(xm.radius_arcsec, 0)}″:</b> ${none.join(" · ")}</div>`;
  if (xm.ztf === undefined && !off.has("ztf")) notes += `<div class="xm-empty"><b>ZTF objects:</b> not searched yet; click Search above</div>`;
  const offNames = CFG.data_sources.filter((s) => off.has(s.key)).map((s) => esc(s.label));
  if (offNames.length) notes += `<div class="xm-empty muted"><b>Switched off</b> (Sources): ${offNames.join(" · ")}</div>`;
  for (const [why, names] of Object.entries(failed)) notes += `<div class="xm-empty err"><b>${names.join(" · ")}:</b> ${esc(why)}</div>`;
  $("#xmatch").innerHTML = html;
  $("#xmatch-notes").innerHTML = notes;
  $("#xmatch").querySelectorAll('table[data-t="hosts"] tr[data-i]').forEach((tr) => (tr.onclick = (e) => {
    if (e.target.closest("button, a, details")) return;
    setHost(hostFrom(xm.host_candidates[+tr.dataset.i]));
    renderXmatch(ev);
  }));
  $("#xmatch").querySelectorAll("button.xm-more").forEach((b) => (b.onclick = () => {
    xmOpen.ids[xmOpen.ids.has(b.dataset.t) ? "delete" : "add"](b.dataset.t);
    renderXmatch(ev);
  }));
}

// Euclid DR1 at the position (euclid.py): whether DR1 imaged it, its sources with photo-z and NISP redshifts,
// and Euclid DR1 strong lenses; a source's spectrum and the VIS image are fetched only on a click.
const EUCLID_LINES = { "Hα": 6564.6, "[N II]": 6585.3, "[S II]": 6725, "Hβ": 4862.7, "[O III]": 5008.2, "He I": 10833, "Paβ": 12821.6, "Paγ": 10941.1 };
let euclidSpec = { object: null, source: null, image: false, spectra: {}, picked: null };

// mark a Euclid source (clicked on the field or in its table): its row is highlighted like a chosen host's, and its
// triangle on the field drawn bold in white (yellow is the host's); clicking it again unmarks it. From the field, the row is scrolled into view.
function pickEuclid(ev, objectId, scroll) {
  euclidSpec.picked = euclidSpec.picked === objectId ? null : objectId;
  renderEuclid(ev);
  renderField(ev);
  refreshAbsMag();
  const row = euclidSpec.picked && $("#euclid table[data-t=\"euclid\"] tr.chosen");
  if (row && scroll) row.scrollIntoView({ block: "nearest", behavior: "smooth" });
}
const EUCLID_INFO = `Euclid sends no alerts: its data come in releases. This is ESA's DR1 (deep visible and near-infrared stacks, mostly one visit per field) at the position: a quick check for whether DR1 imaged it, then, if it did, the sources within the radius with their photo-z, star/galaxy/QSO class and NISP spectroscopic redshift. Spectra and the VIS image are fetched only when you click.<br><br> NISP's red grism (1.2–1.9 µm) measures redshifts mostly from Hα at 0.9 &lt; z &lt; 1.8, so a nearby galaxy's z<sub>spec</sub> is often a wrong line identification: compare it with z<sub>phot</sub>.<br><br> Strong lenses: the Euclid DR1 lens catalog (ECLIPSE, about 15,000 systems) as Lasair's public watchlist publishes it, each with its own match radius. Lasair matches the same list against every LSST alert.<br><br>A <b>+</b> after the type means the source is also in another DR1 catalog (shown on hover); the row shows the deepest.${typeLegend(EUCLID_TYPES)}`;

// a NISP redshift far outside the photo-z's 70% interval: probably a wrong line, or a different object
function euclidZClash(s) {
  if (s.z_spec == null || !s.z_phot_70) return false;
  const [lo, hi] = s.z_phot_70;
  return s.z_spec < lo - 0.15 * (1 + lo) || s.z_spec > hi + 0.15 * (1 + hi);
}

function renderEuclid(ev) {
  // a section of the Independent crossmatch card, after the catalogs: a heading and table when DR1 has sources
  // here, otherwise one line like the crossmatch's "None within" lines
  const el = $("#euclid"), eu = ev.euclid;
  if (euclidSpec.object !== ev.object_id) euclidSpec = { object: ev.object_id, source: null, image: false, spectra: {}, picked: null };
  const line = (html, cls = "") => `<div class="xm-empty ${cls}">${html}</div>`;
  if (eu?.off) { el.innerHTML = line(`<b>Switched off</b> (Sources): Euclid DR1`, "muted"); return; }
  if (!eu) { el.innerHTML = line(`<b>Euclid DR1:</b> ${cur?.pending?.includes("Euclid") ? "loading…" : "not looked up"}`); return; }
  const heading = (extra = "") => `<h3>Euclid ${esc(eu.release)} ${info(EUCLID_INFO)}${extra}</h3>`;
  let html = "", lensHtml = "";
  for (const l of eu.lenses || []) {
    lensHtml += `<div><span class="pill warn" title="${esc(l.catalog)}; match radius ${fmt(l.radius_arcsec, 1)}″">Strong lens ${esc(l.name)} at ${fmt(l.sep, 1)}″</span>`
      + ` <a target="_blank" href="${esc(l.url)}" style="font-size:12px">Lasair watchlist</a></div>`;
  }
  if (eu.lenses_error) html += line(`<b>Euclid strong-lens list:</b> ${esc(eu.lenses_error)}`, "err");
  if (eu.error) {
    html += line(`<b>Euclid ${esc(eu.release)}:</b> ${esc(eu.error)}`, "err") + lensHtml;
  } else if (!eu.covered) {
    html += line(`<b>Euclid ${esc(eu.release)}:</b> not imaged here${(eu.lenses || []).length ? "" : "; no known Euclid strong lens"} ${info(EUCLID_INFO)}`) + lensHtml;
  } else {
    const tiles = eu.tiles.map((t) => t.tile).join(", ");
    const imgBtn = ` <button id="euclid-image" class="small" style="text-transform:none;letter-spacing:0" title="Euclid VIS cutout of the position from DR1 tile ${esc(tiles)}">${euclidSpec.image ? "hide VIS image" : "VIS image"}</button>`;
    if (!eu.sources.length) html += line(`<b>Euclid ${esc(eu.release)}:</b> imaged (tile ${esc(tiles)}), no source within ${fmt(eu.radius_arcsec, 0)}″ ${info(EUCLID_INFO)}${imgBtn}`) + lensHtml;
    else {
      html += heading(imgBtn) + lensHtml;
      const zs = (r) => r.z_spec == null ? "—"
        : r.phz_class === "star" ? `<span class="muted" title="NISP galaxy-template redshift of a source Euclid classes as a star: not meaningful">(${fmt(r.z_spec, 4)})</span>`
        : `<span class="${euclidZClash(r) ? "pill warn" : ""}" title="NISP best solution, probability ${fmt(r.z_spec_prob, 2)}${euclidZClash(r) ? "; far from the photo-z: likely a wrong line identification" : ""}">${fmt(r.z_spec, 4)}</span>`;
      // the Host candidates table's order: class, id, type (here the DR1 catalog), sep, magnitudes, z_phot, z_spec
      html += table(eu.sources, [
        ["class", (r) => classChip(srcClass("euclid", r))],
        ["object_id", (r) => `<span title="${esc(r.object_id)}">${esc(String(r.object_id).slice(-7))}</span>`],
        ["type", (r) => `<span title="${esc([`${r.survey}: ${typeTitle(EUCLID_TYPES, r.survey)}`, ...(r.also_in || []).map((c) => `+ also in ${c}: ${typeTitle(EUCLID_TYPES, c)}`)].join("\n"))}">${esc(r.survey)}${r.also_in ? "+" : ""}</span>`],
        ["sep″", "sep", 1], ["VIS", "mag_vis", 2], ["H", "mag_h", 2],
        ["z_phot", (r) => `${fmt(r.z_phot)} <span class="muted">[${fmt(r.z_phot_70?.[0])}–${fmt(r.z_phot_70?.[1])}]</span>`],
        ["z_spec", zs],
        ["spec", (r) => r.spectrum_id ? `<button class="small eu-spec" data-src="${esc(r.spectrum_id)}">${euclidSpec.source === r.spectrum_id ? "hide" : "plot"}</button>` : `<span class="muted">—</span>`],
        ["host", (r) => hostCell("euclid_dr1", String(r.object_id), r.phz_class !== "star")],
      ], { id: "euclid", rowClass: (r) => "clickable" + (r.object_id === euclidSpec.picked ? " chosen" : "") + hostRowClass("euclid_dr1", (x) => String(x.object_id))(r) });
    }
  }
  html += `<div id="euclid-spec"></div><div id="euclid-img"></div>`;
  el.innerHTML = html;
  el.querySelectorAll("button.xm-more").forEach((b) => (b.onclick = () => {
    xmOpen.ids[xmOpen.ids.has(b.dataset.t) ? "delete" : "add"](b.dataset.t);
    renderEuclid(ev);
  }));
  el.querySelectorAll('table[data-t="euclid"] tr[data-i]').forEach((tr) => (tr.onclick = (e) => {
    if (e.target.closest("button, a, details")) return;  // the spectrum button and links do their own thing
    pickEuclid(ev, eu.sources[+tr.dataset.i].object_id, false);
  }));
  el.querySelectorAll("button.eu-spec").forEach((b) => (b.onclick = () => {
    euclidSpec.source = euclidSpec.source === b.dataset.src ? null : b.dataset.src;
    renderEuclid(ev);
  }));
  const btn = $("#euclid-image");
  if (btn) btn.onclick = () => { euclidSpec.image = !euclidSpec.image; renderEuclid(ev); };
  if (euclidSpec.image && btn) showEuclidImage(ev);
  const specSrc = euclidSpec.source && (eu.sources || []).find((s) => s.spectrum_id === euclidSpec.source);
  if (specSrc) plotEuclidSpectrum(ev, specSrc);
}

function showEuclidImage(ev) {
  const box = $("#euclid-img");
  const size = 20;
  box.innerHTML = `<div class="hint">Fetching the VIS cutout from ESA…</div>`;
  const img = new Image();
  img.alt = "Euclid VIS cutout";
  img.title = `Euclid VIS, ${size}″ across, north up, east left; crosshair at the alert position`;
  img.style.cssText = "width:200px;height:200px;image-rendering:auto;border-radius:6px;display:block";
  img.onload = () => {
    if (cur?.evidence.object_id !== ev.object_id) return;
    box.innerHTML = `<div style="position:relative;width:200px;margin-top:6px"></div><div class="hint">Euclid VIS, ${size}″ across, north up, east left.</div>`;
    const wrap = box.firstChild;
    wrap.appendChild(img);
    wrap.insertAdjacentHTML("beforeend", `<svg width="200" height="200" style="position:absolute;inset:0;pointer-events:none"><g stroke="#ff5a5a" stroke-width="1.5"><line x1="100" y1="84" x2="100" y2="93"/><line x1="100" y1="107" x2="100" y2="116"/><line x1="84" y1="100" x2="93" y2="100"/><line x1="107" y1="100" x2="116" y2="100"/></g></svg>`);
  };
  img.onerror = () => { if (cur?.evidence.object_id === ev.object_id) box.innerHTML = `<div class="xm-empty err"><b>VIS image:</b> ESA's cutout service failed; try again later.</div>`; };
  img.src = `/api/object/${encodeURIComponent(ev.object_id)}/euclid/cutout.png?size=${size}`;
}

async function plotEuclidSpectrum(ev, src) {
  const box = $("#euclid-spec");
  box.innerHTML = `<div class="hint">Fetching the NISP spectrum from ESA…</div>`;
  let sp;
  try {
    sp = euclidSpec.spectra[src.spectrum_id] ||= await api(`/api/object/${encodeURIComponent(ev.object_id)}/euclid/spectrum?source=${encodeURIComponent(src.spectrum_id)}`);
  } catch (e) {
    if (euclidSpec.source === src.spectrum_id) box.innerHTML = `<div class="xm-empty err"><b>Spectrum:</b> ${esc(e.message)}</div>`;
    return;
  }
  if (euclidSpec.source !== src.spectrum_id || cur?.evidence.object_id !== ev.object_id) return;
  box.innerHTML = `<div id="euclid-spec-plot" style="height:240px"></div>`;
  const wl = sp.wavelength.map((w) => w / 1e4);
  const upper = sp.flux.map((f, i) => f + sp.err[i]), lower = sp.flux.map((f, i) => f - sp.err[i]);
  const css = getComputedStyle(document.body);
  const ink = css.getPropertyValue("--ink").trim() || "#222", muted = css.getPropertyValue("--muted").trim() || "#888";
  const traces = [
    { x: wl.concat([...wl].reverse()), y: upper.concat([...lower].reverse()), fill: "toself", mode: "lines", line: { width: 0 },
      fillcolor: "rgba(127,127,127,0.25)", hoverinfo: "skip", showlegend: false },
    { x: wl, y: sp.flux, mode: "lines", line: { width: 1.2, color: ink }, name: "flux", showlegend: false,
      hovertemplate: "%{x:.4f} µm<br>%{y:.3f}<extra></extra>" },
  ];
  const shapes = [], annotations = [];
  const markLines = src.z_spec != null && src.phz_class !== "star";
  if (markLines) {
    const [w0, w1] = [Math.min(...wl), Math.max(...wl)];
    for (const [name, rest] of Object.entries(EUCLID_LINES)) {
      const x = rest * (1 + src.z_spec) / 1e4;
      if (x < w0 || x > w1) continue;
      shapes.push({ type: "line", x0: x, x1: x, yref: "paper", y0: 0, y1: 1, line: { color: "#d9822b", width: 1, dash: "dot" } });
      annotations.push({ x, yref: "paper", y: 1, text: name, showarrow: false, font: { size: 10, color: "#d9822b" }, yanchor: "bottom" });
    }
  }
  Plotly.newPlot("euclid-spec-plot", traces, {
    margin: { l: 48, r: 10, t: 22, b: 36 }, paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)",
    font: { size: 11, color: muted },
    xaxis: { title: { text: "observed wavelength (µm)" }, gridcolor: "rgba(127,127,127,0.2)", zeroline: false },
    yaxis: { title: { text: "10⁻¹⁶ erg/s/cm²/Å" }, gridcolor: "rgba(127,127,127,0.2)", zerolinecolor: "rgba(127,127,127,0.4)" }, shapes, annotations,
  }, { displaylogo: false, responsive: true });
  box.insertAdjacentHTML("beforeend", `<div class="hint">NISP red grism, source at ${fmt(src.sep, 1)}″${markLines ? `; lines marked at z<sub>spec</sub> = ${fmt(src.z_spec, 3)}` : ""}.</div>`);
}

function renderSkybot(sb) {
  if (!sb) return "";
  const parts = [];
  for (const k of ["first", "last"]) {
    if (sb[k] === undefined) continue;
    const rows = sb[k];
    parts.push(rows === null ? `SkyBoT ${k}: <span class="err">${esc(sb.errors?.[k] || "failed")}</span>`
      : rows.length ? `SkyBoT ${k} epoch: ` + rows.slice(0, 3).map((r) => `<span class="pill warn">${esc(r.Name)} V=${fmt(r.V, 1)} @ ${fmt(r.sep, 1)}″</span>`).join("")
      : `SkyBoT ${k} epoch: no known SSO within 60″`);
  }
  return parts.join("<br>");
}

async function searchXmatch() {
  if (!cur) return;
  const radius = +$("#xm-radius").value;
  if (!(radius > 0)) return;
  $("#xm-search").disabled = true;
  $("#xmatch").innerHTML = `<div class="muted">searching ${radius}″…</div>`;
  $("#xmatch-notes").innerHTML = "";
  try {
    cur.evidence.xmatch = await api(`/api/xmatch/${cur.evidence.object_id}?radius=${radius}`, { method: "POST" });
    // zoom out far enough to show the whole search area
    if (2 * radius > fieldFov) fieldFov = FOV_LEVELS.find((f) => f >= 2 * radius) || FOV_LEVELS[FOV_LEVELS.length - 1];
    renderXmatch(cur.evidence);
    renderField(cur.evidence);
  } catch (e) {
    $("#xmatch").innerHTML = `<div class="err">${esc(e.message)}</div>`;
  } finally {
    $("#xm-search").disabled = false;
  }
}

async function runSkybot() {
  if (!cur) return;
  $("#skybot").disabled = true;
  $("#skybot-out").innerHTML = `<span class="muted">querying SkyBoT (can be slow)…</span>`;
  try {
    cur.evidence.skybot = await api(`/api/skybot/${cur.evidence.object_id}`, { method: "POST" });
    $("#skybot-out").innerHTML = renderSkybot(cur.evidence.skybot);
  } catch (e) {
    $("#skybot-out").innerHTML = `<span class="err">${esc(e.message)}</span>`;
  } finally {
    $("#skybot").disabled = false;
  }
}

// ---------- classifiers & context (brokers, our kNN neighborhood, YSE PZ) ----------

function probBars(probs) {
  return Object.entries(probs).sort((a, b) => b[1] - a[1])
    .map(([k, p]) => `<div style="font-size:12px"><span style="display:inline-block;width:70px">${esc(k)}</span><span class="bar" style="width:${Math.round(p * 140)}px"></span> ${fmt(p, 3)}</div>`)
    .join("");
}

// Under the object's title once opinions are revealed: its TNS matches (a known object), or that ANTARES lists
// one it couldn't read. Hidden in the blind pass, like the rest of the opinions (a TNS type is a classification).
function renderTnsBanner() {
  const el = $("#obj-tns");
  const op = cur.revealed && cur.opinions;
  const listed = op && (op.antares?.catalogs || []).includes("tns_public_objects");
  el.hidden = !(op?.tns?.length || listed);
  if (el.hidden) return;
  if (!op.tns?.length) {
    el.innerHTML = `<b>Known TNS object</b> <span class="muted">(ANTARES lists a match, but `
      + (op.tns == null ? `didn't answer when asked for it; reopen the object to try again)` : `returned none when asked for it)`) + `</span>`;
    return;
  }
  el.innerHTML = `<b>Known TNS object</b> ` + op.tns.map((m) => {
    const url = `https://www.wis-tns.org/object/${encodeURIComponent(m.name.split(" ").pop())}`;
    return `<a target="_blank" href="${url}">${esc(m.name)}</a> ${m.type ? `<span class="pill">${esc(m.type)}</span>` : `<span class="muted">unclassified</span>`}`
      + `<span class="muted">${m.sep != null ? ` ${fmt(m.sep, 1)}″` : ""}${m.discovered ? ` · discovered ${esc(String(m.discovered).slice(0, 10))}` : ""}${m.reporting_group ? ` · ${esc(m.reporting_group)}` : ""}${m.source === "alerce" ? ` · found by ALeRCE (ANTARES has no match)` : ""}</span>`;
  }).join(" · ");
}

// The per-alert values behind a mean, folded away behind a small button.
function perAlert(values) {
  if (!values?.length) return "";
  return ` <details class="per-alert"><summary>all ${values.length}</summary><span class="muted">${values.map((r) => fmt(r, 2)).join(", ")}</span></details>`;
}

function renderOpinions() {
  const el = $("#opinions");
  renderTnsBanner();
  refreshAbsMag();
  if (!cur.revealed || !cur.opinions) {
    $("#op-state").textContent = "hidden";
    el.innerHTML = `<div class="hidden-note">Hidden until you commit a blind label. <details class="info"><summary title="More info">i</summary><div class="info-body">How its nearest labeled objects were labeled, ALeRCE probabilities, Fink classifier scores, Lasair's Sherlock context, LSST reliability / ZTF drb, ANTARES tags and catalog matches, Babamul flags and associations, YSE PZ status and classification, SELDON's classes and fitted light curve (on request).</div></details></div>`;
    return;
  }
  $("#op-state").textContent = "";
  const op = cur.opinions;
  let html = renderNeighborhood(op.neighborhood) + `<h3>Real/bogus scores</h3><div style="font-size:12px">
    LSST reliability mean <b>${fmt(op.reliability.lsst_mean, 3)}</b>${perAlert(op.reliability.lsst_per_alert)}<br>
    ZTF drb mean <b>${fmt(op.reliability.ztf_drb_mean, 3)}</b></div>`;
  const al = op.alerce || {};
  for (const survey of al.off ? [] : ["lsst", "ztf"]) {
    const clfs = al[survey];
    if (!clfs) { if (al.errors?.[survey]) html += `<h3>ALeRCE ${survey}</h3><div class="err">${esc(al.errors[survey]).slice(0, 200)}</div>`; continue; }
    for (const [name, e] of Object.entries(clfs)) {
      html += `<h3>ALeRCE ${survey}: ${esc(name)} <span class="muted">v${esc(e.version)}</span></h3>${probBars(e.probs)}`;
    }
  }
  if (!op.fink?.off) html += renderFink(op.fink || {});
  if (!op.lasair?.off) html += renderLasair(op.lasair);
  const an = op.antares || {};
  html += `<h3>ANTARES</h3><div>${(an.tags || []).map((t) => `<span class="pill">${esc(t)}</span>`).join("") || `<span class="muted">no tags</span>`}</div>
    <div style="font-size:12px">catalogs: ${(an.catalogs || []).map(esc).join(", ") || "none"}</div>`;
  html += renderBabamul(op.babamul || {});
  html += renderSeldon(op.seldon);
  html += renderSalt(op.salt);
  html += renderYse(op.yse || {});
  el.innerHTML = html;
}

// Its K nearest labeled objects in the similar page's feature space (neighborhood.py): what they were labeled,
// how unlike labeled objects it is, and how much its neighbors disagree.
function renderNeighborhood(nb) {
  const oid = cur.evidence.object_id;
  let html = `<h3>Neighborhood</h3><div class="neighborhood">`;
  if (!nb) return html + `<div class="muted" style="font-size:12px">no features cached yet, or no labeled object shares enough of them</div></div>`;
  if (nb.building) return html + `<div class="muted" style="font-size:12px">still being worked out: the server was just restarted, which takes up to a minute. It shows on the next object.</div></div>`;
  const pct = (x) => `${Math.round(x * 100)}%`;
  html += `<div style="font-size:12px"><b>${nb.n_transient} of ${nb.k}</b> nearest labeled are transients
    <span class="muted">(${nb.lift == null ? "—" : fmt(nb.lift, 1) + "×"} the ${pct(nb.base)} of all ${nb.pool} labeled)</span><br>
    less like its neighbors than <b>${pct(nb.far)}</b> of labeled objects are like theirs · neighbors mixed <b>${fmt(nb.mixed, 2)}</b> <span class="muted">(0 all one class, 1 evenly split)</span></div>
    <div>${Object.entries(nb.classes).map(([k, n]) => `<span class="pill">${esc(k)} ${n}</span>`).join("")}</div>
    <div style="font-size:12px">${nb.neighbors.map((n) => `<a href="/similar?object=${encodeURIComponent(n.object_id)}" title="distance ${n.distance}">${esc(n.klass)}${n.transient && n.klass !== "transient" ? "/transient" : ""}${n.tns ? ` (${esc(n.tns.name)}${n.tns.type ? " " + esc(n.tns.type) : ""})` : ""}</a>`).join(" · ")}
      · <a href="/similar?object=${encodeURIComponent(oid)}">on the similar page</a></div></div>`;
  return html;
}

// Fink's per-alert scores, newest first: CATS broad class, SuperNNova SN vs others, early SN Ia
function renderFink(f) {
  let html = `<h3>Fink</h3>`;
  if (!f.lsst) return html + (f.errors?.lsst ? `<div class="muted" style="font-size:12px">${esc(f.errors.lsst).slice(0, 200)}</div>`
    : `<div class="muted" style="font-size:12px">LSST objects only</div>`);
  const a = f.lsst.latest;
  html += `<div><span class="pill">CATS: ${esc(a.cats_class ?? "—")}${a.cats_class ? ` ${fmt(a.cats_score)}` : ""}</span>`
    + `<span class="pill">SNN SN vs others: ${fmt(a.snn_sn_vs_others)}</span><span class="pill">early SN Ia: ${fmt(a.early_snia)}</span></div>`;
  const rows = [...f.lsst.alerts].reverse().map((r) => `<tr><td>${fmt(r.mjd, 2)}</td><td>${esc(r.cats_class ?? "—")}</td>`
    + `<td>${fmt(r.cats_score)}</td><td>${fmt(r.snn_sn_vs_others)}</td><td>${fmt(r.early_snia)}</td></tr>`).join("");
  return html + `<details style="font-size:12px"><summary>${f.lsst.alerts.length} alerts</summary><table>`
    + `<tr><th>MJD</th><th>CATS</th><th>p</th><th>SNN</th><th>early Ia</th></tr>${rows}</table></details>`;
}

// SELDON (brokers/seldon.py), run locally when asked: one fit per source (LSST, ZTF, YSE PZ) and one of all
// together, to compare. Each has class probabilities, a peak per band, and how well its curve goes through its
// points. SELDON fits difference flux, so its curves are drawn in the Diff mag and Diff flux views only.
const SELDON_SOURCES = ["lsst", "ztf", "yse", "all"];
const SELDON_FIT_BUTTON = (label) => `<button class="small" data-seldon-fit title="Run SELDON on this object's LSST, ZTF and YSE PZ light curves, each alone and all together (a few seconds the first time, then about a second each)">${label}</button>`;
let seldonFitting = false;
let seldonShown = "all";  // whose fit is drawn on the light curve

// Which fits the light curve draws (Sources & fits, and the SELDON / SALT buttons above the light curve); this
// browser's choice. Fits are always listed in the Classifiers panel.
const FITS_KEY = "dozynki.fitsDrawn";
let fitsDrawn = { seldon: true, seldonBand: true, salt: true };
try { fitsDrawn = { ...fitsDrawn, ...JSON.parse(localStorage.getItem(FITS_KEY) || "{}") }; } catch {}
function setFitsDrawn(change) {
  fitsDrawn = { ...fitsDrawn, ...change };
  try { localStorage.setItem(FITS_KEY, JSON.stringify(fitsDrawn)); } catch {}
  if (cur) renderLightcurve(cur.evidence);
}
const isFitTrace = (t) => t.meta === "fit" || t.meta === "seldon-band";

// the SELDON / SALT buttons above the light curve: shown once a fit is there to draw, lit while it is drawn
function renderLcFits() {
  const el = $("#lc-fits");
  if (!el) return;
  const s = seldonFits(), salt = saltFit();
  const has = { seldon: !!(s && seldonShownFit(s)[1]?.result), salt: !!salt?.fit?.result?.curves };
  el.hidden = !has.seldon && !has.salt;
  el.querySelectorAll("button[data-draw]").forEach((b) => {
    const k = b.dataset.draw;
    b.hidden = !has[k];
    b.classList.toggle("on", !!fitsDrawn[k]);
    b.title = `${fitsDrawn[k] ? "Hide" : "Draw"} the ${k === "salt" ? "SALT3" : "SELDON"} fit on the light curve`;
  });
}

document.addEventListener("click", (e) => {
  const b = e.target.closest("#lc-fits button[data-draw]");
  if (b) setFitsDrawn({ [b.dataset.draw]: !fitsDrawn[b.dataset.draw] });
});

function seldonFits() {
  const s = cur?.revealed && cur.opinions ? cur.opinions.seldon : undefined;
  return s?.enabled && s.fits ? s : null;
}

// the fit drawn: the one picked, else the first source with a curve
function seldonShownFit(s) {
  const usable = (k) => s.fits[k]?.result?.curves;
  const key = usable(seldonShown) ? seldonShown : SELDON_SOURCES.find(usable);
  return key ? [key, s.fits[key]] : [null, null];
}

function hexAlpha(hex, a) {
  const n = parseInt(hex.replace("#", ""), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

// The y range of the light curve's points, leaving out model fits (SELDON, SALT: they are drawn over the points
// but never set the zoom, so a fit running off to faint magnitudes or a long forecast doesn't squash the data)
// and, in Diff flux, upper limits (a shallow non-detection's limit can be a million
// nJy, squashing every real point against zero; it stays drawn, above the plot).
function yRangeOf(traces) {
  let lo = Infinity, hi = -Infinity;
  for (const t of traces) {
    if (isFitTrace(t) || (lcMode === "flux" && t.meta === "limit")) continue;
    t.y.forEach((y, i) => {
      if (y === null || y === undefined || !Number.isFinite(y)) return;
      const e = t.error_y?.array?.[i] || 0;
      lo = Math.min(lo, y - e); hi = Math.max(hi, y + e);
    });
  }
  if (!Number.isFinite(lo)) return null;
  const pad = (hi - lo) * 0.06 || 0.5;
  return lcMode === "flux" ? [lo - pad, hi + pad] : [hi + pad, lo - pad];
}

function seldonBandColor(band) {
  const f = band.includes("_") ? band.split("_")[1] : band;
  return BAND_COLORS[f] || { o: YSE_BAND_COLORS.orange, c: YSE_BAND_COLORS.cyan, w: YSE_BAND_COLORS.w }[f] || "#888";
}

const seldonLabel = (s, k) => esc(s.sources?.[k] || k);

function seldonRow(s, key) {
  const f = s.fits[key], r = f?.result, label = seldonLabel(s, key);
  const shown = seldonShownFit(s)[0] === key;
  const cell = (t) => `<tr${shown ? ' class="on"' : ""}><th>${label}</th>${t}</tr>`;
  if (!f) return cell(`<td colspan="7" class="muted">not fitted</td>`);
  if (f.errors?.model) return cell(`<td colspan="7" class="muted">${esc(f.errors.model).slice(0, 160)}</td>`);
  if (!r) return cell(`<td colspan="7" class="muted">${esc(f.errors?.points || "no photometry")}</td>`);
  if (r.no_points) return cell(`<td colspan="7" class="muted">no points in a band it has a filter for</td>`);
  const [[c1, p1], [c2, p2] = ["", 0]] = Object.entries(r.classes).sort((a, b) => b[1] - a[1]);
  const given = r.n_given ?? r.n_points, nd = r.n_nondetections ?? 0;
  const pts = `${given}${nd ? ` <span class="muted" title="of them non-detections (forced photometry), which SELDON is given as measured fluxes">(${nd} non-det)</span>` : ""}`;
  const z = r.redshift ? `${fmt(r.redshift.z, 2)}` : "—";
  return cell(`<td>${pts}</td><td><b>${esc(c1)}</b> ${fmt(p1, 2)}</td><td>${esc(c2)} ${fmt(p2, 2)}</td>`
    + `<td>${z}</td><td>${fmt(r.chi2_per_point, 1)}</td><td>${seldonGrade(f)}</td><td><button class="small" data-seldon-show="${key}"${shown ? " disabled" : ""}>${shown ? "drawn" : "draw"}</button>${f.stale ? ' <span class="pill warn" title="its light curve has new points since this fit, or it was made by an older version (no uncertainty band or redshift, or not every point)">stale</span>' : ""}</td>`);
}

// a fit's grade (assemble._seldon_opinion, seldon.fit_grade), with the numbers behind it on hover
function seldonGrade(f) {
  const q = f?.quality, g = f?.grade;
  if (!g) return `<span class="muted" title="not graded: no detections in bands it fits, or its light curve has grown since">—</span>`;
  const pct = (v) => (v == null ? "—" : `${Math.round(100 * v)}%`);
  const tip = `detections: median |residual| ${fmt(q.med_abs_r_det, 1)}σ, ${pct(q.within3_det)} within 3σ, ${pct(q.in_band_det)} inside its 68% band (${q.n_det} detections)`;
  const style = g === "poor" ? ' style="background:color-mix(in srgb, #c0392b 30%, transparent)"' : "";
  return `<span class="pill${g === "fair" ? " warn" : ""}"${style} title="${esc(tip)}">${g}</span>`;
}

function renderSeldon(s) {
  if (s?.off) return "";
  let html = `<h3>SELDON <span class="muted">local model${s?.version ? ` · <span title="the model version these fits were made with (SELDON_VERSION)${s.weights ? `: ${esc(s.weights)}` : ""}">${esc(s.version)}</span>` : ""}</span></h3>`;
  const note = (t) => html + `<div class="muted" style="font-size:12px">${t}</div>`;
  if (!CFG.seldon_enabled || s?.enabled === false) return note("not configured (set SELDON_PYTHON and SELDON_WEIGHTS in .env)");
  if (!s?.fits) return note(`not fitted yet ${SELDON_FIT_BUTTON("Fit SELDON")}`);
  const stale = Object.values(s.fits).some((f) => f.stale || f.errors?.model);
  html += `<table class="seldon-fits" style="font-size:12px"><tr><th></th><th>points</th><th>best</th><th>next</th><th title="the redshift SELDON infers (trained on simulated redshifts; photometric, so rough)">z</th><th title="fit chi-squared per point, in the points' own errors, over all the points given">χ²/pt</th><th title="how well the curve goes through the detections: good if their median |residual| is within 2σ, fair within 5σ, else poor (hover for the numbers). A poor fit's classes and redshift say little.">fit</th><th></th></tr>`
    + SELDON_SOURCES.map((k) => seldonRow(s, k)).join("") + `</table>`;
  if (stale) html += `<div style="font-size:12px">${SELDON_FIT_BUTTON("Fit again")} <span class="muted">(only the stale or failed ones)</span></div>`;
  const [key, f] = seldonShownFit(s);
  if (f) {
    const r = f.result;
    html += `<div style="font-size:12px;margin-top:6px"><b>${seldonLabel(s, key)}</b>:</div>` + probBars(r.classes);
    if (r.redshift) html += `<div style="font-size:12px">redshift <b>${fmt(r.redshift.z, 3)}</b> <span class="muted">(68%: ${fmt(r.redshift.lo, 3)}–${fmt(r.redshift.hi, 3)}; inferred from the light curve, trained on simulated redshifts)</span></div>`;
    if (r.other > 0.01) html += `<div class="muted" style="font-size:12px">outside its class list: ${fmt(r.other, 2)}</div>`;
    const peaks = Object.entries(r.peaks).map(([b, p]) => `${esc(b)} ${p.mag == null ? "—" : fmt(p.mag, 2)} @ ${fmt(p.mjd, 1)}`
      + (p.mjd > r.last_mjd ? ' <span class="pill warn">forecast</span>' : ""));
    html += `<div style="font-size:12px">peak (fitted, diff mag @ MJD): ${peaks.join(" · ")}</div>`;
    const skipped = Object.entries(r.skipped_bands || {});
    if (skipped.length) html += `<div class="muted" style="font-size:12px">left out, no filter curve: ${skipped.map(([b, n]) => `${esc(b)} (${n})`).join(", ")}</div>`;
  }
  return html + `<div class="muted" style="font-size:12px">Difference flux only. Trained on simulated SNe in LSST bands: no AGN, stars or bogus class; other filters added from their transmission curves.</div>`;
}

function renderSeldonNote() {
  const el = $("#lc-seldon");
  if (!el) return;
  const s = cur?.revealed && cur.opinions ? cur.opinions.seldon : undefined;
  if (s === undefined || s?.off || !CFG.seldon_enabled || s?.enabled === false) { el.innerHTML = ""; return; }
  if (seldonFitting) { el.textContent = "Fitting SELDON…"; return; }
  if (!s?.fits) { el.innerHTML = `SELDON: ${SELDON_FIT_BUTTON("Fit SELDON")}`; return; }
  const [key] = seldonShownFit(s);
  const pick = SELDON_SOURCES.filter((k) => s.fits[k]?.result?.curves)
    .map((k) => `<button data-seldon-show="${k}" class="${k === key ? "on" : ""}">${seldonLabel(s, k)}</button>`).join("");
  const hasBand = key && s.fits[key].result.curves[Object.keys(s.fits[key].result.curves)[0]]?.lo;
  if (key && !fitsDrawn.seldon) { el.innerHTML = `SELDON fit hidden <button class="small" data-draw-fit="seldon">Draw it</button>`; return; }
  el.innerHTML = key
    ? `SELDON${s.version ? ` <span class="muted">${esc(s.version)}</span>` : ""} fit ${seldonGrade(s.fits[key])}: dashed, dotted for its 30-day forecast${lcMode === "sci" ? " (in the Diff mag and Diff flux views)" : ""} `
      + `<span class="seg">${pick}</span>`
      + (hasBand ? ` <label title="SELDON's predictive 68% band: its latent drawn from the posterior, plus the error it predicts for each point (as it was trained)"><input type="checkbox" data-seldon-bands${fitsDrawn.seldonBand ? " checked" : ""}> 68% band</label>`
        : ` <span class="muted">made by an older version: no uncertainty band or redshift</span> ${SELDON_FIT_BUTTON("Fit again")}`)
    : `SELDON: no fit to draw.`;
  el.innerHTML += `<div>${seldonRangeNote(s)}</div>`;
}

// What range SELDON fitted, and buttons to fit only the range the plot shows (zoom to the main peak first, to
// leave out points before or after it) or the whole light curve again.
function seldonRangeNote(s) {
  const w = s.window;
  const range = w ? `fitted on MJD ${fmt(w[0], 1)}–${fmt(w[1], 1)} only (shaded outside)` : "fitted on the whole light curve";
  return `<span class="muted">${range}</span> `
    + `<button class="small" data-seldon-range title="Fit SELDON to only the points in the time range the plot shows now: zoom to the part you trust (say, the main peak) first">Fit shown range</button>`
    + (w ? ` <button class="small" data-seldon-range="all" title="Fit SELDON to every point again">Fit whole light curve</button>` : "");
}

// window: [mjd_min, mjd_max] to fit only that range, "all" for the whole light curve, omitted for the range
// the cached fits used
async function fitSeldon(window) {
  if (!cur || seldonFitting) return;
  const oid = cur.evidence.object_id;
  seldonFitting = true;
  renderSeldonNote();
  try {
    const q = window ? `?window=${window === "all" ? "all" : window.map((v) => v.toFixed(3)).join(",")}` : "";
    const s = await api(`/api/object/${encodeURIComponent(oid)}/seldon${q}`, { method: "POST" });
    if (cur?.evidence.object_id !== oid) return;  // moved on meanwhile
    cur.opinions.seldon = s;
    renderOpinions();
    if (lcMode === "sci" && seldonShownFit(s)[0]) setLcMode("mag");  // the fit is a difference flux
  } catch (e) {
    if (cur?.evidence.object_id === oid) toast(`SELDON failed: ${e.message}`, 5000);
  } finally {
    seldonFitting = false;
    if (cur?.evidence.object_id === oid) renderLightcurve(cur.evidence);
  }
}

document.addEventListener("change", (e) => {
  if (!e.target.matches("[data-seldon-bands]") || !cur) return;
  setFitsDrawn({ seldonBand: e.target.checked });
});

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-seldon-fit]")) return fitSeldon();
  const range = e.target.closest("[data-seldon-range]");
  if (range) {
    if (range.dataset.seldonRange === "all") return fitSeldon("all");
    const r = $("#lc")?.layout?.xaxis?.range;
    if (r) return fitSeldon([Math.min(+r[0], +r[1]), Math.max(+r[0], +r[1])]);
  }
  const show = e.target.closest("[data-seldon-show]");
  if (show && cur) {
    seldonShown = show.dataset.seldonShow;
    renderOpinions();
    renderLightcurve(cur.evidence);
  }
});

// The drawn SELDON fit, after the reveal (it is a model's opinion): dashed in each band, dotted past the last
// point (its forecast). Difference flux, so in the Diff mag and Diff flux views only.
// greys out the time outside the range SELDON was fitted on, when a fit of a range is drawn
function seldonRangeShapes() {
  const s = seldonFits(), w = s?.window;
  if (!w || !fitsDrawn.seldon || lcMode === "sci" || !seldonShownFit(s)[1]?.result) return [];
  const shade = (x0, x1) => ({ type: "rect", xref: "x", yref: "paper", x0, x1, y0: 0, y1: 1, layer: "below",
                               fillcolor: "rgba(128,128,128,0.15)", line: { width: 0 } });
  return [shade(-1e6, w[0]), shade(w[1], 1e6)];
}

function seldonTraces() {
  const s = seldonFits();
  if (!s || !fitsDrawn.seldon || lcMode === "sci") return [];
  const [key, f] = seldonShownFit(s);
  const r = f?.result;
  if (!r) return [];
  const traces = [];
  // a flux at or below zero has no magnitude: its side of the band runs off the faint edge of the plot
  const toY = (v, faint) => lcMode === "flux" ? v : v > 0 ? 31.4 - 2.5 * Math.log10(v) : faint;
  for (const [band, c] of Object.entries(r.curves)) {
    const color = seldonBandColor(band);
    if (fitsDrawn.seldonBand && c.lo && c.hi) {  // the band first, so the curve is drawn over it
      const edge = { x: c.mjd, mode: "lines", type: "scatter", hoverinfo: "skip", showlegend: false, line: { width: 0, color }, meta: "seldon-band" };
      traces.push({ ...edge, y: c.hi.map((v) => toY(v, 99)), name: `SELDON ${band} 84%` },
        { ...edge, y: c.lo.map((v) => toY(v, 99)), name: `SELDON ${band} 16%`, fill: "tonexty", fillcolor: hexAlpha(color, 0.14) });
    }
    const y = c.flux.map((v) => toY(v, null));
    const cut = c.mjd.findIndex((m) => m > r.last_mjd);
    const split = cut < 0 ? c.mjd.length : cut;
    for (const [lo, hi, dash, label] of [[0, split, "dash", "fit"], [Math.max(split - 1, 0), c.mjd.length, "dot", "forecast"]]) {
      if (hi - lo < 2) continue;
      traces.push({
        x: c.mjd.slice(lo, hi), y: y.slice(lo, hi), mode: "lines", type: "scatter", hoverinfo: "skip",
        name: `SELDON ${s.sources?.[key] || key} ${band} ${label}`, showlegend: false, line: { color, width: 1.5, dash }, opacity: 0.8, meta: "fit",
      });
    }
  }
  return traces;
}

// SALT3 (brokers/salt.py, sncosmo), run when asked and cached: the SN Ia template fitted to the points SELDON's
// "all together" fit gets, at TNS's redshift when TNS has one. Drawn dash-dot, in the Diff mag and Diff flux views.
const SALT_FIT_BUTTON = (label) => `<button class="small" data-salt-fit title="Fit the SALT3 SN Ia template to this object's light curve (LSST, ZTF and YSE PZ points; under a second)">${label}</button>`;
let saltFitting = false;

function saltFit() {
  const s = cur?.revealed && cur.opinions ? cur.opinions.salt : undefined;
  return s && !s.off && s.fit ? s : null;
}

function renderSalt(s) {
  if (s?.off) return "";
  let html = `<h3>SALT3 <span class="muted">sncosmo · SN Ia template</span></h3>`;
  const note = (t) => html + `<div class="muted" style="font-size:12px">${t}</div>`;
  if (!s?.fit) return note(`not fitted yet ${SALT_FIT_BUTTON("Fit SALT")}`);
  const f = s.fit, r = f.result;
  const took = f.seconds != null ? ` <span class="muted">(${fmt(f.seconds, 2)} s)</span>` : "";
  const again = s.stale ? ` <span class="pill warn" title="its light curve has new points, or TNS's redshift changed, since this fit">stale</span> ${SALT_FIT_BUTTON("Fit again")}` : "";
  if (!r) return note(esc(f.errors?.model || f.errors?.points || "no fit").slice(0, 200) + took + again);
  const p = r.params, e = r.errors || {};
  const pm = (k, d) => `${fmt(p[k], d)}${e[k] != null ? ` <span class="muted">± ${fmt(e[k], d)}</span>` : ""}`;
  const bound = (k) => r.at_bounds?.includes(k) ? ' <span class="pill warn" title="ended on its bound: the template doesn\'t fit well">bound</span>' : "";
  const rchi = r.ndof > 0 ? r.chi2 / r.ndof : null;
  html += `<table style="font-size:12px"><tr><th>z</th><td>${r.z_fixed ? `${fmt(p.z, 4)} <span class="muted">(TNS)</span>` : pm("z", 3)}${bound("z")}</td></tr>`
    + `<tr><th>t0</th><td>${pm("t0", 2)}${bound("t0")}</td></tr>`
    + `<tr><th>x1</th><td>${pm("x1", 2)}${bound("x1")}</td></tr>`
    + `<tr><th>c</th><td>${pm("c", 3)}${bound("c")}</td></tr>`
    + `<tr><th title="peak rest-frame Bessell B, AB">peak B</th><td>${fmt(r.peak_mag, 2)}</td></tr>`
    + `<tr><th>χ²/dof</th><td>${rchi == null ? "—" : `<b class="${rchi > 3 ? "warn" : ""}">${fmt(rchi, 2)}</b>`} <span class="muted">(${fmt(r.chi2, 1)} / ${r.ndof}; ${r.n_points} of ${r.n_given} points, within ${SALT_PHASES} rest-frame days of peak)</span></td></tr></table>`;
  const skipped = Object.entries(r.skipped_bands || {});
  if (skipped.length) html += `<div class="muted" style="font-size:12px">left out, no filter curve: ${skipped.map(([b, n]) => `${esc(b)} (${n})`).join(", ")}</div>`;
  return html + `<div class="muted" style="font-size:12px">fitted in ${fmt(f.seconds, 2)} s. A poor χ² or a parameter on its bound means it isn't a normal SN Ia.${again}</div>`;
}
const SALT_PHASES = "−20 to +50";

function renderSaltNote() {
  const el = $("#lc-salt");
  if (!el) return;
  const s = cur?.revealed && cur.opinions ? cur.opinions.salt : undefined;
  if (s === undefined || s?.off) { el.innerHTML = ""; return; }
  if (saltFitting) { el.textContent = "Fitting SALT…"; return; }
  if (!s?.fit) { el.innerHTML = `SALT3: ${SALT_FIT_BUTTON("Fit SALT")}`; return; }
  const r = s.fit.result;
  if (!r?.curves) { el.innerHTML = `SALT3: no fit <span class="muted">(${esc(s.fit.errors?.model || s.fit.errors?.points || "").slice(0, 120)})</span>`; return; }
  if (!fitsDrawn.salt) { el.innerHTML = `SALT3 fit hidden <button class="small" data-draw-fit="salt">Draw it</button>`; return; }
  const rchi = r.ndof > 0 ? r.chi2 / r.ndof : null;
  el.innerHTML = `SALT3 fit: dash-dot${lcMode === "sci" ? " (in the Diff mag and Diff flux views)" : ""} · x1 ${fmt(r.params.x1, 2)}, c ${fmt(r.params.c, 2)}, z ${fmt(r.params.z, 3)}${r.z_fixed ? " (TNS)" : ""}, χ²/dof ${fmt(rchi, 1)}`
    + (s.stale ? ` <span class="pill warn">stale</span> ${SALT_FIT_BUTTON("Fit again")}` : "");
}

async function fitSalt() {
  if (!cur || saltFitting) return;
  const oid = cur.evidence.object_id;
  saltFitting = true;
  renderSaltNote();
  try {
    const s = await api(`/api/object/${encodeURIComponent(oid)}/salt`, { method: "POST" });
    if (cur?.evidence.object_id !== oid) return;
    cur.opinions.salt = s;
    renderOpinions();
    if (lcMode === "sci" && s.fit?.result?.curves) setLcMode("mag");  // the fit is a difference flux
  } catch (e) {
    if (cur?.evidence.object_id === oid) toast(`SALT failed: ${e.message}`, 5000);
  } finally {
    saltFitting = false;
    if (cur?.evidence.object_id === oid) renderLightcurve(cur.evidence);
  }
}

document.addEventListener("click", (e) => {
  if (e.target.closest("[data-salt-fit]")) return fitSalt();
  const draw = e.target.closest("[data-draw-fit]");
  if (draw) setFitsDrawn({ [draw.dataset.drawFit]: true });
});

function saltTraces() {
  const s = saltFit();
  const r = s?.fit?.result;
  if (!r?.curves || !fitsDrawn.salt || lcMode === "sci") return [];
  const toY = (v) => lcMode === "flux" ? v : v > 0 ? 31.4 - 2.5 * Math.log10(v) : null;
  return Object.entries(r.curves).map(([band, c]) => ({
    x: c.mjd, y: c.flux.map(toY), mode: "lines", type: "scatter", hoverinfo: "skip", showlegend: false,
    name: `SALT3 ${band}`, line: { color: seldonBandColor(band), width: 1.5, dash: "dashdot" }, opacity: 0.85, meta: "fit",
  }));
}

// Sherlock's contextual class from Lasair, shared by everyone; fetched with the labeler's own token
function renderLasair(l) {
  let html = `<h3>Lasair · Sherlock</h3>`;
  const note = (t) => html + `<div class="muted" style="font-size:12px">${t}</div>`;
  if (!l) return note("not fetched yet");
  if (l.enabled === false) return note(`add your Lasair token on your <a href="/account">profile</a> to fetch it`);
  if (l.errors?.login) return html + `<div class="err">Lasair didn't accept your saved token: update it on your <a href="/account">profile</a></div>`;
  if (!l.lsst) return note(esc(l.errors?.lsst || "LSST objects only").slice(0, 200));
  return html + `<div><span class="pill">${esc(l.lsst.classification ?? "—")}</span></div>`
    + (l.lsst.description ? `<div style="font-size:12px">${esc(l.lsst.description)}</div>` : "");
}

// YSE PZ header values are Django natural keys, e.g. "['Following']"
const yseValue = (v) => String(v).replace(/[\[\]']/g, "");

function renderBabamul(bb) {
  if (bb.off) return "";
  let html = `<h3>Babamul</h3>`;
  if (!bb.enabled) html += `<div class="muted" style="font-size:12px">not configured (set BABAMUL_API_TOKEN in .env)</div>`;
  else if (!bb.found) html += `<div class="muted" style="font-size:12px">object not found ${esc(JSON.stringify(bb.errors || {}))}</div>`;
  else {
    const pr = bb.properties || {};
    html += `<div>${["rock", "star", "near_brightstar", "stationary"].map((k) => `<span class="pill ${pr[k] ? "warn" : ""}">${k}: ${pr[k] === undefined || pr[k] === null ? "—" : pr[k]}</span>`).join("")}</div>`;
    const zm = bb.ztf_match;
    const antZ = cur.evidence.ztf_object_id;
    html += `<div style="font-size:12px">ZTF match: ${zm ? esc(zm.objectId) : "none"}${(zm?.objectId || null) !== (antZ || null) ? ` <span class="pill warn">differs from ANTARES (${esc(antZ || "none")})</span>` : ""}</div>`;
    const cm = bb.cross_matches || {};
    const n = Object.entries(cm).filter(([, v]) => v && v.length).map(([k, v]) => `${k}: ${v.length}`).join(", ");
    html += `<div style="font-size:12px">crossmatches: ${esc(n || "none")}</div>`;
  }
  return html;
}

function renderYse(y) {
  if (y.off) return "";
  let html = `<h3>YSE PZ</h3>`;
  if (!y.enabled) return html + `<div class="muted" style="font-size:12px">no YSE PZ login: add yours on your <a href="/account">profile</a></div>`;
  if (y.errors?.login) return html + `<div class="err">YSE PZ didn't accept your saved login: update it on your <a href="/account">profile</a></div>`;
  if (y.errors?.lookup) return html + `<div class="err">${esc(y.errors.lookup).slice(0, 200)}</div>`;
  if (!y.found) return html + `<div class="muted" style="font-size:12px">${y.tns_names?.length
    ? `not in YSE PZ under its TNS name (${y.tns_names.map(esc).join(", ")})` : "no TNS name to look up in YSE PZ"}</div>`;
  const [m] = y.matches;
  html += `<div style="font-size:12px"><a target="_blank" href="${esc(y.url)}">${esc(m.name)}</a> (${esc(m.tns_name)})`
    + (m.sep !== null ? `, ${fmt(m.sep, 2)}″ from the LSST position` : "") + `</div>`;
  const f = y.fields || {};
  html += `<div>${Object.entries(f).map(([k, v]) => `<span class="pill">${esc(k.replace(/_/g, " "))}: ${esc(yseValue(v))}</span>`).join("")}</div>`;
  if (y.errors?.photometry) html += `<div class="err">${esc(y.errors.photometry).slice(0, 200)}</div>`;
  else html += `<div class="muted" style="font-size:12px">${cur.evidence.yse_photometry?.length ? `${cur.evidence.yse_photometry.length} photometry points, on the light curve (diamonds)` : "no photometry"}</div>`;
  return html;
}

// YSE PZ bands look like "r-ZTF", "orange-ATLAS", "cyan-ATLAS" or "Unknown": color by the part before the dash.
const YSE_BAND_COLORS = { orange: "#f26b1d", cyan: "#17a2b8", w: "#b59b00" };
const YSE_MAX_MAG_ERR = 1; // larger errors are YSE PZ's non-detections (e.g. ATLAS forced photometry at ±5 mag)

function yseBand(band) {
  const filter = band.split("-")[0].toLowerCase();
  return { color: BAND_COLORS[filter] || YSE_BAND_COLORS[filter] || "#888", label: band === "Unknown" ? "band unknown" : band };
}

// YSE PZ photometry of the matched transient, for the light curve: diamonds, one trace per telescope and band.
// Flux comes from the magnitude, since FLUXCAL's scale differs between YSE PZ's sources. Points repeated
// under the "Unknown" band are dropped. Not shown in the ref+diff view: these are difference magnitudes.
function yseTraces(photometry) {
  if (!photometry?.length || lcMode === "sci") return [];
  const seen = new Set(), groups = {};
  const sorted = [...photometry].sort((a, b) => (a.band === "Unknown") - (b.band === "Unknown"));
  for (const p of sorted) {
    // an LSST detection ANTARES already has, filed in YSE PZ under P48 (yse.with_fluxes): drawn as LSST already
    if (p.mjd === null || p.lsst_copy) continue;
    const det = p.mag !== null && p.mag_err !== null && p.mag_err > 0 && p.mag_err <= YSE_MAX_MAG_ERR;
    // a non-detection is drawn when its forced flux is usable: as a measurement in Diff flux, a 5σ limit in Diff mag
    if (!det && !(p.diff_flux != null && p.diff_flux_err > 0)) continue;
    const key = `${p.mjd.toFixed(3)}|${p.telescope}|${det ? p.mag : p.diff_flux}`;
    if (seen.has(key)) continue;
    seen.add(key);
    (groups[`${p.telescope}|${p.band}|${det ? "det" : "nondet"}`] ||= []).push(p);
  }
  return Object.entries(groups).map(([key, pts]) => {
    const [telescope, band, kind] = key.split("|");
    const { color, label } = yseBand(band);
    const det = kind === "det";
    const limit = !det && lcMode !== "flux";
    const flux = pts.map((p) => p.diff_flux ?? 10 ** (-0.4 * (p.mag - 31.4)));
    const fluxErr = pts.map((p, i) => p.diff_flux_err ?? flux[i] * p.mag_err / 1.0857);
    const ys = lcMode === "flux" ? flux : det ? pts.map((p) => p.mag) : fluxErr.map((e) => 31.4 - 2.5 * Math.log10(LIMIT_SIGMA * e));
    const err = lcMode === "flux" ? fluxErr : pts.map((p) => p.mag_err);
    return {
      x: pts.map((p) => p.mjd), y: ys, customdata: pts.map(() => ""),
      error_y: limit ? undefined : { array: err, visible: true, thickness: 1, width: 0, color },
      mode: "markers", type: "scatter", name: `YSE ${telescope} ${label}${det ? "" : limit ? " (lim)" : " (non-det)"}`,
      marker: { color, size: limit ? 7 : 8, symbol: limit ? "triangle-down-open" : "diamond-open", line: { width: 1.5, color } },
      opacity: det ? 1 : 0.6,
      meta: limit ? "limit" : undefined,
      hovertemplate: `%{x:.3f}<br>${limit ? "fainter than " : ""}%{y:.3g}<extra>YSE PZ ${esc(telescope)} ${esc(label)}${det ? "" : ` non-detection${limit ? ` (${LIMIT_SIGMA}σ)` : ""}`}</extra>`,
    };
  });
}

// Archival light curves at the position (archival.py): ZTF data releases (x) and Pan-STARRS1 DR2 (+).
// Total magnitudes on single images, so only in the sci mag view, beside LSST sci mag and ZTF ref+diff.
const ARCHIVAL = { ztf_dr: { name: "ZTF DR", symbol: "x-thin" }, ps1: { name: "PS1 DR2", symbol: "cross-thin" } };

function archivalTraces(arch) {
  if (lcMode !== "sci" || !arch?.points?.length) return [];
  const groups = {};
  for (const p of arch.points) (groups[`${p.survey}|${p.band}`] ||= []).push(p);
  return Object.entries(groups).map(([key, pts]) => {
    const [survey, band] = key.split("|");
    const color = BAND_COLORS[band] || "#888";
    return {
      x: pts.map((p) => p.mjd), y: pts.map((p) => p.mag), customdata: pts.map(() => ""),
      error_y: { array: pts.map((p) => p.mag_err), visible: true, thickness: 1, width: 0, color },
      mode: "markers", type: "scatter", name: `${ARCHIVAL[survey].name} ${band} (archival)`, opacity: 0.8,
      marker: { color, size: 7, symbol: ARCHIVAL[survey].symbol, line: { width: 1.5, color } },
      hovertemplate: `%{x:.3f}<br>%{y:.2f}<extra>${ARCHIVAL[survey].name} ${band}</extra>`,
    };
  });
}

// Under the light curve: how many archival points there are and which surveys couldn't be reached, with a
// button to search (archival light curves are searched only when asked for) or, for a labeled object whose
// points weren't kept (only numbers per band), to search again and plot them.
function archivalNote(arch) {
  if (!arch || arch.off) return "";
  if (arch.not_searched) return "Archival light curves (ZTF DR, PS1) not searched yet.";
  const n = (s) => arch.points ? arch.points.filter((p) => p.survey === s).length
    : Object.values(arch.summary?.[s] || {}).reduce((t, b) => t + b.n, 0);
  const counts = Object.entries(ARCHIVAL).map(([s, a]) => arch.errors[s] ? `${a.name} unavailable` : `${a.name} ${n(s)}`);
  return `Archival at the position (sci mag view): ${counts.join(", ")}${archivalToPlot(arch) ? " (counts only; load to plot)" : ""}.`;
}

// a labeled object's archival summary with points worth searching again for, or a survey that failed
function archivalToPlot(arch) {
  return !arch.points && (Object.keys(arch.summary || {}).length > 0 || Object.keys(arch.errors || {}).length > 0);
}

function renderArchivalNote(arch) {
  const el = $("#lc-archival");
  el.textContent = archivalNote(arch);
  // an unsearched object comes with points: [] (truthy), so not_searched is checked first
  const failed = Object.keys(arch?.errors || {}).length > 0;
  if (!arch || arch.off || (!arch.not_searched && !failed && (arch.points || !archivalToPlot(arch)))) return;
  const b = document.createElement("button");
  b.className = "small";
  b.style.marginLeft = "6px";
  b.textContent = arch.not_searched ? "Search archival now" : arch.points ? "Retry failed survey" : "Load to plot";
  b.title = "Search ZTF data releases and Pan-STARRS1 at the position (5–30 s the first time)";
  b.onclick = loadArchival;
  el.append(b);
}

async function loadArchival() {
  if (!cur) return;
  const oid = cur.evidence.object_id;
  $("#lc-archival").textContent = "Searching ZTF data releases and Pan-STARRS1…";
  try {
    const arch = await api(`/api/object/${encodeURIComponent(oid)}/archival`, { method: "POST" });
    if (cur?.evidence.object_id !== oid) return;  // moved on meanwhile
    cur.evidence.archival = arch;
    renderField(cur.evidence);  // the search's sources on the field
    if (lcMode !== "sci" && arch.points.length) setLcMode("sci");  // archival points are total magnitudes
    else renderLightcurve(cur.evidence);
  } catch (e) {
    if (cur?.evidence.object_id === oid) { renderArchivalNote(cur.evidence.archival); toast(`Archival search failed: ${e.message}`, 5000); }
  }
}

// ---------- commit ----------

// Whether that first transient label was on a known one: the server looks TNS up after saving, so ask until it knows.
// By then another object may be open, so the needle says which it was.
async function findNeedle(labelId, oid) {
  for (let i = 0; i < 120; i++) {
    let r;
    try { r = await api(`/api/label/${labelId}/needle`); } catch { return; }
    if (r.done) {
      if (r.needle) Harvest.needle({ ...r.needle, on: cur?.evidence.object_id === oid ? "" : oid });
      return;
    }
    await new Promise((ok) => setTimeout(ok, 1000));
  }
}

let committing = false;

async function commit() {
  if (!cur || !form.klass || committing) return;
  const oid = cur.evidence.object_id, klass = form.klass;
  const body = {
    object_id: oid, klass, alt_classes: [...form.alts], subclass: form.subclass,
    confidence: form.confidence, flags: [...form.flags], host: form.host, notes: form.notes || null,
  };
  const here = () => cur?.evidence.object_id === oid;  // not if another object was opened during the wait
  committing = true;
  // The server saves it at once and records the sources still loading as late. If it's slow to answer all the same,
  // a small tractor in the bottom bar says so, in place: never anything over the page.
  const slow = setTimeout(() => { $("#phase").innerHTML = Harvest.loading("Saving your label…", true); }, 400);
  try {
    const r = await api("/api/label", { method: "POST", body });
    toast(`Saved ${r.phase} label: ${klass}`, 2500);
    refreshStats();
    if (r.phase === "blind" && here()) {
      // reveal broker opinions for the optional second look
      cur.labels.push({ phase: "blind", klass });
      const opinions = await api(`/api/reveal/${oid}`);
      if (here()) {
        cur.opinions = opinions;
        cur.revealed = true;
        renderPhase();
        renderOpinions();
        renderLightcurve(cur.evidence);  // SELDON's fit, or its button
        $("#opinions-card").scrollIntoView({ behavior: "smooth", block: "nearest" });
      }
    } else if (here()) {
      next();
    }
    if (r.needle_pending) findNeedle(r.id, oid);
  } catch (e) {
    toast("Save failed: " + e.message, 5000);
  } finally {
    committing = false;
    clearTimeout(slow);
    if (cur) renderPhase();
  }
}

init();
