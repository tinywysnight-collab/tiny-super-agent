"""Unified 8-Domain x 4-Tier QA runner and visual HTML report generator for AgentOS.

Reuses native `pytest`, `pytest-xdist`, `pytest-cov`, and Playwright tracing/screenshots
without custom test runners or terminal output scraping.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
TESTS_DIR = REPO_ROOT / "tests"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from qa_catalog import (
    DOMAIN_CASEBOOKS,
    DOMAIN_LABELS,
    DOMAINS,
    MODULE_CLASSIFICATION,
    TIER_LABELS,
    TIERS,
    AffectedPlan,
    resolve_affected_domains,
)


@dataclass
class CaseRecord:
    classname: str
    name: str
    domain: str
    tier: str
    smoke: bool
    status: str  # "passed" | "failed" | "skipped"
    duration: float
    message: str = ""
    screenshots: list[str] = field(default_factory=list)
    traces: list[str] = field(default_factory=list)


@dataclass
class SuiteSummary:
    mode: str
    command: list[str]
    wall_seconds: float
    exit_code: int
    git_ref: str
    cases: list[CaseRecord]
    coverage_percent: float | None = None
    affected_plan: AffectedPlan | None = None

    @property
    def total(self) -> int:
        return len(self.cases)

    @property
    def passed(self) -> int:
        return sum(1 for c in self.cases if c.status == "passed")

    @property
    def failed(self) -> int:
        return sum(1 for c in self.cases if c.status == "failed")

    @property
    def skipped(self) -> int:
        return sum(1 for c in self.cases if c.status == "skipped")

    @property
    def cumulative_seconds(self) -> float:
        return sum(c.duration for c in self.cases)


def _git_short_ref(repo_root: Path = REPO_ROOT) -> str:
    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, text=True
        ).strip()
        sha = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=repo_root, text=True
        ).strip()
        return f"{branch}@{sha}"
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def detect_changed_files(base: str | None = None, repo_root: Path = REPO_ROOT) -> list[str]:
    """Collect modified, staged, and untracked files; fall back to HEAD~1..HEAD when clean."""
    paths: set[str] = set()
    if base:
        out = subprocess.check_output(
            ["git", "diff", "--name-only", base], cwd=repo_root, text=True
        )
        paths.update(line.strip() for line in out.splitlines() if line.strip())
    else:
        status_out = subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=repo_root, text=True
        )
        for line in status_out.splitlines():
            if len(line) > 3:
                entry = line[3:].strip()
                if " -> " in entry:
                    entry = entry.split(" -> ", 1)[1].strip()
                if entry:
                    paths.add(entry)
        if not paths:
            try:
                head_out = subprocess.check_output(
                    ["git", "diff", "--name-only", "HEAD~1", "HEAD"],
                    cwd=repo_root,
                    text=True,
                )
                paths.update(line.strip() for line in head_out.splitlines() if line.strip())
            except (OSError, subprocess.SubprocessError):
                return []
    return sorted(paths)


def _infer_domain_tier_from_classname(classname: str) -> tuple[str, str]:
    parts = classname.replace("/", ".").split(".")
    for part in parts:
        candidate = f"{part}.py"
        if candidate in MODULE_CLASSIFICATION:
            return MODULE_CLASSIFICATION[candidate]
    return ("workspace", "integration")


def parse_junit_xml(xml_path: Path) -> list[CaseRecord]:
    if not xml_path.exists():
        return []
    tree = ET.parse(xml_path)
    root = tree.getroot()
    records: list[CaseRecord] = []
    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        duration = float(tc.attrib.get("time", "0") or 0.0)
        props: dict[str, list[str]] = {}
        props_el = tc.find("properties")
        if props_el is not None:
            for p in props_el.findall("property"):
                pname = p.attrib.get("name", "")
                pval = p.attrib.get("value", "")
                if pname:
                    props.setdefault(pname, []).append(pval)

        fallback_dom, fallback_tier = _infer_domain_tier_from_classname(classname)
        domain = (props.get("domain") or [fallback_dom])[0]
        if domain not in DOMAINS:
            domain = fallback_dom
        tier = (props.get("tier") or [fallback_tier])[0]
        if tier not in TIERS:
            tier = fallback_tier
        smoke = (props.get("smoke") or ["false"])[0] == "true"

        failure = tc.find("failure")
        error = tc.find("error")
        skipped = tc.find("skipped")
        status = "passed"
        msg = ""
        if failure is not None:
            status = "failed"
            msg = (failure.text or failure.attrib.get("message", "")).strip()
        elif error is not None:
            status = "failed"
            msg = (error.text or error.attrib.get("message", "")).strip()
        elif skipped is not None:
            status = "skipped"
            msg = (skipped.text or skipped.attrib.get("message", "")).strip()

        records.append(
            CaseRecord(
                classname=classname,
                name=name,
                domain=domain,
                tier=tier,
                smoke=smoke,
                status=status,
                duration=duration,
                message=msg,
                screenshots=props.get("screenshot", []),
                traces=props.get("trace", []),
            )
        )
    return records


def parse_coverage_json(cov_path: Path) -> float | None:
    if not cov_path.exists():
        return None
    try:
        doc: dict[str, Any] = json.loads(cov_path.read_text(encoding="utf-8"))
        totals = doc.get("totals")
        if isinstance(totals, dict) and "percent_covered" in totals:
            return round(float(totals["percent_covered"]), 2)
    except (OSError, ValueError, TypeError):
        return None
    return None


def render_html_report(summary: SuiteSummary, report_dir: Path, latest_rel_prefix: str = "dist/test-reports/latest") -> str:
    """Render a zero-external-dependency interactive HTML QA dashboard."""
    e = html.escape
    matrix: dict[tuple[str, str], list[CaseRecord]] = {}
    for c in summary.cases:
        matrix.setdefault((c.domain, c.tier), []).append(c)

    screenshots: list[tuple[CaseRecord, str]] = []
    for c in summary.cases:
        for shot in c.screenshots:
            if (report_dir / "artifacts" / shot).exists():
                screenshots.append((c, shot))

    traces_count = sum(len(c.traces) for c in summary.cases)
    speedup = (
        summary.cumulative_seconds / summary.wall_seconds
        if summary.wall_seconds > 0.05 and summary.cumulative_seconds > summary.wall_seconds
        else 1.0
    )
    pass_pct = (100.0 * summary.passed / summary.total) if summary.total else 0.0
    overall_ok = summary.exit_code == 0 and summary.failed == 0
    badge_cls = "ok" if overall_ok else "fail"
    badge_txt = "PASSED" if overall_ok else "FAILED"
    cov_str = f"{summary.coverage_percent:.1f}%" if summary.coverage_percent is not None else "Skipped (fast run)"

    affected_html = ""
    if summary.affected_plan is not None:
        plan = summary.affected_plan
        files_badges = "".join(f'<code class="chip">{e(f)}</code>' for f in plan.changed_files[:24])
        if len(plan.changed_files) > 24:
            files_badges += f'<span class="chip">+{len(plan.changed_files) - 24} more</span>'
        if not files_badges:
            files_badges = '<span class="muted">Clean working tree (ran smoke baseline)</span>'
        dom_badges = "".join(f'<span class="dom-pill">{e(d)}</span>' for d in plan.domains)
        affected_html = f"""
        <section class="panel">
          <h2>Change-Aware Impact Selection</h2>
          <p class="muted">Impacted domains: {dom_badges} {"· <strong>cross-cutting core</strong>" if plan.cross_cutting else ""}</p>
          <div class="chips">{files_badges}</div>
        </section>
        """

    matrix_rows: list[str] = []
    for dom in DOMAINS:
        cells: list[str] = []
        dom_cases = [c for c in summary.cases if c.domain == dom]
        dom_failed = any(c.status == "failed" for c in dom_cases)
        for tier in ("unit", "integration", "e2e"):
            bucket = matrix.get((dom, tier), [])
            if not bucket:
                cells.append('<td class="cell empty"><span class="muted">—</span></td>')
                continue
            b_pass = sum(1 for x in bucket if x.status == "passed")
            b_fail = sum(1 for x in bucket if x.status == "failed")
            b_dur = sum(x.duration for x in bucket)
            c_cls = "cell-fail" if b_fail else "cell-pass"
            cells.append(
                f'<td class="cell {c_cls}">'
                f'<div class="cell-count">{b_pass}/{len(bucket)} passed</div>'
                f'<div class="cell-time">{b_dur:.2f}s</div>'
                f"</td>"
            )
        guides_links = " · ".join(
            f'<a href="../../../{e(rel_path)}">{e(title)}</a>'
            for title, rel_path in DOMAIN_CASEBOOKS.get(dom, ())
        )
        row_cls = "row-fail" if dom_failed else ""
        matrix_rows.append(
            f'<tr class="{row_cls}" data-domain-row="{e(dom)}">'
            f'<td><button class="dom-btn" onclick="filterDomain(\'{e(dom)}\')">'
            f"<strong>{e(dom)}</strong><span>{e(DOMAIN_LABELS[dom])}</span></button></td>"
            f"{''.join(cells)}"
            f'<td class="guides">{guides_links}</td>'
            f"</tr>"
        )

    gallery_html = ""
    if screenshots:
        cards: list[str] = []
        for c, shot in screenshots:
            trace_cmd = ""
            if c.traces:
                tfile = c.traces[0]
                trace_cmd = (
                    f'<div class="trace-cmd"><code>uv run playwright show-trace '
                    f"{e(latest_rel_prefix)}/artifacts/{e(tfile)}</code></div>"
                )
            cards.append(
                f'<article class="shot-card">'
                f'<a href="artifacts/{e(shot)}" target="_blank" rel="noopener">'
                f'<img src="artifacts/{e(shot)}" alt="{e(c.name)}" loading="lazy" /></a>'
                f'<div class="shot-meta">'
                f'<span class="dom-pill">{e(c.domain)}</span> '
                f"<strong>{e(c.name)}</strong> "
                f'<span class="muted">({c.duration:.2f}s)</span>'
                f"{trace_cmd}</div></article>"
            )
        gallery_html = f"""
        <section class="panel">
          <h2>Browser E2E Visual Snapshots &amp; Playwright Traces ({len(screenshots)})</h2>
          <div class="gallery">{''.join(cards)}</div>
        </section>
        """

    failures = [c for c in summary.cases if c.status == "failed"]
    failures_html = ""
    if failures:
        f_items = "".join(
            f'<details open class="fail-box"><summary>'
            f'<span class="dom-pill">{e(c.domain)}</span> '
            f'<span class="tier-pill">{e(c.tier)}</span> '
            f"<strong>{e(c.classname)}::{e(c.name)}</strong> ({c.duration:.2f}s)</summary>"
            f"<pre>{e(c.message)}</pre></details>"
            for c in failures
        )
        failures_html = f'<section class="panel"><h2>Failures ({len(failures)})</h2>{f_items}</section>'

    slowest = sorted(summary.cases, key=lambda x: x.duration, reverse=True)[:12]
    max_dur = max((c.duration for c in slowest), default=1.0) or 1.0
    slow_rows = "".join(
        f'<div class="bar-row">'
        f'<div class="bar-label"><span class="dom-pill">{e(c.domain)}</span> {e(c.name)}</div>'
        f'<div class="bar-track"><div class="bar-fill" style="width:{max(3.0, 100.0 * c.duration / max_dur):.1f}%"></div></div>'
        f'<div class="bar-val">{c.duration:.2f}s</div>'
        f"</div>"
        for c in slowest
    )

    case_rows = "".join(
        f'<tr data-domain="{e(c.domain)}" class="st-{e(c.status)}">'
        f'<td><span class="st-badge st-{e(c.status)}">{e(c.status.upper())}</span></td>'
        f'<td><span class="dom-pill">{e(c.domain)}</span></td>'
        f'<td><span class="tier-pill">{e(c.tier)}</span></td>'
        f"<td><code>{e(c.classname)}::{e(c.name)}</code></td>"
        f'<td class="num">{c.duration:.3f}s</td>'
        f"</tr>"
        for c in summary.cases
    )

    now_iso = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")
    cmd_str = " ".join(summary.command)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>AgentOS QA Report · {e(summary.mode)} · {badge_txt}</title>
  <style>
    :root {{
      --bg: #f6f8fa; --surface: #ffffff; --border: #d8dee4; --text: #1f2328;
      --muted: #59636e; --green: #1a7f37; --green-bg: #dafbe1;
      --red: #cf222e; --red-bg: #ffebe9; --blue: #0969da; --blue-bg: #ddf4ff;
    }}
    * {{ box-sizing: border-box; }}
    body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--text); line-height: 1.45; }}
    .wrap {{ max-width: 1280px; margin: 0 auto; padding: 24px; }}
    header {{ display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 20px; }}
    h1 {{ font-size: 22px; margin: 0; }}
    h2 {{ font-size: 16px; margin: 0 0 12px 0; }}
    .status-pill {{ padding: 6px 14px; border-radius: 999px; font-weight: 700; font-size: 13px; }}
    .status-pill.ok {{ background: var(--green-bg); color: var(--green); }}
    .status-pill.fail {{ background: var(--red-bg); color: var(--red); }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 14px; margin-bottom: 20px; }}
    .kpi {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }}
    .kpi-label {{ font-size: 12px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.04em; }}
    .kpi-val {{ font-size: 26px; font-weight: 700; margin: 4px 0; }}
    .progress {{ height: 6px; background: #eaeef2; border-radius: 999px; overflow: hidden; }}
    .progress > div {{ height: 100%; background: var(--green); }}
    .panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 18px; margin-bottom: 20px; }}
    .muted {{ color: var(--muted); font-size: 13px; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }}
    .chip {{ background: #eff2f5; padding: 2px 8px; border-radius: 6px; font-size: 12px; }}
    .dom-pill {{ display: inline-block; background: var(--blue-bg); color: var(--blue); padding: 2px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; }}
    .tier-pill {{ display: inline-block; background: #eff2f5; color: var(--text); padding: 2px 8px; border-radius: 6px; font-size: 11px; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
    th, td {{ border-bottom: 1px solid var(--border); padding: 10px; text-align: left; vertical-align: middle; }}
    th {{ background: #f6f8fa; font-weight: 600; }}
    .cell {{ text-align: center; border-radius: 6px; }}
    .cell-pass {{ background: #f0fdf4; color: var(--green); font-weight: 600; }}
    .cell-fail {{ background: var(--red-bg); color: var(--red); font-weight: 700; }}
    .cell-time {{ font-size: 11px; color: var(--muted); font-weight: 400; }}
    .dom-btn {{ background: none; border: none; padding: 0; text-align: left; cursor: pointer; color: inherit; display: flex; flex-direction: column; }}
    .dom-btn span {{ font-size: 12px; color: var(--muted); }}
    .dom-btn:hover strong {{ color: var(--blue); text-decoration: underline; }}
    .guides a {{ color: var(--blue); text-decoration: none; font-size: 12px; }}
    .guides a:hover {{ text-decoration: underline; }}
    .gallery {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(340px, 1fr)); gap: 16px; }}
    .shot-card {{ border: 1px solid var(--border); border-radius: 8px; overflow: hidden; background: #fafbfc; }}
    .shot-card img {{ width: 100%; height: 200px; object-fit: cover; object-position: top; display: block; border-bottom: 1px solid var(--border); }}
    .shot-meta {{ padding: 10px 12px; font-size: 13px; }}
    .trace-cmd {{ margin-top: 6px; background: #f6f8fa; border: 1px solid var(--border); border-radius: 6px; padding: 4px 8px; font-size: 11px; overflow-x: auto; }}
    .bar-row {{ display: grid; grid-template-columns: 280px 1fr 70px; align-items: center; gap: 10px; margin-bottom: 8px; font-size: 12px; }}
    .bar-label {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
    .bar-track {{ background: #eaeef2; height: 10px; border-radius: 999px; overflow: hidden; }}
    .bar-fill {{ background: var(--blue); height: 100%; }}
    .bar-val, .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .fail-box {{ border: 1px solid #ff818266; background: var(--red-bg); border-radius: 8px; padding: 10px 12px; margin-bottom: 10px; }}
    .fail-box pre {{ margin: 8px 0 0; padding: 10px; background: #fff; border-radius: 6px; overflow-x: auto; font-size: 12px; }}
    .st-badge {{ padding: 2px 7px; border-radius: 6px; font-size: 11px; font-weight: 700; }}
    .st-badge.st-passed {{ background: var(--green-bg); color: var(--green); }}
    .st-badge.st-failed {{ background: var(--red-bg); color: var(--red); }}
    .st-badge.st-skipped {{ background: #eff2f5; color: var(--muted); }}
    .filter-bar {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; gap: 8px; flex-wrap: wrap; }}
    .reset-btn {{ background: #eff2f5; border: 1px solid var(--border); border-radius: 6px; padding: 4px 10px; cursor: pointer; font-size: 12px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>Super Agent Visual QA Dashboard · <code>{e(summary.mode)}</code></h1>
        <div class="muted">{e(now_iso)} · Git <code>{e(summary.git_ref)}</code> · Command: <code>{e(cmd_str)}</code></div>
      </div>
      <span class="status-pill {badge_cls}">{badge_txt}</span>
    </header>

    <section class="kpis">
      <div class="kpi">
        <div class="kpi-label">Test Outcomes</div>
        <div class="kpi-val">{summary.passed} / {summary.total}</div>
        <div class="progress"><div style="width:{pass_pct:.1f}%"></div></div>
        <div class="muted" style="margin-top:6px">{summary.failed} failed · {summary.skipped} skipped</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Wall-Clock Duration</div>
        <div class="kpi-val">{summary.wall_seconds:.2f}s</div>
        <div class="muted">Cumulative: {summary.cumulative_seconds:.2f}s ({speedup:.1f}x parallel)</div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Core Line Coverage</div>
        <div class="kpi-val">{e(cov_str)}</div>
        <div class="muted">Target: &ge; 80.0% on <code>src/agentos</code></div>
      </div>
      <div class="kpi">
        <div class="kpi-label">Visual E2E Artifacts</div>
        <div class="kpi-val">{len(screenshots)} shots · {traces_count} traces</div>
        <div class="muted">Playwright Chrome snapshots &amp; timelines</div>
      </div>
    </section>

    {affected_html}
    {failures_html}

    <section class="panel">
      <h2>8 Product Domains &times; Execution Tiers Matrix</h2>
      <p class="muted">Click any domain name to filter the executed test list below, or open its living manual casebooks.</p>
      <table>
        <thead>
          <tr>
            <th>Product Domain</th>
            <th>{e(TIER_LABELS["unit"])}</th>
            <th>{e(TIER_LABELS["integration"])}</th>
            <th>{e(TIER_LABELS["e2e"])}</th>
            <th>Living Manual Casebooks (<code>testcases/</code>)</th>
          </tr>
        </thead>
        <tbody>
          {''.join(matrix_rows)}
        </tbody>
      </table>
    </section>

    {gallery_html}

    <section class="panel">
      <h2>Slowest Executed Tests</h2>
      {slow_rows or '<div class="muted">No test timings recorded.</div>'}
    </section>

    <section class="panel">
      <div class="filter-bar">
        <h2 style="margin:0">Executed Test Cases (<span id="shown-count">{summary.total}</span>)</h2>
        <div>
          <span id="active-filter" class="muted">Showing all domains</span>
          <button class="reset-btn" onclick="filterDomain('')">Show all</button>
        </div>
      </div>
      <table>
        <thead>
          <tr><th>Status</th><th>Domain</th><th>Tier</th><th>Test Case</th><th class="num">Time</th></tr>
        </thead>
        <tbody id="cases-tbody">
          {case_rows}
        </tbody>
      </table>
    </section>
  </div>
  <script>
    function filterDomain(dom) {{
      const rows = document.querySelectorAll('#cases-tbody tr');
      let shown = 0;
      rows.forEach(r => {{
        const match = !dom || r.getAttribute('data-domain') === dom;
        r.style.display = match ? '' : 'none';
        if (match) shown++;
      }});
      document.getElementById('shown-count').textContent = String(shown);
      document.getElementById('active-filter').textContent = dom ? ('Filtered by domain: ' + dom) : 'Showing all domains';
    }}
  </script>
</body>
</html>
"""


def write_report_bundle(summary: SuiteSummary, run_dir: Path, latest_dir: Path) -> Path:
    run_dir.mkdir(parents=True, exist_ok=True)
    html_text = render_html_report(summary, run_dir)
    index_path = run_dir / "index.html"
    index_path.write_text(html_text, encoding="utf-8")

    summary_json = {
        "mode": summary.mode,
        "exit_code": summary.exit_code,
        "wall_seconds": round(summary.wall_seconds, 3),
        "cumulative_seconds": round(summary.cumulative_seconds, 3),
        "total": summary.total,
        "passed": summary.passed,
        "failed": summary.failed,
        "skipped": summary.skipped,
        "coverage_percent": summary.coverage_percent,
        "git_ref": summary.git_ref,
        "command": summary.command,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary_json, indent=2), encoding="utf-8")

    if latest_dir.resolve() != run_dir.resolve():
        if latest_dir.exists():
            shutil.rmtree(latest_dir)
        shutil.copytree(run_dir, latest_dir)
    return latest_dir / "index.html"


def print_static_matrix() -> int:
    cmd = [sys.executable, "-m", "pytest", "--collect-only", "-q"]
    proc = subprocess.run(cmd, cwd=REPO_ROOT, text=True, capture_output=True, check=False)
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout + proc.stderr)
        return proc.returncode

    by_dom_tier: dict[tuple[str, str], list[str]] = {}
    for mod, (dom, tier) in sorted(MODULE_CLASSIFICATION.items()):
        if (TESTS_DIR / mod).exists():
            by_dom_tier.setdefault((dom, tier), []).append(mod)

    print("AgentOS 8-Domain x 4-Tier QA Matrix (module inventory):")
    print("-" * 88)
    print(f"{'Domain':16s} | {'Unit':6s} | {'Integration':11s} | {'Browser E2E':11s} | Manual Guides")
    print("-" * 88)
    for dom in DOMAINS:
        u = len(by_dom_tier.get((dom, "unit"), []))
        i = len(by_dom_tier.get((dom, "integration"), []))
        e2e_cnt = len(by_dom_tier.get((dom, "e2e"), []))
        if dom != "workspace" and (TESTS_DIR / "test_e2e_browser.py").exists():
            e2e_cnt += 1  # per-domain golden smoke journey in test_e2e_browser.py
        g = len(DOMAIN_CASEBOOKS.get(dom, ()))
        print(f"{dom:16s} | {u:6d} | {i:11d} | {e2e_cnt:11d} | {g:d} guide(s)")
    print("-" * 88)
    tail_lines = [ln for ln in proc.stdout.strip().splitlines() if "collected" in ln]
    if tail_lines:
        print(tail_lines[-1])
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="subcommand", required=True)

    p_aff = sub.add_parser("affected", help="Run impacted unit/integration + domain browser E2E smoke for git diff")
    p_aff.add_argument("--base", default=None, help="Optional git revision to diff against (default: working tree or HEAD~1)")

    sub.add_parser("smoke", help="Run all 8-domain full-stack browser E2E smoke journeys")

    p_dom = sub.add_parser("domain", help="Run tests for one product domain")
    p_dom.add_argument("name", choices=DOMAINS)
    p_dom.add_argument("--tier", choices=TIERS, default=None)

    p_tier = sub.add_parser("tier", help="Run tests for one execution tier")
    p_tier.add_argument("name", choices=TIERS)

    sub.add_parser("full", help="Run full parallel backend + browser E2E suite with coverage")
    sub.add_parser("matrix", help="Print the 8-Domain x 4-Tier inventory and verify strict collection")

    for p in (p_aff, sub.choices["smoke"], p_dom, p_tier, sub.choices["full"]):
        p.add_argument("--workers", default="auto", help="pytest-xdist workers (default: auto; use 0 for serial)")
        p.add_argument("--headed", action="store_true", help="Show Chrome browser window during E2E runs")
        p.add_argument("--slowmo", type=int, default=0, help="Slow Playwright actions by N ms")
        p.add_argument("--trace", action="store_true", help="Record Playwright trace.zip for all executed browser tests")
        p.add_argument("--cov", action="store_true", help="Collect src/agentos coverage JSON & terminal summary")
        p.add_argument("--output-dir", default="", help="Optional custom output directory for report bundle")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "matrix":
        return print_static_matrix()

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    reports_root = REPO_ROOT / "dist" / "test-reports"
    run_dir = Path(args.output_dir).resolve() if args.output_dir else (reports_root / f"{stamp}-{args.subcommand}")
    latest_dir = reports_root / "latest"
    artifacts_dir = run_dir / "artifacts"
    junit_path = run_dir / "junit.xml"
    cov_path = run_dir / "coverage.json"
    run_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    pytest_cmd: list[str] = [sys.executable, "-m", "pytest"]
    affected_plan: AffectedPlan | None = None
    workers = str(args.workers)

    if args.subcommand == "smoke":
        pytest_cmd.extend(["tests/test_e2e_browser.py", "-m", "e2e and smoke"])
        workers = "0"  # Single module reuses 1 Chrome browser instance sequentially
    elif args.subcommand == "affected":
        changed = detect_changed_files(args.base)
        affected_plan = resolve_affected_domains(changed)
        print(f"[qa] Changed files ({len(affected_plan.changed_files)}): {', '.join(affected_plan.changed_files) or '(clean -> smoke)'}")
        print(f"[qa] Impacted domains: {', '.join(affected_plan.domains)}")
        if affected_plan.docs_only:
            pytest_cmd.extend(list(affected_plan.direct_test_files))
            workers = "0"
        elif affected_plan.marker_expression:
            pytest_cmd.extend(["-m", affected_plan.marker_expression])
    elif args.subcommand == "domain":
        expr = args.name if not args.tier else f"{args.name} and {args.tier}"
        pytest_cmd.extend(["-m", expr])
        if args.tier == "unit":
            workers = "0"
    elif args.subcommand == "tier":
        pytest_cmd.extend(["-m", args.name])
        if args.name in ("unit", "e2e"):
            workers = "0"
    elif args.subcommand == "full":
        args.cov = True

    if workers == "auto":
        # Cap parallel PostgreSQL worker pools to 8 so default max_connections=100 never saturates.
        workers = str(min(os.cpu_count() or 4, 8))
    if workers != "0":
        pytest_cmd.extend(["-n", workers, "--dist", "loadfile"])

    trace_policy = "on" if (args.trace or args.subcommand == "smoke") else "retain-on-failure"
    pytest_cmd.extend(
        [
            f"--junitxml={junit_path}",
            "-o",
            "junit_family=xunit1",
            f"--qa-artifacts-dir={artifacts_dir}",
            f"--pw-trace={trace_policy}",
        ]
    )
    if args.headed:
        pytest_cmd.append("--headed")
    if args.slowmo > 0:
        pytest_cmd.extend(["--slowmo", str(args.slowmo)])
    if args.cov:
        pytest_cmd.extend(
            [
                "--cov=src/agentos",
                f"--cov-report=json:{cov_path}",
                "--cov-report=term-missing",
            ]
        )

    env = os.environ.copy()
    env.setdefault("AGENTOS_TEST_DB_URL", "postgresql:///agentos_test")

    t0 = time.monotonic()
    proc = subprocess.run(pytest_cmd, cwd=REPO_ROOT, env=env, check=False)
    wall = time.monotonic() - t0

    cases = parse_junit_xml(junit_path)
    cov_pct = parse_coverage_json(cov_path) if args.cov else None
    summary = SuiteSummary(
        mode=args.subcommand,
        command=["pytest", *pytest_cmd[3:]],
        wall_seconds=wall,
        exit_code=proc.returncode,
        git_ref=_git_short_ref(),
        cases=cases,
        coverage_percent=cov_pct,
        affected_plan=affected_plan,
    )
    latest_html = write_report_bundle(summary, run_dir, latest_dir)
    print(
        f"[qa] {summary.passed}/{summary.total} passed, {summary.failed} failed "
        f"in {wall:.2f}s -> Visual report: {latest_html}"
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
