function workerStatePill(state, t, esc) {
  const keyMap = {
    idle: "obsWorkerStateIdle",
    busy: "obsWorkerStateBusy",
    draining: "obsWorkerStateDraining",
    stale: "obsWorkerStateStale",
  };
  const cls = ["idle", "busy", "draining", "stale"].includes(state) ? state : "idle";
  return `<span class="obs-pill obs-worker-${esc(cls)}" data-worker-state="${esc(cls)}">${esc(t(keyMap[cls] || "obsWorkerStateIdle"))}</span>`;
}

function channelStatusPill(status, t, esc) {
  const keyMap = {
    ok: "obsChannelStatusOk",
    error: "obsChannelStatusError",
    disabled: "obsChannelStatusDisabled",
  };
  const cls = ["ok", "error", "disabled"].includes(status) ? status : "ok";
  return `<span class="obs-pill obs-channel-${esc(cls)}" data-channel-status="${esc(cls)}">${esc(t(keyMap[cls] || "obsChannelStatusOk"))}</span>`;
}

function traceStatusPill(status, t, esc) {
  const keyMap = {
    ok: "traceStatusOk",
    error: "traceStatusError",
    interrupted: "traceStatusInterrupted",
    running: "traceStatusRunning",
    superseded: "traceStatusSuperseded",
  };
  const cls = Object.hasOwn(keyMap, status) ? status : "ok";
  return `<span class="obs-pill obs-trace-${esc(cls)}" data-span-status="${esc(cls)}">${esc(t(keyMap[cls]))}</span>`;
}

export function observabilityPage({ state, admin, t, esc, icon, fmt, errorText, explorer }) {
  const q = state?.queue || {};
  const w = state?.workers || { items: [] };
  const cooldowns = state?.cooldowns || [];
  const channels = state?.channels || [];
  const tr = state?.traces || {};
  const sec = t("obsSecondsSuffix");
  const day = t("obsDaysSuffix");

  const metricCard = (label, value, attr = "") =>
    `<div class="obs-gauge-item" ${attr}><small>${esc(label)}</small><b>${esc(value)}</b></div>`;

  const workerRows = (w.items || [])
    .map((item) => {
      let runCell = "—";
      if (item.active_run) {
        const code = `<code data-active-run="${esc(item.active_run)}">${esc(item.active_run)}</code>`;
        runCell = item.active_thread_id
          ? `<a href="#thread/${esc(item.active_thread_id)}">${code}</a>`
          : code;
      } else if (item.has_active_run) {
        runCell = `<span class="obs-private-run">${esc(t("obsActiveRunPrivate"))}</span>`;
      }
      const hostCell = admin
        ? `<td>${esc(item.hostname || "—")}${item.pid != null ? ` <small>PID ${esc(item.pid)}</small>` : ""}</td>`
        : "";
      const wdMode = item.watchdog_mode || "enforce";
      return `<tr data-obs-worker-row="${esc(item.worker_id)}">
        <td><strong>${esc(item.worker_id)}</strong><small>#${esc(String(item.instance || "").slice(0, 12))}</small></td>
        <td><span class="scope-badge ${item.managed ? "scope-system" : "scope-personal"}">${esc(t(item.managed ? "obsWorkerManaged" : "obsWorkerStandalone"))}</span></td>
        <td><span class="wd-badge" data-wd-level="mode" data-worker-watchdog-mode="${esc(wdMode)}">${esc(t("watchdogMode_" + wdMode))}</span></td>
        <td>${workerStatePill(item.state, t, esc)}</td>
        <td>${runCell}</td>
        <td>${esc(String(item.heartbeat_age_seconds ?? 0) + sec)}</td>
        ${hostCell}
      </tr>`;
    })
    .join("");

  const cooldownRows = cooldowns
    .map(
      (c) => `<tr data-obs-cooldown-row>
        <td><strong>${esc(c.connection_name)}</strong></td>
        <td><code>${esc(c.model)}</code></td>
        <td>${esc(errorText(c.reason))}</td>
        <td>${esc(String(c.remaining_seconds ?? 0) + sec)}</td>
      </tr>`,
    )
    .join("");

  const channelRows = channels
    .map((ch) => {
      const repos = (ch.repositories || [])
        .map((r) => `<span class="repo-chip">${esc(r)}</span>`)
        .join(" ");
      const errNote = ch.error ? `<small class="obs-error-inline">${esc(errorText(ch.error))}</small>` : "";
      return `<tr data-obs-channel-row="${esc(ch.name)}">
        <td><strong>${esc(ch.name)}</strong><small>${esc(ch.provider)}</small>${errNote}</td>
        <td>${channelStatusPill(ch.status, t, esc)}</td>
        <td><div class="obs-repo-chips">${repos}</div></td>
        <td>${esc(String(ch.lag_seconds ?? 0) + sec)}</td>
      </tr>`;
    })
    .join("");

  return `<div class="connections-page observability-page" data-observability-page>
    <div class="connections-title">
      <h1>${esc(t("observability"))}</h1>
      <button type="button" class="obs-refresh-btn" data-refresh-observability>${icon("refresh")}${esc(t("refreshObservability"))}</button>
    </div>
    <p class="settings-intro">${esc(t("observabilityIntro"))}</p>
    ${admin ? "" : `<p class="read-only-note">${esc(t("readOnlyNotice"))}</p>`}

    ${explorer}
    <h2 class="connection-list-title">${esc(t("obsQueueSection"))}</h2>
    <div class="metrics obs-metrics-grid" data-obs-queue>
      ${metricCard(t("obsQueuedRuns"), fmt(q.queued ?? 0), 'data-obs-gauge="queued"')}
      ${metricCard(t("obsRunningRuns"), fmt(q.running ?? 0), 'data-obs-gauge="running"')}
      ${metricCard(t("obsAwaitingChildren"), fmt(q.awaiting_children ?? 0), 'data-obs-gauge="awaiting_children"')}
      ${metricCard(t("obsWaitingTasks"), fmt(q.waiting_tasks ?? 0), 'data-obs-gauge="waiting_tasks"')}
      ${metricCard(t("obsOldestQueued"), String(q.oldest_queued_seconds ?? 0) + sec, 'data-obs-gauge="oldest_queued"')}
      ${metricCard(t("obsUncertainWrites"), fmt(q.uncertain_writes ?? 0), 'data-obs-gauge="uncertain_writes"')}
    </div>

    <h2 class="connection-list-title">${esc(t("obsWatchdogSection"))}</h2>
    <div class="metrics obs-metrics-grid" data-obs-watchdog>
      ${metricCard(t("obsWatchdogWaiting"), fmt(q.watchdog_waiting_tasks ?? 0), 'data-obs-gauge="watchdog_waiting_tasks"')}
      ${metricCard(t("obsWatchdogObserved24h"), fmt(tr.watchdog_observed_24h ?? 0), 'data-obs-gauge="watchdog_observed_24h"')}
      ${metricCard(t("obsWatchdogIntervened24h"), fmt(tr.watchdog_intervened_24h ?? 0), 'data-obs-gauge="watchdog_intervened_24h"')}
      ${metricCard(t("obsWatchdogPaused24h"), fmt(tr.watchdog_paused_24h ?? 0), 'data-obs-gauge="watchdog_paused_24h"')}
    </div>

    <h2 class="connection-list-title">${esc(t("obsWorkersSection"))} <small>${esc(w.live ?? 0)} / ${esc(w.total ?? 0)}</small></h2>
    <div class="tablewrap" data-obs-workers>
      ${
        workerRows
          ? `<table><thead><tr>
              <th>${esc(t("obsWorkerId"))}</th>
              <th>${esc(t("obsWorkerMode"))}</th>
              <th>${esc(t("obsWorkerWatchdogMode"))}</th>
              <th>${esc(t("obsWorkerState"))}</th>
              <th>${esc(t("obsWorkerActiveRun"))}</th>
              <th>${esc(t("obsWorkerHeartbeatAge"))}</th>
              ${admin ? `<th>${esc(t("obsWorkerHostPid"))}</th>` : ""}
            </tr></thead><tbody>${workerRows}</tbody></table>`
          : `<p class="empty">${esc(t("obsNoWorkers"))}</p>`
      }
    </div>

    <h2 class="connection-list-title">${esc(t("obsCooldownsSection"))} <small>${esc(cooldowns.length)}</small></h2>
    <div class="tablewrap" data-obs-cooldowns>
      ${
        cooldownRows
          ? `<table><thead><tr>
              <th>${esc(t("obsCooldownConnection"))}</th>
              <th>${esc(t("model"))}</th>
              <th>${esc(t("obsCooldownReason"))}</th>
              <th>${esc(t("obsCooldownRemaining"))}</th>
            </tr></thead><tbody>${cooldownRows}</tbody></table>`
          : `<p class="empty">${esc(t("obsNoCooldowns"))}</p>`
      }
    </div>

    <h2 class="connection-list-title">${esc(t("obsChannelsSection"))} <small>${esc(channels.length)}</small></h2>
    <div class="tablewrap" data-obs-channels>
      ${
        channelRows
          ? `<table><thead><tr>
              <th>${esc(t("name"))}</th>
              <th>${esc(t("status"))}</th>
              <th>${esc(t("channels"))}</th>
              <th>${esc(t("obsChannelLag"))}</th>
            </tr></thead><tbody>${channelRows}</tbody></table>`
          : `<p class="empty">${esc(t(admin ? "noChannels" : "noAuthorizedChannels"))}</p>`
      }
    </div>

    <h2 class="connection-list-title">${esc(t("obsTracesSection"))}</h2>
    <div class="metrics obs-metrics-grid" data-obs-traces>
      ${metricCard(t("obsSpans24h"), fmt(tr.spans_24h ?? 0))}
      ${metricCard(t("obsErrorSpans24h"), fmt(tr.error_spans_24h ?? 0))}
      ${metricCard(t("obsEmptyVfs24h"), fmt(tr.empty_vfs_24h ?? 0))}
      ${metricCard(t("obsSpanRetention"), String(tr.span_retention_days ?? 90) + day)}
      ${metricCard(t("obsPayloadRetention"), String(tr.payload_retention_days ?? 30) + day)}
      ${metricCard(t("obsOtelExport"), t(tr.otel_log_export_enabled ? "obsOtelEnabled" : "obsOtelDisabled"))}
    </div>
  </div>`;
}

function stageLabel(span, t) {
  const op = span.operation;
  const st = span.stage || "";
  if (op === "watchdog") return t("teWatchdog");
  if (op === "invoke_agent" && st === "run") return t("traceStageRun");
  if (op === "invoke_agent" && st.startsWith("sub:")) return t("traceStageSubagent") + " · " + st.slice(4);
  if (op === "execute_tool") return t("traceStageTool");
  if (st === "router") return t("traceStageRouter");
  if (st === "decision") return t("traceStageDecision");
  if (st === "embedding") return t("traceStageEmbedding");
  if (st === "grader") return t("traceStageGrader");
  if (st === "fallback") return t("traceStageFallback");
  if (st.startsWith("sub:")) return t("traceStageSubagent") + " · " + st.slice(4);
  return t("traceStageAgent");
}

function formatMs(ms) {
  if (ms == null) return "—";
  const num = Number(ms);
  if (!Number.isFinite(num)) return "—";
  return num >= 1000 ? (num / 1000).toFixed(2) + "s" : Math.round(num) + "ms";
}

function conciseSpanErrorBadge(span, errorText) {
  const attrs = span.attributes || {};
  const errObj = attrs["agentos.error"];
  const httpCode = errObj?.http_status ?? attrs["http.response.status_code"];
  const provCode = errObj?.provider_code || errObj?.provider_type;
  const excType = errObj?.exception_type || attrs["error.type"];
  if (httpCode != null && provCode) return `HTTP ${httpCode} · ${provCode}`;
  if (httpCode != null) return `HTTP ${httpCode}`;
  if (span.error_code === "invalid_tool" && provCode) return `invalid_tool · ${provCode}`;
  if (span.error_code === "model_output_truncated" && errObj?.finish_reason) {
    return `truncated · ${errObj.finish_reason}`;
  }
  if (excType && span.error_code === "model_failed") return String(excType);
  if (span.error_code) return errorText ? errorText(span.error_code) : span.error_code;
  return excType ? String(excType) : "";
}

function spanAnomalies(span, t, esc, errorText) {
  const attrs = span.attributes || {};
  const badges = [];
  if (attrs["agentos.vfs.empty_result"] === true) {
    badges.push(
      `<span class="obs-pill trace-anomaly-warn" data-trace-anomaly="empty_result">${esc(t("traceAnomalyEmptyResult"))}</span>`,
    );
  }
  const downgrades = Number(attrs["agentos.downgrade_count"] || 0);
  if (downgrades > 0) {
    badges.push(
      `<span class="obs-pill trace-anomaly-info" data-trace-anomaly="downgrade">${esc(t("traceAnomalyDowngrade").replace("{count}", String(downgrades)))}</span>`,
    );
  }
  const retries = Number(attrs["agentos.retry_count"] || 0);
  if (retries > 0) {
    badges.push(
      `<span class="obs-pill trace-anomaly-warn" data-trace-anomaly="retry">${esc(t("traceAnomalyRetry").replace("{count}", String(retries)))}</span>`,
    );
  }
  if (attrs["agentos.fallback_used"] === true || attrs["agentos.fallback_from"] || span.stage === "fallback") {
    badges.push(
      `<span class="obs-pill trace-anomaly-info" data-trace-anomaly="fallback">${esc(t("traceAnomalyFallback"))}</span>`,
    );
  }
  if (attrs["agentos.watchdog.slow_call"] === true) {
    badges.push(
      `<span class="wd-badge" data-wd-level="slow" data-trace-anomaly="slow_call">${esc(t("wdBadgeSlow"))}</span>`,
    );
  }
  const wdSpanAct = attrs["agentos.watchdog.delivered_action"] || attrs["agentos.watchdog.action"];
  if (wdSpanAct) {
    badges.push(
      `<span class="wd-badge" data-wd-level="intervened" data-watchdog-action="${esc(wdSpanAct)}">${esc(t("wdAction_" + wdSpanAct))}</span>`,
    );
  }
  if (span.status === "error" && (span.error_code || attrs["agentos.error"])) {
    const label = span.error_code ? errorText(span.error_code) : conciseSpanErrorBadge(span, errorText);
    const httpCode = attrs["agentos.error"]?.http_status ?? attrs["http.response.status_code"];
    const labelStr = String(label || "");
    const prefix =
      httpCode != null && !labelStr.startsWith(`HTTP ${httpCode}`)
        ? `HTTP ${httpCode}${labelStr ? " · " : ""}`
        : "";
    const badgeText = `${prefix}${labelStr}`.trim();
    if (badgeText) {
      badges.push(
        `<span class="obs-pill obs-trace-error" data-trace-anomaly="error">${esc(badgeText)}</span>`,
      );
    }
  }
  return badges.join("");
}

function spanMetricsLine(span, t, esc, fmt) {
  const attrs = span.attributes || {};
  const chips = [];
  chips.push(`<span>${esc(t("traceDuration"))} <b>${esc(formatMs(span.duration_ms))}</b></span>`);

  if (span.operation === "chat" || span.operation === "decision" || span.operation === "embeddings") {
    if (attrs["agentos.timing.first_data_ms"] != null) {
      chips.push(`<span>${esc(t("traceTtft"))} <b>${esc(formatMs(attrs["agentos.timing.first_data_ms"]))}</b></span>`);
    }
    if (attrs["agentos.timing.first_reasoning_ms"] != null) {
      chips.push(
        `<span>${esc(t("traceReasoningStart"))} <b>${esc(formatMs(attrs["agentos.timing.first_reasoning_ms"]))}</b></span>`,
      );
    }
    if (attrs["agentos.timing.first_content_ms"] != null) {
      chips.push(
        `<span>${esc(t("traceContentStart"))} <b>${esc(formatMs(attrs["agentos.timing.first_content_ms"]))}</b></span>`,
      );
    }
    const inTok = attrs["gen_ai.usage.input_tokens"];
    const outTok = attrs["gen_ai.usage.output_tokens"];
    if (inTok != null || outTok != null) {
      chips.push(`<span>${esc(t("traceTokensInOut"))} <b>${esc(fmt(inTok ?? 0))} / ${esc(fmt(outTok ?? 0))}</b></span>`);
    }
    const cachedTok = attrs["gen_ai.usage.cache_read_input_tokens"] ?? attrs["agentos.usage.cached_input_tokens"];
    if (inTok != null && Number(inTok) > 0 && cachedTok != null) {
      const pct = Math.round((Number(cachedTok) / Number(inTok)) * 100);
      chips.push(`<span>${esc(t("traceCacheRatio"))} <b>${esc(pct + "%")}</b></span>`);
    }
    if (attrs["agentos.budget.remaining_calls"] != null) {
      chips.push(`<span>${esc(t("traceBudgetLeft"))} <b>${esc(fmt(attrs["agentos.budget.remaining_calls"]))}</b></span>`);
    }
  } else if (span.operation === "execute_tool") {
    const vfsBits = [
      attrs["agentos.vfs.path"],
      attrs["agentos.vfs.pattern"] && `pattern=${attrs["agentos.vfs.pattern"]}`,
      attrs["agentos.vfs.glob"] && `glob=${attrs["agentos.vfs.glob"]}`,
    ].filter(Boolean);
    if (vfsBits.length) {
      chips.push(`<code>${esc(vfsBits.join(" · "))}</code>`);
    }
  }
  return chips.join("");
}

function formatPayloadJson(val) {
  if (
    val &&
    typeof val === "object" &&
    !Array.isArray(val) &&
    val._truncated === true &&
    typeof val._preview === "string"
  ) {
    return val._preview;
  }
  return typeof val === "string" ? val : JSON.stringify(val, null, 2);
}

function formatRecoveryActionLabel(ev, t) {
  const act = String(ev?.recovery_action || "");
  if (act.startsWith("downgrade:")) {
    return t("traceRecoveryDowngrade").replace("{feature}", () => act.slice(10));
  }
  if (act.startsWith("fallback:")) {
    return t("traceRecoveryFallback").replace("{model}", () => act.slice(9));
  }
  if (ev?.will_retry) {
    const wait = Number(ev.wait_seconds || 0);
    return wait > 0
      ? t("traceRecoveryRetry").replace("{wait}", () => String(wait))
      : t("traceRecoveryRetryImmediate");
  }
  return t("traceRecoveryTerminal");
}

function renderSpanDiagnostics(span, openSet, t, esc, errorText) {
  const attrs = span.attributes || {};
  const errObj = attrs["agentos.error"];
  const rawRecovery =
    Array.isArray(attrs["agentos.recovery_events"]) && attrs["agentos.recovery_events"].length
      ? attrs["agentos.recovery_events"]
      : Array.isArray(attrs["agentos.retries"])
        ? attrs["agentos.retries"]
        : [];
  const hasError =
    span.status === "error" &&
    Boolean(errObj || span.error_code || span.payload?.error_detail);
  if (!hasError && !rawRecovery.length) return "";

  const diagId = "trace-diag-" + span.span_id;
  const explicitlyClosed = openSet?.has("closed:" + diagId);
  const isOpen = explicitlyClosed ? false : Boolean(openSet?.has(diagId) || hasError);
  const openAttr = isOpen ? " open" : "";
  const summaryLabel = hasError
    ? t("traceErrorDiagnosticToggle")
    : t("traceRecoveryToggle").replace("{count}", String(rawRecovery.length));

  const sections = [];
  if (hasError) {
    const codeVal = errObj?.error_code || span.error_code || "";
    const clsVal = errObj?.failure_class || "";
    const httpVal = errObj?.http_status ?? attrs["http.response.status_code"];
    const excVal = errObj?.exception_type || attrs["error.type"] || "";
    const phaseKey = errObj?.phase ? "tracePhase_" + errObj.phase : "";
    const phaseVal = phaseKey && t(phaseKey) !== phaseKey ? t(phaseKey) : (errObj?.phase || "");
    const upstreamBits = [errObj?.provider_type, errObj?.provider_code]
      .filter((v, idx, arr) => v && arr.indexOf(v) === idx);
    const reqId = errObj?.request_id || "";
    const finReason = errObj?.finish_reason || "";
    const summaryText =
      errObj?.summary || (span.error_code ? errorText(span.error_code) : "");

    const metaRows = [];
    if (codeVal) metaRows.push(`<span><small>${esc(t("traceErrorCodeLabel"))}</small><code>${esc(codeVal)}</code></span>`);
    if (clsVal) metaRows.push(`<span><small>${esc(t("traceErrorClassLabel"))}</small><code>${esc(clsVal)}</code></span>`);
    if (httpVal != null) metaRows.push(`<span><small>${esc(t("traceErrorHttpLabel"))}</small><b>${esc(String(httpVal))}</b></span>`);
    if (excVal) metaRows.push(`<span><small>${esc(t("traceErrorExceptionLabel"))}</small><code>${esc(excVal)}</code></span>`);
    if (phaseVal) metaRows.push(`<span><small>${esc(t("traceErrorPhaseLabel"))}</small><span>${esc(phaseVal)}</span></span>`);
    if (upstreamBits.length) metaRows.push(`<span><small>${esc(t("traceErrorUpstreamLabel"))}</small><code>${esc(upstreamBits.join(" / "))}</code></span>`);
    if (reqId) metaRows.push(`<span><small>${esc(t("traceErrorRequestIdLabel"))}</small><code>${esc(reqId)}</code></span>`);
    if (finReason) metaRows.push(`<span><small>${esc(t("traceErrorFinishReasonLabel"))}</small><code>${esc(finReason)}</code></span>`);

    const rawId = "trace-errraw-" + span.span_id;
    const rawOpen = openSet?.has(rawId) ? " open" : "";
    const rawDetailHtml = span.payload?.error_detail
      ? `<details class="trace-error-raw" id="${esc(rawId)}" data-error-raw${rawOpen}>
          <summary>${esc(t("traceErrorRawToggle"))}</summary>
          <pre>${esc(formatPayloadJson(span.payload.error_detail))}</pre>
        </details>`
      : span.payload_pruned
        ? `<p class="trace-pruned-note" data-error-detail-pruned="true">${esc(t("traceErrorDetailPruned"))}</p>`
        : "";

    sections.push(`<div class="trace-error-card" data-error-diagnostic="${esc(span.span_id)}">
      <strong>${esc(t("traceErrorHeading"))}</strong>
      ${metaRows.length ? `<div class="trace-error-meta">${metaRows.join("")}</div>` : ""}
      ${summaryText ? `<div class="trace-error-summary" data-error-summary><small>${esc(t("traceErrorMessageLabel"))}</small><p>${esc(summaryText)}</p></div>` : ""}
      ${rawDetailHtml}
    </div>`);
  }

  if (rawRecovery.length) {
    const itemsHtml = rawRecovery
      .map((ev, idx) => {
        const attNum = ev.attempt ?? idx + 1;
        const modelStr = ev.model ? `<code>${esc(ev.model)}</code>` : "";
        const httpStr = ev.http_status != null ? `<span class="obs-pill trace-anomaly-warn">HTTP ${esc(String(ev.http_status))}</span>` : "";
        const codeStr = ev.error ? `<code>${esc(ev.error)}</code>` : "";
        const provStr = ev.provider_code ? `<code>${esc(ev.provider_code)}</code>` : "";
        const excStr = ev.exception_type ? `<small>${esc(ev.exception_type)}</small>` : "";
        const actionText = formatRecoveryActionLabel(ev, t);
        const actionCls = ev.will_retry ? "trace-recovery-action is-retry" : "trace-recovery-action is-terminal";
        return `<li class="trace-recovery-item" data-recovery-attempt="${esc(String(attNum))}">
          <div class="trace-recovery-head">
            <b>#${esc(String(attNum))}</b>
            ${modelStr}
            ${httpStr}
            ${codeStr}
            ${provStr}
            ${excStr}
            <span class="${actionCls}">${esc(actionText)}</span>
          </div>
          ${ev.summary ? `<p class="trace-recovery-summary">${esc(ev.summary)}</p>` : ""}
        </li>`;
      })
      .join("");
    sections.push(`<div class="trace-recovery-card" data-recovery-timeline="${esc(span.span_id)}">
      <strong>${esc(t("traceRecoveryHeading"))}</strong>
      <ol class="trace-recovery-list">${itemsHtml}</ol>
    </div>`);
  }

  return `<details class="trace-span-diagnostic" id="${esc(diagId)}" data-span-diagnostic="${esc(span.span_id)}"${openAttr}>
    <summary>${esc(summaryLabel)}</summary>
    ${sections.join("")}
  </details>`;
}

function renderSpanPayload(span, openSet, t, esc) {
  if (!span.has_payload && !span.payload_pruned) return "";
  const detId = "trace-payload-" + span.span_id;
  const openAttr = openSet?.has(detId) ? " open" : "";
  if (span.payload_pruned) {
    return `<details class="trace-span-payload" id="${esc(detId)}" data-payload-pruned="true"${openAttr}>
      <summary>${esc(t("tracePayloadToggle"))}</summary>
      <p class="trace-pruned-note">${esc(t("tracePayloadPruned"))}</p>
    </details>`;
  }
  const pl = span.payload;
  if (!pl) return "";
  const blocks = [];
  if (pl.truncated) {
    blocks.push(`<div class="trace-truncated-note"><span class="obs-pill trace-anomaly-warn">${esc(t("tracePayloadTruncated"))}</span></div>`);
  }
  if (pl.reasoning_content) {
    blocks.push(
      `<div class="trace-payload-block"><strong>${esc(t("traceReasoningHeading"))}</strong><pre class="trace-reasoning-box">${esc(pl.reasoning_content)}</pre></div>`,
    );
  }
  if (Array.isArray(pl.input_delta) && pl.input_delta.length) {
    const heading = t("traceInputDeltaHeading")
      .replace("{count}", String(pl.input_delta.length))
      .replace("{prior}", String(pl.prior_message_count ?? 0));
    blocks.push(
      `<div class="trace-payload-block"><strong>${esc(heading)}</strong><pre>${esc(JSON.stringify(pl.input_delta, null, 2))}</pre></div>`,
    );
  } else if (pl.input_delta && typeof pl.input_delta === "object") {
    const heading = t("traceInputDeltaHeading")
      .replace("{count}", "1")
      .replace("{prior}", String(pl.prior_message_count ?? 0));
    blocks.push(
      `<div class="trace-payload-block"><strong>${esc(heading)}</strong><pre>${esc(formatPayloadJson(pl.input_delta))}</pre></div>`,
    );
  }
  if (pl.content) {
    blocks.push(
      `<div class="trace-payload-block"><strong>${esc(t("traceOutputHeading"))}</strong><pre>${esc(pl.content)}</pre></div>`,
    );
  }
  if (pl.tool_args != null) {
    blocks.push(
      `<div class="trace-payload-block"><strong>${esc(t("traceToolArgsHeading"))}</strong><pre>${esc(formatPayloadJson(pl.tool_args))}</pre></div>`,
    );
  }
  if (pl.tool_result != null) {
    blocks.push(
      `<div class="trace-payload-block"><strong>${esc(t("traceToolResultHeading"))}</strong><pre>${esc(formatPayloadJson(pl.tool_result))}</pre></div>`,
    );
  }
  if (!blocks.length) return "";
  return `<details class="trace-span-payload" id="${esc(detId)}"${openAttr}>
    <summary>${esc(t("tracePayloadToggle"))}</summary>
    ${blocks.join("")}
  </details>`;
}

function buildSpanTreeOrder(spans) {
  const byId = new Map(spans.map((s) => [s.span_id, s]));
  const childrenByParent = new Map();
  const roots = [];
  for (const s of spans) {
    const p = s.parent_span_id;
    if (p && byId.has(p)) {
      if (!childrenByParent.has(p)) childrenByParent.set(p, []);
      childrenByParent.get(p).push(s);
    } else {
      roots.push(s);
    }
  }
  const ordered = [];
  const visited = new Set();
  function walk(node, depth) {
    if (visited.has(node.span_id)) return;
    visited.add(node.span_id);
    ordered.push({ span: node, depth });
    for (const child of childrenByParent.get(node.span_id) || []) {
      walk(child, Math.min(depth + 1, 6));
    }
  }
  for (const r of roots) walk(r, 0);
  for (const s of spans) if (!visited.has(s.span_id)) walk(s, 0);
  return ordered;
}

function renderSpanWaterfall(spans, openSet, t, esc, fmt, errorText) {
  if (!spans?.length) return "";
  const minStart = Math.min(...spans.map((s) => Number(s.started_at || 0)));
  const maxEnd = Math.max(
    ...spans.map((s) => Number(s.ended_at ?? (Number(s.started_at || 0) + Number(s.duration_ms || 0) / 1000))),
  );
  const totalWindow = Math.max(0.001, maxEnd - minStart);
  const ordered = buildSpanTreeOrder(spans);

  return `<ol class="trace-waterfall">${ordered
    .map(({ span, depth }) => {
      const st = Number(span.started_at || minStart);
      const en = Number(span.ended_at ?? st + Number(span.duration_ms || 0) / 1000);
      const leftPct = Math.min(96, Math.max(0, ((st - minStart) / totalWindow) * 100));
      const widthPct = Math.min(100 - leftPct, Math.max(2, ((en - st) / totalWindow) * 100));
      return `<li class="trace-span-row" data-span-id="${esc(span.span_id)}" data-span-op="${esc(span.operation)}" style="--trace-depth:${depth}">
        <div class="trace-span-head">
          <span class="trace-stage-tag">${esc(stageLabel(span, t))}</span>
          <strong class="trace-span-name">${esc(span.name)}</strong>
          ${traceStatusPill(span.status, t, esc)}
          ${spanAnomalies(span, t, esc, errorText)}
        </div>
        <div class="trace-bar-track" aria-hidden="true">
          <div class="trace-bar-fill trace-bar-${esc(span.status)}" style="margin-inline-start:${leftPct.toFixed(1)}%;width:${widthPct.toFixed(1)}%"></div>
        </div>
        <div class="trace-span-metrics">${spanMetricsLine(span, t, esc, fmt)}</div>
        ${renderSpanDiagnostics(span, openSet, t, esc, errorText)}
        ${renderSpanPayload(span, openSet, t, esc)}
      </li>`;
    })
    .join("")}</ol>`;
}

export function renderLiveTraceBanner({ detail, traceData, liveRuns, t, esc, inFlight, progressDots }) {
  if (!detail || !inFlight(detail.status) || !liveRuns?.size) return "";
  const persistedIds = new Set();
  for (const r of traceData?.runs || []) {
    for (const s of r.current_attempt?.spans || []) persistedIds.add(s.span_id);
  }
  const blocks = [];
  for (const live of liveRuns.values()) {
    const activeTurns = [...live.turns.values()].filter((turn) => !persistedIds.has(turn.span_id));
    const activeTools = [...live.tools.values()].filter(
      (tl) => tl.status === "running" && !persistedIds.has(tl.span_id),
    );
    if (!activeTurns.length && !activeTools.length) continue;
    const attemptBadge = `<span class="scope-badge scope-system">${esc(t("traceAttemptLabel").replace("{attempt}", String(live.attempt || 1)))}</span>`;
    const liveAgentLabel = live.agent_id
      ? live.agent_name + (live.handle ? ` (@${live.handle})` : "")
      : t("router");
    const agentBadge = `<span class="scope-badge scope-personal" data-live-agent-badge="${esc(live.agent_id || "router")}">${esc(liveAgentLabel)}</span>`;
    const toolChips = activeTools
      .map(
        (tl) =>
          `<span class="obs-pill obs-trace-running" data-live-tool="${esc(tl.tool)}">${esc(t("usingTool").replace("{tool}", () => tl.tool))}</span>`,
      )
      .join(" ");
    const turnHtml = activeTurns
      .map(
        (turn) => {
          const retryBanner = Array.isArray(turn.retries) && turn.retries.length
            ? `<div class="trace-live-retries" data-live-retries>${turn.retries
                .map((rt, rIdx) => {
                  const att = rt.attempt ?? rIdx + 1;
                  const reason = rt.summary || rt.provider_code || (rt.http_status ? `HTTP ${rt.http_status}` : rt.error || "");
                  return `<p class="trace-live-retry-line">${esc(t("traceLiveRetrying").replace("{attempt}", () => String(att)).replace("{reason}", () => String(reason)))}</p>`;
                })
                .join("")}</div>`
            : "";
          return `<div class="trace-live-turn" data-live-span="${esc(turn.span_id)}">
          <div class="trace-live-meta">
            <strong>${esc(turn.model || "")}</strong>
            <small>${esc(turn.stage || "agent")}</small>
          </div>
          ${retryBanner}
          ${turn.reasoning ? `<pre class="trace-reasoning-box" data-live-reasoning>${esc(turn.reasoning)}</pre>` : ""}
          ${turn.content ? `<pre class="trace-live-content" data-live-content>${esc(turn.content)}</pre>` : ""}
        </div>`;
        },
      )
      .join("");
    blocks.push(`<div class="trace-live-card" data-live-run="${esc(live.run)}" data-live-agent="${esc(live.agent_id || "")}" data-live-attempt="${esc(live.attempt || 1)}">
      <div class="trace-live-header">
        ${progressDots}
        <strong>${esc(t("traceLiveStreaming"))}</strong>
        ${agentBadge}
        ${attemptBadge}
        ${toolChips}
      </div>
      ${turnHtml}
    </div>`);
  }
  return blocks.join("");
}

function stepReport(spans, receipts, t, esc, fmt, errorText) {
  const calls = spans.filter(s => s.operation === "chat" && s.status !== "superseded");
  const historical = !calls.length && receipts?.length;
  if (!calls.length && !historical) return "";
  const byTurn = new Map();
  for (const tool of spans) {
    if (tool.operation !== "execute_tool" || tool.status === "superseded") continue;
    if (!byTurn.has(tool.parent_span_id)) byTurn.set(tool.parent_span_id, []);
    byTurn.get(tool.parent_span_id).push(tool);
  }
  const steps = historical ? receipts : calls.map(s => {
    const a = s.attributes || {};
    const tools = byTurn.get(s.span_id) || [];
    const wdTags = [];
    if (a["agentos.watchdog.delivered_action"]) {
      wdTags.push(a["agentos.watchdog.delivered_action"]);
    }
    if (a["agentos.watchdog.slow_call"] === true) {
      wdTags.push("slow_call");
    }
    for (const tl of tools) {
      const ta = tl.attributes || {};
      if (ta["agentos.watchdog.action"]) wdTags.push(ta["agentos.watchdog.action"]);
      if (ta["agentos.watchdog.slow_call"] === true && !wdTags.includes("slow_call")) {
        wdTags.push("slow_call");
      }
    }
    return {
      span_id: s.span_id,
      status: s.status, stage: s.stage, duration_ms: s.duration_ms,
      model: a["gen_ai.request.model"] || a["gen_ai.response.model"] || s.name.replace(/^chat\s*/, ""),
      input: a["gen_ai.usage.input_tokens"], output: a["gen_ai.usage.output_tokens"],
      cached_input: a["gen_ai.usage.cache_read_input_tokens"],
      action: a["agentos.action"], tools: tools.map(x => x.attributes?.["gen_ai.tool.name"] || x.name),
      failures: tools.filter(x => x.status === "error").length,
      retries: Number(a["agentos.retry_count"] || 0),
      downgrades: Number(a["agentos.downgrade_count"] || 0),
      errBadge: s.status === "error" ? conciseSpanErrorBadge(s, errorText) : "",
      wdTags,
    };
  });
  const labels = ["teStep", "teStage", "status", "traceDuration", "input", "teCached", "teUncached",
    "output", "teTokens", "teTools", "teAction"];
  const actions = {finish:"teFinish", ask:"teAsk", tool:"calls", tools:"calls", invalid:"teInvalid"};
  return `<div class="step-report report-scroll" tabindex="0">
    <table aria-label="${esc(t("teStepTitle"))}"><caption>${esc(t("teStepTitle"))}${historical ? " · " + esc(t("teReceipts")) : ""}</caption>
    <thead><tr>${labels.map(label => `<th scope="col">${esc(t(label))}</th>`).join("")}</tr></thead>
    <tbody>${steps.map((row, i) => {
      const action = Object.hasOwn(actions, row.action) ? t(actions[row.action]) : "—";
      const miss = row.input != null && row.cached_input != null ? Math.max(0, row.input - row.cached_input) : null;
      const total = row.input != null && row.output != null ? row.input + row.output : null;
      const status = historical ? esc(t("teReceipt")) : traceStatusPill(row.status, t, esc);
      const stepBadges = [];
      if (row.downgrades > 0) {
        stepBadges.push(`<span class="obs-pill trace-anomaly-info" data-step-downgrade="${esc(String(row.downgrades))}">${esc(t("traceAnomalyDowngrade").replace("{count}", String(row.downgrades)))}</span>`);
      }
      if (row.retries > 0) {
        stepBadges.push(`<span class="obs-pill trace-anomaly-warn" data-step-retry="${esc(String(row.retries))}">${esc(t("traceAnomalyRetry").replace("{count}", String(row.retries)))}</span>`);
      }
      if (row.errBadge && row.span_id) {
        stepBadges.push(`<button type="button" class="step-jump-btn obs-pill obs-trace-error" data-jump-span="${esc(row.span_id)}" title="${esc(t("traceStepJumpTitle"))}">${esc(row.errBadge)}</button>`);
      } else if ((row.retries > 0 || row.downgrades > 0) && row.span_id) {
        stepBadges.push(`<button type="button" class="step-jump-btn" data-jump-span="${esc(row.span_id)}" title="${esc(t("traceStepJumpTitle"))}">↗</button>`);
      }
      return `<tr data-step-row="${esc(String(i + 1))}"${row.span_id ? ` data-step-span="${esc(row.span_id)}"` : ""}><th scope="row">${fmt(i + 1)}</th>
        <td>${row.stage ? esc(stageLabel({stage:row.stage, operation:"chat"}, t)) : "—"}
          <small>${esc(row.model || "—")}</small></td>
        <td>${status}${stepBadges.length ? ` <div class="step-diag-badges">${stepBadges.join(" ")}</div>` : ""}</td><td>${esc(formatMs(row.duration_ms))}</td>
        ${[row.input, row.cached_input, miss, row.output, total].map(n => `<td>${esc(fmt(n))}</td>`).join("")}
        <td>${fmt(row.tools.length)} / ${fmt(row.failures)}</td>
        <td class="step-action">${esc(row.tools.length ? row.tools.join(", ") : action)}${
          (row.wdTags || [])
            .map(tag =>
              tag === "slow_call"
                ? ` <span class="wd-badge" data-wd-level="slow">${esc(t("wdBadgeSlow"))}</span>`
                : ` <span class="wd-badge" data-wd-level="intervened">${esc(t("wdAction_" + tag))}</span>`,
            )
            .join("")
        }</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

export function traceRunStatus(state, taskStatus, latest) {
  return state === "waiting" && (!latest || taskStatus !== "waiting") ? "teWaited" : state;
}

function renderRunWatchdogTimeline(r, curSpans, linkedDecision, t, esc, fmt) {
  const wdSummary = r.watchdog_summary;
  const wdSpans = curSpans.filter((s) => s.operation === "watchdog" && s.status !== "superseded");
  const blocks = [];

  if (wdSpans.length) {
    const items = wdSpans
      .map((sp) => {
        const a = sp.attributes || {};
        const decId = String(a["agentos.watchdog.decision_id"] || sp.span_id);
        const act = a["agentos.watchdog.action"];
        const out = a["agentos.watchdog.outcome"];
        const rsn = a["agentos.watchdog.reason"] || "no_progress";
        const mode = a["agentos.watchdog.mode"] || "observe";
        const pol = a["agentos.watchdog.policy_version"] || "v1";
        const obsVal = a["agentos.watchdog.observed_value"];
        const thrVal = a["agentos.watchdog.threshold"];
        const evIds = Array.isArray(a["agentos.watchdog.evidence_span_ids"])
          ? a["agentos.watchdog.evidence_span_ids"]
          : [];
        const badgeLevel = act === "pause" ? "paused" : act ? "intervened" : "observed";
        const badgeLabel = act
          ? t("wdAction_" + act)
          : out
            ? t("wdOutcome_" + out)
            : t("wdAction_observe");
        const isLinked = Boolean(linkedDecision && decId === linkedDecision);
        return `<div class="wd-decision-item${isLinked ? " is-linked" : ""}" data-watchdog-decision="${esc(decId)}" tabindex="-1">
          <span class="wd-badge" data-wd-level="${esc(badgeLevel)}">${esc(badgeLabel)}</span>
          <strong>${esc(t("wdReason_" + rsn))}</strong>
          <small>${esc(mode)} · ${esc(pol)}${obsVal != null && thrVal != null ? ` · ${fmt(obsVal)}/${fmt(thrVal)}` : ""}</small>
          ${out && act ? `<small>${esc(t("wdOutcome_" + out))}</small>` : ""}
          ${evIds.length ? `<small>${evIds.map((eid) => `<code>${esc(String(eid).slice(0, 10))}</code>`).join(" ")}</small>` : ""}
        </div>`;
      })
      .join("");
    blocks.push(
      `<div class="wd-decision-list" data-watchdog-decisions="${esc(r.run_id)}"><h4>${esc(t("wdDecisionsHeading"))}</h4>${items}</div>`,
    );
  } else if (
    !curSpans.length &&
    wdSummary &&
    (Number(wdSummary.action_count || 0) > 0 || Number(wdSummary.observed_count || 0) > 0)
  ) {
    const level = wdSummary.paused
      ? "paused"
      : Number(wdSummary.action_count || 0) > 0
        ? "intervened"
        : "observed";
    const labelKey = wdSummary.paused
      ? "wdBadgePaused"
      : Number(wdSummary.action_count || 0) > 0
        ? "wdBadgeIntervened"
        : "wdBadgeObserved";
    blocks.push(
      `<div class="wd-decision-list" data-watchdog-pruned="true">
        <span class="wd-badge" data-wd-level="${esc(level)}">${esc(t(labelKey))}</span>
        ${wdSummary.primary_reason ? ` <strong>${esc(t("wdReason_" + wdSummary.primary_reason))}</strong>` : ""}
        <p class="trace-pruned-note">${esc(t("wdDecisionPrunedNote"))}</p>
      </div>`,
    );
  }
  return blocks.join("");
}

export function traceInspector({
  detail,
  traceData,
  liveRuns,
  showSuperseded,
  linkedRun,
  linkedDecision,
  openSet,
  t,
  esc,
  fmt,
  errorText,
  inFlight,
  progressDots,
}) {
  const runs = traceData?.runs || [];
  const totalSpans = runs.reduce((acc, r) => acc + (r.current_attempt?.spans?.length || 0), 0);
  const drawerOpen = openSet?.has("turn-trace-inspector") ? " open" : "";
  const liveHtml = renderLiveTraceBanner({ detail, traceData, liveRuns, t, esc, inFlight, progressDots });

  const runsHtml = runs.length
    ? runs
        .map((r, idx) => {
          const curSpans = r.current_attempt?.spans || [];
          const supList = r.superseded_attempts || [];
          const supExpanded = Boolean(showSuperseded?.has(r.run_id));
          const attText = t("traceAttemptLabel").replace(
            "{attempt}",
            String(r.current_attempt?.attempt || r.attempts || 1),
          );
          const supToggle = supList.length
            ? `<button type="button" class="trace-superseded-toggle" data-toggle-superseded="${esc(r.run_id)}" aria-expanded="${supExpanded}">
                ${esc(t(supExpanded ? "traceHideSuperseded" : "traceShowSuperseded").replace("{count}", String(supList.length)))}
              </button>`
            : "";
          const supHtml =
            supExpanded && supList.length
              ? `<div class="trace-superseded-list" data-superseded-for="${esc(r.run_id)}">${supList
                  .map(
                    (sup) => `<div class="trace-superseded-block">
                      <h4>${esc(t("traceSupersededHeading").replace("{attempt}", String(sup.attempt)))}</h4>
                      ${renderSpanWaterfall(sup.spans || [], openSet, t, esc, fmt, errorText)}
                    </div>`,
                  )
                  .join("")}</div>`
              : "";
          const execKind = r.executor_kind || (r.agent_id ? "agent" : "router");
          const execLabel = execKind === "router"
            ? t("router")
            : (r.agent_name || r.agent_id || t("agent")) + (r.handle ? ` (@${r.handle})` : "");
          return `<div class="trace-run-card" data-trace-run="${esc(r.run_id)}" data-trace-executor="${esc(execKind)}" data-trace-agent="${esc(r.agent_id || "")}"${r.trace_id === linkedRun ? ' data-linked-run tabindex="-1"' : ""}>
            <div class="trace-run-header">
              <h3>Run ${idx + 1} <span class="scope-badge ${execKind === "router" ? "scope-system" : "scope-personal"}">${esc(execLabel)}</span> <small>${esc(t(traceRunStatus(r.state, traceData.status, idx === runs.length - 1)))} · ${esc(attText)}</small></h3>
              <code class="trace-id-badge" title="W3C Trace ID">${esc(r.trace_id)}</code>
              ${supToggle}
            </div>
            ${renderRunWatchdogTimeline(r, curSpans, linkedDecision, t, esc, fmt)}
            ${stepReport(curSpans, r.receipt_steps, t, esc, fmt, errorText)}
            ${
              curSpans.length
                ? renderSpanWaterfall(curSpans, openSet, t, esc, fmt, errorText)
                : `<p class="trace-empty-note">${esc(t(inFlight(r.state) ? "waitingForModel" : "traceLegacyEmpty"))}</p>`
            }
            ${supHtml}
          </div>`;
        })
        .join("")
    : `<p class="trace-empty-note">${esc(t("traceNoRuns"))}</p>`;

  return `<details class="diagnostic trace-inspector" id="turn-trace-inspector"${drawerOpen}>
    <summary>${esc(t("turnTraceInspector"))} <small>${esc(totalSpans)}</small>
      ${traceData?.status ? `<small>${esc(t("teTask"))} · ${esc(t(traceData.status))}</small>` : ""}</summary>
    ${linkedRun ? `<a href="#observability" class="te-back">← ${esc(t("teBack"))}</a>` : ""}
    <div id="live-trace-stream">${liveHtml}</div>
    <div class="trace-runs-container">${runsHtml}</div>
  </details>`;
}
