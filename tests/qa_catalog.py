"""Declarative 8-Domain x 4-Tier QA catalog, manual casebook links, and git-diff impact mapping."""

from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatch

DOMAINS: tuple[str, ...] = (
    "workspace",
    "models",
    "tools",
    "multi_agent",
    "mcp_channels",
    "sandbox",
    "observability",
    "k8s",
)

DOMAIN_LABELS: dict[str, str] = {
    "workspace": "Workspace, Auth & UI",
    "models": "Models, Protocols & Image Gen",
    "tools": "Tools, Files, Skills & Wheels",
    "multi_agent": "Multi-Agent, Waits & Checkpoints",
    "mcp_channels": "HTTP MCP & GitHub Channels",
    "sandbox": "OpenSandbox & Egress",
    "observability": "Observability, Traces & Watchdog",
    "k8s": "Kubernetes & QA Tooling",
}

TIERS: tuple[str, ...] = ("unit", "integration", "e2e", "live")

TIER_LABELS: dict[str, str] = {
    "unit": "Tier 0 · Unit & Contract",
    "integration": "Tier 1 · Backend Integration",
    "e2e": "Tier 2 · Browser E2E",
    "live": "Tier 3 · Live / Cluster",
}

# Authoritative default (domain, tier) for every collected pytest module in `tests/`.
# Individual tests may override via explicit `@pytest.mark.<domain>` or `@pytest.mark.<tier>`.
MODULE_CLASSIFICATION: dict[str, tuple[str, str]] = {
    # 1. workspace
    "test_workspace.py": ("workspace", "integration"),
    "test_invite_api.py": ("workspace", "integration"),
    "test_shared_store.py": ("workspace", "integration"),
    "test_shared_socket.py": ("workspace", "integration"),
    "test_page_results.py": ("workspace", "integration"),
    "test_retired_demo_tools.py": ("workspace", "integration"),
    "acceptance_ui.py": ("workspace", "e2e"),
    "test_e2e_browser.py": ("workspace", "e2e"),
    # 2. models
    "test_protocol_units.py": ("models", "unit"),
    "test_wheel_replacements.py": ("models", "unit"),
    "test_prompt_cache_and_streaming.py": ("models", "integration"),
    "test_model_connections.py": ("models", "integration"),
    "test_multi_protocol_runtime.py": ("models", "integration"),
    "test_reasoning_policy.py": ("models", "integration"),
    "test_metering.py": ("models", "integration"),
    "test_deep_meter.py": ("models", "integration"),
    "test_meter_attempts.py": ("models", "integration"),
    "test_image_generation.py": ("models", "integration"),
    "test_decision_models.py": ("models", "integration"),
    # 3. tools
    "test_media_policy.py": ("tools", "unit"),
    "test_deep_graph.py": ("tools", "unit"),
    "test_general_tools_catalog.py": ("tools", "integration"),
    "test_context_tools.py": ("tools", "integration"),
    "test_context_and_conversation_tools.py": ("tools", "integration"),
    "test_thread_files_and_patch.py": ("tools", "integration"),
    "test_web_search.py": ("tools", "integration"),
    "test_web_fetch_and_evidence.py": ("tools", "integration"),
    "test_skills.py": ("tools", "integration"),
    "test_plugin_api.py": ("tools", "integration"),
    "test_worker_plugins.py": ("tools", "integration"),
    "test_rollouts.py": ("tools", "integration"),
    "test_scoped_instructions.py": ("tools", "integration"),
    "test_tool_history.py": ("tools", "integration"),
    "test_deep_runtime.py": ("tools", "integration"),
    "test_rubric_verification.py": ("tools", "integration"),
    "test_slim_review_regressions.py": ("tools", "integration"),
    "test_hitl_and_plan_mode.py": ("tools", "integration"),
    "test_long_term_memory.py": ("tools", "integration"),
    # 4. multi_agent
    "test_multi_agent_threads.py": ("multi_agent", "integration"),
    "test_peer_scenarios.py": ("multi_agent", "integration"),
    "test_delegation_runtime.py": ("multi_agent", "integration"),
    "test_delegate_configuration.py": ("multi_agent", "integration"),
    "test_route_recovery.py": ("multi_agent", "integration"),
    "test_checkpoint_rerun.py": ("multi_agent", "integration"),
    "test_engine_checkpoint.py": ("multi_agent", "integration"),
    "test_deep_worker.py": ("multi_agent", "integration"),
    "test_worker_queue.py": ("multi_agent", "integration"),
    "test_postgresql_storage.py": ("multi_agent", "integration"),
    "test_runtime_security_hardening.py": ("multi_agent", "integration"),
    "test_rescan_fixes.py": ("multi_agent", "integration"),
    "test_post_rev21_bugfixes.py": ("multi_agent", "integration"),
    "test_post_rev23_bugfixes.py": ("multi_agent", "integration"),
    # 5. mcp_channels
    "test_mcp_connections.py": ("mcp_channels", "integration"),
    "test_mcp_resources_and_images.py": ("mcp_channels", "integration"),
    "test_channels.py": ("mcp_channels", "integration"),
    # 6. sandbox
    "test_sandbox_https_chart.py": ("sandbox", "unit"),
    "test_sandbox.py": ("sandbox", "integration"),
    # 7. observability
    "test_observability.py": ("observability", "integration"),
    "test_trace_explorer.py": ("observability", "integration"),
    "test_watchdog.py": ("observability", "integration"),
    "test_watchdog_enforcement.py": ("observability", "integration"),
    "test_watchdog_runtime.py": ("observability", "integration"),
    "test_evals_and_rollouts.py": ("observability", "integration"),
    "test_post_rev25_bugfixes.py": ("observability", "integration"),
    "test_eval_reproducibility_and_guardrails.py": ("observability", "integration"),
    # 8. k8s & QA runner
    "test_qa_runner.py": ("k8s", "unit"),
    "test_kubernetes.py": ("k8s", "integration"),
}

# Living manual casebooks in `testcases/` linked per domain in the visual HTML report.
DOMAIN_CASEBOOKS: dict[str, tuple[tuple[str, str], ...]] = {
    "workspace": (
        ("Separate admin & Personal Settings", "testcases/separate-admin-and-personal-settings.md"),
        ("Sharing and live messages", "testcases/share-workspace-messages.md"),
        ("Agent renaming", "testcases/decouple-agent-display-names.md"),
        ("Workspace branding", "testcases/align-ui-with-super-agent-brand.md"),
        ("Workspace controls", "testcases/refine-workspace-ui.md"),
    ),
    "models": (
        ("Native model protocols", "testcases/add-native-model-protocols.md"),
        ("Model pricing & cache usage", "testcases/configure-model-pricing-and-cache-usage.md"),
        ("Gemini image generation", "testcases/add-image-generation.md"),
        ("SDK wrapper consolidation & protocol fixes", "testcases/replace-reinvented-runtime-wrappers.md"),
        ("Prompt caching, push wakeups & live chat streaming", "testcases/optimize-prompt-cache-and-live-streaming.md"),
        ("Gemini Decision routing, tool pre-unlock & triage", "testcases/integrate-gemini-decision-models.md"),
        ("DoH transport pinning, Decision bounds & multi-hop reruns", "testcases/fix-doh-transport-and-decision-residuals.md"),
        ("Context engineering, inline tool disclosure & prompt cache", "testcases/enhance-context-engineering-and-prompt-cache.md"),
    ),
    "tools": (
        ("Native DeepAgents & capability groups", "testcases/refactor-native-deepagent-runtime.md"),
        ("General Agent tools", "testcases/improve-general-agent-tools.md"),
        ("PDF reading & tool selection", "testcases/read-pdf-text-and-simplify-tool-selection.md"),
        ("Built-in web search", "testcases/add-web-search.md"),
        ("Workspace skills", "testcases/publish-agent-skills.md"),
        ("Wheel distribution", "testcases/distribute-tool-wheels.md"),
        ("Scoped instructions", "testcases/scope-github-tool-instructions.md"),
        ("60ms streaming, HITL tool approval & Plan mode", "testcases/add-tool-approval-plan-mode-and-fast-streaming.md"),
        ("Long-term memory & hybrid semantic retrieval", "testcases/add-long-term-memory-and-semantic-retrieval.md"),
    ),
    "multi_agent": (
        ("Multi-Agent threads", "testcases/add-multi-agent-threads.md"),
        ("Peer waits & specialist retirement", "testcases/replace-specialist-delegation-with-mention-wait.md"),
        ("Fenced saver & modular Store", "testcases/slim-model-fenced-saver-and-store-modules.md"),
        ("Runtime consistency & security hardening", "testcases/harden-runtime-consistency-and-security.md"),
        ("Post-hardening defect fixes & slim wrappers", "testcases/fix-rescan-defects-and-slim-wrappers.md"),
        ("Post-Rev21 runtime, Plan-mode & trace bug fixes", "testcases/fix-post-rev21-runtime-and-trace-bugs.md"),
        ("Post-Rev23 memory privacy, security & runtime fixes", "testcases/fix-post-rev23-memory-security-and-runtime-bugs.md"),
    ),
    "mcp_channels": (
        ("HTTP MCP connections", "testcases/add-http-mcp-connections.md"),
        ("GitHub Review MCP", "testcases/add-github-review-mcp.md"),
        ("GitHub polling channels", "testcases/add-github-polling-channel.md"),
        ("GitHub status sync", "testcases/sync-github-task-status.md"),
    ),
    "sandbox": (
        ("Sandbox workspaces", "testcases/add-sandbox-workspaces.md"),
        ("Simplified sandbox controls & DoH", "testcases/simplify-sandbox-controls.md"),
        ("Approved HTTPS & JSON fetch", "testcases/enable-approved-sandbox-https.md"),
    ),
    "observability": (
        ("Observability & OTLP", "testcases/add-observability.md"),
        ("Trace Explorer", "testcases/add-trace-explorer.md"),
        ("Active Watchdog", "testcases/add-watchdog.md"),
        ("Model error diagnostics in traces", "testcases/surface-model-error-diagnostics-in-traces.md"),
        ("Cold-start evaluations & sticky canary rollouts", "testcases/add-eval-framework-and-canary-rollouts.md"),
        ("Post-Rev25 evaluation & canary rollout hardening", "testcases/fix-post-rev25-eval-and-rollout-bugs.md"),
        ("Evaluation reproducibility, revision pinning & write-approval advisory", "testcases/harden-eval-reproducibility-and-guardrails.md"),
    ),
    "k8s": (
        ("Kubernetes release", "testcases/deploy-agentos-to-kubernetes.md"),
        ("Persistent test ingress", "testcases/enable-persistent-test-ingress.md"),
        ("Manual casebook hygiene", "testcases/reorganize-domain-testcases.md"),
        ("Visual tiered QA runner & E2E smoke", "testcases/add-visual-tiered-qa-runner.md"),
    ),
}

# Ordered glob rules mapping repository paths to impacted domains (`"*"` = cross-cutting core).
SOURCE_DOMAIN_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("src/agentos/decision_model.py", ("models", "multi_agent", "tools", "mcp_channels", "observability")),
    ("src/agentos/eval*.py", ("observability", "models", "workspace", "tools")),
    ("src/agentos/static/evals.js", ("observability", "workspace")),
    ("src/agentos/memory.py", ("tools", "models", "workspace", "observability")),
    ("src/agentos/image_generation.py", ("models",)),
    ("src/agentos/model_*.py", ("models",)),
    ("src/agentos/deep_model.py", ("models",)),
    ("src/agentos/metering.py", ("models",)),
    ("src/agentos/static/models.js", ("models", "workspace")),
    ("src/agentos/sandbox*", ("sandbox",)),
    ("deploy/sandbox/*", ("sandbox",)),
    ("deploy/sandbox/**/*", ("sandbox",)),
    ("src/agentos/mcp_*.py", ("mcp_channels",)),
    ("src/agentos/channel*.py", ("mcp_channels",)),
    ("src/agentos/observability_api.py", ("observability",)),
    ("src/agentos/trace_explorer.py", ("observability",)),
    ("src/agentos/telemetry.py", ("observability",)),
    ("src/agentos/redaction.py", ("observability", "models")),
    ("src/agentos/watchdog.py", ("observability",)),
    ("src/agentos/execution_log.py", ("observability", "workspace")),
    ("src/agentos/mentions.py", ("multi_agent",)),
    ("src/agentos/peer_waits.py", ("multi_agent",)),
    ("src/agentos/shared_store.py", ("multi_agent", "workspace")),
    ("src/agentos/pending_writes.py", ("multi_agent", "tools")),
    ("src/agentos/deep_execution.py", ("multi_agent", "tools")),
    ("src/agentos/apply_patch_tool.py", ("tools",)),
    ("src/agentos/context_tools.py", ("tools",)),
    ("src/agentos/deep_graph.py", ("tools",)),
    ("src/agentos/general_tools.py", ("tools",)),
    ("src/agentos/media_policy.py", ("tools", "models")),
    ("src/agentos/pdf_text.py", ("tools",)),
    ("src/agentos/plugin_*.py", ("tools",)),
    ("src/agentos/rollouts.py", ("tools",)),
    ("src/agentos/skill*.py", ("tools",)),
    ("src/agentos/thread_files.py", ("tools",)),
    ("src/agentos/tool_lifecycle.py", ("tools",)),
    ("src/agentos/web_fetch.py", ("tools", "sandbox")),
    ("src/agentos/web_search.py", ("tools", "sandbox")),
    ("src/agentos/worker_plugins.py", ("tools",)),
    ("examples/**/*", ("tools", "sandbox")),
    ("src/agentos/static/*", ("workspace",)),
    ("src/agentos/static/**/*", ("workspace",)),
    ("src/agentos/workspace_events.py", ("workspace", "observability")),
    ("src/agentos/crypto.py", ("workspace", "models", "mcp_channels")),
    ("src/agentos/deployment.py", ("k8s",)),
    ("src/agentos/health.py", ("k8s", "observability")),
    ("src/agentos/main.py", ("k8s", "workspace")),
    ("deploy/**/*", ("k8s",)),
    ("scripts/**/*", ("k8s",)),
    ("src/agentos/api.py", ("*",)),
    ("src/agentos/runtime.py", ("*",)),
    ("src/agentos/db.py", ("*",)),
    ("src/agentos/schema.sql", ("*",)),
    ("src/agentos/store*.py", ("*",)),
    ("pyproject.toml", ("*",)),
    ("uv.lock", ("*",)),
)


@dataclass(frozen=True)
class AffectedPlan:
    changed_files: tuple[str, ...]
    domains: tuple[str, ...]
    cross_cutting: bool
    docs_only: bool
    direct_test_files: tuple[str, ...]
    marker_expression: str


def resolve_affected_domains(changed_paths: list[str] | tuple[str, ...]) -> AffectedPlan:
    """Map changed repository-relative file paths to impacted QA domains and pytest filter."""
    cleaned = tuple(sorted({p.strip().lstrip("./") for p in changed_paths if p.strip()}))
    if not cleaned:
        return AffectedPlan(
            changed_files=(),
            domains=DOMAINS,
            cross_cutting=False,
            docs_only=False,
            direct_test_files=(),
            marker_expression="e2e and smoke",
        )

    impacted: set[str] = set()
    direct_tests: list[str] = []
    cross_cutting = False
    non_doc_seen = False

    for path in cleaned:
        is_doc = path.endswith(".md") or path.startswith(("docs/", "openspec/", "testcases/"))
        if not is_doc:
            non_doc_seen = True

        if path.startswith("tests/"):
            base = path.split("/", 1)[1]
            if base in MODULE_CLASSIFICATION:
                dom, _tier = MODULE_CLASSIFICATION[base]
                impacted.add(dom)
                direct_tests.append(path)
                continue
            if base in ("conftest.py", "pg_harness.py", "protocol_stub.py", "qa_catalog.py"):
                cross_cutting = True
                impacted.update(DOMAINS)
                continue

        matched_rule = False
        for pattern, targets in SOURCE_DOMAIN_RULES:
            if fnmatch(path, pattern):
                matched_rule = True
                if "*" in targets:
                    cross_cutting = True
                    impacted.update(DOMAINS)
                else:
                    impacted.update(targets)
                break

        if not matched_rule and not is_doc:
            cross_cutting = True
            impacted.update(DOMAINS)

    if not non_doc_seen:
        return AffectedPlan(
            changed_files=cleaned,
            domains=("k8s", "models"),
            cross_cutting=False,
            docs_only=True,
            direct_test_files=("tests/test_qa_runner.py",),
            marker_expression="",
        )

    ordered_domains = tuple(d for d in DOMAINS if d in impacted) or DOMAINS
    if cross_cutting:
        # Run fast unit tests across all domains + all 8 full-stack E2E smoke journeys + direct test edits
        expr = "unit or (e2e and smoke)"
    else:
        dom_or = " or ".join(ordered_domains)
        expr = f"(({dom_or}) and (unit or integration)) or (({dom_or}) and e2e and smoke)"

    return AffectedPlan(
        changed_files=cleaned,
        domains=ordered_domains,
        cross_cutting=cross_cutting,
        docs_only=False,
        direct_test_files=tuple(sorted(set(direct_tests))),
        marker_expression=expr,
    )
