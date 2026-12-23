// Guided tours (app.py's _nav adds the Help button to every page's header and loads this file).
// A tour is a list of steps per page: each step highlights an element already on the page (a CSS selector, or a
// function returning the element) and explains it in a popover; a step without `el` is centered on the page.
// A step whose element isn't there or isn't visible (a hidden card, a collapsed toolbar) is skipped.
// `go: "/path"` adds a button that opens that page and starts its tour. Nothing is stored on the server: the
// first-visit prompt and a tour carried to the next page live in this browser's localStorage only.
const Tour = (() => {
  const SEEN_KEY = "dozynki.tour.seen";       // the first-visit prompt was answered
  const PENDING_KEY = "dozynki.tour.pending"; // the page whose tour to start when it loads

  const store = {
    get: (k) => { try { return localStorage.getItem(k); } catch { return null; } },
    set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
    del: (k) => { try { localStorage.removeItem(k); } catch {} },
  };
  const card = (sel) => () => document.querySelector(sel)?.closest(".card");
  const POP_TITLE = "Which objects";
  const POP = "By default, this is the uniform random sample, so the numbers describe the LSST stream as a whole. You can instead use every queued object, the objects you vetted between two dates, or an object list loaded in the vetter.";

  const TOURS = {
    "/": {
      name: "Tour of DOZYNKI",
      steps: [
        { title: "Welcome to DOZYNKI",
          body: "DOZYNKI is for vetting LSST alerts: you look at objects one at a time and label them, build filters that throw away what isn't interesting, and check how labelers and brokers agree. This tour shows where each part lives. Arrow keys move through it and Esc closes it." },
        { el: "header > form.find", title: "Find an object",
          body: "Type a TNS name (SN 2025abc, AT2025abc), an LSST diaObjectId, an ANTARES locus or RA Dec." },
        { el: '.pages a[href="/vet"]', title: "Vetter", go: "/vet",
          body: "Start here. Fill a queue, look at each object, and commit a label. In blind mode you decide before seeing classifications and some context (broker classes, TNS types, how similar objects were labeled), so your first label is your own judgment." },
        { el: '.pages a[href="/rejection"]', title: "Filter lab", go: "/rejection",
          body: "Build a filter by answering plain-language questions. A tree shows what each step would throw away, and sweeps show where to set the best thresholds. Saved filters can run in the vetter, or every night as a job." },
        { el: '.pages a[href="/sky"]', title: "Sky map", go: "/sky",
          body: "Visualize objects on the sky, in equatorial, galactic or ecliptic coordinates. See how cuts on the sky change what kind of objects are rejected; helpful for building filters." },
        { el: '.pages a[href="/similar"]', title: "Similar", go: "/similar",
          body: "A PCA map of objects by their light-curve features, and the k-nearest neighbors of any object. Use it to see what a class tends to look like, or to find more objects like one you've just labeled." },
        { el: '.pages a[href="/compare"]', title: "Compare", go: "/compare",
          body: "Classifiers won't always be right, and neither will any one labeler. Seeing where labelers and brokers disagree, and on which classes, shows where automatic classification falls short and why human vetting is needed." },
        { el: '.pages a[href="/watchlist"]', title: "Watchlist", go: "/watchlist",
          body: "When an object needs more detections before you can tell what it is, flag it “watch for more data” while vetting. It comes back to your queue when new alerts arrive." },
        { el: "#daily", title: "Daily report", go: "/daily",
          body: "You can set what is in your daily report, such as a summary of last night's filtered runs, or a recheck of your watchlist for new alerts. Set it up under the Jobs tab." },
        { el: card("#tiles"), title: "Progress",
          body: "How many objects you and others have labeled, broken down by class. The links download your transient candidates as CSV or tab-separated TXT." },
        { el: card("#cv-hero"), title: "Coverage",
          body: "Which nights have been sampled and labeled by you and others. A bigger circle is a night with more new objects, a darker one has more of them vetted, and gold means all of them. Toggle between LSST and ZTF. An object appears on the calendar only on the night of its first alert." },
        { el: ".help-btn", title: "Help is always here :)",
          body: "Open Help on any page to take that page's tour, start this one again, or browse example alerts: what supernovae, AGN, variable stars and bogus detections look like here, with links to explore more like them in Similar." },
      ],
    },
    "/vet": {
      name: "Vetter tour",
      steps: [
        { title: "The vetter",
          body: "One object at a time: look at it, decide what it is, commit a label, and go on to the next. The top bar chooses which objects you get; the cards show the object; the bar at the bottom is where you label it." },
        { el: "#haystack", title: "Your haystack",
          body: "The objects waiting in your queue; it shrinks as you vet. Each object's alerts, postage stamps and crossmatches are fetched when it comes up (the next few ahead of time) and cached on this server, so going back to one is quick." },
        { el: "#mode", title: "Where objects come from",
          body: "Random: objects sampled from ANTARES, as drawn. Filtered: a whole night run through a filter saved in the filter lab, so you only see what passes. List: the objects of a list you loaded." },
        { el: () => document.querySelector("#fill")?.closest(".group"), title: "Filling the queue",
          body: "Sample random LSST or ZTF objects, or objects from a given night. In Filtered mode this button runs a whole night through the filter instead." },
        { el: "#load-list", title: "Load a list",
          body: "Paste alert IDs, diaObjectIds, ANTARES loci or coordinates to vet exactly those objects. You can also build a list of every LSST object that ANTARES matched to a TNS object, which is a quick way to see classified examples." },
        { el: "header .filterbar", title: "Filters and order",
          body: "Narrow which objects come up by number of detections and alert dates. “Next up” sets the order: oldest first, or by how the object's nearest labeled neighbors were labeled." },
        { el: "#blind", title: "Blind mode",
          body: "With blind mode on, broker classifications, TNS types and neighbors' labels stay hidden until you commit a first label, so your label is your own judgment. Afterwards everything is revealed and you can commit a revision. Compare shows how often the two differ." },
        { el: "#sources-open", title: "Sources",
          body: "Switch outside sources (YSE PZ, archival light curves, brokers, crossmatch catalogs) on or off for yourself. A slow or unreachable source you switch off stops holding up your objects." },
        { el: "#tools-toggle", title: "Hide the toolbar",
          body: "Once your queue is set up, hide all of this to leave more room for the object." },
        { el: ".obj-card", title: "The alert",
          body: "Its name and position, links to other services, a TNS banner when it's a known transient (if you're in blind mode, this only appears after you commit), and the postage stamps." },
        { el: ".field-card", title: "Field",
          body: "The surrounding sky from Legacy Survey and Aladin. Click near a galaxy to pick it as the host; the numbers rank candidates by directional light radius (DLR). Scroll to zoom." },
        { el: card("#lc"), title: "Light curve",
          body: "Click a point to see its cutouts. Switch between science magnitude, difference flux and difference magnitude. Open symbols are forced photometry; down triangles are non-detections. The detection-offset plot beside it shows whether detections land in the same place, which helps catch artifacts and moving objects." },
        { el: card("#xmatch"), title: "Independent crossmatch",
          body: "Catalog sources near the object, fetched by DOZYNKI itself and not taken from a broker. Change the radius, or check SkyBoT for known asteroids." },
        { el: "#opinions-card", title: "Classifiers & context",
          body: "ALeRCE, Fink, Lasair's Sherlock, ANTARES tags, YSE PZ and how the object's nearest labeled neighbors were labeled. In blind mode this stays hidden until you commit." },
        { el: "#classes", title: "Label it",
          body: "Choose a class. Some classes have subclasses on the row below. Each button shows its keyboard key, so you can label without the mouse." },
        { el: "#flags", title: "Flags",
          body: "Extra notes on the object. “Watch for more data” adds it to the Watchlist and brings it back to your queue when new alerts arrive." },
        { el: () => document.querySelector("#commit")?.closest(".row"), title: "Commit",
          body: "Set how confident you are, pick the host or mark it hostless, add notes, then commit. Keyboard: Enter commits, n is next, s skips, p goes back, h marks hostless. Each label is saved in DOZYNKI's SQLite database with the time you committed it; a revision is saved as a new label, so the first one is kept." },
        { el: "#phase", title: "Where you are",
          body: "Shows whether this is the blind pass, revealed and ready for a revision, or a follow-up of an object back from your watchlist with new detections." },
        { title: "That's the Vetter!",
          body: "If you want to check out examples of what each kind of source (transient, AGN, star, asteroid, etc.) might look like, go to Help \u2192 Example alerts." },
      ],
    },
    "/rejection": {
      name: "Filter lab tour",
      steps: [
        { title: "The filter lab",
          body: "A filter is a list of rejection rules to help trim down the haystack. Here you build one and see which objects would be thrown away based on your choices. Saved filters can run whole nights in the vetter's Filtered mode, be shared with others, and be applied to run regularly under the Jobs tab." },
        { el: "#targets", title: "What you want to keep",
          body: "The classes you want the filter to keep are its targets. Track how many targets survive and how much of everything else is rejected. “incl. could-also-be” also counts an object whose could-also-be class is a target." },
        { el: "#truth", title: "Which label counts",
          body: "First blind: each object's first label, made before brokers were shown.\nLatest: its most recent label, which may have been revised after seeing them." },
        { el: "#population", title: POP_TITLE, body: POP },
        { el: "#wiz-start", title: "Build a filter with questions",
          body: "Answer questions like “Drop objects sitting on a Gaia star?” or “How many detections (LSST + ZTF) do you need?”. Your answers will set thresholds." },
        { el: "#saved", title: "Saved filters",
          body: "Filters saved by anyone on this server. Load one to see how it does, tweak the thresholds, or run it on a night from the vetter." },
        { el: "#pipe", title: "The pipeline",
          body: "The rules in order. Tick a rule to turn it on, and edit its thresholds in place. A broker tag means the rule reads broker output; a labels tag means it reads the filter owner's labels. Save, load or reset it from the buttons at the top." },
        { el: card("#tree"), title: "Decision tree",
          body: "Where the objects go: each falls out at the first rule that rejects it. The bars split each box into targets and everything else; the redder a rejected box, the more of what reaches it that step throws away. Click a box to list its objects." },
        { el: card("#metrics"), title: "Metrics",
          body: "Each metric with its definition, without the filter and with it. The 95% interval is how far off each value could be, given that it was measured on only n labeled objects; with few objects the intervals are wide, so check them before trusting a small difference." },
        { el: card("#by-class"), title: "Kept objects by class",
          body: "What survives the filter, broken down by labeled class." },
        { el: card("#sweep"), title: "Threshold sweep",
          body: "Pick a threshold and a range: the chart shows how the metrics change across it. Click a point to set the threshold to that value." },
        { el: card("#steps"), title: "Per step",
          body: "What each rule does on its own: red bars are the share of targets it loses, green bars the share of everything else it rejects. A good rule has a long green bar and a short red one. The last columns show what the pipeline would be without it." },
      ],
    },
    "/sky": {
      name: "Sky map tour",
      steps: [
        { title: "The sky map",
          body: "Where objects are on the sky, by class. Asteroids gather near the ecliptic and stars toward the Galactic plane, so latitude cuts can be simple, effective filters." },
        { el: "header .filterbar", title: "What to show",
          body: "Choose which classes to plot, whether to add unlabeled objects as gray dots (showing where the sample has looked), which label counts, and which objects." },
        { el: "#frame", title: "Coordinates",
          body: "Equatorial, Galactic or ecliptic coordinates. The Galactic plane and ecliptic are drawn as solid lines in every frame." },
        { el: "#pipe-mode", title: "The filter lab's pipeline",
          body: "Overlay the filter set in the filter lab: fade what it rejects, or color each object by the rule that rejects it." },
        { el: "#map", title: "The map",
          body: "Hover a point for details; click one to open it in the vetter." },
        { el: card("#cut-b"), title: "Latitude cuts",
          body: "Drag to reject objects closer than this to the Galactic plane or the ecliptic. The table shows the fraction of each class rejected, with 95% intervals: a good cut removes a lot of what you don't want and little of what you keep." },
        { el: card("#hist-b"), title: "Class mix by latitude",
          body: "How the classes are spread with distance from the Galactic plane (and, beside it, the ecliptic), as counts or fractions." },
      ],
    },
    "/similar": {
      name: "Similar tour",
      steps: [
        { title: "Similar objects",
          body: "Objects placed by their features: by default light-curve shape, Rubin pipeline measurements and catalog context. No model is trained and nothing is fit to labels, so neighbors are similar in what was measured, whatever anyone labeled them." },
        { el: "header .filterbar", title: "What to show",
          body: "Which classes to plot, whether to add unlabeled objects, which label counts, and the coloring: by label, or by the TNS type of objects matched to TNS." },
        { el: "#groups", title: "Features",
          body: "Groups of features that make up each object's vector; archival history, sky position and broker scores can be added. Turn a group off to see how the map and neighbors change without it." },
        { el: "#pick", title: "Single features",
          body: "Open this to switch individual features on or off within the groups that are on." },
        { el: card("#map"), title: "Feature map",
          body: "The objects projected onto their two main axes of variation (principal components); nearby points have similar features. The bars below the map show what each axis is made of. Click a point, or find an object by ID, to list its nearest neighbors." },
        { el: card("#tiles"), title: "Nearest neighbors",
          body: "The closest objects with their cutouts and labels, and the features they differ on most. Search among labeled objects only or all objects, and choose how many to show." },
        { el: card("#compare-table"), title: "Feature comparison",
          body: "The raw feature values of the object and its neighbors side by side; — means missing." },
        { title: "Explore from examples",
          body: "Help → Example alerts has a typical supernova, AGN, variable star and bogus detection, among others. “More like this” on any of them opens it here with its neighbors." },
      ],
    },
    "/compare": {
      name: "Compare tour",
      steps: [
        { title: "Compare",
          body: "How well two sources of classification agree: two labelers, your blind and revealed labels, or a labeler and the ALeRCE or Fink classifiers." },
        { el: () => document.querySelector("#ref")?.closest(".filterbar"), title: "What to compare",
          body: "The reference sets the matrix rows and the compared source sets the columns. ⇄ swaps them." },
        { el: "#view", title: "Which classes",
          body: "Every class, or coarser questions: real or not, transient or not, or transient subclasses among objects both call transient." },
        { el: "#norm", title: "Shading",
          body: "Shade each cell by its share of the row (how the reference's classes were classified), of the column, or by raw count." },
        { el: "#min-prob", title: "Broker confidence",
          body: "Leave out objects whose ALeRCE or Fink top class is less probable than this, to see how the brokers do when they are confident." },
        { el: card("#matrix"), title: "Confusion matrix",
          body: "Agreement on the diagonal; outlined cells also count as agreement. Click a cell to list its objects below." },
        { el: card("#metrics"), title: "Agreement",
          body: "Overall and per-class agreement, with 95% intervals and the counts behind them." },
        { el: card("#summary"), title: "Every source against the reference",
          body: "A row per source, compared with the reference. Click a row to make it the compared source." },
        { el: card("#cell"), title: "Disagreements",
          body: "The objects in the cell you clicked, or every disagreement. Open one in the vetter to look again." },
      ],
    },
    "/watchlist": {
      name: "Watchlist tour",
      steps: [
        { title: "The watchlist",
          body: "Objects you labeled with “Watch for more data”: worth a second look once they have more detections." },
        { el: "#range", title: "When you flagged them",
          body: "Since last night, the past week, everything, or since a date you choose." },
        { el: "#recheck", title: "Recheck for new alerts",
          body: "Ask ANTARES for new detections of every watched object. Objects with new alerts go back into your vetter queue for a follow-up label." },
        { el: ".watch-filters", title: "Narrow the list",
          body: "Show only objects with a range of detections, latest magnitude or declination (for example, what a given telescope can reach)." },
        { el: "#list", title: "The list",
          body: "Click a heading to sort. Select rows to download only those. Open an object to give it a follow-up label; relabel it without the watch flag and it leaves the list." },
        { el: "#csv", title: "Download CSV or TXT",
          body: "The selected rows, or every row shown, for follow-up planning. TXT is the same table, tab-separated." },
      ],
    },
    "/daily": {
      name: "Jobs tour",
      steps: [
        { title: "Daily reports",
          body: "Jobs that run each morning on the night that just ended: whole nights through saved filters, a watchlist recheck, and new ALeRCE supernova candidates added to a list. The report says how many objects are new to vet, and the Jobs tab shows a badge until you've read it." },
        { el: () => { const e = document.querySelector("#err"); return e?.textContent.trim() ? e : null; }, title: "Not available yet",
          body: "This says why reports aren't shown. As a guest, make a profile first (the link at the top right): reports, schedules and jobs belong to a profile." },
        { el: "#reports", title: "Reports",
          body: "Each night's report: what each job found and anything that failed." },
        { el: () => document.querySelector("#run-now")?.closest(".daily-controls"), title: "Run now",
          body: "Run the jobs for any night right away, in the background, without waiting for the schedule." },
        { el: "#schedule", title: "Schedule and delivery",
          body: "Run every day at a set time, and post the report to Slack through your own channel's webhook." },
        { el: () => document.querySelector("#add-job")?.closest(".daily-settings"), title: "Jobs",
          body: "The jobs that make up the report. Add one to run a saved filter on each night, recheck the watchlist, or collect new ALeRCE supernova candidates." },
      ],
    },
  };

  // ---- overlay ----
  let tour = null, steps = [], i = 0, ui = null;

  const resolve = (step) => (typeof step.el === "function" ? step.el() : step.el ? document.querySelector(step.el) : null);
  const visible = (el) => !!el && el.getClientRects().length > 0 && !el.closest("[hidden]");
  const usable = (step) => !step.el || visible(resolve(step));

  function build() {
    const block = document.createElement("div");
    block.className = "tour-block";
    const hole = document.createElement("div");
    hole.className = "tour-hole";
    const pop = document.createElement("div");
    pop.className = "tour-pop";
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-modal", "true");
    pop.setAttribute("aria-labelledby", "tour-title");
    pop.innerHTML = `<button type="button" class="tour-x" aria-label="Close the tour" title="Close (Esc)">×</button>
      <h3 id="tour-title"></h3><p class="tour-body"></p>
      <div class="tour-foot"><span class="tour-count muted"></span><span class="tour-btns">
        <button type="button" class="tour-back">Back</button>
        <button type="button" class="tour-go"></button>
        <button type="button" class="tour-next primary"></button></span></div>`;
    pop.querySelector(".tour-x").onclick = end;
    pop.querySelector(".tour-back").onclick = () => move(-1);
    pop.querySelector(".tour-next").onclick = () => move(1);
    pop.querySelector(".tour-go").onclick = () => goTo(steps[i].go);
    document.body.append(block, hole, pop);
    return { block, hole, pop };
  }

  function start(path = location.pathname) {
    const t = TOURS[path];
    if (!t) return;
    end();
    store.set(SEEN_KEY, "1");
    dismissPrompt();
    tour = t;
    steps = t.steps.filter(usable);
    i = 0;
    ui = build();
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    show();
  }

  function end() {
    if (!ui) return;
    ui.block.remove(); ui.hole.remove(); ui.pop.remove();
    ui = null; tour = null;
    window.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", place);
    window.removeEventListener("scroll", place, true);
    document.querySelector(".help-btn")?.focus();
  }

  // Step forward or back, past steps whose element has gone since the tour started.
  function move(d) {
    let j = i + d;
    while (j >= 0 && j < steps.length && !usable(steps[j])) j += d;
    if (j < 0) return;
    if (j >= steps.length) return end();
    i = j;
    show();
  }

  function show() {
    const step = steps[i];
    const { pop } = ui;
    pop.querySelector("#tour-title").textContent = step.title;
    pop.querySelector(".tour-body").textContent = step.body;
    pop.querySelector(".tour-count").textContent = `${i + 1} of ${steps.length}`;
    pop.querySelector(".tour-back").disabled = i === 0;
    pop.querySelector(".tour-next").textContent = i === steps.length - 1 ? "Done" : "Next";
    const go = pop.querySelector(".tour-go");
    go.hidden = !step.go;
    if (step.go) go.textContent = `${TOURS[step.go] ? "Tour" : "Open"} ${pageName(step.go)} →`;
    const el = step.el && resolve(step);
    if (el && !el.closest("header")) {  // the header is sticky, so its own parts are always in view
      // center the element in the space below the header, or, if it's too tall for that, put its top just below it
      const hb = headerBottom(el), r = el.getBoundingClientRect(), room = window.innerHeight - hb;
      window.scrollBy(0, r.height > room * 0.7 ? r.top - hb - 12 : r.top - hb - (room - r.height) / 2);
    }
    place();
    pop.querySelector(".tour-next").focus({ preventScroll: true });
  }

  // Where the sticky header ends: page content scrolled under it is hidden, so the highlight stops there.
  // 0 for the header's own parts.
  function headerBottom(el) {
    const h = document.querySelector("body > header");
    return !h || el.closest("header") ? 0 : Math.max(0, h.getBoundingClientRect().bottom);
  }

  // Put the highlight over the step's element and the popover beside it, inside the viewport.
  function place() {
    if (!ui) return;
    const { block, hole, pop } = ui;
    const el = steps[i].el && resolve(steps[i]);
    const vw = document.documentElement.clientWidth, vh = window.innerHeight, pad = 6, gap = 10, m = 12;
    const pw = pop.offsetWidth, ph = pop.offsetHeight;
    if (!el) {
      hole.hidden = true;
      block.classList.add("dim");
      pop.style.left = `${Math.max(m, (vw - pw) / 2)}px`;
      pop.style.top = `${Math.max(m, (vh - ph) / 2)}px`;
      return;
    }
    hole.hidden = false;
    block.classList.remove("dim");
    const r = el.getBoundingClientRect();
    const top = Math.max(headerBottom(el), r.top - pad), left = Math.max(0, r.left - pad);
    const bottom = Math.min(vh, r.bottom + pad), right = Math.min(vw, r.right + pad);
    Object.assign(hole.style, { top: `${top}px`, left: `${left}px`, width: `${right - left}px`, height: `${bottom - top}px` });
    let y;
    if (bottom + gap + ph <= vh - m) y = bottom + gap;            // below
    else if (top - gap - ph >= m) y = top - gap - ph;             // above
    else y = Math.min(vh - ph - m, Math.max(m, bottom - ph - m)); // over the element's lower end
    const x = Math.min(vw - pw - m, Math.max(m, left));
    pop.style.left = `${x}px`;
    pop.style.top = `${Math.max(m, y)}px`;
  }

  // While a tour is open, keys belong to it: the vetter's shortcuts (Enter commits, n, s, ...) don't fire.
  function onKey(e) {
    if (!ui) return;
    e.stopPropagation();
    if (e.key === "Escape") { e.preventDefault(); end(); }
    else if (e.key === "ArrowRight") { e.preventDefault(); move(1); }
    else if (e.key === "ArrowLeft") { e.preventDefault(); move(-1); }
    else if (e.key === "Tab") {  // keep focus in the popover
      const f = [...ui.pop.querySelectorAll("button:not([hidden]):not(:disabled)")];
      const k = f.indexOf(document.activeElement);
      e.preventDefault();
      f[(k + (e.shiftKey ? -1 : 1) + f.length) % f.length]?.focus();
    }
  }

  const pageName = (path) => document.querySelector(`nav.tabs a[href="${path}"]`)?.textContent.replace(/\d+$/, "").trim() || path;

  // Open another page and start its tour there, if it has one.
  function goTo(path) {
    if (TOURS[path]) store.set(PENDING_KEY, path);
    location.href = path;
  }

  // ---- Help menu ----
  const LINKS = [
    ["GitHub", "https://github.com/jkarcheski/dozynki", "DOZYNKI's source code, and where to report problems"],
    ["Contact", "mailto:jkarches@ucsc.edu?subject=DOZYNKI", "Email the developer"],
  ];
  const btn = document.querySelector(".help-btn");
  let menu = null;

  function closeMenu() {
    menu?.remove();
    menu = null;
    btn?.setAttribute("aria-expanded", "false");
  }

  function openMenu() {
    const here = location.pathname;
    const items = [];
    if (TOURS[here] && here !== "/") items.push([`Tour this page`, () => start(here)]);
    items.push([TOURS["/"].name, () => (here === "/" ? start("/") : goTo("/"))]);
    items.push(["Example alerts", () => Gallery.open()]);
    for (const [path, t] of Object.entries(TOURS))
      if (path !== "/" && path !== here) items.push([`${pageName(path)} tour`, () => goTo(path)]);
    menu = document.createElement("div");
    menu.className = "help-menu";
    menu.setAttribute("role", "menu");
    for (const [label, fn] of items) {
      const b = document.createElement("button");
      b.type = "button";
      b.setAttribute("role", "menuitem");
      b.textContent = label;
      b.onclick = () => { closeMenu(); fn(); };
      menu.append(b);
    }
    if (!TOURS[here]) {
      const note = document.createElement("div");
      note.className = "muted";
      note.textContent = "This page has no tour yet.";
      menu.append(note);
    }
    const links = document.createElement("div");
    links.className = "help-links";
    for (const [label, href, title] of LINKS) {
      const a = document.createElement("a");
      a.setAttribute("role", "menuitem");
      a.href = href;
      a.title = title;
      a.textContent = label;
      if (href.startsWith("http")) { a.target = "_blank"; a.rel = "noopener"; }
      a.onclick = closeMenu;
      links.append(a);
    }
    menu.append(links);
    btn.parentElement.append(menu);
    btn.setAttribute("aria-expanded", "true");
    menu.querySelector("button")?.focus();
  }

  // The header keeps room on the right for Help and the profile link (style.css): as much as they take, no more.
  const corner = btn?.parentElement;
  if (corner && window.ResizeObserver)
    new ResizeObserver(() => corner.parentElement.style.setProperty("--corner", `${Math.ceil(corner.offsetWidth)}px`)).observe(corner);

  if (btn) {
    btn.onclick = (e) => { e.stopPropagation(); menu ? closeMenu() : openMenu(); };
    document.addEventListener("click", (e) => { if (menu && !menu.contains(e.target)) closeMenu(); });
    document.addEventListener("keydown", (e) => { if (menu && e.key === "Escape") { closeMenu(); btn.focus(); } });
  }

  // ---- first visit ----
  let prompt = null;

  function dismissPrompt() {
    prompt?.remove();
    prompt = null;
  }

  function offer() {
    prompt = document.createElement("div");
    prompt.className = "tour-offer";
    prompt.setAttribute("role", "status");
    prompt.innerHTML = `<b>New to DOZYNKI?</b> A short tour shows what each page is for.
      <div class="tour-btns"><button type="button" class="no">No thanks</button><button type="button" class="primary yes">Take the tour</button></div>`;
    prompt.querySelector(".yes").onclick = () => start("/");
    prompt.querySelector(".no").onclick = () => { store.set(SEEN_KEY, "1"); dismissPrompt(); };
    document.body.append(prompt);
  }

  // Pages fill in their cards after loading, so wait a moment before measuring them.
  window.addEventListener("load", () => setTimeout(() => {
    const pending = store.get(PENDING_KEY);
    if (pending) {
      store.del(PENDING_KEY);
      if (pending === location.pathname) return start(pending);
    }
    if (location.pathname === "/" && !store.get(SEEN_KEY)) offer();
  }, 400));

  return { start, end, TOURS };
})();

// Example alerts (Help menu): what each kind of source looks like, from /api/examples (examples.py; the picks are
// in examples.json). Each card has the cutouts, the LSST difference-flux light curve, and links to the vetter and
// to Similar's nearest neighbors.
const Gallery = (() => {
  const BAND_COLORS = { u: "#7b3fc4", g: "#2a9d4b", r: "#d1352b", i: "#e08a1e", z: "#8a5a2b", y: "#555" };
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  let dialog = null;

  // A small difference-flux light curve: days since the first detection across, flux up, zero dashed.
  function curve(points) {
    if (!points.length) return `<div class="ex-nolc muted">no LSST detections cached</div>`;
    const W = 240, H = 90, P = 6;
    const t0 = Math.min(...points.map((p) => p[0])), t1 = Math.max(...points.map((p) => p[0]));
    const fs = points.map((p) => p[1]);
    const lo = Math.min(0, ...fs), hi = Math.max(0, ...fs);
    const x = (t) => P + (t1 > t0 ? (t - t0) / (t1 - t0) : 0.5) * (W - 2 * P);
    const y = (f) => H - P - (hi > lo ? (f - lo) / (hi - lo) : 0.5) * (H - 2 * P);
    const dots = points.map(([t, f, b]) => `<circle cx="${x(t).toFixed(1)}" cy="${y(f).toFixed(1)}" r="2" fill="${BAND_COLORS[b] || "#888"}"/>`).join("");
    const bands = [...new Set(points.map((p) => p[2]))].filter((b) => BAND_COLORS[b]);
    const span = t1 - t0;
    return `<svg class="ex-lc" viewBox="0 0 ${W} ${H}" role="img" aria-label="Difference flux over ${Math.round(span)} days, ${points.length} detections">
        <line x1="${P}" x2="${W - P}" y1="${y(0)}" y2="${y(0)}" class="zero"/>${dots}</svg>
      <div class="ex-lc-cap muted">${points.length} detection${points.length === 1 ? "" : "s"} over ${span < 1 ? "under a day" : `${Math.round(span)} days`} \u00b7
        ${bands.map((b) => `<span style="color:${BAND_COLORS[b]}">${b}</span>`).join(" ")} \u00b7 difference flux</div>`;
  }

  function example(e) {
    const th = e.thumbs || {};
    const img = (k) => (th[k] ? `<figure><img src="${esc(th[k])}" alt="${k} cutout" loading="lazy"><figcaption>${k}</figcaption></figure>`
      : `<figure><div class="noimg">no ${k}</div><figcaption>${k}</figcaption></figure>`);
    const id = encodeURIComponent(e.object_id);
    const tns = e.tns ? `<span class="ex-tns">${esc(e.tns.name)} \u00b7 ${esc(e.tns.type)}</span>` : "";
    return `<div class="ex-card">
      <div class="ex-cuts">${img("template")}${img("science")}${img("difference")}</div>
      ${curve(e.curve || [])}
      <div class="ex-id">${tns}<span class="muted">${esc(e.object_id)}</span></div>
      <div class="ex-links"><a href="/vet?find=${id}">Open in vetter</a>
        <a href="/similar?object=${id}">More like this in Similar \u2192</a></div></div>`;
  }

  function kind(k) {
    return `<section class="ex-kind" id="ex-${esc(k.key)}">
      <h3>${esc(k.title)}</h3>
      ${k.note ? `<p>${esc(k.note)}</p>` : ""}
      ${k.examples.length ? `<p class="muted ex-src">Chosen because: ${esc(k.source)}.</p><div class="ex-cards">${k.examples.map(example).join("")}</div>`
        : `<p class="muted">No example picked yet.</p>`}</section>`;
  }

  async function open() {
    if (!dialog) {
      dialog = document.createElement("dialog");
      dialog.className = "ex-dialog";
      dialog.setAttribute("aria-labelledby", "ex-title");
      dialog.innerHTML = `<div class="ex-head"><h2 id="ex-title">Example alerts</h2>
        <button type="button" class="tour-x" aria-label="Close" title="Close (Esc)">\u00d7</button></div>
        <div class="ex-body"><p class="muted">Loading\u2026</p></div>`;
      dialog.querySelector(".tour-x").onclick = () => dialog.close();
      dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });  // the backdrop
      dialog.addEventListener("keydown", (e) => e.stopPropagation());  // keep the vetter's shortcuts out of it
      document.body.append(dialog);
    }
    dialog.showModal();
    const body = dialog.querySelector(".ex-body");
    let kinds;
    try {
      const r = await fetch("/api/examples");
      if (!r.ok) throw new Error(r.statusText);
      kinds = await r.json();
    } catch (e) {
      body.innerHTML = `<p class="err">Could not load the examples: ${esc(e.message)}</p>`;
      return;
    }
    body.innerHTML = `<p>What different kinds of sources tend to look like in LSST alerts. Each example was chosen by
        something other than a DOZYNKI label: a TNS spectroscopic type, a catalog match, or LSST's own scores. They are
        clear cases; real alerts are often less tidy.
        To see more objects like one, open it in <b>Similar</b>, which finds its nearest neighbors by light-curve features.</p>
      <nav class="ex-jump">${kinds.map((k) => `<a href="#ex-${esc(k.key)}">${esc(k.title)}</a>`).join("")}</nav>
      ${kinds.map(kind).join("")}`;
    body.querySelectorAll(".ex-jump a").forEach((a) => (a.onclick = (e) => {
      e.preventDefault();
      body.querySelector(a.getAttribute("href"))?.scrollIntoView({ block: "start" });
    }));
  }

  return { open };
})();
