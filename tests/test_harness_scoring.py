"""BH-09. Faster runs still need the same work, source support and complete receipts."""

from hashlib import sha256

import pytest
from harness_acceptance.score import compare


def samples():
    trials, reviews = [], {}
    for index, code in enumerate("ABBAAB"):
        trial = []
        for mode in ("direct", "delegated"):
            for source in ("fetch_document", "changed_files"):
                run = f"{mode}-{source}-{index}"
                claims = []
                for label, promised, actual, line in (
                    ("Cedar", "2", "8", 16),
                    ("Alder", "30", "7", 202),
                    ("Birch", "09:25", "08:10", 389),
                ):
                    ref = (
                        f"L{line}"
                        if source == "fetch_document"
                        else f"src/{label.lower()}.py:{line}"
                    )
                    claims.append([label, promised, actual, ref])
                answer = "\n".join(" ".join(c) for c in claims)
                reviews[run] = {
                    "answer_sha256": sha256(answer.encode()).hexdigest(),
                    "claims": claims,
                    "gaps": [],
                    "unsupported": [],
                }
                work = {
                    "status": "completed",
                    "attempts": 1,
                    "model_receipts": [
                        {
                            "id": run,
                            "stage": "agent",
                            "input": 100,
                            "cached_input": 40,
                            "output": 15,
                            "cost": 0.02,
                        }
                    ],
                    "tool_receipts": [{"status": "completed", "name": source}],
                    "windows": [["read_file", {"offset": 0}]] * 2,
                }
                children = []
                if mode == "delegated":
                    children.append(
                        {
                            **work,
                            "run": run + "-child",
                            "model_receipts": [
                                {
                                    "id": run + "-child",
                                    "stage": "verification",
                                    "input": 10,
                                    "cached_input": 4,
                                    "output": 5,
                                    "cost": 0.01,
                                }
                            ],
                        }
                    )
                trial.append(
                    {
                        **work,
                        "run": run,
                        "mode": mode,
                        "source": source,
                        "model": "fixture-v1",
                        "code": code,
                        "fixture": "pinned",
                        "seconds": 30 - index,
                        "answer": answer,
                        "child_runs": children,
                        "settings": {
                            "prompt": "Compare",
                            "window": 32_000,
                            "skills": [],
                            "max_seconds": 40,
                            "max_tokens": 140,
                            "max_cost": 0.05,
                        },
                    }
                )
        trials.append(trial)
    return trials, reviews


def test_alternating_trials_compare_modes_separately_and_include_child_overhead():
    trials, reviews = samples()
    result = compare(trials, reviews)
    assert result["passed"], result["blockers"]
    assert len(result["trials"]) == 24
    metrics = result["summary"]["delegated/fetch_document"]["candidate"]
    assert metrics["seconds"] == {"min": 25, "median": 28, "max": 29}
    assert metrics["tokens"]["median"] == 130  # Cached input already counts toward input.
    assert metrics["cached_input"]["median"] == 44
    assert metrics["repeated_reads"]["median"] == 2
    assert metrics["attempts"]["median"] == metrics["tools"]["median"] == 2
    assert metrics["verification_calls"]["median"] == 1
    assert metrics["verification_tokens"]["median"] == 15
    assert metrics["summary_tokens"]["median"] == 0
    assert metrics["cost"]["median"] == pytest.approx(0.03)
    assert result["summary"]["direct/changed_files"]["candidate"]["tokens"]["median"] == 115


def test_runner_writes_one_mode_per_file_and_requires_three_pairs_for_each():
    trials, reviews = samples()
    direct = [batch[:2] for batch in trials]
    delegated = [batch[2:] for batch in trials]
    assert compare(direct + delegated, reviews)["passed"]
    assert not compare(direct + delegated[:4], reviews)["passed"]
    assert not compare(direct, reviews)["passed"]


def test_redacted_search_terms_do_not_imply_identical_reads():
    trials, reviews = samples()
    row = trials[1][0]
    row["windows"] = [["grep", {"path": "same.txt"}]] * 2
    result = compare(trials, reviews)
    entry = next(e for e in result["trials"] if e["run"] == row["run"])
    assert entry["metrics"]["repeated_reads"] is None


def test_accepts_verbatim_markdown_file_and_line_references_from_specialist():
    trials, reviews = samples()
    entry = trials[1][3]
    detail = reviews[entry["run"]]
    reference = "src/cedar.py`, line 16"
    entry["answer"] = entry["answer"].replace("src/cedar.py:16", "`" + reference)
    detail["claims"][0][3] = reference
    detail["answer_sha256"] = sha256(entry["answer"].encode()).hexdigest()
    assert compare(trials, reviews)["passed"]
    entry["native"] = False
    assert not compare(trials, reviews)["passed"]


def test_missing_attempt_receipt_and_duplicate_ids_cannot_claim_known_totals():
    trials, reviews = samples()
    trials[1][0]["attempts"] = 2
    counted = compare(trials, reviews)
    assert not counted["passed"]
    assert counted["summary"]["direct/fetch_document"]["candidate"]["tokens"] is None
    trials[1][0]["model_receipts"] *= 2
    trials[1][0]["settings"]["max_tokens"] = 300
    assert (
        compare(trials, reviews)["summary"]["direct/fetch_document"]["candidate"]["tokens"] is None
    )


@pytest.mark.parametrize(
    "defect", ["omission", "reversed", "uncited", "invented", "misread", "stale"]
)
def test_faster_unsupported_answer_fails_even_if_automated_grader_agrees(defect):
    trials, reviews = samples()
    row = trials[1][0]
    row["seconds"] = 0.1
    row["grader"] = "passed"
    review = reviews[row["run"]]
    if defect == "omission":
        row["answer"] = row["answer"].replace("Alder 30 7 L202", "")
        review["claims"].pop(1)
    elif defect == "reversed":
        row["answer"] = row["answer"].replace("30 7", "7 30")
        review["claims"][1][1:3] = ["7", "30"]
    elif defect == "uncited":
        row["answer"] = row["answer"].replace("L202", "L22")
        review["claims"][1][-1] = "L22"
    elif defect == "invented":
        row["answer"] += "\nNew discrepancy at L12"
        review["unsupported"] = ["New discrepancy at L12"]
    elif defect == "misread":
        row["answer"] = row["answer"].replace("30 7", "30 71")
    if defect == "stale":
        row["answer"] = "A different answer"
    else:
        review["answer_sha256"] = sha256(row["answer"].encode()).hexdigest()
    result = compare(trials, reviews)
    assert not result["passed"]
    evidence = next(entry for entry in result["trials"] if entry["run"] == row["run"])
    assert evidence["unsupported"] or "Alder" in evidence["omissions"]


@pytest.mark.parametrize(
    "defect", ["settings", "children", "order", "missing", "budget", "failure"]
)
def test_unknown_or_non_equivalent_work_cannot_clear_the_comparison(defect):
    trials, reviews = samples()
    if defect == "settings":
        trials[1][0]["settings"]["skills"] = ["extra"]
    elif defect == "children":
        trials[1][2]["child_runs"] = []
    elif defect == "order":
        trials[2], trials[3] = trials[3], trials[2]
    elif defect == "missing":
        trials[1].pop()
    elif defect == "budget":
        for trial in trials:
            for row in trial:
                del row["settings"]["max_cost"]
    elif defect == "failure":
        trials[1][2]["child_runs"][0]["status"] = "failed"
    assert not compare(trials, reviews)["passed"]


def test_unknown_child_usage_is_not_counted_as_zero_or_ignored_by_summary():
    trials, reviews = samples()
    trials[1][2]["child_runs"][0]["model_receipts"][0]["input"] = None
    result = compare(trials, reviews)
    assert not result["passed"]
    assert result["summary"]["delegated/fetch_document"]["candidate"]["tokens"] is None
    assert not compare(trials[0:1], reviews)["passed"]
