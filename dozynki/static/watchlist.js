// Watchlist: your objects flagged "watch", filtered by when they were flagged, by detections, latest mag and Dec, and by
// whether ANTARES matches them to a TNS object; sortable by any column, with a CSV or tab-separated TXT of the selected
// (or shown) rows. Below it, any pasted list of objects checked against TNS the same way.

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const fix = (v, d) => (v == null ? "—" : v.toFixed(d));
const tnsUrl = (name) => `https://www.wis-tns.org/object/${encodeURIComponent(name.replace(/^\S+\s+/, ""))}`;

// A TNS cell: the matched object linked to its TNS page, "no match" as of when it was checked, or "not checked".
function tnsCell(o) {
  const when = o.tns_checked_at ? ` title="as of ${esc(o.tns_checked_at.slice(0, 16).replace("T", " "))} UTC"` : "";
  if (o.tns === "matched") {
    return o.tns_name ? `<a href="${tnsUrl(o.tns_name)}" target="_blank" rel="noopener"${when}>${esc(o.tns_name)}</a>`
      + (o.tns_type ? ` <span class="muted">${esc(o.tns_type)}</span>` : "")
      : `<span${when}>matched</span> <span class="muted">(name not read: Check TNS)</span>`;
  }
  return o.tns === "none" ? `<span class="muted"${when}>no match</span>` : `<span class="muted">not checked</span>`;
}

let CLASSES = {};
let objects = [];
let shown = [];
let selected = new Set();
let sort = { key: "flagged_at", dir: -1 };
let tnsFilter = "";  // "", "none", "matched" or "unchecked"
let previews = false;  // cutouts and a light curve on each row; remembered per browser

const BAND_COLORS = { u: "#7b3fc4", g: "#2a9d4b", r: "#d1352b", i: "#e08a1e", z: "#8a5a2b", y: "#555" };
const PREVIEW_KEY = "dozynki.watchlist.previews";

// The science, template and difference cutouts (the vetter's order), loaded from ANTARES's storage as the row scrolls into view.
function cutouts(o) {
  const th = o.thumbs || {};
  return ["science", "template", "difference"].map((k) => th[k]
    ? `<img src="${esc(th[k])}" alt="${k}" title="${k}" loading="lazy" width="56" height="56">`
    : `<span class="noimg" title="no ${k} cutout">—</span>`).join("");
}

// The detections as a small light curve: brighter is up, one color per band, error bars where known; the brightest
// and faintest difference magnitudes are written on the left, level with the top and bottom of the plot.
function sparkline(o) {
  const pts = o.lc || [];
  if (!pts.length) return `<span class="noimg lc">no detections</span>`;
  const W = 190, H = 56, P = 5, L = 34;  // L: the gutter for the magnitude labels
  const ts = pts.map((p) => p[0]), ms = pts.map((p) => p[2]);
  const [t0, t1] = [Math.min(...ts), Math.max(...ts)], [m0, m1] = [Math.min(...ms), Math.max(...ms)];
  const x = (t) => (t1 > t0 ? L + P + (W - L - 2 * P) * (t - t0) / (t1 - t0) : (L + W) / 2);
  const y = (m) => (m1 > m0 ? P + (H - 2 * P) * (m - m0) / (m1 - m0) : H / 2);
  const bands = [...new Set(pts.map((p) => p[1]))];
  const dots = pts.map(([t, b, m, e]) => {
    const c = BAND_COLORS[b] || "#888", cx = x(t).toFixed(1);
    const bar = e && m1 > m0 ? `<line x1="${cx}" x2="${cx}" y1="${y(m - e).toFixed(1)}" y2="${y(m + e).toFixed(1)}" stroke="${c}" stroke-opacity=".6"/>` : "";
    return `${bar}<circle cx="${cx}" cy="${y(m).toFixed(1)}" r="2.2" fill="${c}"/>`;
  }).join("");
  const labels = m1 > m0
    ? `<text x="${L - 4}" y="${y(m0) + 3}" text-anchor="end">${m0.toFixed(2)}</text><text x="${L - 4}" y="${y(m1) + 3}" text-anchor="end">${m1.toFixed(2)}</text>`
    : `<text x="${L - 4}" y="${H / 2 + 3}" text-anchor="end">${m0.toFixed(2)}</text>`;
  const span = t1 - t0;
  const title = `${pts.length} detection${pts.length === 1 ? "" : "s"} over ${span < 2 ? (span * 24).toFixed(1) + " h" : span.toFixed(0) + " days"}, `
    + `difference mag ${m0.toFixed(2)} (brightest) to ${m1.toFixed(2)} (faintest); bands ${bands.join(" ")}`;
  return `<svg class="lc" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${esc(title)}"><title>${esc(title)}</title>`
    + `<line class="axis" x1="${L}" x2="${L}" y1="${P}" y2="${H - P}"/>${labels}${dots}</svg>`;
}

// [key, heading, cell, numeric]; sorting uses the row's value under key
const COLUMNS = [
  ["object_id", "Object", (o) => `<a href="/vet?object=${encodeURIComponent(o.object_id)}">${esc(o.object_id)}</a>`],
  ["klass", "Class", (o) => `${esc(CLASSES[o.klass] ?? o.klass)}${o.subclass ? ` <span class="muted">${esc(o.subclass)}</span>` : ""}`],
  ["tns_name", "TNS", tnsCell],
  ["n_det", "Detections", (o) => o.n_det ?? "—", true],
  ["last_mag", "Latest mag", (o) => (o.last_mag == null ? "—" : `${o.last_mag.toFixed(2)} <span class="muted">${esc(o.last_band)}</span>`), true],
  ["ra", "RA", (o) => fix(o.ra, 5), true],
  ["dec", "Dec", (o) => fix(o.dec, 5), true],
  ["flags", "Flags", (o) => JSON.parse(o.flags || "[]").filter((f) => f !== "watch").map((f) => `<span class="pill">${esc(f)}</span>`).join("")],
  ["notes", "Notes", (o) => esc(o.notes)],
  ["flagged_at", "Flagged (UTC)", (o) => `<span class="muted">${esc(o.flagged_at.slice(0, 16).replace("T", " "))}</span>`],
];
const CSV_COLUMNS = ["object_id", "antares_locus", "ra", "dec", "n_det", "last_mag", "last_band", "last_mjd", "klass",
  "subclass", "confidence", "flags", "phase", "flagged_at", "tns", "tns_name", "tns_type", "tns_checked_at"];
const RANGES = [["n_det", "#ndet-min", "#ndet-max"], ["last_mag", "#mag-min", "#mag-max"], ["dec", "#dec-min", "#dec-max"]];

function toast(msg, ms = 3000) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.add("show");
  clearTimeout(t._h);
  t._h = setTimeout(() => t.classList.remove("show"), ms);
}

async function api(path, opts = {}) {
  const r = await fetch(path, opts);
  if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 300)}`);
  return r.json();
}

// UTC date n days ago, as YYYY-MM-DD (labels are stamped in UTC)
const daysAgo = (n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10);

function setRange(v) {
  document.querySelectorAll("#range button").forEach((b) => b.classList.toggle("on", b.dataset.v === v));
  $("#since").value = v === "night" ? daysAgo(1) : v === "week" ? daysAgo(7) : "";
  load();
}

async function load() {
  const since = $("#since").value;
  const q = new URLSearchParams({ ...(since ? { since } : {}), ...(previews ? { previews: "true" } : {}) });
  try {
    objects = (await api(`/api/watchlist${String(q) ? `?${q}` : ""}`)).objects;
    $("#err").textContent = "";
    const ids = new Set(objects.map((o) => o.object_id));
    selected = new Set([...selected].filter((id) => ids.has(id)));
    render();
  } catch (e) {
    $("#err").textContent = e.message;
  }
}

// An object with no value for a filtered attribute is hidden: it can't be shown to be in range.
function passes(o) {
  if (tnsFilter && (tnsFilter === "unchecked" ? o.tns != null : o.tns !== tnsFilter)) return false;
  return RANGES.every(([key, lo, hi]) => {
    const min = $(lo).value, max = $(hi).value;
    if (min === "" && max === "") return true;
    const v = o[key];
    return v != null && (min === "" || v >= +min) && (max === "" || v <= +max);
  });
}

function compare(a, b) {
  const x = a[sort.key], y = b[sort.key];
  if (x == null || y == null) return (x == null) - (y == null);  // missing values last either way
  return sort.dir * (typeof x === "number" ? x - y : String(x).localeCompare(String(y)));
}

function render() {
  shown = objects.filter(passes).sort(compare);
  const since = $("#since").value;
  $("#count").textContent = `· ${shown.length}${shown.length < objects.length ? ` of ${objects.length}` : ""} object${objects.length === 1 ? "" : "s"}`
    + (selected.size ? ` · ${selected.size} selected` : "");
  $("#csv").textContent = selected.size ? `Download CSV (${selected.size} selected)` : "Download CSV";
  $("#txt").textContent = selected.size ? `Download TXT (${selected.size} selected)` : "Download TXT";
  if (!objects.length) {
    $("#list").innerHTML = `<tr><td class="muted">Nothing on your watchlist${since ? " flagged since " + since : ""}.</td></tr>`;
    return;
  }
  const all = shown.length && shown.every((o) => selected.has(o.object_id));
  $("#list").innerHTML =
    `<tr><th><input type="checkbox" id="select-all" aria-label="Select every row shown"${all ? " checked" : ""}></th><th></th>`
    + (previews ? `<th>Cutouts <span class="muted">sci · template · diff</span></th><th>Light curve</th>` : "")
    + COLUMNS.map(([key, head, , num]) => `<th class="sortable${num ? " num" : ""}${sort.key === key ? " sorted" : ""}" data-k="${key}">`
      + `${head}${sort.key === key ? (sort.dir > 0 ? " ▲" : " ▼") : ""}</th>`).join("") + `</tr>`
    + (shown.map((o) => `<tr${selected.has(o.object_id) ? ' class="sel"' : ""}>`
      + `<td><input type="checkbox" data-id="${esc(o.object_id)}" aria-label="Select ${esc(o.object_id)}"${selected.has(o.object_id) ? " checked" : ""}></td>`
      + `<td>${o.in_queue ? `<span class="muted in-queue" title="Waiting in your vetter queue; label it without &quot;watch&quot; to take it off the watchlist">In queue</span>`
        : `<button class="small requeue" data-id="${esc(o.object_id)}" title="Put it back in your vetter queue; it stays on the watchlist">Back to queue</button>`}</td>`
      + (previews ? `<td class="cuts">${cutouts(o)}</td><td>${sparkline(o)}</td>` : "")
      + COLUMNS.map(([, , cell, num]) => `<td${num ? ' class="num"' : ""}>${cell(o)}</td>`).join("") + `</tr>`).join("")
      || `<tr><td></td><td colspan="${COLUMNS.length + 1 + (previews ? 2 : 0)}" class="muted">No watched objects match these filters.</td></tr>`);
}

function onTableClick(e) {
  const th = e.target.closest("th.sortable");
  if (th) {
    sort = th.dataset.k === sort.key ? { key: sort.key, dir: -sort.dir } : { key: th.dataset.k, dir: 1 };
    return render();
  }
  const back = e.target.closest("button.requeue");
  if (back) return requeue(back);
  const box = e.target.closest("input[type=checkbox]");
  if (!box) return;
  const ids = box.id === "select-all" ? shown.map((o) => o.object_id) : [box.dataset.id];
  ids.forEach((id) => (box.checked ? selected.add(id) : selected.delete(id)));
  render();
}

// One watched object back in your vetter queue; it stays on the watchlist, marked "In queue".
async function requeue(button) {
  const id = button.dataset.id;
  button.disabled = true;
  try {
    await api(`/api/watch/requeue/${encodeURIComponent(id)}`, { method: "POST" });
    objects.forEach((o) => { if (o.object_id === id) o.in_queue = 1; });
    render();
    toast(`${id} is back in your queue.`);
  } catch (e) {
    button.disabled = false;
    toast(`Couldn't put ${id} back: ${e.message}`, 6000);
  }
}

function csvCell(v) {
  const s = String(v ?? "");
  return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
}

// TXT is tab-separated; tabs and line breaks inside a value become spaces so every row stays on one line
const txtCell = (v) => String(v ?? "").replace(/[\t\r\n]+/g, " ");

function saveTable(rows, columns, name, ext, dated = true) {
  const [cell, sep, type] = ext === "txt" ? [txtCell, "\t", "text/plain"] : [csvCell, ",", "text/csv"];
  const text = [columns.map(cell).join(sep), ...rows.map((o) => columns.map((k) => cell(o[k])).join(sep))].join("\n") + "\n";
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
  const d = new Date();  // today's date in the name, e.g. watchlist_20261207, as the server's downloads have
  const day = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
  a.download = `${name}${dated ? "_" + day : ""}.${ext}`;
  a.click();
  URL.revokeObjectURL(a.href);
}

function download(ext) {
  const rows = selected.size ? shown.concat(objects.filter((o) => !shown.includes(o))).filter((o) => selected.has(o.object_id)) : shown;
  if (!rows.length) return toast("No rows to download.");
  const since = $("#since").value;
  const tns = { none: "_no_tns", matched: "_tns", unchecked: "_tns_unchecked" }[tnsFilter] ?? "";
  saveTable(rows, CSV_COLUMNS, `watchlist${since ? "_since_" + since : ""}${tns}${selected.size ? "_selected" : ""}`, ext);
}

// Ask ANTARES afresh for the TNS match of every watched object loaded (all of them, whatever the filters show).
async function checkTns() {
  if (!objects.length) return toast("Nothing to check.");
  $("#tns-check").disabled = true;
  toast(`Checking ${objects.length} object(s) against TNS…`, 20000);
  try {
    const r = await api("/api/tns/check-objects", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ object_ids: objects.map((o) => o.object_id) }) });
    const errs = Object.keys(r.errors).length;
    await load();
    const n = objects.filter((o) => o.tns === "matched").length;
    toast(`Checked ${r.checked}: ${n} matched to TNS, ${objects.length - n} not` + (errs ? `; ${errs} couldn't be checked` : ""), 6000);
  } catch (e) {
    toast(e.message, 6000);
  } finally {
    $("#tns-check").disabled = false;
  }
}

// ---------- check a pasted list against TNS ----------

const LOOKUP_COLUMNS = ["line", "entry", "note", "locus_id", "object_id", "ra", "dec", "tns", "tns_name", "tns_type",
  "tns_discovered", "tns_reporting_group", "tns_sep", "n_tns", "error"];
let lookup = [];
let lookupFilter = "";
let lookupAt = "";

function lookupShown() {
  return lookup.filter((o) => !lookupFilter || (lookupFilter === "unchecked" ? o.tns == null : o.tns === lookupFilter));
}

function renderLookup() {
  const rows = lookupShown();
  const n = (t) => lookup.filter((o) => o.tns === t).length;
  $("#lookup-count").textContent = lookup.length
    ? `· ${n("none")} with no TNS match, ${n("matched")} matched` + (lookup.length - n("none") - n("matched") ? `, ${lookup.length - n("none") - n("matched")} not found` : "")
    : "";
  $("#lookup-tools").hidden = !lookup.length;
  if (!lookup.length) return ($("#lookup-list").innerHTML = "");
  $("#lookup-list").innerHTML =
    `<tr><th class="num">#</th><th>Note</th><th>ANTARES</th><th>Object</th><th class="num">RA</th><th class="num">Dec</th><th>TNS</th><th>Discovered (UTC)</th><th>Reported by</th></tr>`
    + (rows.map((o) => `<tr><td class="num">${o.line}</td><td>${esc(o.note)}</td>`
      + `<td>${o.locus_id ? `<a href="https://antares.noirlab.edu/loci/${encodeURIComponent(o.locus_id)}" target="_blank" rel="noopener">${esc(o.locus_id)}</a>` : esc(o.entry)}</td>`
      + `<td>${o.object_id ? `<a href="/vet?object=${encodeURIComponent(o.object_id)}">${esc(o.object_id)}</a>` : "—"}</td>`
      + `<td class="num">${fix(o.ra, 5)}</td><td class="num">${fix(o.dec, 5)}</td>`
      + `<td>${o.error ? `<span class="err">${esc(o.error)}</span>` : tnsCell({ ...o, tns_checked_at: lookupAt })}`
      + `${o.n_tns > 1 ? ` <span class="muted">(+${o.n_tns - 1} more)</span>` : ""}</td>`
      + `<td class="muted">${esc((o.tns_discovered || "").slice(0, 16).replace("T", " "))}</td>`
      + `<td class="muted">${esc(o.tns_reporting_group)}</td></tr>`).join("")
      || `<tr><td></td><td colspan="8" class="muted">None.</td></tr>`);
}

async function runLookup() {
  const text = $("#lookup-text").value;
  if (!text.trim()) return toast("Paste some objects first.");
  $("#lookup-go").disabled = true;
  $("#lookup-count").textContent = "· checking…";
  try {
    const r = await api("/api/tns/lookup", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text }) });
    lookup = r.objects;
    lookupAt = r.checked_at;
    renderLookup();
  } catch (e) {
    $("#lookup-count").textContent = "";
    toast(e.message, 6000);
  } finally {
    $("#lookup-go").disabled = false;
  }
}

function downloadLookup(ext) {
  const rows = lookupShown();
  if (!rows.length) return toast("No rows to download.");
  const tns = { none: "_no_tns", matched: "_tns", unchecked: "_not_found" }[lookupFilter] ?? "";
  saveTable(rows, LOOKUP_COLUMNS, `tns_check_${lookupAt.slice(0, 10).replaceAll("-", "")}${tns}`, ext, false);  // dated by the lookup
}

function segment(sel, onPick) {
  document.querySelectorAll(`${sel} button`).forEach((b) => (b.onclick = () => {
    document.querySelectorAll(`${sel} button`).forEach((x) => x.classList.toggle("on", x === b));
    onPick(b.dataset.v);
  }));
}

async function recheck() {
  $("#recheck").disabled = true;
  toast("Rechecking watched objects…", 10000);
  try {
    const r = await api("/api/watch/recheck", { method: "POST" });
    const errs = Object.keys(r.errors).length;
    toast(`${r.requeued.length} watched object(s) have new alerts and are back in the queue; ${r.unchanged} unchanged` + (errs ? `; ${errs} failed` : ""), 6000);
  } catch (e) {
    toast(e.message, 6000);
  } finally {
    $("#recheck").disabled = false;
    load();
  }
}

async function init() {
  const cfg = await api("/api/config");
  CLASSES = Object.fromEntries(cfg.classes.map((c) => [c.key, c.label]));
  document.querySelectorAll("#range button").forEach((b) => (b.onclick = () => setRange(b.dataset.v)));
  $("#since").onchange = () => {
    document.querySelectorAll("#range button").forEach((b) => b.classList.remove("on"));
    load();
  };
  RANGES.forEach(([, lo, hi]) => [lo, hi].forEach((s) => ($(s).oninput = render)));
  $("#clear-filters").onclick = () => {
    RANGES.forEach(([, lo, hi]) => ($(lo).value = $(hi).value = ""));
    document.querySelectorAll("#tns-filter button").forEach((b) => b.classList.toggle("on", b.dataset.v === ""));
    tnsFilter = "";
    render();
  };
  segment("#tns-filter", (v) => { tnsFilter = v; render(); });
  try { previews = localStorage.getItem(PREVIEW_KEY) === "1"; } catch {}
  $("#previews").checked = previews;
  document.body.classList.toggle("previews", previews);
  $("#previews").onchange = () => {
    previews = $("#previews").checked;
    try { localStorage.setItem(PREVIEW_KEY, previews ? "1" : "0"); } catch {}
    document.body.classList.toggle("previews", previews);
    previews && objects.length && !("lc" in objects[0]) ? load() : render();
  };
  $("#tns-check").onclick = checkTns;
  $("#lookup-go").onclick = runLookup;
  segment("#lookup-filter", (v) => { lookupFilter = v; renderLookup(); });
  $("#lookup-csv").onclick = () => downloadLookup("csv");
  $("#lookup-txt").onclick = () => downloadLookup("txt");
  $("#list").onclick = onTableClick;
  $("#csv").onclick = () => download("csv");
  $("#txt").onclick = () => download("txt");
  $("#recheck").onclick = recheck;
  // the tab bar's search box: mark the object's row
  window.onFind = (hit) => {
    if (Find.mark(hit.object_id)) return null;
    const since = $("#since").value;
    return objects.some((o) => o.object_id === hit.object_id) ? "is on your watchlist, but hidden by the filters"
      : `isn't on your watchlist${since ? ` (flagged since ${since})` : ""}`;
  };
  setRange("night");
}

init().catch((e) => ($("#err").textContent = e.message));
