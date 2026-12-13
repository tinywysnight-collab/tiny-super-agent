import { copy } from "./strings.js?v=81fa1f17b0f3";
import { reviewFlow, reviewFields, verifyButton } from "./workflows.js?v=f8ad2eec0f93";
import { workflowQuery, workflowOptions, remainingTask, isWorkflowRequest, verificationPrefix } from "./workflow-picker.js?v=cd70fa460c57";
import "./markdown-it.min.js?v=494ba53db1aa";
import { runActivity } from "./activity.js?v=80d1ff84aa5c";
import { modelPage, modelSelector, modelPolicy } from "./models.js?v=f7a82598b7eb";
import { connectionPage, reviewCard, threadConnections, trackingCards } from "./mcp.js?v=da012e753724";
import { skillPage, previewContents, skillChoices } from "./skills.js?v=c267f4798e5c";
let mcpServers = [];
let discovery = {};
let skillReleases = [];

const root = document.querySelector("#app");
const notice = document.querySelector("#notice");
const inviteDialog = document.querySelector("#invite-dialog");
let lastInvitee = "";
const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        ch
      ],
  );
let locale = localStorage.getItem("workspace-language") || "en",
  user = null,
  explicit = false;
let agents = [],
  tasks = [],
  catalog = {},
  detail = null,
  revision = 0,
  pending = false;
let events = null;
let reconnectTimer;
let loading = false;
let composing = false;
let needsRefresh = false;
let refreshing = false;
let releases = null;
let pluginTimer;
let pluginRequest = 0;
let catalogDirty = false;
let refreshingCatalog = false;
const iconPaths = {
  clock: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M12 7v5l3 2",
  check: "m4 12 5 5L20 6",
  logout: "M9 4H4v16h5 M9 12h12m-5-5 5 5-5 5",
  globe: "M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3c-6 5-6 13 0 18 6-5 6-13 0-18",
  eye: "M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12 M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0",
  model: "m12 3 9 5-9 5-9-5z M3 12l9 5 9-5 M3 16l9 5 9-5",
  edit: "m14 5 5 5M4 20l5-1L21 7l-5-5L4 14z",
  unlink: "m3 3 18 18 M7 13l-2 2a3 3 0 0 0 4 4l2-2 M17 11l2-2a3 3 0 0 0-4-4l-2 2",
  externalLink: "M13 4h7v7 M20 4l-10 10 M10 6H5v13h13v-5",
  review: "M9 4h10v8 M6 4H4v16h8 M8 8h7 M8 12h3 M14 18l2 2 5-6",
  inbox: "M3 14l3-9h12l3 9v5H3z M3 14h5l2 3h4l2-3h5",
  upload: "M12 16V3m-5 5 5-5 5 5 M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4",
  pull: "M6 5v14 M18 19v-7a5 5 0 0 0-5-5h-2 M14 4l-3 3 3 3 M6 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M6 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M18 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4",
  plus: "M12 5v14M5 12h14",
  layout: "M3 5h18v14H3z M9 5v14",
  workflow: "M3 3h7v6H3z M14 15h7v6h-7z M6.5 9v6a3 3 0 0 0 3 3H14",
  menu: "M3 6h18M3 12h18M3 18h18",
  chat: "M4 4h16v12H9l-5 4z",
  close: "m6 6 12 12M18 6 6 18",
  people: "M16 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M10 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M17 3.5a4 4 0 0 1 0 7.5 M20 21v-2a4 4 0 0 0-3-3.9",
  personPlus: "M15 20v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1 M9 3a4 4 0 1 0 0 8 4 4 0 0 0 0-8 M18 8v6 M15 11h6",
  threads: "M5 3v12a3 3 0 0 0 3 3h6M5 7h9 M15 4h6v6h-6z M15 15h6v6h-6z",
  agent: "M12 2.5 21 8v9l-9 5-9-5V8z M3 8l9 5 9-5 M12 13v9 M7.5 5.5l9 5",
  contract: "M5 3h9l5 5v13H5z M14 3v6h5 M8.5 13h7M8.5 16.5h5",
  fileplus: "M5 3h9l5 5v13H5z M14 3v6h5 M8.5 14h7M12 10.5v7",
  refresh: "M20 8a8 8 0 0 0-14-2L3 9m0-5v5h5 M4 16a8 8 0 0 0 14 2l3-3m0 5v-5h-5",
  plug: "M8 3v5m8-5v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4",
  send: "m3 4 18 8-18 8 3-7 9-1-9-1z",
  file: "M5 3h9l5 5v13H5z M14 3v6h5 M8 13h8M8 16h6",
  chevron: "m9 5 7 7-7 7",
  back: "m14 5-7 7 7 7",
  mail: "M3 5h18v14H3z M3 6l9 7 9-7",
  bubble: "M4 4h16v13h-9l-6 4v-4H4z",
};
const icon = (name) =>
  '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' +
  iconPaths[name] +
  '"/></svg>';

// Identity follows the immutable Agent ID across renames, views and locales.
function agentAvatar(id, name) {
  let hash = 0;
  for (const letter of String(id)) hash = (Math.imul(31, hash) + letter.codePointAt(0)) >>> 0;
  return '<span aria-hidden="true" class="agent-identity tone-' + (hash % 5) + '">' +
    esc([...String(name).trim()][0]?.toLocaleUpperCase(locale) || "") + '</span>';
}

const progressDots = '<span class="progress-dots" aria-hidden="true"><i></i><i></i><i></i></span>';
const inFlight = state => ["queued", "running", "awaiting_children"].includes(state);
function statusPill(state) {
  return '<span class="pill ' + esc(state) + '">' + (inFlight(state) ? progressDots : '') + esc(t(state)) + '</span>';
}

const drafts = new Map();
let reviewDraft = {};
let workflowDefinitions = [];
let workflowEditor = {};
const workflowSelections = new Map();
const canSelectWorkflow = route => route === "router" || route === "new-task";
let dismissedSuggestion = null;
const reasoningEfforts = new Map();
const mentions = new Map();
// Keep uncertain submissions for this signed-in user's tab until acknowledged.
const submissions = new Map();
const submissionKey = () =>
  JSON.stringify(["agentos-submissions", user.ws, user.id]);
function saveSubmissions() {
  if (submissions.size)
    sessionStorage.setItem(submissionKey(), JSON.stringify([...submissions]));
  else sessionStorage.removeItem(submissionKey());
}
function restoreSubmissions() {
  for (const [route, submission] of JSON.parse(
    sessionStorage.getItem(submissionKey()) || "[]",
  )) {
    submissions.set(route, submission);
    if (route === "workflows") reviewDraft = submission.body;
    drafts.set(route, submission.body.text);
    if (submission.body.workflow && canSelectWorkflow(route)) {
      workflowSelections.set(route, { ...submission.body.workflow, name: submission.workflowName });
    }
    if (submission.mention) {
      const mention = submission.mention;
      // Older saved submissions retained the ID and name but omitted the text offset.
      mentions.set(route, {
        ...mention,
        start: mention.start ?? submission.body.text.indexOf("@" + mention.name),
      });
    }
  }
}
function clearComposerSession() {
  reviewDraft = {};
  workflowEditor = {};
  workflowDefinitions = [];
  workflowSelections.clear();
  dismissedSuggestion = null;
  submissions.clear();
  saveSubmissions();
  drafts.clear();
  mentions.clear();
}
let panelFilter = "all";
function agentName(a) {
  if (a.workflow_launch) return a.workflow_launch.name + " · v" + a.workflow_launch.revision;
  if (a.routing_failed) return t("routing_failed");
  return a.routing ? t("routing") : a.agent_name;
}
function taskTime(stamp, label, compact = false) {
  const date = new Date(stamp * 1000);
  const full = date.toLocaleString(locale, { dateStyle: "medium", timeStyle: "medium" });
  const today = new Date();
  const options = { hour: "2-digit", minute: "2-digit" };
  if (!compact || date.toDateString() !== today.toDateString()) {
    options.month = "short";
    options.day = "numeric";
    if (date.getFullYear() !== today.getFullYear()) options.year = "numeric";
  }
  const description = esc(t(label) + " · " + full);
  return '<time datetime="' + date.toISOString() + '" title="' + description +
    '" aria-label="' + description + '">' + esc(date.toLocaleString(locale, options)) + '</time>';
}
function messageTime(stamp, source) {
  if (stamp == null) return "";
  const label = source === "publication" ? "taskPublished" : source === "event" ? "estimatedTime" : "sentAt";
  const prefix = source === "publication" || source === "event" ? t(label) + " · " : "";
  return '<span class="message-time">' + prefix + taskTime(stamp, label) + '</span>';
}
function messageByline(sender, avatar, source, stamp, timeSource, agentId) {
  const initial = [...(sender || "")][0]?.toLocaleUpperCase() || "";
  return '<span class="message-byline">' + (agentId ? agentAvatar(agentId, sender) :
    '<span class="message-avatar" aria-hidden="true">' + (avatar || esc(initial)) + '</span>') + '<strong class="message-sender">' + esc(sender) + '</strong>' +
    (source ? '<span class="message-source">' + esc(source) + '</span>' : "") +
    messageTime(stamp, timeSource) + '</span>';
}
// Escape the source in pieces so neither the prose nor the URL can supply markup.
function linkedText(value) {
  const text = String(value ?? "");
  const urls = /https?:\/\/[^\s<>"'`，。；：！？、（）【】《》“”‘’]+/giu;
  let html = "", cursor = 0;
  for (const match of text.matchAll(urls)) {
    let url = match[0].replace(/[.,!?;:]+$/u, "");
    // Keep balanced parentheses in article names, and drop closing prose delimiters.
    for (const [open, close] of [["(", ")"], ["[", "]"]]) {
      let excess = url.split(close).length - url.split(open).length;
      while (excess-- > 0 && url.endsWith(close)) url = url.slice(0, -1);
    }
    if (!URL.canParse(url)) continue;
    html += esc(text.slice(cursor, match.index)) +
      '<a class="inline-url" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">' + esc(url) + '</a>';
    cursor = match.index + url.length;
  }
  return html + esc(text.slice(cursor));
}

// Model output is untrusted. Keep raw HTML inert and never fetch embedded resources.
const markdown = globalThis.markdownit({ html: false, breaks: true });
markdown.validateLink = url => /^https?:\/\//i.test(url) && URL.canParse(url);
markdown.renderer.rules.image = (tokens, i) => esc(tokens[i].content);
markdown.renderer.rules.link_open = (tokens, i, options, env, renderer) => {
  const link = tokens[i];
  link.attrSet("class", "inline-url");
  link.attrSet("target", "_blank");
  link.attrSet("rel", "noopener noreferrer");
  env.inLink = true;
  return renderer.renderToken(tokens, i, options);
};
markdown.renderer.rules.link_close = (tokens, i, options, env) => {
  env.inLink = false;
  return "</a>";
};
markdown.renderer.rules.text = (tokens, i, options, env) =>
  env.inLink ? esc(tokens[i].content) : linkedText(tokens[i].content);
markdown.renderer.rules.table_open = () => '<div class="md-table"><table>';
markdown.renderer.rules.table_close = () => '</table></div>';

function messageBody(text, id, assistant, latest = false) {
  const content = assistant ? markdown.render(text) : linkedText(text);
  return '<div class="message-body' + (assistant ? ' reply-preview markdown' : '') + '" id="' +
    esc(id) + '"' + (assistant && latest ? ' data-latest' : '') + '>' + content + '</div>';
}
function githubMessage(d, m) {
  // The sync service appends the source link after the original body.
  const source = /\n(https:\/\/github\.com\/[^\s]+)$/.exec(m.text);
  let text = source ? m.text.slice(0, source.index) : m.text;
  const action = d.pr_actions?.find(item => item.message === m.seq);
  const login = action && /^([^:\s]+): /.exec(text);
  if (login) text = text.slice(login[0].length);
  const commit = !action && / · ([\da-f]{40})$/i.exec(text);
  if (commit) text = text.slice(0, commit.index);
  const byline = messageByline(action ? login?.[1] || t("githubComment") : t("prUpdate"),
    action ? "" : icon("pull"), t(action ? "sourceComment" : "sourceSync"), m.created, m.time_source);
  const revision = commit ? ' <code title="' + esc(commit[1]) + '">' + esc(commit[1].slice(0, 7)) + '</code>' : "";
  const link = source ? '<a class="source-link" href="' + esc(source[1]) + '" target="_blank" rel="noopener noreferrer">' +
    t(action ? "viewComment" : "viewPr") + icon("externalLink") + '</a>' : "";
  return '<article class="external ' + (action ? 'github-comment' : 'sync-event') + '">' + byline +
    '<div class="message-body">' + linkedText(text) + revision + '</div>' + link +
    reviewCard(action, t, esc, icon) + '</article>';
}

function limitDetail(data) {
  const {stage, kind, trigger} = data || {};
  if (typeof stage !== "string" || !copy[locale]["limitStage_" + stage] ||
      typeof kind !== "string" || !copy[locale]["limitKind_" + kind]) return;
  const detail = {stage, kind};
  for (const key of ["used", "limit", "estimated_input", "reserved_output"]) {
    const value = data[key];
    if (Number.isFinite(value) && value >= 0 && value <= Number.MAX_SAFE_INTEGER) detail[key] = value;
  }
  if (typeof trigger === "string" && Object.hasOwn(copy[locale], trigger)) detail.trigger = trigger;
  return detail;
}

function limitText(data) {
  const detail = limitDetail(data);
  if (!detail) return "";
  const {stage, kind, used, limit, estimated_input, reserved_output, trigger} = detail;
  const unit = ["time", "first_output", "stall"].includes(kind) ? " " + t("limitSeconds") : "";
  return [
    t("limitStage_" + stage),
    trigger && t("limitTrigger") + " · " + t(trigger),
    t("limitKind_" + kind),
    used != null && t("limitUsed") + " " + fmt(used) + unit,
    limit != null && t("limitCap") + " " + fmt(limit) + unit,
    estimated_input != null && t("context_estimate") + " " + fmt(estimated_input),
    reserved_output != null && t("limitReserve") + " " + fmt(reserved_output),
  ].filter(Boolean).join(" · ");
}

function verificationText(data) {
  const status = t("verification_" + data.status);
  const reason = data.reason && copy[locale][data.reason];
  return data.status === "passed" ? status :
    [status, reason, limitText(data.limit_detail)].filter(Boolean).join(" · ");
}

function failureText(code, detail) {
  return [limitText(detail), errorText(code)].filter(Boolean).join(" · ");
}

const retryingVerification = new Set();
const retryLabel = stage => copy[locale]["retryVerification_" + stage];

function answerWarning(check, retry) {
  if (!check || !["unverified", "contradicted", "gap"].includes(check.data.status)) return "";
  const label = retry && check.data.status === "unverified" && retryLabel(retry.stage);
  return '<aside class="answer-warning" role="note">' + esc(verificationText(check.data)) +
    ' <button type="button" data-verification-log="check-' + esc(check.key) +
    '" aria-controls="execution-log">' + t("executionLog") + '</button>' +
    (label ? '<div class="verification-retry"><button type="button" data-retry-verification="' +
      esc(retry.run_id) + '" aria-describedby="retry-cost"' +
      (retryingVerification.has(retry.run_id) ? ' disabled' : '') + '>' +
      icon("refresh") + esc(label) + '</button><span id="retry-cost">' +
      t("verificationRetryCost") + '</span></div>' : '') + '</aside>';
}

function threadMessage(d, m, failure, question, check) {
  if (m.role === "external") return githubMessage(d, m);
  const assistant = m.role === "assistant";
  const text = failure || m.text;
  const authorStyle = m.author_agent_id ? " agent-authored" :
    m.role === "user" && m.author_id === user.id ? " from-me" : "";
  return '<article class="' + esc(m.role) + authorStyle + '">' +
    messageByline(assistant ? agentName(d) : m.author_name, "", "", m.created, m.time_source, assistant ? d.agent_id : m.author_agent_id) +
    messageBody(text, "message-body-" + m.seq, assistant, m === d.messages.at(-1)) +
    answerWarning(check, d.verification_retry?.run_id === m.run ? d.verification_retry : null) +
    (m === question ? replyChoices(d.question_id, d.question_options) : "") + '</article>';
}

function fitReply(body) {
  let toggle = body.nextElementSibling;
  if (!toggle?.classList.contains("reply-disclosure")) toggle = null;
  const threeLines = 3 * parseFloat(getComputedStyle(body).lineHeight);
  if (body.scrollHeight <= Math.ceil(threeLines)) {
    toggle?.remove();
    return;
  }
  if (!toggle) {
    toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "reply-disclosure";
    toggle.setAttribute("aria-controls", body.id);
    body.after(toggle);
  }
  const expanded = body.classList.contains("full-reply");
  toggle.setAttribute("aria-expanded", String(expanded));
  toggle.textContent = t(expanded ? "collapseReply" : "expandReply");
}

const replySizes = new ResizeObserver(entries => {
  for (const { target } of entries) if (target.isConnected) fitReply(target);
});

function card(a, compact = false) {
  const preview = a.preview_state === "failed" ? errorText(a.preview) : a.preview;
  return (
    '<a class="task-card" href="#thread/' +
    esc(a.thread_id) +
    '"><div class="card-title">' +
    icon("file") +
    "<b>" +
    esc(a.title) +
    '</b></div>' + statusPill(a.status) +
    (preview ? "<p>" + esc(preview) + "</p>" : "") +
    '<small class="publication">' + t("published") + ' · ' + taskTime(a.created, "published") + '</small>' +
    "<footer>" +
    esc(agentName(a)) +
    (compact ? "" : "<span>" + t("openChat") + " ›</span>") +
    "</footer></a>"
  );
}
function threadMembers(thread) {
  const rows = thread.members.map(({ id, username }) => {
    const creator = id === thread.owner ? '<small class="member-role">' + t("creator") + "</small>" : "";
    return '<li><span class="member-avatar" aria-hidden="true">' +
      esc([...username][0].toUpperCase()) + '</span><span class="member-name">' +
      esc(username) + "</span>" + creator + "</li>";
  });
  return '<details id="thread-members" class="panel-group" open><summary>' +
    icon("people") + t("threadMembers") + ' <small>' + rows.length +
    '</small></summary><div class="members-body"><ul>' + rows.join("") + "</ul>" +
    (thread.can_invite
      ? '<button type="button" id="invite-thread">' + icon("personPlus") + t("inviteMember") + "</button>"
      : "") + "</div></details>";
}
function renderPanel() {
  // The detail and list endpoints can straddle a Worker update. Use the open thread's
  // snapshot for both its header and its card; siblings still come from the task list.
  const lastReply = detail?.messages.findLast((m) => m.role === "assistant");
  const panelTasks = tasks.map((task) =>
    detail?.thread_id === task.thread_id &&
    path() === "thread/" + task.thread_id
      ? {
          ...detail,
          preview: lastReply?.text,
          preview_state: lastReply?.run_state,
        }
      : task,
  );
  const filtered = panelTasks.filter(
    (a) => panelFilter === "all" || a.status === panelFilter,
  );
  return (
    '<div class="inspector" id="conversation-panels">' +
    (detail && path() === "thread/" + detail.thread_id ? threadMembers(detail) : "") +
    '<details id="thread-index" class="panel-group"' +
    (path().startsWith("thread/") ? "" : " open") + '><summary>' +
    icon("threads") +
    t("threadPanel") +
    " <small>" +
    tasks.length +
    '</small></summary><div class="segments">' +
    ["all", "waiting", "completed"]
      .map(
        (k) =>
          '<button data-filter="' +
          k +
          '" aria-pressed="' +
          (k === panelFilter) +
          '">' +
          icon({all:"threads", waiting:"clock", completed:"check"}[k]) + t(k === "all" ? "every" : k) +
          "</button>",
      )
      .join("") +
    "</div>" +
    (filtered.length
      ? filtered.map((a) => card(a, true)).join("")
      : '<p class="thread-empty">' + icon("inbox") +
        t(!tasks.length ? "noTasks" : panelFilter === "waiting" ? "noWaitingTasks" : "noCompletedTasks") +
        "</p>") +
    '</details><details id="conversation-tree" class="tree panel-group"><summary>' +
    icon("layout") + t("chatMap") +
    "</summary><strong>" +
    icon("agent") +
    " " + t("router") + "</strong>" +
    [...tasks].sort((a, b) => (b.last_activity_at ?? b.created) - (a.last_activity_at ?? a.created))
      .map(
        (a) =>
          '<a href="#thread/' +
          esc(a.thread_id) +
          '">' +
          '<span class="tree-title">' + esc(a.title) + '</span>' +
          taskTime(a.last_activity_at ?? a.created, "lastActivity", true) +
          "</a>",
      )
      .join("") +
    "</details></div>"
  );
}
function targetControl() {
  const selection = workflowSelections.get(path());
  if (selection) {
    return '<div id="selected-workflow">' + icon("workflow") + '<strong>' + esc(selection.name) +
      '</strong><small>v' + esc(selection.revision) + '</small>' +
      '<button type="button" id="clear-workflow" aria-label="' + t("wfClear") +
      '" title="' + t("wfClear") + '">' + icon("close") + '</button></div>';
  }
  return '<button type="button" id="mention" aria-label="' + t("mentionAgent") +
    '">@ <span>' + t("agent") + '</span></button>';
}
function routerBody(a) {
  const direct = path().startsWith("start/") && a;
  if (direct && !drafts.has(path())) {
    drafts.set(path(), "@" + a.name + " ");
    mentions.set(path(), { id: a.id, name: a.name, start: 0 });
  }
  const day = (stamp) =>
    new Date(stamp * 1000).toLocaleDateString(locale, {
      year: "numeric",
      month: "long",
      day: "numeric",
    });
  const feed = (path() === "new-task" ? [] : tasks)
    .slice()
    .reverse()
    .map(
      (task, index, rows) =>
        (!index || day(task.created) !== day(rows[index - 1].created)
          ? '<div class="chat-day">' + day(task.created) + "</div>"
          : "") +
        '<div class="exchange"><div class="user-turn' + (task.owner === user.id ? ' from-me' : '') + '"><small>' +
        esc(task.creator_name) +
        " · " +
        taskTime(task.created, "published", true) +
        "</small><div>" +
        linkedText(task.prompt || task.title) +
        '</div></div><div class="router-turn"><i>' +
        icon("agent") +
        "</i><div><strong>" + t("router") + "</strong> " + taskTime(task.routing_time ?? task.created, "routingTime", true) + "<p>" +
        ((task.routing || task.routing_failed ? "" : t("assigned") + " ") +
          esc(agentName(task))) +
        "</p>" +
        card(task) +
        "</div></div></div>",
    )
    .join("");
  return (
    '<div class="hero"><span class="super-icon">' +
    icon("agent") +
    "</span><div><h1>" + t("router") + "</h1><p>" +
    t(path() === "new-task" ? "newTask" : "mainChat") +
    '</p></div><canvas width="520" height="240" aria-hidden="true"></canvas></div><div class="feed"><div class="timeline">' +
    (feed ||
      '<div class="welcome">' +
        icon("chat") +
        "<h2>" +
        t("welcomeTask") +
        "</h2><p>" +
        t("mentionHint") +
        "</p></div>") +
    '</div></div><div class="compose-dock"><form id="compose" class="router-compose"><textarea id="composer" aria-label="' +
    t("taskPrompt") +
    '" maxlength="11010" required placeholder="' +
    t(workflowSelections.has(path()) ? "wfTaskInput" : "routerPrompt") +
    '">' +
    esc(drafts.get(path()) || "") +
    '</textarea><div class="toolbar">' + targetControl() + verifyButton(t) +
    reasoningControl() +
    sendButton() +
    '</div><div id="suggestions" role="group" aria-label="' + t("agents") + '" hidden></div></form></div>'
  );
}
function hasSelectedMention(text, mention) {
  const token = "@" + mention.name;
  return mention.start >= 0 && text.startsWith(token, mention.start) &&
    !/^[\p{L}\p{N}_@]/u.test(text.slice(mention.start + token.length));
}
function updateDraft(input) {
  const route = path();
  const previous = drafts.get(route) || "";
  const mention = mentions.get(route);
  if (mention && input.value !== previous) {
    // An edit before the selected token moves it along with the untouched suffix.
    const shifted = mention.start + input.value.length - previous.length;
    if (input.selectionEnd <= shifted &&
        input.value.slice(shifted) === previous.slice(mention.start)) {
      mention.start = shifted;
    }
    if (!hasSelectedMention(input.value, mention)) mentions.delete(route);
  }
  drafts.set(route, input.value);
}
function insertVerify(field) {
  // Keep the user's example intact when moving the caret to an existing command.
  const text = field.value, lines = text.split("\n");
  const fences = markdown.parse(text, {}).filter(token => token.type === "fence");
  const index = lines.findIndex((line, i) => /^ {0,3}\/verify(?=\s|$)/i.test(line) &&
    !fences.some(({map}) => map[0] <= i && i < map[1]));
  field.focus();
  if (index >= 0) {
    const end = lines.slice(0, index + 1).join("\n").length;
    field.setSelectionRange(end, end);
    if (!/^ {0,3}\/verify$/i.test(lines[index])) return;
    field.setRangeText(" ", end, end, "end");
  } else {
    const newline = text && !text.endsWith("\n") ? "\n" : "";
    field.setRangeText(newline + "/verify ", text.length, text.length, "end");
  }
  field.dispatchEvent(new Event("input", { bubbles: true }));
}
function suggestions() {
  const input = $("#composer"),
    menu = $("#suggestions");
  if (!menu) return;
  if (workflowSelections.has(path()) || dismissedSuggestion === input.value) {
    menu.hidden = true;
    return;
  }
  const query = canSelectWorkflow(path()) ? workflowQuery(input.value) : null;
  if (query !== null) {
    menu.dataset.kind = "workflow";
    menu.setAttribute("aria-label", t("workflows"));
    menu.innerHTML = workflowOptions(workflowDefinitions, query, t, esc, icon);
    menu.hidden = false;
    return;
  }
  delete menu.dataset.kind;
  menu.setAttribute("aria-label", t("agents"));
  const m = input.value
    .slice(0, input.selectionStart)
    .match(/(?<![\p{L}\p{N}_@])@([^@\n]*)$/u);
  if (!m || m[1].endsWith(" ")) {
    menu.hidden = true;
    return;
  }
  const found = agents.filter((a) =>
    a.name.toLowerCase().includes(m[1].toLowerCase()),
  );
  menu.innerHTML = found
    .map(
      (a) =>
        '<button type="button" data-mention="' +
        esc(a.id) +
        '" aria-label="' + esc(a.name) + '">' + agentAvatar(a.id, a.name) +
        '<span class="mention-identity"><b title="' + esc(a.name) + '">' + esc(a.name) +
        '</b><small>' + esc(a.effective_model) + '</small></span><span class="mention-tick">' +
        icon("check") + '</span></button>',
    )
    .join("");
  menu.hidden = !found.length;
}

const t = (key) => (copy[locale] || copy.en)[key] || key;
const path = () => location.hash.slice(1) || "router";
const $ = (selector) => root.querySelector(selector);
function inviteConfirmation() {
  return lastInvitee ? t("invited").replace("{name}", () => lastInvitee) : "";
}
function errorText(code) {
  const match = /^(model_http|tool_http)_(\d+)$/.exec(code);
  return match ? t(match[1]) + " " + match[2] : t(code);
}
function placeTaskNotice() {
  // Keep validation visible without covering the composer buttons on small screens.
  if (["invalid_verification_criteria", "verification_task_required", "task_text_too_long"].includes(notice.dataset.code))
    $(".compose-dock, .wf-once")?.prepend(notice);
  else if (notice.closest(".compose-dock, .wf-once"))
    document.body.append(notice);
}
function report(err) {
  notice.dataset.code = err.message;
  notice.textContent = errorText(err.message);
  placeTaskNotice();
  notice.hidden = false;
}
async function api(url, method = "GET", body) {
  const identity = user;
  const file = body instanceof File;
  let r;
  try {
    r = await fetch("/api/" + url, {
      method,
      headers: {
        "Content-Type": file ? "application/octet-stream" : "application/json",
        "X-Workspace-Request": "1",
      },
      body: file ? body : body && JSON.stringify(body),
    });
  } catch {
    throw Error("network");
  }
  const data = await r.json();
  if (!r.ok) {
    if (r.status === 401 && user && user === identity) {
      endSession();
    }
    throw Object.assign(Error(data.error || "network"), { status: r.status });
  }
  return data;
}
function lang() {
  return (
    '<select aria-label="' +
    t("language") +
    '" id="locale"><option value="en" ' +
    (locale === "en" ? "selected" : "") +
    '>English</option><option value="zh-CN" ' +
    (locale === "zh-CN" ? "selected" : "") +
    ">简体中文</option></select>"
  );
}
/** @type {import("./usage-types").Usage | null} */
let summary = null;
let taskFilter = "all";
const fmt = (n) =>
  n == null ? "—" : Number(n).toLocaleString(locale);
const usd = (n) =>
  n == null
    ? "—"
    : new Intl.NumberFormat(locale, {
        style: "currency",
        currency: "USD",
        maximumFractionDigits: 6,
        minimumFractionDigits: 2,
      }).format(n);
function requestCount(count, complete) {
  return !complete && !count ? "—" : fmt(count);
}
function drawArt(canvas) {
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const colors = getComputedStyle(canvas);
  const paint = face => colors.getPropertyValue("--color-illustration-" + face).trim();
  ctx.clearRect(0, 0, 520, 240);
  const project = (x, y, z) => [
    290 + (x - y) * 30,
    160 + (x + y) * 14 - z * 32,
  ];
  function polygon(points, fill, stroke) {
    ctx.beginPath();
    points.forEach(([x, y, z], i) =>
      ctx[i ? "lineTo" : "moveTo"](...project(x, y, z)),
    );
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.strokeStyle = stroke;
    ctx.lineWidth = 1.55;
    ctx.stroke();
  }
  function block(x, y, z, w, h) {
    const a = x + w,
      b = y + w,
      t = z + h;
    polygon(
      [
        [x, b, z],
        [a, b, z],
        [a, b, t],
        [x, b, t],
      ],
      paint("left"),
      paint("edge"),
    );
    polygon(
      [
        [a, y, z],
        [a, b, z],
        [a, b, t],
        [a, y, t],
      ],
      paint("right"),
      paint("edge"),
    );
    polygon(
      [
        [x, y, t],
        [a, y, t],
        [a, b, t],
        [x, b, t],
      ],
      paint("top"),
      paint("edge"),
    );
    for (let v = 0.45; v < w; v += 0.45) {
      ctx.lineWidth = 0.8;
      ctx.strokeStyle = paint("grid");
      for (const p of [
        [
          [x + v, y, t],
          [x + v, b, t],
        ],
        [
          [x, y + v, t],
          [a, y + v, t],
        ],
      ]) {
        ctx.beginPath();
        ctx.moveTo(...project(...p[0]));
        ctx.lineTo(...project(...p[1]));
        ctx.stroke();
      }
    }
  }
  block(-2.4, -1.3, 0, 2.3, 0.55);
  block(-2.15, -1.05, 0.55, 1.8, 1.45);
  block(-1.95, -0.85, 2, 1.4, 1.05);
  block(0.25, -1.4, 0, 1.9, 0.55);
  block(0.47, -1.18, 0.55, 1.45, 1.1);
  block(-2.3, 1.5, 0, 1.7, 0.55);
  block(-2.08, 1.72, 0.55, 1.25, 0.65);
}

function brand() {
  return '<div class="brand"><img src="/assets/images/super-agent.svg" alt=""><b>Super Agent</b></div>';
}
/** @param {import("./usage-types").Usage | null} u */
function stats(u) {
  if (!u) return "";
  function metric(key, value, className = "") {
    return '<div class="' + className + '"><small>' + esc(key) + '</small><b>' + esc(value) + '</b></div>';
  }
  return '<div class="metrics">' +
    metric(t("estCost"), usd(u.estimated_usd), "usage-cost") +
    metric(t("modelRequests"), requestCount(u.model_requests, u.requests_complete)) +
    metric(t("modelReceipts"), fmt(u.model_calls)) + metric(t("pricedReceipts"), fmt(u.priced_calls)) +
    metric(t("toolCountLabel"), fmt(u.tool_calls)) + metric("Tokens", fmt(u.total)) +
    metric(t("cacheHit"), fmt(u.cached_input)) +
    metric(t("cacheMiss"), fmt(u.uncached_input)) + '</div>';
}
/** @param {import("./usage-types").Usage | null} u */
function modelTable(u) {
  if (!u) return "";
  return (
    (u.models.length
      ? "<h2>" +
        t("byModel") +
        "</h2>" +
        '<div class="tablewrap"><table><thead><tr>' +
        [
          t("model"),
          t("modelRequests"),
          t("modelReceipts"),
          t("pricedReceipts"),
          t("input"),
          t("cacheHit"),
          t("cacheMiss"),
          t("output"),
          t("estCost"),
        ]
          .map((h) => "<th>" + h + "</th>")
          .join("") +
        "</tr></thead><tbody>" +
        u.models
          .map(
            (m) =>
              "<tr><td>" +
              esc(m.model) +
              "</td><td>" +
              requestCount(m.requests, u.requests_complete) +
              "</td><td>" +
              fmt(m.calls) +
              "</td><td>" +
              fmt(m.priced_calls) +
              "</td><td>" +
              fmt(m.input) +
              "</td><td>" +
              fmt(m.cached_input) +
              "</td><td>" +
              fmt(m.uncached_input) +
              "</td><td>" +
              fmt(m.output) +
              "</td><td>" +
              usd(m.estimated_usd) +
              "</td></tr>",
          )
          .join("") +
        "</tbody></table></div>"
      : "") +
    '<p class="basis">' +
    t("requestBasis") +
    " " +
    (u.requests_complete ? "" : t("legacyRequests") + " ") +
    t("priceNote") +
    "</p>"
  );
}
function catalogTable() {
  const rows = tasks.filter(
    (a) => taskFilter === "all" || a.status === taskFilter,
  );
  return (
    '<div class="listhead"><h2>' +
    t("tasks") +
    " <small>" +
    tasks.length +
    '</small></h2><select id="task-filter" aria-label="' +
    t("status") +
    '">' +
    ["all", "waiting", "awaiting_children", "running", "queued", "completed", "failed"]
      .map(
        (k) =>
          "<option " +
          (taskFilter === k ? "selected" : "") +
          ' value="' +
          k +
          '">' +
          t(k) +
          "</option>",
      )
      .join("") +
    '</select></div><div class="tablewrap"><table><thead><tr>' +
    [
      t("task"),
      t("status"),
      t("modelRequests"),
      t("modelReceipts"),
      t("pricedReceipts"),
      t("toolCountLabel"),
      "Tokens",
      t("estCost"),
    ]
      .map((x) => "<th>" + x + "</th>")
      .join("") +
    "</tr></thead><tbody>" +
    rows
      .map(
        (a) =>
          '<tr data-task-row><td><a href="#thread/' +
          esc(a.thread_id) +
          '">' +
          esc(a.title) +
          "</a><small>" +
          esc(t("createdBy").replace("{name}", () => a.creator_name)) + " · " +
          esc(agentName(a)) +
          '</small><small>' + t("published") + ' · ' + taskTime(a.created, "published") +
          '</small></td><td>' + statusPill(a.status) + "</td><td>" +
          requestCount(a.usage.model_requests, a.usage.requests_complete) +
          "</td><td>" +
          fmt(a.usage.model_calls) +
          "</td><td>" +
          fmt(a.usage.priced_calls) +
          "</td><td>" +
          fmt(a.usage.tool_calls) +
          "</td><td>" +
          fmt(a.usage.total) +
          "</td><td>" +
          usd(a.usage.estimated_usd) +
          "</td></tr>",
      )
      .join("") +
    "</tbody></table>" +
    (!rows.length
      ? '<p class="empty">' + t(tasks.length ? "noMatch" : "noTasks") + "</p>"
      : "") +
    "</div>"
  );
}
function loginView() {
  return (
    '<main class="login">' +
    brand() +
    "<section><h1>" +
    t("loginTitle") +
    "</h1><p>" +
    t("loginHelp") +
    '</p><form id="login"><label>' +
    t("username") +
    '<input name="username" autocomplete="username" required></label><label>' +
    t("password") +
    '<input name="password" type="password" autocomplete="current-password" required></label><button id="login-submit">' +
    icon("check") + t("signIn") +
    "</button></form>" +
    lang() +
    "</section></main>"
  );
}
function title(name, sub = "") {
  return "<h1>" + esc(name) + "</h1>" + (sub ? "<p>" + esc(sub) + "</p>" : "");
}
function taskRows() {
  return (
    tasks
      .map(
        (a) =>
          '<a class="row" data-task-row href="#thread/' +
          esc(a.thread_id) +
          '"><strong>' +
          esc(a.title) +
          "</strong><span>" +
          t(a.status) +
          " · " +
          esc(fmt(a.usage.total)) +
          "</span></a>",
      )
      .join("") || "<p>" + t("noTasks") + "</p>"
  );
}
function sendButton() {
  return (
    '<button type="submit" id="send" aria-label="' +
    t("send") +
    '" title="' +
    t("send") +
    '">' +
    icon("send") +
    "</button>"
  );
}
function activeReasoningAgent() {
  const p = path();
  if (canSelectWorkflow(p) && (workflowSelections.has(p) || isWorkflowRequest(drafts.get(p) || ""))) {
    return null;
  }
  if (p.startsWith("thread/")) {
    return detail?.reasoning_enabled
      ? { reasoning_enabled: true, reasoning_effort: detail.reasoning_effort || "medium" }
      : null;
  }
  const selected = mentions.get(p);
  if (selected) {
    const mentioned = agents.find((a) => a.id === selected.id);
    return mentioned?.reasoning_enabled ? mentioned : null;
  }
  if (agents.length === 1 && agents[0]?.reasoning_enabled) return agents[0];
  return null;
}
function reasoningControl() {
  const target = activeReasoningAgent();
  if (!target) return "";
  const chosen = reasoningEfforts.get(path()) || target.reasoning_effort || "medium";
  const opt = (value, label) =>
    '<option value="' + value + '"' + (chosen === value ? " selected" : "") + ">" + t(label) + "</option>";
  return (
    '<label class="reasoning-control"><span>' +
    t("reasoningEffort") +
    '</span><select id="reasoning-effort" name="reasoning_effort" aria-label="' +
    t("reasoningEffort") +
    '">' +
    opt("low", "effortLow") +
    opt("medium", "effortMedium") +
    opt("high", "effortHigh") +
    opt("max", "effortMax") +
    "</select></label>"
  );
}
function syncReasoningControl() {
  const bar = $("#compose .toolbar");
  if (!bar) return;
  const existing = bar.querySelector(".reasoning-control");
  const html = reasoningControl();
  if (!html) {
    existing?.remove();
    return;
  }
  if (existing) {
    const sel = existing.querySelector("select");
    const target = activeReasoningAgent();
    if (sel && !reasoningEfforts.has(path()) && target?.reasoning_effort) sel.value = target.reasoning_effort;
    return;
  }
  const send = bar.querySelector(".send-button");
  if (send) send.insertAdjacentHTML("beforebegin", html);
  else bar.insertAdjacentHTML("beforeend", html);
}
function compose(key) {
  return (
    '<form id="compose"><textarea id="composer" required maxlength="10000" placeholder="' +
    t(key) +
    '">' +
    esc(drafts.get(path()) || "") +
    '</textarea><div class="toolbar"><small>' +
    t("sendHint") +
    "</small>" + (detail && inFlight(detail.status) ? statusPill(detail.status) : "") +
    reasoningControl() +
    sendButton() +
    "</div></form>"
  );
}
function replyChoices(questionId, options) {
  return '<div class="reply-choices" role="group" aria-label="' + t("replyChoices") +
    '" data-question="' + esc(questionId) + '">' +
    options.map((label) => '<button type="submit" form="compose" formnovalidate>' +
      icon("check") + esc(label) + '</button>').join("") + '</div>';
}
function runProgress(d, activity) {
  if (!inFlight(d.status)) return "";
  const run = d.execution_log?.at(-1);
  const events = run?.events || [];
  let label = t(d.status);
  let since = events[0]?.created;
  const queued = events[0]?.data;
  if (d.status === "queued" && queued?.mode === "verification_retry" && retryLabel(queued.stage))
    label += " · " + retryLabel(queued.stage);
  if (d.status === "awaiting_children") {
    since = events.findLast(e => e.kind === "delegated")?.created ?? since;
  } else if (d.status === "running") {
    const current = activity.get(run?.run);
    const active = current?.active;
    since = active?.created ?? current?.since;
    if (active?.kind === "answer_verification") label = t("verification_checking");
    if (active?.kind === "model_request")
      label = t(active.data.stage === "revision" ? "verificationRevising" : "waitingForModel");
    if (active?.kind === "tool_request")
      label = t("usingTool").replace("{tool}", () => toolLabel(active.data.name));
  }
  return '<div class="run-progress">' + agentAvatar(d.agent_id, agentName(d)) +
    '<span role="status"><b>' + esc(agentName(d)) + '</b> ' + esc(label) +
    '</span><span class="progress-dots" aria-hidden="true"><i></i><i></i><i></i></span>' +
    (since == null ? "" : '<time data-since="' + esc(since) + '"></time>') + '</div>';
}

let progressClock;
function startProgressClock() {
  const clock = root.querySelector(".run-progress time");
  if (!clock) return;
  function tick() {
    const seconds = Math.max(0, Math.floor(Date.now() / 1000 - Number(clock.dataset.since)));
    clock.textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  }
  tick();
  progressClock = setInterval(tick, 1000);
}

function childQuestionKey(child) {
  return "child/" + child.thread_id + "/" + child.question_id;
}
function childAssignments(children) {
  if (!children?.length) return "";
  let latestChild;
  let latestTime = -Infinity;
  for (const child of children) {
    const answerTime = child.accepted_reply?.created ?? -Infinity;
    const resultTime = child.preview ? child.preview_time : -Infinity;
    const time = Math.max(answerTime, resultTime);
    if (time >= latestTime) {
      latestTime = time;
      latestChild = child.preview && resultTime >= answerTime ? child : null;
    }
  }
  const cards = children.map((child) => {
    const question = child.question_id;
    const answer = child.accepted_reply;
    const label = t("replyToChild").replace("{name}", () => child.agent_name);
    const preview = child.status === "failed" ? errorText(child.preview) : child.preview;
    return '<article class="child-assignment" data-child-thread="' + esc(child.thread_id) +
      '"><div class="child-heading"><a href="#thread/' + esc(child.thread_id) + '">' + icon("threads") +
      '<span>' + esc(child.agent_name) + '</span>' + icon("chevron") + '</a>' +
      statusPill(child.status) + '</div><strong>' + linkedText(child.title) + '</strong>' +
      (answer ? '<div class="child-answer' + (answer.author_name === user.username ? ' from-me' : '') + '">' + messageByline(
        t("childAnswerBy").replace("{name}", () => answer.author_name), "", "", answer.created, answer.time_source
      ) + messageBody(answer.text, "child-answer-" + child.thread_id, false) + '</div>' : '') +
      (preview ? '<div class="child-result assistant">' +
        messageByline(child.agent_name, "", "", child.preview_time, child.preview_time_source, child.agent_id) +
        messageBody(question ? child.question_text : preview,
          "child-preview-" + child.thread_id + "-" + (question || "result"), true, child === latestChild) + '</div>' : '') +
      (question ? '<form class="child-reply" data-question-id="' + esc(question) + '"><label>' +
        '<input aria-label="' + esc(label) + '" name="answer" maxlength="10000" value="' +
        esc(drafts.get(childQuestionKey(child)) || "") + '" placeholder="' + esc(t("customReply")) +
        '"></label><div class="child-actions"><button class="child-send" type="submit">' + icon("send") + t("send") + '</button>' +
        (child.question_options || []).map((option) =>
          '<button class="child-option" type="submit" value="' + esc(option) + '">' + icon("check") + esc(option) + '</button>').join("") +
        '</div></form>' : '') +
      '</article>';
  });
  return '<details open id="delegated-tasks" class="delegated-tasks"><summary>' +
    t("delegatedTasks") + ' <small>' + children.length + '</small></summary>' + cards.join("") + '</details>';
}
function assignmentUsage(d) {
  if (!d.children?.length || !d.own_usage) return "";
  return '<details class="diagnostic" id="assignment-usage"><summary>' + t("assignmentUsage") +
    '</summary><h3>' + t("parentAgent") + ' · ' + esc(agentName(d)) + '</h3>' + stats(d.own_usage) +
    d.children.map((child) => '<h3><a href="#thread/' + esc(child.thread_id) + '">' +
      esc(child.agent_name) + ' · ' + esc(child.title) + '</a></h3>' + stats(child.usage)).join("") + '</details>';
}
function executionLog(d, activity) {
  const labels =
    locale === "zh-CN"
      ? {
          run: "执行",
          legacy:
            "这次执行开始时尚未启用详细日志。下方仅展示已有回执和最终状态。",
          receipt: "查看工具回执",
          details: "事件数据",
          queued: "任务入队",
          started: "Worker 领取任务",
          assigned: "协调助手选定 Agent",
          model_request: "请求模型",
          model_response: "收到模型响应",
          verification: "回答核验",
          revision: t("verificationRevising"),
          compaction: "压缩上下文",
          readme_source: "README 来源选择",
          readme_saved: "使用已读 README",
          readme_fresh: "从 GitHub 重新读取",
          readme_none: "继续普通对话",
          readme_clarify: "等待确认 README 来源",
          tool_request: "开始调用工具",
          tool_result: "工具返回",
          tool_result_saved: "工具结果已保存",
          delegation_declined: "原助手继续处理",
          delegation_parent_file: "子助手无法读取父会话的文件",
          delegation_requirements_missing: "派单未声明所需工具",
          delegation_tool_unavailable: "子助手无法使用所需工具",
          delegation_connection_required: "执行人缺少可用的工具连接",
          lines: "行",
          offset: "起始偏移",
          limit: "读取行数",
          explicit: "指定 Agent",
          automatic: "从工作区候选中自动选择",
          sole_candidate: "工作区只有一个候选",
          resumed: "沿用子会话绑定的 Agent",
          delegated: "已委派",
          synthesis: "汇总结果",
          router: "协调助手",
          agent: "任务执行",
          select: "选择 Agent",
          ask: "向用户追问",
          finish: "生成回复",
          tool: "请求工具",
          tools: "请求多项工具",
          invalid: "工具指令未通过校验",
          invalid_arguments: "参数不是有效的 JSON 对象",
          invalid_call_id: "调用 ID 缺失或重复",
          tool_not_enabled: "工具未获授权",
        }
      : {
          run: "Run",
          legacy:
            "Detailed logging was unavailable when this run began. Available receipts and the final status are shown.",
          receipt: "View tool receipt",
          details: "Event data",
          queued: "Task queued",
          started: "Worker claimed run",
          assigned: "Conductor selected agent",
          model_request: "Model requested",
          model_response: "Model responded",
          verification: "Answer verification",
          revision: t("verificationRevising"),
          compaction: "Context reduction",
          readme_source: "README source selection",
          readme_saved: "Use the saved README",
          readme_fresh: "Read a fresh copy from GitHub",
          readme_none: "Continue the conversation",
          readme_clarify: "Await README source choice",
          tool_request: "Tool started",
          tool_result: "Tool returned",
          tool_result_saved: "Tool result saved",
          delegation_declined: "Work retained by parent",
          delegation_parent_file: "The saved file belongs to the parent thread",
          delegation_requirements_missing: "Required tools were not declared",
          delegation_tool_unavailable: "The child cannot use a required tool",
          delegation_connection_required: "The execution member needs a working connection",
          lines: "lines",
          offset: "Offset",
          limit: "Line limit",
          explicit: "Specified agent",
          automatic: "Choose from workspace agents",
          sole_candidate: "Only available agent",
          resumed: "Continue with the bound agent",
          delegated: "Delegated",
          synthesis: "Consolidate results",
          router: "Conductor",
          agent: "Task execution",
          select: "Select agent",
          ask: "Ask for input",
          finish: "Produce answer",
          tool: "Request tool",
          tools: "Request multiple tools",
          invalid: "Tool instruction rejected",
          invalid_arguments: "Arguments are not a valid JSON object",
          invalid_call_id: "Missing or duplicate call ID",
          tool_not_enabled: "Tool is not enabled",
        };
  const receipt = (id) =>
    '<button type="button" class="receipt-link" data-receipt="' +
    esc(id) +
    '">' +
    icon("file") + labels.receipt +
    " ↗</button>";
  function evidenceCounts(data) {
    const count = n => Number.isSafeInteger(n) && n >= 0 ? n : undefined;
    const calls = Object.fromEntries(
      ["ls", "glob", "grep", "read_file"].map(name => [name, count(data.calls?.[name])]),
    );
    return {
      calls, checked: count(data.checked), citations: count(data.citations),
      handoff: count(data.handoff) || undefined,
    };
  }
  function graderEvaluation({round, request_id, result, criteria}) {
    // Only controlled labels and numeric hints belong in the log, including the expanded JSON.
    const known = (prefix, value) => typeof value === "string" && Object.hasOwn(copy[locale], prefix + value);
    if (![1, 2].includes(round) || !known("graderOutcome_", result) || !Array.isArray(criteria)) return null;
    const checks = [];
    for (const item of criteria.slice(0, 6)) {
      if (!known("graderCriterion_", item?.criterion) || typeof item.passed !== "boolean") continue;
      const {criterion, passed, reason, section, receipt} = item;
      const check = {criterion, passed};
      if (!passed) {
        check.reason = known("graderGap_", reason) ? reason : "unspecified";
        if (Number.isSafeInteger(section) && section > 0 && section <= 16) check.section = section;
        if (Number.isSafeInteger(receipt) && receipt > 0) check.receipt = receipt;
      }
      checks.push(check);
    }
    if (!checks.length) return null;
    const id = typeof request_id === "string" && /^[a-f0-9]{32}$/i.test(request_id) ? request_id : undefined;
    return {round, request_id: id, result, criteria: checks};
  }
  function criterionRow(check) {
    const line = [
      t("graderCriterion_" + check.criterion), t(check.passed ? "graderPassed" : "graderFailed"),
      check.section && t("graderSection").replace("{n}", check.section),
      check.receipt && t("graderReceipt").replace("{n}", check.receipt),
      check.reason && t("graderGap_" + check.reason),
    ].filter(Boolean).join(" · ");
    return '<div class="trace-request">' + esc(line) + '</div>';
  }
  function rejectedGraderResponse(data) {
    // Use the same safe fields in both the row and its expandable JSON.
    const receipt = [
      "stage", "model", "call_id", "request_id", "connection_id", "connection_name",
      "input", "output", "input_rejected",
      "cached_input", "duration_ms", "first_output_ms", "last_output_ms", "received_output",
    ];
    const result = Object.fromEntries(receipt.filter(key => key in data).map(key => [key, data[key]]));
    if (typeof data.error === "string" && Object.hasOwn(copy[locale], data.error)) result.error = data.error;
    const {grader_issue: issue, grader_call_count: count, grader_call_index: index, round} = data;
    if (typeof issue === "string" && copy[locale]["graderIssue_" + issue]) result.grader_issue = issue;
    if (Number.isSafeInteger(round) && round > 0) result.round = round;
    if (Number.isSafeInteger(count) && count >= 0) {
      result.grader_call_count = count;
      if (Number.isSafeInteger(index) && index > 0 && index <= count) result.grader_call_index = index;
    }
    return result;
  }
  function modelReceipt(data, rejected) {
    const result = rejected ? rejectedGraderResponse(data) : {...data};
    delete result.reasoning_content;
    delete result.reasoning;
    delete result.content;
    for (const channel of ["reasoning", "content"]) {
      const first = "first_" + channel + "_ms", last = "last_" + channel + "_ms";
      if (Number.isSafeInteger(data[first]) && data[first] >= 0 &&
          Number.isSafeInteger(data[last]) && data[last] >= data[first] &&
          (!Number.isFinite(data.duration_ms) || data[last] <= data.duration_ms)) {
        result[first] = data[first];
        result[last] = data[last];
      } else {
        delete result[first];
        delete result[last];
      }
    }
    return result;
  }
  function eventRow(e) {
    const request = e.request || (e.kind === "model_request" ? e.data : null);
    const correction = request?.stage === "verification" &&
      typeof request.grader_retry_for === "string" && request.grader_retry_for.length > 0;
    const response = e.result || e.data;
    const model = e.kind === "model_response" || e.kind === "model_attempt_failed";
    const rejected = model && e.data.stage === "verification" && response.grader_issue != null;
    const result = model ? modelReceipt(response, rejected) : e.result;
    const assessment = e.kind === "grader_evaluation";
    const v = assessment ? graderEvaluation(e.data) : model ? {...e.request, ...result} : e.data;
    if (!v) return "";
    const retry = e.kind === "queued" && v.mode === "verification_retry";
    const source = retry && activity.get(v.retry_of)?.verification;
    const check = e.kind === "answer_verification";
    const search = check && v.search_checks;
    const evidence = check && v.evidence_tools && evidenceCounts(v.evidence_tools);
    const citations = evidence?.citations ?? search?.citations;
    const details = e.request ? {request: e.request, result} : v;
    const searchFields = [
      "required", "requested", "sections", "delivered", "complete", "checks", "matched",
      "missing_sections", "unresolved_sections", "repair_attempted", "citations", "rejection", "partial_graded",
    ];
    const eventData = {
      ...details,
      limit_detail: limitDetail(details.limit_detail),
      ...(search && {search_checks: Object.fromEntries(searchFields.map(key => [key, search[key]]))}),
      ...(evidence && {evidence_tools: evidence}),
    };
    const duration = v.duration_ms ?? e.duration;
    const info = [
      labels[v.mode],
      retry ? retryLabel(v.stage) : labels[v.stage],
      (assessment || rejected || correction) && Number.isSafeInteger(v.round) && v.round > 0 &&
        t("graderRound").replace("{n}", v.round),
      assessment && t("graderOutcome_" + v.result),
      correction && t("graderCorrection"),
      rejected && t("graderRejected"),
      rejected && v.grader_issue && copy[locale]["graderIssue_" + v.grader_issue],
      rejected && v.grader_call_count != null && t("graderCallCount").replace("{n}", v.grader_call_count),
      rejected && v.grader_call_index && t("graderCallIndex").replace("{n}", v.grader_call_index),
      v.lookup_phase && copy[locale]["lookupPhase_" + v.lookup_phase],
      v.lookup_required != null && t(v.lookup_required ? "lookupRequired" : "lookupOptional"),
      v.lookup_retry && t("lookupRetry"),
      v.lookup_result && copy[locale]["lookupResult_" + v.lookup_result],
      v.failure_class && t("failure_" + v.failure_class),
      v.attempt && t("modelAttempt").replace("{n}", v.attempt),
      v.from_model,
      e.kind === "readme_source" && labels["readme_" + v.source],
      v.connection_name,
      v.model,
      e.kind === "model_response" && (v.input == null && v.output == null
        ? t("usageUnknown") : t("input") + " " + fmt(v.input) + " · " + t("output") + " " + fmt(v.output)),
      e.kind === "model_response" && v.cached_input != null && t("cacheHit") + " " + fmt(v.cached_input),
      v.agent || v.agent_id || v.selected_id,
      v.version && "v" + v.version,
      v.estimated_input != null && t("context_estimate") + " " + fmt(v.estimated_input),
      v.context_estimate && Object.entries(v.context_estimate)
        .filter(([, count]) => count > 0)
        .map(([key, count]) => t("context_" + key) + " " + fmt(count))
        .join(" · "),
      v.tools?.length ? t(e.kind.startsWith("model_") ? "toolsAvailable" : "tools") +
        " · " + v.tools.map(toolLabel).join(", ") : "",
      e.kind === "tool_result" && v.name?.startsWith("mcp_") && t("mcpResult"),
      (v.name || v.tool) && toolLabel(v.name || v.tool),
      v.path,
      v.lines != null && v.lines + " " + labels.lines,
      v.new_lines != null && t("reviewNewLines").replace("{n}", v.new_lines),
      v.streak != null && t("reviewStreak").replace("{n}", v.streak),
      v.receipts != null && t("reviewReceipts").replace("{n}", v.receipts),
      v.offset != null && labels.offset + " " + v.offset,
      v.limit != null && labels.limit + " " + v.limit,
      labels[v.action],
      check ? verificationText(v) : v.status && t(v.status),
      check && copy[locale]["verificationTrigger_" + v.trigger],
      check && v.attempts != null &&
        t(evidence ? "graderRequests" : "verificationAttempts").replace("{n}", v.attempts),
      evidence && t("evidenceTools") + " · " + (Object.entries(evidence.calls)
        .filter(([, n]) => n).map(([name, n]) => name + " × " + n).join(", ") || "0"),
      evidence?.checked != null && t("checkedReceipts").replace("{n}", evidence.checked),
      check && v.revision_attempted != null &&
        t(v.revision_attempted ? "verificationRevised" : "verificationNoRevision"),
      check && v.revision_blockers?.length > 0 && t("grade_blocked") + " · " +
        v.revision_blockers.map(reason => t("grade_" + reason)).join(", "),
      check && v.grade_detail && t("grade_" + v.grade_detail),
      (search?.required || search?.requested) &&
        t(search.delivered ? "grade_delivered" : "grade_missing"),
      search?.checks > 0 && t("searchCounts")
        .replace("{matched}", search.matched).replace("{checks}", search.checks),
      citations > 0 && t("citedRanges").replace("{n}", citations),
      evidence?.handoff && t("handoffRanges").replace("{n}", evidence.handoff),
      search?.partial_graded === true ? t("partialGraded") :
        search?.repair_attempted && !search.complete && t("repairIncomplete"),
      search?.repair_attempted && search.complete && search.missing_sections?.length &&
        t("recoveredSections").replace("{sections}", search.missing_sections.join(", ")),
      search?.unresolved_sections?.length &&
        t("missingSections").replace("{sections}", search.unresolved_sections.join(", ")),
      check && v.open_todos != null && t("verificationOpen").replace("{n}", v.open_todos),
      !check && (labels[v.reason] || (v.reason && copy[locale][v.reason])),
      Number.isFinite(v.first_output_ms) && t("firstModelOutput") + " " + v.first_output_ms + " ms",
      Number.isFinite(v.last_output_ms) && t("lastModelOutput") + " " + v.last_output_ms + " ms",
      model && result.first_reasoning_ms != null && t("reasoningWindow")
        .replace("{first}", result.first_reasoning_ms).replace("{last}", result.last_reasoning_ms),
      model && result.first_content_ms != null && t("contentWindow")
        .replace("{first}", result.first_content_ms).replace("{last}", result.last_content_ms),
      Number.isFinite(duration) && duration + " ms",
      v.input_limit != null && Number(v.input_tokens).toLocaleString(locale) + " / " + Number(v.input_limit).toLocaleString(locale) + " tokens",
      e.kind === "mcp_input_rejected" && Number.isInteger(v.missing_count)
        ? t("mcpMissingCount").replace("{n}", v.missing_count)
        : v.error && (e.kind === "failed" ? failureText(v.error, v.limit_detail) : copy[locale][v.error] || v.error),
      v.candidates?.join(", "),
    ]
      .filter(Boolean)
      .join(" · ");
    return (
      (check ? '<li id="check-' + esc(e.key) + '" tabindex="-1">' : "<li>") +
      "<time>" +
      esc(new Date(e.created * 1000).toLocaleTimeString(locale)) +
      "</time><div><strong>" +
      esc(labels[e.kind] || t(e.kind)) +
      "</strong> " +
      esc(info) +
      (source ? ' <button type="button" data-verification-log="check-' + esc(source.key) +
        '">' + t("verificationRetrySource").replace("{n}", d.execution_log.findIndex(r => r.run === v.retry_of) + 1) +
        '</button>' : '') +
      (assessment ? v.criteria.map(criterionRow).join("") : "") +
      (v.receipt ? receipt(v.receipt) : "") +
      (v.requests || [])
        .map(
          (r) =>
            '<div class="trace-request"><code>' +
            esc(toolLabel(r.name)) +
            "</code> " +
            esc(Object.values(r.arguments || {}).join(", ")) +
            " " +
            esc(labels[r.issue] || "") +
            "</div>",
        )
        .join("") +
      (Object.keys(v).length
        ? '<details class="event-data" id="event-' +
          esc(e.key) +
          '"><summary>' +
          labels.details +
          "</summary><pre>" +
          esc(JSON.stringify(eventData, null, 2)) +
          "</pre></details>"
        : "") +
      "</div></li>"
    );
  }
  return (
    '<details class="diagnostic" id="execution-log"><summary>' +
    t("executionLog") +
    "</summary>" +
    d.execution_log
      .map(
        (r, i) =>
          '<div class="trace-run"><h3>' +
          labels.run +
          " " +
          (i + 1) +
          " <small>" +
          esc(t(r.state)) +
          " · " +
          esc(r.run.slice(0, 8)) +
          "</small></h3>" +
          (r.legacy
            ? "<p>" +
              labels.legacy +
              "</p>" +
              r.model_receipts
                .map(
                  (m) => "<div>" + esc(m.model) + " · " + esc(m.id) + "</div>",
                )
                .join("") +
              d.calls
                .filter((c) => c.run === r.run)
                .map((c) => esc(c.server_name ? c.server_name + " · " + c.remote_name : c.name) + " " + receipt(c.seq))
                .join(" ") +
              (r.error ? "<p><code>" + esc(r.error) + "</code></p>" : "")
            : "") +
          "<ol>" +
          activity.get(r.run).rows.map(eventRow).join("") +
          "</ol></div>",
      )
      .join("") +
    "</details>"
  );
}

function installErrorText(worker) {
  const message = copy[locale]?.[worker.diagnostic?.code];
  if (!message) return worker.error;
  return message.replace(/\{(\w+)\}/g, (_, name) => {
    const value = worker.diagnostic.params[name];
    if (name === "stage")
      return t(value === "environment creation" ? "worker_create_environment" : "worker_install_package");
    return value;
  });
}
function releaseCards() {
  if (!releases?.length) return "<p>" + t(releases ? "noReleases" : "loading") + "</p>";
  return releases.map((release) => {
    const workers = release.workers.map((worker) =>
      '<li data-worker-id="' + esc(worker.id) + '"><div class="worker-line"><code>' +
      esc(worker.id) + ' <small title="' + esc(t("workerInstance") + " " + worker.instance) +
      '">#' + esc(worker.instance.slice(0, 8)) + '</small></code><span>' +
      esc(t("worker_" + worker.state)) +
      (worker.online ? "" : " · " + t("workerOffline")) + "</span>" +
      (worker.state === "failed"
        ? '<button type="button" data-retry-worker="' + esc(worker.id) + '">' + icon("refresh") +
          t("retryWorker") + "</button>" : "") + "</div>" +
      (worker.target ? "" : "<small>" + t("outsideProgress") + "</small>") +
      (worker.error ? '<small class="worker-error">' + esc(installErrorText(worker)) + "</small>" : "") +
      "</li>"
    ).join("");
    return '<section class="plugin-release" data-release-digest="' + esc(release.digest) +
      '"><div class="release-heading"><h3>' + esc(release.name) + ' <small>v' +
      esc(release.version) + '</small></h3><span class="release-state" data-state="' +
      esc(release.state) + '">' + esc(t("release_" + release.state)) + '</span></div>' +
      '<p data-plugin-progress>' + esc(release.ready) + "/" + esc(release.total) + " " +
      t("workersReady") + "</p>" + (workers ? "<ul>" + workers + "</ul>" : "") + "</section>";
  }).join("");
}
async function refreshPlugins() {
  const list = $("#plugin-releases");
  if (!list || !user?.plugin_admin || path() !== "plugins") return;
  clearTimeout(pluginTimer);
  const request = ++pluginRequest;
  const current = () => request === pluginRequest && list.isConnected && path() === "plugins";
  try {
    const data = await api("plugins");
    if (current() && JSON.stringify(data.releases) !== JSON.stringify(releases)) {
      releases = data.releases;
      list.innerHTML = releaseCards();
    }
  } catch (err) {
    if (current()) report(err);
  } finally {
    if (current()) pluginTimer = setTimeout(refreshPlugins, 1000);
  }
}
function toolLabel(id) {
  return catalog.definitions?.find((tool) => tool.id === id)?.label || t(id);
}
function toolCheckbox(id, checked) {
  const description = catalog.definitions?.find(tool => tool.id === id)?.description || "";
  return '<label class="check" title="' + esc(description) + '"><input type="checkbox" name="tools" value="' + esc(id) +
    '"' + (checked ? " checked" : "") + ">" + esc(toolLabel(id)) + "</label>";
}
function toolChoices(selected = []) {
  const sources = new Map();
  for (const id of catalog.tools) {
    const source = catalog.definitions?.find(tool => tool.id === id)?.server_name || "";
    if (!sources.has(source)) sources.set(source, []);
    sources.get(source).push(toolCheckbox(id, selected.includes(id)));
  }
  return [...sources].map(([source, boxes]) => source
    ? '<fieldset><legend>' + esc(source) + '</legend>' + boxes.join("") + '</fieldset>'
    : boxes.join("")).join("");
}
function delegateCheckbox(agent, checked) {
  return '<label class="check"><input type="checkbox" name="delegate_ids" value="' +
    esc(agent.id) + '"' + (checked ? " checked" : "") + '><span>' +
    esc(agent.name) + '</span></label>';
}
function refreshDelegateChoices(latest) {
  const options = $("#delegate-choices");
  if (!options) return;
  const current = path().split("/")[1];
  const candidates = latest.filter((agent) => agent.id !== current);
  const existing = new Map(Array.from(options.querySelectorAll("input"), (input) => [input.value, input]));
  for (const agent of candidates) {
    const input = existing.get(agent.id);
    if (input) {
      input.nextElementSibling.textContent = agent.name;
      existing.delete(agent.id);
    } else {
      options.insertAdjacentHTML("beforeend", delegateCheckbox(agent, false));
    }
  }
  for (const input of existing.values()) input.closest("label").remove();
  options.querySelector(".empty-delegates").hidden = candidates.length > 0;
}
async function refreshToolChoices() {
  if (!catalogDirty || refreshingCatalog || loading || !$("#definition")) return;
  const active = revision;
  refreshingCatalog = true;
  catalogDirty = false;
  try {
    const latest = await api("tools");
    const options = $("#tool-choices");
    if (!options || active !== revision || root.dataset.view !== path()) return;
    catalog = latest;
    const shown = new Map(Array.from(options.querySelectorAll("input"), input => [input.value, input]));
    for (const [id, input] of shown) if (!catalog.tools.includes(id)) input.closest("label").remove();
    for (const id of catalog.tools) {
      if (shown.has(id)) continue;
      const source = catalog.definitions?.find(tool => tool.id === id)?.server_name;
      let group = options;
      if (source) {
        group = [...options.querySelectorAll("fieldset")].find(el => el.querySelector("legend").textContent === source);
        if (!group) {
          group = document.createElement("fieldset");
          group.innerHTML = "<legend>" + esc(source) + "</legend>";
          options.append(group);
        }
      }
      group.insertAdjacentHTML("beforeend", toolCheckbox(id, false));
    }
    for (const group of options.querySelectorAll("fieldset")) if (!group.querySelector("input")) group.remove();
  } catch (err) {
    if (active === revision) report(err);
  } finally {
    refreshingCatalog = false;
    if (catalogDirty) refreshToolChoices();
  }
}
function body() {
  const [view, id] = path().split("/");
  const a = agents.find((x) => x.id === id);
  if (view === "workflows") return reviewFlow({
    agents, draft: reviewDraft, definitions: workflowDefinitions,
    editor: user.plugin_admin ? workflowEditor : null, t, esc, icon, statusPill,
  });
  if (["router", "start", "new-task"].includes(view)) {
    return routerBody(a);
  }
  if (view === "skills") return skillPage(skillReleases, user.plugin_admin, t, esc, icon);
  if (view === "models" && user.plugin_admin) return modelPage(catalog, t, esc, icon);
  if (view === "connections") return connectionPage({ servers: mcpServers, discovery, admin: user.plugin_admin, t, esc, icon, linkedText });
  if (view === "tasks")
    return (
      title(t("tasks"), t("tasksIntro")) +
      stats(summary) +
      catalogTable() +
      modelTable(summary)
    );
  if (view === "plugins" && user.plugin_admin)
    return title(t("plugins"), t("pluginIntro")) +
      '<form id="upload-wheel"><label id="wheel-drop" for="plugin-wheel">' +
      icon("upload") + '<span id="wheel-filename"></span><span id="wheel-browse"></span>' +
      '<input id="plugin-wheel" name="wheel" type="file" accept=".whl" required aria-describedby="wheel-message">' +
      '</label><p id="wheel-message" role="status"></p><button type="submit" disabled>' +
      icon("upload") + t("uploadWheel") + '</button></form><h2>' +
      t("releases") + '</h2><div id="plugin-releases">' + releaseCards() + '</div>';
  if (view === "agents")
    return (
      '<div class="agent-list-head"><div>' + title(t("agents"), t("agentIntro")) +
      '</div><a class="btn" id="new-agent" href="#new">' + icon("plus") + t("newAgent") +
      '</a></div><div class="agent-grid">' + agents.map(agent => {
        const live = tasks.find(task => task.agent_id === agent.id && !task.routing && inFlight(task.status));
        return '<a class="agent-card" data-agent-card="' + esc(agent.id) + '" href="#agent/' + esc(agent.id) +
          '">' + agentAvatar(agent.id, agent.name) + '<div class="agent-card-info"><strong>' + esc(agent.name) +
          '</strong><small>v' + agent.version + ' · ' + esc(agent.effective_model) + '</small>' +
          (live ? statusPill(live.status) : '') + '</div>' + icon("chevron") + '</a>';
      }).join("") + '</div>'
    );
  if (view === "agent" && a)
    return (
      title(a.name, "v" + a.version + " · " + a.effective_model) +
      "<section><h2>" +
      t("instructions") +
      "</h2><p>" +
      esc(a.instructions) +
      "</p><h2>" +
      t("enabled") +
      "</h2><p>" +
      esc(a.tools.map(toolLabel).join(", ") || t("noTools")) +
      "</p><h2>" + t("skills") + "</h2><p>" +
      esc(skillReleases.filter(r => a.skill_ids?.includes(r.id)).map(r => r.name + " v" + r.version).join(", ") || t("noSkills")) +
      "</p><h2>" + t("subagents") + "</h2><p>" +
      esc(agents.filter((sub) => a.delegate_ids?.includes(sub.id)).map((sub) => sub.name).join(", ") || t("noSubagents")) +
      '</p><a class="btn" id="start-agent" href="#start/' +
      esc(id) +
      '">' +
      icon("chat") + t("start") +
      '</a> <a class="btn" href="#edit/' +
      esc(id) +
      '">' +
      icon("edit") + t("edit") +
      "</a></section>"
    );
  if (view === "new" || (view === "edit" && a)) {
    const supportsModelPolicy = Object.hasOwn(a || agents[0] || {}, "fallback_model_connection");
    return (
      title(t(view === "new" ? "newAgent" : "edit")) +
      '<form id="definition"><label>' +
      t("name") +
      '<input name="name" required maxlength="180" value="' +
      esc(a?.name) +
      '"></label><label>' +
      t("instructions") +
      '<textarea required name="instructions">' +
      esc(a?.instructions) +
      "</textarea></label><label>" +
      t("model") +
      modelSelector(a, catalog, t, esc) +
      "</label>" + (supportsModelPolicy ? modelPolicy(a, catalog, t, esc) : "") + '<fieldset id="tool-choices"><legend>' +
      t("tools") +
      "</legend>" +
      toolChoices(a?.tools) +
      "</fieldset>" + skillChoices(skillReleases, a?.skill_ids || [], t, esc) +
      '<fieldset id="delegate-choices"><legend>'  + t("subagents") +
      '</legend><p class="field-hint">' + t("chooseSubagents") +
      '</p><small class="empty-delegates"' + (agents.some((sub) => sub.id !== id) ? ' hidden' : '') + '>' +
      t("noCandidates") + '</small>' +
      agents.filter((sub) => sub.id !== id).map((sub) => delegateCheckbox(sub, a?.delegate_ids?.includes(sub.id))).join("") +
      '</fieldset><button id="save-agent">' +
      icon("check") + t("save") +
      "</button></form>"
    );
  }
  if (view === "thread" && detail?.thread_id !== id)
    return '<p>' + t("not_found") + '</p><a class="btn" href="#router">' + icon('back') + t("routerBack") + '</a>';
  if (view === "thread") {
    const d = detail,
      u = d.usage;
    const activity = new Map(d.execution_log.map(run => [run.run, runActivity(run)]));
    const failures = new Map();
    const warnings = new Map();
    for (const m of d.messages) {
      if (m.role === "assistant") warnings.set(m.run, m.seq);
    }
    for (const run of d.execution_log) {
      if (!run.error) continue;
      const failed = run.events.findLast(e => e.kind === "failed");
      failures.set(warnings.get(run.run), failureText(run.error, failed?.data.limit_detail));
      warnings.delete(run.run);
    }
    const question = d.question_id && d.question_options?.length
      ? d.messages.findLast((m) => m.role === "assistant")
      : null;
    return (
      '<div class="thread-scroll"><div class="thread-content">' +
      (d.parent_thread_id
        ? '<a class="btn" href="#thread/' + esc(d.parent_thread_id) + '">' + icon('back') + t("parentThread") + '</a>'
        : '<a class="btn" href="#router">' + icon('back') + t("routerBack") + '</a>') +
      title(d.title) + threadConnections(d, t, esc, icon) + trackingCards(d, t, esc, icon) +
      '<p><strong id="thread-agent">' +
      (esc(agentName(d)) +
        (d.routing || d.routing_failed || d.workflow_launch ? "" : " · v" + d.version)) +
      '</strong>' +
      (d.workflow_launch ? ' · <span id="workflow-method">' +
        esc(t("wfMethod_" + d.workflow_launch.method)) + '</span>' : '') +
      ' · <span data-thread-status="' +
      esc(d.status) +
      '">' +
      t(d.status) +
      '</span> · <button type="button" id="jump-log" aria-controls="execution-log">' +
      t("executionLog") +
      '</button></p>' +
      (d.workflow ? reviewFlow({ thread: d, t, esc, icon, statusPill }) : '') +
      (d.verification_criteria ? '<details class="diagnostic" id="verification-criteria"><summary>' +
        t("verificationCriteria") + '</summary><div class="wf-instructions">' +
        esc(d.verification_criteria) + '</div></details>' : '') +
      '<section id="messages">' +
      d.messages
        .map(m => threadMessage(d, m, failures.get(m.seq), question,
          warnings.get(m.run) === m.seq ? activity.get(m.run)?.verification : null))
        .join("") +
      runProgress(d, activity) + "</section>" + childAssignments(d.children) +
      "<h2>" +
      t(d.children?.length ? "totalTaskUsage" : "usage") +
      '</h2><div id="usage" data-total="' +
      esc(u.total) +
      '">' +
      stats(u) +
      modelTable(u) + assignmentUsage(d) +
      '</div><details class="diagnostic" id="calls"><summary>' +
      t("calls") +
      "</summary>" +
      (d.calls
        .map(
          (c) =>
            '<details id="receipt-' +
            esc(c.seq) +
            '"><summary>' +
            esc(c.server_name ? c.server_name + " · " + c.remote_name : c.name) +
            " · " +
            t(c.status) +
            "</summary><pre>" +
            esc(
              JSON.stringify({ arguments: c.args, result: c.result }, null, 2),
            ) +
            "</pre></details>",
        )
        .join("") || t("noCalls")) +
      "</details>" +
      executionLog(d, activity) +
      '</div></div><div class="thread-dock"><div id="invite-confirmation" role="status">' +
      esc(inviteConfirmation()) + '</div>' +
      (d.assignment_closed && d.parent_thread_id
        ? '<a class="btn parent-continue" href="#thread/' + esc(d.parent_thread_id) + '">' + t("continueParent") + ' →</a>'
        : compose(question ? "customReply" : "reply")) +
      "</div>"
    );
  }
  return "<p>" + t("loading") + "</p>";
}
function phoneButton(panel, target, label, glyph) {
  return '<button type="button" id="mobile-' + panel + '" class="phone-control" aria-controls="' +
    target + '" aria-expanded="false" aria-label="' + t(label) + '">' + icon(glyph) +
    (panel === "threads" ? '<span>' + t(label) + '</span>' : "") + '</button>';
}
function setPhonePanel(panel) {
  const frame = $(".frame");
  if (!frame) return;
  frame.dataset.phonePanel = panel;
  for (const button of frame.querySelectorAll(".phone-control")) {
    button.setAttribute("aria-expanded", button.id === "mobile-" + panel);
  }
}
const phoneViewport = matchMedia("(max-width: 640px)");
phoneViewport.addEventListener("change", () => setPhonePanel(""));

function draw() {
  clearInterval(progressClock);
  replySizes.disconnect();
  if (root.contains(notice)) document.body.append(notice);
  if (!notice.hidden) notice.textContent = errorText(notice.dataset.code);
  document.documentElement.lang = locale;
  if (!user) {
    root.innerHTML = loginView();
    return;
  }
  const view = path().split("/")[0];
  const current = ["agent", "edit", "new"].includes(view)
    ? "agents"
    : ["thread", "start", "new-task"].includes(view)
      ? "router"
      : view;
  const navItems = ["router", "tasks", "agents", "workflows"];
  if (user.plugin_admin) navItems.push("plugins", "models");
  navItems.push("connections", "skills");
  const navIcons = { router: "chat", tasks: "threads", agents: "agent", skills: "file",
    models: "model", connections: "plug", plugins: "layout", workflows: "pull" };
  const nav = navItems
    .map(
      (k) =>
        '<a class="navitem ' +
        (current === k ? "active" : "") +
        '" id="' +
        k +
        '-link" href="#' +
        k +
        '"><i>' +
        icon(navIcons[k]) +
        "</i>" +
        t(k) +
        "</a>",
    )
    .join("");
  const recent = tasks
    .slice(0, 8)
    .map(
      (a) =>
        '<a class="recent" href="#thread/' +
        esc(a.thread_id) +
        '">' +
        esc(a.title) +
        "</a>",
    )
    .join("");
  const inspector = current === "router" ? renderPanel() : "";
  const sameView = root.dataset.view === path();
  const phonePanel = sameView && $(".frame")?.dataset.phonePanel;
  const replyChoicesById = new Map(sameView
    ? [...root.querySelectorAll("[data-manual-expanded]")].map(body => [body.id, body.dataset.manualExpanded])
    : []);
  const focusedToggle = sameView && document.activeElement?.closest(".reply-disclosure")?.getAttribute("aria-controls");
  const registration = sameView && $("#register-mcp:not([hidden])");
  const activeField = registration && registration.contains(document.activeElement) ? document.activeElement.name : "";
  const previousWheel = sameView && $("#plugin-wheel");
  const detailStates = sameView
    ? Array.from(root.querySelectorAll("details[id]"), (el) => [el.id, el.open])
    : [];
  const focusedPanel = sameView && document.activeElement?.matches(".panel-group > summary")
    ? document.activeElement.parentElement.id
    : null;
  const menuOpen = sameView && $("aside")?.hidden === false;
  root.dataset.view = path();
  const prevFeed = sameView ? $(".feed, .thread-scroll") : null;
  const previousLast = sameView ? $("#messages > :last-child") : null;
  const atLastMessage =
    previousLast &&
    prevFeed &&
    Math.abs(
      previousLast.getBoundingClientRect().bottom -
        prevFeed.getBoundingClientRect().bottom,
    ) < 12;
  const follow =
    !prevFeed ||
    prevFeed.scrollHeight - prevFeed.scrollTop - prevFeed.clientHeight < 40;
  const scrollTop = prevFeed?.scrollTop || 0;
  const typing = sameView && document.activeElement?.matches("#composer, .child-reply input") ? document.activeElement : null;
  const childEditing = typing?.closest("[data-child-thread]")?.dataset.childThread;
  const caret = typing && [typing.selectionStart, typing.selectionEnd];
  root.innerHTML =
    '<div class="frame"><div class="rail">' +
    phoneButton("menu", "workspace-menu", "menu", "menu") +
    brand() +
    (view === "router" || view === "thread"
      ? phoneButton("threads", "conversation-panels", "threadPanel", "threads") : "") +
    '<div id="workspace-menu"><a class="btn dispatch" href="#new-task">' + icon("plus") +
    t("newTask") +
    "</a><nav>" +
    nav +
    '</nav><div class="rail-history"><h3>' +
    t("conversations") +
    "</h3>" +
    recent +
    '</div><div class="account"><button id="account-toggle" aria-controls="account-options" aria-expanded="' + menuOpen + '"><b class="avatar">' +
    esc(user.username.slice(0, 1).toUpperCase()) +
    "</b>" +
    esc(user.username) +
    ' ▾</button><aside id="account-options"' + (menuOpen ? "" : " hidden") + ">" +
    '<label class="account-language">' + icon("globe") + t("language") + lang() + '</label>' +
    '<a class="account-action" href="#connections">' + icon("plug") + t("connections") +
    '</a><button class="account-action" id="logout">' + icon("logout") + t("signOut") +
    '</button></aside></div></div></div><div class="shell"><header>' +
    t("workspace") +
    " <i>/</i> <b>" +
    t(current) +
    '</b></header><div class="columns"><main class="view ' +
    esc(view) +
    '">' +
    body() +
    "</main>" +
    inspector +
    "</div></div></div>";
  if (registration) {
    const form = $("#register-mcp");
    if (form) {
      form.hidden = false;
      $("[data-add-server]").setAttribute("aria-expanded", "true");
      for (const field of registration.elements) {
        if (!field.name) continue;
        const next = form.elements.namedItem(field.name);
        if (field.type === "checkbox") next.checked = field.checked;
        else next.value = field.value;
      }
      form.elements.auth.dispatchEvent(new Event("change", {bubbles: true}));
      if (activeField) form.elements.namedItem(activeField)?.focus({preventScroll: true});
    }
  }
  $("#skill-upload")?.append(notice);
  placeTaskNotice();
  if (notice.dataset.code === "verification_retry_unavailable") $(".thread-dock")?.prepend(notice);
  startProgressClock();
  setPhonePanel(phonePanel || "");

  if (view === "plugins" && user.plugin_admin) {
    if (previousWheel) $("#plugin-wheel").replaceWith(previousWheel);
    updateWheelSelection($("#plugin-wheel"));
    refreshPlugins();
  }
  for (const [id, open] of detailStates) {
    const item = document.getElementById(id);
    if (item) item.open = open;
  }
  if (focusedPanel) document.querySelector("#" + focusedPanel + " > summary")?.focus({ preventScroll: true });
  const canvas = $(".hero canvas");
  if (canvas) drawArt(canvas);
  const feed = $(".feed");
  if (feed) feed.scrollTop = follow ? feed.scrollHeight : scrollTop;
  const threadScroll = $(".thread-scroll");
  if (threadScroll) {
    for (const body of threadScroll.querySelectorAll(".reply-preview")) {
      const manual = replyChoicesById.get(body.id);
      if (manual !== undefined) body.dataset.manualExpanded = manual;
      body.classList.toggle("full-reply", manual === undefined ? body.hasAttribute("data-latest") : manual === "true");
      fitReply(body);
      replySizes.observe(body);
      if (body.id === focusedToggle) body.nextElementSibling?.closest(".reply-disclosure")?.focus({ preventScroll: true });
    }
    threadScroll.scrollTop = scrollTop;
    const last = $("#messages > :last-child");
    if (detail?.workflow && !sameView) {
      threadScroll.scrollTop = 0;
    } else if (last && (!sameView || atLastMessage)) {
      threadScroll.scrollTop +=
        last.getBoundingClientRect().bottom -
        threadScroll.getBoundingClientRect().bottom;
    } else if (sameView && follow)
      threadScroll.scrollTop = threadScroll.scrollHeight;
  }
  if (view === "new-task" && !sameView)
    $("#composer")?.focus({ preventScroll: true });
  if (caret) {
    const field = childEditing ? $('[data-child-thread="' + CSS.escape(childEditing) + '"] .child-reply input') : $("#composer");
    if (field) {
      field.focus({ preventScroll: true });
      field.setSelectionRange(...caret);
      if (!childEditing) suggestions();
    }
  } else if (canSelectWorkflow(path()) && workflowQuery(drafts.get(path()) || "") !== null) suggestions();
}
async function readThread(p) {
  if (!p.startsWith("thread/")) return null;
  try {
    return await api("threads/" + encodeURIComponent(p.slice(7)));
  } catch (err) {
    if (err.status === 404) return null;
    throw err;
  }
}
async function load() {
  const n = ++revision,
    p = path();
  if (!user) {
    draw();
    return;
  }
  if (["plugins","models"].includes(p) && !user.plugin_admin) {
    location.replace("#router");
    return;
  }
  clearTimeout(pluginTimer);
  if (p !== root.dataset.view) {
    $("#compose")?.remove();
    $("#thread-members")?.remove();
  }
  loading = true;
  try {
    const [aa, tt, cc, dd, meter, connections, skills, definitions] = await Promise.all([
      api("agents"),
      api("tasks"),
      api("tools"),
      readThread(p),
      p === "tasks" ? api("usage") : null,
      p === "connections" ? api("mcp/servers") : [],
      /^(skills|agent|new|edit)(\/|$)/.test(p) ? api("skills") : [],
      p === "workflows" || canSelectWorkflow(p) ? api("workflows/definitions").catch(() => null) : [],
    ]);
    if (n !== revision || p !== path() || !user) return;
    skillReleases = skills;
    workflowDefinitions = definitions;
    mcpServers = connections;
    summary = meter;
    agents = aa;
    tasks = tt;
    catalog = cc;
    detail = dd;
    draw();
  } finally {
    if (n === revision) {
      loading = false;
      refreshShared();
      refreshToolChoices();
    }
  }
}
root.addEventListener("compositionstart", (e) => {
  if (e.target.matches("#composer, .child-reply input")) composing = true;
});
root.addEventListener("compositionend", () => {
  composing = false;
  refreshShared();
});
root.addEventListener("beforeinput", ({ target }) => {
  if (target.id !== "composer" || root.dataset.view !== path()) return;
  const mention = mentions.get(path());
  if (mention && target.selectionStart !== target.selectionEnd &&
      target.selectionStart < mention.start + mention.name.length + 1 &&
      target.selectionEnd > mention.start) {
    mentions.delete(path());
  }
});
function workflowChanged() {
  workflowEditor.message = "wfChanged";
  const feedback = $("#wf-feedback");
  if (feedback) feedback.textContent = t("wfChanged");
}
root.addEventListener("input", (e) => {
  if (e.target.form?.id === "workflow-definition") {
    workflowEditor[e.target.name] = e.target.value;
    workflowChanged();
  }
  if (e.target.form?.id === "review-workflow") {
    reviewDraft = reviewFields(e.target.form);
    if (e.target.name !== "text") workflowChanged();
  }
  if (e.target.matches(".child-reply input") && root.dataset.view === path()) {
    const card = e.target.closest("[data-child-thread]");
    const key = childQuestionKey({ thread_id: card.dataset.childThread, question_id: e.target.form.dataset.questionId });
    drafts.set(key, e.target.value);
  }
  if (e.target.id === "composer" && root.dataset.view === path()) {
    dismissedSuggestion = null;
    updateDraft(e.target);
    suggestions();
    syncReasoningControl();
  }
});
root.addEventListener("change", (e) => {
  if (e.target.id === "reasoning-effort") {
    reasoningEfforts.set(path(), e.target.value);
    return;
  }
  if (e.target.name === "reasoning_enabled") {
    const effort = e.target.form?.querySelector('[name="reasoning_effort"]');
    if (effort) effort.disabled = !e.target.checked;
  }
});
root.addEventListener("keydown", (e) => {
  if (e.isComposing || e.keyCode === 229) return;
  const menu = $("#suggestions");
  if (menu && !menu.hidden && (e.target.id === "composer" || menu.contains(e.target))) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const option = e.target.closest("[data-mention], [data-workflow-id]");
      if (!menu.querySelector("button")) return;
      const next = e.key === "ArrowDown"
        ? option?.nextElementSibling || menu.firstElementChild
        : option?.previousElementSibling || menu.lastElementChild;
      next.focus();
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      menu.hidden = true;
      dismissedSuggestion = $("#composer").value;
      $("#composer").focus();
      return;
    }
  }
  if (e.key === "Escape" && e.target.closest(".account") && !$("#account-options").hidden) {
    $("#account-options").hidden = true;
    $("#account-toggle").setAttribute("aria-expanded", "false");
    $("#account-toggle").focus();
    return;
  }
  const panel = $(".frame")?.dataset.phonePanel;
  if (e.key === "Escape" && panel) {
    setPhonePanel("");
    $("#mobile-" + panel).focus();
    return;
  }
  if (e.target.matches(".child-reply input") && e.key === "Enter") {
    e.preventDefault();
    if (!e.repeat) e.target.form.requestSubmit();
    return;
  }
  if (e.target.id !== "composer") return;
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    if (!e.repeat && e.target.value.trim()) e.target.form.requestSubmit();
  }
});
function updateWheelSelection(input) {
  const file = input.files[0];
  $("#wheel-filename").textContent = file ? file.name : t("dropWheel");
  $("#wheel-browse").textContent = t(file ? "replaceWheel" : "browseWheel");
  $("#wheel-message").textContent = input.dataset.invalid ? t("invalidWheelSelection") : "";
  input.form.querySelector("button").disabled = input.disabled || !file;
}

function selectWheel(input, files) {
  if (files.length !== 1 || !files[0].name.toLowerCase().endsWith(".whl")) {
    input.value = "";
    input.dataset.invalid = "true";
  } else {
    delete input.dataset.invalid;
    if (files !== input.files) input.files = files;
  }
  updateWheelSelection(input);
}

for (const type of ["dragover", "dragleave", "drop"]) {
  root.addEventListener(type, (event) => {
    const zone = event.target.closest("#wheel-drop");
    if (!zone || !event.dataTransfer.types.includes("Files")) return;
    event.preventDefault();
    const input = zone.querySelector("input");
    if (input.disabled) return;
    if (type === "dragover") {
      event.dataTransfer.dropEffect = "copy";
      zone.dataset.dragging = "true";
    } else if (type === "drop") {
      delete zone.dataset.dragging;
      selectWheel(input, event.dataTransfer.files);
    } else if (!zone.contains(event.relatedTarget)) {
      delete zone.dataset.dragging;
    }
  });
}

root.addEventListener("change", async (e) => {
  if (e.target.id === "plugin-wheel") {
    selectWheel(e.target, e.target.files);
    return;
  }
  if (e.target.id === "task-filter") {
    taskFilter = e.target.value;
    draw();
    return;
  }
  if (e.target.id !== "locale") return;
  const next = e.target.value,
    form = $("#definition"),
    saved = form ? new FormData(form) : null;
  try {
    if (user) await api("preferences", "POST", { locale: next });
    else explicit = true;
    locale = next;
    localStorage.setItem("workspace-language", locale);
    if ($("aside")) $("aside").hidden = true;
    if ($(".frame")?.dataset.phonePanel === "menu") setPhonePanel("");
    draw();
    if (saved) {
      for (const el of $("#definition").elements) {
        if (el.type === "checkbox")
          el.checked = saved.getAll(el.name).includes(el.value);
        else if (el.name) el.value = saved.get(el.name) || "";
      }
    }
  } catch (err) {
    report(err);
  }
});
const definitionsUrl = "workflows/definitions";
function showWorkflow(plan, message) {
  // Request text belongs to the current draft, never to the saved configuration.
  const { configuration, ...summary } = plan;
  workflowEditor = { ...summary, message };
  reviewDraft = { ...configuration, text: reviewDraft.text };
  if (summary.id) {
    const others = (workflowDefinitions || []).filter(item => item.id !== summary.id);
    workflowDefinitions = [...others, summary].sort((a, b) => a.name.localeCompare(b.name));
  }
  draw();
  const editor = $("#workflow-definition");
  editor.scrollIntoView({ block: "nearest" });
  if (!message) editor.elements.namedItem("name").focus({ preventScroll: true });
}
async function editWorkflow(action, button) {
  const current = user, view = $(".wf-workspace");
  if (!view || !current?.plugin_admin || pending || path() !== "workflows") return;
  const { id, revision: version, name, description, message } = workflowEditor;
  if (["open", "new"].includes(action) && message === "wfChanged" && !confirm(t("wfDiscard"))) return;
  notice.hidden = true;
  if (action === "new") return showWorkflow({});
  if (action === "copy") {
    showWorkflow({ description, configuration: reviewDraft });
    workflowChanged();
    return;
  }
  const endpoint = definitionsUrl + "/" + encodeURIComponent(button?.dataset.loadWorkflow || id);
  if (action === "disable") {
    const original = workflowDefinitions?.find(item => item.id === id);
    if (!id || !confirm(t("wfDisableQuestion").replace("{name}", () => original?.name || name))) return;
  }
  let body;
  if (action === "save") {
    const form = $("#review-workflow");
    for (const select of form.querySelectorAll("select[required]")) {
      if (!select.reportValidity()) return;
    }
    const { parallel, verify } = reviewFields(form, true);
    body = { name, description, type: "review", configuration: { parallel, verify, join: "all" } };
    if (id) body.revision = version;
  }
  pending = true;
  view.inert = true;
  try {
    const result = action === "open" ? await api(endpoint)
      : action === "disable" ? await api(endpoint + "/disable", "POST", { revision: version })
      : await api(id ? endpoint : definitionsUrl, id ? "PUT" : "POST", body);
    if (!view.isConnected || user !== current || path() !== "workflows") return;
    if (action === "disable") {
      workflowDefinitions = workflowDefinitions.filter(item => item.id !== id);
      showWorkflow({}, "wfDisabled");
    } else {
      if (!result.active || result.type !== "review") throw Error("wfUnavailable");
      showWorkflow(result, action === "save" ? "wfSavedOk" : "");
    }
  } catch (err) {
    if (view.isConnected) report(err.message === "workflow_unavailable" || err.status === 404 ? Error("wfStale") : err);
  } finally {
    view.inert = false;
    pending = false;
    refreshShared();
  }
}
root.addEventListener("click", async (e) => {
  const verifyCommand = e.target.closest("[data-insert-verify]");
  if (verifyCommand) {
    insertVerify(verifyCommand.form.querySelector("#composer, textarea[name=text]"));
    return;
  }
  const workflowControl = e.target.closest("[data-load-workflow],[data-new-workflow],[data-copy-workflow],[data-disable-workflow]");
  if (workflowControl) {
    const data = workflowControl.dataset;
    await editWorkflow(data.loadWorkflow ? "open" : "newWorkflow" in data ? "new" :
      "copyWorkflow" in data ? "copy" : "disable", workflowControl);
    return;
  }
  const resize = e.target.closest("[data-resize-review]");
  if (resize) {
    const action = resize.dataset.resizeReview;
    reviewDraft = reviewFields(resize.form);
    if (action === "add") reviewDraft.parallel.push("");
    else if (reviewDraft.parallel.length > 1) reviewDraft.parallel.pop();
    workflowChanged();
    draw();
    const focus = reviewDraft.parallel.length === 1 ? "add" : action;
    $('[data-resize-review="' + focus + '"]').focus({ preventScroll: true });
    return;
  }
  const phoneControl = e.target.closest(".phone-control");
  if (phoneControl) {
    const opening = phoneControl.getAttribute("aria-expanded") !== "true";
    setPhonePanel(opening ? phoneControl.id.slice("mobile-".length) : "");
    if (opening && e.detail === 0) {
      const target = document.getElementById(phoneControl.getAttribute("aria-controls"));
      target.querySelector("a, summary")?.focus({ preventScroll: true });
    }
    return;
  }
  const toggle = e.target.closest(".reply-disclosure");
  if (toggle) {
    const body = document.getElementById(toggle.getAttribute("aria-controls"));
    const expanded = body.classList.toggle("full-reply");
    body.dataset.manualExpanded = String(expanded);
    fitReply(body);
    if (!expanded) toggle.scrollIntoView({ block: "nearest" });
    return;
  }
  const link = e.target.closest('a[href^="#"]');
  if ($(".frame")?.dataset.phonePanel === "menu" && (link || !e.target.closest("#workspace-menu"))) {
    setPhonePanel("");
  }
  if (link && link.hash !== location.hash && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey)
    $("#compose")?.remove();
  const retry = e.target.closest("[data-retry-worker]");
  if (retry && user?.plugin_admin && path() === "plugins") {
    const digest = retry.closest("[data-release-digest]").dataset.releaseDigest;
    retry.disabled = true;
    notice.hidden = true;
    try {
      await api("plugins/" + encodeURIComponent(digest) + "/retry/" +
        encodeURIComponent(retry.dataset.retryWorker), "POST");
      await refreshPlugins();
    } catch (err) {
      if (retry.isConnected) report(err);
    } finally {
      retry.disabled = false;
    }
    return;
  }
  if (e.target.closest("#invite-thread")) {
    if (!detail?.can_invite || path() !== "thread/" + detail.thread_id) return;
    lastInvitee = "";
    $("#invite-confirmation").textContent = "";
    inviteDialog.dataset.thread = detail.thread_id;
    inviteDialog.innerHTML =
      '<form id="invite-member"><div class="invite-heading"><h2 id="invite-title">' +
      t("inviteMember") +
      '</h2><button type="button" id="invite-close" aria-label="' +
      t("close") + '" title="' + t("close") + '">' + icon("close") + '</button></div><label>' +
      t("workspaceUsername") +
      '<input name="username" required maxlength="180" autocomplete="off"></label>' +
      '<p id="invite-status" role="status"></p><button>' + icon("personPlus") + t("invite") + '</button></form>';
    inviteDialog.showModal();
    inviteDialog.querySelector("[name=username]").focus();
    return;
  }
  if (e.target.closest(".dispatch") && path() === "new-task") {
    $("#composer")?.focus();
  }
  const filter = e.target.closest("[data-filter]");
  if (filter) {
    panelFilter = filter.dataset.filter;
    draw();
    return;
  }
  const input = $("#composer");
  const pick = e.target.closest("[data-workflow-id]");
  if (pick || e.target.closest("#clear-workflow")) {
    const route = path();
    if (pending || !input || !canSelectWorkflow(route) || route !== root.dataset.view) return;
    if (pick) {
      const choice = workflowDefinitions?.find(item => item.id === pick.dataset.workflowId);
      const query = workflowQuery(input.value);
      if (!choice || query === null) return;
      const remaining = remainingTask(query, choice.name);
      if (remaining === null) return;
      workflowSelections.set(route, { id: choice.id, revision: choice.revision, name: choice.name });
      mentions.delete(route);
      drafts.set(route, verificationPrefix(input.value) + remaining);
    } else {
      workflowSelections.delete(route);
    }
    notice.hidden = true;
    dismissedSuggestion = null;
    draw();
    $("#composer").focus({ preventScroll: true });
    return;
  }
  if (e.target.closest("#mention")) {
    const pos = input.selectionStart;
    input.setRangeText(
      (pos && !/\s/.test(input.value[pos - 1]) ? " " : "") + "@",
      pos,
      input.selectionEnd,
      "end",
    );
    input.focus();
    updateDraft(input);
    dismissedSuggestion = null;
    suggestions();
    return;
  }
  const item = e.target.closest("[data-mention]");
  if (item) {
    const agent = agents.find((a) => a.id === item.dataset.mention);
    const end = input.selectionStart;
    const start = input.value.lastIndexOf("@", end - 1);
    input.setRangeText(
      "@" + agent.name + " ",
      start,
      end,
      "end",
    );
    mentions.set(path(), { id: agent.id, name: agent.name, start });
    syncReasoningControl();
    input.focus();
    drafts.set(path(), input.value);
    suggestions();
    return;
  }
  const resume = e.target.closest("[data-retry-verification]");
  if (resume) {
    const run = resume.dataset.retryVerification, route = path(), identity = user;
    if (route !== "thread/" + detail?.thread_id || detail?.verification_retry?.run_id !== run ||
        retryingVerification.has(run)) return;
    retryingVerification.add(run);
    resume.disabled = true;
    notice.hidden = true;
    try {
      await api("tasks/" + encodeURIComponent(detail.id) + "/retry-verification", "POST", { run_id: run });
    } catch (err) {
      if (user === identity && path() === route) report(err);
    } finally {
      // Also refresh after a stale action or a lost response. Another tab may have queued the run.
      if (user === identity && path() === route) await load().catch(report);
      retryingVerification.delete(run);
      const current = $("[data-retry-verification]");
      if (current?.dataset.retryVerification === run) current.disabled = false;
    }
    return;
  }
  const jump = e.target.closest("#jump-log, [data-verification-log]");
  if (jump) {
    const log = $("#execution-log");
    log.open = true;
    const target = jump.dataset.verificationLog && document.getElementById(jump.dataset.verificationLog);
    (target || log.querySelector("summary")).focus({ preventScroll: true });
    if (target) target.scrollIntoView({ block: "center" });
    else log.scrollIntoView();
    return;
  }
  const receipt = e.target.closest("[data-receipt]");
  if (receipt) {
    const target = $("#receipt-" + receipt.dataset.receipt);
    if (target) {
      $("#calls").open = true;
      target.open = true;
      target.scrollIntoView({ block: "center" });
    }
    return;
  }
  if (e.target.closest("#account-toggle")) {
    const account = $("#account-options");
    account.hidden = !account.hidden;
    $("#account-toggle").setAttribute("aria-expanded", String(!account.hidden));
  }
  const decision = e.target.closest("[data-review],[data-takeover]");
  if (decision) {
    decision.disabled = true;
    try {
      if (decision.dataset.takeover)
        await api("pr-tracking/" + decision.dataset.takeover + "/takeover", "POST");
      else await api("pr-actions/" + decision.dataset.message,"POST", {
        action: decision.dataset.review, destination: decision.dataset.destination });
      await load();
    } catch (err) { report(err); } finally { decision.disabled = false; }
    return;
  }
  const control = e.target.closest("[data-mcp-action]");
  if (control) {
    const server = control.dataset.server, action = control.dataset.mcpAction;
    const item = detail?.mcp_servers?.find(s => s.id === server);
    const context = {thread: path().startsWith("thread/") ? detail.thread_id : "", question: item?.pending_question || null};
    control.disabled = true;
    try {
      const resource = "mcp/servers/" + encodeURIComponent(server) + "/";
      if (action === "refresh") {
        const names = () => new Set((catalog.definitions || []).filter(x => x.server === server).map(x => x.id));
        const before = names();
        const status = control.closest(".connection-card").querySelector("[data-discovery-status]");
        status.removeAttribute("data-error");
        status.replaceChildren();
        control.setAttribute("aria-busy", "true");
        control.setAttribute("aria-label", t("discoveringTools"));
        discovery[server] = {pending: true};
        const result = await api(resource + action, "POST");
        await load();
        if (path() === "connections") {
          const after = names();
          discovery[server] = {
            total: result.tools,
            added: [...after].filter(id => !before.has(id)).length,
            removed: [...before].filter(id => !after.has(id)).length,
          };
          draw();
        } else delete discovery[server];
        return;
      }
      if (action === "disconnect") await api(resource + "credential", "DELETE");
      else if (action === "authorize") {
        const result = await api(resource + action, "POST", context);
        location.assign(result.url);
        return;
      } else await api(resource + action, "POST", context);
      await load();
    } catch (err) {
      if (action === "refresh" && user) {
        discovery[server] = {error: err.message};
        if (path() === "connections") draw();
      } else report(err);
    } finally { control.disabled = false; }
    return;
  }
  if (e.target.closest("[data-add-server],[data-cancel-server]")) {
    const form = $("#register-mcp"), toggle = $("[data-add-server]");
    form.hidden = !form.hidden;
    toggle.setAttribute("aria-expanded", String(!form.hidden));
    if (form.hidden) {
      form.reset();
      form.elements.auth.dispatchEvent(new Event("change", { bubbles: true }));
      toggle.focus();
    } else form.elements.name.focus();
    return;
  }
  if (e.target.closest("[data-github-preset]")) {
    const form = $("#register-mcp");
    form.elements.name.value = "GitHub";
    form.elements.url.value = "https://api.githubcopilot.com/mcp/";
    form.elements.github.checked = true;
    form.elements.auth.value = "oauth";
    form.elements.auth.dispatchEvent(new Event("change", { bubbles: true }));
    form.elements.client_id.focus();
    return;
  }
  const syncOpener = e.target.closest("[data-sync-settings]");
  if (syncOpener) {
    const dialog = document.querySelector("#sync-dialog");
    try {
      const { connected } = await api("connections/github/sync");
      dialog.innerHTML = '<form><div class="invite-heading"><h2 id="sync-title">' +
        t("pollingSettings") + '</h2><button type="button" data-close aria-label="' +
        t("close") + '" title="' + t("close") + '">' + icon("close") + '</button></div><p class="connection-state' + (connected ? ' connected' : '') + '">' +
        t(connected ? "syncConnected" : "syncMissing") + '</p><label>' + t("syncToken") +
        '<input type="password" required autocomplete="off" name="token"></label><label>' + t("syncRefresh") +
        '<input type="password" name="refresh" autocomplete="off"></label><div class="dialog-actions">' +
        (connected ? '<button type="button" data-disconnect>' + icon("unlink") + t("syncDisconnect") + '</button>' : "") +
        '<button class="primary-action">' + icon("check") + t("syncSave") + '</button></div><p role="status"></p></form>';
      dialog.querySelector("[data-close]").onclick = () => dialog.close();
      const change = async (method) => {
        try {
          await api("connections/github/sync", method, method === "PUT" ?
            { token: dialog.querySelector("[name=token]").value, refresh_token: dialog.querySelector("[name=refresh]").value || null } : undefined);
          dialog.close();
        } catch (err) {
          dialog.querySelector('[role="status"]').textContent = errorText(err.message);
        }
      };
      dialog.querySelector("form").onsubmit = (event) => { event.preventDefault(); change("PUT"); };
      if (connected) dialog.querySelector("[data-disconnect]").onclick = () => change("DELETE");
      dialog.onclose = () => { dialog.replaceChildren(); syncOpener.focus(); };
      dialog.showModal();
    } catch (err) { report(err); }
  }
  if (e.target.closest("#logout")) {
    try {
      await api("logout", "POST");
      if (user) endSession();
    } catch (err) {
      report(err);
    }
  }
});
inviteDialog.addEventListener("click", (e) => {
  if (e.target.closest("#invite-close")) inviteDialog.close();
});
inviteDialog.addEventListener("close", () => {
  if (!inviteDialog.open) inviteDialog.replaceChildren();
});
inviteDialog.addEventListener("submit", async (e) => {
  e.preventDefault();
  const thread = inviteDialog.dataset.thread;
  if (!inviteDialog.open || path() !== "thread/" + thread) return;
  const form = e.target;
  const username = form.elements.username.value.trim();
  const button = form.querySelector("button:not([type=button])");
  const status = form.querySelector("#invite-status");
  button.disabled = true;
  status.textContent = "";
  try {
    await api("threads/" + thread + "/members", "POST", { username });
    if (!inviteDialog.open || !form.isConnected || path() !== "thread/" + thread) return;
    inviteDialog.close();
    lastInvitee = username;
    $("#invite-confirmation").textContent = inviteConfirmation();
  } catch (err) {
    status.textContent = errorText(err.message);
  } finally {
    button.disabled = false;
  }
});
const childRepliesInFlight = new Set();
async function answerChild(form, choice) {
  const p = path();
  if (root.dataset.view !== p || !form.isConnected) return;
  const thread = form.closest("[data-child-thread]").dataset.childThread;
  const child = detail?.children?.find(item => item.thread_id === thread);
  if (!child?.question_id || child.question_id !== form.dataset.questionId) return;
  const text = choice || form.elements.answer.value.trim();
  const key = childQuestionKey(child);
  if (!text || childRepliesInFlight.has(key)) return;
  let submission = submissions.get(key);
  if (!submission || submission.body.text !== text) {
    submission = { body: { text, question_id: child.question_id, request_id: crypto.randomUUID() } };
    submissions.set(key, submission);
    saveSubmissions();
  }
  notice.hidden = true;
  childRepliesInFlight.add(key);
  try {
    await api("threads/" + encodeURIComponent(thread) + "/messages", "POST", submission.body);
    if (!user || submissions.get(key) !== submission) return;
    submissions.delete(key);
    drafts.delete(key);
    saveSubmissions();
    if (path() === p) await load();
  } catch (err) {
    if (!user || path() !== p) return;
    if (err.status === 409) {
      submissions.delete(key);
      drafts.delete(key);
      saveSubmissions();
      await load();
    }
    report(err);
  } finally {
    childRepliesInFlight.delete(key);
  }
}
root.addEventListener("change", (e) => {
  if (e.target.matches("#register-mcp [name=auth]")) {
    const fields = e.target.form.querySelector("[data-oauth]");
    fields.disabled = fields.hidden = e.target.value !== "oauth";
  }
});
root.addEventListener("change", e => {
  if (e.target.id === "skill-zip") {
    $("#skill-preview").replaceChildren();
    $("#skill-filename").textContent = e.target.files[0]?.name || t("dropSkill");
  }
});
root.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (e.target.id === "workflow-definition") {
    await editWorkflow("save");
    return;
  }
  if (e.target.matches(".child-reply")) {
    await answerChild(e.target, e.submitter?.value);
    return;
  }
  if (pending) return;
  const f = e.target,
    v = Object.fromEntries(new FormData(f)),
    p = path();
  pending = true;
  notice.hidden = true;
  try {
    if (f.matches(".model-connection")) {
      const id = f.dataset.id;
      v.default = f.elements.default.checked;
      for (const key of ["input_rate", "cached_rate", "output_rate"]) {
        v[key] = v[key] === "" ? null : Number(v[key]);
      }
      if (!v.api_key) delete v.api_key;
      await api("model-connections" + (id ? "/" + encodeURIComponent(id) : ""), id ? "PUT" : "POST", v);
      f.reset();
      await load();
      return;
    }
    if (f.id === "skill-upload") {
      const picker = f.elements.archive;
      const file = picker.files[0];
      if (!file) return;
      const publish = e.submitter?.name === "publish";
      const preview = f.querySelector("#skill-preview");
      const endpoint = publish ? "skills/publish?digest=" + encodeURIComponent(e.submitter.value) : "skills/preview";
      preview.replaceChildren();
      const bundle = await api(endpoint, "POST", file);
      if (publish) await load();
      else if (f.isConnected && picker.files[0] === file) preview.innerHTML = previewContents(bundle, t, esc, icon);
      return;
    }
    if (f.id === "register-mcp") {
      await api("mcp/servers", "POST", { ...v, github: f.elements.github.checked });
      const registeredForm = $("#register-mcp");
      if (registeredForm) {
        registeredForm.reset();
        registeredForm.hidden = true;
        $("[data-add-server]").setAttribute("aria-expanded", "false");
      }
      await load();
      return;
    }
    if (f.matches(".mcp-credential")) {
      const server = f.dataset.server;
      const prefix = "mcp/servers/" + encodeURIComponent(server) + "/";
      await api(prefix + "credential", "PUT", { token: v.token });
      f.reset();
      const item = detail?.mcp_servers?.find(s => s.id === server);
      if (path().startsWith("thread/") && item?.pending_question)
        await api(prefix + "resume", "POST", { thread: detail.thread_id, question: item.pending_question });
      await load();
      return;
    }
    if (f.id === "login") {
      user = await api("login", "POST", {
        ...v,
        locale: explicit ? locale : null,
      });
      restoreSubmissions();
      locale = user.locale;
      localStorage.setItem("workspace-language", locale);
      explicit = false;
      connectEvents();
      await load();
    }
    if (f.id === "upload-wheel" && user?.plugin_admin && p === "plugins") {
      const input = f.elements.wheel;
      if (input.disabled || !input.files.length) return;
      input.disabled = true;
      updateWheelSelection(input);
      try {
        await api("plugins?filename=" + encodeURIComponent(v.wheel.name), "POST", v.wheel);
        input.value = "";
        await refreshPlugins();
      } finally {
        input.disabled = false;
        if (input.isConnected) updateWheelSelection(input);
      }
    }
    if (f.id === "definition") {
      v.tools = new FormData(f).getAll("tools");
      v.delegate_ids = new FormData(f).getAll("delegate_ids");
      const id = p.split("/")[1];
      v.skill_ids = Array.from(f.querySelectorAll("[data-skill]:checked"), box => box.closest(".skill-choice").querySelector("select").value);
      const boundAgent = agents.find(a => a.id === id);
      const bound = boundAgent?.skill_ids || [];
      v.model = v.model_connection === "legacy" ? boundAgent?.model : "";
      if (!v.model_connection || v.model_connection === "legacy") v.model_connection = null;
      const definition = {
        name: v.name, instructions: v.instructions, model: v.model, model_connection: v.model_connection,
        tools: v.tools, skill_ids: v.skill_ids, delegate_ids: v.delegate_ids,
      };
      if ("fallback_model_connection" in v) {
        definition.fallback_model_connection = v.fallback_model_connection || null;
      }
      const compatEl = f.querySelector('[name="api_compatibility"]');
      if (compatEl) {
        definition.api_compatibility = compatEl.value || "openai";
        const enabledEl = f.querySelector('[name="reasoning_enabled"]');
        const effortEl = f.querySelector('[name="reasoning_effort"]');
        definition.reasoning_enabled = Boolean(enabledEl?.checked);
        definition.reasoning_effort = effortEl?.value || "medium";
      }
      const skillsChanged = v.skill_ids.length !== bound.length || v.skill_ids.some(release => !bound.includes(release));
      const configChanged = skillsChanged || Array.from(f.querySelectorAll("[name=instructions], [name=model_connection], [name=fallback_model_connection], [name=api_compatibility], [name=reasoning_enabled], [name=reasoning_effort], [name=tools], [name=delegate_ids]"))
        .some((field) => field.type === "checkbox"
          ? field.checked !== field.defaultChecked
          : field.tagName === "SELECT" ? field.value !== (Array.from(field.options).find(o => o.defaultSelected)?.value || "")
          : field.value !== field.defaultValue);
      const nameOnly = id && !configChanged;
      const agent = await api(
        id ? "agents/" + id : "agents",
        nameOnly ? "PATCH" : id ? "PUT" : "POST",
        nameOnly ? { name: v.name } : definition,
      );
      location.hash = "agent/" + agent.id;
    }
    if (f.id === "compose" || f.id === "review-workflow") {
      if (root.dataset.view !== p) return;
      const workflow = f.id === "review-workflow";
      const choice = e.submitter?.closest("[data-question]");
      if (choice && choice.dataset.question !== detail?.question_id) return;
      const draft = workflow ? v.text : $("#composer").value;
      const isReply = p.startsWith("thread/");
      // Initial indentation can turn a command into a literal code example.
      const text = choice ? e.submitter.textContent : isReply ? draft.trim() : draft;
      if (!text.trim()) return;
      const bound = workflowSelections.get(p);
      const invocation = canSelectWorkflow(p) && !bound && isWorkflowRequest(text);
      if (invocation && workflowQuery(text) === "") {
        dismissedSuggestion = null;
        suggestions();
        $("#composer").focus();
        return;
      }
      if ((bound || invocation) && !catalog.workflow_routing) throw Error("wfNotReady");
      const url = workflow ? "workflows/review" : isReply ? "threads/" + p.slice(7) + "/messages" : "tasks";
      const plan = workflow ? reviewFields(f, true) : null;
      const selected = mentions.get(p);
      const mention =
        !isReply && !bound && !invocation && selected && hasSelectedMention(draft, selected)
          ? selected
          : null;
      const effortEl = $("#reasoning-effort");
      const reasoningEffort = !bound && !invocation ? effortEl?.value : undefined;
      let submission = submissions.get(p);
      if (
        !submission ||
        (workflow && (JSON.stringify(submission.body.verify) !== JSON.stringify(plan.verify) ||
          JSON.stringify(submission.body.parallel) !== JSON.stringify(plan.parallel))) ||
        submission.body.text !== text ||
        submission.body.workflow?.id !== bound?.id ||
        submission.body.workflow?.revision !== bound?.revision ||
        submission.body.agent_id !== mention?.id ||
        submission.body.reasoning_effort !== reasoningEffort ||
        (choice && submission.body.question_id !== choice.dataset.question)
      ) {
        const body = { text, request_id: crypto.randomUUID() };
        if (workflow) Object.assign(body, { parallel: plan.parallel, join: "all", verify: plan.verify });
        if (isReply) body.question_id = detail.question_id;
        if (bound) body.workflow = { id: bound.id, revision: bound.revision };
        if (mention) body.agent_id = mention.id;
        if (reasoningEffort) body.reasoning_effort = reasoningEffort;
        submission = {
          body,
          ...(bound ? { workflowName: bound.name } : {}),
          ...(choice ? { choiceDraft: draft } : {}),
          mention: mention && { ...mention },
        };
        submissions.set(p, submission);
        saveSubmissions();
      }
      let task;
      try {
        task = await api(url, "POST", submission.body);
      } catch (err) {
        // Application rejections (such as a stale question) can be corrected and sent anew.
        if (
          user &&
          err.status >= 400 &&
          err.status < 500 &&
          err.status !== 408
        ) {
          submissions.delete(p);
          saveSubmissions();
        }
        if (err.message === "workflow_unavailable" && user && path() === p) {
          const current = revision;
          const refreshed = await api("workflows/definitions").catch(() => null);
          if (user && path() === p && current === revision) workflowDefinitions = refreshed;
        }
        throw err;
      }
      if (!user || submissions.get(p) !== submission) return;
      submissions.delete(p);
      saveSubmissions();
      if (workflow) {
        // Keep a named configuration open, but reset the one-off manual form.
        if (workflowEditor.id || workflowEditor.name || workflowEditor.description) {
          reviewDraft.text = "";
        } else {
          reviewDraft = {};
          workflowEditor = {};
        }
      } else if (!choice) {
        if (drafts.get(p) !== draft) return;
        if (submission.choiceDraft) drafts.set(p, submission.choiceDraft);
        else drafts.delete(p);
        mentions.delete(p);
        workflowSelections.delete(p);
      }
      if (path() !== p) return;
      if (p === "router" || isReply) await load();
      else location.hash = "thread/" + task.thread_id;
    }
  } catch (err) {
    report(err);
  } finally {
    pending = false;
    refreshShared();
  }
});
window.addEventListener("hashchange", () => {
  dismissedSuggestion = null;
  lastInvitee = "";
  inviteDialog.close();
  composing = false;
  notice.hidden = true;
  load().catch(report);
});
async function refreshShared() {
  if (!needsRefresh || !user || pending || refreshing || loading || composing) return;
  const p = path(),
    n = revision;
  needsRefresh = false;
  if (!["thread", "tasks", "router", "new-task", "start", "agents", "agent", "new", "edit"].includes(p.split("/")[0])) return;
  refreshing = true;
  try {
    if ($("#definition")) {
      const latest = await api("agents");
      if (user && n === revision && p === path()) {
        agents = latest;
        refreshDelegateChoices(latest);
      }
      return;
    }
    const [latestAgents, rows, threadDetail, meter] = await Promise.all([
      api("agents"),
      api("tasks"),
      readThread(p),
      p === "tasks" ? api("usage") : null,
    ]);
    if (!user || n !== revision || p !== path()) return;
    if (composing || pending) {
      needsRefresh = true;
      return;
    }
    if (
      JSON.stringify(latestAgents) === JSON.stringify(agents) &&
      JSON.stringify(rows) === JSON.stringify(tasks) &&
      JSON.stringify(threadDetail) === JSON.stringify(detail) &&
      JSON.stringify(meter) === JSON.stringify(summary)
    )
      return;
    agents = latestAgents;
    tasks = rows;
    detail = threadDetail;
    summary = meter;
    draw();
  } catch (err) {
    if (n === revision && p === path()) report(err);
  } finally {
    refreshing = false;
    refreshShared();
  }
}
function endSession() {
  discovery = {};
  lastInvitee = "";
  clearComposerSession();
  const previous = events;
  events = null;
  previous?.close();
  clearTimeout(reconnectTimer);
  clearTimeout(pluginTimer);
  releases = null;
  catalogDirty = false;
  inviteDialog.close();
  user = null;
  tasks = [];
  detail = null;
  explicit = loading = composing = needsRefresh = false;
  revision++;
  location.hash = "router";
  draw();
}
function connectEvents() {
  if (!user || events) return;
  const socket = new WebSocket("/api/events");
  events = socket;
  let catalogRevision;
  let taskRevision;
  socket.onmessage = ({data}) => {
    if (events !== socket) return;
    const message = JSON.parse(data);
    const next = message.catalog_revision ?? 0;
    if (next !== catalogRevision) {
      catalogRevision = next;
      catalogDirty = true;
      refreshToolChoices();
    }
    if (Number.isInteger(message.revision) && message.revision !== taskRevision) {
      taskRevision = message.revision;
      needsRefresh = true;
      refreshShared();
    }
  };
  socket.onclose = ({code}) => {
    if (events !== socket) return;
    events = null;
    if (code === 1008) {
      endSession();
      return;
    }
    reconnectTimer = setTimeout(async () => {
      try {
        const identity = await api("me");
        if (user && user.id !== identity.id) {
          location.reload();
          return;
        }
      } catch {
        // After a disconnect the next subscription reads the durable snapshot.
      }
      connectEvents();
    }, 1000);
  };
}
try {
  user = await api("me");
  restoreSubmissions();
  locale = user.locale;
  connectEvents();
} catch (err) {
  if (err.message !== "login_required") report(err);
}
await load().catch(report);
