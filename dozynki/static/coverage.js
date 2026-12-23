// Landing page Coverage card: share of LSST or ZTF objects vetted, overall and per night, from /api/coverage (coverage.py).
// A month calendar with one circle per night (Rubin dayObs, or UTC date for ZTF), sized by how many objects first alerted then
// and shaded by the share of them vetted; a night with all of them vetted is gold.

(() => {
  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmt = (n) => n.toLocaleString("en-US");
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

  // Shares are tiny next to a whole night, so the steps are logarithmic; one hue, light to dark.
  const STEPS = [
    { max: 0.001, label: "< 0.1%" },
    { max: 0.01, label: "0.1–1%" },
    { max: 0.1, label: "1–10%" },
    { max: 1, label: "10–99%" },
    { max: Infinity, label: "complete" },
  ];
  const step = (share) => (share >= 1 ? 4 : STEPS.findIndex((s) => share < s.max));
  // Circle sizes: the fewest objects for the 2nd to 5th size. Each survey has its own steps, so its busy nights stand out
  // from its quiet ones (LSST nights run from 1 object to 500,000, ZTF's are mostly tens of thousands).
  const SIZES = { lsst: [100, 1000, 10000, 100000], ztf: [5000, 20000, 40000, 60000] };
  const sizeStep = (n) => SIZES[survey].filter((lo) => n >= lo).length;
  const SURVEY_KEY = "dozynki.coverage.survey";
  const HINTS = { lsst: "LSST objects by the Rubin night of their first ANTARES alert",
    ztf: "ZTF objects by the UTC night of their first ANTARES alert" };
  let survey = "lsst", timer = null;
  try { if (localStorage.getItem(SURVEY_KEY) === "ztf") survey = "ztf"; } catch {}
  const NAME = () => survey.toUpperCase();

  function pct(k, n) {
    if (!n) return "—";
    const p = (100 * k) / n;
    return p === 0 ? "0%" : p < 0.01 ? "< 0.01%" : p < 1 ? `${p.toFixed(2)}%` : `${p.toFixed(1)}%`;
  }

  function dot(r) {
    let cls = "cv-dot";
    if (r.size === null) cls += " uncounted";
    else if (r.size === 0) cls += " empty";
    else cls += ` z${sizeStep(r.size)}` + (r.vetted ? ` s${step(r.vetted / r.size)}` : "");
    if (r.mine) cls += " mine";
    const label = r.size === null ? `${r.night}: not counted yet` + (r.vetted ? `; ${r.vetted} vetted` : "")
      : r.size === 0 ? `${r.night}: no ${NAME()} objects first alerted`
      : `${r.night}: ${fmt(r.size)} objects, ${r.vetted >= r.size ? "all" : pct(r.vetted, r.size)} vetted (${fmt(r.vetted)}; you ${fmt(r.mine)})`;
    return `<span class="${cls}" data-tip="${esc(label)}" aria-label="${esc(label)}" role="img"></span>`;
  }

  function month(key, rows) {
    const [y, m] = key.split("-").map(Number);
    const lead = (new Date(Date.UTC(y, m - 1, 1)).getUTCDay() + 6) % 7; // Monday first
    const byDay = Object.fromEntries(rows.map((r) => [Number(r.night.slice(8)), r]));
    const days = new Date(Date.UTC(y, m, 0)).getUTCDate();
    const cells = Array.from({ length: lead }, () => "<i></i>")
      .concat(Array.from({ length: days }, (_, i) => (byDay[i + 1] ? dot(byDay[i + 1]) : "<i></i>")));
    const sum = rows.reduce((a, r) => ({ size: a.size + (r.size || 0), vetted: a.vetted + (r.size !== null ? r.vetted : 0) }), { size: 0, vetted: 0 });
    return `<div class="cv-month"><div class="cv-mhead"><b>${MONTHS[m - 1].slice(0, 3)} ${y}</b>`
      + `<span class="hint">${sum.size ? pct(sum.vetted, sum.size) : ""}</span></div>`
      + `<div class="cv-grid">${["M", "T", "W", "T", "F", "S", "S"].map((d) => `<em>${d}</em>`).join("")}${cells.join("")}</div></div>`;
  }

  function legend() {
    const lo = SIZES[survey];
    const sizes = [`under ${fmt(lo[0])}`, ...lo.slice(0, 3).map((n, i) => `${fmt(n)}–${fmt(lo[i + 1])}`), `${fmt(lo[3])} or more`];
    return `<div><b>Objects that night</b>` + sizes.map((s, i) => `<span><i class="cv-dot z${i}"></i> ${s}</span>`).join("")
      + `<span><i class="cv-dot empty"></i> none</span><span><i class="cv-dot uncounted"></i> not counted yet</span></div>`
      + `<div><b>Vetted</b><span><i class="cv-dot z2"></i> none</span>`
      + STEPS.map((s, i) => `<span><i class="cv-dot z2 s${i}"></i> ${s.label}</span>`).join("")
      + `<span><i class="cv-dot z2 mine"></i> some by you</span></div>`;
  }

  function table(nights) {
    const rows = nights.filter((r) => r.vetted || r.size);
    return `<tr><th>Night</th><th class="num">Objects</th><th class="num">Vetted</th><th class="num">Share</th><th class="num">You</th></tr>`
      + rows.reverse().map((r) => `<tr><td>${r.night}</td><td class="num">${r.size === null ? "—" : fmt(r.size)}</td>`
        + `<td class="num">${fmt(r.vetted)}</td><td class="num">${pct(r.vetted, r.size)}</td><td class="num">${fmt(r.mine)}</td></tr>`).join("");
  }

  function render(c) {
    const t = c.total, done = c.nights.filter((r) => r.size && r.vetted >= r.size).length;
    $("#cv-hero").innerHTML = t.size
      ? `<b>${pct(t.vetted, t.size)}</b><span>of ${fmt(t.size)} ${NAME()} objects vetted: ${fmt(t.vetted)} by everyone, `
        + `<strong>${fmt(t.mine)} (${pct(t.mine, t.size)}) by you</strong></span>`
        + (done ? `<span class="cv-done"><i class="cv-dot z2 s4"></i> ${fmt(done)} night${done === 1 ? "" : "s"} complete</span>` : "")
      : `<b>—</b><span>${c.nights.length ? "no night has been counted yet" : `no ${NAME()} objects queued yet`}</span>`;
    const notes = [];
    if (t.nights_counted < t.nights) notes.push(`${t.nights_counted} of ${t.nights} nights counted${c.counting ? ", counting…" : ""}`);
    if (c.error) notes.push(`ANTARES didn't answer (${esc(c.error.slice(0, 120))}); trying again in a few minutes`);
    if (c.unknown_night.vetted) notes.push(`${fmt(c.unknown_night.vetted)} vetted objects don't know their night yet (they'll be looked up)`);
    $("#cv-note").innerHTML = notes.join(" · ");
    const months = {};
    for (const r of c.nights) (months[r.night.slice(0, 7)] ||= []).push(r);
    $("#cv-cal").innerHTML = Object.entries(months).map(([k, rows]) => month(k, rows)).join("");
    $("#cv-legend").innerHTML = legend();
    $("#cv-table").innerHTML = table(c.nights);
    return c.counting || (t.nights_counted < t.nights && !c.error);
  }

  // One floating tooltip for every circle.
  function tooltips() {
    const tip = $("#cv-tip");
    $("#cv-cal").addEventListener("pointerover", (e) => {
      const d = e.target.closest("[data-tip]");
      if (!d) return;
      tip.textContent = d.dataset.tip;
      const r = d.getBoundingClientRect();
      tip.hidden = false;
      tip.style.left = `${Math.min(window.innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width / 2 - tip.offsetWidth / 2))}px`;
      tip.style.top = `${r.top - tip.offsetHeight - 6}px`;
    });
    $("#cv-cal").addEventListener("pointerout", () => { tip.hidden = true; });
  }

  async function load() {
    clearTimeout(timer);
    const want = survey;
    $("#cv-hint").textContent = HINTS[want];
    $("#coverage").dataset.survey = want; // the card takes the survey's color
    document.querySelectorAll("#cv-survey button").forEach((b) => b.classList.toggle("on", b.dataset.v === want));
    try {
      const r = await fetch(`/api/coverage?survey=${want}`);
      if (!r.ok) throw new Error(`${r.status}: ${(await r.text()).slice(0, 200)}`);
      const c = await r.json();
      if (want !== survey) return; // switched while this was loading
      if (render(c)) timer = setTimeout(load, 15000); // pick up nights as they're counted
    } catch (e) {
      $("#cv-note").textContent = e.message;
    }
  }

  $("#cv-survey").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]");
    if (!b || b.dataset.v === survey) return;
    survey = b.dataset.v;
    try { localStorage.setItem(SURVEY_KEY, survey); } catch {}
    load();
  });

  tooltips();
  load();
})();
