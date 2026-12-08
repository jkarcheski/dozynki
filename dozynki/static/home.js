// Landing page: labeling progress from /api/stats, the wheat field, and links to the other pages.

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

async function api(path) {
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 300)}`);
  return r.json();
}

function renderLeaderboard(lb, me) {
  const top = Math.max(1, ...lb.labelers.map((r) => r.objects));
  $("#leaderboard").innerHTML =
    `<tr><th class="num">#</th><th>Labeler</th><th class="num">Objects</th><th></th><th class="num">Blind</th>`
    + `<th class="num">Last ${lb.days} days</th><th>Last label</th></tr>`
    + lb.labelers.map((r, i) => `<tr${r.labeler === me || (me === "guest" && r.labeler === "guests") ? ' class="me"' : ""}><td class="num">${i + 1}</td>`
      + `<td>${esc(r.labeler)}</td><td class="num">${r.objects}</td>`
      + `<td class="lb-bar"><i style="width:${(100 * r.objects / top).toFixed(1)}%"></i></td>`
      + `<td class="num">${r.blind}</td><td class="num">${r.recent}</td>`
      + `<td class="muted">${esc((r.last_at || "").slice(0, 10))}</td></tr>`).join("")
    || `<tr><td class="muted">No labels yet.</td></tr>`;
}

async function init() {
  const [cfg, s, lb] = await Promise.all([api("/api/config"), api("/api/stats"), api("/api/leaderboard")]);
  renderLeaderboard(lb, cfg.labeler);
  const q = s.queue;
  Harvest.field($("#harvest"), q.pending || 0);
  $("#blind").textContent = cfg.blind ? "blind mode on" : "blind mode off";

  // "labeled" is every object you've labeled, as the leaderboard counts it; the note says where those are now.
  const L = s.labeled;
  const now = [[L.done, "done"], [L.watch, "watching"], [L.requeued, "back after new alerts"],
    [L.cleared, "back, then cleared"], [L.skipped, "then skipped"]].filter(([n]) => n);
  const tiles = [
    ["pending", q.pending], ["labeled", L.total, now.length > 1 ? now.map(([n, k]) => `${n} ${k}`).join(" · ") : ""],
    ["watching", q.watch], ["skipped", q.skipped], ["changed on a later look", s.revised_after_reveal],
  ];
  $("#tiles").innerHTML = tiles.map(([k, n, note]) => `<div class="tile"><b>${n || 0}</b><span>${k}</span>`
    + `${note ? `<small>${esc(note)}</small>` : ""}</div>`).join("");
  if (q.pending) $("#vet-cta").textContent = `Continue labeling (${q.pending} queued) →`;

  // Classes in taxonomy order, colored like the sky map; latest label per object.
  const known = cfg.classes.map((c) => c.key);
  const rows = cfg.classes.filter((c) => s.by_class[c.key])
    .map((c) => ({ key: c.key, label: c.label, n: s.by_class[c.key] }))
    .concat(Object.entries(s.by_class).filter(([k]) => !known.includes(k)).map(([k, n]) => ({ key: "none", label: k, n })));
  const total = rows.reduce((a, r) => a + r.n, 0);
  if (!total) {
    $("#class-legend").textContent = "No labels yet.";
    return;
  }
  $("#class-bar").innerHTML = rows.map((r) =>
    `<i style="--c:var(--cls-${r.key});flex:${r.n}" title="${esc(r.label)}: ${r.n} (${(100 * r.n / total).toFixed(0)}%)"></i>`).join("");
  $("#class-legend").innerHTML = rows.map((r) =>
    `<span style="--c:var(--cls-${r.key})"><i></i>${esc(r.label)} <b>${r.n}</b></span>`).join("");
}

// The latest daily report's headline ("12 new objects to vet"), if there is one; guests have none.
async function daily() {
  const r = await fetch("/api/daily");
  if (!r.ok) return;
  const latest = (await r.json()).reports[0];
  if (!latest) return;
  $("#daily-headline").textContent = latest.state === "running" ? "Running…"
    : latest.state === "error" ? `Failed: ${latest.error}` : latest.headline;
  $("#daily-night").textContent = `night of ${latest.night}${latest.read_at ? "" : " · new"}`;
  $("#daily").hidden = false;
}
daily().catch(() => {});

// The download panel: checkboxes from /api/bundle/options; the form itself submits them as repeated query params.
async function bundlePanel() {
  const [opt, s] = await Promise.all([api("/api/bundle/options"), api("/api/stats")]);
  const box = (name, o, n, checked) => `<label><input type="checkbox" name="${name}" value="${esc(o.key)}"${checked ? " checked" : ""}>`
    + `${esc(o.label)}${n != null ? ` <b>${n}</b>` : ""}</label>`;
  $("#bundle-classes").innerHTML = opt.classes.map((c) => box("classes", c, s.by_class[c.key] || 0, c.key === "transient")).join("");
  $("#bundle-tables").innerHTML = opt.tables.map((t) => box("parts", t, null, t.key === "objects" || t.key === "lightcurves")).join("");
  $("#bundle-raw").innerHTML = opt.raw.map((t) => box("parts", t, null, false)).join("");
  const form = $("#bundle");
  const all = (sel, on) => form.querySelectorAll(`${sel} input`).forEach((i) => { i.checked = on; });
  form.querySelectorAll("[data-all]").forEach((b) => b.addEventListener("click", () => all(b.dataset.all, true)));
  form.querySelectorAll("[data-none]").forEach((b) => b.addEventListener("click", () => all(b.dataset.none, false)));
  $("#bundle-everything").addEventListener("click", () => {
    ["#bundle-classes", "#bundle-tables", "#bundle-raw"].forEach((sel) => all(sel, true));
    form.also.checked = false;
    form.requestSubmit();
  });
  form.addEventListener("submit", (e) => {
    const n = (name) => form.querySelectorAll(`input[name="${name}"]:checked`).length;
    if (!n("classes") || !n("parts")) {
      e.preventDefault();
      $("#bundle-note").textContent = "Tick at least one class and one thing to include.";
      return;
    }
    $("#bundle-note").textContent = "Building the zip… (a few seconds per thousand objects)";
    setTimeout(() => { $("#bundle-note").textContent = ""; }, 8000);
  });
}
bundlePanel().catch((e) => { $("#bundle-note").textContent = e.message; });

init().catch((e) => {
  $("#err").textContent = e.message;
  if (!$("#harvest").innerHTML) Harvest.field($("#harvest"));
});
