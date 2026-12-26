// Keep the explorer's filters and selections local to one signed-in workspace.
export function createTraceExplorer({ api, esc, t, fmt, usd, traceRunStatus, githubPill, isAdmin, onHarvestTask }) {
  const endpoint = "observability/traces";
  const selected = new Set();
  const expanded = new Map();
  let filters = {}, pages = [], rows = [], next = null;
  let comparing = false, comparison = [], error = "", draft = "", generation = 0;

  function reset() {
    generation++;
    filters = {};
    pages = [];
    rows = [];
    comparison = [];
    next = null;
    comparing = false;
    draft = error = "";
    selected.clear();
    expanded.clear();
  }

  async function refresh() {
    const previous = JSON.stringify([rows, next, comparison, error]);
    const request = ++generation;
    const params = new URLSearchParams(filters);
    if (pages.length) params.set("before", pages.at(-1));
    try {
      const [page, result] = await Promise.all([
        api(endpoint + "?" + params),
        comparing ? api(endpoint + "/" + comparing, "POST", { tasks: [...selected] })
          .catch(err => { if (err.status === 404) return null; throw err; }) : { items: [] },
      ]);
      if (request !== generation) return;
      rows = page.items;
      next = page.next;
      comparison = result?.items || [];
      error = result ? "" : "teNoAccess";
      if (!result) {
        selected.clear();
        comparing = false;
      }
    } catch {
      if (request !== generation) return;
      rows = comparison = [];
      next = null;
      error = "teLoadError";
    }
    return previous !== JSON.stringify([rows, next, comparison, error]);
  }

  const link = (r, decId = "") =>
    `#thread/${encodeURIComponent(r.thread_id)}?trace=${encodeURIComponent(r.trace_id)}${decId ? `&decision=${encodeURIComponent(decId)}` : ""}`;
  function watchdogBadge(wd, { showUnavailable = false } = {}) {
    if (!wd) return "";
    if (wd.paused) {
      const cnt = Number(wd.action_count || 1);
      return `<span class="wd-badge" data-wd-level="paused">${esc(t("wdBadgePaused"))} · ${esc(fmt(cnt))}</span>`;
    }
    if (Number(wd.action_count || 0) > 0) {
      const actKey = wd.highest_action ? "wdAction_" + wd.highest_action : "";
      const actText = actKey ? " · " + t(actKey) : "";
      return `<span class="wd-badge" data-wd-level="intervened">${esc(t("wdBadgeIntervened"))} · ${esc(fmt(wd.action_count))}${esc(actText)}</span>`;
    }
    if (Number(wd.observed_count || 0) > 0) {
      return `<span class="wd-badge" data-wd-level="observed">${esc(t("wdBadgeObserved"))} · ${esc(fmt(wd.observed_count))}</span>`;
    }
    if (showUnavailable && wd.coverage && wd.coverage !== "full") {
      return `<span class="wd-badge" data-wd-level="unavailable">${esc(t("wdCoverage_" + wd.coverage))}</span>`;
    }
    return "";
  }
  const duration = ms => ms == null ? "—" : ms < 1000 ? fmt(ms) + " ms"
    : (ms >= 60000 ? Math.floor(ms / 60000) + t("teMinute") + " " : "")
      + fmt(Math.floor(ms % 60000 / 100) / 10) + t("teSecond");
  const metric = (r, key, format = fmt, partial = false) => {
    const value = r[key];
    if (value == null) return "—";
    const estimated = r.estimated && ["turns", "duration_ms"].includes(key);
    return (estimated ? "≈ " : "") + esc(format(value)) +
      (partial ? ` <small>${esc(t("tePartial"))}</small>` : "");
  };
  function runReport() {
    const labels = ["teTask", "model", "status", "traceDuration", "teTurns", "teRequests",
      "teTools", "teChildren", "input", "teCached", "teUncached", "teCache", "output", "teTokens", "estCost"];
    return `<div class="te-compare">
      <h3>${esc(t("teReportTitle"))}</h3><p>${esc(t("teRunNote"))}</p>
      <div class="tablewrap report-scroll" tabindex="0"><table id="run-report" aria-label="${esc(t("teReportTitle"))}">
      <thead><tr>${labels.map(label => `<th scope="col">${esc(t(label))}</th>`).join("")}</tr></thead>
      <tbody>${comparison.map(r => {
        const state = traceRunStatus(r.state, r.task_status, r.latest_run);
        const run = t("teRun").replace("{n}", fmt(r.number));
        const rate = r.input && r.cached_input != null && !r.cache_partial && !r.incomplete
          ? fmt(Math.round(1000 * r.cached_input / r.input) / 10) + "%" : "—";
        const date = new Date(r.queued_at * 1000).toLocaleString(document.documentElement.lang,
          {month:"short", day:"numeric", hour:"2-digit", minute:"2-digit", second:"2-digit"});
        const execLabel = r.executor_kind === "router" ? t("router") : r.agent;
        return `<tr><th scope="row"><a href="${esc(link(r, r.watchdog?.decision_id || ""))}" title="${esc(r.title)}">${esc(r.title)}</a>
          <small>${esc(run)} · ${esc(date)}</small></th>
          <td>${esc(r.model)}<small>${esc(execLabel)} · ${esc(r.effort || "—")}</small></td>
          <td>${esc(t(state))}${githubPill(r)}${watchdogBadge(r.watchdog, { showUnavailable: true })}</td><td>${metric(r, "duration_ms", duration)}</td>
          <td>${metric(r, "turns")}</td>
          <td>${metric(r,"model_requests",fmt,!r.requests_complete)} / ${metric(r,"model_calls")}</td>
          <td>${metric(r,"tool_calls")} / ${metric(r,"tool_failures")}</td><td>${metric(r,"children")}</td>
          <td>${metric(r,"input",fmt,r.incomplete)}</td>
          <td>${metric(r,"cached_input",fmt,r.cache_partial || r.incomplete)}</td>
          <td>${metric(r,"uncached_input",fmt,r.cache_partial || r.incomplete)}</td><td>${esc(rate)}</td>
          <td>${metric(r,"output",fmt,r.incomplete)}</td><td>${metric(r,"tokens",fmt,r.incomplete)}</td>
          <td>${metric(r,"estimated_usd",usd,r.price_partial || r.incomplete)}</td></tr>`;
      }).join("")}</tbody></table></div></div>`;
  }

  function compareTable() {
    if (!comparison.length) return "";
    if (comparing === "runs") return runReport();
    const metrics = [
      ["agent", "agent", r => esc(r.agent)],
      ["model", "model", r => esc(r.model)],
      ["task_status", "status", r => esc(t(r.task_status))],
      ["watchdog", "teWatchdog", r => watchdogBadge(r.watchdog, { showUnavailable: true }) || "—"],
      ["runs", "teRuns"], ["turns", "teTurns"],
      ["duration_ms", "traceDuration", r => metric(r, "duration_ms", duration)],
      ["tokens", "teTokens", r => metric(r, "tokens", fmt, r.partial)],
      ["input", "input", r => metric(r, "input", fmt, r.partial)],
      ["output", "output", r => metric(r, "output", fmt, r.partial)],
      ["cached_input", "cacheHit", r => metric(r, "cached_input", fmt, r.cache_partial)],
      ["uncached_input", "cacheMiss", r => metric(r, "uncached_input", fmt, r.cache_partial)],
      ["cache_rate", "teCache", r => !r.input || r.cached_input == null || r.cache_partial || r.partial
        ? "—" : fmt(Math.round(1000 * r.cached_input / r.input) / 10) + "%"],
      ["tool_calls", "calls"], ["tool_failures", "teFailures"],
      ["estimated_usd", "estCost", r => metric(r, "estimated_usd", usd, r.price_partial)],
    ];
    return `<div class="te-compare">
      <h3>${esc(t("teTable"))}</h3><p>${esc(t("teSummary"))}</p>
      <div class="tablewrap" tabindex="0"><table id="trace-comparison" style="--te-columns:${comparison.length}" aria-label="${esc(t("teTable"))}">
      <thead><tr><th scope="col">${esc(t("teMetric"))}</th>${comparison.map(r =>
        `<th scope="col"><div class="te-col">
          <a href="${esc(link(r))}">${esc(r.title)}</a>
          <button type="button" data-remove-task="${esc(r.task_id)}" aria-label="${esc(t("teRemove") + ' ' + r.title)}">×</button>
        </div><code>${esc(r.task_id.slice(0, 10))}</code></th>`).join("")}</tr></thead>
      <tbody>${metrics.map(([key, label, render]) => `<tr data-metric="${key}">
        <th scope="row">${esc(t(label))}</th>${comparison.map(r =>
          `<td>${render ? render(r) : metric(r, key)}</td>`).join("")}</tr>`).join("")}
      </tbody></table></div></div>`;
  }

  function cells(row, state, agent = "") {
    const date = new Date(row.queued_at * 1000);
    const locale = document.documentElement.lang;
    const color = { completed: "ok", failed: "error", running: "running", teWaited: "past" }[state] || "interrupted";
    return `<td><span class="obs-pill obs-trace-${color}">${esc(t(state))}</span>${githubPill(row)}${watchdogBadge(row.watchdog)}</td>
      <td>${agent ? `<span title="${esc(agent)}">${esc(agent)}</span>` : ""}
        <small title="${esc(row.model)}">${esc(row.model)}</small></td>
      <td>${esc(date.toLocaleDateString(locale))}<small>${esc(date.toLocaleTimeString(locale, {hour12:false}))}</small></td>
      <td>${metric(row, "turns")}</td><td>${metric(row, "tokens", fmt, row.incomplete)}</td>
      <td>${metric(row, "duration_ms", duration)}</td>`;
  }

  function runRow(task, run, index, hit) {
    const label = t("teRun").replace("{n}", fmt(index + 1));
    const state = traceRunStatus(run.state, task.task_status, index === task.runs - 1);
    const runAgentLabel = run.executor_kind === "router" ? t("router") : (run.agent || "");
    return `<tr data-trace-child class="${hit ? 'te-hit' : ''}">
      <td></td><td><div class="te-run">
        <a href="${esc(link({thread_id: task.thread_id, trace_id: run.trace_id}))}"
          title="${esc(t("teDetails"))}" aria-label="${esc(label + ' · ' + t("teDetails"))}">${esc(label)}</a>
        ${hit ? `<small>${esc(t("teMatch"))}</small>` : ""}</div>
        <div class="te-id"><code title="${esc(run.trace_id)}">${esc(run.trace_id)}</code>
        <button type="button" data-copy-trace="${esc(run.trace_id)}" aria-label="${esc(t("teCopy") + ' · ' + label)}" title="${esc(t("teCopy"))}">
          <svg viewBox="0 0 20 20" aria-hidden="true"><rect x="7" y="7" width="10" height="11" rx="2"/><path d="M4 13H3a1 1 0 0 1-1-1V3a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v1"/></svg>
        </button></div>
        ${!run.spans && !["running","queued"].includes(run.state) ? `<small>${esc(t("teMissing"))}</small>` : ""}</td>
      ${cells(run, state, runAgentLabel)}</tr>`;
  }

  function row(task) {
    const checked = selected.has(task.task_id);
    const query = filters.q?.trim().toLowerCase();
    const highlight = task.traces.some(run => !run.matched || (query && run.trace_id.includes(query)));
    const open = expanded.get(task.task_id) ?? highlight;
    const count = t(task.runs === 1 ? "teOneRun" : "teRunCount").replace("{n}", fmt(task.runs));
    return `<tr data-trace-row="${esc(task.task_id)}" class="${checked ? 'te-selected' : ''}">
      <td><input type="checkbox" data-trace-task="${esc(task.task_id)}"
        aria-label="${esc(t("teChoose") + ' ' + task.title)}" ${checked ? "checked" : selected.size >= 20 ? "disabled" : ""}></td>
      <td><button type="button" data-toggle-task="${esc(task.task_id)}" aria-expanded="${open}" title="${esc(task.title)}">
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>
        <span>${esc(task.title)}</span><small>${esc(count)} · ${esc(task.task_id.slice(0,10))}</small>
      </button>${isAdmin?.() ? `<button type="button" class="te-harvest-btn" data-harvest-trace-task="${esc(task.task_id)}" title="${esc(t("evalHarvestBtn"))}">${esc(t("evalHarvestBtn"))}</button>` : ""}</td>
      ${cells(task, task.task_status, task.agent)}</tr>
      ${open ? task.traces.map((run, i) => runRow(task, run, i, highlight && run.matched)).join("") : ""}`;
  }

  function html() {
    const button = (action, label, disabled, id = "") =>
      `<button type="button" data-trace-action="${action}" ${id ? `id="${id}"` : ""} ${disabled ? "disabled" : ""}>${esc(label)}</button>`;
    const options = (items, name) => items.map(([v, key]) =>
      `<option value="${v}" ${(filters[name] || "") === v ? "selected" : ""}>${esc(t(key))}</option>`).join("");
    const states = ["queued","running","waiting","awaiting_children","completed","failed"];
    const filtered = filters.q || filters.state || filters.days || filters.watchdog || pages.length;
    return `<div class="te-heading">
      <div><h2>${esc(t("teTitle"))}</h2><small>${esc(t(selected.size >= 20 ? "teLimit" : "teHint"))}</small></div>
      <div class="te-actions">${selected.size ? button("clear", t("teClear")) : ""}
      ${button("runs", t("teReport"), !selected.size, "compare-runs")}
      ${button("compare", t("teCompare") + (selected.size ? ` (${selected.size})` : ""), selected.size < 2, "compare-traces")}</div>
    </div>
    ${error ? `<p role="alert">${esc(t(error))}</p>` : ""}
    ${compareTable()}
    <form id="trace-filters" role="search">
      <input type="search" id="trace-search" name="q" maxlength="200" value="${esc(draft)}" placeholder="${esc(t("tePlaceholder"))}" aria-label="${esc(t("teQuery"))}" title="${esc(t("teQuery"))}">
      <select name="state" aria-label="${esc(t("status"))}">${options([["","teState"], ...states.map(s => [s,s])], "state")}</select>
      <select name="days" aria-label="${esc(t("tePeriod"))}">${options([["","teAll"],["1","teDay"],["7","teWeek"],["30","teMonth"]], "days")}</select>
      <select name="watchdog" aria-label="${esc(t("teWatchdog"))}">${options([["","teWdAll"],["intervened","teWdIntervened"],["paused","teWdPaused"],["observed","teWdObserved"]], "watchdog")}</select>
      <button type="submit">${esc(t("teSearch"))}</button>
      ${filtered ? button("reset", t("teReset")) : ""}
    </form>
    ${rows.length ? `<div class="tablewrap" tabindex="0"><table class="te-list" aria-label="${esc(t("teTitle"))}">
      <thead><tr><th aria-label="${esc(t("teChoose"))}"></th>${["teTask","status","agent","teTime","teTurns","teTokens","traceDuration"].map(k =>
        `<th scope="col">${esc(t(k))}</th>`).join("")}</tr></thead>
      <tbody>${rows.map(row).join("")}</tbody></table></div>`
      : error ? "" : `<div class="te-empty" role="status">${filtered ? `<strong>${esc(t("teEmpty"))}</strong><br>${esc(t("teNoResults"))}` : esc(t("teNone"))}</div>`}
    <div class="te-foot"><small>${esc(t("teLegend"))}</small>
      ${pages.length || next ? `<div class="te-actions">${button("prev",t("tePrev"),!pages.length)}
      ${esc(t("tePage").replace("{n}",fmt(pages.length+1)))}${button("next",t("teNext"),!next)}</div>` : ""}
    </div>`;
  }

  function render() {
    return `<div id="trace-explorer">${html()}</div>`;
  }

  async function handle(event) {
    const target = event.target;
    let area = target.closest("#trace-explorer");
    if (!area) return;
    const toggle = target.closest("[data-toggle-task]");
    if (toggle) {
      const id = toggle.dataset.toggleTask;
      expanded.set(id, toggle.getAttribute("aria-expanded") !== "true");
      area.innerHTML = html();
      area.querySelector(`[data-toggle-task="${CSS.escape(id)}"]`)?.focus({preventScroll:true});
      return;
    }
    const copy = target.closest("[data-copy-trace]");
    if (copy) {
      try {
        await navigator.clipboard.writeText(copy.dataset.copyTrace);
        const icon = copy.innerHTML;
        copy.textContent = "✓";
        copy.disabled = true;
        setTimeout(() => { copy.innerHTML = icon; copy.disabled = false; }, 1400);
      } catch {
        window.getSelection()?.selectAllChildren(copy.previousElementSibling);
      }
      return;
    }
    const harvestBtn = target.closest("[data-harvest-trace-task]");
    if (harvestBtn && event.type === "click" && onHarvestTask) {
      harvestBtn.disabled = true;
      try {
        await onHarvestTask(harvestBtn.dataset.harvestTraceTask);
      } finally {
        if (harvestBtn.isConnected) harvestBtn.disabled = false;
      }
      return;
    }
    const action = target.closest("[data-trace-action]")?.dataset.traceAction;
    const field = target.closest("[data-trace-task]");
    const remove = target.closest("[data-remove-task]");
    if (event.type === "submit" || (target.matches("#trace-filters select") && event.type === "change")) {
      expanded.clear();
      filters = Object.fromEntries(new FormData(area.querySelector("form")));
      if (!filters.days) delete filters.days;
      if (!filters.watchdog) delete filters.watchdog;
      pages = [];
    } else if ((field && event.type === "change") || remove) {
      const id = field?.dataset.traceTask || remove.dataset.removeTask;
      if (field?.checked) selected.add(id);
      else selected.delete(id);
      if (selected.size < (comparing === "runs" ? 1 : 2)) comparing = false;
    } else if (action === "next") pages.push(next);
    else if (action === "prev") pages.pop();
    else if (action === "reset") {
      expanded.clear();
      filters = {};
      draft = "";
      pages = [];
    } else if (action === "clear") {
      selected.clear();
      comparing = false;
    } else if (action === "compare" || action === "runs") comparing = action;
    else return;

    if ((action === "clear" || field || remove) && !comparing) {
      comparison = [];
      generation++;
    } else {
      target.closest("button")?.setAttribute("disabled", "");
      await refresh();
      // A workspace event can redraw the entire page while the request is in flight.
      area = document.getElementById("trace-explorer");
    }
    if (area) {
      area.innerHTML = html();
      if (field) area.querySelector(`[data-trace-row="${CSS.escape(field.closest("tr").dataset.traceRow)}"] input`)?.focus({preventScroll:true});
      if (action === "compare" || action === "runs") area.querySelector(".te-compare")?.scrollIntoView({block:"nearest"});
    }
  }
  return { render, refresh, reset, handle, input: value => { draft = value; } };
}
