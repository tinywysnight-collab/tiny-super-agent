// Localized Evaluations (#evals) controller, Trace harvest actions, and Agent Canary Rollout UI.

export function renderEditReleaseModeControl({ agent, t, esc }) {
  if (!agent) return "";
  const ro = agent.rollout || null;
  const candVer = ro?.candidate_version != null ? Number(ro.candidate_version) : null;
  const stableVer = Number(ro?.stable_version || agent.version || 1);
  const canaryPct = Math.max(0, Math.min(100, Math.round(Number(ro?.canary_percent ?? (ro?.canary_bps || 0) / 100))));
  const activeHintHtml =
    candVer != null
      ? '<small class="sb-hint" data-rollout-edit-active-hint>' +
        esc(
          t("rolloutEditActiveCandidateHint")
            .replace("{candidate}", String(candVer))
            .replace("{pct}", String(canaryPct))
            .replace("{stable}", String(stableVer)),
        ) +
        "</small>"
      : "";
  return (
    '<fieldset class="panel rollout-release-box" id="rollout-release-box" data-rollout-release-box>' +
    "<legend>" +
    esc(t("rolloutEditFieldset")) +
    "</legend>" +
    '<label for="agent-release-choice">' +
    esc(t("rolloutTrafficSplitLabel")) +
    '<select name="release_choice" id="agent-release-choice" data-release-choice>' +
    '<option value="promote" selected>' +
    esc(t("rolloutModePromote100")) +
    "</option>" +
    '<option value="draft">' +
    esc(t("rolloutModeDraft0")) +
    "</option>" +
    '<option value="canary:10">' +
    esc(t("rolloutModeCanary10")) +
    "</option>" +
    '<option value="canary:25">' +
    esc(t("rolloutModeCanary25")) +
    "</option>" +
    '<option value="canary:50">' +
    esc(t("rolloutModeCanary50")) +
    "</option>" +
    "</select></label>" +
    activeHintHtml +
    '<small class="sb-hint">' +
    esc(t("rolloutEditHint")) +
    "</small></fieldset>"
  );
}

export function renderAgentRolloutPanel({
  agent,
  rollout,
  admin,
  selectedHistoryVersion,
  t,
  esc,
  icon,
  fmt,
}) {
  if (!agent) return "";
  const ro = rollout || agent.rollout || {
    stable_version: agent.version,
    candidate_version: null,
    canary_bps: 0,
    canary_percent: 0,
    auto_rollback: true,
    last_rollback_reason: null,
    last_rollback_version: null,
  };
  const stableVer = Number(ro.stable_version || agent.version || 1);
  const candVer = ro.candidate_version != null ? Number(ro.candidate_version) : null;
  const canaryPct = Math.max(0, Math.min(100, Math.round(Number(ro.canary_percent ?? (ro.canary_bps || 0) / 100))));
  const stablePct = candVer != null && canaryPct > 0 ? 100 - canaryPct : 100;

  let splitText = "";
  if (candVer != null && canaryPct > 0) {
    splitText = t("rolloutSplitSummaryCanary")
      .replace("{stablePct}", String(stablePct))
      .replace("{stable}", String(stableVer))
      .replace("{canaryPct}", String(canaryPct))
      .replace("{candidate}", String(candVer));
  } else if (candVer != null) {
    splitText = t("rolloutSplitSummaryDraft")
      .replace("{stable}", String(stableVer))
      .replace("{candidate}", String(candVer));
  } else {
    splitText = t("rolloutSplitSummaryFull").replace("{stable}", String(stableVer));
  }

  const pausedAlertHtml =
    ro.last_rollback_reason === "error_spike"
      ? '<div class="rollout-paused-alert" data-rollout-paused-alert role="status">' +
        icon("alert") +
        "<span>" +
        esc(
          t("rolloutAutoPausedBanner")
            .replace("{version}", String(ro.last_rollback_version || candVer || ""))
            .replace("{stable}", String(stableVer)),
        ) +
        "</span></div>"
      : "";

  const quickButtonsHtml =
    admin && candVer != null
      ? '<div class="rollout-quick-bar" data-rollout-quick>' +
        '<span class="rollout-quick-label">' +
        esc(t("rolloutQuickTrafficLabel")) +
        " (v" +
        esc(candVer) +
        "):</span>" +
        '<div class="rollout-quick-buttons">' +
        '<button type="button" class="rollout-pct-btn' +
        (canaryPct === 0 ? " is-active" : "") +
        '" data-rollout-set="pause" data-agent-id="' +
        esc(agent.id) +
        '">' +
        esc(t("rolloutPauseBtn")) +
        "</button>" +
        [10, 25, 50]
          .map(
            (pct) =>
              '<button type="button" class="rollout-pct-btn' +
              (canaryPct === pct ? " is-active" : "") +
              '" data-rollout-set="canary:' +
              pct +
              '" data-agent-id="' +
              esc(agent.id) +
              '">' +
              pct +
              "%</button>",
          )
          .join("") +
        '<button type="button" class="rollout-pct-btn primary-action" data-rollout-set="promote" data-agent-id="' +
        esc(agent.id) +
        '">' +
        esc(t("rolloutPromoteBtn")) +
        "</button></div></div>"
      : "";

  const autoRollbackHtml = admin
    ? '<label class="rollout-auto-toggle">' +
      '<input type="checkbox" id="rollout-auto-rollback" data-rollout-auto-toggle="' +
      esc(agent.id) +
      '"' +
      (ro.auto_rollback !== false ? " checked" : "") +
      "> <span>" +
      esc(t("rolloutAutoRollbackToggle")) +
      "</span></label>"
    : "";

  const versions =
    Array.isArray(rollout?.version_details) && rollout.version_details.length
      ? rollout.version_details
      : Array.isArray(ro?.versions) && ro.versions.length
        ? ro.versions.map((vn) =>
            typeof vn === "object" && vn !== null
              ? vn
              : {
                  version: Number(vn),
                  model: Number(vn) === stableVer ? agent.effective_model || "" : "",
                  completed_runs: 0,
                  failed_runs: 0,
                },
          )
        : [
            {
              version: stableVer,
              model: agent.effective_model || "",
              completed_runs: 0,
              failed_runs: 0,
              is_stable: true,
              is_candidate: false,
            },
          ];

  const versionRowsHtml =
    '<div class="rollout-version-list" data-rollout-versions>' +
    versions
      .map((v) => {
        const verNum = Number(v.version);
        const isStable = verNum === stableVer;
        const isCand = candVer != null && verNum === candVer;
        const badges = [
          isStable
            ? '<span class="rollout-badge is-stable" data-rollout-stable-badge>' +
              esc(t("rolloutStableBadge")) +
              "</span>"
            : "",
          isCand
            ? '<span class="rollout-badge is-candidate" data-rollout-candidate-badge>' +
              esc(t("rolloutCandidateBadge")) +
              " · " +
              esc(canaryPct) +
              "%</span>"
            : "",
        ]
          .filter(Boolean)
          .join(" ");
        const statsText = t("rolloutStatsSummary")
          .replace("{completed}", fmt(Number(v.completed_runs || 0)))
          .replace("{failed}", fmt(Number(v.failed_runs || 0)));
        return (
          '<div class="rollout-version-item" data-rollout-version="' +
          esc(verNum) +
          '">' +
          '<div class="rollout-version-head"><strong>v' +
          esc(verNum) +
          "</strong> " +
          badges +
          (v.model ? ' <small class="rollout-version-model">' + esc(v.model) + "</small>" : "") +
          "</div>" +
          '<small class="rollout-version-stats">' +
          esc(statsText) +
          "</small></div>"
        );
      })
      .join("") +
    "</div>";

  const defaultRollbackVer =
    selectedHistoryVersion && versions.some((v) => String(v.version) === String(selectedHistoryVersion))
      ? String(selectedHistoryVersion)
      : String(versions.find((v) => Number(v.version) !== stableVer)?.version ?? stableVer);

  const historyControlHtml =
    admin && versions.length > 1
      ? '<div class="rollout-history-bar" data-rollout-history-bar>' +
        '<label for="rollout-history-select">' +
        esc(t("rolloutHistoryLabel")) +
        "</label>" +
        '<div class="rollout-history-controls">' +
        '<select id="rollout-history-select" data-rollout-history-select="' +
        esc(agent.id) +
        '">' +
        versions
          .map(
            (v) =>
              '<option value="' +
              esc(v.version) +
              '"' +
              (String(v.version) === defaultRollbackVer ? " selected" : "") +
              ">v" +
              esc(v.version) +
              (v.model ? " · " + esc(v.model) : "") +
              "</option>",
          )
          .join("") +
        "</select>" +
        '<button type="button" id="rollout-switch-stable-btn" data-rollout-switch-stable="' +
        esc(agent.id) +
        '">' +
        esc(t("rolloutRollbackActionBtn")) +
        "</button></div></div>"
      : "";

  return (
    '<section class="panel rollout-panel" data-agent-rollout-panel="' +
    esc(agent.id) +
    '">' +
    "<h2>" +
    esc(t("rolloutPanelHeading")) +
    "</h2>" +
    pausedAlertHtml +
    '<div class="rollout-split-card">' +
    '<div class="rollout-split-header"><span>' +
    esc(t("rolloutTrafficSplitLabel")) +
    '</span><strong data-rollout-split-summary>' +
    esc(splitText) +
    "</strong></div>" +
    '<div class="rollout-split-bar" aria-hidden="true">' +
    '<span class="rollout-bar-stable" style="width:' +
    esc(stablePct) +
    '%"></span>' +
    (candVer != null && canaryPct > 0
      ? '<span class="rollout-bar-canary" style="width:' + esc(canaryPct) + '%"></span>'
      : "") +
    "</div></div>" +
    quickButtonsHtml +
    autoRollbackHtml +
    versionRowsHtml +
    historyControlHtml +
    "</section>"
  );
}

export function createEvalsController({
  api,
  t,
  esc,
  icon,
  fmt,
  usd,
  report,
  onRedraw,
  onNavigateAgent,
}) {
  let overview = { suites: [], runs: [], builtin_seed_count: 5, can_manage: false };
  let candidates = [];
  let activeSuiteId = "";
  let suiteDetail = null;
  let activeRunId = "";
  let runDetail = null;
  let flashKey = "";
  let loadSeq = 0;
  const agentVersionsCache = new Map();

  let newSuiteDraft = { name: "", description: "" };
  let editingCaseId = "";
  let caseDraft = emptyCaseDraft();
  let runnerDraft = emptyRunnerDraft();

  function emptyCaseDraft() {
    return {
      title: "",
      execution_mode: "act",
      prompt: "",
      rubric: "",
      must_contain: "",
      must_call_tools: "",
      forbid_tools: "",
      expected_status: "completed",
      min_rubric_score: "0.7",
      extra_assertions: null,
      seed_files: null,
      recorded_tools: null,
      dirty: false,
    };
  }

  function emptyRunnerDraft() {
    return {
      trials_k: "1",
      tool_mode: "live",
      enable_b: false,
      a_agent_id: "",
      a_version: "",
      a_model_connection: "",
      b_agent_id: "",
      b_version: "",
      b_model_connection: "",
    };
  }

  function reset() {
    loadSeq++;
    overview = { suites: [], runs: [], builtin_seed_count: 5, can_manage: false };
    candidates = [];
    activeSuiteId = "";
    suiteDetail = null;
    activeRunId = "";
    runDetail = null;
    flashKey = "";
    agentVersionsCache.clear();
    newSuiteDraft = { name: "", description: "" };
    editingCaseId = "";
    caseDraft = emptyCaseDraft();
    runnerDraft = emptyRunnerDraft();
  }

  async function ensureAgentVersions(agentId) {
    if (!agentId) return [];
    if (agentVersionsCache.has(agentId)) return agentVersionsCache.get(agentId);
    try {
      const ro = await api("agents/" + encodeURIComponent(agentId) + "/rollout");
      const list = Array.isArray(ro?.version_details)
        ? ro.version_details
        : Array.isArray(ro?.versions)
          ? ro.versions.map((vn) => (typeof vn === "object" && vn !== null ? vn : { version: Number(vn) }))
          : [];
      agentVersionsCache.set(agentId, list);
      return list;
    } catch {
      return [];
    }
  }

  async function refresh({ agents = [], isAdmin = false } = {}) {
    const seq = ++loadSeq;
    const prevSnap = JSON.stringify([overview, candidates, suiteDetail, runDetail]);
    const [ov, candResp] = await Promise.all([
      api("evals"),
      isAdmin ? api("evals/candidates").catch(() => ({ items: [] })) : { items: [] },
    ]);
    if (seq !== loadSeq) return false;
    overview = ov || { suites: [], runs: [], builtin_seed_count: 5, can_manage: false };
    candidates = Array.isArray(candResp?.items) ? candResp.items : [];

    const suites = overview.suites || [];
    if (!activeSuiteId || !suites.some((s) => s.id === activeSuiteId)) {
      activeSuiteId = suites[0]?.id || "";
    }
    const runs = overview.runs || [];
    if (!activeRunId || !runs.some((r) => r.id === activeRunId)) {
      activeRunId = runs[0]?.id || "";
    }

    const defaultAgentId = agents[0]?.id || "";
    if (!runnerDraft.a_agent_id && defaultAgentId) runnerDraft.a_agent_id = defaultAgentId;
    if (!runnerDraft.b_agent_id && defaultAgentId) runnerDraft.b_agent_id = defaultAgentId;

    const [sDet, rDet] = await Promise.all([
      activeSuiteId ? api("evals/suites/" + encodeURIComponent(activeSuiteId)).catch(() => null) : null,
      activeRunId ? api("evals/runs/" + encodeURIComponent(activeRunId)).catch(() => null) : null,
      runnerDraft.a_agent_id ? ensureAgentVersions(runnerDraft.a_agent_id) : null,
      runnerDraft.b_agent_id && runnerDraft.b_agent_id !== runnerDraft.a_agent_id
        ? ensureAgentVersions(runnerDraft.b_agent_id)
        : null,
    ]);
    if (seq !== loadSeq) return false;
    suiteDetail = sDet;
    runDetail = rDet;
    return prevSnap !== JSON.stringify([overview, candidates, suiteDetail, runDetail]);
  }

  async function harvestTarget(payload) {
    const res = await api("evals/harvest", "POST", payload);
    if (res?.suite?.id) {
      activeSuiteId = res.suite.id;
    }
    flashKey = "evalHarvestSuccess";
    return res;
  }

  function populateCaseDraftFromCase(c) {
    const ass = c.assertions || {};
    const extraAss = {};
    if (Array.isArray(ass.must_not_contain)) extraAss.must_not_contain = [...ass.must_not_contain];
    if (Object.hasOwn(ass, "require_export")) extraAss.require_export = Boolean(ass.require_export);
    if (ass.max_tool_failures != null) extraAss.max_tool_failures = Number(ass.max_tool_failures);
    if (ass.min_judge_confidence != null) {
      extraAss.min_judge_confidence = Number(ass.min_judge_confidence);
    }
    editingCaseId = String(c.id || "");
    caseDraft = {
      title: String(c.title || ""),
      execution_mode: c.execution_mode === "plan" ? "plan" : "act",
      prompt: String(c.prompt || ""),
      rubric: String(c.rubric || ""),
      must_contain: Array.isArray(ass.must_contain) ? ass.must_contain.join(", ") : "",
      must_call_tools: Array.isArray(ass.must_call_tools) ? ass.must_call_tools.join(", ") : "",
      forbid_tools: Array.isArray(ass.forbid_tools) ? ass.forbid_tools.join(", ") : "",
      expected_status: String(ass.expected_status || "completed"),
      min_rubric_score: String(ass.min_rubric_score ?? 0.7),
      extra_assertions: extraAss,
      seed_files: Array.isArray(c.seed_files) ? c.seed_files : null,
      recorded_tools: Array.isArray(c.recorded_tools) ? c.recorded_tools : null,
      dirty: false,
    };
  }

  function splitCsv(raw) {
    return String(raw || "")
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function renderTargetPicker(prefix, labelKey, agents, chatConnections) {
    const selAgentId = runnerDraft[prefix + "_agent_id"] || agents[0]?.id || "";
    const selVer = runnerDraft[prefix + "_version"] || "";
    const selConn = runnerDraft[prefix + "_model_connection"] || "";
    const knownVersions = agentVersionsCache.get(selAgentId) || [];
    const agentObj = agents.find((a) => a.id === selAgentId);
    const getVerNum = (v) => Number(typeof v === "object" && v !== null ? v.version : v);
    const rolloutVerNums = Array.isArray(agentObj?.rollout?.versions)
      ? agentObj.rollout.versions.map(getVerNum).filter((n) => Number.isFinite(n) && n >= 1)
      : [];
    const cachedVerNums = knownVersions
      .map(getVerNum)
      .filter((n) => Number.isFinite(n) && n >= 1);
    const maxKnown = Math.max(
      Number(agentObj?.version || 1),
      Number(agentObj?.rollout?.candidate_version || 0),
      ...rolloutVerNums,
      ...cachedVerNums,
    );
    const versionNums = cachedVerNums.length
      ? cachedVerNums
      : rolloutVerNums.length
        ? rolloutVerNums
        : Array.from({ length: maxKnown }, (_, idx) => maxKnown - idx);

    return (
      '<div class="eval-target-card" data-eval-target="' +
      esc(prefix) +
      '">' +
      "<strong>" +
      esc(t(labelKey)) +
      "</strong>" +
      '<div class="eval-target-grid">' +
      "<label>" +
      esc(t("evalTargetAgentLabel")) +
      '<select name="' +
      esc(prefix) +
      '_agent_id" data-eval-runner-field="' +
      esc(prefix) +
      '_agent_id">' +
      agents
        .map(
          (ag) =>
            '<option value="' +
            esc(ag.id) +
            '"' +
            (ag.id === selAgentId ? " selected" : "") +
            ">" +
            esc(ag.name) +
            " (v" +
            esc(ag.version) +
            ")</option>",
        )
        .join("") +
      "</select></label>" +
      "<label>" +
      esc(t("evalTargetVersionLabel")) +
      '<select name="' +
      esc(prefix) +
      '_version" data-eval-runner-field="' +
      esc(prefix) +
      '_version">' +
      '<option value=""' +
      (!selVer ? " selected" : "") +
      ">" +
      esc(t("evalTargetVersionActive")) +
      "</option>" +
      versionNums
        .map(
          (vNum) =>
            '<option value="' +
            esc(vNum) +
            '"' +
            (String(vNum) === String(selVer) ? " selected" : "") +
            ">v" +
            esc(vNum) +
            "</option>",
        )
        .join("") +
      "</select></label>" +
      "<label>" +
      esc(t("evalTargetModelLabel")) +
      '<select name="' +
      esc(prefix) +
      '_model_connection" data-eval-runner-field="' +
      esc(prefix) +
      '_model_connection">' +
      '<option value=""' +
      (!selConn ? " selected" : "") +
      ">" +
      esc(t("evalTargetModelBound")) +
      "</option>" +
      chatConnections
        .map(
          (c) =>
            '<option value="' +
            esc(c.id) +
            '"' +
            (c.id === selConn ? " selected" : "") +
            ">" +
            esc(c.name) +
            " · " +
            esc(c.model) +
            "</option>",
        )
        .join("") +
      "</select></label></div></div>"
    );
  }

  function renderRunReport(canManage, agents = []) {
    if (!runDetail) return "";
    const r = runDetail;
    const k = Number(r.trials_k || 1);
    const sum = r.summary || {};
    const variants = sum.variants || {};
    const hasB = Boolean(r.target_b);
    const vKeys = hasB ? ["a", "b"] : ["a"];
    const pct = (val) => (val == null ? "—" : Math.round(Number(val) * 1000) / 10 + "%");

    const targetBAgent = hasB && r.target_b?.agent_id
      ? agents.find((ag) => ag.id === r.target_b.agent_id)
      : null;
    const targetBStableVer = Number(
      targetBAgent?.rollout?.stable_version ?? targetBAgent?.version ?? 0,
    );
    const isTargetBAlreadyStable =
      Boolean(targetBAgent) && Number(r.target_b?.version) === targetBStableVer;
    const canCanaryB = !isTargetBAlreadyStable;
    const canPromoteB =
      !isTargetBAlreadyStable || Boolean(targetBAgent?.rollout?.candidate_version != null);

    const canPromoteCandidateB =
      canManage &&
      hasB &&
      r.target_b?.agent_id &&
      r.target_b?.version &&
      (canCanaryB || canPromoteB) &&
      (!r.target_a ||
        r.target_b.agent_id !== r.target_a.agent_id ||
        Number(r.target_b.version) !== Number(r.target_a.version));

    const promoteBarHtml = canPromoteCandidateB
      ? '<div class="eval-promote-bar" data-eval-promote-bar>' +
        (canCanaryB
          ? '<button type="button" id="eval-rollout-b-10" data-eval-promote-action="canary10" data-target-agent="' +
            esc(r.target_b.agent_id) +
            '" data-target-version="' +
            esc(r.target_b.version) +
            '">' +
            esc(t("evalRolloutCandidate10Btn")) +
            " (" +
            esc(r.target_b.agent_name || r.target_b.agent_id) +
            " v" +
            esc(r.target_b.version) +
            ")</button>"
          : "") +
        (canPromoteB
          ? '<button type="button" id="eval-promote-b-100" class="primary-action" data-eval-promote-action="promote100" data-target-agent="' +
            esc(r.target_b.agent_id) +
            '" data-target-version="' +
            esc(r.target_b.version) +
            '">' +
            icon("check") +
            esc(t("evalPromoteCandidate100Btn")) +
            " (" +
            esc(r.target_b.agent_name || r.target_b.agent_id) +
            " v" +
            esc(r.target_b.version) +
            ")</button>"
          : "") +
        "</div>"
      : "";

    const variantCardsHtml =
      '<div class="eval-variant-cards">' +
      vKeys
        .map((vk) => {
          const tgt = vk === "b" ? r.target_b : r.target_a;
          const vs = variants[vk] || {};
          const inconcCnt = Number(vs.trials_inconclusive || 0);
          const pinnedRevHtml =
            tgt?.model_revision != null
              ? ' <span class="pill" data-eval-pinned-revision="' +
                esc(tgt.model_revision) +
                '">' +
                esc(t("evalPinnedRevBadge").replace("{rev}", String(tgt.model_revision))) +
                "</span>"
              : "";
          return (
            '<div class="eval-variant-card" data-eval-variant-summary="' +
            esc(vk) +
            '">' +
            '<div class="eval-variant-title"><strong>' +
            esc((vk === "b" ? "B · " : "A · ") + (tgt?.label || vk.toUpperCase())) +
            "</strong>" +
            pinnedRevHtml +
            "</div>" +
            '<div class="eval-kpi-grid">' +
            '<div class="eval-kpi"><span>' +
            esc(t("evalPassPowK").replace("{k}", String(k))) +
            '</span><strong data-eval-pass-pow-k="' +
            esc(vk) +
            '">' +
            esc(pct(vs.pass_pow_k)) +
            "</strong></div>" +
            '<div class="eval-kpi"><span>' +
            esc(t("evalPassAtK").replace("{k}", String(k))) +
            '</span><strong data-eval-pass-at-k="' +
            esc(vk) +
            '">' +
            esc(pct(vs.pass_at_k)) +
            "</strong></div>" +
            '<div class="eval-kpi"><span>' +
            esc(t("evalMetricTrialPass")) +
            "</span><strong>" +
            esc(fmt(Number(vs.trials_passed || 0)) + " / " + fmt(Number(vs.trials_completed || 0))) +
            "</strong></div>" +
            (inconcCnt > 0
              ? '<div class="eval-kpi" data-eval-inconclusive-kpi="' +
                esc(vk) +
                '"><span>' +
                esc(t("evalMetricInconclusive")) +
                "</span><strong>" +
                esc(fmt(inconcCnt)) +
                "</strong></div>"
              : "") +
            '<div class="eval-kpi"><span>' +
            esc(t("evalMetricRubric")) +
            "</span><strong>" +
            esc(vs.avg_rubric_score != null ? Number(vs.avg_rubric_score).toFixed(2) : "—") +
            "</strong></div>" +
            '<div class="eval-kpi"><span>' +
            esc(t("evalMetricLatency")) +
            "</span><strong>" +
            esc(fmt(Number(vs.avg_duration_ms || 0)) + " ms") +
            "</strong></div>" +
            '<div class="eval-kpi"><span>' +
            esc(t("evalMetricCacheHit")) +
            "</span><strong>" +
            esc(pct(vs.cache_hit_ratio)) +
            "</strong></div>" +
            '<div class="eval-kpi"><span>' +
            esc(t("evalMetricCost")) +
            "</span><strong>" +
            esc(usd(Number(vs.estimated_usd || 0))) +
            "</strong></div>" +
            "</div></div>"
          );
        })
        .join("") +
      "</div>";

    const results = Array.isArray(r.results) ? r.results : [];
    const resultsHtml = results.length
      ? '<div class="eval-trial-list" data-eval-trial-results>' +
        results
          .map((tr) => {
            const isInconclusive = tr.judge_source === "inconclusive";
            const jKey = "evalJudge_" + (tr.judge_source || "assertions");
            const jLabel = t(jKey) !== jKey ? t(jKey) : tr.judge_source;
            const verdictClass = tr.passed
              ? "is-pass"
              : isInconclusive
                ? "is-inconclusive"
                : "is-fail";
            const verdictKey = tr.passed
              ? "evalTrialPassed"
              : isInconclusive
                ? "evalTrialInconclusive"
                : "evalTrialFailed";
            const failedChecks = (Array.isArray(tr.assertion_details) ? tr.assertion_details : [])
              .filter((d) => !d.passed)
              .map((d) => d.check + " (" + d.detail + ")")
              .join("; ");
            return (
              '<article class="eval-trial-row" data-eval-trial-passed="' +
              esc(tr.passed ? "true" : "false") +
              '"' +
              (isInconclusive ? ' data-eval-trial-inconclusive="true"' : "") +
              ">" +
              '<div class="eval-trial-head">' +
              '<span class="eval-verdict-pill ' +
              verdictClass +
              '">' +
              esc(t(verdictKey)) +
              "</span>" +
              "<strong>[" +
              esc(String(tr.variant || "a").toUpperCase()) +
              " #" +
              esc(tr.trial_index) +
              "] " +
              esc(tr.case_title) +
              "</strong>" +
              '<span class="eval-judge-pill" data-judge-source="' +
              esc(tr.judge_source || "") +
              '">' +
              esc(jLabel) +
              (tr.rubric_score != null ? " · " + Number(tr.rubric_score).toFixed(2) : "") +
              "</span>" +
              "<small>" +
              esc(fmt(Number(tr.duration_ms || 0))) +
              " ms</small></div>" +
              (failedChecks
                ? '<p class="eval-trial-failure">' + esc(failedChecks) + "</p>"
                : "") +
              (tr.reply_excerpt
                ? '<p class="eval-trial-excerpt">' + esc(tr.reply_excerpt) + "</p>"
                : "") +
              "</article>"
            );
          })
          .join("") +
        "</div>"
      : "";

    return (
      '<div class="eval-report-box" data-eval-active-report="' +
      esc(r.id) +
      '">' +
      '<div class="eval-report-header"><div><strong>' +
      esc(r.suite_name) +
      '</strong> · <span class="pill ' +
      esc(r.status) +
      '" data-eval-run-status="' +
      esc(r.status) +
      '">' +
      esc(t(r.status)) +
      "</span> · <small>k=" +
      esc(k) +
      " · " +
      esc(fmt(Number(sum.completed_trials || 0)) + "/" + fmt(Number(sum.total_trials || 0))) +
      "</small>" +
      (sum.suite_digest
        ? ' · <small data-eval-suite-digest="' +
          esc(sum.suite_digest) +
          '">' +
          esc(t("evalSuiteDigestBadge").replace("{digest}", String(sum.suite_digest).slice(0, 8))) +
          "</small>"
        : "") +
      "</div>" +
      (canManage && ["queued", "running"].includes(r.status)
        ? '<button type="button" data-eval-cancel-run="' +
          esc(r.id) +
          '">' +
          esc(t("evalCancelRunBtn")) +
          "</button>"
        : "") +
      "</div>" +
      promoteBarHtml +
      variantCardsHtml +
      resultsHtml +
      "</div>"
    );
  }

  function render({ agents = [], catalog = {}, admin = false }) {
    const canManage = Boolean(admin || overview?.can_manage);
    const suites = overview?.suites || [];
    const runs = overview?.runs || [];
    const hasSeedSuites = suites.some((s) => s.source === "seed");
    const chatConns = (catalog.model_connections || []).filter(
      (c) => !c.kind || c.kind === "chat",
    );

    const flashHtml = flashKey
      ? '<div class="eval-flash-banner" data-eval-flash role="status">' +
        icon("check") +
        "<span>" +
        esc(t(flashKey)) +
        "</span></div>"
      : "";

    const seedBannerHtml = canManage
      ? '<section class="panel eval-seed-banner" data-eval-seed-banner>' +
        "<div><h2>" +
        esc(t("evalSeedBannerTitle")) +
        "</h2><p>" +
        esc(t("evalSeedBannerDesc")) +
        "</p></div>" +
        '<button type="button" id="eval-import-seeds-btn" class="primary-action" data-eval-import-seeds>' +
        icon("download") +
        esc(t(hasSeedSuites ? "evalRefreshSeedsBtn" : "evalImportSeedsBtn")) +
        "</button></section>"
      : '<p class="read-only-note" data-evals-readonly>' + esc(t("evalsReadOnlyNotice")) + "</p>";

    const candidatesHtml = canManage
      ? '<section class="panel eval-candidates-panel" data-eval-candidates-panel>' +
        "<h2>" +
        esc(t("evalCandidatesHeading")) +
        "</h2><p class=\"settings-intro\">" +
        esc(t("evalCandidatesIntro")) +
        "</p>" +
        (candidates.length
          ? '<div class="eval-candidate-list">' +
            candidates
              .map(
                (c) =>
                  '<div class="eval-candidate-row" data-eval-candidate="' +
                  esc(c.task_id) +
                  '">' +
                  '<div class="eval-candidate-info">' +
                  '<a href="#thread/' +
                  esc(encodeURIComponent(c.thread_id)) +
                  '"><strong>' +
                  esc(c.title) +
                  "</strong></a> " +
                  "<small>" +
                  esc(c.agent_name) +
                  " v" +
                  esc(c.version) +
                  "</small>" +
                  '<div class="eval-signal-badges">' +
                  (c.signals || [])
                    .map((sig) => {
                      const sk = "evalSignal_" + sig;
                      return (
                        '<span class="eval-signal-pill" data-eval-signal="' +
                        esc(sig) +
                        '">' +
                        esc(t(sk) !== sk ? t(sk) : sig) +
                        "</span>"
                      );
                    })
                    .join("") +
                  (c.already_harvested
                    ? '<span class="eval-harvested-pill">' + esc(t("evalHarvestedBadge")) + "</span>"
                    : "") +
                  "</div></div>" +
                  '<button type="button" data-eval-harvest-task="' +
                  esc(c.task_id) +
                  '">' +
                  esc(t("evalHarvestBtn")) +
                  "</button></div>",
              )
              .join("") +
            "</div>"
          : '<p class="empty">' + esc(t("evalCandidatesEmpty")) + "</p>") +
        "</section>"
      : "";

    const suitesHtml =
      '<section class="panel eval-suites-panel" data-eval-suites-panel>' +
      '<div class="eval-suites-header"><h2>' +
      esc(t("evalSuitesHeading")) +
      "</h2>" +
      (canManage
        ? '<form id="eval-new-suite-form" class="eval-new-suite-form">' +
          '<input id="eval-new-suite-name" name="name" value="' +
          esc(newSuiteDraft.name) +
          '" placeholder="' +
          esc(t("evalNewSuitePlaceholder")) +
          '" maxlength="180" required>' +
          '<input id="eval-new-suite-desc" name="description" value="' +
          esc(newSuiteDraft.description) +
          '" placeholder="' +
          esc(t("evalNewSuiteDescPlaceholder")) +
          '" maxlength="400">' +
          '<button type="submit" id="eval-create-suite-btn">' +
          icon("plus") +
          esc(t("evalCreateSuiteBtn")) +
          "</button></form>"
        : "") +
      "</div>" +
      (suites.length
        ? '<div class="eval-suite-tabs" role="tablist">' +
          suites
            .map((s) => {
              const srcKey = "evalSuiteSource_" + (s.source || "custom");
              const isAct = s.id === activeSuiteId;
              return (
                '<button type="button" role="tab" aria-selected="' +
                (isAct ? "true" : "false") +
                '" class="eval-suite-tab' +
                (isAct ? " is-active" : "") +
                '" data-eval-select-suite="' +
                esc(s.id) +
                '">' +
                "<strong>" +
                esc(s.name) +
                "</strong> " +
                '<span class="eval-source-badge">' +
                esc(t(srcKey) !== srcKey ? t(srcKey) : s.source) +
                "</span> " +
                "<small>" +
                esc(t("evalCaseCount").replace("{n}", fmt(Number(s.case_count || 0)))) +
                "</small></button>"
              );
            })
            .join("") +
          "</div>"
        : '<p class="empty" data-eval-no-suites>' + esc(t("evalNoSuites")) + "</p>") +
      (suiteDetail
        ? '<div class="eval-suite-detail" data-eval-suite-detail="' +
          esc(suiteDetail.id) +
          '">' +
          '<div class="eval-suite-meta"><p>' +
          esc(suiteDetail.description || "") +
          "</p>" +
          (canManage
            ? '<button type="button" class="memory-delete-btn" data-eval-delete-suite="' +
              esc(suiteDetail.id) +
              '">' +
              esc(t("evalDeleteSuiteBtn")) +
              "</button>"
            : "") +
          "</div>" +
          "<h3>" +
          esc(t("evalCasesHeading")) +
          "</h3>" +
          ((suiteDetail.cases || []).length
            ? '<div class="eval-case-list">' +
              suiteDetail.cases
                .map(
                  (c) =>
                    '<article class="eval-case-card" data-eval-case="' +
                    esc(c.id) +
                    '">' +
                    '<div class="eval-case-head"><div><strong>' +
                    esc(c.title) +
                    '</strong> <span class="pill">' +
                    esc(c.execution_mode === "plan" ? t("executionModePlan") : t("executionModeAct")) +
                    "</span></div>" +
                    (canManage
                      ? '<div class="eval-case-actions">' +
                        '<button type="button" data-eval-edit-case="' +
                        esc(c.id) +
                        '">' +
                        esc(t("evalCaseEditBtn")) +
                        "</button>" +
                        '<button type="button" class="memory-delete-btn" data-eval-delete-case="' +
                        esc(c.id) +
                        '">' +
                        esc(t("evalCaseDeleteBtn")) +
                        "</button></div>"
                      : "") +
                    "</div>" +
                    '<p class="eval-case-prompt">' +
                    esc(c.prompt) +
                    "</p>" +
                    (c.rubric ? '<small class="eval-case-rubric">' + esc(c.rubric) + "</small>" : "") +
                    "</article>",
                )
                .join("") +
              "</div>"
            : '<p class="empty">' + esc(t("evalNoCases")) + "</p>") +
          (canManage
            ? '<form id="eval-case-form" class="eval-case-form" data-eval-case-form>' +
              '<div class="eval-case-form-head"><h3>' +
              esc(t(editingCaseId ? "evalEditCaseHeading" : "evalNewCaseHeading")) +
              "</h3>" +
              (caseDraft.dirty
                ? '<span class="memory-unsaved-pill" data-eval-case-unsaved>' +
                  esc(t("evalUnsavedDraftBadge")) +
                  "</span>"
                : "") +
              "</div>" +
              '<div class="eval-form-row">' +
              "<label>" +
              esc(t("evalCaseTitleLabel")) +
              '<input id="eval-case-title" name="title" value="' +
              esc(caseDraft.title) +
              '" placeholder="' +
              esc(t("evalCaseTitlePlaceholder")) +
              '" maxlength="240" required></label>' +
              "<label>" +
              esc(t("evalCaseModeLabel")) +
              '<select id="eval-case-mode" name="execution_mode">' +
              '<option value="act"' +
              (caseDraft.execution_mode === "act" ? " selected" : "") +
              ">" +
              esc(t("executionModeAct")) +
              "</option>" +
              '<option value="plan"' +
              (caseDraft.execution_mode === "plan" ? " selected" : "") +
              ">" +
              esc(t("executionModePlan")) +
              "</option></select></label></div>" +
              "<label>" +
              esc(t("evalCasePromptLabel")) +
              '<textarea id="eval-case-prompt" name="prompt" rows="3" placeholder="' +
              esc(t("evalCasePromptPlaceholder")) +
              '" required>' +
              esc(caseDraft.prompt) +
              "</textarea></label>" +
              "<label>" +
              esc(t("evalCaseRubricLabel")) +
              '<textarea id="eval-case-rubric" name="rubric" rows="2" placeholder="' +
              esc(t("evalCaseRubricPlaceholder")) +
              '">' +
              esc(caseDraft.rubric) +
              "</textarea></label>" +
              '<div class="eval-form-row">' +
              "<label>" +
              esc(t("evalCaseMustContainLabel")) +
              '<input id="eval-case-must-contain" name="must_contain" value="' +
              esc(caseDraft.must_contain) +
              '"></label>' +
              "<label>" +
              esc(t("evalCaseMustCallLabel")) +
              '<input id="eval-case-must-call" name="must_call_tools" value="' +
              esc(caseDraft.must_call_tools) +
              '"></label>' +
              "<label>" +
              esc(t("evalCaseForbidToolsLabel")) +
              '<input id="eval-case-forbid-tools" name="forbid_tools" value="' +
              esc(caseDraft.forbid_tools) +
              '"></label></div>' +
              '<div class="eval-form-row">' +
              "<label>" +
              esc(t("evalCaseExpectedStatusLabel")) +
              '<select id="eval-case-expected-status" name="expected_status">' +
              ["completed", "waiting", "failed"]
                .map(
                  (st) =>
                    '<option value="' +
                    esc(st) +
                    '"' +
                    (caseDraft.expected_status === st ? " selected" : "") +
                    ">" +
                    esc(t(st)) +
                    "</option>",
                )
                .join("") +
              "</select></label>" +
              "<label>" +
              esc(t("evalCaseMinScoreLabel")) +
              '<input id="eval-case-min-score" type="number" step="0.05" min="0" max="1" name="min_rubric_score" value="' +
              esc(caseDraft.min_rubric_score) +
              '"></label></div>' +
              '<div class="memory-editor-actions">' +
              '<button type="submit" id="eval-save-case-btn" class="primary-action">' +
              icon("check") +
              esc(t("evalCaseSaveBtn")) +
              "</button>" +
              (editingCaseId
                ? '<button type="button" id="eval-cancel-edit-case-btn" data-eval-cancel-case-edit>' +
                  esc(t("evalCaseCancelEditBtn")) +
                  "</button>"
                : "") +
              "</div></form>"
            : "") +
          "</div>"
        : "") +
      "</section>";

    const runnerHtml =
      canManage && suites.length && agents.length
        ? '<section class="panel eval-runner-panel" data-eval-runner-panel>' +
          "<h2>" +
          esc(t("evalRunnerHeading")) +
          "</h2>" +
          '<form id="eval-run-form" class="eval-run-form">' +
          '<div class="eval-form-row">' +
          "<label>" +
          esc(t("evalRunnerSuiteLabel")) +
          '<select id="eval-run-suite" name="suite_id" data-eval-select-suite-input>' +
          suites
            .map(
              (s) =>
                '<option value="' +
                esc(s.id) +
                '"' +
                (s.id === activeSuiteId ? " selected" : "") +
                ">" +
                esc(s.name) +
                "</option>",
            )
            .join("") +
          "</select></label>" +
          "<label>" +
          esc(t("evalTrialsKLabel")) +
          '<select id="eval-run-trials-k" name="trials_k" data-eval-runner-field="trials_k">' +
          [1, 2, 3, 5]
            .map(
              (kVal) =>
                '<option value="' +
                kVal +
                '"' +
                (String(runnerDraft.trials_k) === String(kVal) ? " selected" : "") +
                ">k = " +
                kVal +
                "</option>",
            )
            .join("") +
          "</select></label>" +
          "<label>" +
          esc(t("evalToolModeLabel")) +
          '<select id="eval-run-tool-mode" name="tool_mode" data-eval-runner-field="tool_mode">' +
          '<option value="live"' +
          (runnerDraft.tool_mode === "live" ? " selected" : "") +
          ">" +
          esc(t("evalToolModeLive")) +
          "</option>" +
          '<option value="recorded"' +
          (runnerDraft.tool_mode === "recorded" ? " selected" : "") +
          ">" +
          esc(t("evalToolModeRecorded")) +
          "</option></select></label></div>" +
          renderTargetPicker("a", "evalTargetALabel", agents, chatConns) +
          '<label class="rollout-auto-toggle">' +
          '<input type="checkbox" id="eval-enable-target-b" name="enable_b" data-eval-toggle-b' +
          (runnerDraft.enable_b ? " checked" : "") +
          "> <span>" +
          esc(t("evalTargetBToggle")) +
          "</span></label>" +
          (runnerDraft.enable_b
            ? renderTargetPicker("b", "evalTargetBLabel", agents, chatConns)
            : "") +
          '<button type="submit" id="eval-start-run-btn" class="primary-action">' +
          icon("send") +
          esc(t("evalStartRunBtn")) +
          "</button></form></section>"
        : "";

    const runsSectionHtml =
      '<section class="panel eval-runs-panel" data-eval-runs-panel>' +
      "<h2>" +
      esc(t("evalRunsHeading")) +
      "</h2>" +
      (runs.length
        ? '<div class="eval-run-tabs">' +
          runs
            .map(
              (r) =>
                '<button type="button" class="eval-suite-tab' +
                (r.id === activeRunId ? " is-active" : "") +
                '" data-eval-select-run="' +
                esc(r.id) +
                '">' +
                "<strong>" +
                esc(r.suite_name) +
                "</strong> · " +
                '<span class="pill ' +
                esc(r.status) +
                '">' +
                esc(t(r.status)) +
                "</span> · <small>k=" +
                esc(r.trials_k) +
                "</small></button>",
            )
            .join("") +
          "</div>" +
          renderRunReport(canManage, agents)
        : '<p class="empty" data-eval-no-runs>' + esc(t("evalNoRuns")) + "</p>") +
      "</section>";

    return (
      '<div id="evals-page" class="connections-page evals-page" data-evals-page>' +
      '<div class="connections-title"><h1>' +
      esc(t("evals")) +
      "</h1></div>" +
      '<p class="settings-intro">' +
      esc(t("evalsIntro")) +
      "</p>" +
      flashHtml +
      seedBannerHtml +
      runnerHtml +
      suitesHtml +
      runsSectionHtml +
      candidatesHtml +
      "</div>"
    );
  }

  function handleInput(e) {
    const el = e.target;
    if (!el.closest("#evals-page")) return false;
    if (el.id === "eval-new-suite-name") {
      newSuiteDraft.name = el.value;
      return true;
    }
    if (el.id === "eval-new-suite-desc") {
      newSuiteDraft.description = el.value;
      return true;
    }
    if (el.closest("#eval-case-form") && el.name && Object.hasOwn(caseDraft, el.name)) {
      caseDraft[el.name] = el.value;
      caseDraft.dirty = true;
      return true;
    }
    return false;
  }

  async function handleChange(e, { agents = [], isAdmin = false } = {}) {
    const el = e.target;
    if (!el.closest("#evals-page")) return false;
    if (el.closest("#eval-case-form") && el.name && Object.hasOwn(caseDraft, el.name)) {
      caseDraft[el.name] = el.value;
      caseDraft.dirty = true;
      return true;
    }
    if (el.hasAttribute("data-eval-toggle-b")) {
      runnerDraft.enable_b = Boolean(el.checked);
      if (runnerDraft.enable_b && runnerDraft.b_agent_id) {
        await ensureAgentVersions(runnerDraft.b_agent_id);
      }
      onRedraw();
      return true;
    }
    if (el.hasAttribute("data-eval-select-suite-input")) {
      activeSuiteId = el.value;
      editingCaseId = "";
      caseDraft = emptyCaseDraft();
      try {
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      }
      return true;
    }
    const runnerField = el.dataset.evalRunnerField;
    if (runnerField && Object.hasOwn(runnerDraft, runnerField)) {
      runnerDraft[runnerField] = el.value;
      if (runnerField === "a_agent_id") {
        runnerDraft.a_version = "";
        await ensureAgentVersions(el.value);
        onRedraw();
      } else if (runnerField === "b_agent_id") {
        runnerDraft.b_version = "";
        await ensureAgentVersions(el.value);
        onRedraw();
      }
      return true;
    }
    return false;
  }

  async function handleClick(e, { agents = [], isAdmin = false } = {}) {
    const target = e.target;
    if (!target.closest("#evals-page")) return false;

    const seedBtn = target.closest("[data-eval-import-seeds]");
    if (seedBtn) {
      seedBtn.disabled = true;
      try {
        await api("evals/seed", "POST", {});
        flashKey = "";
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      } finally {
        if (seedBtn.isConnected) seedBtn.disabled = false;
      }
      return true;
    }

    const suiteTab = target.closest("[data-eval-select-suite]");
    if (suiteTab) {
      activeSuiteId = suiteTab.dataset.evalSelectSuite;
      editingCaseId = "";
      caseDraft = emptyCaseDraft();
      flashKey = "";
      try {
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      }
      return true;
    }

    const runTab = target.closest("[data-eval-select-run]");
    if (runTab) {
      const clickedRunId = runTab.dataset.evalSelectRun;
      activeRunId = clickedRunId;
      flashKey = "";
      const seq = ++loadSeq;
      const fetched = await api("evals/runs/" + encodeURIComponent(clickedRunId)).catch(() => null);
      if (seq !== loadSeq || activeRunId !== clickedRunId) return true;
      runDetail = fetched;
      onRedraw();
      return true;
    }

    const delSuiteBtn = target.closest("[data-eval-delete-suite]");
    if (delSuiteBtn) {
      if (!window.confirm(t("evalDeleteSuiteConfirm"))) return true;
      delSuiteBtn.disabled = true;
      try {
        await api("evals/suites/" + encodeURIComponent(delSuiteBtn.dataset.evalDeleteSuite), "DELETE");
        activeSuiteId = "";
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      } finally {
        if (delSuiteBtn.isConnected) delSuiteBtn.disabled = false;
      }
      return true;
    }

    const editCaseBtn = target.closest("[data-eval-edit-case]");
    if (editCaseBtn && suiteDetail?.cases) {
      const found = suiteDetail.cases.find((c) => c.id === editCaseBtn.dataset.evalEditCase);
      if (found) {
        populateCaseDraftFromCase(found);
        onRedraw();
        document.getElementById("eval-case-title")?.focus();
      }
      return true;
    }

    if (target.closest("[data-eval-cancel-case-edit]")) {
      editingCaseId = "";
      caseDraft = emptyCaseDraft();
      onRedraw();
      return true;
    }

    const delCaseBtn = target.closest("[data-eval-delete-case]");
    if (delCaseBtn) {
      delCaseBtn.disabled = true;
      try {
        await api("evals/cases/" + encodeURIComponent(delCaseBtn.dataset.evalDeleteCase), "DELETE");
        if (editingCaseId === delCaseBtn.dataset.evalDeleteCase) {
          editingCaseId = "";
          caseDraft = emptyCaseDraft();
        }
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      } finally {
        if (delCaseBtn.isConnected) delCaseBtn.disabled = false;
      }
      return true;
    }

    const harvestBtn = target.closest("[data-eval-harvest-task]");
    if (harvestBtn) {
      harvestBtn.disabled = true;
      try {
        await harvestTarget({ task_id: harvestBtn.dataset.evalHarvestTask });
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      } finally {
        if (harvestBtn.isConnected) harvestBtn.disabled = false;
      }
      return true;
    }

    const cancelRunBtn = target.closest("[data-eval-cancel-run]");
    if (cancelRunBtn) {
      cancelRunBtn.disabled = true;
      try {
        await api("evals/runs/" + encodeURIComponent(cancelRunBtn.dataset.evalCancelRun) + "/cancel", "POST", {});
        await refresh({ agents, isAdmin });
        onRedraw();
      } catch (err) {
        report(err);
      } finally {
        if (cancelRunBtn.isConnected) cancelRunBtn.disabled = false;
      }
      return true;
    }

    const promoteBtn = target.closest("[data-eval-promote-action]");
    if (promoteBtn) {
      const act = promoteBtn.dataset.evalPromoteAction;
      const targetAgent = promoteBtn.dataset.targetAgent;
      const targetVersion = Number(promoteBtn.dataset.targetVersion);
      promoteBtn.disabled = true;
      try {
        if (act === "canary10") {
          await api("agents/" + encodeURIComponent(targetAgent) + "/rollout", "PUT", {
            action: "set_canary",
            candidate_version: targetVersion,
            canary_percent: 10,
          });
        } else {
          await api("agents/" + encodeURIComponent(targetAgent) + "/rollout", "PUT", {
            action: "promote",
            candidate_version: targetVersion,
          });
        }
        agentVersionsCache.delete(targetAgent);
        onNavigateAgent(targetAgent);
      } catch (err) {
        report(err);
      } finally {
        if (promoteBtn.isConnected) promoteBtn.disabled = false;
      }
      return true;
    }

    return false;
  }

  async function handleSubmit(e, { agents = [], isAdmin = false } = {}) {
    const f = e.target;
    if (!f.closest("#evals-page")) return false;

    if (f.id === "eval-new-suite-form") {
      const created = await api("evals/suites", "POST", {
        name: newSuiteDraft.name.trim(),
        description: newSuiteDraft.description.trim(),
      });
      newSuiteDraft = { name: "", description: "" };
      activeSuiteId = created.id;
      await refresh({ agents, isAdmin });
      onRedraw();
      return true;
    }

    if (f.id === "eval-case-form" && activeSuiteId) {
      const mergedAssertions = {
        ...(caseDraft.extra_assertions || {}),
        expected_status: caseDraft.expected_status,
        must_contain: splitCsv(caseDraft.must_contain),
        must_call_tools: splitCsv(caseDraft.must_call_tools),
        forbid_tools: splitCsv(caseDraft.forbid_tools),
        min_rubric_score: Number(caseDraft.min_rubric_score || 0.7),
      };
      const payload = {
        suite_id: activeSuiteId,
        title: caseDraft.title.trim(),
        prompt: caseDraft.prompt.trim(),
        execution_mode: caseDraft.execution_mode,
        rubric: caseDraft.rubric.trim(),
        assertions: mergedAssertions,
        ...(Array.isArray(caseDraft.seed_files) ? { seed_files: caseDraft.seed_files } : {}),
        ...(Array.isArray(caseDraft.recorded_tools)
          ? { recorded_tools: caseDraft.recorded_tools }
          : {}),
      };
      if (editingCaseId) {
        await api("evals/cases/" + encodeURIComponent(editingCaseId), "PUT", payload);
      } else {
        await api("evals/cases", "POST", payload);
      }
      editingCaseId = "";
      caseDraft = emptyCaseDraft();
      await refresh({ agents, isAdmin });
      onRedraw();
      return true;
    }

    if (f.id === "eval-run-form" && activeSuiteId) {
      const buildTarget = (prefix) => {
        const aid = runnerDraft[prefix + "_agent_id"] || agents[0]?.id;
        const verRaw = runnerDraft[prefix + "_version"];
        const connRaw = runnerDraft[prefix + "_model_connection"];
        return {
          agent_id: aid,
          ...(verRaw ? { version: Number(verRaw) } : {}),
          ...(connRaw ? { model_connection: connRaw } : {}),
        };
      };
      const started = await api("evals/runs", "POST", {
        suite_id: activeSuiteId,
        trials_k: Number(runnerDraft.trials_k || 1),
        tool_mode: runnerDraft.tool_mode || "live",
        target_a: buildTarget("a"),
        ...(runnerDraft.enable_b ? { target_b: buildTarget("b") } : {}),
      });
      activeRunId = started.id;
      await refresh({ agents, isAdmin });
      onRedraw();
      return true;
    }

    return false;
  }

  function invalidateAgentCache(agentId) {
    if (agentId) agentVersionsCache.delete(agentId);
    else agentVersionsCache.clear();
  }

  return {
    reset,
    refresh,
    render,
    harvestTarget,
    handleInput,
    handleChange,
    handleClick,
    handleSubmit,
    invalidateAgentCache,
  };
}
