// The Usage page: draws /api/summary, and a row's drawer from /api/entity. It never shows what was said: a
// conversation is read in the chat app, which a shared copy of this page does not reach.

const $ = (id) => document.getElementById(id);
const SERIES = [
  { key: "chats", name: "Chats", color: "var(--s-chats)" },
  { key: "agents", name: "Background agents", color: "var(--s-agents)" },
  { key: "apps", name: "Apps and routines", color: "var(--s-apps)" },
];
const RANGE_WORD = { today: "today", "7d": "last 7 days", "30d": "last 30 days" };
const TOP_N = 7;
const REFRESH_MS = 30000;
// The browser's time zone, which decides where each day begins: its IANA name, so a day across a daylight-saving
// change is split at its own midnight, and its current offset for a server that does not know the name.
const TZ_QUERY = `tz=${-new Date().getTimezoneOffset()}&tz_name=${encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || "")}`;

const state = { range: "7d", kind: "all", showAll: false, data: null, openKey: null };

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

function fmtTokens(n) {
  if (n === null || n === undefined) return "not reported";
  if (n < 1000) return String(n);
  if (n < 1e6) return (n / 1000).toFixed(n < 10000 ? 1 : 0) + "k";
  if (n < 1e9) return (n / 1e6).toFixed(n < 1e7 ? 2 : 1) + "M";
  return (n / 1e9).toFixed(2) + "B";
}
const fmtUsd = (v) => "$" + (v < 0.01 && v > 0 ? v.toFixed(4) : v.toFixed(2));
// A cost that includes an estimate from public list prices reads "~$1.23"; the page's note says what the ~ means.
const fmtCost = (v, estimated) => (estimated ? "~" : "") + fmtUsd(v);
const ESTIMATE_NOTE = "~ estimated from public list prices.";
const seriesColor = (group) => (SERIES.find((s) => s.key === group) || SERIES[2]).color;

function fmtWhen(seconds) {
  const d = new Date(seconds * 1000);
  const now = new Date();
  const time = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return time;
  const days = (d - now) / 86400000;
  if (days > 0 && days < 6) return d.toLocaleDateString(undefined, { weekday: "short" }) + " " + time;
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" }) + " " + time;
}
function fmtIso(iso) {
  if (!iso) return "";
  return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

// A failed request's error carries the app's own one-line reason (``detail``) when it answered with one.
async function getJson(url) {
  const response = await fetch(url, { headers: { Accept: "application/json" } });
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const error = new Error(`${response.status} from ${url}`);
    error.detail = body && typeof body.detail === "string" ? body.detail : null;
    throw error;
  }
  return response.json();
}

async function load() {
  try {
    state.data = await getJson(`/api/summary?range=${state.range}&${TZ_QUERY}`);
  } catch (error) {
    $("health").textContent = error.detail
      ? `${error.detail}. Retrying shortly.`
      : "Could not load the figures just now; retrying shortly.";
    return;
  }
  render();
}

function render() {
  const data = state.data;
  if (!data) return;
  $("range-word").textContent = RANGE_WORD[data.range];
  renderLimits(data.limits, data.accounts);
  renderSpend(data.spend);
  drawChart(data.days);
  renderTop(data.entities);
  renderAccounts(data.accounts);
  renderEstimateNote(data);
  renderHealth(data.health);
}

// One note under the figures when any cost on the page includes an estimate.
function renderEstimateNote(data) {
  const shown = data.entities.filter((r) => state.kind === "all" || r.group === state.kind);
  const visible = state.showAll ? shown : shown.slice(0, TOP_N);
  const isEstimated =
    (data.spend.has_per_use && data.spend.cost_is_estimated) ||
    data.limits.some((c) => !c.meters.length && c.cost_is_estimated) ||
    data.accounts.some((a) => a.billing === "api_key" && a.cost_is_estimated) ||
    visible.some((r) => r.cost_usd !== null && r.cost_is_estimated);
  $("estimate-note").textContent = ESTIMATE_NOTE;
  $("estimate-note").hidden = !isEstimated;
}

// Limits

function emptyCard(card, usage) {
  const total = usage ? usage.chats + usage.agents + usage.apps : 0;
  const used = total ? `${fmtTokens(total)} tokens used in this period` : "Not used in this period";
  if (card.billing === "api_key") {
    const periodCost = usage && total ? (usage.cost_usd === 0 && usage.unknown_cost ? "cost unknown" : fmtCost(usage.cost_usd, usage.cost_is_estimated) + (usage.unknown_cost ? " + unknown" : "")) : "$0.00";
    if (card.spent_usd !== null && card.spent_usd !== undefined) {
      return `<div class="meter"><div class="meter-label"><span>Spent in this period</span><span class="pct">${fmtCost(card.spent_usd, card.cost_is_estimated)}</span></div><div class="small">Chats and apps. ${used}. No limit is reported for pay-per-use accounts.</div></div>`;
    }
    return `<div class="meter"><div class="meter-label"><span>Spent in this period</span><span class="pct">${periodCost}</span></div><div class="small">${used}. No limit is reported for pay-per-use accounts.</div></div>`;
  }
  return `<div class="meter"><div class="meter-label"><span>Tokens in this period</span><span class="pct">${total ? fmtTokens(total) : "none"}</span></div><div class="small">${total ? "" : "Not used yet. "}This provider has reported no usage limit.</div></div>`;
}

function renderLimits(cards, accounts = []) {
  $("limits-section").hidden = cards.length === 0;
  $("limit-cards").innerHTML = cards
    .map(
      (card) => `<div class="acct" data-account="${esc(card.account_id)}">
        <div class="acct-head"><b>${esc(card.label)}</b><span class="badge">${card.billing === "api_key" ? "Pay per use" : "Subscription"}</span></div>
        ${card.meters.length ? "" : emptyCard(card, accounts.find((a) => a.account_id === card.account_id))}
        ${card.meters
          .map(
            (m, i) => `<div class="meter">
              <div class="meter-label"><span>${esc(m.label)}</span><span class="pct">${Math.round(m.used_pct)}% used</span></div>
              <div class="bar${m.used_pct >= 80 ? " warn" : ""}"><i style="width:${Math.min(100, m.used_pct)}%"></i></div>
              <div class="small">${[
                m.tokens_in_window === null ? "" : `${fmtTokens(m.tokens_in_window)} tokens used here`,
                m.resets_at ? "resets " + esc(fmtWhen(m.resets_at)) : "",
              ]
                .filter(Boolean)
                .join(" &middot; ")}</div>
              <div class="trend">
                <div class="small trend-title">Used over this window</div>
                <svg class="spark" data-card="${esc(card.account_id)}" data-meter="${i}" aria-label="${esc(m.label)} used over its current window"></svg>
                <div class="small trend-note"></div>
              </div>
            </div>`,
          )
          .join("")}
      </div>`,
    )
    .join("");
  cards.forEach((card) => card.meters.forEach((m, i) => sparkline(document.querySelector(`svg[data-card="${CSS.escape(card.account_id)}"][data-meter="${i}"]`), m)));
}

// A limit holds its value between readings, so its history is a step line, drawn only while the sampler ran.
// The graph spans from the first reading to now (a weekly limit with a day of readings would otherwise be a speck
// in a week-wide frame), at least an hour wide so two readings close together are a small step, not a stretched
// line, on a fixed 0-100% scale so a low value looks low. Fewer than two readings is no graph.
const MIN_FRAME_SECONDS = 3600;

function trendNote(meter) {
  const last = meter.points[meter.points.length - 1];
  if (!last) return "No readings yet.";
  return `Only one reading so far (${Math.round(last[1])}% at ${fmtWhen(last[0])}). A graph appears after a second reading.`;
}

function hasGraph(meter) {
  return meter.points.length >= 2;
}

function sparkline(svg, meter) {
  if (!svg) return;
  const note = svg.parentElement.querySelector(".trend-note");
  svg.parentElement.querySelector(".trend-title").hidden = !hasGraph(meter);
  if (!hasGraph(meter)) {
    svg.setAttribute("hidden", "");
    note.textContent =
      meter.window_start === null ? "Its provider does not say how long this limit lasts, so no history is drawn." : trendNote(meter);
    return;
  }
  svg.removeAttribute("hidden");
  const W = svg.clientWidth || 260, H = 66, L = 6, R = 10, T = 14, B = 16;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const now = Date.now() / 1000;
  const points = meter.points;
  const t0 = Math.max(meter.window_start, points[0][0]);
  const t1 = Math.max(now, t0 + MIN_FRAME_SECONDS);
  const x = (t) => L + ((W - L - R) * (Math.min(Math.max(t, t0), t1) - t0)) / (t1 - t0);
  const y = (v) => T + (H - T - B) * (1 - v / 100);
  const valueAt = (t) => {
    let value = null;
    for (const [at, pct] of points) if (at <= t) value = pct;
    return value;
  };
  let lines = "", areas = "", gaps = 0;
  const spans = meter.covered.map(([a, b]) => [Math.max(a, t0), Math.min(b, t1)]).filter(([a, b]) => b > a);
  spans.forEach(([start, end], index) => {
    if (index > 0) gaps += 1;
    let d = "", t = start, value = valueAt(t);
    const changes = points.filter(([at]) => at > start && at <= end);
    for (const [at, pct] of changes) {
      if (value !== null) d += `${d ? "L" : "M"}${x(t).toFixed(1)},${y(value).toFixed(1)} L${x(at).toFixed(1)},${y(value).toFixed(1)} `;
      t = at;
      value = pct;
    }
    if (value !== null) d += `${d ? "L" : "M"}${x(t).toFixed(1)},${y(value).toFixed(1)} L${x(end).toFixed(1)},${y(value).toFixed(1)}`;
    if (!d) return;
    lines += `<path d="${d}" fill="none" stroke="var(--accent)" stroke-width="2" stroke-linejoin="round"/>`;
    areas += `<path d="${d} L${x(end).toFixed(1)},${y(0)} L${x(start).toFixed(1)},${y(0)} Z" fill="var(--accent)" fill-opacity=".1"/>`;
  });
  const last = points[points.length - 1];
  const lastX = x(Math.max(last[0], Math.min(now, t1)));
  // No percent scale: the end of the line is labelled. The top dashed line is 100% of the limit, the bottom 0%.
  const grid =
    `<line x1="${L}" x2="${W - R}" y1="${y(0)}" y2="${y(0)}" stroke="var(--grid)"/>` +
    `<line x1="${L}" x2="${W - R}" y1="${y(100)}" y2="${y(100)}" stroke="var(--grid)" stroke-dasharray="3 3"/>`;
  const labelY = Math.max(T + 8, y(last[1]) - 7);
  const direct = `<text x="${Math.min(lastX, W - R)}" y="${labelY}" text-anchor="end" font-size="11.5" font-weight="600" fill="var(--text)">${Math.round(last[1])}%</text>`;
  const axis =
    `<text x="${L}" y="${H - 3}" font-size="10.5" fill="var(--text-3)">${esc(fmtWhen(t0))}</text>` +
    `<text x="${Math.min(Math.max(x(now), L + 40), W - R)}" y="${H - 3}" text-anchor="end" font-size="10.5" fill="var(--text-3)">now</text>`;
  svg.innerHTML =
    grid + areas + lines + axis +
    `<circle cx="${lastX}" cy="${y(last[1])}" r="4" fill="var(--accent)" stroke="var(--surface)" stroke-width="2"/>` + direct +
    `<line class="cross" y1="${T}" y2="${y(0)}" stroke="var(--text-3)" stroke-dasharray="2 3" visibility="hidden"/>` +
    `<text class="readout" x="${L + 4}" y="${T - 3}" font-size="11" fill="var(--text-2)"></text>` +
    `<rect class="hit" x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="transparent"/>`;
  const cross = svg.querySelector(".cross"), readout = svg.querySelector(".readout");
  svg.querySelector(".hit").addEventListener("mousemove", (event) => {
    const box = svg.getBoundingClientRect();
    const px = ((event.clientX - box.left) / box.width) * W;
    const t = t0 + ((px - L) / (W - L - R)) * (t1 - t0);
    const value = valueAt(t);
    const isWatched = spans.some(([a, b]) => t >= a && t <= b);
    cross.setAttribute("x1", px); cross.setAttribute("x2", px); cross.setAttribute("visibility", "visible");
    readout.textContent = value !== null && isWatched ? `${Math.round(value)}% \u00b7 ${fmtWhen(t)}` : `no reading \u00b7 ${fmtWhen(t)}`;
    readout.setAttribute("x", Math.min(Math.max(px + 6, L + 4), W - R - 120));
  });
  svg.querySelector(".hit").addEventListener("mouseleave", () => {
    cross.setAttribute("visibility", "hidden");
    readout.textContent = "";
  });
  note.textContent = gaps ? "Gaps are times nothing was recording." : "";
}

// Activity

function renderSpend(spend) {
  if (!spend.has_per_use) {
    $("spendline").innerHTML = `<span class="small">No pay-per-use account was used in this period; plan use has no dollar cost.</span>`;
    return;
  }
  const unknown = spend.unknown_calls
    ? ` <span class="small">+ unknown for ${spend.unknown_calls} ${spend.unknown_calls === 1 ? "use" : "uses"} that reported no cost</span>`
    : "";
  $("spendline").innerHTML = `Spent on pay-per-use accounts: <b>${fmtCost(spend.known_usd, spend.cost_is_estimated)}</b>${unknown}`;
}

function drawChart(allDays) {
  const days = allDays.slice(-(state.range === "30d" ? 30 : 7));
  const svg = $("chart");
  const W = Math.max(svg.clientWidth || 800, 360), H = 250, L = 48, R = 8, T = 10, B = 28;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const maxTotal = Math.max(1, ...days.map((d) => d.chats + d.agents + d.apps));
  const step = niceStep(maxTotal / 4);
  const topV = Math.ceil(maxTotal / step) * step;
  const y = (v) => T + (H - T - B) * (1 - v / topV);
  const slot = (W - L - R) / days.length;
  const bw = Math.min(30, slot * 0.62);
  let out = "";
  for (let g = 0; g <= topV + 1e-9; g += step) {
    out += `<line x1="${L}" x2="${W - R}" y1="${y(g)}" y2="${y(g)}" stroke="var(--grid)"/>`;
    out += `<text x="${L - 6}" y="${y(g) + 4}" text-anchor="end" font-size="11" fill="var(--text-3)">${fmtTokens(g)}</text>`;
  }
  days.forEach((d, i) => {
    const cx = L + slot * i + slot / 2, x = cx - bw / 2;
    const isToday = i === days.length - 1;
    const dim = state.range === "today" && !isToday ? 0.3 : 1;
    let acc = 0;
    SERIES.forEach((s, si) => {
      const v = d[s.key];
      if (v <= 0) return;
      const y0 = y(acc), y1 = y(acc + v);
      const gap = acc === 0 ? 0 : 2;
      const h = Math.max(0, y0 - y1 - gap);
      out += `<rect x="${x}" y="${y1}" width="${bw}" height="${h}" rx="${si === SERIES.length - 1 ? 3 : 0}" fill="${s.color}" opacity="${dim}"/>`;
      acc += v;
    });
    const every = days.length > 10 ? 5 : 1;
    if ((days.length - 1 - i) % every === 0) {
      const date = new Date(d.date + "T12:00:00");
      const label = isToday ? "Today" : date.toLocaleDateString(undefined, days.length > 10 ? { month: "short", day: "numeric" } : { weekday: "short" });
      out += `<text x="${cx}" y="${H - 9}" text-anchor="middle" font-size="11" fill="var(--text-3)">${label}</text>`;
    }
    out += `<rect class="hit" data-i="${i}" x="${L + slot * i}" y="${T}" width="${slot}" height="${H - T - B}" fill="transparent"/>`;
  });
  svg.innerHTML = out;
  const tip = $("tip");
  svg.querySelectorAll(".hit").forEach((el) => {
    el.addEventListener("mousemove", (e) => {
      const d = days[+el.dataset.i];
      const date = new Date(d.date + "T12:00:00").toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
      tip.innerHTML =
        `<div style="margin-bottom:4px;font-weight:600">${date}</div>` +
        SERIES.slice().reverse().map((s) => `<div class="r"><span><i class="sw" style="background:${s.color}"></i>${s.name}</span><span>${fmtTokens(d[s.key])}</span></div>`).join("") +
        `<div class="r tot"><span>All</span><span>${fmtTokens(d.chats + d.agents + d.apps)}</span></div>`;
      tip.hidden = false;
      const box = $("chartbox").getBoundingClientRect();
      let left = e.clientX - box.left + 14;
      if (left + 190 > box.width) left = e.clientX - box.left - 200;
      tip.style.left = left + "px";
      tip.style.top = Math.max(0, e.clientY - box.top - 40) + "px";
    });
    el.addEventListener("mouseleave", () => (tip.hidden = true));
  });
}

function niceStep(raw) {
  const power = Math.pow(10, Math.floor(Math.log10(Math.max(raw, 1))));
  for (const m of [1, 2, 2.5, 5, 10]) if (raw <= m * power) return m * power;
  return 10 * power;
}

function costCell(row) {
  if (row.cost_usd === null) return "&mdash;";
  if (row.cost_unknown && row.cost_usd === 0) return "cost unknown";
  return fmtCost(row.cost_usd, row.cost_is_estimated) + (row.cost_unknown ? " + unknown" : "");
}

function renderTop(entities) {
  const rows = entities.filter((r) => state.kind === "all" || r.group === state.kind);
  const shown = state.showAll ? rows : rows.slice(0, TOP_N);
  $("top").innerHTML =
    shown
      .map((r) => {
        const share = r.share * 100;
        const action = r.open.url
          ? `<a class="link open" href="${esc(r.open.url)}">${esc(r.open.label)}</a>`
          : `<button type="button" class="link open">${esc(r.open.label)}</button>`;
        return `<tr class="click" data-key="${esc(r.key)}">
          <td class="name">${esc(r.name)}${r.is_removed ? '<span class="gone">(removed)</span>' : ""}</td>
          <td><span class="kind"><i class="sw" style="background:${seriesColor(r.group)}"></i>${esc(r.label)}</span></td>
          <td>${esc(r.account)}</td>
          <td class="num">${r.tokens === 0 && r.unreported ? "not reported" : fmtTokens(r.tokens)}</td>
          <td><span class="sharebar"><i style="width:${Math.min(100, share)}%"></i></span>${share > 0 && share < 1 ? "&lt;1" : Math.round(share)}%</td>
          <td class="num">${costCell(r)}</td>
          <td>${action}</td></tr>`;
      })
      .join("") || `<tr><td colspan="7" class="small">Nothing of this kind used AI in this period.</td></tr>`;
  $("top").querySelectorAll("tr.click").forEach((tr) =>
    tr.addEventListener("click", (event) => {
      if (event.target.closest("a")) return;
      // A row that has somewhere to go (its chat, routine or app) goes there; the drawer is for what cannot be
      // opened, such as a removed chat or a helper. The link's own click lets the shell open it in a window.
      const link = tr.querySelector("a.open");
      if (link) link.click();
      else openDrawer(tr.dataset.key);
    }),
  );
  $("count-line").textContent = rows.length ? `Showing ${shown.length} of ${rows.length}` : "";
  const button = $("show-all");
  button.hidden = rows.length <= TOP_N;
  button.textContent = state.showAll ? "Show biggest only" : `Show all ${rows.length}`;
}

function renderAccounts(accounts) {
  $("accts").innerHTML =
    accounts
      .map(
        (a) => `<tr data-account="${esc(a.account_id || "")}"><td>${esc(a.label)}</td>
        <td><span class="badge">${a.billing === "api_key" ? "Pay per use" : a.billing === "subscription" ? "Subscription" : "Unknown"}</span></td>
        <td class="num">${fmtTokens(a.chats)}</td><td class="num">${fmtTokens(a.agents)}</td><td class="num">${fmtTokens(a.apps)}</td>
        <td class="num">${a.billing === "api_key" ? fmtCost(a.cost_usd, a.cost_is_estimated) + (a.unknown_cost ? " + unknown" : "") : "&mdash;"}</td></tr>`,
      )
      .join("") || `<tr><td colspan="6" class="small">No AI use in this period.</td></tr>`;
}

function renderHealth(h) {
  const parts = [`${h.rows.toLocaleString()} replies and calls on record`];
  if (h.ingest_stopped) parts.unshift(`Ingest stopped: ${h.ingest_stopped}; figures may be out of date, retrying`);
  if (h.last_tick_at) parts.push(`last checked ${fmtWhen(h.last_tick_at)}`);
  if (h.skipped_lines) parts.push(`${h.skipped_lines} unreadable ${h.skipped_lines === 1 ? "line" : "lines"} skipped`);
  $("health").textContent = parts.join(" · ");
}

// The drawer: something readable first, the raw records one click further in.

function jsonHtml(value) {
  return esc(JSON.stringify(value, null, 2))
    .replace(/&quot;([^&]*?)&quot;:/g, '<span class="k">&quot;$1&quot;</span>:')
    .replace(/: &quot;(.*?)&quot;(,?)$/gm, ': <span class="s">&quot;$1&quot;</span>$2')
    .replace(/: (-?\d[\d.e+-]*)(,?)$/gm, ': <span class="n">$1</span>$2');
}

function rawSection(detail) {
  if (!detail.raw.length) return "";
  const more = detail.raw_total > detail.raw.length ? ` <span class="small">(latest ${detail.raw.length} of ${detail.raw_total})</span>` : "";
  return `<div class="rawtoggle"><button type="button" class="link" id="raw-btn">View raw record</button>${more}
    <div id="raw-box" hidden>${detail.raw
      .map((r, i) => `<details class="rawitem"${i === 0 ? " open" : ""}><summary>${esc(fmtIso(r.ts))} &middot; ${esc(r.model || "model not recorded")} &middot; ${fmtTokens(sumTokens(r.tokens))} tokens</summary><pre>${jsonHtml(r)}</pre></details>`)
      .join("")}</div></div>`;
}
const sumTokens = (t) => (t.input_uncached === null && t.output === null ? null : (t.input_uncached || 0) + (t.cache_read || 0) + (t.cache_write || 0) + (t.output || 0));

function agentsTable(detail) {
  if (!detail.agents.length) return "";
  return `<table class="runs"><tbody>${detail.agents
    .map(
      (a) => `<tr>
        <td>${esc(a.name || a.agent_id)}${a.removed_at ? '<span class="gone">(removed)</span>' : ""}</td>
        <td class="small">${esc(fmtIso(a.created_at || a.removed_at))}</td>
        <td class="num">${fmtTokens(a.tokens)} tokens</td></tr>`,
    )
    .join("")}</tbody></table>`;
}

function callsTable(detail) {
  if (!detail.calls.length) return "";
  return `<p class="facts">Its uses of AI in this period:</p><table class="runs"><tbody>${detail.calls
    .map(
      (c) => `<tr><td>${esc(fmtIso(c.ts))}</td><td>${esc(c.model || "default model")}${c.outcome && c.outcome !== "ok" ? ` <span class="gone">(${esc(c.outcome === "timeout" ? "timed out" : "failed")})</span>` : ""}</td>
        <td class="num">${c.tokens === null ? "not reported" : fmtTokens(c.tokens) + " tokens"}</td>
        <td class="num">${c.billing === "api_key" ? (c.cost_usd === null ? "cost unknown" : fmtCost(c.cost_usd, c.cost_is_estimated)) : ""}</td></tr>`,
    )
    .join("")}</tbody></table>${detail.calls.some((c) => c.billing === "api_key" && c.cost_is_estimated) ? `<p class="small">${ESTIMATE_NOTE}</p>` : ""}`;
}

async function openDrawer(key) {
  state.openKey = key;
  $("d-title").textContent = "Loading...";
  $("d-body").innerHTML = "";
  $("drawer").hidden = false;
  let detail;
  try {
    detail = await getJson(`/api/entity?key=${encodeURIComponent(key)}&range=${state.range}&${TZ_QUERY}`);
  } catch (error) {
    $("d-title").textContent = "Not found";
    $("d-body").innerHTML = `<p class="small">Nothing is on record for this in the period.</p>`;
    return;
  }
  if (state.openKey !== key) return;
  $("d-title").textContent = detail.name + (detail.is_removed ? " (removed)" : "");
  const open = detail.open.url ? `<a class="primary" href="${esc(detail.open.url)}">${esc(detail.open.label)}</a>` : "";
  let body = "";
  if (detail.open.type === "chat") {
    body += `<p class="facts">${esc(detail.label)}. Opens in the chat itself.</p>${open}`;
    if (detail.sidechain_tokens) body += `<p class="facts">Helpers inside this chat used ${fmtTokens(detail.sidechain_tokens)} of its tokens.</p>`;
    if (detail.agents.length > 1) body += `<p class="facts">It ran on ${detail.agents.length} agents:</p>${agentsTable(detail)}`;
  } else if (detail.open.type === "routine" || detail.open.type === "app") {
    body += `<p class="facts">${esc(detail.label)}. ${detail.open.type === "routine" ? "Its runs are in Routines." : "Opens the app."}</p>${open}`;
    if (detail.agents.length) body += `<p class="facts">Its runs as agents:</p>${agentsTable(detail)}`;
    body += callsTable(detail);
  } else if (detail.agents.length) {
    // What was said is read in the chat app: a removed chat is gone from it, and a helper is followed in the chat
    // that started it.
    const where = detail.is_removed ? "It has been removed." : "Background work.";
    body += `<p class="facts">${esc(detail.label)}. ${where}</p>`;
    if (detail.chat_url) body += `<a class="primary" href="${esc(detail.chat_url)}">Open the chat that started it</a>`;
    body += `<p class="facts">${detail.agents.length > 1 ? "Its runs:" : "It ran as:"}</p>${agentsTable(detail)}`;
    if (detail.sidechain_tokens) body += `<p class="facts">Helpers inside it used ${fmtTokens(detail.sidechain_tokens)} of its tokens.</p>`;
    body += callsTable(detail);
  } else {
    body += `<p class="facts">${esc(detail.label)}: calls from code by <b>${esc(detail.name)}</b>.</p>${callsTable(detail)}`;
  }
  $("d-body").innerHTML = body + rawSection(detail);
  const rawButton = $("raw-btn");
  if (rawButton) rawButton.addEventListener("click", () => ($("raw-box").hidden = !$("raw-box").hidden));
}

function closeDrawer() {
  state.openKey = null;
  $("drawer").hidden = true;
}

$("d-close").addEventListener("click", closeDrawer);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeDrawer();
});
$("range").addEventListener("click", (e) => {
  const button = e.target.closest("button");
  if (!button) return;
  state.range = button.dataset.r;
  $("range").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
  load();
});
$("kindf").addEventListener("click", (e) => {
  const button = e.target.closest("button");
  if (!button) return;
  state.kind = button.dataset.k;
  $("kindf").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b === button)));
  if (state.data) { renderTop(state.data.entities); renderEstimateNote(state.data); }
});
$("show-all").addEventListener("click", () => {
  state.showAll = !state.showAll;
  if (state.data) { renderTop(state.data.entities); renderEstimateNote(state.data); }
});
window.addEventListener("resize", () => state.data && (drawChart(state.data.days), renderLimits(state.data.limits, state.data.accounts)));
setInterval(() => {
  if (!document.hidden) load();
}, REFRESH_MS);
load();
