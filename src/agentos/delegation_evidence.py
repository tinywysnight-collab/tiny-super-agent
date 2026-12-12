"""Render verified evidence for delegated work, including historical tool receipts."""

import json
from collections.abc import Sequence

from .store import Row


def selection_instructions(results: Sequence[Row], direct: Sequence[Row], choices: Sequence[Row]) -> str:
    receipts = [*direct, *(item for child in results for item in child["evidence"])]
    if not any(item["name"] in {"weather", "github_readme"} for item in receipts):
        return ""
    instructions = (
        'Return {"sections":["exact passage", ...], "direct_quotes":[["passage"], ...]}. '
        "Select passages from the accepted answers and direct results in their original order. "
        "Use an empty selection where the requested information is unavailable."
    )
    if choices:
        instructions += ' Include a "title" only when it exactly matches a title the member supplied.'
    return instructions


def weather_reading(result: Row) -> str:
    current = result.get("current", {})
    if current.get("temperature_2m") is None:
        return ""
    temperature = f"{current['temperature_2m']}{result.get('units', {}).get('temperature_2m', '')}"
    fields = [result.get("city"), temperature, current.get("time"), result.get("timezone")]
    if current.get("weather_code") is not None:
        fields.append(f"WMO {current['weather_code']}")
    return " · ".join(str(field) for field in fields if field)


def direct_result(receipt: Row, quotes: object, locale: str) -> str:
    result = receipt["result"]
    source = result.get("source") if isinstance(result, dict) else None
    if receipt["name"] == "github_readme" and isinstance(result, dict) and isinstance(result.get("text"), str):
        text: str = result["text"]
        if isinstance(quotes, list) and all(isinstance(q, str) and q.strip() and q in text for q in quotes):
            truncated = result.get("truncated", True)
            if locale == "zh-CN":
                scope = "已读取的 README 节选" if truncated else "已读取的 README"
                absent = f"{scope}未提供所问内容。"
            else:
                scope = "recorded README excerpt" if truncated else "recorded README"
                absent = f"The {scope} does not provide the requested information."
            text = "\n\n".join(quotes) or absent
    elif receipt["name"] == "weather" and isinstance(result, dict) and (reading := weather_reading(result)):
        text = reading
    else:
        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False)
    return text + "\n" + source if isinstance(source, str) and source and source not in text else text


def child_answer(child: Row) -> str:
    evidence = child["evidence"]
    if any(receipt["name"] == "github_readme" for receipt in evidence):
        # The child's narrative can attach a real URL to an invented instruction.
        # Only publish findings checked against each stored README. Other business
        # receipts from the same assignment still contribute their own results.
        return "\n".join(
            receipt.get("finding", receipt["result"].get("source", "")) if receipt["name"] == "github_readme"
            else direct_result(receipt, None, "en") for receipt in evidence
        )
    return str(child.get("answer") or "")


def grounded_summary(
    results: list[Row], locale: str, selection: str = "", direct: Sequence[Row] = (),
    clarifications: Sequence[Row] = (),
) -> str:
    # The parent selects highlights. The published facts and source links come from
    # the accepted assignments and the business tools the parent itself executed.
    try:
        chosen = json.loads(selection) if selection else {}
    except ValueError:
        chosen = {}
    sections = chosen.get("sections", []) if isinstance(chosen, dict) else []
    parts = []
    for i, child in enumerate(results):
        text = child_answer(child)
        excerpt = sections[i] if isinstance(sections, list) and i < len(sections) else None
        evidence = child["evidence"]
        receipt_names = {entry["name"] for entry in evidence}
        readings = [weather_reading(entry["result"]) for entry in evidence if entry["name"] == "weather"]
        readings = [reading for reading in readings if reading]
        if readings and receipt_names == {"weather"}:
            text = ""
        elif ("github_readme" not in receipt_names and isinstance(excerpt, str)
              and excerpt.strip() and excerpt.strip() in text):
            text = excerpt.strip()
        # Keep the complete README finding, including documented steps or their
        # reported absence. A URL-only model selection would discard that finding.
        if "github_readme" not in receipt_names:
            text = "\n".join(filter(None, [text, *readings]))
        for receipt in evidence:
            result = receipt["result"]
            source = result.get("source") if isinstance(result, dict) else None
            if isinstance(source, str) and source and source not in text:
                text += "\n" + source
        if child["status"] == "failed":
            missing = "未能取得结果" if locale == "zh-CN" else "Result unavailable"
            text = f"{text}\n{missing} ({child['error']})".strip()
        parts.append(f"{child['name']}\n{text}".strip())
    direct_quotes = chosen.get("direct_quotes", []) if isinstance(chosen, dict) else []
    for i, receipt in enumerate(direct):
        quotes = direct_quotes[i] if isinstance(direct_quotes, list) and i < len(direct_quotes) else None
        parts.append(direct_result(receipt, quotes, locale))
    heading = chosen.get("title") if isinstance(chosen, dict) else None
    if not heading and selection:
        heading = selection.splitlines()[0].lstrip("#").strip()
    return with_member_choices("\n\n".join(parts), clarifications, heading)


def with_member_choices(body: str, clarifications: Sequence[Row], heading: object = None) -> str:
    # Only a confirmed answer may become a title. Keep other answers with
    # their question, so a member preference stays distinct from a tool reading.
    title = ""
    details = []
    for item in clarifications:
        answer = item["answer"].strip()
        if answer == heading:
            title = answer
        elif answer not in body.splitlines():
            details.append(f"{item['prompt']}\n{answer}")
    return "\n\n".join(filter(None, [title, *details, body]))
