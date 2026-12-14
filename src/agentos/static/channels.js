function mapBanner(state, t, esc, icon) {
  const status = state?.map_status || "missing";
  const isOk = status === "ok";
  const detail = isOk
    ? t("channelMapOk")
        .replace("{users}", String(state.mapped_users ?? 0))
        .replace("{repos}", String(state.mapped_repositories ?? 0))
    : status === "missing"
      ? t("channelMapMissing")
      : t("channelMapInvalid").replace("{error}", esc(state?.map_error || "invalid"));
  const pathNote = state?.map_path ? `<code class="channel-map-path">${esc(state.map_path)}</code>` : "";
  return `<section class="channel-map-banner ${isOk ? "map-ok" : "map-warn"}" data-channel-map-status="${esc(status)}">
    <div class="channel-map-head">${icon(isOk ? "check" : "alert")}<strong>${t("channelMapTitle")}</strong>
    <span class="scope-badge ${isOk ? "scope-system" : "scope-warn"}">${t(isOk ? "channelMapStatusOk" : status === "missing" ? "channelMapStatusMissing" : "channelMapStatusInvalid")}</span></div>
    <p>${detail}</p>${pathNote}</section>`;
}

function eventLabels(events, t) {
  const names = { pr_mention: t("eventPrMention"), issue_mention: t("eventIssueMention") };
  return (events || []).map((ev) => names[ev] || ev).join(" · ") || t("channelEventsNone");
}

function channelCard(ch, admin, t, esc, icon) {
  const field = (label, value) => `<div><dt>${t(label)}</dt><dd>${esc(value)}</dd></div>`;
  const statusClass = ch.error ? "error" : ch.enabled ? "connected" : "paused";
  const statusLabel = ch.error
    ? t(ch.error)
    : t(ch.enabled ? "channelEnabled" : "channelPaused");
  const lastSync = ch.last_sync
    ? new Date(ch.last_sync * 1000).toLocaleString()
    : t("neverSynced");
  const reposHtml = (ch.repositories || [])
    .map((repo) => `<span class="repo-chip">${esc(repo)}</span>`)
    .join("");
  const actions = admin
    ? `<div class="connection-actions">
        <button type="button" data-toggle-channel="${esc(ch.id)}">${icon(ch.enabled ? "clock" : "refresh")}${t(ch.enabled ? "pauseChannel" : "resumeChannel")}</button>
        <button type="button" data-edit-channel="${esc(ch.id)}">${icon("edit")}${t("edit")}</button>
        <button type="button" class="connection-danger" data-delete-channel="${esc(ch.id)}">${icon("close")}${t("deleteChannel")}</button>
      </div>`
    : "";
  return `<article class="connection-card" data-channel-card="${esc(ch.id)}">
    <div class="connection-identity"><span class="connection-icon">${icon("pull")}</span>
      <div><h3>${esc(ch.name)}</h3><div class="connection-url">${t("channelProviderGithub")}</div></div>
      <div class="connection-badges">
        <span class="scope-badge scope-system">${t("channelReadOnlyBadge")}</span>
        <span class="connection-state ${statusClass}">${esc(statusLabel)}</span>
      </div>
    </div>
    <div class="channel-repos" data-channel-repos>${reposHtml}</div>
    <dl class="connection-meta">
      ${field("channelTrigger", "@" + ch.trigger_handle)}
      ${field("channelDefaultAgent", ch.agent_name)}
      ${field("channelEvents", eventLabels(ch.events, t))}
      ${field("channelInterval", ch.interval_seconds + "s")}
      ${field("lastSync", lastSync)}
    </dl>
    ${ch.error ? `<p class="channel-error-note" role="alert">${esc(t(ch.error))}</p>` : ""}
    ${actions}
  </article>`;
}

export function channelPage({ state, agents, admin, t, esc, icon }) {
  const channels = state?.channels || [];
  const agentOptions = (agents || [])
    .map((a) => `<option value="${esc(a.id)}">${esc(a.name)}</option>`)
    .join("");
  const form = admin
    ? `<form id="channel-form" class="connection-form" hidden>
      <div class="connection-form-head"><h2 data-channel-form-title>${t("addChannel")}</h2></div>
      <div class="connection-fields">
        <label>${t("name")}<input name="name" required maxlength="120" placeholder="Engineering GitHub"></label>
        <label>${t("channelProvider")}<select name="provider"><option value="github">${t("channelProviderGithub")}</option></select></label>
        <label>${t("channelDefaultAgent")}<select name="agent_id" required>${agentOptions}</select></label>
        <label>${t("channelTrigger")}<input name="trigger_handle" required value="agent" maxlength="64" placeholder="agent"></label>
        <label>${t("channelIntervalSeconds")}<input name="interval_seconds" type="number" min="1" max="86400" value="60" required></label>
        <label><span data-channel-token-label>${t("channelPat")}</span><input name="token" type="password" autocomplete="new-password" required></label>
      </div>
      <p class="channel-helper-note">${t("channelAgentNote")}</p>
      <label class="channel-repos-field">${t("channelRepositories")}<textarea name="repositories" rows="3" required placeholder="owner/repo"></textarea></label>
      <fieldset class="channel-events-fieldset"><legend>${t("channelEvents")}</legend>
        <label class="check"><input name="ev_pr_mention" type="checkbox" checked>${t("eventPrMention")}</label>
        <label class="check"><input name="ev_issue_mention" type="checkbox" checked>${t("eventIssueMention")}</label>
        <label class="check"><input name="enabled" type="checkbox" checked>${t("channelEnabled")}</label>
      </fieldset>
      <div class="connection-form-actions">
        <button type="submit" class="primary-action" data-channel-submit>${icon("check")}${t("addChannel")}</button>
        <button type="button" class="connection-link" data-cancel-channel>${icon("close")}${t("cancel")}</button>
      </div>
    </form>`
    : "";
  const emptyText = admin ? t("noChannels") : t("noAuthorizedChannels");
  return `<div class="connections-page channels-page">
    <div class="connections-title"><h1>${t("channels")}</h1>
      ${admin ? `<button type="button" class="add-server" aria-controls="channel-form" aria-expanded="false" data-add-channel>${icon("plus")}${t("addChannel")}</button>` : ""}
    </div>
    <p class="settings-intro">${t("channelsIntro")}</p>
    ${admin ? mapBanner(state, t, esc, icon) : `<p class="read-only-note">${t("readOnlyNotice")}</p>`}
    ${form}
    <h2 class="connection-list-title">${t("channels")} <small>${channels.length}</small></h2>
    <div class="connection-list">${channels.map((ch) => channelCard(ch, admin, t, esc, icon)).join("") || `<div class="connection-empty">${icon("pull")}${emptyText}</div>`}</div>
  </div>`;
}
