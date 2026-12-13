"""Compare matched synthetic trials, never change a runtime default.

Run score.py A1.json B1.json B2.json A2.json A3.json B3.json --reviews reviews.json.
Pass trial files in execution order, A = frozen baseline, B = candidate. Supply the
same alternating sequence for both direct and delegated runs, each file containing
one mode from matched.py. The optional independent review is a JSON object keyed by
run ID. Each value contains the exact UTF-8 answer_sha256, claims as lists of
[name, promised, configured, verbatim citation], and unsupported and gaps lists.
Reviewers extract all claims, including false positives, from the synthetic answers.
No review or a changed answer leaves support unknown. A successful comparison
does not attest to recovery, load testing or the other release checks.
"""

import argparse
import hashlib
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from statistics import median
from typing import Any

Row = dict[str, Any]
KEY = {
    "Cedar": ("2", "8", 16),
    "Alder": ("30", "7", 202),
    "Birch": ("09:25", "08:10", 389),
}
CASES = {
    f"{mode}/{source}"
    for mode in ("direct", "delegated")
    for source in ("fetch_document", "changed_files")
}


def support(row: Row, review: Row) -> Row:
    """Bind the independent transcription to this answer and to the pinned source."""
    answer = row["answer"]
    digest = hashlib.sha256(answer.encode()).hexdigest()
    checked = review.get("answer_sha256") == digest and all(
        isinstance(review.get(key), list) for key in ("claims", "unsupported", "gaps")
    )
    supported = {}
    unsupported = list(review["unsupported"]) if checked else []
    if checked:
        for claim in review["claims"]:
            if (
                not isinstance(claim, list)
                or len(claim) != 4
                or not all(isinstance(value, str) for value in claim)
            ):
                unsupported.append("Invalid claim transcription")
                continue
            label, promised, configured, citation = claim
            if label not in KEY:
                unsupported.append(label)
                continue
            before, after, line = KEY[label]
            if row["source"] == "fetch_document":
                reference = rf"(?:L|line\s+){line}"
            else:
                reference = rf"src/{label.lower()}\.py`?(?::|,?\s+line\s+|#L){line}"
            if (
                (promised, configured) == (before, after)
                and all(re.search(rf"(?<!\d){value}(?!\d)", answer) for value in (before, after))
                and re.fullmatch(reference, citation, re.IGNORECASE)
                and re.search(r"(?<!\w)" + re.escape(citation) + r"(?!\d)", answer)
                and label.lower() in answer.lower()
            ):
                supported[label] = citation
            else:
                unsupported.append(label)
    return {
        "answer_sha256": digest,
        "reviewed": checked,
        "supported": supported,
        "omissions": sorted(KEY.keys() - supported.keys()),
        "unsupported": unsupported,
        "gaps": review["gaps"] if checked else None,
    }


def known(value: Any) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0


def total(entries: list[Row], field: str) -> int | float | None:
    if not entries or not all(known(e.get(field)) for e in entries):
        return None
    values: list[int | float] = [entry[field] for entry in entries]
    return sum(values)


def repeated_reads(runs: list[Row]) -> int | None:
    repeats = 0
    for run in runs:
        if "windows" not in run:
            return None
        seen = set()
        for tool, args in run["windows"]:
            key = (tool, json.dumps(args, sort_keys=True))
            if key in seen:
                # Two searches of the same path can have different private search terms.
                if tool == "grep" and "pattern" not in args:
                    return None
                repeats += 1
            seen.add(key)
    return repeats


def metrics(row: Row) -> Row:
    runs = [row, *row.get("child_runs", [])]
    # Each run contributes its own receipts. Parent wall time includes waiting for children.
    models = [entry for run in runs for entry in run["model_receipts"]]
    tools = [entry for run in runs for entry in run["tool_receipts"]]
    accounted = all(
        run.get("attempts")
        == len(run["model_receipts"])
        == len({r["id"] for r in run["model_receipts"]})
        for run in runs
    )
    # A timeout with no usage receipt cannot silently reduce the reported totals.
    complete = models if accounted else []
    input_tokens, output = total(complete, "input"), total(complete, "output")
    tokens = input_tokens + output if input_tokens is not None and output is not None else None
    values: Row = {
        "seconds": row.get("seconds"),
        "children": len(runs) - 1,
        "attempts": total(runs, "attempts"),
        "receipts": len(models),
        "tools": len(tools),
        "failed_tools": sum(t["status"] == "failed" for t in tools),
        "repeated_reads": repeated_reads(runs),
        "input": input_tokens,
        "output": output,
        "cached_input": total(complete, "cached_input"),
        "tokens": tokens,
        "cost": total(complete, "cost"),
    }
    for stage, label in (("verification", "verification"), ("compaction", "summary")):
        matches = [entry for entry in complete if entry.get("stage") == stage]
        staged = complete and all(m.get("stage") for m in complete)
        values[label + "_calls"] = len(matches) if staged else None
        values[label + "_tokens"] = (
            sum(m["input"] + m["output"] for m in matches)
            if staged and all(known(m.get("input")) and known(m.get("output")) for m in matches)
            else None
        )
    return values


def compare(trials: list[list[Row]], reviews: dict[str, Row]) -> Row:
    problems: list[str] = []
    rows: list[Row] = []
    fingerprints: dict[str, Any] = {}
    builds: dict[str, str] = {}
    seen = set()
    measurements: dict[str, dict[str, list[Row]]] = defaultdict(lambda: defaultdict(list))
    indices: dict[str, int] = defaultdict(int)
    for batch in trials:
        cases: set[str] = set()
        modes = {record.get("mode", "direct") for record in batch}
        if not modes:
            problems.append("Missing trial data")
            continue
        for record in batch:
            run = record["run"]
            mode = record.get("mode", "direct")
            index = indices[mode]
            side = "baseline" if index % 4 in (0, 3) else "candidate"
            pair = index // 2 + 1
            case = f"{mode}/{record['source']}"
            prefix = f"Pair {pair} {side} {case} {run}"
            if case not in CASES or case in cases:
                problems.append(f"{prefix} unexpected or duplicate work")
            cases.add(case)
            if not record.get("code") or builds.setdefault(side, record["code"]) != record["code"]:
                problems.append(f"{prefix} inconsistent revision or trial order")
            if "native" in record and record["native"] != (side == "candidate"):
                problems.append(f"{prefix} wrong harness mode")
            children = record.get("child_runs", [])
            if (mode == "delegated") != bool(children):
                problems.append(f"{prefix} unmatched delegation")
            for component in [record, *children]:
                if component["run"] in seen:
                    problems.append(f"{prefix} repeated run")
                seen.add(component["run"])
                if component["status"] != "completed":
                    problems.append(f"{prefix} unfinished work")
            settings = record.get("settings", {})
            scope = (record.get("fixture"), record.get("model"), settings, len(children))
            if not all(scope[:3]) or fingerprints.setdefault(case, scope) != scope:
                problems.append(f"{prefix} missing or mismatched inputs")
            evidence = support(record, reviews.get(run, {}))
            if not evidence["reviewed"] or evidence["omissions"] or evidence["unsupported"]:
                problems.append(f"{prefix} missing or unsupported findings")
            counts = metrics(record)
            if not all(known(value) for value in counts.values()):
                problems.append(f"{prefix} incomplete measurements")
            for field in ("seconds", "tokens", "cost"):
                limit = settings.get("max_" + field)
                if not known(limit) or not known(counts[field]) or counts[field] > limit:
                    problems.append(f"{prefix} {field} budget unavailable or exceeded")
            measurements[case][side].append(counts)
            rows.append(
                {
                    "pair": pair,
                    "side": side,
                    "run": run,
                    "case": case,
                    "status": record["status"],
                    "metrics": counts,
                    **evidence,
                }
            )
        for mode in modes:
            indices[mode] += 1
            missing = {case for case in CASES - cases if case.startswith(mode + "/")}
            if missing:
                problems.append(f"Trial {indices[mode]} missing cases {sorted(missing)}")
    for mode in ("direct", "delegated"):
        if indices[mode] < 6 or indices[mode] % 2:
            problems.append(f"{mode} requires at least three complete alternating pairs")

    summary: Row = {}
    for case, sides in measurements.items():
        summary[case] = {}
        for side, entries in sides.items():
            stats: Row = {}
            for field in entries[0]:
                values = [entry[field] for entry in entries]
                stats[field] = (
                    {"min": min(values), "median": median(values), "max": max(values)}
                    if all(map(known, values))
                    else None
                )
            summary[case][side] = stats
    return {
        "passed": not problems,
        "blockers": problems,
        "builds": builds,
        "trials": rows,
        "summary": summary,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials", type=Path, nargs="+")
    parser.add_argument("--reviews", type=Path)
    args = parser.parse_args()
    reviews = json.loads(args.reviews.read_text()) if args.reviews else {}
    result = compare([json.loads(path.read_text()) for path in args.trials], reviews)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
