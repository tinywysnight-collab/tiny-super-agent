export function connectionPage({ servers, admin, t, esc }) {
  const registration = admin ? `<form id="register-mcp"><h2>${t("registerServer")}</h2>
    <button type="button" data-github-preset>${t("githubPreset")}</button><label>${t("name")}<input name="name" required></label>
    <label>URL<input name="url" type="url" required></label>
    <label>${t("authMode")}<select name="auth"><option value="anonymous">${t("anonymous")}</option>
    <option value="bearer">Bearer token</option><option value="oauth">OAuth</option></select></label>
    <label class="check"><input name="github" type="checkbox">GitHub</label>
    <fieldset data-oauth hidden disabled><legend>OAuth</legend><label>Client ID<input name="client_id" required></label>
    <label>${t("oauthIssuer")}<input name="issuer" type="url"></label><label>${t("oauthScopes")}<input name="scope"></label>
    <label>Client secret<input name="client_secret" type="password" autocomplete="off"></label>
    <label>Callback URL<input name="callback" type="url" value="${esc(location.origin)}/api/mcp/callback" required></label></fieldset>
    <button type="submit">${t("save")}</button></form>` : "";
  return `<h1>${t("connections")}</h1><button data-sync-settings>${t("syncConnection")}</button>` +
    servers.map(s => `<section class="row"><div><h2>${esc(s.name)}</h2><p>${esc(s.url)}</p>
    <p>${s.auth === "anonymous" ? t("anonymous") : t(s.connected ? "syncConnected" : "syncMissing")} · ${t("tools")} ${s.tool_count} ${esc(s.account)}</p>
    ${s.auth === "anonymous" ? "" : connectionControls(s, t, esc)}
    ${admin ? `<button data-mcp-action="refresh" data-server="${esc(s.id)}">${t("discoverTools")}</button>` : ""}</div></section>`).join("") + registration;
}

function connectionControls(s, t, esc) {
  const button = (action, text) => `<button data-mcp-action="${action}" data-server="${esc(s.id)}">${text}</button>`;
  if (s.connected && !s.pending_question) return button("disconnect", t("syncDisconnect"));
  if (s.connected && s.pending_question) return button("resume", t("resumeRequest")) + button("disconnect", t("syncDisconnect"));
  if (s.auth === "oauth") return button("authorize", t(s.github ? (s.pending_question ? "reconnectGithub" : "connectGithub") : (s.pending_question ? "reconnectAccount" : "connectAccount")));
  return `<form class="mcp-credential" data-server="${esc(s.id)}"><label>${t("executionToken")}
    <input type="password" name="token" required autocomplete="off"></label><button>${t("syncSave")}</button></form>`;
}

export function trackingCards(d, t, esc) {
  return (d.pr_tracking || []).map(p => `<section class="row"><div><strong>${esc(p.repo)} #${p.number}</strong>
    <p>${t(p.pause ? "trackingPaused" : "tracking")} · ${esc(p.sync_owner)} · ${p.interval_minutes} ${t("minutes")}</p>
    ${p.last_sync ? t("lastSync") + " " + esc(new Date(p.last_sync * 1000).toLocaleString()) : ""}
    ${p.pause ? `<p>${t(p.pause)}</p><button type="button" data-sync-settings>${t("syncConnection")}</button><button data-takeover="${p.id}">${t("takeOver")}</button>` : ""}</div></section>`).join("");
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

export function threadConnections(d, t, esc) {
  return (d.mcp_servers || []).filter(s => s.github || s.pending_question).map(s => `<details class="row"
    ${(!s.viewed && !s.connected) || s.pending_question ? "open" : ""}><summary>${esc(s.name)} · ${t(s.connected ? "syncConnected" : "syncMissing")} ${esc(s.account)}</summary>
    ${connectionControls(s, t, esc)}
    ${(!s.viewed && !s.connected) || s.pending_question ? `<button data-mcp-action="view" data-server="${esc(s.id)}">${t("viewOnly")}</button>` : ""}</details>`).join("");
}
