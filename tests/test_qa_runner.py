"""Unit tests for the 8-Domain x 4-Tier QA catalog, diff-impact selector, and HTML report generator."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import conftest
import qa
from qa_catalog import (
    DOMAIN_CASEBOOKS,
    DOMAINS,
    MODULE_CLASSIFICATION,
    TIERS,
    resolve_affected_domains,
)


def test_every_collected_module_is_classified_and_casebooks_exist() -> None:
    test_files = sorted(p.name for p in (REPO_ROOT / "tests").glob("test_*.py"))
    test_files.append("acceptance_ui.py")
    missing = [name for name in test_files if name not in MODULE_CLASSIFICATION]
    assert not missing, f"Unclassified test modules: {missing}"

    seen_domains: set[str] = set()
    seen_tiers: set[str] = set()
    for mod, (dom, tier) in MODULE_CLASSIFICATION.items():
        assert dom in DOMAINS, f"Invalid domain {dom} for {mod}"
        assert tier in TIERS, f"Invalid tier {tier} for {mod}"
        seen_domains.add(dom)
        seen_tiers.add(tier)
    assert seen_domains == set(DOMAINS)
    assert {"unit", "integration", "e2e"}.issubset(seen_tiers)

    for dom in DOMAINS:
        guides = DOMAIN_CASEBOOKS.get(dom, ())
        assert guides, f"Domain {dom} has zero linked manual casebooks"
        for title, rel_path in guides:
            assert title
            assert (REPO_ROOT / rel_path).is_file(), f"Missing manual guide {rel_path}"


def test_unclassified_module_raises_pytest_usage_error() -> None:
    fake_item = SimpleNamespace(
        fspath="/tmp/test_brand_new_unregistered_feature.py",
        user_properties=[],
        iter_markers=lambda: iter(()),
        add_marker=lambda _m: None,
        get_closest_marker=lambda _n: None,
    )
    with pytest.raises(pytest.UsageError, match="Unclassified test module"):
        conftest.pytest_collection_modifyitems(None, [fake_item])  # type: ignore[arg-type]


def test_resolve_affected_domains_maps_targeted_and_cross_cutting_changes() -> None:
    # Domain-targeted edit -> only `models` + `workspace`
    plan_models = resolve_affected_domains(["src/agentos/image_generation.py", "src/agentos/static/models.js"])
    assert plan_models.domains == ("workspace", "models")
    assert not plan_models.cross_cutting
    assert not plan_models.docs_only
    assert "models" in plan_models.marker_expression
    assert "e2e and smoke" in plan_models.marker_expression

    # Sandbox edit -> `sandbox`
    plan_sb = resolve_affected_domains(["src/agentos/sandbox_projects.py"])
    assert plan_sb.domains == ("sandbox",)
    assert "sandbox" in plan_sb.marker_expression

    # Cross-cutting Store edit -> all 8 domains + unit/smoke expression
    plan_core = resolve_affected_domains(["src/agentos/store_execution.py"])
    assert plan_core.cross_cutting
    assert plan_core.domains == DOMAINS
    assert plan_core.marker_expression == "unit or (e2e and smoke)"

    # Docs-only edit -> fast docs/catalog check
    plan_docs = resolve_affected_domains(["testcases/README.md", "docs/KUBERNETES.md"])
    assert plan_docs.docs_only
    assert "tests/test_qa_runner.py" in plan_docs.direct_test_files


def test_junit_xml_parsing_and_self_contained_html_report(tmp_path: Path) -> None:
    junit_xml = tmp_path / "junit.xml"
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "shot1.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    (artifacts / "shot1.trace.zip").write_bytes(b"PK\x03\x04")

    junit_xml.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite name="pytest" tests="2" failures="0" errors="0" skipped="0" time="1.50">
  <testcase classname="tests.test_protocol_units" name="test_header_isolation" time="0.12">
    <properties>
      <property name="domain" value="models"/>
      <property name="tier" value="unit"/>
      <property name="smoke" value="false"/>
    </properties>
  </testcase>
  <testcase classname="tests.test_e2e_browser" name="test_e2e_models_gemini" time="1.38">
    <properties>
      <property name="domain" value="models"/>
      <property name="tier" value="e2e"/>
      <property name="smoke" value="true"/>
      <property name="screenshot" value="shot1.png"/>
      <property name="trace" value="shot1.trace.zip"/>
    </properties>
  </testcase>
</testsuite>
""",
        encoding="utf-8",
    )
    cov_json = tmp_path / "coverage.json"
    cov_json.write_text('{"totals": {"percent_covered": 87.42}}', encoding="utf-8")

    cases = qa.parse_junit_xml(junit_xml)
    assert len(cases) == 2
    assert cases[1].domain == "models" and cases[1].tier == "e2e" and cases[1].smoke is True
    assert cases[1].screenshots == ["shot1.png"]
    assert cases[1].traces == ["shot1.trace.zip"]
    assert qa.parse_coverage_json(cov_json) == 87.42

    summary = qa.SuiteSummary(
        mode="affected",
        command=["pytest", "-m", "models"],
        wall_seconds=1.0,
        exit_code=0,
        git_ref="release/baseline@test",
        cases=cases,
        coverage_percent=87.42,
        affected_plan=resolve_affected_domains(["src/agentos/image_generation.py"]),
    )
    latest_dir = tmp_path / "latest"
    out_html = qa.write_report_bundle(summary, tmp_path, latest_dir)
    rendered = out_html.read_text(encoding="utf-8")
    assert "Super Agent Visual QA Dashboard" in rendered
    assert "87.4%" in rendered
    assert "artifacts/shot1.png" in rendered
    assert "uv run playwright show-trace" in rendered
    assert "http://" not in rendered and "https://" not in rendered
