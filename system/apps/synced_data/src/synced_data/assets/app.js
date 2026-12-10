// The Synced data page: reads /api/library every few seconds and draws it in one of several layouts, picked by tab.
(() => {
  "use strict";

  const REFRESH_MS = 5000;
  // Categorical slots, in fixed order: a source keeps its slot by its place in the config.
  const SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948"];
  // How many of a source's most recent syncs its row shows.
  const HISTORY_LENGTH = 10;
  let library = null;
  // Sources whose sync was just asked for, until the next read shows it running.
  const starting = new Set();

  const byId = (id) => document.getElementById(id);

  // ---- small helpers ----------------------------------------------------------------------------------------

  function h(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "style") node.style.cssText = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else if (key === "dataset") Object.assign(node.dataset, value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return node;
  }

  function svg(markup) {
    const holder = document.createElement("span");
    holder.className = "icon";
    holder.setAttribute("aria-hidden", "true");
    holder.innerHTML = markup;
    return holder;
  }

  const ICONS = {
    syncing:
      '<svg viewBox="0 0 16 16" width="14" height="14"><path fill="currentColor" d="M8 2a6 6 0 0 1 5.6 3.8l-1.5.6A4.4 4.4 0 0 0 3.7 7H5.5L3 10 .5 7h1.6A6 6 0 0 1 8 2Zm5 4 2.5 3h-1.6A6 6 0 0 1 2.4 10.2l1.5-.6A4.4 4.4 0 0 0 12.3 9H10.5L13 6Z"/></svg>',
    ok: '<svg viewBox="0 0 16 16" width="14" height="14"><path fill="currentColor" d="M6.4 11.6 2.8 8l1.1-1.1 2.5 2.5 5.7-5.7L13.2 4.8z"/></svg>',
    failed:
      '<svg viewBox="0 0 16 16" width="14" height="14"><path fill="currentColor" d="M8 1.5 15 14H1L8 1.5Zm-.8 4.5v4h1.6V6H7.2Zm0 5.2v1.6h1.6v-1.6H7.2Z"/></svg>',
    paused:
      '<svg viewBox="0 0 16 16" width="14" height="14"><path fill="currentColor" d="M4.5 3h2.5v10H4.5zM9 3h2.5v10H9z"/></svg>',
    idle: '<svg viewBox="0 0 16 16" width="14" height="14"><circle cx="8" cy="8" r="3" fill="currentColor"/></svg>',
    sync: '<svg viewBox="0 0 16 16" width="14" height="14"><path fill="currentColor" d="M8 2a6 6 0 0 1 5.6 3.8l-1.5.6A4.4 4.4 0 0 0 3.7 7H5.5L3 10 .5 7h1.6A6 6 0 0 1 8 2Zm5 4 2.5 3h-1.6A6 6 0 0 1 2.4 10.2l1.5-.6A4.4 4.4 0 0 0 12.3 9H10.5L13 6Z"/></svg>',
  };

  function formatBytes(bytes) {
    if (!bytes) return null;
    const units = ["bytes", "KB", "MB", "GB", "TB"];
    let value = bytes;
    let unit = 0;
    while (value >= 1000 && unit < units.length - 1) {
      value /= 1000;
      unit += 1;
    }
    const digits = unit === 0 || value >= 100 ? 0 : 1;
    return `${value.toFixed(digits)} ${units[unit]}`;
  }

  function splitBytes(bytes) {
    const text = formatBytes(bytes);
    if (!text) return null;
    const [number, unit] = text.split(" ");
    return { number, unit };
  }

  function parseTime(iso) {
    if (!iso) return null;
    const time = new Date(iso);
    return Number.isNaN(time.getTime()) ? null : time;
  }

  function when(iso) {
    const time = parseTime(iso);
    if (!time) return "";
    const seconds = Math.round((Date.now() - time.getTime()) / 1000);
    if (seconds < 60) return "just now";
    const minutes = Math.round(seconds / 60);
    if (minutes < 60) return `${minutes} min ago`;
    const hours = Math.round(minutes / 60);
    if (hours < 24) return `${hours} hr ago`;
    const days = Math.round(hours / 24);
    if (days < 14) return `${days} day${days === 1 ? "" : "s"} ago`;
    const sameYear = time.getFullYear() === new Date().getFullYear();
    return time.toLocaleDateString(undefined, { month: "short", day: "numeric", year: sameYear ? undefined : "numeric" });
  }

  function fullDate(iso) {
    const time = parseTime(iso);
    return time ? time.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";
  }

  function duration(fromIso, toIso) {
    const from = parseTime(fromIso);
    const to = parseTime(toIso) || new Date();
    if (!from) return "";
    const minutes = Math.max(1, Math.round((to - from) / 60000));
    if (minutes < 60) return `${minutes} min`;
    const hours = Math.floor(minutes / 60);
    return `${hours} hr ${minutes % 60} min`;
  }

  function colorOf(source) {
    const index = library.sources.indexOf(source);
    return SERIES[index] || "var(--c-text-faint)";
  }

  // ---- state of a source ------------------------------------------------------------------------------------

  function progressLine(progress) {
    if (!progress) return null;
    const count = progress.items_downloaded ? `${progress.items_downloaded.toLocaleString()} items so far` : null;
    return [progress.stage, count].filter(Boolean).join(" \u00b7 ");
  }

  function statusOf(source) {
    if (source.is_syncing || starting.has(source.source_id)) {
      const started = source.sync_started_at ? `started ${when(source.sync_started_at)}` : "starting";
      return { kind: "syncing", label: "Syncing", detail: progressLine(source.progress) || started };
    }
    const lastGood = source.last_synced_at ? `last full sync ${when(source.last_synced_at)}` : "never fully synced";
    if (source.is_paused) return { kind: "paused", label: "Paused", detail: lastGood };
    if (source.last_sync_outcome === "failed") {
      return { kind: "failed", label: "Didn't finish", detail: `${when(source.last_sync_ended_at)} · ${lastGood}` };
    }
    if (source.last_sync_outcome === "stopped") {
      return { kind: "paused", label: "Stopped", detail: `${when(source.last_sync_ended_at)} · ${lastGood}` };
    }
    if (source.last_synced_at) return { kind: "ok", label: "Up to date", detail: `as of ${when(source.last_synced_at)}` };
    return { kind: "idle", label: "Not synced yet", detail: "" };
  }

  function statusPill(status, source) {
    const lastFinished = source && status.kind === "failed" ? (source.recent_syncs || []).find((sync) => sync.closed_at !== null) : null;
    if (!lastFinished) return h("span", { class: `pill pill-${status.kind}` }, svg(ICONS[status.kind]), status.label);
    return withTooltip(
      h(
        "button",
        { type: "button", class: `pill pill-${status.kind} pill-button`, id: `log-${source.source_id}`, "aria-label": `${status.label}. Show what went wrong`, onclick: () => openSyncLog(source, lastFinished) },
        svg(ICONS[status.kind]),
        status.label,
      ),
      [status.label, "Click to see what went wrong"],
    );
  }

  function isBusy(source) {
    return source.is_syncing || starting.has(source.source_id);
  }

  function syncButton(source, compact) {
    const busy = isBusy(source);
    return h(
      "button",
      {
        type: "button",
        class: compact ? "sync-button compact" : "sync-button",
        "data-variant": compact ? "ghost" : null,
        id: `sync-${source.source_id}`,
        disabled: busy,
        title: busy ? "Syncing now" : `Sync ${source.name} now`,
        "aria-label": `Sync ${source.name}`,
        onclick: () => startSync(source.source_id),
      },
      svg(ICONS.sync),
      compact ? null : busy ? "Syncing" : "Sync now",
    );
  }

  function kindLabel(source) {
    return source.kind.toLowerCase() === source.name.toLowerCase() ? null : source.kind;
  }

  function sizeOrNone(source) {
    return formatBytes(source.bytes_on_disk) ?? "Nothing yet";
  }

  // ---- tooltip ----------------------------------------------------------------------------------------------

  function withTooltip(node, lines) {
    const tooltip = byId("tooltip");
    const show = () => {
      tooltip.replaceChildren(...lines.map((line, index) => h("div", { class: index === 0 ? "tooltip-title" : null }, line)));
      tooltip.hidden = false;
      const box = node.getBoundingClientRect();
      const tipBox = tooltip.getBoundingClientRect();
      const left = Math.min(Math.max(8, box.left + box.width / 2 - tipBox.width / 2), window.innerWidth - tipBox.width - 8);
      const top = box.top - tipBox.height - 8 < 8 ? box.bottom + 8 : box.top - tipBox.height - 8;
      tooltip.style.left = `${left}px`;
      tooltip.style.top = `${top}px`;
    };
    const hide = () => (tooltip.hidden = true);
    node.addEventListener("mouseenter", show);
    node.addEventListener("mouseleave", hide);
    node.addEventListener("focus", show);
    node.addEventListener("blur", hide);
    return node;
  }

  // ---- layouts ----------------------------------------------------------------------------------------------

  function historyStrip(source) {
    const syncs = source.recent_syncs.slice(0, HISTORY_LENGTH).reverse();
    if (!syncs.length) return h("div", { class: "history history-empty muted small" }, "No syncs yet");
    return h(
      "div",
      { class: "history", "aria-label": "Recent syncs, oldest first" },
      syncs.map((sync) => {
        const kind = sync.closed_at === null ? "syncing" : sync.outcome === "done" ? "ok" : sync.outcome === "failed" ? "failed" : "paused";
        const outcome = { syncing: "Running now", ok: "Finished", failed: "Didn't finish", paused: "Stopped" }[kind];
        return withTooltip(
          h("button", {
            type: "button",
            class: `history-mark history-${kind}`,
            "aria-label": `${outcome}, ${fullDate(sync.opened_at)}. Show its log`,
            dataset: { requestId: sync.request_id },
            onclick: () => openSyncLog(source, sync),
          }),
          [
            outcome,
            `Started ${fullDate(sync.opened_at)}`,
            sync.closed_at ? `Took ${duration(sync.opened_at, sync.closed_at)}` : `Running for ${duration(sync.opened_at, null)}`,
            "Click to see its log",
          ],
        );
      }),
    );
  }

  function progressDetail(source, status) {
    const line = h("div", { class: "muted small" }, status.detail || kindLabel(source));
    const progress = source.progress;
    if (status.kind !== "syncing") return line;
    const tip = [status.label];
    if (source.sync_started_at) tip.push(`Started ${fullDate(source.sync_started_at)}`);
    if (progress) {
      tip.push(`${progress.stages_done} of ${progress.stages_total} stages finished`);
      if (progress.activity) tip.push(progress.activity);
    }
    return [withTooltip(h("div", { class: "progress-detail", tabindex: "0" }, line), tip), h("div", { class: "progress-track", "aria-hidden": "true" }, h("div", { class: "progress-run" }))];
  }

  function searchIndexRow(index) {
    const status = statusOf(index);
    if (status.kind === "ok") status.detail = `updated ${when(index.last_synced_at)}`;
    return h(
      "article",
      { class: "storage-row storage-row-index", id: "source-search-index", dataset: { sourceId: index.source_id } },
      h("span", { class: "swatch swatch-lg", style: "background:var(--c-border-strong)" }),
      h("div", { class: "storage-row-main" }, h("div", { class: "name" }, index.name), progressDetail(index, status)),
      h("div", { class: "history history-empty muted small" }, "Updates after each sync"),
      statusPill(status),
      h("div", { class: "storage-row-size" }, sizeOrNone(index)),
      h("span", null),
    );
  }

  function renderStorage() {
    const total = library.total_bytes || 0;
    const parts = library.sources
      .filter((source) => source.bytes_on_disk)
      .map((source) => ({ label: source.name, bytes: source.bytes_on_disk, color: colorOf(source) }));
    if (library.search_index_bytes) parts.push({ label: library.search_index_name, bytes: library.search_index_bytes, color: "var(--c-border-strong)" });
    const totalSplit = splitBytes(total);
    const bar = h(
      "div",
      { class: "storage-bar", role: "img", "aria-label": parts.map((part) => `${part.label} ${formatBytes(part.bytes)}`).join(", ") },
      parts.map((part) =>
        withTooltip(
          h("div", { class: "storage-segment", tabindex: "0", style: `flex:${part.bytes} 0 0;background:${part.color}` }),
          [part.label, `${formatBytes(part.bytes)} · ${Math.round((part.bytes / total) * 100)}% of the total`],
        ),
      ),
    );
    const legend = h(
      "div",
      { class: "legend" },
      parts.map((part) => h("span", { class: "legend-item" }, h("span", { class: "swatch", style: `background:${part.color}` }), part.label, h("span", { class: "muted" }, formatBytes(part.bytes)))),
    );
    const rows = library.sources.map((source) => {
      const status = statusOf(source);
      return h(
        "article",
        { class: "storage-row", id: `source-${source.source_id}`, dataset: { sourceId: source.source_id } },
        h("span", { class: "swatch swatch-lg", style: `background:${colorOf(source)}` }),
        h("div", { class: "storage-row-main" }, h("div", { class: "name" }, source.name), progressDetail(source, status)),
        historyStrip(source),
        statusPill(status, source),
        h("div", { class: "storage-row-size" }, sizeOrNone(source)),
        syncButton(source, true)
      );
    });
    return [
      h(
        "div",
        { class: "hero" },
        h("div", { class: "hero-label" }, "Space used"),
        totalSplit ? h("div", null, h("span", { class: "hero-number" }, totalSplit.number), h("span", { class: "hero-unit" }, totalSplit.unit)) : h("div", { class: "muted" }, "Nothing downloaded yet"),
      ),
      parts.length ? bar : null,
      parts.length ? legend : null,
      h(
        "div",
        { class: "storage-rows" },
        h("div", { class: "storage-head" }, h("span", null), h("span", null, "Source"), h("span", null, "Recent syncs"), h("span", null, "Status"), h("span", { class: "right" }, "Size"), h("span", null)),
        rows,
        library.search_index ? searchIndexRow(library.search_index) : null,
      ),
    ];
  }

  function renderEmpty() {
    return h(
      "div",
      { class: "empty" },
      h("h2", null, "No synced data yet"),
      h("p", null, "Copy an account like Slack, email or GitHub into this workspace so your agents can search it. To start, ask in a chat:"),
      h("p", { class: "empty-example" }, "\u201cSync my Slack\u201d"),
      h("p", { class: "muted small" }, "Each account you sync shows up here, with how much space it takes and when it last synced."),
    );
  }

  // ---- page -------------------------------------------------------------------------------------------------

  function render() {
    if (!library) return;
    byId("tooltip").hidden = true;
    const view = byId("view");
    const syncAll = byId("sync-all");
    const hasSources = library.is_set_up && library.sources.length > 0;
    syncAll.hidden = !hasSources;
    const folder = byId("open-folder");
    folder.href = `file://${library.library_folder.split("/").map(encodeURIComponent).join("/")}`;
    folder.hidden = !library.is_set_up;
    const allBusy = hasSources && library.sources.every(isBusy);
    syncAll.disabled = allBusy;
    syncAll.replaceChildren(svg(ICONS.sync), allBusy ? "Syncing all" : "Sync all");
    if (!hasSources) {
      view.replaceChildren(renderEmpty());
      return;
    }
    view.replaceChildren(...renderStorage().flat().filter(Boolean));
  }

  // ---- one sync's log -----------------------------------------------------------------------------------------

  const STATE_LABELS = { succeeded: "Finished", failed: "Failed", skipped: "Skipped", running: "Running", pending: "Waiting" };
  let shownLog = null;

  function clock(iso) {
    const date = parseTime(iso);
    return date ? date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "";
  }

  function logAsText(log) {
    const head = log.stages.filter((stage) => stage.error).map((stage) => `${stage.step} failed:\n${stage.error}\n`);
    return head.concat(log.lines.map((line) => `${line.at} ${line.level.toUpperCase()} ${line.step || ""} ${line.message}`)).join("\n");
  }

  function drawSyncLog(source, log) {
    const outcome = log.closed_at === null ? "Running now" : { done: "Finished", failed: "Didn't finish", stopped: "Stopped" }[log.outcome] || "Ended";
    byId("sync-log-title").textContent = `${source.name} sync \u00b7 ${outcome}`;
    byId("sync-log-when").textContent = `Started ${fullDate(log.opened_at)}` + (log.closed_at ? ` \u00b7 took ${duration(log.opened_at, log.closed_at)}` : "");
    const body = byId("sync-log-body");
    if (!log.is_log_kept) {
      body.replaceChildren(h("p", { class: "muted" }, "No log was kept for this sync. Logs start from when the sync engine was last updated."));
      byId("sync-log-count").textContent = "";
      return;
    }
    const stages = h(
      "ul",
      { class: "sync-log-stages" },
      log.stages.map((stage) =>
        h(
          "li",
          { class: `stage stage-${stage.state}` },
          h("span", { class: "stage-name" }, stage.stage),
          h("span", { class: "stage-state" }, STATE_LABELS[stage.state] || stage.state),
        ),
      ),
    );
    const lines = h(
      "div",
      { class: "sync-log-lines", tabindex: "0", "aria-label": "Log lines, oldest first" },
      log.lines.map((line) =>
        h(
          "div",
          { class: `log-line log-${line.level}` },
          h("span", { class: "log-time", title: line.at }, clock(line.at)),
          h("span", { class: "log-level" }, line.level),
          h("span", { class: "log-message" }, line.message),
        ),
      ),
    );
    // Each failed stage's verdict jumps to where the stage said it, in the log: its last error line, else its last
    // warning (a stage that died without one).
    const rows = [...lines.children];
    const lineOfFailure = (stage) => {
      for (const level of ["error", "warn"]) {
        for (let index = log.lines.length - 1; index >= 0; index--) {
          if (log.lines[index].step === stage.step && log.lines[index].level === level) return rows[index];
        }
      }
      return null;
    };
    const jumpTo = (row) => {
      row.scrollIntoView({ block: "start" });
      row.classList.remove("log-line-found");
      void row.offsetWidth;
      row.classList.add("log-line-found");
    };
    const errors = log.stages
      .filter((stage) => stage.error)
      .map((stage) => {
        const row = lineOfFailure(stage);
        const parts = [h("div", { class: "sync-log-error-title" }, `${stage.stage} failed`, row ? h("span", { class: "sync-log-error-hint" }, "Show in log") : null), h("pre", null, stage.error.split("\n\n")[0])];
        if (!row) return h("div", { class: "sync-log-error", role: "note" }, parts);
        return h("button", { type: "button", class: "sync-log-error sync-log-error-button", title: "Show where this happened in the log", onclick: () => jumpTo(row) }, parts);
      });
    body.replaceChildren(stages, ...errors, log.lines.length ? lines : h("p", { class: "muted sync-log-none" }, byId("sync-log-level").value === "debug" ? "This sync wrote no log lines." : "No lines at this level. Pick a lower one in Show to see more."));
    const counts = log.level_counts || {};
    const atAndAbove = { error: ["error"], warn: ["error", "warn"], info: ["error", "warn", "info"], debug: ["error", "warn", "info", "debug", "trace"] };
    for (const option of byId("sync-log-level").options) {
      const n = atAndAbove[option.value].reduce((sum, level) => sum + (counts[level] || 0), 0);
      option.textContent = `${option.dataset.label || (option.dataset.label = option.textContent)} (${n.toLocaleString()})`;
    }
    const notes = [];
    if (log.lines_left_out > 0) notes.push(`${log.lines_left_out.toLocaleString()} earlier lines in the download`);
    byId("sync-log-count").textContent = notes.join(" \u00b7 ");
    byId("sync-log-debug").hidden = !(log.outcome === "failed" || log.stages.some((stage) => stage.state === "failed"));
    // Errors alone open at the first; a fuller log opens at its end, where the sync stopped.
    if (byId("sync-log-level").value !== "error") requestAnimationFrame(() => (lines.scrollTop = lines.scrollHeight));
  }

  async function loadSyncLog() {
    const { source, sync } = shownLog;
    const level = byId("sync-log-level").value;
    try {
      const response = await fetch(`/api/syncs/${encodeURIComponent(sync.request_id)}/log?level=${level}`);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      shownLog.log = await response.json();
      drawSyncLog(source, shownLog.log);
    } catch (error) {
      byId("sync-log-body").replaceChildren(h("p", { class: "load-error" }, "Couldn't read this sync's log just now."));
    }
  }

  function openSyncLog(source, sync) {
    shownLog = { source, sync, log: null };
    byId("sync-log-level").value = "error";
    byId("sync-log-debug").hidden = true;
    byId("sync-log-title").textContent = `${source.name} sync`;
    byId("sync-log-when").textContent = `Started ${fullDate(sync.opened_at)}`;
    byId("sync-log-body").replaceChildren(h("p", { class: "muted" }, "Reading the log\u2026"));
    byId("sync-log-count").textContent = "";
    byId("tooltip").hidden = true;
    const dialog = byId("sync-log");
    if (!dialog.open) dialog.showModal();
    loadSyncLog();
  }

  byId("sync-log-close").addEventListener("click", () => byId("sync-log").close());
  byId("sync-log").addEventListener("click", (event) => {
    if (event.target === event.currentTarget) event.currentTarget.close();
  });
  byId("sync-log-level").addEventListener("change", () => shownLog && loadSyncLog());
  // Through a hidden frame, not a download link: the workspace's framing sends a link's download without the session
  // cookie, and a frame's load carries it (the workspace's own startDownload does the same).
  byId("sync-log-download").addEventListener("click", () => {
    if (!shownLog) return;
    const frame = h("iframe", { hidden: true, src: `/api/syncs/${encodeURIComponent(shownLog.sync.request_id)}/log.txt` });
    frame.addEventListener("load", () => {
      if (frame.contentDocument?.URL === "about:blank") return;
      frame.remove();
      byId("sync-log-count").textContent = "Couldn't download this log just now.";
    });
    document.body.append(frame);
  });

    byId("sync-log-copy").addEventListener("click", async (event) => {
    if (!shownLog?.log) return;
    await navigator.clipboard.writeText(logAsText(shownLog.log));
    event.currentTarget.textContent = "Copied";
    setTimeout(() => (byId("sync-log-copy").textContent = "Copy log"), 1500);
  });

  // What a new chat is asked, to find out why a sync failed: enough to find the sync's own record and log.
  function debugPrompt(source, log) {
    const failed = log.stages.filter((stage) => stage.state === "failed");
    const firstLine = (text) => (text || "").split("\n")[0].slice(0, 600);
    return [
      `My ${source.name} sync in Synced data didn't finish. Find out why, and fix it if you can.`,
      "",
      `- Started ${fullDate(log.opened_at)}${log.closed_at ? `, ended ${fullDate(log.closed_at)}` : ""}`,
      `- Sync request id: ${log.request_id} (in ${log.log_file.replace(/runs\/runs\.sqlite$/, "supervisor.sqlite")}, table requests)`,
      ...failed.map((stage) => `- Failed stage: ${stage.step}: ${firstLine(stage.error)}`),
      `- Full log: ${log.log_file} (tables log and step_runs, for the sync runs overlapping that time)`,
    ].join("\n");
  }

  byId("sync-log-debug").addEventListener("click", () => {
    if (!shownLog?.log) return;
    const shell = window.shellConnection;
    if (!shell?.hasShell()) {
      byId("sync-log-count").textContent = "Open Synced data in the workspace to start a chat from here.";
      return;
    }
    shell.startWithText(debugPrompt(shownLog.source, shownLog.log));
    byId("sync-log").close();
  });

  async function startSync(sourceId) {
    const errorLine = byId("action-error");
    const targets = sourceId ? [sourceId] : library.sources.map((source) => source.source_id);
    targets.forEach((id) => starting.add(id));
    render();
    try {
      const response = await fetch("/api/sync", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(sourceId ? { source_id: sourceId } : {}),
      });
      if (!response.ok) {
        const body = await response.json().catch(() => ({}));
        throw new Error(body.detail || "The sync couldn't be started.");
      }
      errorLine.hidden = true;
      setTimeout(refresh, 1000);
      // A sync with nothing to do ends before a read can see it running; stop showing it as starting.
      setTimeout(() => {
        targets.forEach((id) => starting.delete(id));
        render();
      }, 15000);
    } catch (error) {
      targets.forEach((id) => starting.delete(id));
      errorLine.textContent = error.message;
      errorLine.hidden = false;
      render();
    }
  }

  async function refresh() {
    const errorLine = byId("load-error");
    try {
      const response = await fetch("/api/library", { cache: "no-store" });
      if (!response.ok) throw new Error(`status ${response.status}`);
      library = await response.json();
      for (const source of library.sources) if (source.is_syncing) starting.delete(source.source_id);
      errorLine.hidden = true;
      render();
    } catch (error) {
      errorLine.textContent = "Couldn't read your synced data just now. Trying again in a few seconds.";
      errorLine.hidden = false;
    }
  }

  byId("sync-all").addEventListener("click", () => startSync(null));
  refresh();
  setInterval(() => {
    if (!document.hidden) refresh();
  }, REFRESH_MS);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });
})();
