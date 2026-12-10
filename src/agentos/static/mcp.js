function discoveryText(status, t) {
  if (!status || status.pending) return "";
  if (status.error) return t(status.error);
  return t("discoveryResult").replace("{total}", status.total)
    .replace("{added}", status.added).replace("{removed}", status.removed);
}

function serverCard(server, status, admin, t, esc, icon, linkedText) {
  const { name, url, id, auth, connected, account, tool_count } = server;
  const state = auth === "anonymous" ? "anonymous" : connected ? "syncConnected" : "syncMissing";
  const field = (label, value) => `<div><dt>${t(label)}</dt><dd>${esc(value)}</dd></div>`;
  return `<article class="connection-card">
    <div class="connection-identity"><span class="connection-icon">${icon(server.github ? "pull" : "plug")}</span>
      <div><h3>${esc(name)}</h3><div class="connection-url">${linkedText(url)}</div></div>
      <span class="connection-state ${connected ? "connected" : ""}">${t(state)}</span></div>
    <dl class="connection-meta">${field("tools", String(tool_count))}${field("authMode", auth === "anonymous" ? t("anonymous") : auth === "oauth" ? "OAuth" : t("bearerToken"))}${account ? field("account", account) : ""}</dl>
    ${admin || auth !== "anonymous" ? `<div class="connection-actions">
      ${admin ? `<button type="button" class="discover-action" data-mcp-action="refresh" data-server="${esc(id)}" ${status?.pending ? `disabled aria-busy="true" aria-label="${t("discoveringTools")}"` : ""}>${icon("refresh")}${t("discoverTools")}</button>` : ""}
      ${auth === "anonymous" ? "" : connectionControls(server, t, esc, icon)}</div>` : ""}
    ${admin ? `<div class="discovery-note" data-discovery-status role="status" ${status?.error ? 'data-error' : ''}>${esc(discoveryText(status, t))}</div>` : ""}
  </article>`;
}

export function connectionPage({ servers, admin, discovery, t, esc, icon, linkedText }) {
  const registration = admin ? `<form id="register-mcp" class="connection-form" hidden>
    <div class="connection-form-head"><h2>${t("registerServer")}</h2>
    <button type="button" class="connection-link" data-github-preset>${icon("plug")}${t("githubPreset")}</button></div>
    <div class="connection-fields"><label>${t("name")}<input name="name" required></label>
    <label>URL<input name="url" type="url" required></label>
    <label>${t("authMode")}<select name="auth"><option value="anonymous">${t("anonymous")}</option>
    <option value="bearer">${t("bearerToken")}</option><option value="oauth">OAuth</option></select></label>
    <label class="check"><input name="github" type="checkbox">GitHub</label></div>
    <fieldset data-oauth hidden disabled><legend>OAuth</legend><div class="connection-fields">
    <label>${t("oauthClientId")}<input name="client_id" required></label>
    <label>${t("oauthIssuer")}<input name="issuer" type="url"></label><label>${t("oauthScopes")}<input name="scope"></label>
    <label>${t("oauthClientSecret")}<input name="client_secret" type="password" autocomplete="off"></label>
    <label>${t("oauthCallback")}<input name="callback" type="url" value="${esc(location.origin)}/api/mcp/callback" required></label></div></fieldset>
    <div class="connection-form-actions"><button type="submit" class="primary-action">${icon("check")}${t("registerServer")}</button>
    <button type="button" class="connection-link" data-cancel-server>${icon("close")}${t("cancel")}</button></div></form>` : "";
  return `<div class="connections-page"><div class="connections-title"><h1>${t("connections")}</h1>
    ${admin ? `<button type="button" class="add-server" aria-controls="register-mcp" aria-expanded="false" data-add-server>${icon("plus")}${t("addServer")}</button>` : ""}</div>
    ${registration}<h2 class="connection-list-title">${t("mcpServers")} <small>${servers.length}</small></h2>
    <div class="connection-list">${servers.map(s => serverCard(s, discovery[s.id], admin, t, esc, icon, linkedText)).join("") || `<div class="connection-empty">${icon("plug")}${t("noMcpServers")}</div>`}</div>
    <button class="sync-entry" data-sync-settings><span class="sync-icon">${icon("refresh")}</span><span>${t("pollingSettings")}</span>${icon("chevron")}</button></div>`;
}

function connectionControls(s, t, esc, icon) {
  const button = (action, text) => `<button data-mcp-action="${action}" data-server="${esc(s.id)}">${icon(action === "disconnect" ? "unlink" : action === "resume" ? "refresh" : "plug")}${text}</button>`;
  if (s.connected && !s.pending_question) return button("disconnect", t("syncDisconnect"));
  if (s.connected && s.pending_question) return button("resume", t("resumeRequest")) + button("disconnect", t("syncDisconnect"));
  if (s.auth === "oauth") return button("authorize", t(s.github ? (s.pending_question ? "reconnectGithub" : "connectGithub") : (s.pending_question ? "reconnectAccount" : "connectAccount")));
  return `<form class="mcp-credential" data-server="${esc(s.id)}"><label>${t("executionToken")}
    <input type="password" name="token" required autocomplete="off"></label><button>${icon("check")}${t("syncSave")}</button></form>`;
}

export function trackingCards(d, t, esc, icon) {
  return (d.pr_tracking || []).map(p => `<section class="row"><div><strong>${esc(p.repo)} #${p.number}</strong>
    <p>${t(p.pause ? "trackingPaused" : "tracking")} · ${esc(p.sync_owner)} · ${p.interval_minutes} ${t("minutes")}</p>
    ${p.last_sync ? t("lastSync") + " " + esc(new Date(p.last_sync * 1000).toLocaleString()) : ""}
    ${p.pause ? `<p>${t(p.pause)}</p><button type="button" data-sync-settings>${icon("refresh")}${t("pollingSettings")}</button><button data-takeover="${p.id}">${icon("refresh")}${t("takeOver")}</button>` : ""}</div></section>`).join("");
}

export function reviewCard(action, t, esc, icon) {
  if (!action) return "";
  const button = (op, label, symbol, caption, destination = "thread") =>
    `<button type="button" data-review="${op}" data-message="${action.message}" data-destination="${destination}"
      aria-label="${t(label)}" title="${t(label)}">${icon(symbol)}${caption ? t(caption) : ""}</button>`;
  if (action.state === "available") return '<div class="review-actions">' +
    button("refer", "requestReview", "review", "requestReview") + '</div>';
  if (action.state === "pending") return `<section class="review-request"><strong>${t("approvalRequired")}</strong>
    <p>${esc(action.repo)} #${action.number} · ${t("reviewDest")}</p><div class="review-actions">` +
    button("approve", "reviewThread", "chat", "reviewHere") +
    button("approve", "reviewPublish", "pull", "reviewOnPr", "pr") +
    button("ignore", "ignoreAction", "close") + "</div></section>";
  return `<small class="review-outcome">${t(action.state)} · ${esc(action.approver)}</small>`;
}

export function threadConnections(d, t, esc, icon) {
  return (d.mcp_servers || []).filter(s => s.github || s.pending_question).map(s => `<details class="row"
    ${(!s.viewed && !s.connected) || s.pending_question ? "open" : ""}><summary>${esc(s.name)} · ${t(s.connected ? "syncConnected" : "syncMissing")} ${esc(s.account)}</summary>
    ${connectionControls(s, t, esc, icon)}
    ${(!s.viewed && !s.connected) || s.pending_question ? `<button data-mcp-action="view" data-server="${esc(s.id)}">${icon("eye")}${t("viewOnly")}</button>` : ""}</details>`).join("");
}
