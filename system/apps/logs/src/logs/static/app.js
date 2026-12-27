// Logs: every line in the workspace, newest first, exactly as written. One bar for plain text
// search (Enter) and questions (Cmd+Enter / Ask); quick filters with counts; a chart you drag
// across to zoom. Every narrowing shows as a chip, and all chips combine.

const $ = (id) => document.getElementById(id);
const PROBLEM = new Set(["WARN", "WARNING", "ERROR", "CRITICAL", "CRIT", "FATAL", "W", "E"]);
const ERRORISH = new Set(["ERROR", "CRITICAL", "CRIT", "FATAL", "E"]);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

async function post(path, body) {
  const res = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}
async function get(path) {
  const res = await fetch(path);
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || res.statusText);
  return data;
}

// ---- time formatting (the reader's own time zone) ----
const fmt = (opts) => new Intl.DateTimeFormat(undefined, opts);
const timeF = fmt({ hour: "numeric", minute: "2-digit", second: "2-digit" });
const dayF = fmt({ weekday: "short", month: "short", day: "numeric" });
const shortF = fmt({ weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
const fullF = fmt({ dateStyle: "medium", timeStyle: "long" });
const hourF = fmt({ weekday: "short", hour: "numeric" });
const minF = fmt({ hour: "numeric", minute: "2-digit" });

function rangeLabel(since, until) {
  const a = new Date(since), b = new Date(until);
  const sameDay = a.toDateString() === new Date(b - 1).toDateString();
  return sameDay ? `${dayF.format(a)}, ${minF.format(a)} – ${minF.format(b)}` : `${shortF.format(a)} – ${shortF.format(b)}`;
}

// ---- state ----
const SHOW_KINDS = [
  ["problem", "Errors and warnings"],
  ["change", "Changes by people and agents"],
  ["activity", "Other things people and agents did"],
  ["none", "Lines with no severity"],
  ["info", "Info lines"],
  ["debug", "Debug lines"],
  ["ping", "Status pings"],
];
const DEFAULT_SHOW = ["problem", "change", "activity", "none"];
const state = {
  date: null,          // {since, until, label} or null
  zoomStack: [],       // previous date windows, for zooming back out
  actors: [],          // [{id, name, kind}]
  sources: [],         // [{name, label}]
  show: [...DEFAULT_SHOW],
  texts: [],           // plain text searches
  questions: [],       // [{question, filter, readback, unsure, dropped}]
};
let meta = null;
let everyone = null;  // every person, agent, routine and app in the timeline, fetched once
const showingAll = () => SHOW_KINDS.every(([k]) => state.show.includes(k));
const showIsDefault = () => state.show.length === DEFAULT_SHOW.length && DEFAULT_SHOW.every((k) => state.show.includes(k));

function quickFilter(skip) {
  return {
    since: skip === "date" ? null : state.date?.since || null, until: skip === "date" ? null : state.date?.until || null,
    actor_ids: state.actors.map((a) => a.id), sources: state.sources.map((s) => s.name),
    show: showingAll() ? [] : state.show,
  };
}
function filters(skip) {
  return [quickFilter(skip), ...state.texts.map((t) => ({ text: t })), ...state.questions.map((q) => q.filter)];
}

// ---- tokens in the search bar ----
function token(label, { cls = "", title, onremove, onclick } = {}) {
  const t = el("span", { class: `tok ${cls}`, title, onclick }, el("span", { class: "tok-label" }, label));
  const x = el("button", { class: "x", type: "button", title: "Remove" }, "×");
  x.addEventListener("click", (ev) => { ev.stopPropagation(); onremove(); });
  t.append(x);
  return t;
}

function renderTokens() {
  const tokens = [];
  if (state.date) tokens.push(token(state.date.label, { onclick: () => openPanel("when"), onremove: () => { state.date = null; state.zoomStack = []; refresh(); } }));
  state.actors.forEach((a) => tokens.push(token(a.name, { onclick: () => openPanel("who"), onremove: () => { state.actors = state.actors.filter((x) => x.id !== a.id); refresh(); } })));
  state.sources.forEach((s) => tokens.push(token(s.label, { onclick: () => openPanel("app"), onremove: () => { state.sources = state.sources.filter((x) => x.name !== s.name); refresh(); } })));
  state.texts.forEach((t, i) => tokens.push(token(`“${t}”`, { cls: "t", title: "Lines containing this text", onremove: () => { state.texts.splice(i, 1); refresh(); } })));
  state.questions.forEach((q, i) => tokens.push(token(`✦ ${q.readback}`, { cls: "q", title: `Asked: “${q.question}”\n${q.readback}`, onremove: () => { state.questions.splice(i, 1); refresh(); } })));
  $("tokens").replaceChildren(...tokens);
  $("search-input").placeholder = tokens.length ? "Add text or a question" : "Search text, or ask a question";
}

// The quiet line under the bar: what the Show settings hide, and a one-click way to show it all.
async function renderQuietLine() {
  const box = $("quiet");
  if (showingAll()) {
    box.replaceChildren("Showing every line · ", el("button", { class: "link", type: "button", onclick: () => { state.show = [...DEFAULT_SHOW]; refresh(); } }, "hide quiet lines"));
    return;
  }
  const hiddenNames = SHOW_KINDS.filter(([k]) => !state.show.includes(k)).map(([, n]) => n.replace(/ lines$/, "").toLowerCase());
  const [shown, all] = await Promise.all([
    post("/api/query", { filters: filters(), limit: 1 }),
    post("/api/query", { filters: [{ ...quickFilter(), show: [] }, ...filters().slice(1)], limit: 1 }),
  ]);
  const hidden = all.total - shown.total;
  if (hidden === 0) {
    box.replaceChildren(`Not showing ${hiddenNames.join(", ")}; none of them match right now · `,
      el("button", { class: "link", type: "button", onclick: () => openPanel("show") }, "change"));
    return;
  }
  box.replaceChildren(
    `Hiding ${hidden.toLocaleString()} ${showIsDefault() ? "quiet " : ""}line${hidden === 1 ? "" : "s"} (${hiddenNames.join(", ")}) · `,
    el("button", { class: "link", type: "button", onclick: () => { state.show = SHOW_KINDS.map(([k]) => k); refresh(); } }, "show all"),
    " · ",
    el("button", { class: "link", type: "button", onclick: () => openPanel("show") }, "change"),
  );
}

// ---- the Filters panel ----
let panelSection = null;
document.addEventListener("mousedown", (ev) => {
  const panel = $("panel");
  if (!panel.hidden && !panel.contains(ev.target) && !ev.target.closest("#filters-button") && !ev.target.closest(".tok")) closePanel();
  if (!$("search-menu").hidden && !$("search-menu").contains(ev.target) && !$("search-form").contains(ev.target)) $("search-menu").hidden = true;
});
function closePanel() { $("panel").hidden = true; panelSection = null; $("filters-button").classList.remove("on"); }

function navValue(section) {
  if (section === "when") return state.date ? state.date.label : "any";
  if (section === "who") return state.actors.length ? (state.actors.length === 1 ? state.actors[0].name : `${state.actors.length} picked`) : "anyone";
  if (section === "app") return state.sources.length ? (state.sources.length === 1 ? state.sources[0].label : `${state.sources.length} picked`) : "any";
  return showingAll() ? "everything" : showIsDefault() ? "important" : "custom";
}

function openPanel(section = "when") {
  panelSection = section;
  $("search-menu").hidden = true;
  $("filters-button").classList.add("on");
  const panel = $("panel");
  panel.hidden = false;
  const nav = el("nav", {}, ...[["when", "When"], ["who", "Who"], ["app", "App"], ["show", "Show"]].map(([k, label]) =>
    el("button", { type: "button", class: k === section ? "on" : "", "data-section": k, onclick: () => openPanel(k) },
      el("span", {}, label), el("span", { class: "v" }, navValue(k)))));
  const fill = section === "when" ? whenSection() : section === "who" ? listSection("who") : section === "app" ? listSection("app") : showSection();
  panel.replaceChildren(nav, el("section", {}, ...fill));
}

function startOfDay(d) { const x = new Date(d); x.setHours(0, 0, 0, 0); return x; }
const toInput = (d) => { const p = (n) => String(n).padStart(2, "0"); return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`; };

function whenSection() {
  const end = new Date(new Date(meta.last_ts).getTime() + 1000);
  const today = startOfDay(end);
  const days = (n) => { const d = new Date(today); d.setDate(today.getDate() - n); return d; };
  const picks = [
    ["Any time", null],
    ["Today", { since: today, until: end }],
    ["Yesterday", { since: days(1), until: today }],
    ["Last 7 days", { since: days(6), until: end }],
    ["Last 30 days", { since: days(29), until: end }],
  ];
  const setRange = (label, since, until) => {
    state.date = since ? { since: since.toISOString(), until: until.toISOString(), label } : null;
    state.zoomStack = [];
    refresh();
    openPanel("when");
  };
  const from = el("input", { type: "datetime-local", value: toInput(state.date ? new Date(state.date.since) : today) });
  const to = el("input", { type: "datetime-local", value: toInput(state.date ? new Date(state.date.until) : end) });
  return [
    el("h6", {}, "QUICK PICKS"),
    el("div", { class: "pre" }, ...picks.map(([label, r]) => el("button", {
      type: "button", class: (state.date?.label === label || (!r && !state.date)) ? "on" : "",
      onclick: () => setRange(label, r?.since, r?.until),
    }, label))),
    el("h6", { class: "gap-above" }, "CUSTOM RANGE"),
    el("div", { class: "range" }, el("label", {}, "From", from), el("label", {}, "To", to),
      el("button", { type: "button", class: "go", onclick: () => {
        const a = new Date(from.value), b = new Date(to.value);
        if (!(a < b)) return;
        setRange(rangeLabel(a.toISOString(), b.toISOString()), a, b);
      } }, "Apply")),
    el("div", { class: "foot" }, "Dragging across the chart sets this too. Times are in your time zone."),
  ];
}

function listSection(kind) {
  const data = everyone;
  const search = el("input", { class: "s", placeholder: kind === "who" ? "Find a person, agent or routine" : "Find an app or service" });
  const list = el("div", {});
  const render = () => {
    const q = search.value.toLowerCase();
    if (kind === "who") {
      list.replaceChildren(...[["person", "PEOPLE"], ["agent", "AGENTS"], ["routine", "ROUTINES"]].flatMap(([k, title]) => {
        const items = data.actors.filter((a) => a.actor.kind === k && a.actor.name.toLowerCase().includes(q));
        if (!items.length) return [];
        return [el("h6", {}, title), ...items.map((a) => {
          const on = state.actors.some((x) => x.id === a.actor.id);
          return el("button", { class: `mi ${on ? "on" : ""}`, type: "button", "data-actor-id": a.actor.id, onclick: () => {
            state.actors = on ? state.actors.filter((x) => x.id !== a.actor.id) : [...state.actors, { id: a.actor.id, name: a.actor.name, kind: a.actor.kind }];
            refresh(); openPanel("who");
          } }, el("span", { class: "cb" }), avatar(a.actor), el("span", { class: "lbl" }, a.actor.name),
            a.synthetic ? el("span", { class: "made" }, "made up") : null);
        })];
      }));
    } else {
      list.replaceChildren(...data.sources.filter((s) => s.label.toLowerCase().includes(q) || s.name.includes(q)).map((s) => {
        const on = state.sources.some((x) => x.name === s.name);
        return el("button", { class: `mi ${on ? "on" : ""}`, type: "button", "data-source": s.name, onclick: () => {
          state.sources = on ? state.sources.filter((x) => x.name !== s.name) : [...state.sources, { name: s.name, label: s.label }];
          refresh(); openPanel("app");
        } }, el("span", { class: "cb" }), el("span", { class: "lbl" }, s.label),
          el("span", { class: "spell" }, s.name !== s.label.toLowerCase() ? s.name : ""));
      }));
    }
    if (!list.children.length) list.append(el("div", { class: "foot" }, "Nothing matches."));
  };
  search.addEventListener("input", render);
  render();
  setTimeout(() => search.focus(), 0);
  return [search, list, el("div", { class: "foot" }, "Pick several to see any of them. Each pick adds a token to the search bar.")];
}

function showSection() {
  return [
    el("h6", {}, "SHOW LINES THAT ARE"),
    ...SHOW_KINDS.map(([k, label]) => {
      const on = state.show.includes(k);
      return el("button", { class: `mi ${on ? "on" : ""}`, type: "button", "data-show": k, onclick: () => {
        state.show = on ? state.show.filter((x) => x !== k) : [...state.show, k];
        refresh(); openPanel("show");
      } }, el("span", { class: "cb" }), el("span", { class: "lbl" }, label));
    }),
    el("div", { class: "foot" },
      showIsDefault() ? "This is the default: “important lines”. " : el("button", { class: "link", type: "button", onclick: () => { state.show = [...DEFAULT_SHOW]; refresh(); openPanel("show"); } }, "Back to the default"),
    ),
  ];
}

// The Filters button always opens the panel on its top section, When.
$("filters-button").addEventListener("click", () => { if ($("panel").hidden) openPanel("when"); else closePanel(); });

// ---- search bar ----
const looksLikeQuestion = (s) => /\?\s*$/.test(s) || /^(what|who|when|which|why|how|show|did|list|find|tell|give)\b/i.test(s) || s.trim().split(/\s+/).length >= 6;
let searchTimer = null;
let searchSeq = 0;

function renderSearchMenu(text, count) {
  const menu = $("search-menu");
  if (!text.trim()) { menu.hidden = true; return; }
  closePanel();
  const textOpt = el("button", { class: "opt", type: "button", onclick: () => addText(text) },
    el("span", { class: "ic t" }, "⌕"), "Search for the text ", el("b", {}, `“${text}”`),
    el("span", { class: "c" }, count === null ? "· counting..." : `· ${count.toLocaleString()} line${count === 1 ? "" : "s"}`), el("span", { class: "k" }, "Enter"));
  const askOpt = el("button", { class: "opt", type: "button", onclick: () => ask(text) },
    el("span", { class: "ic a" }, "✦"), "Ask: ", el("b", {}, `“${text}”`), el("span", { class: "c" }, "· turns your words into filters"), el("span", { class: "k" }, "⌘ Enter"));
  const q = looksLikeQuestion(text);
  (q ? askOpt : textOpt).classList.add("hl");
  menu.replaceChildren(...(q ? [askOpt, textOpt] : [textOpt, askOpt]),
    el("div", { class: "hint" }, q ? "This looks like a question, so asking is listed first. Nothing runs until you choose."
      : "Text search finds lines containing what you typed. Asking lets an assistant work out what you mean."));
  menu.hidden = false;
}

$("search-input").addEventListener("input", (ev) => {
  const text = ev.target.value;
  renderSearchMenu(text, null);
  clearTimeout(searchTimer);
  if (!text.trim()) return;
  const mine = ++searchSeq;
  searchTimer = setTimeout(async () => {
    const r = await post("/api/query", { filters: [...filters(), { text }], limit: 1 });
    if (mine === searchSeq && $("search-input").value === text) renderSearchMenu(text, r.total);
  }, 250);
});
$("search-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") { $("search-menu").hidden = true; closePanel(); return; }
  if (ev.key === "Backspace" && !ev.target.value) { removeLastToken(); return; }
  if (ev.key !== "Enter") return;
  ev.preventDefault();
  const text = ev.target.value.trim();
  if (!text) return;
  if (ev.metaKey || ev.ctrlKey) ask(text); else addText(text);
});
$("search-form").addEventListener("submit", (ev) => ev.preventDefault());
$("search-form").addEventListener("click", (ev) => { if (ev.target === $("search-form") || ev.target.id === "tokens") $("search-input").focus(); });
$("ask-button").addEventListener("click", () => { const t = $("search-input").value.trim(); if (t) ask(t); else $("search-input").focus(); });

function removeLastToken() {
  if (state.questions.length) state.questions.pop();
  else if (state.texts.length) state.texts.pop();
  else if (state.sources.length) state.sources.pop();
  else if (state.actors.length) state.actors.pop();
  else if (state.date) { state.date = null; state.zoomStack = []; }
  else return;
  refresh();
}
function clearSearch() { $("search-input").value = ""; $("search-menu").hidden = true; }
function addText(text) {
  if (!state.texts.includes(text)) state.texts.push(text);
  clearSearch();
  refresh();
}
async function ask(question) {
  clearSearch();
  $("ask-button").disabled = true;
  $("readback").replaceChildren(el("span", {}, `✦ Turning “${question}” into filters...`));
  try {
    const res = await post("/api/ask", { question });
    state.questions.push({ question, filter: res.filter, readback: res.readback, unsure: res.unsure, dropped: res.dropped });
    refresh();
  } catch (err) {
    $("readback").replaceChildren(el("span", { class: "warnnote" }, String(err.message || err)));
  } finally {
    $("ask-button").disabled = false;
  }
}

// ---- chart ----


function zoomOutLink() {
  return state.zoomStack.length
    ? el("button", { class: "link", type: "button", onclick: () => { state.date = state.zoomStack.pop() || null; refresh(); } }, "← Zoom out")
    : null;
}

// The chart's legend sits under the chart's dates, right-aligned; "Zoom out" sits just above the chart after zooming in.
function renderLegend() {
  const key = (color, label, title) => el("span", { class: "legend", title }, el("span", { class: "dot", style: `background:${color}` }), label);
  $("legend").replaceChildren(
    key("var(--error)", "Problems", "Lines a program marked as a warning, error or critical"),
    key("var(--change)", "Changes", "Changes made by people and agents"),
    key("#c9c5bd", "Everything else", "All other lines the list is showing"));
}

function chartHeader() {
  const zoom = zoomOutLink();
  return zoom ? el("div", { class: "chart-head" }, zoom) : null;
}

async function renderChart() {
  const box = $("chart");
  const h = await post("/api/histogram", { filters: filters(), buckets: 96 });
  const max = Math.max(1, ...h.bins.map((b) => b.total));
  const start = new Date(h.start).getTime(), end = new Date(h.end).getTime();
  const span = end - start;
  const bars = el("div", { class: "bars" });
  for (const b of h.bins) {
    const scale = (n) => `${(n / max) * 100}%`;
    const rest = b.total - b.problems - b.changes;
    // The browser's own tooltip waits too long and can't be sped up, so the page shows its own.
    const bar = el("div", { class: "bar" },
      el("span", { class: "prob", style: `height:${scale(b.problems)}` }),
      el("span", { class: "chg", style: `height:${scale(b.changes)}` }),
      el("span", { class: "rest", style: `height:${scale(Math.max(0, rest))}` }));
    bar.dataset.tip = `${shortF.format(new Date(b.start))}: ${b.total.toLocaleString()} lines, ${b.problems} problems, ${b.changes} changes`;
    bars.append(bar);
  }
  const tick = (t) => span > 2 * 86400e3 ? dayF.format(new Date(t)) : span > 6 * 3600e3 ? hourF.format(new Date(t)) : minF.format(new Date(t));
  const axis = el("div", { class: "axis" }, ...Array.from({ length: 7 }, (_, i) => el("span", {}, tick(start + (span * i) / 6))));
  // Drag to pick a window. The drag area is the bars plus padding above and below them.
  let dragFrom = null;
  const sel = el("div", { class: "sel", hidden: true });
  const zone = el("div", { class: "drag-zone" }, bars, sel);
  const tip = $("chart-tip");
  let tipTimer = null;
  let tipBar = null;
  const hideTip = () => { clearTimeout(tipTimer); tipTimer = null; tipBar = null; tip.hidden = true; };
  const placeTip = (ev) => {
    tip.style.left = `${Math.min(ev.clientX + 12, window.innerWidth - tip.offsetWidth - 8)}px`;
    tip.style.top = `${ev.clientY + 14}px`;
  };
  zone.addEventListener("mousemove", (ev) => {
    const bar = ev.target.closest?.(".bar");
    if (!bar || dragFrom !== null) { hideTip(); return; }
    if (bar === tipBar) { if (!tip.hidden) placeTip(ev); return; }
    tipBar = bar;
    if (!tip.hidden) { tip.textContent = bar.dataset.tip; placeTip(ev); return; }
    clearTimeout(tipTimer);
    tipTimer = setTimeout(() => { tip.textContent = bar.dataset.tip; tip.hidden = false; placeTip(ev); }, 500);
  });
  zone.addEventListener("mouseleave", hideTip);
  const xToTime = (x) => { const r = bars.getBoundingClientRect(); return start + Math.min(1, Math.max(0, (x - r.left) / r.width)) * span; };
  const xToPct = (x) => { const r = bars.getBoundingClientRect(); return Math.min(100, Math.max(0, ((x - r.left) / r.width) * 100)); };
  zone.addEventListener("mousedown", (ev) => { hideTip(); dragFrom = ev.clientX; sel.hidden = false; sel.style.left = `${xToPct(ev.clientX)}%`; sel.style.width = "0"; ev.preventDefault(); });
  window.onmousemove = (ev) => {
    if (dragFrom === null) return;
    const a = xToPct(dragFrom), b = xToPct(ev.clientX);
    sel.style.left = `${Math.min(a, b)}%`; sel.style.width = `${Math.abs(b - a)}%`;
  };
  window.onmouseup = (ev) => {
    if (dragFrom === null) return;
    const a = xToTime(dragFrom), b = xToTime(ev.clientX);
    dragFrom = null;
    if (Math.abs(b - a) < span / 200) { sel.hidden = true; return; }
    const since = new Date(Math.min(a, b)).toISOString(), until = new Date(Math.max(a, b)).toISOString();
    state.zoomStack.push(state.date);
    state.date = { since, until, label: rangeLabel(since, until) };
    refresh();
  };
  box.replaceChildren(...[chartHeader(), zone, axis].filter(Boolean));
}

// ---- list ----
let listState = null;
const observer = new IntersectionObserver((items) => { if (items.some((i) => i.isIntersecting)) loadMore(); }, { root: $("results"), rootMargin: "800px" });

function avatar(actor) {
  const ini = (actor.name || "?").replace(/[^A-Za-z0-9 ]/g, "").split(/\s+/).filter(Boolean).map((w) => w[0]).join("").slice(0, 2).toUpperCase() || "?";
  return el("span", { class: `av ${actor.kind}`, title: `${actor.name} (${actor.kind})` }, ini);
}
function sevClass(level) {
  const L = (level || "").toUpperCase();
  return ERRORISH.has(L) ? "p-error" : PROBLEM.has(L) ? "p-warn" : "";
}
function highlight(text) {
  const terms = [...state.texts].filter(Boolean).sort((a, b) => b.length - a.length);
  if (!terms.length) return [text];
  const re = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "ig");
  return text.split(re).map((part, i) => (i % 2 ? el("mark", {}, part) : part));
}
// One row: the time, and what happened exactly as written. Everything else about the line opens
// inside the row when it is clicked.
function row(e) {
  const sc = sevClass(e.level);
  const msg = e.withheld
    ? el("span", { class: "msg withheld" }, "1 line withheld: it looks like it contains a secret. The program that wrote it needs fixing.")
    : el("span", { class: `msg ${sc}`, title: e.message }, e.event_type ? el("span", { class: "ty" }, e.event_type) : null, ...highlight(e.message));
  const line = el("div", { class: "line" },
    el("span", { class: "t", title: fullF.format(new Date(e.ts)) }, timeF.format(new Date(e.ts))), msg);
  const r = el("div", { class: "row", "data-seq": e.seq, "data-entry-id": e.id }, line);
  line.addEventListener("click", () => toggleDetail(r, e.seq));
  return r;
}

async function loadMore() {
  const s = listState;
  if (!s || s.loading || s.done) return;
  s.loading = true;
  const page = await post("/api/query", { filters: s.filters, before: s.before, limit: 300 });
  if (s !== listState) return;
  if (s.before === null) renderReadback(page.total);
  for (const e of page.entries) {
    const key = new Date(e.ts).toDateString();
    if (key !== s.day) {
      s.day = key;
      // Each day is its own group; its date sticks to the top while that day's lines scroll under it.
      s.block = el("div", { class: "list" });
      $("list").insertBefore(el("section", { class: "group" }, el("div", { class: "day" }, dayF.format(new Date(e.ts))), s.block), s.sentinel);
    }
    s.block.append(row(e));
  }
  s.before = page.next_before;
  s.done = page.next_before === null;
  s.loading = false;
  if (s.done) s.sentinel.textContent = page.total ? "That's everything that matches." : "Nothing matches. Remove a chip to widen the search.";
}

function renderReadback(total) {
  const changesCount = document.getElementById("changes-count");
  if (changesCount) changesCount.textContent = `(${total.toLocaleString()})`;
  $("result-count").textContent = `${total.toLocaleString()} line${total === 1 ? "" : "s"}`;
  const parts = [];
  const notes = state.questions.flatMap((q) => [q.unsure ? `Note on “${q.question}”: ${q.unsure}` : null,
    q.dropped?.length ? `Left out of “${q.question}” because this workspace has no such thing: ${q.dropped.join(", ")}` : null]).filter(Boolean);
  if (state.questions.length + state.texts.length > 1) parts.push("Each chip narrows the list further; remove any chip to widen it again.");
  $("readback").replaceChildren(...parts, ...notes.map((n) => el("div", { class: "warnnote" }, n)));
}

function resetList() {
  const sentinel = el("div", { class: "end" }, "Loading...");
  $("list").replaceChildren(sentinel);
  $("results").scrollTop = 0;
  listState = { filters: filters(), before: null, loading: false, done: false, day: null, block: null, sentinel };
  observer.disconnect();
  observer.observe(sentinel);
  loadMore();
}

// ---- details, opened inside the row ----
function prettyRaw(raw) {
  const t = (raw || "").trim();
  if (t.startsWith("{") || t.startsWith("[")) { try { return JSON.stringify(JSON.parse(t), null, 2); } catch { /* not JSON */ } }
  return raw;
}

async function toggleDetail(r, seq) {
  const open = r.querySelector(".detail");
  if (open) { open.remove(); r.classList.remove("open"); return; }
  r.classList.add("open");
  const panel = el("div", { class: "detail" }, el("div", { class: "end" }, "Loading..."));
  r.append(panel);
  const e = await get(`/api/entries/${seq}`);
  const origin = e.origin.commit ? `Project history, change ${e.origin.commit.slice(0, 10)}` : e.origin.line ? `${e.origin.path}, line ${e.origin.line}` : e.origin.path;
  const extra = Object.entries(e.fields || {}).filter(([k]) => k !== "synthetic" && k !== "tool");
  panel.replaceChildren(
    el("dl", {},
      el("dt", {}, "When"), el("dd", {}, fullF.format(new Date(e.ts))),
      el("dt", {}, "Source"), el("dd", {}, `${e.source_label} (${e.source}, ${e.stream})`),
      el("dt", {}, "Severity"), el("dd", {}, e.level ? el("span", { class: `sev ${sevClass(e.level)}` }, e.level) : "None written"),
      el("dt", {}, "Who"), el("dd", {}, e.actor ? [avatar(e.actor), " ", `${e.actor.name} (${e.actor.kind})`] : "Not recorded",
        e.fields?.synthetic ? el("span", { class: "made" }, "made up") : null),
      e.actor?.on_behalf_of ? [el("dt", {}, "Launched by"), el("dd", {}, e.actor.on_behalf_of)] : null,
      e.event_type ? [el("dt", {}, "Type"), el("dd", {}, e.event_type)] : null,
      ...extra.map(([k, v]) => [el("dt", {}, k), el("dd", {}, typeof v === "object" ? JSON.stringify(v) : String(v))]),
      el("dt", {}, "Found in"), el("dd", { class: "origin" }, origin),
    ),
    e.withheld ? el("div", { class: "origin" }, "Original record not shown: it looks like it contains a secret. Fix the program that wrote it so it never logs secrets.")
      : el("pre", {}, prettyRaw(e.raw)),
  );
}

document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") closePanel(); });

// ---- go ----
function refresh() {
  renderTokens();
  renderQuietLine();
  renderChart();
  resetList();
}

(async () => {
  meta = await get("/api/meta");
  everyone = await post("/api/facets", { filters: [] });
  renderLegend();
  refresh();
})();
