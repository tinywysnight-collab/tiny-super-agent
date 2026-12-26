import { createTraceExplorer } from "./trace_explorer.js?v=f0f46327a980";
import { copy } from "./strings.js?v=995d7fd237ce";
import "./markdown-it.min.js?v=494ba53db1aa";
import { modelPage, modelSelector, modelPolicy, PROTOCOL_DEFAULTS, PROTOCOL_HINT_KEYS } from "./models.js?v=0b31933f3040";
import { connectionPage, personalSettingsPage, threadConnections } from "./mcp.js?v=6c272b198dde";
import { channelPage } from "./channels.js?v=48bab4a3479f";
import { skillPage, previewContents, skillChoices } from "./skills.js?v=b47ee46915b8";
import { observabilityPage, renderLiveTraceBanner, traceInspector, traceRunStatus } from "./observability.js?v=675f944465ad";
import { createEvalsController, renderAgentRolloutPanel, renderEditReleaseModeControl } from "./evals.js?v=bd95285381ac";
let mcpServers = [];
let channelState = { channels: [] };
let observabilityState = null;
let agentRolloutState = null;
const rolloutHistoryDrafts = new Map();
let memoryState = null;
let memoryActiveScope = "user";
let memorySelectedAgentId = "";
const memorySelectedFile = new Map();
const memoryDrafts = new Map();
const memoryCustomFiles = new Map();
let memoryNewFileInput = "";
let memorySearchQuery = "";
let memorySearchScope = "all";
let memorySearchResults = null;
let memoryLoadSeq = 0;
function clearMemoryUiState() {
  memoryLoadSeq++;
  memoryState = null;
  memoryActiveScope = "user";
  memorySelectedAgentId = "";
  memorySelectedFile.clear();
  memoryDrafts.clear();
  memoryCustomFiles.clear();
  memoryNewFileInput = "";
  memorySearchQuery = "";
  memorySearchScope = "all";
  memorySearchResults = null;
}
let threadTraces = null;
const liveTracesByTask = new Map();
const traceOpenByThread = new Map();
const showSupersededRuns = new Set();
let discovery = {};
let skillReleases = [];
let sandboxConfig = { enabled: false, profiles: [] };
const sandboxSelection = new Map();
const sandboxAdvancedOpen = new Map();
const sandboxChoicePrompt = new Map();
const sandboxPendingConfirm = new Map();
const sandboxFilesOpen = new Map();
const sandboxHistoryOpen = new Map();
const sandboxMoreOpen = new Set();
let sandboxPoliciesOpen = false;

const root = document.querySelector("#app");
const notice = document.querySelector("#notice");
const inviteDialog = document.querySelector("#invite-dialog");
let zoomDialog = document.querySelector("#image-zoom-dialog");
if (!zoomDialog) {
  zoomDialog = document.createElement("dialog");
  zoomDialog.id = "image-zoom-dialog";
  zoomDialog.setAttribute("aria-labelledby", "image-zoom-title");
  document.body.append(zoomDialog);
}
let activeZoomExport = null;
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
let subscribedLiveThread;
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
const composerAttachments = new Map();
const renameSubmissions = new Map();
const toolApprovalDrafts = new Map();
const planApproveRequests = new Map();
let nextLocalAttachSeq = 0;
let composerSessionEpoch = 0;

function clearStagedComposerAttachments() {
  composerSessionEpoch++;
  for (const items of composerAttachments.values()) {
    for (const item of items) item.file = null;
  }
  composerAttachments.clear();
  renameSubmissions.clear();
  toolApprovalDrafts.clear();
  planApproveRequests.clear();
}

function formatBytes(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(1).replace(/\.0$/, "") + " KB";
  return (n / (1024 * 1024)).toFixed(2).replace(/\.?0+$/, "") + " MB";
}

function getRouteAttachments(route = path()) {
  if (!composerAttachments.has(route)) composerAttachments.set(route, []);
  return composerAttachments.get(route);
}

function composerAttachmentsHtml(route = path()) {
  const items = composerAttachments.get(route) || [];
  const chips = items.map((item) => {
    const statusText = item.status === "uploading"
      ? t("attachUploading")
      : item.status === "error"
        ? [item.errorModel, errorText(item.errorCode || "invalid_input"),
            mediaErrors.has(item.errorCode) && item.errorCode !== "no_compatible_agent"
              ? t(route.startsWith("thread/") ? "mediaFixedThread" : "mediaFix") : ""].filter(Boolean).join(" ")
        : formatBytes(item.size);
    const retryBtn = item.status === "error" && (item.file || item.uploadId)
      ? '<button type="button" data-attach-retry="' + esc(item.localId) + '">' + icon("refresh") + esc(t("attachRetry")) + '</button>'
      : '';
    return '<span class="attachment-chip" data-attach-chip="' + esc(item.localId) + '" data-status="' + esc(item.status) + '">' +
      icon("file") + '<b>' + esc(item.name) + '</b> <small>' + esc(statusText) + '</small>' +
      retryBtn +
      '<button type="button" data-attach-remove="' + esc(item.localId) + '" aria-label="' + esc(t("attachRemove") + " " + item.name) + '">' +
      icon("close") + esc(t("attachRemove")) + '</button></span>';
  }).join("");
  if (route.startsWith("pending/")) {
    return '<div class="composer-attach-area" data-question-files="' + esc(route) + '">' +
      '<label class="btn">' + icon("upload") + esc(t("attachFiles")) +
      '<input type="file" multiple hidden accept=".png,.jpg,.jpeg,.pdf,.txt,.md,.csv,.json"></label>' +
      '<div class="composer-attachments" aria-live="polite">' + chips + '</div></div>';
  }
  return '<div class="composer-attach-area"><input type="file" id="composer-file-input" multiple accept=".png,.jpg,.jpeg,.pdf,.txt,.md,.csv,.json" hidden>' +
    '<p class="composer-sharing-note">' + esc(t("attachSharingNote")) + '</p>' +
    '<div class="composer-attachments" id="composer-attachments" aria-live="polite">' + chips + '</div></div>';
}

function refreshComposerAttachmentsDom(route = path()) {
  if (route.startsWith("pending/")) {
    const area = $('[data-question-files="' + CSS.escape(route) + '"]');
    if (area) area.outerHTML = composerAttachmentsHtml(route);
    return;
  }
  if (path() !== route) return;
  const wrap = $("#compose .composer-attach-area");
  if (wrap) wrap.outerHTML = composerAttachmentsHtml(route);
  const sendBtn = $("#send");
  if (sendBtn) {
    const items = composerAttachments.get(route) || [];
    sendBtn.disabled = items.some((it) => it.status === "uploading" || it.status === "error");
  }
}

const mediaErrors = new Set(["image_upload_disabled", "pdf_upload_disabled", "attachment_read_disabled", "no_compatible_agent"]);
function uploadTarget(route) {
  if (route.startsWith("pending/")) return { thread_id: route.split("/")[1] };
  if (route.startsWith("thread/")) return { thread_id: route.slice(7) };
  const draft = drafts.get(route) || "";
  const picked = [...(selectedTaskAgents.get(route) || [])];
  const validChips = getRouteMentions(route).filter((m) => hasSelectedMention(draft, m));
  const combined = [...new Set([...picked, ...validChips.map((m) => m.agent_id)])];
  if (combined.length > 1) return { agent_ids: combined };
  if (combined.length === 1) return { agent_id: combined[0] };
  const tail = draft.match(/(?<![\w@])@(.*)/u)?.[1]?.toLowerCase();
  if (tail) {
    const matches = agents.filter(a => tail.startsWith(a.name.toLowerCase()) &&
      (!tail[a.name.length] || /[\s,:，：。！？!?]/u.test(tail[a.name.length])))
      .sort((a, b) => b.name.length - a.name.length);
    if (matches.length && matches[0].name.length !== matches[1]?.name.length)
      return { agent_id: matches[0].id };
  }
  return {};
}
function attachmentKind(item) {
  if (/\.pdf$/i.test(item.name)) return "pdf";
  return /\.jpe?g$|\.png$/i.test(item.name) ? "image" : "";
}

// Serialize the two selections so the second check includes the first staged ID.
// A destination change invalidates pending checks, never an already accepted retry.
function refreshStagedFiles(route) {
  const items = composerAttachments.get(route);
  if (!submissions.has(route) && items?.some(attachmentKind) &&
      items.every(item => item.uploadId && item.status !== "uploading"))
    checkComposerFiles(route, true);
}
async function checkComposerFiles(route, force = false) {
  const items = composerAttachments.get(route);
  if (!items?.length || (submissions.has(route) && !force)) return;
  const target = uploadTarget(route);
  const key = JSON.stringify(target);
  if (!force && items.target === key) return;
  items.target = key;
  const generation = items.generation = (items.generation || 0) + 1;
  const epoch = composerSessionEpoch;
  const current = () => epoch === composerSessionEpoch && items.generation === generation &&
    composerAttachments.get(route) === items;
  const retained = [];
  const submitted = new Set(submissions.get(route)?.body.attachment_ids || []);
  const selection = items.filter(item => !submitted.has(item.uploadId));
  for (const item of selection) {
    if (item.status === "error" && !mediaErrors.has(item.errorCode) && !item.retry) continue;
    item.status = "uploading";
  }
  refreshComposerAttachmentsDom(route);
  for (const item of selection) {
    if (!current()) return;
    if (item.status !== "uploading") continue;
    item.retry = false;
    item.errorCode = item.errorModel = null;
    const kind = attachmentKind(item);
    try {
      if (kind) {
        await api("uploads/check", "POST", {
          ...target, attachment_ids: retained, media: [kind],
        });
        if (!current()) return;
      }
      if (!item.uploadId) {
        const query = new URLSearchParams({ name: item.name, ...target });
        if (kind) for (const id of retained) query.append("attachment_id", id);
        const res = await api("uploads?" + query, "POST", item.file);
        if (!current()) {
          if (epoch === composerSessionEpoch && res?.id)
            api("uploads/" + encodeURIComponent(res.id), "DELETE").catch(() => {});
          return;
        }
        item.uploadId = res.id;
        item.size = res.size_bytes ?? item.size;
      }
      retained.push(item.uploadId);
      item.status = "ready";
    } catch (err) {
      if (!current()) return;
      item.status = "error";
      item.errorCode = err.message || "invalid_input";
      item.errorModel = err.model;
    }
    refreshComposerAttachmentsDom(route);
  }
}

async function stageComposerFiles(route, fileList) {
  if (!fileList?.length) return;
  const list = getRouteAttachments(route);
  for (const file of Array.from(fileList)) {
    if (list.length >= 2) {
      report(Error("attachment_limit_exceeded"));
      break;
    }
    list.push({ localId: "att-" + (++nextLocalAttachSeq), file, name: file.name,
      size: file.size, status: "uploading", uploadId: null, errorCode: null });
  }
  await checkComposerFiles(route, true);
}

async function removeComposerAttachment(route, localId) {
  const list = composerAttachments.get(route);
  const idx = list?.findIndex(x => x.localId === localId) ?? -1;
  if (idx < 0) return;
  const [removed] = list.splice(idx, 1);
  list.generation++;
  refreshComposerAttachmentsDom(route);
  if (removed.uploadId) api("uploads/" + encodeURIComponent(removed.uploadId), "DELETE").catch(() => {});
  await checkComposerFiles(route, true);
}

async function retryComposerAttachment(route, localId) {
  const item = composerAttachments.get(route)?.find(x => x.localId === localId);
  if (!item) return;
  item.retry = true;
  await checkComposerFiles(route, true);
}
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
  download: "M12 3v13m-5-5 5 5 5-5 M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2",
  zoom: "M11 19a8 8 0 1 0 0-16 8 8 0 0 0 0 16 M21 21l-4.35-4.35 M11 8v6 M8 11h6",
  pull: "M6 5v14 M18 19v-7a5 5 0 0 0-5-5h-2 M14 4l-3 3 3 3 M6 3a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M6 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4 M18 17a2 2 0 1 0 0 4 2 2 0 0 0 0-4",
  plus: "M12 5v14M5 12h14",
  layout: "M3 5h18v14H3z M9 5v14",
  sandbox: "M4 4h16a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M6 9l3 3-3 3 M12 15h5",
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
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6 M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3h.1a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8v.1a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1",
  alert: "M12 9v4 M12 17h.01 M10.3 3.9 1.8 18.2A2 2 0 0 0 3.5 21h17a2 2 0 0 0 1.7-2.8L13.7 3.9a2 2 0 0 0-3.4 0",
  activity: "M22 12h-4l-3 9L9 3l-3 9H2",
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

function githubPill(task) {
  if (task.channel_provider !== "github") return "";
  const state = task.github_state || "unknown";
  const kind = task.channel_item_kind === "pr" ? "PR" : "Issue";
  return '<span class="gh-status" data-github-state="' + esc(state) + '">' +
    icon("pull") + kind + " · " + esc(t("gh_" + state)) + "</span>";
}

const drafts = new Map();
const reasoningEfforts = new Map();
const executionModes = new Map();
const rerunRequests = new Map();
const mentions = new Map();
const selectedTaskAgents = new Map();
function utf16OffsetToCodePointOffset(str, utf16Index) {
  return Array.from(str.slice(0, Math.max(0, utf16Index))).length;
}
function getRouteMentions(route) {
  const raw = mentions.get(route);
  if (!raw) return [];
  if (Array.isArray(raw)) return raw;
  const text = raw.text || "@" + (raw.handle || raw.name || "");
  const start = raw.start ?? 0;
  return [{
    agent_id: raw.agent_id || raw.id,
    text,
    start,
    end: raw.end ?? (start + text.length),
    name: raw.name || "",
    handle: raw.handle || null,
  }];
}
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
    drafts.set(route, submission.body.text);
    if (submission.body?.reasoning_effort) {
      reasoningEfforts.set(route, String(submission.body.reasoning_effort));
    }
    if (submission.body?.execution_mode === "plan") {
      executionModes.set(route, "plan");
    }
    if (Array.isArray(submission.attachments) && submission.attachments.length) {
      composerAttachments.set(
        route,
        submission.attachments.map((att) => ({
          localId: "att-" + (++nextLocalAttachSeq),
          file: null,
          name: String(att.name || att.uploadId || "attachment"),
          size: Number(att.size || 0),
          status: "ready",
          uploadId: String(att.uploadId),
          errorCode: null,
        })),
      );
    } else if (Array.isArray(submission.body?.attachment_ids) && submission.body.attachment_ids.length) {
      composerAttachments.set(
        route,
        submission.body.attachment_ids.map((id) => ({
          localId: "att-" + (++nextLocalAttachSeq),
          file: null,
          name: String(id),
          size: 0,
          status: "ready",
          uploadId: String(id),
          errorCode: null,
        })),
      );
    }
    if (Array.isArray(submission.mention_tokens) && submission.mention_tokens.length) {
      mentions.set(route, submission.mention_tokens.map((mt) => ({ ...mt })));
    } else if (submission.mention) {
      const mention = submission.mention;
      const mText = mention.text || ("@" + mention.name);
      const mStart = mention.start ?? submission.body.text.indexOf(mText);
      if (mStart >= 0) {
        mentions.set(route, [{
          agent_id: mention.agent_id || mention.id,
          name: mention.name,
          handle: mention.handle || null,
          text: mText,
          start: mStart,
          end: mStart + mText.length,
        }]);
      }
    }
    if (Array.isArray(submission.body?.agent_ids) && submission.body.agent_ids.length) {
      selectedTaskAgents.set(route, new Set(submission.body.agent_ids));
    }
  }
}
function clearComposerSession() {
  submissions.clear();
  saveSubmissions();
  drafts.clear();
  reasoningEfforts.clear();
  executionModes.clear();
  rerunRequests.clear();
  mentions.clear();
  selectedTaskAgents.clear();
  sandboxSelection.clear();
  sandboxAdvancedOpen.clear();
  sandboxChoicePrompt.clear();
  sandboxPendingConfirm.clear();
  sandboxFilesOpen.clear();
  sandboxHistoryOpen.clear();
  sandboxMoreOpen.clear();
  clearStagedComposerAttachments();
}
let panelFilter = "all";
function agentName(a) {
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
function messageByline(sender, avatar, source, stamp, timeSource, agentId, badgesHtml = "") {
  const initial = [...(sender || "")][0]?.toLocaleUpperCase() || "";
  return '<span class="message-byline">' + (agentId ? agentAvatar(agentId, sender) :
    '<span class="message-avatar" aria-hidden="true">' + (avatar || esc(initial)) + '</span>') + '<strong class="message-sender">' + esc(sender) + '</strong>' +
    (badgesHtml ? " " + badgesHtml : "") +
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

function messageBody(text, id, preview, latest = false, useMarkdown = preview) {
  const content = useMarkdown ? markdown.render(String(text ?? "")).trimEnd() : linkedText(text);
  return '<div class="message-body' + (preview ? ' reply-preview' : '') + (useMarkdown ? ' markdown' : '') + '" id="' +
    esc(id) + '"' + (preview && latest ? ' data-latest' : '') + '>' + content + '</div>';
}
function githubMessage(d, m) {
  const raw = String(m.text || "");
  const urlMatch = /^(?:URL:\s*)(https:\/\/github\.com\/[^\s]+)$/m.exec(raw) || /\n(https:\/\/github\.com\/[^\s]+)$/.exec(raw);
  let text = urlMatch ? raw.replace(urlMatch[0], "").replace(/\n{3,}/g, "\n\n").trim() : raw;
  const update = /^GitHub (PR|Issue) ([^\s]+#\d+) (merged|closed|reopened)$/.exec(text);
  if (update) text = update[1] + " " + update[2] + " · " + t("gh_" + update[3]);
  const lines = text.split("\n");
  const heading = lines[0] || t("prUpdate");
  const isComment = /comment/i.test(heading);
  const byline = messageByline(
    isComment ? t("githubComment") : t("prUpdate"),
    icon("pull"),
    t("sourceChannel"),
    m.created,
    m.time_source,
  );
  const link = urlMatch
    ? '<a class="source-link" href="' + esc(urlMatch[1]) + '" target="_blank" rel="noopener noreferrer">' +
      t("viewOnGithub") + icon("externalLink") + "</a>"
    : "";
  return '<article class="external ' + (isComment ? "github-comment" : "sync-event") + '">' + byline +
    '<div class="message-body">' + linkedText(text) + "</div>" + link + "</article>";
}

function wdReasonText(reason) {
  const key = "wdReason_" + (reason || "repeat_error");
  return (copy[locale] || copy.en)[key] || reason || "repeat_error";
}
function optionDisplayLabel(q, optionValue) {
  if (q?.kind !== "watchdog") return optionValue;
  const def = (q.option_defs || []).find(item => item?.value === optionValue);
  if (def?.label_key) return t(def.label_key);
  if (optionValue === "Continue") return t("wdOptContinue");
  if (optionValue === "Finish with available evidence") return t("wdOptFinishEvidence");
  return optionValue;
}
function watchdogWaitBanner(d, q, runId) {
  if (q?.kind !== "watchdog") return "";
  const reasonLabel = wdReasonText(q.watchdog?.reason);
  const bannerText = t("wdWaitBanner").replace("{reason}", () => reasonLabel);
  const matchedRun = (d.execution_log || []).find(r => r.run === runId) ||
    (d.execution_log || []).findLast(r => r.state === "waiting") ||
    (d.execution_log || []).at(-1);
  const traceId = matchedRun?.trace_id || "";
  const decisionId = q.watchdog?.decision_id || "";
  const href = "#thread/" + encodeURIComponent(d.thread_id) +
    (traceId ? "?trace=" + encodeURIComponent(traceId) + (decisionId ? "&decision=" + encodeURIComponent(decisionId) : "") : "");
  return '<aside class="watchdog-wait-banner" data-watchdog-wait role="note">' +
    '<span class="pill watchdog-pill">' + esc(t("wdWaitBadge")) + '</span>' +
    '<span class="watchdog-wait-text">' + esc(bannerText) + '</span>' +
    (traceId || decisionId
      ? '<a class="watchdog-trace-link" data-watchdog-trace-link href="' + esc(href) + '">' +
        esc(t("wdInspectDecision")) + ' ↗</a>'
      : '') +
    '</aside>';
}
function messageAttachmentsHtml(d, attachments) {
  if (!Array.isArray(attachments) || !attachments.length) return "";
  return '<div class="message-attachments">' + attachments.map((att) =>
    '<a class="attachment-download" data-attachment-download="' + esc(att.id) + '" href="/api/threads/' +
    encodeURIComponent(d.thread_id) + '/files/' + encodeURIComponent(att.id) + '" download="' + esc(att.display_name) + '">' +
    icon("file") + '<span>' + esc(att.display_name) + '</span><small>' + esc(formatBytes(att.size_bytes)) + '</small></a>'
  ).join("") + '</div>';
}
function isExportPreviewableImage(exp) {
  return Boolean(exp && (exp.mime_type === "image/png" || exp.mime_type === "image/jpeg"));
}
function renderImageZoomModalContent() {
  if (!activeZoomExport || !zoomDialog) return;
  const focusedId = zoomDialog.contains(document.activeElement) ? document.activeElement.id : "";
  const exp = activeZoomExport;
  const downloadHref = "/api/threads/" + encodeURIComponent(exp.threadId) + "/files/" + encodeURIComponent(exp.id);
  const inlineSrc = downloadHref + "?disposition=inline";
  const dims = exp.width && exp.height ? exp.width + "×" + exp.height + " · " : "";
  zoomDialog.innerHTML =
    '<div class="image-zoom-shell" data-zoom-modal-file="' + esc(exp.id) + '">' +
    '<div class="image-zoom-head"><div class="image-zoom-meta"><h2 id="image-zoom-title">' + esc(t("zoomImageTitle")) +
    '</h2><strong data-zoom-filename>' + esc(exp.display_name) + '</strong><small>' +
    esc(dims + exp.mime_type + " · " + formatBytes(exp.size_bytes)) + '</small></div>' +
    '<div class="image-zoom-actions">' +
    '<label class="image-zoom-language">' + icon("globe") + '<span>' + esc(t("language")) + '</span>' + lang("zoom-locale") + '</label>' +
    '<a class="btn" data-zoom-download="' + esc(exp.id) + '" href="' +
    esc(downloadHref) + '" download="' + esc(exp.display_name) + '">' + icon("download") +
    '<span>' + esc(t("downloadFile")) + '</span></a>' +
    '<button type="button" id="image-zoom-close" aria-label="' + esc(t("closePreview")) + '" title="' +
    esc(t("closePreview")) + '">' + icon("close") + '<span>' + esc(t("closePreview")) + '</span></button></div></div>' +
    '<div class="image-zoom-stage"><img src="' + esc(inlineSrc) + '" alt="' + esc(exp.display_name) + '"></div></div>';
  if (focusedId) {
    zoomDialog.querySelector("#" + CSS.escape(focusedId))?.focus({ preventScroll: true });
  }
}
function openImageZoomModal(threadId, exp) {
  if (!isExportPreviewableImage(exp)) return;
  activeZoomExport = {
    threadId,
    id: exp.id,
    display_name: exp.display_name,
    mime_type: exp.mime_type,
    size_bytes: exp.size_bytes,
    width: exp.width,
    height: exp.height,
  };
  renderImageZoomModalContent();
  if (!zoomDialog.open) zoomDialog.showModal();
  zoomDialog.querySelector("#image-zoom-close")?.focus();
}
function closeImageZoomModal({ restoreFocus = true } = {}) {
  const prev = activeZoomExport;
  activeZoomExport = null;
  if (zoomDialog?.open) zoomDialog.close();
  zoomDialog?.replaceChildren();
  if (restoreFocus && prev && path() === "thread/" + prev.threadId) {
    $('[data-zoom-export="' + CSS.escape(prev.id) + '"]')?.focus({ preventScroll: true });
  }
}
function renderThreadExports(d) {
  if (!Array.isArray(d.exports) || !d.exports.length) return "";
  return '<section class="thread-exports" id="thread-exports"><h2>' + esc(t("exportedFilesHeading")) + '</h2><div class="export-cards">' +
    d.exports.map((exp) => {
      const originLabel = exp.source_scope === "sandbox" ? t("sbOriginSandbox") : t("sbOriginThread");
      const sourceScope = exp.source_scope || "thread";
      const downloadHref = "/api/threads/" + encodeURIComponent(d.thread_id) + "/files/" + encodeURIComponent(exp.id);
      const dims = exp.width && exp.height ? exp.width + "×" + exp.height + " · " : "";
      const meta = [
        exp.agent_name,
        dims + exp.mime_type + " · " + formatBytes(exp.size_bytes),
      ].filter(Boolean).join(" · ");
      if (isExportPreviewableImage(exp)) {
        const inlineSrc = downloadHref + "?disposition=inline";
        return '<article class="export-card export-image-card" data-export-card="' + esc(exp.id) + '" data-source-scope="' + esc(sourceScope) + '">' +
          '<button type="button" class="export-image-preview-btn" data-zoom-export="' + esc(exp.id) +
          '" aria-label="' + esc(t("previewImage") + ": " + exp.display_name) + '">' +
          '<img class="export-image-thumb" src="' + esc(inlineSrc) + '" alt="' + esc(exp.display_name) + '" loading="lazy">' +
          '<span class="export-zoom-pill">' + icon("zoom") + '<span>' + esc(t("previewImage")) + '</span></span></button>' +
          '<div class="export-image-footer"><div class="export-image-info"><strong>' + esc(exp.display_name) +
          '<span class="export-origin-pill">' + esc(originLabel) + '</span></strong><small>' + esc(meta) + '</small></div>' +
          '<a class="btn export-download-btn" data-export-download="' + esc(exp.id) + '" data-source-scope="' + esc(sourceScope) +
          '" href="' + esc(downloadHref) + '" download="' + esc(exp.display_name) + '">' + icon("download") +
          '<span>' + esc(t("downloadFile")) + '</span></a></div></article>';
      }
      return '<a class="export-card" data-export-download="' + esc(exp.id) + '" data-source-scope="' +
        esc(sourceScope) + '" href="' + esc(downloadHref) + '" download="' + esc(exp.display_name) + '">' +
        icon("file") + '<strong>' + esc(exp.display_name) + '<span class="export-origin-pill">' +
        esc(originLabel) + '</span></strong><small>' + esc(meta) + '</small></a>';
    }).join("") + '</div></section>';
}
function renderRenameProposals(d) {
  const proposals = (d.pending_questions || []).filter(q => q.kind === "rename_thread" && q.question_id);
  if (!proposals.length) return "";
  return proposals.map((q) => {
    const isOwner = user && user.id === (q.owner || d.owner);
    const promptText = t("renameProposalPrompt").replace("{title}", () => String(q.proposed_title || ""));
    const controls = isOwner
      ? '<div class="rename-proposal-actions">' +
        '<button type="button" data-rename-decision="confirm" data-question-id="' + esc(q.question_id) + '">' + icon("check") + esc(t("confirmRename")) + '</button>' +
        '<button type="button" data-rename-decision="cancel" data-question-id="' + esc(q.question_id) + '">' + icon("close") + esc(t("declineRename")) + '</button></div>'
      : '<small class="rename-owner-note">' + esc(t("renameOwnerOnlyNote")) + '</small>';
    return '<aside class="rename-proposal-card" data-rename-question="' + esc(q.question_id) + '">' +
      '<div><span class="pill progress-pill">' + esc(t("renameProposalBadge")) + '</span> <strong>' + esc(promptText) + '</strong></div>' +
      controls + '</aside>';
  }).join("");
}
function ensureToolApprovalDraft(threadId, q) {
  const key = threadId + ":" + q.question_id;
  const actions = Array.isArray(q.action_requests) ? q.action_requests : [];
  let state = toolApprovalDrafts.get(key);
  if (!state || state.items.length !== actions.length) {
    state = {
      requestId: null,
      items: actions.map((ar) => ({
        type: "approve",
        argsText: JSON.stringify(ar?.args ?? {}, null, 2),
        message: "",
        jsonError: false,
      })),
    };
    toolApprovalDrafts.set(key, state);
  }
  return state;
}
function renderToolApprovalCards(d) {
  const approvals = (d.pending_questions || []).filter(
    (q) => q.kind === "tool_approval" && q.question_id && Array.isArray(q.action_requests) && q.action_requests.length,
  );
  if (!approvals.length) return "";
  return approvals.map((q) => {
    const draftState = ensureToolApprovalDraft(d.thread_id, q);
    const qAgentName = q.agent_name || agentName(d);
    const qAgentId = q.agent_id || d.agent_id;
    const rows = q.action_requests.map((ar, idx) => {
      const item = draftState.items[idx];
      const logical = ar.logical_name || ar.name || ar.wire_name || "tool";
      const displayLabel = ar.server_name
        ? ar.server_name + " · " + logical
        : toolLabel(logical);
      const wireBadge = ar.wire_name && ar.wire_name !== displayLabel
        ? ' <code>' + esc(ar.wire_name) + '</code>'
        : "";
      const radio = (val, labelKey) =>
        '<label class="tool-approval-choice"><input type="radio" name="ta_choice_' + idx +
        '" value="' + val + '" data-ta-choice="' + idx + '"' +
        (item.type === val ? " checked" : "") + '><span>' + esc(t(labelKey)) + "</span></label>";
      return '<div class="tool-approval-item" data-ta-item="' + idx + '">' +
        '<div class="tool-approval-item-head"><strong>' + esc(displayLabel) + "</strong>" + wireBadge +
        '<div class="tool-approval-choices" role="radiogroup">' +
        radio("approve", "toolApprovalApprove") +
        radio("edit", "toolApprovalEdit") +
        radio("reject", "toolApprovalReject") +
        "</div></div>" +
        '<pre class="tool-approval-args-preview" data-ta-preview="' + idx + '"' +
        (item.type === "edit" ? " hidden" : "") + ">" +
        esc(JSON.stringify(ar.args ?? {}, null, 2)) + "</pre>" +
        '<label class="tool-approval-edit-box" data-ta-edit-wrap="' + idx + '"' +
        (item.type === "edit" ? "" : " hidden") + '><span>' + esc(t("toolApprovalArgsLabel")) +
        '</span><textarea data-ta-args="' + idx + '" rows="4" spellcheck="false">' +
        esc(item.argsText) + '</textarea><small class="sb-warn" data-ta-error="' + idx + '"' +
        (item.jsonError ? "" : " hidden") + ">" + esc(t("toolApprovalInvalidJson")) + "</small></label>" +
        '<input type="text" class="tool-approval-reject-note" data-ta-reject-msg="' + idx +
        '" maxlength="1000" placeholder="' + esc(t("toolApprovalRejectPlaceholder")) +
        '" value="' + esc(item.message) + '"' + (item.type === "reject" ? "" : " hidden") + ">" +
        "</div>";
    }).join("");
    return '<form class="tool-approval-card" data-tool-approval-form data-question-id="' + esc(q.question_id) + '">' +
      '<div class="tool-approval-head">' +
      agentAvatar(qAgentId, qAgentName) +
      '<div><span class="pill tool-approval-pill">' + esc(t("toolApprovalBadge")) + "</span> " +
      '<strong>' + esc(qAgentName) + '</strong><p class="tool-approval-sub">' + esc(t("toolApprovalHeading")) + "</p></div></div>" +
      '<div class="tool-approval-list">' + rows + "</div>" +
      '<div class="tool-approval-footer"><button type="submit" class="tool-approval-submit">' +
      icon("check") + '<span>' + esc(t("toolApprovalSubmit")) + "</span></button></div></form>";
  }).join("");
}
function mediaNotices(d, runId) {
  const events = d.execution_log?.find(r => r.run === runId)?.events || [];
  const messages = new Set();
  for (const { kind, data } of events) {
    if (kind === "media_rejected") messages.add(t("media_rejected"));
    if (kind !== "media_delivery") continue;
    const notes = [];
    if (data.mode === "pdf_text") {
      if (data.rejected && ["complete", "partial"].includes(data.status)) notes.push(t("media_pdf_recovery"));
      if (["partial", "unavailable", "failed"].includes(data.status)) notes.push(t("media_pdf_" + data.status));
      if (data.next_offset != null) notes.push(t("media_pdf_next").replace("{offset}", data.next_offset));
    } else if (data.status === "unavailable") notes.push(t("media_unavailable"));
    if (notes.length) messages.add([data.path, ...notes].join(" "));
  }
  return Array.from(messages, line => '<p class="field-hint" role="status">' + esc(line) + '</p>').join("");
}
function threadMessage(d, m, failedReasons, question, activePendingQ = null) {
  if (m.role === "external") return githubMessage(d, m);
  const assistant = m.role === "assistant";
  const isProgress = m.kind === "progress";
  const isErrorCode = assistant && !isProgress && !m.unverified && failedReasons.get(m.run) === m.text;
  const text = isErrorCode ? errorText(m.text) : m.text;
  const authorStyle = m.author_agent_id ? " agent-authored" :
    m.role === "user" && m.author_id === user.id ? " from-me" : "";
  const unverifiedBanner = assistant && m.unverified
    ? '<aside class="unverified-banner" role="note"><span class="pill unverified-pill">' +
      esc(t("unverifiedBadge")) + '</span><span>' +
      esc(m.failure_error ? t("unverifiedFailedNote") + " · " + errorText(m.failure_error) : t("unverifiedRubricNote")) +
      '</span>' +
      (m.failure_error && m.run
        ? '<button type="button" class="open-failed-trace-btn" data-open-failed-trace="' + esc(m.run) + '">' +
          icon("activity") + '<span>' + esc(t("viewFailedTraceBtn")) + "</span></button>"
        : "") +
      "</aside>"
    : "";
  const failedTraceShortcut = isErrorCode && m.run
    ? '<aside class="failed-trace-shortcut"><button type="button" class="open-failed-trace-btn" data-open-failed-trace="' +
      esc(m.run) + '">' + icon("activity") + '<span>' + esc(t("viewFailedTraceBtn")) + "</span></button></aside>"
    : "";
  const wdBanner = m === question && activePendingQ?.kind === "watchdog"
    ? watchdogWaitBanner(d, activePendingQ, m.run)
    : "";
  const progressBadge = isProgress ? '<span class="pill progress-pill">' + esc(t("progressBadge")) + '</span>' : "";
  const isMulti = activeThreadAgents(d).length >= 2;
  const speakerName = assistant ? (m.speaker_name || agentName(d)) : m.author_name;
  const speakerAgentId = assistant ? (m.speaker_agent || d.agent_id) : m.author_agent_id;
  const speakerBadges = [
    progressBadge,
    assistant && !isProgress && m.run_execution_mode === "plan"
      ? '<span class="pill plan-mode-pill" data-plan-badge>' + esc(t("planModeBadge")) + '</span>'
      : "",
    assistant && isMulti && m.speaker_handle
      ? '<span class="pill speaker-handle-pill">@' + esc(m.speaker_handle) + '</span>'
      : "",
    assistant && m.run_trigger_kind === "agent_handoff"
      ? '<span class="pill handoff-pill">' + esc(t("handoffFrom")) + '</span>'
      : "",
  ].filter(Boolean).join(" ");
  const handoffBar = assistant && Array.isArray(m.handoff_targets) && m.handoff_targets.length
    ? '<div class="handoff-targets" data-handoff-targets>' + esc(t("handoffTo")) + ": " +
      m.handoff_targets.map((h) => '<span class="pill handoff-target-chip">@' + esc(h) + '</span>').join(" ") + '</div>'
    : "";
  const canApprovePlan = assistant && !isProgress && !isErrorCode && !m.unverified &&
    m.run_execution_mode === "plan" && m === d.messages.at(-1) &&
    !inFlight(d.status) && d.status !== "waiting" && !(d.assignment_closed && d.parent_thread_id);
  const planActionHtml = canApprovePlan
    ? '<div class="plan-approval-bar"><button type="button" class="approve-plan-btn" data-approve-plan="' +
      esc(m.seq) + '">' + icon("check") + '<span>' + esc(t("approveAndExecutePlan")) + "</span></button></div>"
    : "";
  return '<article class="' + esc(m.role) + authorStyle + (isProgress ? " progress-note" : "") + (m.unverified ? " unverified-draft" : "") + '"' +
    (assistant && speakerAgentId ? ' data-speaker-agent="' + esc(speakerAgentId) + '"' : "") + '>' +
    messageByline(speakerName, "", "", m.created, m.time_source, speakerAgentId, speakerBadges) +
    messageBody(text, "message-body-" + m.seq, assistant && !isProgress, m === d.messages.at(-1), assistant && !isErrorCode) +
    messageAttachmentsHtml(d, m.attachments) +
    (m.role === "user" ? mediaNotices(d, m.run) : "") +
    handoffBar + failedTraceShortcut + unverifiedBanner + wdBanner + planActionHtml +
    (m === question ? replyChoices(d.question_id, d.question_options, activePendingQ) : "") + '</article>';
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
    '</b></div>' + statusPill(a.status) + githubPill(a) +
    (preview ? "<p>" + esc(preview) + "</p>" : "") +
    '<small class="publication">' + t("published") + ' · ' + taskTime(a.created, "published") + '</small>' +
    "<footer>" +
    esc(agentName(a)) +
    (compact ? "" : "<span>" + t("openChat") + " ›</span>") +
    "</footer></a>"
  );
}
function activeThreadAgents(d) {
  return (d?.agents || []).filter((a) => a.active !== false);
}
function threadRoster(thread) {
  const roster = activeThreadAgents(thread);
  const activeIds = new Set(roster.map((a) => a.agent_id));
  const invitable = agents.filter((a) => !activeIds.has(a.id));
  const canManage = !thread.assignment_closed && !thread.routing && !thread.routing_failed;
  const rows = roster.map((ag) => {
    const canRemove = canManage && roster.length > 1;
    const stateTag = ag.has_pending_question
      ? '<span class="pill">' + esc(t("waiting")) + '</span>'
      : ag.latest_run_state === "running"
        ? '<span class="pill">' + esc(t("running")) + '</span>'
        : ag.latest_run_state === "failed"
          ? '<span class="pill">' + esc(t("failed")) + '</span>'
          : "";
    return '<li data-roster-agent="' + esc(ag.agent_id) + '" data-roster-handle="' + esc(ag.handle) + '">' +
      agentAvatar(ag.agent_id, ag.display_name || ag.name) +
      '<div class="roster-identity"><span class="member-name">' + esc(ag.display_name || ag.name) +
      '</span><small class="roster-handle">@' + esc(ag.handle) + ' · v' + esc(ag.version) + '</small></div>' +
      stateTag +
      (canRemove
        ? '<button type="button" class="remove-agent-btn" data-remove-agent="' + esc(ag.agent_id) +
          '" title="' + esc(t("removeAgent")) + '" aria-label="' + esc(t("removeAgent") + " " + (ag.display_name || ag.name)) + '">' +
          icon("close") + '</button>'
        : "") +
      '</li>';
  });
  const inviteForm = canManage && invitable.length
    ? '<form id="invite-agent-form"><select id="invite-agent-select" name="agent_id" aria-label="' + esc(t("inviteAgent")) + '">' +
      invitable.map((a) => '<option value="' + esc(a.id) + '">' + esc(a.name) + '</option>').join("") +
      '</select><button type="submit" id="invite-agent-btn">' + icon("plus") + esc(t("inviteAgent")) + '</button></form>'
    : (canManage ? '<p class="roster-empty-hint">' + esc(t("noInvitableAgents")) + '</p>' : "");
  return '<details id="thread-agents" class="panel-group" open><summary>' +
    icon("agent") + esc(t("threadAgents")) + ' <small>' + rows.length +
    '</small></summary><div class="members-body"><ul>' + rows.join("") + '</ul>' + inviteForm + '</div></details>';
}
function threadMembers(thread) {
  const rows = thread.members.map(({ id, username }) => {
    const creator = id === thread.owner ? '<small class="member-role">' + t("creator") + "</small>" : "";
    return '<li><span class="member-avatar" aria-hidden="true">' +
      esc([...username][0].toUpperCase()) + '</span><span class="member-name">' +
      esc(username) + "</span>" + creator + "</li>";
  });
  return threadRoster(thread) +
    '<details id="thread-members" class="panel-group" open><summary>' +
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
    (detail && path() === "thread/" + detail.thread_id
      ? threadMembers(detail) + sandboxSidebar(detail) : "") +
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
          (a.channel_provider === "github"
            ? '<span class="tree-status">' + statusPill(a.status) + githubPill(a) + "</span>" : "") +
          "</a>",
      )
      .join("") +
    "</details></div>"
  );
}
function routerBody(a) {
  const direct = path().startsWith("start/") && a;
  if (direct && !drafts.has(path())) {
    const tok = "@" + a.name;
    drafts.set(path(), tok + " ");
    mentions.set(path(), [{ agent_id: a.id, name: a.name, handle: null, text: tok, start: 0, end: tok.length }]);
  }
  const pickedSet = selectedTaskAgents.get(path()) || new Set();
  const agentPicker = (path() === "new-task" || path() === "router") && agents.length >= 2
    ? '<div class="task-agent-picker" data-task-agent-picker><span class="picker-label">' +
      esc(t("selectAgentsHint")) + '</span>' +
      agents.map((ag) => {
        const active = pickedSet.has(ag.id);
        return '<button type="button" class="agent-chip' + (active ? ' is-selected' : '') +
          '" data-pick-agent="' + esc(ag.id) + '" aria-pressed="' + String(active) + '">' +
          esc(ag.name) + '</button>';
      }).join("") + '</div>'
    : "";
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
    '</div></div><div class="compose-dock"><form id="compose" class="router-compose">' + agentPicker + '<textarea id="composer" aria-label="' +
    t("taskPrompt") +
    '" maxlength="10000" required placeholder="' +
    t("routerPrompt") +
    '">' +
    esc(drafts.get(path()) || "") +
    '</textarea>' + sandboxPicker() + composerAttachmentsHtml(path()) + '<div class="toolbar"><button type="button" id="mention" aria-label="' +
    t("mentionAgent") +
    '">@ <span>' +
    t("agent") +
    '</span></button><button type="button" id="attach-file-btn" class="attach-btn">' +
    icon("upload") + '<span>' + esc(t("attachFiles")) + '</span></button>' +
    executionModePicker() +
    reasoningPicker(activeComposerAgent()) +
    sendButton() +
    '</div><div id="suggestions" role="group" aria-label="' + t("agents") + '" hidden></div></form></div>'
  );
}
function hasSelectedMention(text, mention) {
  const token = mention.text || ("@" + (mention.handle || mention.name || ""));
  const end = mention.end ?? (mention.start + token.length);
  return mention.start >= 0 && end === mention.start + token.length &&
    text.slice(mention.start, end) === token &&
    !/^[\p{L}\p{N}_@-]/u.test(text.slice(end));
}
function mentionCandidates(route) {
  const activeRoster = route.startsWith("thread/") && detail ? activeThreadAgents(detail) : [];
  if (activeRoster.length) {
    return activeRoster.map((ag) => ({
      id: ag.agent_id,
      name: ag.display_name || ag.name || ag.agent_id,
      handle: ag.handle || null,
      effective_model: ag.effective_model || detail.model || "",
    }));
  }
  return agents.map((a) => ({
    id: a.id,
    name: a.name,
    handle: null,
    effective_model: a.effective_model || "",
  }));
}
function updateDraft(input) {
  const route = path();
  const previous = drafts.get(route) || "";
  const nextVal = input.value;
  const list = getRouteMentions(route);
  if (list.length && nextVal !== previous) {
    // Compute minimal changed interval [editStart, editOldEnd) in `previous`
    let prefix = 0;
    const minLen = Math.min(previous.length, nextVal.length);
    while (prefix < minLen && previous[prefix] === nextVal[prefix]) prefix++;
    let oldEnd = previous.length;
    let newEnd = nextVal.length;
    while (oldEnd > prefix && newEnd > prefix && previous[oldEnd - 1] === nextVal[newEnd - 1]) {
      oldEnd--;
      newEnd--;
    }
    const delta = nextVal.length - previous.length;
    const updated = [];
    for (const chip of list) {
      const c = { ...chip };
      if (c.end <= prefix) {
        if (hasSelectedMention(nextVal, c)) updated.push(c);
      } else if (c.start >= oldEnd) {
        c.start += delta;
        c.end += delta;
        if (hasSelectedMention(nextVal, c)) updated.push(c);
      }
      // Chips overlapping [prefix, oldEnd) detach cleanly into plain text.
    }
    if (updated.length) mentions.set(route, updated);
    else mentions.delete(route);
    syncReasoningPicker();
  }
  drafts.set(route, nextVal);
}
function suggestions() {
  const input = $("#composer"),
    menu = $("#suggestions");
  if (!input || !menu) return;
  const m = input.value
    .slice(0, input.selectionStart)
    .match(/(?<![\p{L}\p{N}_@-])@([^@\n]*)$/u);
  if (!m || m[1].endsWith(" ")) {
    menu.hidden = true;
    return;
  }
  const q = m[1].toLowerCase();
  const cands = mentionCandidates(path());
  const found = cands.filter((a) =>
    a.name.toLowerCase().includes(q) || (a.handle && a.handle.toLowerCase().includes(q)),
  );
  menu.innerHTML = found
    .map(
      (a) =>
        '<button type="button" data-mention="' +
        esc(a.id) +
        '"' + (a.handle ? ' data-mention-handle="' + esc(a.handle) + '"' : "") +
        ' aria-label="' + esc(a.name) + '">' + agentAvatar(a.id, a.name) +
        '<span class="mention-identity"><b title="' + esc(a.name) + '">' + esc(a.name) +
        '</b><small>' + (a.handle ? '@' + esc(a.handle) + ' · ' : '') + esc(a.effective_model) + '</small></span><span class="mention-tick">' +
        icon("check") + '</span></button>',
    )
    .join("");
  menu.hidden = !found.length;
}

const t = (key) => (copy[locale] || copy.en)[key] || key;
const path = () => location.hash.slice(1).split("?")[0] || "router";
const linkedRun = () => new URLSearchParams(location.hash.split("?")[1]).get("trace");
const linkedDecision = () => new URLSearchParams(location.hash.split("?")[1]).get("decision");
const $ = (selector) => root.querySelector(selector);
function inviteConfirmation() {
  return lastInvitee ? t("invited").replace("{name}", () => lastInvitee) : "";
}
function errorText(code) {
  const match = /^(model_http|tool_http)_(\d+)$/.exec(code);
  return match ? t(match[1]) + " " + match[2] : t(code);
}
function report(err) {
  notice.dataset.code = err.message;
  notice.textContent = errorText(err.message);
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
        "Content-Type": file ? (body.type || "application/octet-stream") : "application/json",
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
    throw Object.assign(Error(data.error || "network"), { status: r.status, model: data.model, fileIndices: data.file_indices });
  }
  return data;
}
function lang(id = "locale") {
  return (
    '<select aria-label="' +
    t("language") +
    '" id="' +
    esc(id) +
    '"><option value="en" ' +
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
const evalsController = createEvalsController({
  api,
  t,
  esc,
  icon,
  fmt,
  usd,
  report,
  onRedraw: () => draw(),
  onNavigateAgent: (agentId) => {
    location.hash = "agent/" + encodeURIComponent(agentId);
  },
});
const traceExplorer = createTraceExplorer({
  api,
  t,
  esc,
  fmt,
  usd,
  traceRunStatus,
  githubPill,
  isAdmin: () => Boolean(user?.admin),
  onHarvestTask: async (taskId) => {
    try {
      await evalsController.harvestTarget({ task_id: taskId });
      location.hash = "evals";
    } catch (err) {
      report(err);
    }
  },
});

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
          '</small></td><td>' + statusPill(a.status) + githubPill(a) + "</td><td>" +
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
          githubPill(a) + esc(t(a.status)) +
          " · " +
          esc(fmt(a.usage.total)) +
          "</span></a>",
      )
      .join("") || "<p>" + t("noTasks") + "</p>"
  );
}
function sendButton() {
  const items = composerAttachments.get(path()) || [];
  const blocked = items.some((it) => it.status === "uploading" || it.status === "error");
  return (
    '<button type="submit" id="send"' +
    (blocked ? " disabled" : "") +
    ' aria-label="' +
    t("send") +
    '" title="' +
    t("send") +
    '">' +
    icon("send") +
    "</button>"
  );
}
function syncReasoningPicker() {
  const toolbar = $("#compose .toolbar");
  if (!toolbar) return;
  $("#sb-picker")?.remove();
  toolbar.insertAdjacentHTML("beforebegin", sandboxPicker());
  toolbar.querySelector(".reasoning-control")?.remove();
  const html = reasoningPicker(activeComposerAgent());
  if (html) toolbar.querySelector("#send")?.insertAdjacentHTML("beforebegin", html);
}
function activeComposerAgent() {
  const p = path();
  if (p.startsWith("thread/") && detail) return agents.find(x => x.id === detail.agent_id) || null;
  if (p.startsWith("start/")) return agents.find(x => x.id === p.split("/")[1]) || null;
  const chips = getRouteMentions(p);
  if (chips.length) return agents.find(x => x.id === chips[0].agent_id) || null;
  const picked = [...(selectedTaskAgents.get(p) || [])];
  if (picked.length) return agents.find(x => x.id === picked[0]) || null;
  return agents.length === 1 ? agents[0] : null;
}
function executionModePicker() {
  const current = executionModes.get(path()) || "act";
  const opt = (val, label) =>
    '<option value="' + val + '"' + (current === val ? " selected" : "") + ">" + esc(t(label)) + "</option>";
  return '<label class="execution-mode-control"><span>' + esc(t("executionModeLabel")) +
    '</span><select id="turn-execution-mode" name="execution_mode" data-mode="' + esc(current) + '">' +
    opt("act", "executionModeAct") + opt("plan", "executionModePlan") + "</select></label>";
}
function approvalPolicyLabelText(policy) {
  if (policy === "external_writes") return t("approvalPolicyExternalWrites");
  if (policy === "sandbox_and_writes") return t("approvalPolicySandboxAndWrites");
  return t("approvalPolicyNone");
}
function isExternalWriteToolId(id) {
  const def = catalog.definitions?.find((tool) => tool.id === id);
  if (!def) return Boolean(id && !String(id).startsWith("builtin:"));
  if (def.kind === "mcp_resource") return false;
  return !Boolean(def.read_only);
}
function hasSelectedExternalWriteTool(selectedIds) {
  return (selectedIds || []).some((id) => isExternalWriteToolId(id));
}
function syncApprovalWriteWarning(form) {
  if (!form) return;
  const banner = form.querySelector("[data-approval-write-warning]");
  if (!banner) return;
  const policy = form.elements.approval_policy?.value || "none";
  const checkedTools = Array.from(
    form.querySelectorAll('input[name="tools"]:checked'),
    (el) => el.value,
  );
  banner.hidden = !(policy === "none" && hasSelectedExternalWriteTool(checkedTools));
}
function approvalPolicyControl(agent) {
  const cur = agent?.approval_policy || "none";
  const showWriteWarn = cur === "none" && hasSelectedExternalWriteTool(agent?.tools || []);
  const opt = (val, key) =>
    '<option value="' + val + '"' + (cur === val ? " selected" : "") + ">" + esc(t(key)) + "</option>";
  return '<label class="approval-policy-field"><span>' + esc(t("approvalPolicyLabel")) + "</span>" +
    '<select name="approval_policy">' +
    opt("none", "approvalPolicyNone") +
    opt("external_writes", "approvalPolicyExternalWrites") +
    opt("sandbox_and_writes", "approvalPolicySandboxAndWrites") +
    '</select><small class="field-hint">' + esc(t("approvalPolicyHint")) + "</small></label>" +
    '<div class="approval-write-warning" data-approval-write-warning role="status"' +
    (showWriteWarn ? "" : " hidden") + '><span>' + esc(t("approvalExternalWriteWarning")) +
    '</span><button type="button" data-apply-external-writes-approval>' +
    esc(t("approvalSwitchExternalWritesBtn")) + "</button></div>";
}
function reasoningPicker(agent) {
  if (!agent?.reasoning_enabled) return "";
  const current = reasoningEfforts.has(path())
    ? reasoningEfforts.get(path())
    : (agent.reasoning_effort || "medium");
  const opt = (val, label) => '<option value="' + val + '"' + (current === val ? ' selected' : '') + '>' + esc(t(label)) + '</option>';
  return '<label class="reasoning-control"><span>' + esc(t("reasoningEffort")) +
    '</span><select id="turn-reasoning-effort" name="reasoning_effort">' +
    opt("", "effortAuto") + opt("low", "effortLow") + opt("medium", "effortMedium") + opt("high", "effortHigh") + opt("max", "effortMax") +
    '</select></label>';
}
function compose(key) {
  const hasRoster = activeThreadAgents(detail).length > 0;
  return (
    '<form id="compose"><textarea id="composer" required maxlength="10000" placeholder="' +
    t(key) +
    '">' +
    esc(drafts.get(path()) || "") +
    '</textarea>' + composerAttachmentsHtml(path()) + '<div class="toolbar">' +
    (hasRoster
      ? '<button type="button" id="mention" aria-label="' + esc(t("mentionAgent")) + '">@ <span>' + esc(t("agent")) + '</span></button>'
      : '<small>' + t("sendHint") + '</small>') +
    '<button type="button" id="attach-file-btn" class="attach-btn">' +
    icon("upload") + '<span>' + esc(t("attachFiles")) + '</span></button>' +
    (detail && inFlight(detail.status) ? statusPill(detail.status) : "") +
    executionModePicker() +
    reasoningPicker(activeComposerAgent()) +
    sendButton() +
    '</div><div id="suggestions" role="group" aria-label="' + esc(t("agents")) + '" hidden></div></form>'
  );
}
function replyChoices(questionId, options, q = null) {
  return '<div class="reply-choices" role="group" aria-label="' + t("replyChoices") +
    '" data-question="' + esc(questionId) + '">' +
    options.map((val) => '<button type="submit" form="compose" formnovalidate data-option-value="' + esc(val) + '">' +
      icon("check") + esc(optionDisplayLabel(q, val)) + '</button>').join("") + '</div>';
}
function toolDiagnosticMessage(call) {
  const res = call?.result;
  if (!res || typeof res !== "object") return "";
  const err = res.error;
  const reason = res.reason;
  if (call.name === "web_search" && reason === "dns_non_public") return t("webSearchDnsNonPublic");
  if (call.name === "web_search" && reason === "dns_lookup_failed") return t("webSearchDnsLookupFailed");
  if (call.name === "web_fetch" && reason === "dns_non_public") return t("webFetchDnsNonPublic");
  if (call.name === "web_fetch" && reason === "dns_lookup_failed") return t("webFetchDnsLookupFailed");
  if (err && typeof err === "string") return t(err);
  return "";
}
function failedToolDiagnosticsBanner(d) {
  const notices = [];
  const seen = new Set();
  for (const c of d.calls || []) {
    if (!c.result || !c.result.error) continue;
    const reason = c.result.reason;
    if (!reason || !["dns_non_public", "dns_lookup_failed"].includes(reason)) continue;
    const msg = toolDiagnosticMessage(c);
    if (!msg || seen.has(c.name + ":" + reason)) continue;
    seen.add(c.name + ":" + reason);
    notices.push(
      '<div class="tool-diagnostic-banner" data-tool-diagnostic="' + esc(c.name) +
      '" data-tool-reason="' + esc(reason) + '" role="status"><strong>' +
      esc(toolLabel(c.name)) + ':</strong> ' + esc(msg) + '</div>',
    );
  }
  return notices.join("");
}
function sortEventsBySeq(events) {
  return (events || [])
    .map((ev, idx) => ({ ev, idx, seq: typeof ev.seq === "number" ? ev.seq : idx }))
    .sort((a, b) => a.seq - b.seq || a.idx - b.idx)
    .map((x) => x.ev);
}
function activeSandboxPhaseForRun(d, run, sortedEvents) {
  const runId = run?.run;
  if (!runId) return null;
  const activeProject = (d.sandboxes || []).find(
    (p) => p.active_operation && p.active_operation.run === runId,
  );
  if (!activeProject || !activeProject.active_operation) return null;
  const op = activeProject.active_operation;
  if (!op.id || !op.run || op.attempt == null || op.generation == null) return null;
  let matched = null;
  for (const ev of sortedEvents) {
    if (ev.kind !== "sandbox_phase") continue;
    const v = ev.data || {};
    if (
      v.project === activeProject.id &&
      v.operation === op.id &&
      Number(v.attempt) === Number(op.attempt) &&
      Number(v.generation) === Number(op.generation) &&
      ["starting", "installing", "running"].includes(v.phase)
    ) {
      matched = ev;
    }
  }
  return matched;
}
function summarizeActiveRun(d, run) {
  const sorted = sortEventsBySeq(run?.events || []);
  const callBySeq = new Map((d.calls || []).map((c) => [c.seq, c]));
  let label = t(run?.state || d.status);
  let since = sorted[0]?.created;
  if (run?.state === "awaiting_children") {
    since = sorted.findLast((e) => e.kind === "peer_wait" || e.kind === "delegated")?.created ?? since;
  } else if (run?.state === "running") {
    const pendingModels = new Map();
    const pendingTools = new Map();
    for (let i = 0; i < sorted.length; i++) {
      const event = sorted[i];
      const v = event.data || {};
      if (event.kind === "started") {
        pendingModels.clear();
        pendingTools.clear();
        since = event.created;
      } else if (event.kind === "model_request") {
        const reqKey = v.request_id || "__default__";
        pendingModels.set(reqKey, { event, retrying: null, terminal: null });
      } else if (event.kind === "model_attempt_failed") {
        const reqKey = v.request_id || v.call_id || "__default__";
        if (v.non_fatal === true || v.stage === "decision" || v.stage === "embedding") {
          pendingModels.delete(reqKey);
          continue;
        }
        const cur = pendingModels.get(reqKey) || { event, retrying: null, terminal: null };
        let willRetry;
        if (typeof v.will_retry === "boolean") {
          willRetry = v.will_retry;
        } else {
          // Legacy event without will_retry: require an observed next attempt in the same run.
          willRetry = sorted.slice(i + 1).some(
            (nxt) =>
              (nxt.kind === "model_request" && (!v.request_id || nxt.data?.request_id === v.request_id)) ||
              (nxt.kind === "model_attempt_failed" && Number(nxt.data?.attempt || 0) > Number(v.attempt || 0)),
          );
        }
        if (willRetry) {
          cur.retrying = { error: v.error || v.failure_class || "model_unavailable", attempt: v.attempt || 1, created: event.created };
          cur.terminal = null;
        } else {
          cur.retrying = null;
          cur.terminal = { error: v.error || v.failure_class || "model_unavailable", created: event.created };
        }
        pendingModels.set(reqKey, cur);
      } else if (event.kind === "model_response") {
        const reqKey = v.request_id || v.call_id || "__default__";
        pendingModels.delete(reqKey);
        if (!v.request_id && !v.call_id && pendingModels.size === 1) pendingModels.clear();
        since = event.created;
      } else if (event.kind === "tool_request") {
        const tKey = v.call_id || ((v.turn || "") + ":" + (v.name || "") + ":" + i);
        pendingTools.set(tKey, { event, name: v.name, call_id: v.call_id, turn: v.turn });
      } else if (event.kind === "tool_result") {
        const rec = v.receipt_seq != null ? callBySeq.get(v.receipt_seq) : null;
        const cid = v.call_id || rec?.call_id;
        if (cid && pendingTools.has(cid)) {
          pendingTools.delete(cid);
        } else if (v.turn && v.name) {
          for (const [k, item] of pendingTools.entries()) {
            if (item.turn === v.turn && item.name === v.name) {
              pendingTools.delete(k);
              break;
            }
          }
        }
        since = event.created;
      }
    }
    const sbPhase = activeSandboxPhaseForRun(d, run, sorted);
    if (sbPhase) {
      const ph = sbPhase.data.phase;
      label = t(ph === "starting" ? "sbPhaseStarting" : ph === "installing" ? "sbPhaseInstalling" : "sbPhaseRunning");
      since = sbPhase.created;
    } else if (pendingTools.size) {
      const tool = [...pendingTools.values()].at(-1);
      label = t("usingTool").replace("{tool}", () => toolLabel(tool.name));
      since = tool.event.created;
    } else if (pendingModels.size) {
      const modelState = [...pendingModels.values()].at(-1);
      if (modelState.retrying) {
        label = t("modelRetrying")
          .replace("{error}", () => t(modelState.retrying.error))
          .replace("{attempt}", () => String(modelState.retrying.attempt));
        since = modelState.retrying.created;
      } else if (modelState.terminal) {
        label = t("modelTerminalError").replace("{error}", () => t(modelState.terminal.error));
        since = modelState.terminal.created;
      } else {
        label = t("waitingForModel");
        since = modelState.event.created;
      }
    }
  }
  const runAgentId = run?.agent_id || d.agent_id;
  const runAgentName = run?.agent || agentName(d);
  return { runId: run?.run || "", agentId: runAgentId, agentName: runAgentName, label, since };
}
function pruneCompletedLiveRuns(d) {
  if (!d) return;
  if (!inFlight(d.status)) {
    liveTracesByTask.delete(d.id);
    return;
  }
  const liveRuns = liveTracesByTask.get(d.id);
  if (!liveRuns || !liveRuns.size) return;
  const logByRun = new Map((d.execution_log || []).map((entry) => [entry.run, entry]));
  const persistedRuns = new Set(
    (d.messages || [])
      .filter((m) => m.run && m.role === "assistant" && m.kind !== "progress")
      .map((m) => m.run),
  );
  for (const runId of [...liveRuns.keys()]) {
    const entry = logByRun.get(runId);
    if (persistedRuns.has(runId) || (entry && !inFlight(entry.state))) {
      liveRuns.delete(runId);
    }
  }
  if (!liveRuns.size) liveTracesByTask.delete(d.id);
}
function renderLiveChatDraftItems(d) {
  if (!d || !inFlight(d.status)) return "";
  pruneCompletedLiveRuns(d);
  const liveRuns = liveTracesByTask.get(d.id);
  if (!liveRuns || !liveRuns.size) return "";
  const isMulti = activeThreadAgents(d).length >= 2;
  const items = [];
  for (const liveRun of liveRuns.values()) {
    const mainTurns = [...liveRun.turns.values()].filter(
      (turn) => (!turn.stage || turn.stage === "agent") && (turn.content || turn.reasoning),
    );
    const activeTurn = mainTurns.at(-1);
    const recentTools = [...liveRun.tools.values()].slice(-4);
    if (!activeTurn && !recentTools.length) continue;
    const agId = liveRun.agent_id || d.agent_id;
    const agName = liveRun.agent_name || agentName(d);
    const handleHtml = isMulti && liveRun.handle
      ? ' <span class="pill speaker-handle-pill">@' + esc(liveRun.handle) + "</span>"
      : "";
    const toolsHtml = recentTools.length
      ? '<div class="live-tool-pills" data-live-tools>' +
        recentTools.map((tl) => {
          const isRunning = tl.status === "running";
          const isErr = tl.status === "error";
          const statusGlyph = isRunning
            ? progressDots
            : (isErr ? icon("alert") : icon("check"));
          const detailTag = tl.detail ? ' <code>' + esc(tl.detail) + "</code>" : "";
          return '<span class="live-tool-pill" data-live-tool-status="' + esc(tl.status) + '">' +
            statusGlyph + '<span>' + esc(toolLabel(tl.tool)) + "</span>" + detailTag + "</span>";
        }).join("") +
        "</div>"
      : "";
    const reasoningHtml = activeTurn?.reasoning
      ? '<details class="live-chat-reasoning" data-live-reasoning-run="' + esc(liveRun.run) + '"><summary>' +
        esc(t("traceReasoningHeading")) +
        '</summary><pre class="live-chat-reasoning-body">' +
        esc(activeTurn.reasoning) +
        "</pre></details>"
      : "";
    const contentHtml = activeTurn?.content
      ? '<div class="message-body markdown live-chat-content" data-live-chat-content>' +
        markdown.render(String(activeTurn.content)).trimEnd() +
        "</div>"
      : "";
    items.push(
      '<div class="live-chat-draft" data-live-draft-run="' + esc(liveRun.run) + '">' +
        '<div class="message-byline">' +
        agentAvatar(agId, agName) +
        '<strong class="message-sender">' + esc(agName) + "</strong>" +
        handleHtml +
        ' <span class="progress-dots" aria-hidden="true"><i></i><i></i><i></i></span></div>' +
        toolsHtml +
        reasoningHtml +
        contentHtml +
      "</div>",
    );
  }
  return items.join("");
}
function renderLiveChatStream(d) {
  if (!d || !inFlight(d.status)) return "";
  return '<div id="live-chat-stream" class="live-chat-stream">' + renderLiveChatDraftItems(d) + "</div>";
}
function runProgress(d) {
  const activeRuns = (d.execution_log || []).filter((r) => inFlight(r.state));
  if (!activeRuns.length && !inFlight(d.status)) return "";
  const targets = activeRuns.length ? activeRuns : [d.execution_log?.at(-1) || { state: d.status, events: [] }];
  return targets
    .map((run) => {
      const info = summarizeActiveRun(d, run);
      return '<div class="run-progress" data-progress-run="' + esc(info.runId) + '">' +
        agentAvatar(info.agentId, info.agentName) +
        '<span role="status"><b>' + esc(info.agentName) + '</b> ' + esc(info.label) +
        '</span><span class="progress-dots" aria-hidden="true"><i></i><i></i><i></i></span>' +
        (info.since == null ? "" : '<time data-since="' + esc(info.since) + '"></time>') + '</div>';
    })
    .join("");
}

let progressClock;
function startProgressClock() {
  const clocks = [...root.querySelectorAll(".run-progress time")];
  if (!clocks.length) return;
  function tick() {
    for (const clock of clocks) {
      const seconds = Math.max(0, Math.floor(Date.now() / 1000 - Number(clock.dataset.since)));
      clock.textContent = Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
    }
  }
  tick();
  progressClock = setInterval(tick, 1000);
}

function pendingQuestionKey(threadId, questionId) {
  return "pending/" + threadId + "/" + questionId;
}
function stageProgressBanner(d) {
  const banners = [];
  const items = d.work_items || [];
  if (items.length) {
    const planning = items.filter((w) => w.status === "planning");
    const active = items.filter((w) => ["running", "queued", "waiting"].includes(w.status));
    const maxStage = Math.max(...items.map((w) => Number(w.stage_index || 0)));
    if (planning.length) {
      banners.push('<div class="stage-banner" data-stage-banner="planning" role="status">' + esc(t("stagePlanning")) + '</div>');
    } else if (active.length) {
      const curStage = Math.min(...active.map((w) => Number(w.stage_index || 0)));
      const inCurStage = active.filter((w) => Number(w.stage_index || 0) === curStage);
      if (inCurStage.length >= 2) {
        banners.push(
          '<div class="stage-banner" data-stage-banner="parallel" role="status">' +
          esc(t("stageBannerRunning").replace("{count}", String(inCurStage.length)).replace("{stage}", String(curStage + 1))) +
          '</div>',
        );
      } else if (maxStage > 0) {
        banners.push(
          '<div class="stage-banner" data-stage-banner="sequential" role="status">' +
          esc(t("stageBannerSequential").replace("{stage}", String(curStage + 1)).replace("{total}", String(maxStage + 1))) +
          '</div>',
        );
      }
    }
  }
  for (const run of d.execution_log || []) {
    if (run.state !== "awaiting_children") continue;
    for (const event of run.events.filter(e => e.kind === "peer_wait")) {
      const peers = items.filter(item => item.batch_id === event.data.batch_id);
      const labels = peers.map(item => {
        return (item.agent_name || item.assignee_agent) + " · " + t(item.status);
      });
      if (labels.length) banners.push('<div class="stage-banner" data-peer-wait role="status">' +
        esc(run.agent + " · " + t("peer_wait") + " · " + labels.join(" / ")) + "</div>");
    }
  }
  const hitHopLimit = (d.calls || []).some(
    (c) => c.name === "mention_agent" && c.result && c.result.error === "hop_limit_reached",
  );
  if (hitHopLimit) {
    const lastHopCall = (d.calls || []).findLast(
      (c) => c.name === "mention_agent" && c.result && c.result.error === "hop_limit_reached",
    );
    const maxH = lastHopCall?.result?.max_hops ?? 3;
    banners.push(
      '<div class="hop-limit-banner" data-hop-limit-banner role="status">' +
      esc(t("hopLimitReachedBanner").replace("{max}", String(maxH))) +
      '</div>',
    );
  }
  return banners.join("");
}
function pendingQuestionsCards(d) {
  const items = (d.pending_questions || []).filter(
    q => !q.mcp_server && q.kind !== "rename_thread" && q.kind !== "tool_approval" && q.question_id,
  );
  if (!items.length) return "";
  const cards = items.map((q) => {
    const key = pendingQuestionKey(d.thread_id, q.question_id);
    const qAgentName = q.agent_name || agentName(d);
    const qAgentId = q.agent_id || d.agent_id;
    const qHandleBadge = q.handle ? '<span class="pill speaker-handle-pill">@' + esc(q.handle) + '</span>' : "";
    return '<article class="child-assignment" data-pending-question="' + esc(q.question_id) + '"' +
      (q.agent_id ? ' data-pending-agent="' + esc(q.agent_id) + '"' : "") + '>' +
      '<div class="child-result assistant">' +
      messageByline(qAgentName, "", "", null, null, qAgentId, qHandleBadge) +
      messageBody(q.text, "pending-q-" + q.question_id, true, true) +
      watchdogWaitBanner(d, q) +
      '</div><form class="pending-question-reply" data-question-id="' + esc(q.question_id) + '"><label>' +
      '<input aria-label="' + esc(q.text) + '" name="answer" maxlength="10000" value="' +
      esc(drafts.get(key) || "") + '" placeholder="' + esc(t("customReply")) +
      '"></label>' + composerAttachmentsHtml(key) + '<div class="child-actions"><button class="child-send" type="submit">' + icon("send") + t("send") + '</button>' +
      (q.options || []).map((option) =>
        '<button class="child-option" type="submit" value="' + esc(option) + '">' + icon("check") + esc(optionDisplayLabel(q, option)) + '</button>').join("") +
      '</div></form></article>';
  });
  return '<details open id="pending-questions" class="delegated-tasks"><summary>' +
    t("pendingQuestions") + ' <small>' + items.length + '</small></summary>' + cards.join("") + '</details>';
}
function rerunBanner(d) {
  const failedAgents = d.failed_agents || [];
  if (d.status !== "failed" && !failedAgents.length) return "";
  if (failedAgents.length >= 2) {
    const rows = failedAgents.map((fa) => {
      if (fa.can_rerun) {
        const label = t("rerunAgent").replace("{name}", () => fa.agent_name + (fa.handle ? " (@" + fa.handle + ")" : ""));
        return '<button type="button" data-rerun-task="' + esc(d.id) + '" data-rerun-agent="' + esc(fa.agent_id || "") + '">' +
          icon("refresh") + esc(label) + '</button>';
      }
      if (fa.rerun_blocked_reason) {
        return '<p class="rerun-blocked" role="alert">' + esc(fa.agent_name) + ': ' + esc(t(fa.rerun_blocked_reason)) + '</p>';
      }
      return "";
    }).filter(Boolean);
    if (!rows.length) return "";
    return '<div class="rerun-bar rerun-agent-list" data-rerun-bar>' + rows.join("") +
      '<small>' + esc(t("rerunHint")) + '</small></div>';
  }
  const singleFa = failedAgents.length === 1 ? failedAgents[0] : null;
  if (d.can_rerun || singleFa?.can_rerun) {
    const agentAttr = singleFa?.agent_id ? ' data-rerun-agent="' + esc(singleFa.agent_id) + '"' : "";
    const btnLabel = singleFa && (d.agents?.length || 0) >= 2
      ? t("rerunAgent").replace("{name}", () => singleFa.agent_name)
      : t("rerunTask");
    return '<div class="rerun-bar" data-rerun-bar><button type="button" id="rerun-task" data-rerun-task="' +
      esc(d.id) + '"' + agentAttr + '>' + icon("refresh") + esc(btnLabel) + '</button><small>' +
      esc(t("rerunHint")) + '</small></div>';
  }
  const blockedReason = d.rerun_blocked_reason || singleFa?.rerun_blocked_reason;
  if (blockedReason === "rerun_write_outcome_unknown") {
    return '<div class="rerun-bar" data-rerun-bar><p class="rerun-blocked" role="alert">' +
      esc(t("rerun_write_outcome_unknown")) + '</p></div>';
  }
  return "";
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
function executionLog(d) {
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
          rerun: "从检查点重新运行",
          stage_plan: "阶段规划",
          stage_plan_published: "已发布阶段计划",
          handoff_targets_skipped: "跳过已移除的交接目标",
          cancelled: "已取消",
          peer_answer: "已收到成员回复",
          peer_wait: "等待同伴",
          continued: "继续执行",
          delegated: "已委派",
          synthesis: "汇总结果",
          router: "协调助手",
          agent: "任务执行",
          grader: "结果核验",
          rubric_evaluation: "核验评估",
          model_cooldown: "共享额度冷却跳过",
          model_fallback: "切换备用模型",
          model_attempt_failed: "模型调用失败",
          sandbox_phase: "沙箱阶段",
          starting: "启动沙箱",
          installing: "安装依赖",
          running: "执行命令",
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
          rerun: "Rerun from checkpoint",
          stage_plan: "Stage planning",
          stage_plan_published: "Stage plan published",
          handoff_targets_skipped: "Skipped removed handoff targets",
          cancelled: "Cancelled",
          peer_answer: "Member replied",
          peer_wait: "Waiting for peers",
          continued: "Continued",
          delegated: "Delegated",
          synthesis: "Consolidate results",
          router: "Conductor",
          agent: "Task execution",
          grader: "Rubric grader",
          rubric_evaluation: "Rubric evaluation",
          model_cooldown: "Skipped cooled-down connection",
          model_fallback: "Switched to fallback model",
          model_attempt_failed: "Model attempt failed",
          sandbox_phase: "Sandbox phase",
          starting: "Starting sandbox",
          installing: "Installing packages",
          running: "Running command",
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
  function eventRow(e, key, runEntry) {
    const v = e.data || {};
    const isWdPause = e.kind === "waiting" && v.reason === "watchdog_pause";
    const isWdChild = e.kind === "watchdog_child_returned";
    const kindHeading = isWdPause
      ? t("wdLogPaused").replace("{reason}", () => wdReasonText(v.watchdog?.reason))
      : isWdChild
        ? t("wdLogChildReturned").replace("{reason}", () => wdReasonText(v.reason))
        : (labels[e.kind] || t(e.kind));
    const wdDecId = isWdPause ? v.watchdog?.decision_id : (isWdChild ? v.decision_id : "");
    const wdHref = (wdDecId && runEntry?.trace_id)
      ? "#thread/" + encodeURIComponent(d.thread_id) + "?trace=" + encodeURIComponent(runEntry.trace_id) + "&decision=" + encodeURIComponent(wdDecId)
      : "";
    const info = [
      labels[v.mode],
      labels[v.stage] || (typeof v.stage === "string" && v.stage.startsWith("sub:") ? v.stage : ""),
      e.kind === "sandbox_phase" && v.phase && (labels[v.phase] || v.phase),
      e.kind === "model_attempt_failed" && v.will_retry === true && (locale === "zh-CN" ? "将重试" : "retrying"),
      e.kind === "model_attempt_failed" && v.will_retry === false && (locale === "zh-CN" ? "已终止" : "terminal"),
      e.kind === "readme_source" && labels["readme_" + v.source],
      v.connection_name,
      v.model,
      v.agent || v.agent_id || v.selected_id,
      v.version && "v" + v.version,
      v.tools?.length ? t("tools") + " · " + v.tools.map(toolLabel).join(", ") : "",
      v.name && toolLabel(v.name),
      v.path,
      v.lines != null && v.lines + " " + labels.lines,
      v.offset != null && labels.offset + " " + v.offset,
      v.limit != null && labels.limit + " " + v.limit,
      labels[v.action],
      v.status && t(v.status),
      !isWdPause && !isWdChild && v.reason &&
        (labels[v.reason] || (copy[locale] || copy.en)[v.reason]),
      v.error && t(v.error),
      v.continuation,
      v.candidates?.join(", "),
    ]
      .filter(Boolean)
      .join(" · ");
    return (
      "<li><time>" +
      esc(new Date(e.created * 1000).toLocaleTimeString(locale)) +
      "</time><div><strong>" +
      esc(kindHeading) +
      "</strong> " +
      esc(info) +
      (wdHref ? ' <a class="watchdog-trace-link" href="' + esc(wdHref) + '">' + esc(t("wdInspectDecision")) + ' ↗</a>' : "") +
      (v.receipt ? receipt(v.receipt) : "") +
      (v.requests || [])
        .map(
          (r) =>
            '<div class="trace-request"><code>' +
            esc(r.name) +
            "</code> " +
            esc(Object.values(r.arguments || {}).join(", ")) +
            " " +
            esc(labels[r.issue] || "") +
            "</div>",
        )
        .join("") +
      (Object.keys(v).length
        ? '<details class="event-data" id="event-' +
          esc(key) +
          '"><summary>' +
          labels.details +
          "</summary><pre>" +
          esc(JSON.stringify(v, null, 2)) +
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
        (r, i) => {
          const execKind = r.executor_kind || (r.agent_id ? "agent" : "router");
          const execLabel = execKind === "router"
            ? t("router")
            : (r.agent || r.agent_id || t("agent")) + (r.agent_handle ? " (@" + r.agent_handle + ")" : "");
          const modeSuffix = r.mode === "stage_plan" ? " · " + labels.stage_plan : "";
          return (
            '<div class="trace-run" data-exec-kind="' +
            esc(execKind) +
            '" data-exec-agent="' +
            esc(r.agent_id || "") +
            '"><h3>' +
            labels.run +
            " " +
            (i + 1) +
            " <small>" +
            esc(execLabel) +
            esc(modeSuffix) +
            " · " +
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
            r.events.map((e, i) => eventRow(e, r.run + "-" + i, r)).join("") +
            "</ol></div>"
          );
        },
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
    const workers = Array.isArray(release.workers) ? release.workers.map((worker) =>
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
    ).join("") : "";
    const tools = Array.isArray(release.tools) && release.tools.length
      ? '<div class="plugin-tools">' + release.tools.map((id) => "<code>" + esc(id) + "</code>").join("") + "</div>"
      : "";
    return '<section class="plugin-release" data-release-digest="' + esc(release.digest) +
      '"><div class="release-heading"><h3>' + esc(release.name) + ' <small>v' +
      esc(release.version) + '</small></h3><span class="release-state" data-state="' +
      esc(release.state) + '">' + esc(t("release_" + release.state)) + '</span></div>' +
      '<p data-plugin-progress>' + esc(release.ready) + "/" + esc(release.total) + " " +
      t("workersReady") + "</p>" + tools + (workers ? "<ul>" + workers + "</ul>" : "") + "</section>";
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
function systemToolLabel(name) {
  const dict = copy[locale] || copy.en;
  return dict["sysTool_" + name] || t(name);
}
function systemToolDesc(name) {
  const dict = copy[locale] || copy.en;
  return dict["sysDesc_" + name] || (name === "web_search" ? t("webSearchDesc") : "");
}
function toolLabel(id) {
  if (id === "builtin:web_search") return systemToolLabel("web_search");
  const def = catalog.definitions?.find((tool) => tool.id === id);
  if (def?.kind === "mcp_resource") {
    return t("mcpResourceLabel").replace("{server}", () => String(def.server_name || def.server));
  }
  if (def?.label) return def.label;
  if ((copy[locale] || copy.en)["sysTool_" + id]) return systemToolLabel(id);
  return t(id);
}
function domSafeId(prefix, raw) {
  return prefix + "-" + String(raw).replace(/[^A-Za-z0-9_-]/g, "_");
}
const DEFAULT_CAPABILITY_GROUPS = [
  { id: "files_read", tools: ["ls", "read_file", "glob", "grep"], source: "Deep Agents & AgentOS", depends_on: [] },
  { id: "files_write", tools: ["write_file", "edit_file", "delete", "apply_patch", "export_file"], source: "Deep Agents & AgentOS", depends_on: ["files_read"] },
  { id: "web", tools: ["web_search", "web_fetch"], source: "AgentOS", depends_on: [] },
  { id: "collaboration", tools: ["task"], source: "Deep Agents & AgentOS", depends_on: [] },
  { id: "conversation", tools: ["ask_user", "current_time", "search_history", "send_update", "rename_thread", "sleep"], source: "AgentOS", depends_on: [] },
];
function capabilityGroupDefs() {
  return Array.isArray(catalog.capability_groups) && catalog.capability_groups.length
    ? catalog.capability_groups
    : DEFAULT_CAPABILITY_GROUPS;
}
function capabilityGroupLabel(gid) {
  return (copy[locale] || copy.en)["capGroup_" + gid] || gid;
}
function capabilityGroupDesc(gid) {
  return (copy[locale] || copy.en)["capDesc_" + gid] || t("missingToolDesc");
}
function capabilityGroupOps(gdef) {
  return (copy[locale] || copy.en)["capOps_" + gdef.id] || (gdef.tools || []).join(", ");
}
const CORE_SYSTEM_TOOLS = ["write_todos", "tool_search", "context_info", "compact_conversation"];
function agentCapabilityGroups(agent) {
  const defs = capabilityGroupDefs();
  if (!agent) return defs.map((g) => g.id);
  if (Array.isArray(agent.capability_groups)) return agent.capability_groups;
  const sysSet = new Set(agent.system_tools ?? []);
  return defs.filter((g) => (g.tools || []).every((tool) => sysSet.has(tool))).map((g) => g.id);
}
function hasLegacySystemGrants(agent) {
  if (!agent) return false;
  if (agent.capability_groups_partial?.length) return true;
  const groups = agentCapabilityGroups(agent);
  if (groups.includes("files_write") && !groups.includes("files_read")) return true;
  const sys = Array.isArray(agent.system_tools) ? agent.system_tools : [];
  if (!groups.length) return sys.length > 0;
  const sysSet = new Set(sys);
  return CORE_SYSTEM_TOOLS.some((tool) => !sysSet.has(tool));
}
function capabilitySelectionChanged(form) {
  if (!form) return false;
  if (form.dataset.partialTouched === "1" && form.querySelector("[data-legacy-system-grants]")) return true;
  return [...form.querySelectorAll('input[name="capability_groups"]')].some((el) => el.checked !== el.defaultChecked);
}
function capabilityGroupCheckbox(gdef, checked, activeGroupSet, partial) {
  const gid = gdef.id;
  const desc = capabilityGroupDesc(gid);
  const source = gdef.source || t("scopeSystem");
  const ops = capabilityGroupOps(gdef);
  const descId = domSafeId("cap-group-help", gid);
  const lockedByWrite = gid === "files_read" && activeGroupSet.has("files_write");
  const lockHtml = gid === "files_read"
    ? '<span class="tool-dep-notice" data-files-read-lock' + (lockedByWrite ? "" : " hidden") + ">" + esc(t("filesReadLockedByWrite")) + "</span>"
    : "";
  const deps = gdef.depends_on || [];
  const depHtml = deps.length
    ? '<span class="tool-dep-notice" data-cap-deps="' + esc(deps.join(",")) + '">' +
      esc(t("depRequires").replace("{deps}", () => deps.map(capabilityGroupLabel).join(", "))) +
      "</span>"
    : "";
  return '<div class="tool-option-row" data-capability-group-row="' + esc(gid) + '">' +
    '<label class="check" title="' + esc(desc) + '"><input type="checkbox" name="capability_groups" value="' + esc(gid) + '"' +
    (partial ? " data-partial" : "") + (checked ? " checked" : "") + (lockedByWrite ? " disabled" : "") + ' aria-describedby="' + esc(descId) + '"><span>' + esc(capabilityGroupLabel(gid)) + "</span></label>" +
    '<div class="tool-option-meta" id="' + esc(descId) + '"><span class="tool-source-badge">' + esc(source) + "</span>" +
    '<span class="tool-option-desc">' + esc(desc) + "</span>" +
    '<span class="tool-option-ops">' + esc(t("capCoversOps").replace("{ops}", () => ops)) + "</span>" +
    (partial ? '<span class="tool-dep-notice">' + esc(t("partialGrant")) + "</span>" : "") +
    depHtml + lockHtml + "</div></div>";
}
function syncCapabilityGroupState(form) {
  if (!form) return;
  for (const box of form.querySelectorAll("input[data-partial]")) {
    box.indeterminate = !box.checked && !capabilitySelectionChanged(form);
  }
  const filesWriteBox = form.querySelector('input[name="capability_groups"][value="files_write"]');
  const filesReadBox = form.querySelector('input[name="capability_groups"][value="files_read"]');
  const imgConnSelect = form.elements.image_model_connection;
  const maxImgInput = form.elements.max_image_calls;
  const hasImgConn = Boolean(imgConnSelect?.value);
  if (maxImgInput) maxImgInput.disabled = !hasImgConn;
  const imgWarn = form.querySelector("[data-image-files-warn]");
  if (imgWarn) imgWarn.hidden = !hasImgConn;
  if (hasImgConn && filesWriteBox) {
    filesWriteBox.indeterminate = false;
    filesWriteBox.checked = true;
    filesWriteBox.disabled = true;
  } else if (filesWriteBox) {
    filesWriteBox.disabled = false;
  }
  if ((filesWriteBox?.checked || hasImgConn) && filesReadBox) {
    filesReadBox.indeterminate = false;
    filesReadBox.checked = true;
    filesReadBox.disabled = true;
  } else if (filesReadBox) {
    filesReadBox.disabled = false;
  }
  const lockNotice = form.querySelector("[data-files-read-lock]");
  if (lockNotice) lockNotice.hidden = !(filesWriteBox?.checked || hasImgConn);
  const checkedGroups = new Set(
    Array.from(form.querySelectorAll('input[name="capability_groups"]:checked'), (el) => el.value)
  );
  const warning = form.querySelector("[data-clear-system]");
  if (warning) warning.hidden = checkedGroups.size > 0 || !capabilitySelectionChanged(form);
  const skillWarn = form.querySelector("[data-skill-files-read-warn]");
  if (skillWarn) {
    const anySkillChecked = Boolean(form.querySelector("[data-skill]:checked"));
    skillWarn.hidden = !anySkillChecked || checkedGroups.has("files_read");
  }
  syncSandboxGrantState(form);
  syncApprovalWriteWarning(form);
}
function toolCheckbox(id, checked) {
  const definition = catalog.definitions?.find(tool => tool.id === id);
  const isRes = definition?.kind === "mcp_resource";
  const rawDesc = isRes
    ? t("mcpResourceDesc").replace("{server}", () => String(definition.server_name || definition.server))
    : (definition?.description || (id === "web_search" || id === "builtin:web_search" ? t("webSearchDesc") : ""));
  const desc = String(rawDesc || "").trim() || t("missingToolDesc");
  const sourceLabel = definition?.server_name
    ? ("MCP · " + definition.server_name)
    : (definition?.package ? ("Plugin · " + definition.package + (definition.version ? " " + definition.version : "")) : t("pluginToolsGroup"));
  const credScope = definition?.credential_scope;
  const scopeHtml = credScope
    ? '<span class="scope-badge scope-' + esc(credScope) + '">' + esc(t(credScope === "system" ? "scopeSystem" : "scopePersonal")) + '</span>'
    : "";
  const descId = domSafeId("ext-tool-help", id);
  return '<div class="tool-option-row" data-ext-tool-row="' + esc(id) + '">' +
    '<label class="check" title="' + esc(desc) + '"><input type="checkbox" name="tools" value="' + esc(id) +
    '"' + (checked ? " checked" : "") + ' aria-describedby="' + esc(descId) + '"><span>' + esc(toolLabel(id)) + '</span></label>' +
    '<div class="tool-option-meta" id="' + esc(descId) + '"><span class="tool-source-badge">' + esc(sourceLabel) + '</span>' +
    scopeHtml + '<span class="tool-option-desc">' + esc(desc) + '</span></div></div>';
}
function externalToolGroupInfo(id) {
  const def = catalog.definitions?.find((tool) => tool.id === id);
  if (def?.server_name) return { kind: "mcp", legend: def.server_name };
  if (def?.package) return { kind: "plugin", legend: def.package + (def.version ? " " + def.version : "") };
  return { kind: "plugin", legend: "" };
}
function toolChoices(selected = [], agent = null) {
  const parts = [];
  const capDefs = capabilityGroupDefs();
  if (capDefs.length) {
    const activeSet = new Set(agentCapabilityGroups(agent));
    if (activeSet.has("files_write")) activeSet.add("files_read");
    const capRows = capDefs.map((gdef) =>
      capabilityGroupCheckbox(gdef, activeSet.has(gdef.id), activeSet, agent?.capability_groups_partial?.includes(gdef.id))
    );
    const legacyAttr = hasLegacySystemGrants(agent) ? " data-legacy-system-grants" : "";
    parts.push('<fieldset data-tool-group="system"' + legacyAttr + '><legend>' + esc(t("systemToolsGroup")) + '</legend>' +
      capRows.join("") + '<p role="alert" data-clear-system hidden>' + esc(t("clearSystemWarning")) + '</p></fieldset>');
  }
  const mcpGroups = new Map();
  const pluginGroups = new Map();
  for (const id of (catalog.tools || [])) {
    const info = externalToolGroupInfo(id);
    const targetMap = info.kind === "mcp" ? mcpGroups : pluginGroups;
    if (!targetMap.has(info.legend)) targetMap.set(info.legend, []);
    targetMap.get(info.legend).push(toolCheckbox(id, selected.includes(id)));
  }
  for (const [srvName, boxes] of mcpGroups) {
    parts.push('<fieldset data-tool-group="mcp" data-group-legend="' + esc(srvName) + '"><legend>' + esc(srvName) + '</legend>' + boxes.join("") + '</fieldset>');
  }
  for (const [pkgName, boxes] of pluginGroups) {
    const legendText = pkgName || t("pluginToolsGroup");
    parts.push(
      Array.isArray(catalog.system_tools) || pkgName
        ? '<fieldset data-tool-group="plugin" data-group-legend="' + esc(pkgName) + '"><legend>' + esc(legendText) + '</legend>' + boxes.join("") + '</fieldset>'
        : boxes.join("")
    );
  }
  return parts.join("");
}
function readonlyToolGroups(a) {
  const capDefs = capabilityGroupDefs();
  const active = new Set(agentCapabilityGroups(a));
  const extIds = Array.isArray(a.tools) ? a.tools : [];
  if (!capDefs.length && !extIds.length) return "<p>" + esc(t("noTools")) + "</p>";
  const sections = [];
  if (capDefs.length) {
    const items = capDefs.map((gdef) => {
      const gid = gdef.id;
      const desc = capabilityGroupDesc(gid);
      const source = gdef.source || t("scopeSystem");
      const ops = capabilityGroupOps(gdef);
      const state = t(a.capability_groups_partial?.includes(gid) ? "partialGrant" : active.has(gid) ? "toolEnabled" : "toolDisabled");
      return '<li data-capability-group-detail="' + esc(gid) + '"><strong>' + esc(capabilityGroupLabel(gid)) + '</strong> · ' + esc(state) +
        '<div class="tool-option-meta"><span class="tool-source-badge">' + esc(source) + '</span>' +
        '<span class="tool-option-desc">' + esc(desc) + '</span>' +
        '<span class="tool-option-ops">' + esc(t("capCoversOps").replace("{ops}", () => ops)) + '</span></div></li>';
    }).join("");
    sections.push('<div class="readonly-tool-group"><h3>' + esc(t("systemToolsGroup")) + '</h3><ul class="readonly-tool-list">' + items + '</ul></div>');
  }
  if (extIds.length) {
    const mcpItems = [];
    const pluginItems = [];
    for (const id of extIds) {
      const def = catalog.definitions?.find((d) => d.id === id);
      const isRes = def?.kind === "mcp_resource";
      const rawDesc = isRes
        ? t("mcpResourceDesc").replace("{server}", () => String(def.server_name || def.server))
        : (def?.description || "");
      const desc = String(rawDesc || "").trim() || t("missingToolDesc");
      const src = def?.server_name ? ("MCP · " + def.server_name) : (def?.package ? ("Plugin · " + def.package) : t("pluginToolsGroup"));
      const credScope = def?.credential_scope;
      const scopeHtml = credScope
        ? '<span class="scope-badge scope-' + esc(credScope) + '">' + esc(t(credScope === "system" ? "scopeSystem" : "scopePersonal")) + '</span>'
        : "";
      const rowHtml = '<li><strong>' + esc(toolLabel(id)) + '</strong>' +
        '<div class="tool-option-meta"><span class="tool-source-badge">' + esc(src) + '</span>' +
        scopeHtml + '<span class="tool-option-desc">' + esc(desc) + '</span></div></li>';
      if (def?.server_name) mcpItems.push(rowHtml);
      else pluginItems.push(rowHtml);
    }
    if (mcpItems.length) {
      sections.push('<div class="readonly-tool-group"><h3>' + esc(t("mcpToolsGroup")) + '</h3><ul class="readonly-tool-list">' + mcpItems.join("") + '</ul></div>');
    }
    if (pluginItems.length) {
      sections.push('<div class="readonly-tool-group"><h3>' + esc(t("pluginToolsGroup")) + '</h3><ul class="readonly-tool-list">' + pluginItems.join("") + '</ul></div>');
    }
  }
  return sections.join("");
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
    const shown = new Map(Array.from(options.querySelectorAll('input[name="tools"]'), input => [input.value, input]));
    for (const [id, input] of shown) {
      if (!catalog.tools.includes(id)) {
        (input.closest(".tool-option-row") || input.closest("label"))?.remove();
      }
    }
    for (const id of catalog.tools) {
      if (shown.has(id)) continue;
      const info = externalToolGroupInfo(id);
      const legendText = info.legend || (Array.isArray(catalog.system_tools) ? t("pluginToolsGroup") : "");
      let group = options;
      if (legendText) {
        group = [...options.querySelectorAll("fieldset")].find(el => el.dataset.toolGroup !== "system" && el.querySelector("legend")?.textContent === legendText);
        if (!group) {
          group = document.createElement("fieldset");
          group.dataset.toolGroup = info.kind;
          group.dataset.groupLegend = info.legend;
          group.innerHTML = "<legend>" + esc(legendText) + "</legend>";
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
function currentMemoryScopeId(scope = memoryActiveScope) {
  if (scope === "user") return String(user?.id || "");
  if (scope === "workspace") return "*";
  return String(memorySelectedAgentId || memoryState?.selected_agent_id || agents[0]?.id || "general");
}

function memoryPage() {
  const emb = memoryState?.embedding_status || { retrieval_mode: "lexical", embedding_active: false, source: "none" };
  const modeLabel = emb.embedding_active
    ? t("memoryModeHybrid") + " · " + (emb.model || "") + " (" + t(emb.source === "auto_reuse" ? "memorySourceAuto" : "memorySourceExplicit") + ")"
    : t("memoryModeLexical");
  const canWrite = memoryActiveScope === "user"
    ? true
    : memoryActiveScope === "agent"
      ? Boolean(memoryState?.can_write_agent ?? user?.admin)
      : Boolean(memoryState?.can_write_workspace ?? user?.admin);
  const scopeId = currentMemoryScopeId(memoryActiveScope);
  const scopeKey = memoryActiveScope + ":" + scopeId;
  const savedFiles = Array.isArray(memoryState?.files?.[memoryActiveScope]) ? memoryState.files[memoryActiveScope] : [];
  const customSet = memoryCustomFiles.get(scopeKey) || new Set();
  const fileNames = [];
  const pushFile = (fn) => {
    if (fn && !fileNames.includes(fn)) fileNames.push(fn);
  };
  pushFile("AGENTS.md");
  for (const item of savedFiles) pushFile(item.file_name);
  for (const fn of customSet) pushFile(fn);
  const preferredFile = memorySelectedFile.get(scopeKey);
  const activeFile = preferredFile && fileNames.includes(preferredFile) ? preferredFile : fileNames[0];
  memorySelectedFile.set(scopeKey, activeFile);

  const savedEntry = savedFiles.find((f) => f.file_name === activeFile) || null;
  const draftKey = scopeKey + ":" + activeFile;
  const hasDraft = memoryDrafts.has(draftKey);
  const editorValue = hasDraft ? memoryDrafts.get(draftKey) : (savedEntry ? savedEntry.content : "");
  const agentList = Array.isArray(memoryState?.agents) && memoryState.agents.length ? memoryState.agents : agents;
  const agentPickerHtml = memoryActiveScope === "agent"
    ? '<label class="memory-agent-picker"><span>' + esc(t("memoryAgentPickerLabel")) +
      '</span><select id="memory-agent-select" data-memory-agent-select>' +
      agentList.map((ag) =>
        '<option value="' + esc(ag.id) + '"' + (ag.id === scopeId ? " selected" : "") + ">" + esc(ag.name) + "</option>",
      ).join("") + "</select></label>"
    : "";

  const tabsHtml = [
    ["user", "memoryScopeUser"],
    ["agent", "memoryScopeAgent"],
    ["workspace", "memoryScopeWorkspace"],
  ].map(([sc, labelKey]) =>
    '<button type="button" role="tab" aria-selected="' + (memoryActiveScope === sc ? "true" : "false") +
    '" class="memory-scope-tab' + (memoryActiveScope === sc ? " is-active" : "") +
    '" data-memory-scope-tab="' + sc + '">' + esc(t(labelKey)) + "</button>",
  ).join("");

  const fileChipsHtml = fileNames.map((fn) =>
    '<button type="button" class="memory-file-chip' + (fn === activeFile ? " is-active" : "") +
    '" data-memory-select-file="' + esc(fn) + '">' + esc(fn) + "</button>",
  ).join("");

  const searchScopeOptions = [
    ["all", "memoryScopeAll"],
    ["user", "memoryScopeUser"],
    ["agent", "memoryScopeAgent"],
    ["workspace", "memoryScopeWorkspace"],
  ].map(([val, key]) =>
    '<option value="' + val + '"' + (memorySearchScope === val ? " selected" : "") + ">" + esc(t(key)) + "</option>",
  ).join("");

  let resultsHtml = "";
  if (memorySearchResults) {
    const matches = Array.isArray(memorySearchResults.matches) ? memorySearchResults.matches : [];
    resultsHtml = matches.length
      ? matches.map((m) =>
          '<article class="memory-match-card" data-memory-match="' + esc(m.path || "") + '">' +
          '<div class="memory-match-head"><code>' + esc(m.path || m.reference || "") + "</code>" +
          "<span>" + esc(t("memoryScoreLabel") + ": " + Number(m.score ?? 0).toFixed(4)) +
          (m.semantic_similarity != null ? " · " + esc(t("memoryCosineLabel") + ": " + Number(m.semantic_similarity).toFixed(3)) : "") +
          "</span></div>" +
          '<p class="memory-match-excerpt">' + esc(m.excerpt || "") + "</p></article>",
        ).join("")
      : '<p class="empty" data-memory-no-matches>' + esc(t("memoryNoMatches")) + "</p>";
  }

  return '<div class="connections-page memory-page" data-memory-page>' +
    '<div class="connections-title"><h1>' + esc(t("memory")) + '</h1>' +
    '<div class="memory-head-badges"><span class="memory-mode-pill" data-memory-mode-badge data-retrieval-mode="' +
    esc(emb.retrieval_mode || "lexical") + '" data-embedding-source="' + esc(emb.source || "none") + '">' +
    esc(modeLabel) + "</span></div></div>" +
    '<p class="settings-intro">' + esc(t("memoryIntro")) + "</p>" +
    '<div class="memory-scope-bar"><div class="memory-scope-tabs" role="tablist">' + tabsHtml + "</div>" +
    agentPickerHtml + "</div>" +
    (!canWrite ? '<p class="read-only-note" data-memory-readonly>' + esc(t("memoryReadOnlyScope")) + "</p>" : "") +
    '<section class="panel memory-editor-panel" data-memory-editor-panel>' +
    '<div class="memory-file-bar"><div class="memory-file-chips">' + fileChipsHtml + "</div>" +
    (canWrite
      ? '<div class="memory-head-badges"><form id="memory-new-file-form" class="memory-new-file-form">' +
        '<input id="memory-new-file-name" name="file_name" value="' + esc(memoryNewFileInput) +
        '" placeholder="' + esc(t("memoryNewFilePlaceholder")) + '" maxlength="95" aria-label="' + esc(t("memoryNewFile")) + '">' +
        '<button type="submit">' + icon("plus") + esc(t("memoryNewFile")) + "</button></form>" +
        (savedFiles.length
          ? '<button type="button" class="memory-clear-btn" data-memory-clear-scope="' + esc(memoryActiveScope) + '">' +
            esc(t("memoryClearScope")) + "</button>"
          : "") +
        "</div>"
      : "") +
    "</div>" +
    '<form id="memory-editor-form"><div class="memory-editor-meta"><div class="memory-head-badges">' +
    '<code data-memory-active-path>/memory/' + esc(memoryActiveScope + "/" + activeFile) + "</code>" +
    (hasDraft ? '<span class="memory-unsaved-pill" data-memory-unsaved>' + esc(t("memoryUnsavedBadge")) + "</span>" : "") +
    "</div><span>" + esc(t(activeFile === "AGENTS.md" ? "memoryQuotaAgentsMd" : "memoryQuotaTopicMd")) + "</span></div>" +
    '<textarea id="memory-editor-textarea" name="content" rows="11"' + (canWrite ? "" : " readonly") +
    ' placeholder="' + esc(t("memoryEditorPlaceholder")) + '">' + esc(editorValue) + "</textarea>" +
    (canWrite
      ? '<div class="memory-editor-actions"><button type="submit" id="memory-save-btn" class="primary-action">' +
        icon("check") + esc(t("memorySaveFile")) + "</button>" +
        (savedEntry || customSet.has(activeFile)
          ? '<button type="button" id="memory-delete-btn" class="memory-delete-btn" data-memory-delete-file="' +
            esc(activeFile) + '">' + esc(t("memoryDeleteFile")) + "</button>"
          : "") +
        "</div>"
      : "") +
    "</form></section>" +
    '<section class="panel memory-search-panel" data-memory-search-panel>' +
    '<h2 class="connection-list-title">' + esc(t("memorySearchHeading")) + "</h2>" +
    '<form id="memory-search-form" class="memory-search-bar">' +
    '<input type="search" id="memory-search-input" name="query" value="' + esc(memorySearchQuery) +
    '" placeholder="' + esc(t("memorySearchPlaceholder")) + '" maxlength="1000" required>' +
    '<select id="memory-search-scope" name="scope">' + searchScopeOptions + "</select>" +
    '<button type="submit" id="memory-search-btn">' + esc(t("memorySearchAction")) + "</button></form>" +
    '<div class="memory-search-results" data-memory-search-results>' + resultsHtml + "</div></section></div>";
}

function body() {
  const [view, id] = path().split("/");
  const a = agents.find((x) => x.id === id);
  if (["router", "start", "new-task"].includes(view)) {
    return routerBody(a);
  }
  if (view === "memory") return memoryPage();
  if (view === "evals")
    return evalsController.render({ agents, catalog, admin: Boolean(user.admin) });
  if (view === "observability")
    return observabilityPage({ state: observabilityState, admin: user.admin, t, esc, icon, fmt, errorText, explorer: traceExplorer.render() });
  if (view === "channels") return channelPage({ state: channelState, agents, admin: user.admin, t, esc, icon });
  if (view === "skills") return skillPage(skillReleases, user.admin, t, esc, icon);
  if (view === "models") return modelPage(catalog, user.admin, t, esc, icon);
  if (view === "connections") return connectionPage({ servers: mcpServers, discovery, admin: user.admin, t, esc, icon, linkedText });
  if (view === "settings")
    return personalSettingsPage({
      user,
      servers: mcpServers,
      langHtml: lang("settings-locale"),
      t,
      esc,
      icon,
      linkedText,
    });
  if (view === "tasks")
    return (
      title(t("tasks"), t("tasksIntro")) +
      stats(summary) +
      catalogTable() +
      modelTable(summary)
    );
  if (view === "plugins")
    return title(t("plugins"), user.plugin_admin ? t("pluginIntro") : t("readOnlyNotice")) +
      (user.plugin_admin
        ? '<form id="upload-wheel"><label id="wheel-drop" for="plugin-wheel">' +
          icon("upload") + '<span id="wheel-filename"></span><span id="wheel-browse"></span>' +
          '<input id="plugin-wheel" name="wheel" type="file" accept=".whl" required aria-describedby="wheel-message">' +
          '</label><p id="wheel-message" role="status"></p><button type="submit" disabled>' +
          icon("upload") + t("uploadWheel") + '</button></form>'
        : "") +
      '<h2>' + t("releases") + '</h2><div id="plugin-releases">' + releaseCards() + '</div>';
  if (view === "agents")
    return (
      '<div class="agent-list-head"><div>' + title(t("agents"), t("agentIntro")) +
      '</div>' + (user.admin ? '<a class="btn" id="new-agent" href="#new">' + icon("plus") + t("newAgent") + '</a>' : "") +
      '</div>' + sandboxProfiles() + '<div class="agent-grid">' + agents.map(agent => {
        const live = tasks.find(task => task.agent_id === agent.id && !task.routing && inFlight(task.status));
        const canaryTag = agent.rollout?.candidate_version != null && Number(agent.rollout?.canary_percent || 0) > 0
          ? " · " + t("rolloutCandidateBadge") + " v" + agent.rollout.candidate_version + " (" + agent.rollout.canary_percent + "%)"
          : "";
        return '<a class="agent-card" data-agent-card="' + esc(agent.id) + '" href="#agent/' + esc(agent.id) +
          '">' + agentAvatar(agent.id, agent.name) + '<div class="agent-card-info"><strong>' + esc(agent.name) +
          '</strong><small>v' + agent.version + ' · ' + esc(agent.effective_model) + esc(canaryTag) + '</small>' +
          (live ? statusPill(live.status) : '') + '</div>' + icon("chevron") + '</a>';
      }).join("") + '</div>'
    );
  if (view === "agent" && a) {
    const imgConn = a.image_model_connection
      ? (catalog.model_connections || []).find((c) => c.id === a.image_model_connection)
      : null;
    const imgSummary = a.image_model_connection
      ? (imgConn ? imgConn.name + " · " + imgConn.model : a.image_model_connection) +
        " (" + (a.max_image_calls ?? 8) + ")"
      : t("noImageModel");
    return (
      title(a.name, "v" + a.version + " · " + a.effective_model) +
      renderAgentRolloutPanel({
        agent: a,
        rollout: agentRolloutState?.agent_id === a.id ? agentRolloutState : null,
        admin: Boolean(user.admin),
        selectedHistoryVersion: rolloutHistoryDrafts.get(a.id) || "",
        t,
        esc,
        icon,
        fmt,
      }) +
      "<section><h2>" +
      t("instructions") +
      "</h2><p>" +
      esc(a.instructions) +
      "</p><h2>" + t("imageGenerationHeading") + "</h2><p data-agent-image-summary>" +
      esc(imgSummary) +
      "</p><h2>" + t("approvalPolicyLabel") + "</h2><p data-agent-approval-policy>" +
      esc(approvalPolicyLabelText(a.approval_policy)) +
      "</p><h2>" +
      t("tools") +
      "</h2>" +
      readonlyToolGroups(a) +
      "<h2>" + t("skills") + "</h2><p>" +
      esc(skillReleases.filter(r => a.skill_ids?.includes(r.id)).map(r => r.name + " v" + r.version).join(", ") || t("noSkills")) +
      '</p><a class="btn" id="start-agent" href="#start/' +
      esc(id) +
      '">' +
      icon("chat") + t("start") +
      '</a>' +
      (user.admin
        ? ' <a class="btn" href="#edit/' + esc(id) + '">' + icon("edit") + t("edit") + "</a>"
        : "") +
      "</section>"
    );
  }
  if (user.admin && (view === "new" || (view === "edit" && a))) {
    const editA = view === "edit" && a?.editor_definition ? { ...a, ...a.editor_definition, id: a.id } : a;
    return (
      title(t(view === "new" ? "newAgent" : "edit")) +
      '<form id="definition"><label>' +
      t("name") +
      '<input name="name" required maxlength="180" value="' +
      esc(editA?.name) +
      '"></label><label>' +
      t("instructions") +
      '<textarea required name="instructions">' +
      esc(editA?.instructions) +
      "</textarea></label><label>" +
      t("model") +
      modelSelector(editA, catalog, t, esc) +
      "</label>" + modelPolicy(editA, catalog, t, esc) + approvalPolicyControl(editA) + '<fieldset id="tool-choices"><legend>' +
      t("tools") +
      "</legend>" +
      toolChoices(editA?.tools || [], editA || null) +
      "</fieldset>" + sandboxGrant(editA) + skillChoices(skillReleases, editA?.skill_ids || [], t, esc) +
      (view === "edit" ? renderEditReleaseModeControl({ agent: editA, t, esc }) : "") +
      '<button id="save-agent">' +
      icon("check") + t("save") +
      "</button></form>"
    );
  }
  if (view === "thread" && detail?.thread_id !== id)
    return '<p>' + t("not_found") + '</p><a class="btn" href="#router">' + icon('back') + t("routerBack") + '</a>';
  if (view === "thread") {
    const d = detail,
      u = d.usage;
    const failedReasons = new Map((d.execution_log || [])
      .filter(run => run.error).map(run => [run.run, run.error]));
    const nonMcpPending = (d.pending_questions || []).filter(
      q => !q.mcp_server && q.kind !== "rename_thread" && q.kind !== "tool_approval",
    );
    const isMultiAgent = activeThreadAgents(d).length >= 2;
    const activePendingQ = nonMcpPending.length === 1 ? nonMcpPending[0] : null;
    const inlineReply = d.question_id && (!nonMcpPending.length ||
      (activePendingQ && activePendingQ.question_id === d.question_id && !isMultiAgent));
    const question = inlineReply && (d.question_options?.length || activePendingQ?.kind === "watchdog")
      ? d.messages.findLast((m) => m.role === "assistant" && m.kind !== "progress")
      : null;
    const headerAgentsHtml = isMultiAgent
      ? activeThreadAgents(d).map((ag) => esc(ag.display_name || ag.name) + ' (@' + esc(ag.handle) + ' · v' + esc(ag.version) + ')').join(" · ")
      : esc(agentName(d)) + (d.routing || d.routing_failed ? "" : " · v" + d.version);
    return (
      '<div class="thread-scroll"><div class="thread-content">' +
      (d.parent_thread_id
        ? '<a class="btn" href="#thread/' + esc(d.parent_thread_id) + '">' + icon('back') + t("parentThread") + '</a>'
        : '<a class="btn" href="#router">' + icon('back') + t("routerBack") + '</a>') +
      title(d.title) + threadConnections(d, t, esc, icon) +
      '<p><strong id="thread-agent">' +
      headerAgentsHtml +
      '</strong> · <span data-thread-status="' +
      esc(d.status) +
      '">' +
      esc(t(d.status)) +
      '</span>' + githubPill(d) + ' · <button type="button" id="jump-trace" aria-controls="turn-trace-inspector">' +
      t("turnTraceInspector") +
      '</button> · <button type="button" id="jump-log" aria-controls="execution-log">' +
      t("executionLog") +
      '</button>' +
      (user.admin
        ? ' · <button type="button" id="harvest-thread-eval" data-harvest-thread="' +
          esc(d.thread_id) +
          '">' +
          esc(t("evalHarvestBtn")) +
          "</button>"
        : "") +
      '</p>' + stageProgressBanner(d) + '<section id="messages">' +
      d.messages
        .map(m => threadMessage(d, m, failedReasons, question, activePendingQ))
        .join("") +
      renderLiveChatStream(d) + runProgress(d) + failedToolDiagnosticsBanner(d) + "</section>" + renderThreadExports(d) + renderRenameProposals(d) + renderToolApprovalCards(d) + rerunBanner(d) + (question ? "" : pendingQuestionsCards(d)) + childAssignments(d.children) +
      "<h2>" +
      t(d.children?.length ? "totalTaskUsage" : "usage") +
      '</h2><div id="usage" data-total="' +
      esc(u.total) +
      '">' +
      stats(u) +
      modelTable(u) + assignmentUsage(d) +
      "</div>" +
      traceInspector({
        detail: d,
        traceData: threadTraces,
        liveRuns: liveTracesByTask.get(d.id),
        showSuperseded: showSupersededRuns,
        linkedRun: linkedRun(),
        linkedDecision: linkedDecision(),
        openSet: traceOpenByThread.get(d.thread_id),
        t,
        esc,
        fmt,
        errorText,
        inFlight,
        progressDots,
      }) +
      '<details class="diagnostic" id="calls"><summary>' +
      t("calls") +
      "</summary>" +
      (d.calls
        .map(
          (c) => {
            const diag = toolDiagnosticMessage(c);
            return '<details id="receipt-' +
              esc(c.seq) +
              '"><summary>' +
              esc(c.server_name ? c.server_name + " · " + c.remote_name : c.name) +
              " · " +
              esc(t(c.status)) +
              "</summary>" +
              (diag ? '<p class="sb-warn" data-receipt-diagnostic="' + esc(c.seq) + '">' + esc(diag) + "</p>" : "") +
              "<pre>" +
              esc(
                JSON.stringify({ arguments: c.args, result: c.result }, null, 2),
              ) +
              "</pre></details>";
          },
        )
        .join("") || t("noCalls")) +
      "</details>" +
      executionLog(d) +
      '</div></div><div class="thread-dock"><div id="invite-confirmation" role="status">' +
      esc(inviteConfirmation()) + '</div>' +
      (d.assignment_closed && d.parent_thread_id
        ? '<a class="btn parent-continue" href="#thread/' + esc(d.parent_thread_id) + '">' + t("continueParent") + ' →</a>'
        : compose(activePendingQ && !isMultiAgent ? "customReply" : "reply")) +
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
  const navGroups = [
    { key: "workspace", label: "navWorkspace", items: ["router", "tasks", "agents"] },
    { key: "platform", label: "navPlatform", items: ["observability", "evals", "channels", "models", "connections", "skills", "plugins"] },
    { key: "personal", label: "navPersonal", items: ["memory", "settings"] },
  ];
  const navIcons = { router: "chat", tasks: "threads", agents: "agent", observability: "activity", evals: "review",
    channels: "pull", skills: "file", models: "model", connections: "plug", plugins: "layout", memory: "contract", settings: "settings" };
  const nav = navGroups
    .map(
      (group) =>
        '<div class="nav-group" data-nav-group="' + group.key + '"><div class="nav-group-label">' +
        t(group.label) +
        "</div>" +
        group.items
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
          .join("") +
        "</div>",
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
  const traceInput = sameView && document.activeElement?.id === "trace-search" ? document.activeElement : null;
  const evalFocus = sameView && document.activeElement?.closest("#evals-page") && document.activeElement.id
    ? {
        id: document.activeElement.id,
        sel:
          typeof document.activeElement.selectionStart === "number"
            ? [document.activeElement.selectionStart, document.activeElement.selectionEnd]
            : null,
      }
    : null;
  const traceScroll = sameView ? $("#trace-explorer")?.closest("main")?.scrollTop : 0;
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
  const panelScroll = sameView
    ? Array.from(root.querySelectorAll("#conversation-panels, #sb-panel[open]"), el => [el.id, el.scrollTop])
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
  const typing = sameView && document.activeElement?.matches("#composer, .child-reply input, .pending-question-reply input") ? document.activeElement : null;
  const childEditing = typing?.closest("[data-child-thread]")?.dataset.childThread;
  const pendingEditing = typing?.closest("[data-pending-question]")?.dataset.pendingQuestion;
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
    '<a class="account-action" href="#settings">' + icon("settings") + t("settings") +
    '</a><button class="account-action" id="logout">' + icon("logout") + t("signOut") +
    '</button></aside></div></div></div><div class="shell"><header>' +
    t("workspace") +
    " <i>/</i> <b>" +
    esc(t(current)) +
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
      form.dataset.editId = registration.dataset.editId || "";
      form.dataset.origAuth = registration.dataset.origAuth || "";
      form.dataset.origUrl = registration.dataset.origUrl || "";
      $("[data-add-server]")?.setAttribute("aria-expanded", "true");
      const heading = form.querySelector("[data-mcp-form-title]");
      const submitBtn = form.querySelector("[data-mcp-submit]");
      if (form.dataset.editId) {
        if (heading) heading.textContent = t("editServer");
        if (submitBtn) submitBtn.innerHTML = icon("check") + t("save");
      }
      for (const field of registration.elements) {
        if (!field.name) continue;
        const next = form.elements.namedItem(field.name);
        if (!next) continue;
        if (field.type === "checkbox") next.checked = field.checked;
        else next.value = field.value;
      }
      form.elements.auth.dispatchEvent(new Event("change", {bubbles: true}));
      if (activeField) form.elements.namedItem(activeField)?.focus({preventScroll: true});
    }
  }
  if (traceScroll) $("main").scrollTop = traceScroll;
  if (traceInput && $("#trace-search")) {
    $("#trace-search").focus({preventScroll:true});
    $("#trace-search").setSelectionRange(traceInput.selectionStart, traceInput.selectionEnd);
  }
  if (evalFocus) {
    const nextEvalEl = document.getElementById(evalFocus.id);
    if (nextEvalEl) {
      nextEvalEl.focus({ preventScroll: true });
      if (evalFocus.sel && typeof nextEvalEl.setSelectionRange === "function") {
        nextEvalEl.setSelectionRange(...evalFocus.sel);
      }
    }
  }
  $("#skill-upload")?.append(notice);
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
  for (const [id, top] of panelScroll) {
    const panel = document.getElementById(id);
    if (panel) panel.scrollTop = top;
  }
  if (focusedPanel) document.querySelector("#" + CSS.escape(focusedPanel) + " > summary")?.focus({ preventScroll: true });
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
    if (last && (!sameView || atLastMessage)) {
      threadScroll.scrollTop +=
        last.getBoundingClientRect().bottom -
        threadScroll.getBoundingClientRect().bottom;
    } else if (sameView && follow)
      threadScroll.scrollTop = threadScroll.scrollHeight;
  }
  if (view === "new-task" && !sameView)
    $("#composer")?.focus({ preventScroll: true });
  if (caret) {
    const field = childEditing
      ? $('[data-child-thread="' + CSS.escape(childEditing) + '"] .child-reply input')
      : pendingEditing
        ? $('[data-pending-question="' + CSS.escape(pendingEditing) + '"] .pending-question-reply input')
        : $("#composer");
    if (field) {
      field.focus({ preventScroll: true });
      field.setSelectionRange(...caret);
      if (!childEditing && !pendingEditing) suggestions();
    }
  }
  syncCapabilityGroupState($("#definition"));
  if (activeZoomExport && zoomDialog?.open) {
    if (path() === "thread/" + activeZoomExport.threadId) {
      renderImageZoomModalContent();
    } else {
      closeImageZoomModal({ restoreFocus: false });
    }
  }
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
async function readThreadTraces(p) {
  if (!p.startsWith("thread/")) return null;
  try {
    return await api("threads/" + encodeURIComponent(p.slice(7)) + "/traces");
  } catch (err) {
    if (err.status === 404) return null;
    throw err;
  }
}
function rememberTraceOpenState(threadId, elementId, isOpen) {
  if (!threadId || !elementId) return;
  let openSet = traceOpenByThread.get(threadId);
  if (!openSet) {
    openSet = new Set();
    traceOpenByThread.set(threadId, openSet);
  }
  if (isOpen) openSet.add(elementId);
  else openSet.delete(elementId);
}
function refreshLiveTraceDom() {
  if (!detail || path() !== "thread/" + detail.thread_id) return;
  const chatStream = $("#live-chat-stream");
  if (chatStream) {
    const threadScroll = $(".thread-scroll");
    const shouldFollow =
      threadScroll &&
      threadScroll.scrollHeight - threadScroll.scrollTop - threadScroll.clientHeight < 60;
    const openReasoning = new Set(
      [...chatStream.querySelectorAll("details[data-live-reasoning-run]")].filter((el) => el.open).map((el) => el.dataset.liveReasoningRun),
    );
    chatStream.innerHTML = renderLiveChatDraftItems(detail);
    for (const runKey of openReasoning) {
      const det = chatStream.querySelector('details[data-live-reasoning-run="' + CSS.escape(runKey) + '"]');
      if (det) det.open = true;
    }
    if (shouldFollow && threadScroll) {
      threadScroll.scrollTop = threadScroll.scrollHeight;
    }
  }
  const container = $("#live-trace-stream");
  if (!container) return;
  container.innerHTML = renderLiveTraceBanner({
    detail,
    traceData: threadTraces,
    liveRuns: liveTracesByTask.get(detail.id),
    t,
    esc,
    inFlight,
    progressDots,
  });
}
function handleLiveTraceFrame(frame) {
  if (!frame || typeof frame !== "object") return;
  const taskId = String(frame.task || "");
  const runId = String(frame.run || "");
  const attempt = Number(frame.attempt || 1);
  const kind = String(frame.kind || "");
  if (!taskId || !runId || !kind) return;

  if (kind === "run_end") {
    const mapForTask = liveTracesByTask.get(taskId);
    if (mapForTask) {
      mapForTask.delete(runId);
      if (!mapForTask.size) liveTracesByTask.delete(taskId);
    }
    refreshLiveTraceDom();
    needsRefresh = true;
    refreshShared();
    return;
  }

  let mapForTask = liveTracesByTask.get(taskId);
  if (!mapForTask) {
    mapForTask = new Map();
    liveTracesByTask.set(taskId, mapForTask);
  }
  let liveRun = mapForTask.get(runId);
  if (liveRun && attempt < liveRun.attempt) return;
  if (!liveRun || kind === "attempt_reset" || attempt > liveRun.attempt) {
    liveRun = {
      run: runId,
      agent_id: frame.agent_id ? String(frame.agent_id) : null,
      agent_name: frame.agent_name ? String(frame.agent_name) : null,
      handle: frame.handle ? String(frame.handle) : null,
      trace_id: String(frame.trace_id || ""),
      attempt,
      turns: new Map(),
      tools: new Map(),
      watchdogEvents: new Map(),
    };
    mapForTask.set(runId, liveRun);
  } else {
    if (frame.agent_id && !liveRun.agent_id) liveRun.agent_id = String(frame.agent_id);
    if (frame.agent_name && !liveRun.agent_name) liveRun.agent_name = String(frame.agent_name);
    if (frame.handle && !liveRun.handle) liveRun.handle = String(frame.handle);
  }

  const spanId = String(frame.span_id || "");
  if ((kind === "watchdog_observation" || kind === "watchdog_decision") && frame.decision_id) {
    liveRun.watchdogEvents.set(String(frame.decision_id), {
      decision_id: String(frame.decision_id),
      reason: String(frame.reason || "slow_call"),
      disposition: String(frame.disposition || "observed"),
      action: frame.action ? String(frame.action) : null,
      outcome: frame.outcome ? String(frame.outcome) : null,
      stage: String(frame.stage || "agent"),
    });
    needsRefresh = true;
    refreshShared();
  } else if (kind === "turn_start" && spanId) {
    const prevRetries = liveRun.turns.get(spanId)?.retries || [];
    liveRun.turns.set(spanId, {
      span_id: spanId,
      parent_span_id: frame.parent_span_id || null,
      stage: String(frame.stage || "agent"),
      model: String(frame.model || ""),
      reasoning: "",
      content: "",
      status: "running",
      retries: prevRetries,
    });
  } else if (kind === "turn_retry" && spanId) {
    let turn = liveRun.turns.get(spanId);
    if (!turn) {
      turn = {
        span_id: spanId,
        parent_span_id: frame.parent_span_id || null,
        stage: String(frame.stage || "agent"),
        model: String(frame.model || ""),
        reasoning: "",
        content: "",
        status: "running",
        retries: [],
      };
      liveRun.turns.set(spanId, turn);
    }
    turn.reasoning = "";
    turn.content = "";
    if (frame.retry && typeof frame.retry === "object") {
      turn.retries = [...(turn.retries || []), frame.retry];
    }
  } else if ((kind === "reasoning_delta" || kind === "content_delta") && spanId) {
    let turn = liveRun.turns.get(spanId);
    if (!turn) {
      turn = {
        span_id: spanId,
        parent_span_id: frame.parent_span_id || null,
        stage: String(frame.stage || "agent"),
        model: "",
        reasoning: "",
        content: "",
        status: "running",
      };
      liveRun.turns.set(spanId, turn);
    }
    const piece = String(frame.delta || "");
    if (kind === "reasoning_delta") turn.reasoning += piece;
    else turn.content += piece;
  } else if (kind === "turn_end" && spanId) {
    let turn = liveRun.turns.get(spanId);
    if (frame.will_retry) {
      if (!turn) {
        turn = {
          span_id: spanId,
          parent_span_id: frame.parent_span_id || null,
          stage: String(frame.stage || "agent"),
          model: String(frame.model || ""),
          reasoning: "",
          content: "",
          status: "running",
          retries: [],
        };
        liveRun.turns.set(spanId, turn);
      }
      turn.reasoning = "";
      turn.content = "";
      turn.status = "running";
      if (frame.retry && typeof frame.retry === "object") {
        turn.retries = [...(turn.retries || []), frame.retry];
      }
    } else {
      if (turn) {
        turn.status = String(frame.status || "ok");
        if (frame.error_diagnostic) turn.error_diagnostic = frame.error_diagnostic;
      }
      needsRefresh = true;
      refreshShared();
    }
  } else if (kind === "tool_start" && spanId) {
    liveRun.tools.set(spanId, {
      span_id: spanId,
      tool: String(frame.tool || ""),
      detail: frame.detail ? String(frame.detail) : "",
      stage: String(frame.stage || "agent"),
      status: "running",
    });
  } else if (kind === "tool_end" && spanId) {
    const tool = liveRun.tools.get(spanId);
    if (tool) tool.status = String(frame.status || "ok");
    needsRefresh = true;
    refreshShared();
  }
  refreshLiveTraceDom();
}
function syncLiveTraceSubscription() {
  if (!events || events.readyState !== WebSocket.OPEN) return;
  const p = path();
  const targetThread = user && p.startsWith("thread/") ? p.slice(7) : null;
  if (subscribedLiveThread === targetThread) return;
  subscribedLiveThread = targetThread;
  try {
    events.send(
      JSON.stringify(
        targetThread
          ? { subscribe: "live_trace", thread_id: targetThread }
          : { unsubscribe: "live_trace" },
      ),
    );
  } catch {
    // Ignore transient send errors while closing.
  }
}
async function load() {
  const n = ++revision,
    p = path();
  if (!user) {
    draw();
    return;
  }
  syncLiveTraceSubscription();
  if ((p === "new" || p.startsWith("edit/")) && !user.admin) {
    location.replace("#agents");
    return;
  }
  clearTimeout(pluginTimer);
  if (p !== root.dataset.view) {
    $("#compose")?.remove();
    $("#thread-members")?.remove();
    $("#sb-panel")?.remove();
  }
  loading = true;
  try {
    const [aa, tt, cc, dd, trData, meter, connections, skills, pluginData, channelsData, obsData, memData, rolloutData] = await Promise.all([
      api("agents"),
      api("tasks"),
      api("tools"),
      readThread(p),
      readThreadTraces(p),
      p === "tasks" ? api("usage") : null,
      p === "connections" || p === "settings" ? api("mcp/servers") : [],
      /^(skills|agent|new|edit)(\/|$)/.test(p) ? api("skills") : [],
      p === "plugins" ? api("plugins") : null,
      p === "channels" ? api("channels") : null,
      p === "observability" ? api("observability") : null,
      p === "memory" ? ((memoryLoadSeq += 1), api("memory" + (memorySelectedAgentId ? "?agent_id=" + encodeURIComponent(memorySelectedAgentId) : ""))) : null,
      p.startsWith("agent/") ? api("agents/" + encodeURIComponent(p.slice(6)) + "/rollout").catch(() => null) : null,
      p === "observability" ? traceExplorer.refresh() : null,
    ]);
    const capturedMemSeq = memoryLoadSeq;
    if (n !== revision || p !== path() || !user) return;
    if (p === "evals") {
      await evalsController.refresh({ agents: aa, isAdmin: Boolean(user.admin) });
      if (n !== revision || p !== path() || !user) return;
    }
    const currentSandbox = await api("sandbox/profiles");
    if (n !== revision || p !== path() || !user) return;
    sandboxConfig = currentSandbox;
    skillReleases = skills;
    mcpServers = connections;
    if (pluginData) releases = pluginData.releases;
    if (channelsData) channelState = channelsData;
    if (obsData) observabilityState = obsData;
    if (p.startsWith("agent/")) agentRolloutState = rolloutData;
    if (memData && capturedMemSeq === memoryLoadSeq) {
      memoryState = memData;
      if (!memorySelectedAgentId && memData.selected_agent_id) {
        memorySelectedAgentId = memData.selected_agent_id;
      }
    }
    summary = meter;
    agents = aa;
    tasks = tt;
    catalog = cc;
    detail = dd;
    threadTraces = trData;
    pruneCompletedLiveRuns(dd);
    const targetRun = linkedRun();
    if (dd && trData?.runs.some(run => run.trace_id === targetRun))
      rememberTraceOpenState(dd.thread_id, "turn-trace-inspector", true);
    draw();
    refreshStagedFiles(p);
    if (dd && targetRun) {
      const targetDec = linkedDecision();
      const decEl = targetDec ? root.querySelector('[data-watchdog-decision="' + CSS.escape(targetDec) + '"]') : null;
      const card = decEl || $("[data-linked-run]");
      card?.focus({preventScroll:true});
      card?.scrollIntoView({block:"start"});
    }
  } finally {
    if (n === revision) {
      loading = false;
      refreshShared();
      refreshToolChoices();
    }
  }
}
root.addEventListener(
  "toggle",
  (e) => {
    if (!detail || path() !== "thread/" + detail.thread_id) return;
    if (
      e.target.id === "turn-trace-inspector" ||
      e.target.classList?.contains("trace-span-payload") ||
      e.target.classList?.contains("trace-error-raw")
    ) {
      rememberTraceOpenState(detail.thread_id, e.target.id, e.target.open);
    } else if (e.target.classList?.contains("trace-span-diagnostic")) {
      rememberTraceOpenState(detail.thread_id, e.target.id, e.target.open);
      rememberTraceOpenState(detail.thread_id, "closed:" + e.target.id, !e.target.open);
    }
  },
  true,
);
root.addEventListener("compositionstart", (e) => {
  if (e.target.matches("#composer, .child-reply input, .pending-question-reply input")) composing = true;
});
root.addEventListener("compositionend", () => {
  composing = false;
  refreshShared();
});
root.addEventListener("beforeinput", ({ target }) => {
  if (target.id !== "composer" || root.dataset.view !== path()) return;
  const list = getRouteMentions(path());
  if (list.length && target.selectionStart !== target.selectionEnd) {
    const remaining = list.filter((m) => !(target.selectionStart < m.end && target.selectionEnd > m.start));
    if (remaining.length !== list.length) {
      if (remaining.length) mentions.set(path(), remaining);
      else mentions.delete(path());
    }
  }
});
root.addEventListener("input", (e) => {
  if (evalsController.handleInput(e)) return;
  if (e.target.id === "trace-search") traceExplorer.input(e.target.value);
  if (e.target.id === "memory-editor-textarea" && root.dataset.view === "memory") {
    const scopeKey = memoryActiveScope + ":" + currentMemoryScopeId(memoryActiveScope);
    const activeFile = memorySelectedFile.get(scopeKey) || "AGENTS.md";
    memoryDrafts.set(scopeKey + ":" + activeFile, e.target.value);
    return;
  }
  if (e.target.id === "memory-search-input" && root.dataset.view === "memory") {
    memorySearchQuery = e.target.value;
    return;
  }
  if (e.target.id === "memory-new-file-name" && root.dataset.view === "memory") {
    memoryNewFileInput = e.target.value;
    return;
  }
  const taForm = e.target.closest("[data-tool-approval-form]");
  if (taForm && detail && root.dataset.view === path()) {
    const qid = taForm.dataset.questionId;
    const q = (detail.pending_questions || []).find((item) => item.question_id === qid);
    if (q) {
      const draftState = ensureToolApprovalDraft(detail.thread_id, q);
      if (e.target.dataset.taArgs !== undefined) {
        const idx = Number(e.target.dataset.taArgs);
        if (draftState.items[idx]) {
          draftState.items[idx].argsText = e.target.value;
          draftState.items[idx].jsonError = false;
          draftState.requestId = null;
          const errEl = taForm.querySelector('[data-ta-error="' + idx + '"]');
          if (errEl) errEl.hidden = true;
        }
      } else if (e.target.dataset.taRejectMsg !== undefined) {
        const idx = Number(e.target.dataset.taRejectMsg);
        if (draftState.items[idx]) {
          draftState.items[idx].message = e.target.value;
          draftState.requestId = null;
        }
      }
    }
  }
  if (e.target.matches(".pending-question-reply input") && root.dataset.view === path() && detail) {
    drafts.set(pendingQuestionKey(detail.thread_id, e.target.form.dataset.questionId), e.target.value);
  }
  if (e.target.matches(".child-reply input") && root.dataset.view === path()) {
    const card = e.target.closest("[data-child-thread]");
    const key = childQuestionKey({ thread_id: card.dataset.childThread, question_id: e.target.form.dataset.questionId });
    drafts.set(key, e.target.value);
  }
  if (e.target.id === "composer" && root.dataset.view === path()) {
    updateDraft(e.target);
    checkComposerFiles(path());
    suggestions();
  }
});
root.addEventListener("keydown", (e) => {
  if (e.isComposing || e.keyCode === 229) return;
  const menu = $("#suggestions");
  if (menu && !menu.hidden && (e.target.id === "composer" || menu.contains(e.target))) {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const option = e.target.closest("[data-mention]");
      const next = e.key === "ArrowDown"
        ? option?.nextElementSibling || menu.firstElementChild
        : option?.previousElementSibling || menu.lastElementChild;
      next.focus();
      return;
    }
    if (e.key === "Tab" && e.target.id === "composer" && menu.firstElementChild) {
      e.preventDefault();
      menu.firstElementChild.click();
      return;
    }
    if (e.key === "Escape") {
      e.preventDefault();
      menu.hidden = true;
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
  if (e.target.matches(".child-reply input, .pending-question-reply input") && e.key === "Enter") {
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
    if (event.target.closest("#compose") && event.dataTransfer?.types.includes("Files")) {
      event.preventDefault();
      if (type === "drop") stageComposerFiles(path(), event.dataTransfer.files);
      return;
    }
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
  if (e.target.closest("#trace-explorer")) return traceExplorer.handle(e);
  if (await evalsController.handleChange(e, { agents, isAdmin: Boolean(user?.admin) })) return;
  if (e.target.dataset.rolloutHistorySelect) {
    rolloutHistoryDrafts.set(e.target.dataset.rolloutHistorySelect, e.target.value);
    return;
  }
  if (e.target.dataset.rolloutAutoToggle) {
    const aid = e.target.dataset.rolloutAutoToggle;
    const nextVal = Boolean(e.target.checked);
    e.target.disabled = true;
    notice.hidden = true;
    try {
      agentRolloutState = await api("agents/" + encodeURIComponent(aid) + "/rollout", "PUT", {
        auto_rollback: nextVal,
      });
      await load();
    } catch (err) {
      e.target.checked = !nextVal;
      report(err);
    } finally {
      if (e.target.isConnected) e.target.disabled = false;
    }
    return;
  }
  if (e.target.matches("#definition [name=reasoning_enabled]")) {
    e.target.form.elements.reasoning_effort.disabled = !e.target.checked;
    return;
  }
  if (e.target.matches("#definition [name=image_model_connection]")) {
    syncCapabilityGroupState(e.target.form);
    return;
  }
  if (e.target.id === "turn-reasoning-effort") {
    reasoningEfforts.set(path(), e.target.value);
    return;
  }
  if (e.target.id === "turn-execution-mode") {
    const modeVal = e.target.value === "plan" ? "plan" : "act";
    if (modeVal === "plan") executionModes.set(path(), "plan");
    else executionModes.delete(path());
    e.target.dataset.mode = modeVal;
    return;
  }
  const taForm = e.target.closest("[data-tool-approval-form]");
  if (taForm && e.target.dataset.taChoice !== undefined && detail) {
    const qid = taForm.dataset.questionId;
    const q = (detail.pending_questions || []).find((item) => item.question_id === qid);
    if (q) {
      const draftState = ensureToolApprovalDraft(detail.thread_id, q);
      const idx = Number(e.target.dataset.taChoice);
      if (draftState.items[idx]) {
        const nextType = e.target.value;
        draftState.items[idx].type = nextType;
        draftState.requestId = null;
        const previewEl = taForm.querySelector('[data-ta-preview="' + idx + '"]');
        const editWrap = taForm.querySelector('[data-ta-edit-wrap="' + idx + '"]');
        const rejectInput = taForm.querySelector('[data-ta-reject-msg="' + idx + '"]');
        if (previewEl) previewEl.hidden = nextType === "edit";
        if (editWrap) editWrap.hidden = nextType !== "edit";
        if (rejectInput) rejectInput.hidden = nextType !== "reject";
      }
    }
    return;
  }
  const questionFiles = e.target.closest("[data-question-files]");
  if (questionFiles && e.target.type === "file") {
    await stageComposerFiles(questionFiles.dataset.questionFiles, e.target.files);
    return;
  }
  if (e.target.id === "composer-file-input") {
    await stageComposerFiles(path(), e.target.files);
    e.target.value = "";
    return;
  }
  if (e.target.matches('#definition input[name="capability_groups"], #definition [data-skill]')) {
    if (e.target.matches('input[name="capability_groups"]') && e.target.form?.querySelector("[data-legacy-system-grants]")) {
      e.target.form.dataset.partialTouched = "1";
    }
    syncCapabilityGroupState(e.target.form);
    return;
  }
  if (e.target.id === "plugin-wheel") {
    selectWheel(e.target, e.target.files);
    return;
  }
  if (e.target.id === "task-filter") {
    taskFilter = e.target.value;
    draw();
    return;
  }
  if (e.target.id === "memory-search-scope") {
    memorySearchScope = e.target.value;
    return;
  }
  if (e.target.id === "memory-agent-select") {
    const targetAgentId = e.target.value;
    memorySelectedAgentId = targetAgentId;
    const reqSeq = ++memoryLoadSeq;
    try {
      const nextState = await api("memory?agent_id=" + encodeURIComponent(targetAgentId));
      if (reqSeq !== memoryLoadSeq || memorySelectedAgentId !== targetAgentId || path() !== "memory") return;
      memoryState = nextState;
      draw();
    } catch (err) {
      if (reqSeq === memoryLoadSeq) report(err);
    }
    return;
  }
  if (!["locale", "settings-locale"].includes(e.target.id)) return;
  await switchWorkspaceLocale(e.target.value, e.target.id);
});
async function switchWorkspaceLocale(next, sourceId = "") {
  const form = $("#definition"),
    savedDef = form
      ? {
          policyOpen: Boolean(form.querySelector("details.panel")?.open),
          partialTouched: form.dataset.partialTouched === "1",
          fields: new Map(
            Array.from(form.elements)
              .filter((el) => el.name && el.type !== "checkbox")
              .map((el) => [el.name, el.value]),
          ),
          capGroups: new Set(
            Array.from(form.querySelectorAll('input[name="capability_groups"]:checked'), (el) => el.value),
          ),
          tools: new Set(
            Array.from(form.querySelectorAll('input[name="tools"]:checked'), (el) => el.value),
          ),
          booleans: new Map(
            Array.from(
              form.querySelectorAll(
                'input[type="checkbox"][name]:not([name="capability_groups"]):not([name="tools"])',
              ),
              (el) => [el.name, el.checked],
            ),
          ),
          skills: new Map(
            Array.from(form.querySelectorAll(".skill-choice"), (row) => [
              row.dataset.skillName || "",
              {
                checked: Boolean(row.querySelector("[data-skill]")?.checked),
                releaseId: row.querySelector("select")?.value || "",
              },
            ]),
          ),
        }
      : null;
  const modelForms = new Map([...root.querySelectorAll("form.model-connection")].map(el => [el.dataset.id, el]));
  try {
    if (user) await api("preferences", "POST", { locale: next });
    else explicit = true;
    locale = next;
    localStorage.setItem("workspace-language", locale);
    if ($("aside")) $("aside").hidden = true;
    if ($(".frame")?.dataset.phonePanel === "menu") setPhonePanel("");
    draw();
    // Keep unsaved connection fields only in the form across the language redraw.
    for (const nextForm of root.querySelectorAll("form.model-connection")) {
      const previous = modelForms.get(nextForm.dataset.id);
      if (!previous) continue;
      nextForm.closest("details").open = previous.closest("details").open;
      nextForm.querySelector("details").open = previous.querySelector("details").open;
      for (const field of nextForm.querySelectorAll("[name]")) {
        const old = previous.elements.namedItem(field.name);
        if (!old) continue;
        if (field.type === "checkbox") field.checked = old.checked;
        else field.value = old.value;
      }
      syncModelConnectionForm(nextForm, { prefillUrl: false });
    }
    const nextDef = $("#definition");
    if (savedDef && nextDef) {
      const policyPanel = nextDef.querySelector("details.panel");
      if (policyPanel) policyPanel.open = savedDef.policyOpen;
      if (savedDef.partialTouched) nextDef.dataset.partialTouched = "1";
      for (const el of nextDef.elements) {
        if (el.type === "checkbox") {
          if (el.name === "capability_groups") el.checked = savedDef.capGroups.has(el.value);
          else if (el.name === "tools") el.checked = savedDef.tools.has(el.value);
          else if (el.name && savedDef.booleans.has(el.name)) el.checked = savedDef.booleans.get(el.name);
        } else if (el.name && savedDef.fields.has(el.name)) {
          el.value = savedDef.fields.get(el.name);
        }
      }
      if (nextDef.elements.reasoning_effort && nextDef.elements.reasoning_enabled) {
        nextDef.elements.reasoning_effort.disabled = !nextDef.elements.reasoning_enabled.checked;
      }
      for (const row of nextDef.querySelectorAll(".skill-choice")) {
        const prevSkill = savedDef.skills.get(row.dataset.skillName || "");
        if (!prevSkill) continue;
        const box = row.querySelector("[data-skill]");
        const sel = row.querySelector("select");
        if (box) box.checked = prevSkill.checked;
        if (sel && prevSkill.releaseId) sel.value = prevSkill.releaseId;
      }
      syncCapabilityGroupState(nextDef);
    }
    if (sourceId === "zoom-locale" && zoomDialog?.open) {
      zoomDialog.querySelector("#zoom-locale")?.focus({ preventScroll: true });
    }
  } catch (err) {
    report(err);
  }
}
root.addEventListener("click", async (e) => {
  if (e.target.closest("#trace-explorer")) return traceExplorer.handle(e);
  if (await evalsController.handleClick(e, { agents, isAdmin: Boolean(user?.admin) })) return;
  const applyApprovalBtn = e.target.closest("[data-apply-external-writes-approval]");
  if (applyApprovalBtn) {
    const defForm = applyApprovalBtn.closest("form");
    if (defForm?.elements.approval_policy) {
      defForm.elements.approval_policy.value = "external_writes";
      syncApprovalWriteWarning(defForm);
    }
    return;
  }
  const harvestThreadBtn = e.target.closest("[data-harvest-thread]");
  if (harvestThreadBtn && user?.admin) {
    harvestThreadBtn.disabled = true;
    notice.hidden = true;
    try {
      await evalsController.harvestTarget({ thread_id: harvestThreadBtn.dataset.harvestThread });
      location.hash = "evals";
    } catch (err) {
      report(err);
    } finally {
      if (harvestThreadBtn.isConnected) harvestThreadBtn.disabled = false;
    }
    return;
  }
  const rolloutSetBtn = e.target.closest("[data-rollout-set]");
  if (rolloutSetBtn && user?.admin) {
    const aid = rolloutSetBtn.dataset.agentId;
    const cmd = rolloutSetBtn.dataset.rolloutSet;
    rolloutSetBtn.disabled = true;
    notice.hidden = true;
    try {
      const payload =
        cmd === "pause"
          ? { action: "pause" }
          : cmd === "promote"
            ? { action: "promote" }
            : { action: "set_canary", canary_percent: Number(cmd.split(":")[1] || 0) };
      agentRolloutState = await api("agents/" + encodeURIComponent(aid) + "/rollout", "PUT", payload);
      evalsController.invalidateAgentCache(aid);
      await load();
    } catch (err) {
      report(err);
    } finally {
      if (rolloutSetBtn.isConnected) rolloutSetBtn.disabled = false;
    }
    return;
  }
  const rolloutSwitchBtn = e.target.closest("[data-rollout-switch-stable]");
  if (rolloutSwitchBtn && user?.admin) {
    const aid = rolloutSwitchBtn.dataset.rolloutSwitchStable;
    const selEl = $("#rollout-history-select");
    const targetVer = Number(selEl?.value || rolloutHistoryDrafts.get(aid) || 0);
    if (!targetVer) return;
    rolloutSwitchBtn.disabled = true;
    notice.hidden = true;
    try {
      agentRolloutState = await api("agents/" + encodeURIComponent(aid) + "/rollout", "PUT", {
        action: "rollback",
        stable_version: targetVer,
      });
      evalsController.invalidateAgentCache(aid);
      await load();
    } catch (err) {
      report(err);
    } finally {
      if (rolloutSwitchBtn.isConnected) rolloutSwitchBtn.disabled = false;
    }
    return;
  }
  const memTab = e.target.closest("[data-memory-scope-tab]");
  if (memTab && path() === "memory") {
    memoryActiveScope = memTab.dataset.memoryScopeTab;
    draw();
    return;
  }
  const memFileBtn = e.target.closest("[data-memory-select-file]");
  if (memFileBtn && path() === "memory") {
    const scopeKey = memoryActiveScope + ":" + currentMemoryScopeId(memoryActiveScope);
    memorySelectedFile.set(scopeKey, memFileBtn.dataset.memorySelectFile);
    draw();
    return;
  }
  const memDeleteBtn = e.target.closest("[data-memory-delete-file]");
  if (memDeleteBtn && path() === "memory") {
    if (pending) return;
    const fname = memDeleteBtn.dataset.memoryDeleteFile;
    const scopeId = currentMemoryScopeId(memoryActiveScope);
    const scopeKey = memoryActiveScope + ":" + scopeId;
    const savedFiles = Array.isArray(memoryState?.files?.[memoryActiveScope]) ? memoryState.files[memoryActiveScope] : [];
    const onServer = savedFiles.some((f) => f.file_name === fname);
    pending = true;
    memDeleteBtn.disabled = true;
    notice.hidden = true;
    try {
      if (onServer) {
        await api(
          "memory/file?scope=" + encodeURIComponent(memoryActiveScope) +
          "&file_name=" + encodeURIComponent(fname) +
          (memoryActiveScope === "agent" ? "&agent_id=" + encodeURIComponent(scopeId) : ""),
          "DELETE",
        );
      }
      memoryDrafts.delete(scopeKey + ":" + fname);
      memoryCustomFiles.get(scopeKey)?.delete(fname);
      memorySelectedFile.set(scopeKey, "AGENTS.md");
      if (onServer) {
        const reqSeq = ++memoryLoadSeq;
        const refreshed = await api("memory" + (memorySelectedAgentId ? "?agent_id=" + encodeURIComponent(memorySelectedAgentId) : ""));
        if (reqSeq === memoryLoadSeq) memoryState = refreshed;
      }
      draw();
    } catch (err) {
      report(err);
    } finally {
      pending = false;
      if (memDeleteBtn.isConnected) memDeleteBtn.disabled = false;
    }
    return;
  }
  const memClearBtn = e.target.closest("[data-memory-clear-scope]");
  if (memClearBtn && path() === "memory") {
    if (pending) return;
    const sc = memClearBtn.dataset.memoryClearScope;
    if (!window.confirm(t("memoryClearConfirm"))) return;
    const scopeId = currentMemoryScopeId(sc);
    const scopeKey = sc + ":" + scopeId;
    pending = true;
    memClearBtn.disabled = true;
    notice.hidden = true;
    try {
      await api(
        "memory/clear?scope=" + encodeURIComponent(sc) +
        (sc === "agent" ? "&agent_id=" + encodeURIComponent(scopeId) : ""),
        "DELETE",
      );
      for (const k of [...memoryDrafts.keys()]) {
        if (k.startsWith(scopeKey + ":")) memoryDrafts.delete(k);
      }
      memoryCustomFiles.delete(scopeKey);
      memorySelectedFile.set(scopeKey, "AGENTS.md");
      const reqSeq = ++memoryLoadSeq;
      const refreshed = await api("memory" + (memorySelectedAgentId ? "?agent_id=" + encodeURIComponent(memorySelectedAgentId) : ""));
      if (reqSeq === memoryLoadSeq) memoryState = refreshed;
      draw();
    } catch (err) {
      report(err);
    } finally {
      pending = false;
      if (memClearBtn.isConnected) memClearBtn.disabled = false;
    }
    return;
  }
  if (e.target.closest("#attach-file-btn")) {
    $("#composer-file-input")?.click();
    return;
  }
  const removeAttach = e.target.closest("[data-attach-remove]");
  if (removeAttach) {
    await removeComposerAttachment(removeAttach.closest("[data-question-files]")?.dataset.questionFiles || path(), removeAttach.dataset.attachRemove);
    return;
  }
  const retryAttach = e.target.closest("[data-attach-retry]");
  if (retryAttach) {
    await retryComposerAttachment(retryAttach.closest("[data-question-files]")?.dataset.questionFiles || path(), retryAttach.dataset.attachRetry);
    return;
  }
  const zoomBtn = e.target.closest("[data-zoom-export]");
  if (zoomBtn && detail && path() === "thread/" + detail.thread_id) {
    const exp = (detail.exports || []).find((item) => item.id === zoomBtn.dataset.zoomExport);
    if (exp) openImageZoomModal(detail.thread_id, exp);
    return;
  }
  const approvePlanBtn = e.target.closest("[data-approve-plan]");
  if (approvePlanBtn && detail && path() === "thread/" + detail.thread_id) {
    const msgSeq = approvePlanBtn.dataset.approvePlan;
    const cacheKey = detail.thread_id + ":" + msgSeq;
    const reqId = planApproveRequests.get(cacheKey) || crypto.randomUUID();
    planApproveRequests.set(cacheKey, reqId);
    executionModes.delete("thread/" + detail.thread_id);
    approvePlanBtn.disabled = true;
    notice.hidden = true;
    try {
      const effortSelect = $("#turn-reasoning-effort");
      const payload = {
        text: t("approvedExecutePlanPrompt"),
        request_id: reqId,
        execution_mode: "act",
      };
      if (effortSelect?.value) payload.reasoning_effort = effortSelect.value;
      await api("threads/" + encodeURIComponent(detail.thread_id) + "/messages", "POST", payload);
      planApproveRequests.delete(cacheKey);
      await load();
    } catch (err) {
      if (err.status >= 400 && err.status < 500 && err.status !== 408) {
        planApproveRequests.delete(cacheKey);
      }
      report(err);
    } finally {
      if (approvePlanBtn.isConnected) approvePlanBtn.disabled = false;
    }
    return;
  }
  const renameBtn = e.target.closest("[data-rename-decision]");
  if (renameBtn && detail && path() === "thread/" + detail.thread_id) {
    const qId = renameBtn.dataset.questionId;
    const dec = renameBtn.dataset.renameDecision;
    const cacheKey = detail.thread_id + ":" + qId + ":" + dec;
    const reqId = renameSubmissions.get(cacheKey) || crypto.randomUUID();
    renameSubmissions.set(cacheKey, reqId);
    renameBtn.disabled = true;
    notice.hidden = true;
    try {
      const effortSelect = $("#turn-reasoning-effort");
      const payload = { question_id: qId, decision: dec, request_id: reqId };
      if (effortSelect?.value) payload.reasoning_effort = effortSelect.value;
      await api("threads/" + encodeURIComponent(detail.thread_id) + "/rename-confirmation", "POST", payload);
      renameSubmissions.delete(cacheKey);
      await load();
    } catch (err) {
      if (err.status >= 400 && err.status < 500 && err.status !== 408) {
        renameSubmissions.delete(cacheKey);
      }
      report(err);
    } finally {
      if (renameBtn.isConnected) renameBtn.disabled = false;
    }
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
    suggestions();
    return;
  }
  const pickAgentBtn = e.target.closest("[data-pick-agent]");
  if (pickAgentBtn) {
    const route = path();
    const aid = pickAgentBtn.dataset.pickAgent;
    let set = selectedTaskAgents.get(route);
    if (!set) {
      set = new Set();
      selectedTaskAgents.set(route, set);
    }
    if (set.has(aid)) set.delete(aid);
    else set.add(aid);
    if (!set.size) selectedTaskAgents.delete(route);
    pickAgentBtn.classList.toggle("is-selected", set.has(aid));
    pickAgentBtn.setAttribute("aria-pressed", String(set.has(aid)));
    checkComposerFiles(route, true);
    syncReasoningPicker();
    return;
  }
  const removeAgentBtn = e.target.closest("[data-remove-agent]");
  if (removeAgentBtn && detail && path() === "thread/" + detail.thread_id) {
    const aid = removeAgentBtn.dataset.removeAgent;
    removeAgentBtn.disabled = true;
    notice.hidden = true;
    try {
      await api(
        "threads/" + encodeURIComponent(detail.thread_id) + "/agents/" + encodeURIComponent(aid),
        "DELETE",
      );
      await load();
    } catch (err) {
      report(err);
    } finally {
      if (removeAgentBtn.isConnected) removeAgentBtn.disabled = false;
    }
    return;
  }
  const item = e.target.closest("[data-mention]");
  if (item) {
    const route = path();
    const cands = mentionCandidates(route);
    const agent = cands.find((a) => a.id === item.dataset.mention);
    if (!agent) return;
    const end = input.selectionStart;
    const start = input.value.lastIndexOf("@", end - 1);
    const token = "@" + (agent.handle || agent.name);
    const replacement = token + " ";
    const delta = replacement.length - (end - start);
    input.setRangeText(replacement, start, end, "end");
    const existing = getRouteMentions(route).map((c) => ({ ...c })).filter((c) => {
      if (c.end <= start) return true;
      if (c.start >= end) {
        c.start += delta;
        c.end += delta;
        return true;
      }
      return false;
    });
    existing.push({
      agent_id: agent.id,
      name: agent.name,
      handle: agent.handle || null,
      text: token,
      start,
      end: start + token.length,
    });
    existing.sort((a, b) => a.start - b.start);
    mentions.set(route, existing);
    input.focus();
    drafts.set(route, input.value);
    checkComposerFiles(route);
    syncReasoningPicker();
    suggestions();
    return;
  }
  const openFailedTrace = e.target.closest("[data-open-failed-trace]");
  if (openFailedTrace) {
    const runId = openFailedTrace.dataset.openFailedTrace;
    const inspectorEl = $("#turn-trace-inspector");
    if (inspectorEl) {
      inspectorEl.open = true;
      if (detail) rememberTraceOpenState(detail.thread_id, "turn-trace-inspector", true);
      const runCard = runId
        ? inspectorEl.querySelector('[data-trace-run="' + CSS.escape(runId) + '"]')
        : null;
      const scopeEl = runCard || inspectorEl;
      const diagDetails = [
        ...scopeEl.querySelectorAll("details.trace-span-diagnostic"),
        ...scopeEl.querySelectorAll('.trace-span-row:not([data-span-op="invoke_agent"]) details.trace-span-diagnostic'),
      ];
      const targetDiag =
        diagDetails.findLast((el) => el.querySelector("[data-error-diagnostic]")) ||
        diagDetails.at(-1) ||
        null;
      if (targetDiag) {
        targetDiag.open = true;
        if (detail && targetDiag.id) {
          rememberTraceOpenState(detail.thread_id, targetDiag.id, true);
          rememberTraceOpenState(detail.thread_id, "closed:" + targetDiag.id, false);
        }
        targetDiag.scrollIntoView({ block: "center" });
        targetDiag.querySelector("summary")?.focus({ preventScroll: true });
      } else {
        (runCard || inspectorEl).scrollIntoView({ block: "start" });
      }
    }
    return;
  }
  const jumpSpan = e.target.closest("[data-jump-span]");
  if (jumpSpan) {
    const spanId = jumpSpan.dataset.jumpSpan;
    const inspectorEl = $("#turn-trace-inspector");
    if (inspectorEl && spanId) {
      inspectorEl.open = true;
      if (detail) rememberTraceOpenState(detail.thread_id, "turn-trace-inspector", true);
      const spanRow = inspectorEl.querySelector('[data-span-id="' + CSS.escape(spanId) + '"]');
      if (spanRow) {
        const diagEl = spanRow.querySelector("details.trace-span-diagnostic");
        if (diagEl) {
          diagEl.open = true;
          if (detail && diagEl.id) {
            rememberTraceOpenState(detail.thread_id, diagEl.id, true);
            rememberTraceOpenState(detail.thread_id, "closed:" + diagEl.id, false);
          }
        }
        spanRow.scrollIntoView({ block: "center" });
        (diagEl?.querySelector("summary") || spanRow).focus?.({ preventScroll: true });
      }
    }
    return;
  }
  if (e.target.closest("#jump-trace")) {
    const inspectorEl = $("#turn-trace-inspector");
    if (inspectorEl) {
      inspectorEl.open = true;
      if (detail) rememberTraceOpenState(detail.thread_id, "turn-trace-inspector", true);
      inspectorEl.querySelector("summary").focus({ preventScroll: true });
      inspectorEl.scrollIntoView();
    }
    return;
  }
  if (e.target.closest("#jump-log")) {
    const log = $("#execution-log");
    log.open = true;
    log.querySelector("summary").focus({ preventScroll: true });
    log.scrollIntoView();
    return;
  }
  const supToggle = e.target.closest("[data-toggle-superseded]");
  if (supToggle) {
    const runId = supToggle.dataset.toggleSuperseded;
    if (showSupersededRuns.has(runId)) showSupersededRuns.delete(runId);
    else showSupersededRuns.add(runId);
    draw();
    return;
  }
  const refreshObs = e.target.closest("[data-refresh-observability]");
  if (refreshObs && path() === "observability") {
    refreshObs.disabled = true;
    try {
      await load();
    } catch (err) {
      report(err);
    } finally {
      if (refreshObs.isConnected) refreshObs.disabled = false;
    }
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
  const rerunBtn = e.target.closest("[data-rerun-task]");
  if (rerunBtn && detail) {
    const taskId = rerunBtn.dataset.rerunTask;
    const rerunAgentId = rerunBtn.dataset.rerunAgent || "";
    const reqKey = rerunAgentId ? taskId + ":" + rerunAgentId : taskId;
    rerunBtn.disabled = true;
    notice.hidden = true;
    let reqId = rerunRequests.get(reqKey);
    if (!reqId) {
      reqId = crypto.randomUUID();
      rerunRequests.set(reqKey, reqId);
    }
    try {
      const payload = { request_id: reqId };
      if (rerunAgentId) payload.agent_id = rerunAgentId;
      await api("tasks/" + encodeURIComponent(taskId) + "/rerun", "POST", payload);
      rerunRequests.delete(reqKey);
      await load();
    } catch (err) {
      if (err.status >= 400 && err.status < 500 && err.status !== 408) {
        rerunRequests.delete(reqKey);
        await load();
      }
      report(err);
    } finally {
      if (rerunBtn.isConnected) rerunBtn.disabled = false;
    }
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
        sessionStorage.setItem(
          "mcp_oauth_return",
          context.thread ? "/#thread/" + encodeURIComponent(context.thread) : "/#settings",
        );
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
  const editServerBtn = e.target.closest("[data-edit-server]");
  if (editServerBtn) {
    const srv = mcpServers.find(s => s.id === editServerBtn.dataset.editServer);
    const form = $("#register-mcp"), toggle = $("[data-add-server]");
    if (srv && form) {
      form.reset();
      form.dataset.editId = srv.id;
      form.dataset.origAuth = srv.auth;
      form.dataset.origUrl = srv.url;
      form.elements.name.value = srv.name || "";
      form.elements.url.value = srv.url || "";
      form.elements.auth.value = srv.auth || "anonymous";
      form.elements.github.checked = Boolean(srv.github);
      if (form.elements.client_id) form.elements.client_id.value = srv.client_id || "";
      if (form.elements.issuer) form.elements.issuer.value = srv.issuer || "";
      if (form.elements.scope) form.elements.scope.value = srv.scope || "";
      if (form.elements.callback) form.elements.callback.value = srv.callback || (location.origin + "/api/mcp/callback");
      const heading = form.querySelector("[data-mcp-form-title]");
      const submitBtn = form.querySelector("[data-mcp-submit]");
      if (heading) heading.textContent = t("editServer");
      if (submitBtn) submitBtn.innerHTML = icon("check") + t("save");
      form.hidden = false;
      toggle?.setAttribute("aria-expanded", "true");
      form.elements.auth.dispatchEvent(new Event("change", { bubbles: true }));
      form.elements.name.focus();
    }
    return;
  }
  const deleteServerBtn = e.target.closest("[data-delete-server]");
  if (deleteServerBtn) {
    const id = deleteServerBtn.dataset.deleteServer;
    if (!window.confirm(t("confirmDeleteServer"))) return;
    deleteServerBtn.disabled = true;
    try {
      await api("mcp/servers/" + encodeURIComponent(id), "DELETE");
      await load();
    } catch (err) { report(err); } finally { deleteServerBtn.disabled = false; }
    return;
  }
  if (e.target.closest("[data-add-server],[data-cancel-server]")) {
    const form = $("#register-mcp"), toggle = $("[data-add-server]");
    const openingNew = e.target.closest("[data-add-server]") && (form.hidden || form.dataset.editId);
    form.hidden = !openingNew;
    toggle.setAttribute("aria-expanded", String(!form.hidden));
    form.reset();
    form.dataset.editId = "";
    form.dataset.origAuth = "";
    form.dataset.origUrl = "";
    const heading = form.querySelector("[data-mcp-form-title]");
    const submitBtn = form.querySelector("[data-mcp-submit]");
    if (heading) heading.textContent = t("registerServer");
    if (submitBtn) submitBtn.innerHTML = icon("check") + t("registerServer");
    form.elements.auth.dispatchEvent(new Event("change", { bubbles: true }));
    if (form.hidden) toggle.focus();
    else form.elements.name.focus();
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
  const addOrCancelChannel = e.target.closest("[data-add-channel],[data-cancel-channel]");
  if (addOrCancelChannel) {
    const form = $("#channel-form"), toggle = $("[data-add-channel]");
    const openingNew = e.target.closest("[data-add-channel]") && (form.hidden || form.dataset.editId);
    form.hidden = !openingNew;
    toggle?.setAttribute("aria-expanded", String(!form.hidden));
    form.reset();
    form.dataset.editId = "";
    const heading = form.querySelector("[data-channel-form-title]");
    const submitBtn = form.querySelector("[data-channel-submit]");
    const tokenLabel = form.querySelector("[data-channel-token-label]");
    if (heading) heading.textContent = t("addChannel");
    if (submitBtn) submitBtn.innerHTML = icon("check") + t("addChannel");
    if (tokenLabel) tokenLabel.textContent = t("channelPat");
    if (form.elements.token) form.elements.token.required = true;
    if (form.hidden) toggle?.focus();
    else form.elements.name.focus();
    return;
  }
  const editChannelBtn = e.target.closest("[data-edit-channel]");
  if (editChannelBtn) {
    const ch = (channelState.channels || []).find((x) => x.id === editChannelBtn.dataset.editChannel);
    const form = $("#channel-form"), toggle = $("[data-add-channel]");
    if (ch && form) {
      form.reset();
      form.dataset.editId = ch.id;
      form.elements.name.value = ch.name || "";
      form.elements.provider.value = ch.provider || "github";
      form.elements.agent_id.value = ch.agent_id || "";
      form.elements.trigger_handle.value = ch.trigger_handle || "agent";
      form.elements.interval_seconds.value = String(ch.interval_seconds || 60);
      form.elements.repositories.value = (ch.repositories || []).join("\n");
      form.elements.ev_pr_mention.checked = (ch.events || []).includes("pr_mention");
      form.elements.ev_issue_mention.checked = (ch.events || []).includes("issue_mention");
      form.elements.enabled.checked = Boolean(ch.enabled);
      form.elements.token.required = false;
      const heading = form.querySelector("[data-channel-form-title]");
      const submitBtn = form.querySelector("[data-channel-submit]");
      const tokenLabel = form.querySelector("[data-channel-token-label]");
      if (heading) heading.textContent = t("editChannel");
      if (submitBtn) submitBtn.innerHTML = icon("check") + t("save");
      if (tokenLabel) tokenLabel.textContent = t("replaceChannelPat");
      form.hidden = false;
      toggle?.setAttribute("aria-expanded", "true");
      form.elements.name.focus();
    }
    return;
  }
  const toggleChannelBtn = e.target.closest("[data-toggle-channel]");
  if (toggleChannelBtn) {
    const ch = (channelState.channels || []).find((x) => x.id === toggleChannelBtn.dataset.toggleChannel);
    if (!ch) return;
    toggleChannelBtn.disabled = true;
    try {
      await api("channels/" + encodeURIComponent(ch.id), "PUT", {
        provider: ch.provider,
        name: ch.name,
        agent_id: ch.agent_id,
        trigger_handle: ch.trigger_handle,
        events: ch.events,
        repositories: ch.repositories,
        interval_seconds: ch.interval_seconds,
        enabled: !ch.enabled,
      });
      await load();
    } catch (err) { report(err); } finally { toggleChannelBtn.disabled = false; }
    return;
  }
  const deleteChannelBtn = e.target.closest("[data-delete-channel]");
  if (deleteChannelBtn) {
    const id = deleteChannelBtn.dataset.deleteChannel;
    if (!window.confirm(t("confirmDeleteChannel"))) return;
    deleteChannelBtn.disabled = true;
    try {
      await api("channels/" + encodeURIComponent(id), "DELETE");
      await load();
    } catch (err) { report(err); } finally { deleteChannelBtn.disabled = false; }
    return;
  }
  if (e.target.closest("#logout, #settings-logout")) {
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
zoomDialog.addEventListener("click", (e) => {
  if (e.target === zoomDialog || e.target.closest("#image-zoom-close")) {
    closeImageZoomModal({ restoreFocus: true });
  }
});
zoomDialog.addEventListener("change", async (e) => {
  if (e.target.id === "zoom-locale") {
    await switchWorkspaceLocale(e.target.value, "zoom-locale");
  }
});
zoomDialog.addEventListener("cancel", (e) => {
  e.preventDefault();
  closeImageZoomModal({ restoreFocus: true });
});
zoomDialog.addEventListener("close", () => {
  if (zoomDialog.open) return;
  const prev = activeZoomExport;
  activeZoomExport = null;
  zoomDialog.replaceChildren();
  if (prev && path() === "thread/" + prev.threadId) {
    $('[data-zoom-export="' + CSS.escape(prev.id) + '"]')?.focus({ preventScroll: true });
  }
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
function syncModelConnectionForm(form, { prefillUrl = false } = {}) {
  if (!form) return;
  const rawKind = form.elements.kind?.value;
  const kind = ["image", "decision", "embedding"].includes(rawKind) ? rawKind : "chat";
  const isImage = kind === "image";
  const isDecision = kind === "decision";
  const isEmbedding = kind === "embedding";
  const locksGemini = isImage || isDecision;
  const noContext = locksGemini || isEmbedding;
  const noMedia = isDecision || isEmbedding;
  const protoSelect = form.elements.protocol;
  if (protoSelect) {
    for (const opt of protoSelect.options) {
      opt.disabled = (locksGemini && opt.value !== "gemini") || (isEmbedding && opt.value === "anthropic");
    }
    if (locksGemini && protoSelect.value !== "gemini") {
      protoSelect.value = "gemini";
    } else if (isEmbedding && protoSelect.value === "anthropic") {
      protoSelect.value = "openai";
    }
  }
  const kindNote = form.querySelector("[data-image-kind-note]");
  if (kindNote) kindNote.hidden = !isImage;
  const decKindNote = form.querySelector("[data-decision-kind-note]");
  if (decKindNote) decKindNote.hidden = !isDecision;
  const embKindNote = form.querySelector("[data-embedding-kind-note]");
  if (embKindNote) embKindNote.hidden = !isEmbedding;
  const mediaFieldset = form.querySelector("[data-media-fieldset]");
  if (mediaFieldset) mediaFieldset.hidden = noMedia;
  for (const mediaBox of form.querySelectorAll("[name=input_media]")) {
    mediaBox.disabled = noMedia;
    if (noMedia) mediaBox.checked = false;
  }
  const imgMediaNote = form.querySelector("[data-image-media-note]");
  if (imgMediaNote) imgMediaNote.hidden = !isImage;
  const pdfRow = form.querySelector("[data-pdf-media-row]");
  if (pdfRow) pdfRow.hidden = noContext;
  if (form.elements.pdf_mode) {
    form.elements.pdf_mode.disabled = noContext;
    if (noContext) form.elements.pdf_mode.value = "";
  }
  const ctxRow = form.querySelector("[data-context-window-row]");
  if (ctxRow) ctxRow.hidden = noContext;
  if (form.elements.context_window) form.elements.context_window.disabled = locksGemini || isEmbedding;
  const defRow = form.querySelector("[data-default-model-row]");
  if (defRow) defRow.hidden = isImage;
  const defLabel = form.querySelector("[data-default-model-label]");
  if (defLabel) {
    defLabel.textContent = t(
      isDecision ? "defaultDecisionModel" : isEmbedding ? "defaultEmbeddingModel" : "defaultModel",
    );
  }
  if (form.elements.default) {
    form.elements.default.disabled = isImage;
    if (isImage) form.elements.default.checked = false;
  }
  const proto = protoSelect?.value || "openai";
  const autoPrefilledNonChatModels = [
    "gemini-decision-2",
    "gemini-embedding-001",
    "text-embedding-3-small",
  ];
  if (prefillUrl && form.elements.model) {
    const curModel = form.elements.model.value.trim();
    const isUnsavedAuto = !form.dataset.id && autoPrefilledNonChatModels.includes(curModel);
    if (isDecision) {
      if (!curModel || isUnsavedAuto) {
        form.elements.model.value = "gemini-decision-2";
      }
    } else if (isEmbedding) {
      if (!curModel || isUnsavedAuto) {
        form.elements.model.value = proto === "gemini" ? "gemini-embedding-001" : "text-embedding-3-small";
      }
    } else if (isUnsavedAuto) {
      form.elements.model.value = "";
    }
  }
  const urlInput = form.elements.base_url;
  const canonicalUrl = PROTOCOL_DEFAULTS[proto] || PROTOCOL_DEFAULTS.openai;
  if (urlInput) {
    const cur = urlInput.value.trim();
    if (prefillUrl && (!cur || Object.values(PROTOCOL_DEFAULTS).includes(cur))) {
      urlInput.value = canonicalUrl;
    }
    urlInput.placeholder = canonicalUrl;
  }
  const hintEl = form.querySelector("[data-protocol-url-hint]");
  if (hintEl) hintEl.textContent = t(PROTOCOL_HINT_KEYS[proto] || "protocolUrlHintOpenai");
  if (form.dataset.configured === "1") {
    const sameEndpoint =
      kind === (form.dataset.origKind || "chat") &&
      proto === (form.dataset.origProtocol || "openai") &&
      (urlInput?.value.trim() || "") === (form.dataset.origUrl || "");
    const keyLbl = form.querySelector("[data-api-key-label]");
    if (keyLbl) keyLbl.textContent = t(sameEndpoint ? "replaceModelKey" : "replaceKeyOnEndpointChange");
  }
}
root.addEventListener("input", (e) => {
  if (e.target.matches(".model-connection [name=base_url]")) {
    syncModelConnectionForm(e.target.form, { prefillUrl: false });
  }
});
root.addEventListener("change", (e) => {
  if (e.target.matches('#definition [name="approval_policy"], #definition input[name="tools"]')) {
    syncApprovalWriteWarning(e.target.form);
    return;
  }
  if (e.target.matches(".model-connection [name=kind]")) {
    syncModelConnectionForm(e.target.form, { prefillUrl: true });
    return;
  }
  if (e.target.matches(".model-connection [name=protocol]")) {
    syncModelConnectionForm(e.target.form, { prefillUrl: true });
    return;
  }
  if (e.target.matches(".model-connection [name=base_url]")) {
    syncModelConnectionForm(e.target.form, { prefillUrl: false });
    return;
  }
  if (e.target.matches("#register-mcp [name=auth], #register-mcp [name=url]")) {
    const form = e.target.form;
    const auth = form.elements.auth.value;
    const oauthFields = form.querySelector("[data-oauth]");
    oauthFields.disabled = oauthFields.hidden = auth !== "oauth";
    const sharedFields = form.querySelector("[data-shared-token]");
    if (sharedFields) {
      const isShared = auth === "workspace_bearer";
      sharedFields.disabled = sharedFields.hidden = !isShared;
      const keepExisting = Boolean(
        form.dataset.editId &&
        form.dataset.origAuth === "workspace_bearer" &&
        form.elements.url.value === form.dataset.origUrl,
      );
      form.elements.shared_token.required = isShared && !keepExisting;
      const lbl = form.querySelector("[data-shared-token-label]");
      if (lbl) lbl.textContent = t(keepExisting ? "replaceSharedToken" : "sharedToken");
    }
  }
});
root.addEventListener("change", e => {
  if (e.target.id === "skill-zip") {
    $("#skill-preview").replaceChildren();
    $("#skill-filename").textContent = e.target.files[0]?.name || t("dropSkill");
  }
});
const pendingQuestionRepliesInFlight = new Set();
async function answerPendingQuestion(form, choice) {
  const p = path();
  if (root.dataset.view !== p || !form.isConnected || !detail) return;
  const qid = form.dataset.questionId;
  const text = choice || form.elements.answer.value.trim();
  const key = pendingQuestionKey(detail.thread_id, qid);
  if (!text || pendingQuestionRepliesInFlight.has(key)) return;
  const files = composerAttachments.get(key) || [];
  if (files.some(f => f.status !== "ready" || !f.uploadId)) return;
  const attachmentIds = files.map(f => f.uploadId);
  let submission = submissions.get(key);
  if (!submission || submission.body.text !== text ||
      (submission.body.attachment_ids || []).join(",") !== attachmentIds.join(",")) {
    submission = {
      body: { text, question_id: qid, request_id: crypto.randomUUID(),
        ...(attachmentIds.length ? { attachment_ids: attachmentIds } : {}) },
      attachments: files.map(({ uploadId, name, size }) => ({ uploadId, name, size })),
    };
    submissions.set(key, submission);
    saveSubmissions();
  }
  notice.hidden = true;
  pendingQuestionRepliesInFlight.add(key);
  try {
    await api("threads/" + encodeURIComponent(detail.thread_id) + "/messages", "POST", submission.body);
    if (!user || submissions.get(key) !== submission) return;
    submissions.delete(key);
    composerAttachments.delete(key);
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
    pendingQuestionRepliesInFlight.delete(key);
  }
}
root.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (e.target.id === "trace-filters") return traceExplorer.handle(e);
  if (e.target.matches(".pending-question-reply")) {
    await answerPendingQuestion(e.target, e.submitter?.value);
    return;
  }
  if (e.target.matches(".child-reply")) {
    await answerChild(e.target, e.submitter?.value);
    return;
  }
  if (e.target.matches("[data-tool-approval-form]") && detail && path() === "thread/" + detail.thread_id) {
    if (pending) return;
    const taForm = e.target;
    const qid = taForm.dataset.questionId;
    const q = (detail.pending_questions || []).find((item) => item.question_id === qid);
    if (!q) return;
    const draftState = ensureToolApprovalDraft(detail.thread_id, q);
    const decisions = [];
    let hasJsonErr = false;
    draftState.items.forEach((item, idx) => {
      if (item.type === "approve") {
        decisions.push({ type: "approve" });
      } else if (item.type === "edit") {
        try {
          const parsed = JSON.parse(item.argsText);
          if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
            throw new Error("not_object");
          }
          item.jsonError = false;
          decisions.push({ type: "edit", args: parsed });
        } catch {
          item.jsonError = true;
          hasJsonErr = true;
          const errEl = taForm.querySelector('[data-ta-error="' + idx + '"]');
          if (errEl) errEl.hidden = false;
        }
      } else {
        const cleanMsg = String(item.message || "").trim();
        decisions.push(cleanMsg ? { type: "reject", message: cleanMsg } : { type: "reject" });
      }
    });
    if (hasJsonErr) {
      report(Error("invalid_tool_approval"));
      return;
    }
    if (!draftState.requestId) draftState.requestId = crypto.randomUUID();
    pending = true;
    notice.hidden = true;
    const submitBtn = taForm.querySelector(".tool-approval-submit");
    if (submitBtn) submitBtn.disabled = true;
    try {
      const effortSelect = $("#turn-reasoning-effort");
      const payload = {
        question_id: qid,
        request_id: draftState.requestId,
        decisions,
      };
      if (effortSelect?.value) payload.reasoning_effort = effortSelect.value;
      await api("threads/" + encodeURIComponent(detail.thread_id) + "/tool-approval", "POST", payload);
      toolApprovalDrafts.delete(detail.thread_id + ":" + qid);
      await load();
    } catch (err) {
      if (err.status === 409) {
        toolApprovalDrafts.delete(detail.thread_id + ":" + qid);
        await load();
      } else if (err.status >= 400 && err.status < 500 && err.status !== 408) {
        draftState.requestId = null;
      }
      report(err);
    } finally {
      pending = false;
      if (submitBtn?.isConnected) submitBtn.disabled = false;
      refreshShared();
    }
    return;
  }
  if (pending) return;
  const f = e.target,
    v = Object.fromEntries(new FormData(f)),
    p = path();
  pending = true;
  notice.hidden = true;
  try {
    if (f.closest("#evals-page") && p === "evals") {
      await evalsController.handleSubmit(e, { agents, isAdmin: Boolean(user?.admin) });
      return;
    }
    if (f.id === "invite-agent-form" && detail && p === "thread/" + detail.thread_id) {
      const aid = String(v.agent_id || "").trim();
      if (!aid) return;
      await api("threads/" + encodeURIComponent(detail.thread_id) + "/agents", "POST", { agent_id: aid });
      await load();
      return;
    }
    if (f.id === "memory-new-file-form" && p === "memory") {
      let rawName = String(f.elements.file_name?.value || "").trim();
      if (rawName && !rawName.endsWith(".md")) rawName += ".md";
      if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,95}\.md$/.test(rawName)) {
        throw Error("invalid_memory_file");
      }
      const scopeKey = memoryActiveScope + ":" + currentMemoryScopeId(memoryActiveScope);
      let set = memoryCustomFiles.get(scopeKey);
      if (!set) {
        set = new Set();
        memoryCustomFiles.set(scopeKey, set);
      }
      set.add(rawName);
      memorySelectedFile.set(scopeKey, rawName);
      memoryNewFileInput = "";
      draw();
      $("#memory-editor-textarea")?.focus();
      return;
    }
    if (f.id === "memory-editor-form" && p === "memory") {
      const scopeId = currentMemoryScopeId(memoryActiveScope);
      const scopeKey = memoryActiveScope + ":" + scopeId;
      const activeFile = memorySelectedFile.get(scopeKey) || "AGENTS.md";
      const content = String(f.elements.content?.value ?? "");
      await api("memory/file", "PUT", {
        scope: memoryActiveScope,
        ...(memoryActiveScope === "agent" ? { agent_id: scopeId } : {}),
        file_name: activeFile,
        content,
      });
      memoryDrafts.delete(scopeKey + ":" + activeFile);
      memoryCustomFiles.get(scopeKey)?.delete(activeFile);
      const reqSeq = ++memoryLoadSeq;
      const refreshed = await api("memory" + (memorySelectedAgentId ? "?agent_id=" + encodeURIComponent(memorySelectedAgentId) : ""));
      if (reqSeq === memoryLoadSeq) memoryState = refreshed;
      draw();
      return;
    }
    if (f.id === "memory-search-form" && p === "memory") {
      const q = String(f.elements.query?.value || "").trim();
      if (!q) return;
      memorySearchQuery = q;
      memorySearchScope = f.elements.scope?.value || "all";
      memorySearchResults = await api("memory/search", "POST", {
        query: q,
        scope: memorySearchScope,
        ...(memorySearchScope === "agent" && memoryActiveScope === "agent" && memorySelectedAgentId
          ? { agent_id: memorySelectedAgentId }
          : {}),
        limit: 10,
      });
      draw();
      return;
    }
    if (f.matches(".model-connection")) {
      const id = f.dataset.id;
      const rawKind = f.elements.kind?.value;
      v.kind = ["image", "decision", "embedding"].includes(rawKind) ? rawKind : "chat";
      if (v.kind === "image") {
        v.protocol = "gemini";
        v.default = false;
        v.input_media = new FormData(f).getAll("input_media").filter((m) => m === "image");
      } else if (v.kind === "decision") {
        v.protocol = "gemini";
        v.default = Boolean(f.elements.default?.checked);
        v.input_media = [];
      } else if (v.kind === "embedding") {
        v.protocol = f.elements.protocol?.value === "gemini" ? "gemini" : "openai";
        v.default = Boolean(f.elements.default?.checked);
        v.input_media = [];
      } else {
        v.default = Boolean(f.elements.default?.checked);
        v.input_media = new FormData(f).getAll("input_media");
        if (v.pdf_mode) v.input_media.push(v.pdf_mode);
      }
      delete v.pdf_mode;
      v.context_window = v.context_window === "" || v.context_window == null ? 128000 : Number(v.context_window);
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
    if (f.id === "channel-form") {
      const editId = f.dataset.editId || "";
      const repositories = String(f.elements.repositories.value || "")
        .split(/[\n,]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const evs = [];
      if (f.elements.ev_pr_mention.checked) evs.push("pr_mention");
      if (f.elements.ev_issue_mention.checked) evs.push("issue_mention");
      const payload = {
        provider: f.elements.provider.value || "github",
        name: f.elements.name.value,
        agent_id: f.elements.agent_id.value,
        trigger_handle: f.elements.trigger_handle.value,
        events: evs,
        repositories,
        interval_seconds: Number(f.elements.interval_seconds.value || 60),
        enabled: f.elements.enabled.checked,
      };
      const rawToken = String(f.elements.token.value || "").trim();
      if (rawToken || !editId) payload.token = rawToken;
      await api(
        "channels" + (editId ? "/" + encodeURIComponent(editId) : ""),
        editId ? "PUT" : "POST",
        payload,
      );
      f.reset();
      f.dataset.editId = "";
      f.hidden = true;
      $("[data-add-channel]")?.setAttribute("aria-expanded", "false");
      await load();
      return;
    }
    if (f.id === "register-mcp") {
      const editId = f.dataset.editId || "";
      const payload = { ...v, github: f.elements.github.checked };
      if (!payload.shared_token) delete payload.shared_token;
      if (!payload.client_secret) delete payload.client_secret;
      await api(
        "mcp/servers" + (editId ? "/" + encodeURIComponent(editId) : ""),
        editId ? "PUT" : "POST",
        payload,
      );
      const registeredForm = $("#register-mcp");
      if (registeredForm) {
        registeredForm.reset();
        registeredForm.dataset.editId = "";
        registeredForm.dataset.origAuth = "";
        registeredForm.dataset.origUrl = "";
        registeredForm.hidden = true;
        $("[data-add-server]").setAttribute("aria-expanded", "false");
      }
      await load();
      return;
    }
    if (f.matches(".mcp-credential")) {
      const server = f.dataset.server;
      const prefix = "mcp/servers/" + encodeURIComponent(server) + "/";
      const body = { token: v.token };
      if (f.dataset.serverUrl) body.url = f.dataset.serverUrl;
      try {
        await api(prefix + "credential", "PUT", body);
      } catch (err) {
        if (err.status === 409 && user) await load();
        throw err;
      }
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
      submissions.clear();
      drafts.clear();
      reasoningEfforts.clear();
      executionModes.clear();
      rerunRequests.clear();
      mentions.clear();
      selectedTaskAgents.clear();
      clearStagedComposerAttachments();
      clearMemoryUiState();
      evalsController.reset();
      agentRolloutState = null;
      rolloutHistoryDrafts.clear();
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
      const fd = new FormData(f);
      v.tools = fd.getAll("tools");
      const id = p.split("/")[1];
      v.skill_ids = Array.from(f.querySelectorAll("[data-skill]:checked"), box => box.closest(".skill-choice").querySelector("select").value);
      const selectedCapGroups = Array.from(f.querySelectorAll('input[name="capability_groups"]:checked'), el => el.value);
      const rawBoundAgent = agents.find(a => a.id === id);
      const boundAgent = rawBoundAgent?.editor_definition
        ? { ...rawBoundAgent, ...rawBoundAgent.editor_definition, id: rawBoundAgent.id }
        : rawBoundAgent;
      const legacyGrants = hasLegacySystemGrants(boundAgent);
      const capChanged = capabilitySelectionChanged(f);
      if (legacyGrants && capChanged && !window.confirm(t("confirmPartialGrants"))) return;
      const bound = boundAgent?.skill_ids || [];
      v.model = v.model_connection === "legacy" ? boundAgent?.model : "";
      if (!v.model_connection || v.model_connection === "legacy") v.model_connection = null;
      const fallbackConn = v.fallback_model_connection || null;
      const imageConn = f.elements.image_model_connection?.value || null;
      const rawMaxImg = f.elements.max_image_calls?.value;
      const maxImgCalls = rawMaxImg !== undefined && rawMaxImg !== ""
        ? Number(rawMaxImg)
        : (boundAgent?.max_image_calls ?? 8);
      const reasoningEnabled = Boolean(f.elements.reasoning_enabled?.checked);
      const reasoningEffort = f.elements.reasoning_effort?.value || boundAgent?.reasoning_effort || "medium";
      const approvalPolicy = f.elements.approval_policy?.value || boundAgent?.approval_policy || "none";
      const supportsPolicy = !boundAgent || Object.hasOwn(boundAgent, "fallback_model_connection");
      const supportsImagePolicy = !boundAgent || Object.hasOwn(boundAgent, "image_model_connection");
      const supportsApprovalPolicy = !boundAgent || Object.hasOwn(boundAgent, "approval_policy");
      const definition = {
        name: v.name, instructions: v.instructions, model: v.model, model_connection: v.model_connection,
        ...(supportsPolicy || fallbackConn ? { fallback_model_connection: fallbackConn } : {}),
        ...(supportsImagePolicy || imageConn ? { image_model_connection: imageConn, max_image_calls: maxImgCalls } : {}),
        ...(supportsPolicy || reasoningEnabled ? { reasoning_enabled: reasoningEnabled, reasoning_effort: reasoningEffort } : {}),
        ...(supportsApprovalPolicy || approvalPolicy !== "none" ? { approval_policy: approvalPolicy } : {}),
        ...(!id || capChanged ? { capability_groups: selectedCapGroups } : {}),
        tools: v.tools, skill_ids: v.skill_ids,
      };
      const skillsChanged = v.skill_ids.length !== bound.length || v.skill_ids.some(release => !bound.includes(release));
      const sbToggle = f.elements.sandbox_enabled;
      const sbRevSelect = f.elements.sandbox_profile_revision;
      let sandboxChanged = false;
      if (sbToggle) {
        const hasFiles = selectedCapGroups.includes("files_read") && selectedCapGroups.includes("files_write");
        const existingGrant = boundAgent?.sandbox_profile || null;
        if (sbToggle.checked && !hasFiles) {
          throw new Error("sandbox_files_required");
        }
        const enabledProfiles = (sandboxConfig.profiles || []).filter(p => p.enabled && !p.revoked);
        let desiredGrant = null;
        if (sbToggle.checked) {
          if (sbRevSelect) {
            if (!sbRevSelect.value) {
              throw new Error("sbSelectRevisionPlaceholder");
            }
            desiredGrant = sbRevSelect.value;
          } else if (existingGrant && sbToggle.defaultChecked) {
            desiredGrant = existingGrant;
          } else if (enabledProfiles.length === 1) {
            desiredGrant = enabledProfiles[0].id;
          } else {
            throw new Error("sandbox_unavailable");
          }
        }
        sandboxChanged = desiredGrant !== existingGrant;
        if (sandboxChanged) {
          definition.sandbox_profile = desiredGrant;
          if (id) definition.expected_version = boundAgent.version;
        }
      }
      const configChanged = sandboxChanged || skillsChanged || capChanged || Array.from(f.querySelectorAll("[name=instructions], [name=model_connection], [name=fallback_model_connection], [name=image_model_connection], [name=max_image_calls], [name=reasoning_enabled], [name=reasoning_effort], [name=approval_policy], [name=capability_groups], [name=tools]"))
        .some((field) => field.type === "checkbox"
          ? field.checked !== field.defaultChecked
          : field.tagName === "SELECT" ? field.value !== (Array.from(field.options).find(o => o.defaultSelected)?.value || "")
          : field.value !== field.defaultValue);
      const releaseChoice = id ? (f.elements.release_choice?.value || "promote") : "promote";
      const hasPendingCandidate = Boolean(rawBoundAgent?.rollout?.candidate_version != null);
      if (id) {
        if (releaseChoice === "promote") {
          definition.rollout_mode = "promote";
        } else if (releaseChoice === "draft") {
          definition.rollout_mode = "draft";
        } else if (releaseChoice.startsWith("canary:")) {
          definition.rollout_mode = "canary";
          definition.canary_percent = Number(releaseChoice.split(":")[1] || 10);
        }
      }
      const rolloutChanged = Boolean(id && (releaseChoice !== "promote" || hasPendingCandidate));
      const nameOnly = id && !configChanged && !rolloutChanged;
      const agent = await api(
        id ? "agents/" + id : "agents",
        nameOnly ? "PATCH" : id ? "PUT" : "POST",
        nameOnly ? { name: v.name } : definition,
      );
      evalsController.invalidateAgentCache(agent.id);
      location.hash = "agent/" + agent.id;
    }
    if (f.id === "compose") {
      if (root.dataset.view !== p) return;
      const routeAtts = composerAttachments.get(p) || [];
      if (routeAtts.some((it) => it.status === "uploading" || it.status === "error")) return;
      const readyAttachmentItems = routeAtts.filter((it) => it.status === "ready" && it.uploadId);
      const readyAttachmentIds = readyAttachmentItems.map((it) => it.uploadId);
      const submittedLocalIds = new Set(readyAttachmentItems.map((it) => it.localId));
      const submittedUploadIds = new Set(readyAttachmentIds);
      const choice = e.submitter?.closest("[data-question]");
      if (choice && choice.dataset.question !== detail?.question_id) return;
      const draft = $("#composer").value;
      const text = choice ? (e.submitter.dataset.optionValue ?? e.submitter.textContent) : draft.trim();
      if (!text) return;
      const isReply = p.startsWith("thread/");
      const url = isReply ? "threads/" + p.slice(7) + "/messages" : "tasks";
      const leadTrim = draft.length - draft.trimStart().length;
      const draftTokens = choice
        ? []
        : getRouteMentions(p)
            .filter((m) => hasSelectedMention(draft, m))
            .map((m) => ({
              ...m,
              start: m.start - leadTrim,
              end: m.end - leadTrim,
            }))
            .filter((m) => m.start >= 0 && m.end <= text.length && text.slice(m.start, m.end) === m.text);
      const validTokens = draftTokens.map((m) => ({
        agent_id: m.agent_id,
        start: utf16OffsetToCodePointOffset(text, m.start),
        end: utf16OffsetToCodePointOffset(text, m.end),
        text: m.text,
      }));
      const pickedAgentIds = !isReply ? [...(selectedTaskAgents.get(p) || [])] : [];
      const singleMentionId = (() => {
        if (isReply || pickedAgentIds.length || draftTokens.length !== 1) return undefined;
        const tok = draftTokens[0];
        const outside = text.slice(0, tok.start) + " " + text.slice(tok.end);
        if (/@\S/u.test(outside)) return undefined;
        return tok.agent_id;
      })();
      const effortSelect = f.elements.reasoning_effort;
      const turnEffort = effortSelect ? effortSelect.value : null;
      const modeSelect = f.elements.execution_mode;
      const turnMode = modeSelect?.value === "plan" ? "plan" : "act";
      const nonMcpAsk = isReply
        ? (detail?.pending_questions || []).filter(
            (q) => !q.mcp_server && q.kind !== "rename_thread" && q.kind !== "tool_approval",
          )
        : [];
      const isMultiReply = isReply && activeThreadAgents(detail).length >= 2;
      const replyQid = choice
        ? choice.dataset.question
        : (isReply && !isMultiReply
            ? (nonMcpAsk.length === 1
                ? nonMcpAsk[0].question_id
                : (!detail?.pending_questions?.length ? detail?.question_id : null))
            : null);
      let submission = submissions.get(p);
      const prevAttKey = (submission?.body?.attachment_ids || []).join(",");
      const prevTokKey = JSON.stringify(submission?.body?.mention_tokens || []);
      const prevPickedKey = JSON.stringify(submission?.body?.agent_ids || []);
      const explicit = pickedAgentIds.length ? pickedAgentIds : validTokens.map(token => token.agent_id);
      const eligibleExplicit = !isReply && sandboxConfig.enabled
        ? agents.filter(a => explicit.includes(a.id) && sandboxConfig.profiles.some(pr => pr.enabled && !pr.revoked && pr.id === a.sandbox_profile))
        : [];
      const choices = {};
      for (const ag of eligibleExplicit) {
        const domSel = f.querySelector('[data-sb-agent="' + ag.id + '"]');
        const mode = domSel ? domSel.value : (sandboxSelection.get(p + "/" + ag.id) || "dedicated");
        choices[ag.id] = mode;
      }
      const sharedIds = Object.entries(choices).filter(([, m]) => m === "shared").map(([aid]) => aid);
      const composeConfirmKey = "compose/" + p;
      const pendingComposeConfirm = sandboxPendingConfirm.get(composeConfirmKey);
      if (sharedIds.length && (!pendingComposeConfirm || !pendingComposeConfirm.approved || JSON.stringify(pendingComposeConfirm.choices) !== JSON.stringify(choices))) {
        const reqId = pendingComposeConfirm?.requestId || crypto.randomUUID();
        const names = sharedIds.map(aid => agents.find(a => a.id === aid)?.name || aid).join(", ");
        sandboxPendingConfirm.set(composeConfirmKey, {
          type: "compose_shared",
          requestId: reqId,
          choices,
          names,
          approved: false,
        });
        sandboxAdvancedOpen.set(p, true);
        syncReasoningPicker();
        return;
      }
      if (
        !submission ||
        submission.body.text !== text ||
        submission.body.agent_id !== singleMentionId ||
        prevPickedKey !== JSON.stringify(pickedAgentIds) ||
        JSON.stringify(choices) !== JSON.stringify(submission.body.sandbox_choices || {}) ||
        prevTokKey !== JSON.stringify(validTokens) ||
        submission.body.reasoning_effort !== (turnEffort || undefined) ||
        (submission.body.execution_mode || "act") !== turnMode ||
        prevAttKey !== readyAttachmentIds.join(",") ||
        (replyQid && submission.body.question_id !== replyQid)
      ) {
        const reqId = pendingComposeConfirm?.approved ? pendingComposeConfirm.requestId : crypto.randomUUID();
        const body = { text, request_id: reqId };
        if (replyQid) body.question_id = replyQid;
        if (pickedAgentIds.length) body.agent_ids = pickedAgentIds;
        else if (singleMentionId) body.agent_id = singleMentionId;
        if (Object.keys(choices).length) {
          if (sharedIds.length) {
            body.confirm_shared = true;
          }
          body.sandbox_choices = choices;
        }
        sandboxPendingConfirm.delete(composeConfirmKey);
        if (validTokens.length) body.mention_tokens = validTokens;
        if (turnEffort) body.reasoning_effort = turnEffort;
        if (turnMode === "plan") body.execution_mode = "plan";
        if (readyAttachmentIds.length) body.attachment_ids = readyAttachmentIds;
        submission = {
          body,
          ...(readyAttachmentItems.length
            ? {
                attachments: readyAttachmentItems.map((it) => ({
                  uploadId: it.uploadId,
                  name: it.name,
                  size: it.size,
                })),
              }
            : {}),
          ...(choice ? { choiceDraft: draft } : {}),
          ...(draftTokens.length ? { mention_tokens: draftTokens } : {}),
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
          if (mediaErrors.has(err.message)) {
            const affected = (err.fileIndices || []).map(i => readyAttachmentItems[i]).filter(Boolean);
            if (affected.length) {
              for (const item of affected)
                Object.assign(item, { status: "error", errorCode: err.message, errorModel: err.model });
              refreshComposerAttachmentsDom(p);
              return;
            }
          }
        }
        throw err;
      }
      if (!user || submissions.get(p) !== submission) return;
      submissions.delete(p);
      saveSubmissions();
      // A later draft may still be uploading into this list when the first send returns.
      const remainingAtts = composerAttachments.get(p) || [];
      for (let i = remainingAtts.length - 1; i >= 0; i--) {
        const item = remainingAtts[i];
        if (submittedLocalIds.has(item.localId) || submittedUploadIds.has(item.uploadId))
          remainingAtts.splice(i, 1);
      }
      if (!remainingAtts.length) composerAttachments.delete(p);
      refreshComposerAttachmentsDom(p);
      if (!choice) {
        if (drafts.get(p) !== draft) return;
        if (submission.choiceDraft) drafts.set(p, submission.choiceDraft);
        else drafts.delete(p);
        mentions.delete(p);
        selectedTaskAgents.delete(p);
        if (!isReply) executionModes.delete(p);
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
  lastInvitee = "";
  inviteDialog.close();
  closeImageZoomModal({ restoreFocus: false });
  composing = false;
  notice.hidden = true;
  load().catch(report);
});
async function refreshShared() {
  if (!needsRefresh || !user || pending || refreshing || loading || composing) return;
  const p = path(),
    n = revision;
  needsRefresh = false;
  if (!["thread", "tasks", "router", "new-task", "start", "agents", "agent", "new", "edit", "channels", "observability", "evals"].includes(p.split("/")[0])) return;
  refreshing = true;
  try {
    if ($("#definition")) {
      const [latest, latestSandbox] = await Promise.all([api("agents"), api("sandbox/profiles")]);
      if (user && n === revision && p === path()) {
        agents = latest;
        sandboxConfig = latestSandbox;
      }
      return;
    }
    if (p === "evals") {
      const [latestAgents, latestCatalog] = await Promise.all([api("agents"), api("tools")]);
      if (!user || n !== revision || p !== path()) return;
      const evalsChanged = await evalsController.refresh({
        agents: latestAgents,
        isAdmin: Boolean(user.admin),
      });
      if (!user || n !== revision || p !== path()) return;
      if (
        !evalsChanged &&
        JSON.stringify(latestAgents) === JSON.stringify(agents) &&
        JSON.stringify(latestCatalog) === JSON.stringify(catalog)
      )
        return;
      agents = latestAgents;
      catalog = latestCatalog;
      if (composing || pending) {
        needsRefresh = true;
        return;
      }
      draw();
      return;
    }
    if (p === "observability") {
      const [latestAgents, rows, latestObs, tracesChanged] = await Promise.all([
        api("agents"),
        api("tasks"),
        api("observability"),
        traceExplorer.refresh(),
      ]);
      if (!user || n !== revision || p !== path()) return;
      if (
        JSON.stringify(latestAgents) === JSON.stringify(agents) &&
        JSON.stringify(rows) === JSON.stringify(tasks) &&
        !tracesChanged && JSON.stringify(latestObs) === JSON.stringify(observabilityState)
      )
        return;
      agents = latestAgents;
      tasks = rows;
      observabilityState = latestObs;
      draw();
      return;
    }
    if (p === "channels" && !$("#channel-form:not([hidden])")) {
      const [latestAgents, rows, latestChannels] = await Promise.all([
        api("agents"),
        api("tasks"),
        api("channels"),
      ]);
      if (!user || n !== revision || p !== path()) return;
      if (
        JSON.stringify(latestAgents) === JSON.stringify(agents) &&
        JSON.stringify(rows) === JSON.stringify(tasks) &&
        JSON.stringify(latestChannels) === JSON.stringify(channelState)
      )
        return;
      agents = latestAgents;
      tasks = rows;
      channelState = latestChannels;
      draw();
      return;
    }
    const [latestAgents, rows, threadDetail, latestTraces, meter, latestSandbox, latestRollout] = await Promise.all([
      api("agents"),
      api("tasks"),
      readThread(p),
      readThreadTraces(p),
      p === "tasks" ? api("usage") : null,
      api("sandbox/profiles"),
      p.startsWith("agent/") ? api("agents/" + encodeURIComponent(p.slice(6)) + "/rollout").catch(() => null) : null,
    ]);
    if (!user || n !== revision || p !== path()) return;
    if (composing || pending) {
      needsRefresh = true;
      return;
    }
    const agentsChanged = JSON.stringify(latestAgents) !== JSON.stringify(agents);
    const sandboxChanged = JSON.stringify(latestSandbox) !== JSON.stringify(sandboxConfig);
    const rolloutChangedLive = p.startsWith("agent/") && JSON.stringify(latestRollout) !== JSON.stringify(agentRolloutState);
    if (
      !agentsChanged &&
      !sandboxChanged &&
      !rolloutChangedLive &&
      JSON.stringify(rows) === JSON.stringify(tasks) &&
      JSON.stringify(threadDetail) === JSON.stringify(detail) &&
      JSON.stringify(latestTraces) === JSON.stringify(threadTraces) &&
      JSON.stringify(meter) === JSON.stringify(summary)
    ) {
      // A media-only connection revision can leave the Agent's display fields unchanged.
      refreshStagedFiles(p);
      return;
    }
    agents = latestAgents;
    sandboxConfig = latestSandbox;
    if (p.startsWith("agent/")) agentRolloutState = latestRollout;
    if (agentsChanged) refreshStagedFiles(p);
    tasks = rows;
    detail = threadDetail;
    threadTraces = latestTraces;
    pruneCompletedLiveRuns(threadDetail);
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
  traceExplorer.reset();
  evalsController.reset();
  agentRolloutState = null;
  rolloutHistoryDrafts.clear();
  discovery = {};
  mcpServers = [];
  channelState = { channels: [] };
  observabilityState = null;
  clearMemoryUiState();
  threadTraces = null;
  liveTracesByTask.clear();
  traceOpenByThread.clear();
  showSupersededRuns.clear();
  skillReleases = [];
  lastInvitee = "";
  clearComposerSession();
  const previous = events;
  events = null;
  subscribedLiveThread = undefined;
  previous?.close();
  clearTimeout(reconnectTimer);
  clearTimeout(pluginTimer);
  releases = null;
  catalogDirty = false;
  inviteDialog.close();
  closeImageZoomModal({ restoreFocus: false });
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
  subscribedLiveThread = undefined;
  let catalogRevision;
  let taskRevision;
  socket.onopen = () => {
    if (events !== socket) return;
    syncLiveTraceSubscription();
  };
  socket.onmessage = ({data}) => {
    if (events !== socket) return;
    const message = JSON.parse(data);
    if (message.live_trace) {
      handleLiveTraceFrame(message.live_trace);
      return;
    }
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
    subscribedLiveThread = undefined;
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

function sandboxProfileLabel(profile) {
  if (!profile) return "";
  const net = t(profile.network === "packages" ? "sbPackages" : "sbHttps");
  const suffix = profile.revoked ? " · " + t("sbRevoked") : !profile.enabled ? " · " + t("sbDisabled") : "";
  return t("sbGeneral") + " v" + profile.revision + " · " + net + suffix;
}
function sandboxConfirmHtml(confirmKey) {
  const pending = sandboxPendingConfirm.get(confirmKey);
  if (!pending || pending.approved) return "";
  let titleText = "";
  let bodyText = "";
  let danger = false;
  if (pending.type === "compose_shared" || pending.type === "assign_shared") {
    titleText = t("sbConfirmSharedTitle");
    bodyText = t("sbSharedWarningNamed").replace("{agents}", () => pending.names || "");
  } else if (pending.type === "recycle") {
    titleText = t("sbRecycle");
    bodyText = t("sbRecycleWarn") + (pending.names ? " (" + pending.names + ")" : "");
  } else if (pending.type === "delete") {
    titleText = t("sbDelete");
    bodyText = t("sbDeleteWarn") + (pending.shortRef ? " [#" + pending.shortRef + "]" : "");
    danger = true;
  } else if (pending.type === "revoke") {
    titleText = t("sbRevoke");
    bodyText = t("sbRevoke") + "?";
    danger = true;
  }
  return '<div class="sb-confirm" data-sb-confirm-box="' + esc(confirmKey) + '" role="alertdialog">' +
    '<strong>' + esc(titleText) + '</strong><p>' + esc(bodyText) + '</p>' +
    '<div class="sb-row-actions">' +
    '<button type="button" data-sb-confirm-yes="' + esc(confirmKey) + '"' + (danger ? ' data-sb-confirm-danger="1"' : "") + '>' + esc(t("sbConfirm")) + '</button>' +
    '<button type="button" data-sb-confirm-no="' + esc(confirmKey) + '">' + esc(t("sbCancel")) + '</button>' +
    '</div></div>';
}
function sandboxProfiles() {
  if (!user.admin || !sandboxConfig.enabled) return "";
  const httpsAvailable = sandboxConfig.approved_https_available === true;
  const rows = sandboxConfig.profiles.filter(p => !p.revoked).map(p =>
    '<div class="sb-row"><strong>' + t("sbGeneral") + ' v' + p.revision + '</strong><span>' +
    t(p.network === "packages" ? "sbPackages" : "sbHttps") +
    (p.enabled ? "" : " · " + t("sbDisabled")) + '</span>' +
    sandboxButton(p.enabled ? "pause" : "resume", p.id) + sandboxButton("revoke", p.id) + '</div>'
  ).join("");
  return '<details class="sb-card" id="sb-policies"' + (sandboxPoliciesOpen ? " open" : "") + '><summary>' + t("sbGrant") + '</summary><p>' + t("sbHelp") +
    '</p>' + rows + '<div class="sb-row"><select id="sb-network"' +
    (httpsAvailable ? "" : ' aria-describedby="sb-https-unavailable"') + '><option value="packages">' +
    t("sbPackages") + '</option><option value="approved_https"' + (httpsAvailable ? "" : " disabled") +
    '>' + t("sbHttps") + '</option></select>' + sandboxButton("create", "") + '</div>' +
    (httpsAvailable ? "" : '<small id="sb-https-unavailable" class="sb-hint">' + esc(t("sbHttpsUnavailable")) + '</small>') +
    sandboxConfirmHtml("profiles") + '</details>';
}
function sandboxButton(action, id, labelKey = null, extraAttrs = "") {
  const key = labelKey || ("sb" + action[0].toUpperCase() + action.slice(1));
  return '<button type="button" data-sb-action="' + esc(action) + '" data-sb-id="' + esc(id) + '"' +
    (extraAttrs ? " " + extraAttrs : "") + '>' + esc(t(key)) + '</button>';
}
function sandboxGrant(agent) {
  const grant = agent?.sandbox_profile || null;
  const allProfiles = sandboxConfig.profiles || [];
  const enabledProfiles = allProfiles.filter(p => p.enabled && !p.revoked);
  const pinned = grant ? allProfiles.find(p => p.id === grant) : null;
  if (!sandboxConfig.enabled && !grant) {
    return '<fieldset class="sb-grant-box" id="sb-grant-box"><legend>' + esc(t("sbGrant")) + '</legend>' +
      '<small class="sb-hint">' + esc(t("sbDeploymentOff")) + '</small></fieldset>';
  }
  const hasUsable = sandboxConfig.enabled && enabledProfiles.length > 0;
  const checked = Boolean(grant);
  const showChooser = enabledProfiles.length > 1 || (pinned && (!pinned.enabled || pinned.revoked) && enabledProfiles.length >= 1);
  const displayProfile = pinned || (enabledProfiles.length === 1 ? enabledProfiles[0] : null);
  const badgeHtml = displayProfile
    ? '<span class="sb-pill' + (pinned && (!pinned.enabled || pinned.revoked) ? ' sb-pill-warn' : '') + '">' + esc(sandboxProfileLabel(displayProfile)) + '</span>'
    : "";
  const statusWarn = pinned?.revoked
    ? '<small class="sb-warn">' + esc(t("sbPinnedRevoked")) + '</small>'
    : pinned && !pinned.enabled
      ? '<small class="sb-warn">' + esc(t("sbPinnedPaused")) + '</small>'
      : !hasUsable && !grant
        ? '<small class="sb-warn">' + esc(t("sbNoPolicyAvailable")) + '</small>'
        : "";
  const chooserOpts = allProfiles.filter(p => (p.enabled && !p.revoked) || p.id === grant);
  const chooserHtml = showChooser
    ? '<label id="sb-rev-wrap"' + (checked ? "" : " hidden") + '>' + esc(t("sbChooseRevision")) +
      ' <select name="sandbox_profile_revision">' +
      (!grant ? '<option value="">' + esc(t("sbSelectRevisionPlaceholder")) + '</option>' : "") +
      chooserOpts.map(p =>
        '<option value="' + esc(p.id) + '"' + (p.id === grant ? " selected" : "") + '>' +
        esc(sandboxProfileLabel(p)) + '</option>'
      ).join("") + '</select></label>'
    : "";
  const toggleDisabled = !checked && !hasUsable;
  return '<fieldset class="sb-grant-box" id="sb-grant-box" data-has-usable="' + (hasUsable ? "1" : "0") +
    '" data-existing-grant="' + esc(grant || "") + '"><legend>' + esc(t("sbGrant")) + '</legend>' +
    '<div class="sb-grant-head"><label><input type="checkbox" name="sandbox_enabled" id="sb-grant-toggle"' +
    (checked ? " checked" : "") + (toggleDisabled ? " disabled" : "") + '> <span>' + esc(t("sbAllowExec")) +
    '</span></label>' + badgeHtml +
    (user.admin && sandboxConfig.enabled ? ' <a href="#agents" data-sb-open-policies="1">' + esc(t("sbManageProfiles")) + '</a>' : "") +
    '</div>' + chooserHtml + statusWarn +
    '<small class="sb-warn" id="sb-files-needed-warn" hidden>' + esc(t("sbFilesNeededHint")) + '</small>' +
    '<small class="sb-warn" id="sb-disable-first-warn" hidden>' + esc(t("sbDisableGrantFirst")) + '</small>' +
    '<small class="sb-hint">' + esc(t("sbGrantHint")) + '</small></fieldset>';
}
function syncSandboxGrantState(form) {
  const box = form?.querySelector("#sb-grant-box");
  if (!box) return;
  const toggle = box.querySelector("#sb-grant-toggle");
  if (!toggle) return;
  const checkedGroups = new Set(
    Array.from(form.querySelectorAll('input[name="capability_groups"]:checked'), el => el.value)
  );
  const hasFiles = checkedGroups.has("files_read") && checkedGroups.has("files_write");
  const hasUsable = box.dataset.hasUsable === "1";
  const needWarn = box.querySelector("#sb-files-needed-warn");
  const disableWarn = box.querySelector("#sb-disable-first-warn");
  const revWrap = box.querySelector("#sb-rev-wrap");
  if (!toggle.checked) {
    toggle.disabled = !hasFiles || !hasUsable;
    if (needWarn) needWarn.hidden = hasFiles || !hasUsable;
    if (disableWarn) disableWarn.hidden = true;
  } else {
    toggle.disabled = false;
    if (needWarn) needWarn.hidden = true;
    if (disableWarn) disableWarn.hidden = hasFiles;
  }
  if (revWrap) revWrap.hidden = !toggle.checked;
}
function sandboxOptions(value) {
  return ["dedicated", "shared", "none"].map(mode => '<option value="' + mode + '"' +
    (mode === value ? " selected" : "") + '>' + t("sb" + mode[0].toUpperCase() + mode.slice(1)) + '</option>').join("");
}
function sandboxPicker() {
  const p = path();
  if (!sandboxConfig.enabled || p.startsWith("thread/")) return "";
  const picked = [...(selectedTaskAgents.get(p) || [])];
  const ids = picked.length ? picked : getRouteMentions(p).map(m => m.agent_id);
  const choices = agents.filter(a => ids.includes(a.id) && sandboxConfig.profiles.some(pr => pr.enabled && !pr.revoked && pr.id === a.sandbox_profile));
  if (!choices.length) return "";
  const isOpen = Boolean(sandboxAdvancedOpen.get(p));
  const modeOf = a => sandboxSelection.get(p + "/" + a.id) || "dedicated";
  const summaryRows = choices.map(a => {
    const mode = modeOf(a);
    const descKey = mode === "shared" ? "sbSharedPreview" : mode === "none" ? "sbOffPreview" : "sbDedicatedStartsFirstUse";
    return '<span class="sb-row-main"><strong>' + esc(a.name) + '</strong> · ' + esc(t(descKey)) + '</span>';
  }).join("");
  const sharedAgents = choices.filter(a => modeOf(a) === "shared").map(a => a.name);
  const advHtml = isOpen
    ? '<div class="sb-advanced" data-sb-advanced="1">' +
      choices.map(a =>
        '<div class="sb-row"><label>' + esc(a.name) +
        ' <select data-sb-agent="' + esc(a.id) + '">' + sandboxOptions(modeOf(a)) + '</select></label></div>'
      ).join("") +
      (sharedAgents.length
        ? '<small class="sb-warn">' + esc(t("sbSharedWarningNamed").replace("{agents}", () => sharedAgents.join(", "))) + '</small>'
        : "") +
      '</div>'
    : "";
  return '<div class="sb-row" id="sb-picker">' + summaryRows +
    '<button type="button" data-sb-toggle-settings="1" aria-expanded="' + (isOpen ? "true" : "false") + '">' +
    esc(t("sbSettings")) + '</button>' + advHtml + sandboxConfirmHtml("compose/" + p) + '</div>';
}
function formatShortTime(epoch) {
  if (!epoch) return "";
  return new Date(epoch * 1000).toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit" });
}
function formatFullTime(epoch) {
  if (!epoch) return "";
  return new Date(epoch * 1000).toLocaleString(locale);
}
function sandboxSeedBadge(s) {
  if (s.seed_kind === "baseline" || s.baseline === true) return t("sbStagedBaseline");
  if (s.seed_kind === "copy" || s.baseline === false) return t("sbStagedCopy");
  return "";
}
function sandboxProjectStatusParts(s, participantName) {
  const parts = [];
  const hints = [];
  if (s.profile_state === "revoked") parts.push(t("sbRevoked"));
  else if (s.profile_state === "paused") parts.push(t("sbDisabled"));
  else if (s.profile_state === "unavailable") parts.push(t("sandbox_unavailable"));
  if (s.incident || s.state === "quarantined") {
    parts.push(t("sbQuarantined"));
  } else if (s.state === "missing" || s.recovery === "missing") {
    parts.push(t("sbMissing"));
  } else if (s.state === "deleting") {
    parts.push(t("sbDeleting"));
  } else if (s.state === "creating") {
    parts.push(t("sbCreating"));
  } else if (s.state === "stopping") {
    parts.push(t("sbStopping"));
  } else if (s.state === "live") {
    parts.push(t("sbLive"));
    if (s.expires) parts.push(t("sbSleepsAt").replace("{time}", () => formatShortTime(s.expires)));
  } else if (s.state === "idle" && Number(s.generation || 0) === 0) {
    parts.push(t("sbWaitingFirstUse"));
    hints.push(t("sbWaitingHint").replace("{name}", () => participantName));
  } else if (s.state === "idle" && Number(s.generation || 0) > 0) {
    parts.push(t("sbSleeping"));
    if (s.reset_at) parts.push(t("sbLastReset").replace("{time}", () => formatFullTime(s.reset_at)));
    hints.push(t("sbSleepingHint"));
  }
  const seedBadge = sandboxSeedBadge(s);
  if (seedBadge) parts.push(seedBadge);
  if (s.failure) parts.push(t(s.failure));
  return { parts, hints };
}
function sandboxSelections(s) {
  if (!sandboxConfig.enabled || !["idle", "live"].includes(s.state)) return "";
  if (!s.generation) return s.seed_kind === "none" && s.baseline == null ? sandboxButton("baseline", s.id) + sandboxButton("seed", s.id) : "";
  const saved = (s.captures || []).map(key => "<code>" + esc(key) + "</code>").join(" ");
  return sandboxButton("capture", s.id) + (saved ? "<span>" + esc(t("sbSaved")) + " " + saved + "</span>" : "");
}
function sandboxViewFilesHtml(d) {
  if (!sandboxFilesOpen.get(d.thread_id)) return "";
  const list = Array.isArray(d.exports) ? d.exports : [];
  const body = list.length
    ? list.map(exp => {
        const origin = exp.source_scope === "sandbox" ? t("sbOriginSandbox") : t("sbOriginThread");
        const meta = [exp.agent_name, exp.mime_type, formatBytes(exp.size_bytes)].filter(Boolean).join(" · ");
        return '<div class="sb-row"><span class="sb-row-main"><a href="/api/threads/' +
          encodeURIComponent(d.thread_id) + '/files/' + encodeURIComponent(exp.id) +
          '" download="' + esc(exp.display_name) + '"><strong>' + esc(exp.display_name) +
          '</strong></a> <span class="sb-pill" data-export-origin="' + esc(exp.source_scope || "thread") + '">' +
          esc(origin) + '</span><small class="sb-hint">' + esc(meta) + '</small></span></div>';
      }).join("")
    : '<p class="sb-hint" data-sb-files-empty="1">' + esc(t("sbPublishedFilesEmpty")) + '</p>';
  return '<div class="sb-files-panel" id="sb-files-panel">' +
    '<div class="sb-head"><strong>' + esc(t("sbPublishedFilesTitle")) + '</strong>' +
    '<button type="button" data-sb-close-files="1">' + esc(t("sbClose")) + '</button></div>' +
    body + '</div>';
}
function sandboxChoicePanelHtml(d, projects) {
  const promptState = sandboxChoicePrompt.get(d.thread_id);
  if (!promptState || d.owner !== user.id) return "";
  const candidates = projects.filter(
    p => !p.agents.length && p.dedicated_agent === promptState.agentId && p.recovery === "reusable" && p.meaningful === true,
  );
  const hasBlocked = promptState.blockedWarn || projects.some(
    p => !p.agents.length && p.dedicated_agent === promptState.agentId && p.meaningful === true && p.recovery !== "reusable",
  );
  const bodyKey = promptState.unavailableOnly ? "sbHistoryUnavailableBody" : "sbChoiceRequiredBody";
  const rows = promptState.unavailableOnly
    ? ""
    : candidates.map(c => {
        const ref = c.id.slice(0, 8);
        const seedText = sandboxSeedBadge(c) || t("sbNoSeed");
        return '<div class="sb-row"><span class="sb-row-main"><code>' + esc(ref) + '</code> · ' +
          esc(formatFullTime(c.created)) + ' · ' + esc(t("sbGeneral") + " v" + c.profile_revision) +
          ' · g' + esc(String(c.generation)) + ' · ' + esc(seedText) + '</span>' +
          sandboxButton("restore", c.id, "sbRestoreProject", 'data-sb-agent-id="' + esc(promptState.agentId) + '"') +
          '</div>';
      }).join("");
  return '<div class="sb-choice-panel" id="sb-choice-panel" role="alertdialog">' +
    '<div class="sb-head"><strong>' + esc(t("sbChoiceRequiredTitle")) + '</strong>' +
    '<button type="button" data-sb-dismiss-choice="1">' + esc(t("sbClose")) + '</button></div>' +
    '<p>' + esc(t(bodyKey).replace("{name}", () => promptState.agentName || "")) + '</p>' +
    (hasBlocked ? '<p class="sb-warn">' + esc(t("sbChoiceBlockedWarn")) + '</p>' : "") +
    rows + '</div>';
}
function sandboxSidebar(d) {
  const owner = d.owner === user.id;
  const projects = d.sandboxes || [];
  const roster = activeThreadAgents(d);
  const assignedIds = new Set(projects.flatMap(p => p.agents || []));
  const participants = roster.filter(a => a.sandbox_profile || assignedIds.has(a.agent_id));
  const historyProjects = projects.filter(p => !(p.agents || []).length);
  if (!projects.length && !participants.length) return "";
  const participantName = id => {
    const r = roster.find(a => a.agent_id === id);
    return r?.display_name || r?.name || agents.find(a => a.id === id)?.name || id;
  };
  const currentRows = participants.map(a => {
    const cur = projects.find(p => (p.agents || []).includes(a.agent_id));
    const name = a.display_name || a.name || a.agent_id;
    if (!cur) {
      const canEnable = owner && sandboxConfig.enabled && sandboxConfig.profiles.some(pr => pr.enabled && !pr.revoked && pr.id === a.sandbox_profile);
      return '<div class="sb-row" data-sb-participant="' + esc(a.agent_id) + '">' +
        '<div class="sb-row-main"><strong>' + esc(name) + '</strong> · ' + esc(t("sbOffForThread")) + '</div>' +
        '<div class="sb-row-actions">' +
        (canEnable ? sandboxButton("enable", a.agent_id, "sbEnableAccess") : "") +
        '</div></div>';
    }
    const modeLabel = cur.mode === "shared"
      ? t("sbShared") + (cur.agents.length > 1 ? " (" + cur.agents.map(participantName).join(", ") + ")" : "")
      : t("sbDedicated");
    const policyLabel = t("sbGeneral") + " v" + cur.profile_revision + (cur.profile_network ? " · " + t(cur.profile_network === "packages" ? "sbPackages" : "sbHttps") : "");
    const { parts, hints } = sandboxProjectStatusParts(cur, name);
    const busyOrTransition = Boolean(cur.active_operation) || ["creating", "stopping", "deleting"].includes(cur.state);
    const canRecycle = owner && cur.state === "live" && !cur.active_operation && !cur.incident;
    const canDelete = owner && cur.state !== "deleting" && !busyOrTransition && cur.state !== "live";
    const moreKey = "cur:" + cur.id + ":" + a.agent_id;
    const moreActions = [];
    if (owner && cur.state !== "deleting") {
      if (sandboxConfig.enabled) {
        moreActions.push(sandboxButton("turnoff", a.agent_id, "sbTurnOff"));
        if (cur.mode === "dedicated") {
          moreActions.push(sandboxButton("share", a.agent_id, "sbJoinShared"));
        } else {
          moreActions.push(sandboxButton("enable", a.agent_id, "sbUseDedicated"));
        }
      }
      if (!cur.incident && !busyOrTransition) {
        const sel = sandboxSelections(cur);
        if (sel) moreActions.push(sel);
      }
      if (canDelete) {
        moreActions.push(sandboxButton("delete", cur.id));
      } else if (cur.state === "live" || busyOrTransition) {
        moreActions.push('<small class="sb-hint">' + esc(t("sbDeleteNeedStop")) + '</small>');
      }
    }
    const primaryActions = [];
    if (owner && cur.incident && cur.state !== "deleting") {
      primaryActions.push(sandboxButton("inspect", cur.id));
    } else if (canRecycle) {
      primaryActions.push(sandboxButton("recycle", cur.id));
    }
    const moreHtml = moreActions.length
      ? '<details class="sb-more" data-sb-more-key="' + esc(moreKey) + '"' + (sandboxMoreOpen.has(moreKey) ? " open" : "") + '>' +
        '<summary>' + esc(t("sbMore")) + '</summary><div class="sb-more-body">' + moreActions.join("") + '</div></details>'
      : "";
    return '<div class="sb-row" data-sb-participant="' + esc(a.agent_id) + '" data-sb-project="' + esc(cur.id) + '">' +
      '<div class="sb-row-main"><strong>' + esc(name) + '</strong> · ' + esc(modeLabel) +
      ' · ' + esc(parts.join(" · ")) +
      ' <span class="sb-pill">' + esc(policyLabel) + '</span>' +
      hints.map(h => '<small class="sb-hint">' + esc(h) + '</small>').join("") +
      moreHtml + '</div>' +
      '<div class="sb-row-actions">' + primaryActions.join("") + '</div></div>';
  }).join("");

  const historyHtml = historyProjects.length
    ? '<details class="sb-history" id="sb-history"' + (sandboxHistoryOpen.get(d.thread_id) ? " open" : "") + '>' +
      '<summary>' + esc(t("sbHistory")) + ' (' + historyProjects.length + ')</summary>' +
      historyProjects.map(p => {
        const who = p.dedicated_agent ? participantName(p.dedicated_agent) : t("sbShared");
        const ref = p.id.slice(0, 8);
        const recLabel = t("sbRecovery_" + (p.recovery || "unavailable"));
        const seedText = sandboxSeedBadge(p);
        const meta = [
          who,
          "#" + ref,
          formatFullTime(p.created),
          t("sbGeneral") + " v" + p.profile_revision,
          p.generation ? "g" + p.generation : null,
          seedText || null,
          p.failure ? t(p.failure) : null,
        ].filter(Boolean).join(" · ");
        const acts = [];
        if (owner && p.state !== "deleting") {
          if (p.incident) acts.push(sandboxButton("inspect", p.id));
          if (
            sandboxConfig.enabled &&
            p.recovery === "reusable" &&
            p.dedicated_agent &&
            roster.some(r => r.agent_id === p.dedicated_agent)
          ) {
            acts.push(sandboxButton("restore", p.id, "sbRestoreProject", 'data-sb-agent-id="' + esc(p.dedicated_agent) + '"'));
          }
          const stopped = !p.active_operation && !["live", "creating", "stopping", "deleting"].includes(p.state);
          if (stopped) acts.push(sandboxButton("delete", p.id));
        }
        return '<div class="sb-row" data-sb-history-project="' + esc(p.id) + '">' +
          '<span class="sb-row-main">' + esc(meta) +
          ' <span class="sb-pill' + (["inspection", "missing", "unavailable", "incompatible"].includes(p.recovery) ? " sb-pill-warn" : "") + '">' +
          esc(recLabel) + '</span></span>' +
          '<div class="sb-row-actions">' + acts.join("") + '</div></div>';
      }).join("") + '</details>'
    : "";

  return '<details class="panel-group sb-card" id="sb-panel"><summary>' +
    icon("sandbox") + esc(t("sbTitle")) + ' <small>' + projects.length + '</small></summary>' +
    '<div class="sb-projects-body"><button type="button" data-sb-view-files="1">' +
    esc(t("sbViewFiles")) + '</button>' +
    currentRows +
    sandboxChoicePanelHtml(d, projects) +
    sandboxConfirmHtml("thread/" + d.thread_id) +
    sandboxViewFilesHtml(d) +
    historyHtml + '</div></details>';
}
root.addEventListener("toggle", event => {
  const det = event.target;
  if (!(det instanceof HTMLDetailsElement)) return;
  if (det.id === "sb-policies") sandboxPoliciesOpen = det.open;
  if (det.id === "sb-history" && detail) sandboxHistoryOpen.set(detail.thread_id, det.open);
  if (det.dataset.sbMoreKey) {
    if (det.open) sandboxMoreOpen.add(det.dataset.sbMoreKey);
    else sandboxMoreOpen.delete(det.dataset.sbMoreKey);
  }
}, true);
root.addEventListener("change", event => {
  if (event.target.id === "sb-grant-toggle") {
    syncSandboxGrantState(event.target.form);
    return;
  }
  const aid = event.target.dataset.sbAgent;
  if (aid) {
    sandboxSelection.set(path() + "/" + aid, event.target.value);
    sandboxPendingConfirm.delete("compose/" + path());
    syncReasoningPicker();
  }
});
root.addEventListener("click", async event => {
  if (event.target.closest("[data-sb-open-policies]")) {
    sandboxPoliciesOpen = true;
    return;
  }
  if (event.target.closest("[data-sb-toggle-settings]")) {
    const p = path();
    sandboxAdvancedOpen.set(p, !sandboxAdvancedOpen.get(p));
    syncReasoningPicker();
    return;
  }
  if (event.target.closest("[data-sb-view-files]") && detail) {
    sandboxFilesOpen.set(detail.thread_id, !sandboxFilesOpen.get(detail.thread_id));
    draw();
    return;
  }
  if (event.target.closest("[data-sb-close-files]") && detail) {
    sandboxFilesOpen.set(detail.thread_id, false);
    draw();
    return;
  }
  if (event.target.closest("[data-sb-dismiss-choice]") && detail) {
    sandboxChoicePrompt.delete(detail.thread_id);
    draw();
    return;
  }
  const confirmNo = event.target.closest("[data-sb-confirm-no]");
  if (confirmNo) {
    const key = confirmNo.dataset.sbConfirmNo;
    sandboxPendingConfirm.delete(key);
    if (key.startsWith("compose/")) syncReasoningPicker();
    else draw();
    return;
  }
  const confirmYes = event.target.closest("[data-sb-confirm-yes]");
  if (confirmYes) {
    const key = confirmYes.dataset.sbConfirmYes;
    const item = sandboxPendingConfirm.get(key);
    if (!item) return;
    if (item.type === "compose_shared") {
      item.approved = true;
      $("#compose")?.requestSubmit();
      return;
    }
    confirmYes.disabled = true;
    try {
      if (item.type === "revoke") {
        await api("sandbox/profiles", "POST", item.payload);
      } else if (detail) {
        await api("tasks/" + detail.id + "/sandboxes", "POST", {
          request_id: item.requestId,
          ...item.payload,
        });
      }
      sandboxPendingConfirm.delete(key);
      if (detail) sandboxChoicePrompt.delete(detail.thread_id);
      await load();
    } catch (error) {
      sandboxPendingConfirm.delete(key);
      report(error);
    } finally {
      confirmYes.disabled = false;
    }
    return;
  }
  const button = event.target.closest("[data-sb-action]");
  if (!button) return;
  const action = button.dataset.sbAction, id = button.dataset.sbId;
  button.disabled = true;
  try {
    if (["create", "pause", "resume", "revoke"].includes(action)) {
      const profile = sandboxConfig.profiles.find(p => p.id === id);
      const payload = {
        action,
        profile: id || null,
        expected_revision: profile?.revision ?? sandboxConfig.profiles[0]?.revision ?? 0,
        network: $("#sb-network")?.value || "packages",
      };
      if (action === "revoke") {
        sandboxPendingConfirm.set("profiles", { type: "revoke", requestId: crypto.randomUUID(), payload });
        draw();
        return;
      }
      await api("sandbox/profiles", "POST", payload);
      await load();
      return;
    }
    if (!detail) return;
    const endpoint = "tasks/" + detail.id + "/sandboxes";
    const submit = (payload, reqId = crypto.randomUUID()) =>
      api(endpoint, "POST", { request_id: reqId, ...payload });
    const confirmKey = "thread/" + detail.thread_id;
    const roster = activeThreadAgents(detail);
    const nameFor = aid => roster.find(a => a.agent_id === aid)?.name || agents.find(a => a.id === aid)?.name || aid;

    if (action === "enable" || action === "turnoff" || action === "share" || action === "restore") {
      const agentId = action === "restore" ? button.dataset.sbAgentId : id;
      const mode = action === "turnoff" ? "none" : action === "share" ? "shared" : "dedicated";
      const explicitProject = action === "restore" ? id : null;
      const payload = {
        action: "assign",
        agent: agentId,
        mode,
        expected_revision: detail.sandbox_revision,
        confirmed: mode === "shared",
        ...(explicitProject ? { project: explicitProject } : {}),
      };
      if (mode === "shared") {
        const currentShared = (detail.sandboxes || []).find(p => p.mode === "shared" && (p.agents || []).length);
        const affected = [...new Set([...(currentShared?.agents || []), agentId])].map(nameFor).join(", ");
        sandboxPendingConfirm.set(confirmKey, {
          type: "assign_shared",
          requestId: crypto.randomUUID(),
          names: affected,
          payload,
        });
        draw();
        return;
      }
      try {
        await submit(payload);
        sandboxChoicePrompt.delete(detail.thread_id);
        await load();
      } catch (err) {
        if (err.message === "sandbox_choice_required" || err.message === "sandbox_history_unavailable") {
          await load();
          const freshInv = await api(endpoint);
          if (detail) detail.sandboxes = freshInv;
          sandboxChoicePrompt.set(detail.thread_id, {
            agentId,
            agentName: nameFor(agentId),
            blockedWarn: err.message === "sandbox_history_unavailable",
            unavailableOnly: err.message === "sandbox_history_unavailable",
          });
          if (err.message === "sandbox_history_unavailable") {
            sandboxHistoryOpen.set(detail.thread_id, true);
          }
          draw();
          return;
        }
        throw err;
      }
      return;
    }
    const project = (detail.sandboxes || []).find(s => s.id === id);
    if (!project) return;
    const opts = { project: id, expected_revision: project.revision };
    if (action === "capture") {
      const paths = prompt(t("sbSelection"))?.split(/[,\n]/).map(p => p.trim()).filter(Boolean);
      if (!paths?.length) return;
      await submit({ ...opts, action, paths });
      await load();
    } else if (action === "baseline" || action === "seed") {
      const source = prompt(t("sbSource"))?.trim();
      if (!source) return;
      await submit({ ...opts, action: "seed", baseline: action === "baseline", source_revision: source });
      await load();
    } else if (action === "inspect") {
      const result = await submit({ ...opts, action, incident: project.incident });
      if (!confirm(t("sbWarning") + "\n" + JSON.stringify(result.evidence) + "\n" + t("sbAck"))) return;
      await submit({ ...opts, action: "acknowledge", incident: project.incident, inspection: result.inspection, confirmed: true });
      await load();
    } else if (action === "delete" || action === "recycle") {
      const peerNames = (project.agents || []).map(nameFor).join(", ");
      sandboxPendingConfirm.set(confirmKey, {
        type: action,
        requestId: crypto.randomUUID(),
        shortRef: project.id.slice(0, 8),
        names: project.mode === "shared" ? peerNames : "",
        payload: { ...opts, action, confirmed: true },
      });
      draw();
    }
  } catch (error) { report(error); } finally { button.disabled = false; }
});
