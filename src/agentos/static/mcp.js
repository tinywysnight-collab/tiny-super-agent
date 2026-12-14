function discoveryText(status, t) {
  if (!status || status.pending) return "";
  if (status.error) return t(status.error);
  return t("discoveryResult").replace("{total}", status.total)
    .replace("{added}", status.added).replace("{removed}", status.removed);
}

function authLabel(auth, t) {
  if (auth === "anonymous") return t("anonymous");
  if (auth === "workspace_bearer") return t("workspaceBearer");
  if (auth === "oauth") return "OAuth";
  return t("bearerToken");
}

function serverCard(server, status, admin, t, esc, icon, linkedText) {
  const { name, url, id, auth, connected, account, tool_count } = server;
  const scope = server.credential_scope || (auth === "anonymous" || auth === "workspace_bearer" ? "system" : "personal");
  const state = auth === "anonymous" ? "anonymous" : connected ? "syncConnected" : "syncMissing";
  const field = (label, value) => `<div><dt>${t(label)}</dt><dd>${esc(value)}</dd></div>`;
  const actions = `${admin ? `<button type="button" class="discover-action" data-mcp-action="refresh" data-server="${esc(id)}" ${status?.pending ? `disabled aria-busy="true" aria-label="${t("discoveringTools")}"` : ""}>${icon("refresh")}${t("discoverTools")}</button>
        <button type="button" data-edit-server="${esc(id)}">${icon("edit")}${t("edit")}</button>
        <button type="button" class="connection-danger" data-delete-server="${esc(id)}">${icon("close")}${t("deleteServer")}</button>` : ""}${scope === "personal" ? `<a class="btn connection-settings-link" href="#settings">${icon("plug")}${t("manageInPersonalSettings")}</a>` : ""}`;
  return `<article class="connection-card" data-server-card="${esc(id)}">
    <div class="connection-identity"><span class="connection-icon">${icon(server.github ? "pull" : "plug")}</span>
      <div><h3>${esc(name)}</h3><div class="connection-url">${linkedText(url)}</div></div>
      <div class="connection-badges"><span class="scope-badge scope-${esc(scope)}">${t(scope === "system" ? "scopeSystem" : "scopePersonal")}</span>
      <span class="connection-state ${connected ? "connected" : ""}">${t(state)}</span></div></div>
    <dl class="connection-meta">${field("tools", String(tool_count))}${field("credentialScope", t(scope === "system" ? "scopeSystem" : "scopePersonal"))}${field("authMode", authLabel(auth, t))}${account ? field("account", account) : ""}</dl>
    ${actions ? `<div class="connection-actions">${actions}</div>` : ""}
    ${admin ? `<div class="discovery-note" data-discovery-status role="status" ${status?.error ? 'data-error' : ''}>${esc(discoveryText(status, t))}</div>` : ""}
  </article>`;
}

export function connectionPage({ servers, admin, discovery, t, esc, icon, linkedText }) {
  const registration = admin ? `<form id="register-mcp" class="connection-form" hidden>
    <div class="connection-form-head"><h2 data-mcp-form-title>${t("registerServer")}</h2>
    <button type="button" class="connection-link" data-github-preset>${icon("plug")}${t("githubPreset")}</button></div>
    <div class="connection-fields"><label>${t("name")}<input name="name" required></label>
    <label>URL<input name="url" type="url" required></label>
    <label>${t("authMode")}<select name="auth">
      <option value="anonymous">${t("anonymous")}</option>
      <option value="workspace_bearer">${t("workspaceBearer")}</option>
      <option value="bearer">${t("bearerToken")}</option>
      <option value="oauth">OAuth</option>
    </select></label>
    <label class="check"><input name="github" type="checkbox">GitHub</label></div>
    <fieldset data-shared-token hidden disabled><legend>${t("scopeSystem")}</legend><div class="connection-fields">
    <label><span data-shared-token-label>${t("sharedToken")}</span><input name="shared_token" type="password" autocomplete="new-password" required></label></div></fieldset>
    <fieldset data-oauth hidden disabled><legend>OAuth</legend><div class="connection-fields">
    <label>${t("oauthClientId")}<input name="client_id" required></label>
    <label>${t("oauthIssuer")}<input name="issuer" type="url"></label><label>${t("oauthScopes")}<input name="scope"></label>
    <label>${t("oauthClientSecret")}<input name="client_secret" type="password" autocomplete="off"></label>
    <label>${t("oauthCallback")}<input name="callback" type="url" value="${esc(location.origin)}/api/mcp/callback" required></label></div></fieldset>
    <div class="connection-form-actions"><button type="submit" class="primary-action" data-mcp-submit>${icon("check")}${t("registerServer")}</button>
    <button type="button" class="connection-link" data-cancel-server>${icon("close")}${t("cancel")}</button></div></form>` : "";
  return `<div class="connections-page"><div class="connections-title"><h1>${t("connections")}</h1>
    ${admin ? `<button type="button" class="add-server" aria-controls="register-mcp" aria-expanded="false" data-add-server>${icon("plus")}${t("addServer")}</button>` : ""}</div>
    ${admin ? "" : `<p class="read-only-note">${t("readOnlyNotice")}</p>`}
    ${registration}<h2 class="connection-list-title">${t("mcpServers")} <small>${servers.length}</small></h2>
    <div class="connection-list">${servers.map(s => serverCard(s, discovery[s.id], admin, t, esc, icon, linkedText)).join("") || `<div class="connection-empty">${icon("plug")}${t("noMcpServers")}</div>`}</div></div>`;
}

export function personalSettingsPage({ user, servers, syncConnected, langHtml, t, esc, icon, linkedText }) {
  const personal = (servers || []).filter(
    s => (s.credential_scope || (s.auth === "anonymous" || s.auth === "workspace_bearer" ? "system" : "personal")) === "personal"
  );
  const personalCards = personal.map(s => `<article class="connection-card" data-personal-server="${esc(s.id)}">
    <div class="connection-identity"><span class="connection-icon">${icon(s.github ? "pull" : "plug")}</span>
      <div><h3>${esc(s.name)}</h3><div class="connection-url">${linkedText(s.url)}</div></div>
      <span class="connection-state ${s.connected ? "connected" : ""}">${t(s.connected ? "syncConnected" : "syncMissing")}${s.account ? " · " + esc(s.account) : ""}</span></div>
    <div class="connection-actions">${connectionControls(s, t, esc, icon)}</div></article>`).join("");
  return `<div class="settings-page"><div class="connections-title"><h1>${t("settings")}</h1></div>
    <p class="settings-intro">${t("settingsIntro")}</p>
    <section class="settings-card"><h2>${t("accountSection")}</h2>
      <div class="settings-account-row">
        <div class="settings-identity"><b class="avatar">${esc(user.username.slice(0, 1).toUpperCase())}</b>
          <div><strong>${esc(user.username)}</strong>
            <span class="role-badge">${t(user.admin ? "roleAdmin" : "roleMember")}</span></div></div>
        <label class="settings-language">${icon("globe")}${t("language")}${langHtml}</label>
        <button type="button" id="settings-logout">${icon("logout")}${t("signOut")}</button>
      </div>
    </section>
    <section class="settings-card"><h2>${t("personalMcpConnections")}</h2>
      <div class="connection-list">${personalCards || `<div class="connection-empty">${icon("plug")}${t("noPersonalMcpServers")} <a href="#connections">${t("connections")}</a></div>`}</div>
    </section>
    <section class="settings-card"><h2>${t("personalSyncSection")}</h2>
      <div class="settings-sync-row">
        <span class="connection-state ${syncConnected ? "connected" : ""}">${t(syncConnected ? "syncConnected" : "syncMissing")}</span>
        <button type="button" class="sync-entry" data-sync-settings><span class="sync-icon">${icon("refresh")}</span><span>${t("pollingSettings")}</span>${icon("chevron")}</button>
      </div>
    </section></div>`;
}

function connectionControls(s, t, esc, icon) {
  if (s.skip_only) return `<p class="wait-invalidated-note">${t("waitInvalidatedNote")}</p>`;
  const button = (action, text) => `<button data-mcp-action="${action}" data-server="${esc(s.id)}">${icon(action === "disconnect" ? "unlink" : action === "resume" ? "refresh" : "plug")}${text}</button>`;
  if (s.connected && !s.pending_question) return button("disconnect", t("syncDisconnect"));
  if (s.connected && s.pending_question) return button("resume", t("resumeRequest")) + button("disconnect", t("syncDisconnect"));
  if (s.auth === "oauth") return button("authorize", t(s.github ? (s.pending_question ? "reconnectGithub" : "connectGithub") : (s.pending_question ? "reconnectAccount" : "connectAccount")));
  return `<form class="mcp-credential" data-server="${esc(s.id)}" data-server-url="${esc(s.url || "")}"><label>${t("executionToken")}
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
