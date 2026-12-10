"""Browser acceptance against a running API and Worker (use an empty QA database)."""

import argparse
import json
import os
import re
from collections.abc import Callable

from playwright.sync_api import expect, sync_playwright


def run(
    base: str,
    user: str,
    password: str,
    restart_worker: Callable[[str], None] | None = None,
) -> None:
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"), headless=True)
        context = browser.new_context(locale="zh-CN")
        page = context.new_page()
        page.set_default_timeout(15000)
        page.goto(base)
        expect(page.locator("html")).to_have_attribute("lang", "en")

        def sign_in(p):
            p.locator("[name=username]").fill(user)
            p.locator("[name=password]").fill(password)
            p.locator("#login-submit").click()
            expect(p.locator("#logout")).to_be_attached()

        sign_in(page)
        page.locator("#account-toggle").click()
        page.locator("#locale").select_option("zh-CN")
        def rename_weather(name):
            editor = context.new_page()
            editor.goto(base + "/#edit/general")
            editor.locator("[name=name]").fill(name)
            editor.locator("#save-agent").click()
            expect(editor.locator("h1")).to_have_text(name)
            editor.close()

        rename_weather("天气助手")
        page.locator("#agents-link").click()
        page.locator("#new-agent").click()
        page.locator("[name=name]").fill("仓库阅读助手")
        page.locator("[name=instructions]").fill(
            "读取指定公开仓库的 README，引用原文中的启动步骤和来源。"
        )
        page.locator("[value=github_readme]").check()
        page.locator("#save-agent").click()
        expect(page.locator("#start-agent")).to_be_visible()
        page.reload()
        page.locator("#start-agent").click()
        expect(page.locator("#composer")).to_be_visible()
        page.locator("#router-link").click()
        page.locator("#mention").click()
        page.locator('[data-mention="general"]').click()
        page.locator("#composer").press("End")
        page.locator("#composer").press_sequentially("Weather today?")

        page.locator("#send").click()
        page.locator(".timeline .task-card").last.click()
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "waiting", timeout=240000
        )
        weather = page.url
        weather_api = base + "/api/threads/" + weather.split("#thread/")[1]
        waiting = page.request.get(weather_api).json()
        assert waiting["question_id"] and waiting["agent_name"] == "天气助手"
        assert waiting["messages"][0]["text"].startswith("@天气助手 ")
        if restart_worker:
            restart_worker(waiting["id"])
            restarted = page.request.get(weather_api).json()
            for field in ("status", "question_id", "messages", "usage", "execution_log"):
                assert restarted[field] == waiting[field], field
            assert [m["role"] for m in restarted["messages"]] == ["user", "assistant"]
        original_event = waiting["execution_log"][0]["events"][0]["data"]
        assert (original_event["agent_id"], original_event["agent"], original_event["version"]) == (
            "general", "天气助手", 1,
        )
        rename_weather("出行助手")
        expect(page.locator("#thread-agent")).to_contain_text("出行助手")
        renamed = page.request.get(weather_api).json()
        for field in ("id", "thread_id", "agent_id", "version", "question_id", "messages", "execution_log"):
            assert renamed[field] == waiting[field], field
        page.locator(".dispatch").click()
        expect(page.locator("#composer")).to_be_focused()
        expect(page.locator("#composer")).to_have_value("")
        page.locator("#composer").fill(
            "请读 https://github.com/pallets/flask 的 README，告诉我它列出的安装或启动步骤并附出处。"
        )
        page.locator("#send").click()
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "completed", timeout=240000
        )
        github = page.url
        expect(page.locator("#messages")).to_contain_text("github.com")
        expect(page.locator("#calls")).to_contain_text("github_readme")
        assert re.search(
            r"pip|flask run|Flask\(",
            page.locator("#messages .assistant").last.inner_text(),
            re.IGNORECASE,
        )
        # Ask about the exact snapshot already read. Derive the expected URL from its receipt.
        github_api = base + "/api/threads/" + github.split("#thread/")[1]
        original = page.request.get(github_api).json()
        def business_receipts(detail):
            assert detail["usage"]["tool_calls"] == len(detail["calls"])
            return [c["seq"] for c in detail["calls"] if not c["framework"]]

        snapshot = next(
            c["result"] for c in original["calls"] if c["name"] == "github_readme"
        )
        readme = snapshot["text"]
        references = re.findall(r"^\[([^]\n]+)\]:\s*(https?://\S+)", readme, re.MULTILINE)
        assert references, "Expected a Markdown reference definition in the Flask README"
        label, url = references[-1]
        page.locator("#composer").fill(
            f"Use the existing README only. What is the exact URL in its [{label}] link definition?"
        )
        page.locator("#composer").press("Enter")
        expect(page.locator("#messages .assistant")).to_have_count(2, timeout=240000)
        expect(page.locator("#messages .assistant").last).to_contain_text(url)
        continued = page.request.get(github_api).json()
        assert business_receipts(continued) == business_receipts(original)
        # The file was read successfully; a missing instruction is a different outcome from a 404.
        absent = "agentos-demo-bootstrap"
        assert absent not in readme.lower()
        page.locator("#composer").fill(
            f"只根据已读的 README，列出使用 {absent} 安装和启动的步骤；"
            "若原文未提供，请说明缺失并附 README 来源。"
        )
        page.locator("#composer").press("Enter")
        expect(page.locator("#messages .assistant")).to_have_count(3, timeout=240000)
        answer = page.locator("#messages .assistant").last.inner_text()
        assert re.search(
            r"没有|未(?:提供|给出|提及|包含|说明|列出|记录|描述|找到|出现)|并无|不包含", answer
        ), answer
        assert snapshot["source"] in answer, answer
        assert not re.search(
            rf"(?:pip install|npm (?:install|i)|npx|brew install)\s+{absent}\b|{absent}\s+(?:install|init|start|run)\b",
            answer,
            re.IGNORECASE,
        ), answer
        result = page.request.get(github_api).json()
        assert result["status"] == "completed" and not result["question_id"]
        assert business_receipts(result) == business_receipts(original)
        print(f"PASS missing README instructions cited {snapshot['source']} with no new read.", flush=True)
        page.locator("#composer").fill(
            "Use only the README, but first get a fresh copy from GitHub. "
            f"Give the URL in its [{label}] link definition and cite the README."
        )
        page.locator("#composer").press("Enter")
        expect(page.locator("#messages .assistant")).to_have_count(4, timeout=240000)
        refreshed = page.request.get(github_api).json()
        assert refreshed["status"] == "completed"
        previous = business_receipts(result)
        assert business_receipts(refreshed)[:-1] == previous
        last_run = refreshed["execution_log"][-1]["run"]
        (fresh_read,) = [c for c in refreshed["calls"] if c["run"] == last_run and not c["framework"]]
        assert fresh_read["name"] == "github_readme" and fresh_read["status"] == "completed"
        assert fresh_read["result"]["repository"] == "pallets/flask"
        fresh_reference = re.search(
            rf"^\[{re.escape(label)}\]:\s*(https?://\S+)", fresh_read["result"]["text"], re.MULTILINE
        )
        assert fresh_reference, f"Expected [{label}] in the refreshed README"
        answer = refreshed["messages"][-1]["text"]
        assert fresh_reference[1] in answer and fresh_read["result"]["source"] in answer, answer
        print(f"PASS explicit README refresh made one new read on run {last_run}.", flush=True)
        page.locator("#composer").fill("Greet me with the single English word Hello.")
        page.locator("#composer").press("Enter")
        expect(page.locator("#messages .assistant")).to_have_count(5, timeout=240000)
        ordinary = page.request.get(github_api).json()
        assert ordinary["status"] == "completed" and "hello" in ordinary["messages"][-1]["text"].lower()
        assert business_receipts(ordinary) == business_receipts(refreshed)
        events = ordinary["execution_log"][-1]["events"]
        assert sum(e["kind"] == "model_request" for e in events) == 1
        assert sum(e["kind"] == "model_response" for e in events) == 1
        print("PASS unrelated turn used one model request and no new GitHub read.", flush=True)
        page.goto(weather)
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "waiting"
        )
        reply = page.locator("#composer")
        reply.fill("上海")
        reply.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
        reply.press("Shift+Enter")
        expect(reply).to_have_value("上海\n")
        reply.press("Backspace")
        reply.press("Enter")
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "completed", timeout=240000
        )
        expect(page.locator("#calls")).to_contain_text("weather")
        finished = page.request.get(weather_api).json()
        assert all(finished[k] == waiting[k] for k in ("id", "thread_id", "agent_id", "version"))
        assert finished["execution_log"][0] == waiting["execution_log"][0]
        resumed = finished["execution_log"][1]
        dispatch = resumed["events"][0]["data"]
        assert (dispatch["question_id"], dispatch["agent"], dispatch["version"]) == (
            waiting["question_id"], "出行助手", waiting["version"],
        )
        weather_calls = [c for c in finished["calls"] if c["name"] == "weather"]
        assert len(weather_calls) == 1, [(c["args"].get("city"), c["status"]) for c in weather_calls]
        receipt = weather_calls[0]
        assert receipt["run"] == resumed["run"] and receipt["status"] == "completed"
        assert receipt["result"]["source"] == "https://open-meteo.com/"
        assert isinstance(receipt["result"]["current"]["temperature_2m"], (int, float))
        for log in finished["execution_log"]:
            kinds = [event["kind"] for event in log["events"]]
            assert kinds.count("model_request") == kinds.count("model_response") > 0
            if restart_worker:
                requests = [
                    e["data"]["request_id"] for e in log["events"] if e["kind"] == "model_request"
                ]
                receipts = [
                    e["data"]["call_id"] for e in log["events"] if e["kind"] == "model_response"
                ]
                assert sorted(requests) == sorted(receipts) and len(set(requests)) == len(requests)
        print(f"Rename PASS task={finished['id']} thread={finished['thread_id']} "
              f"agent={finished['agent_id']} v{finished['version']} question={waiting['question_id']} "
              f"weather_receipt={receipt['seq']} city={receipt['result']['city']} "
              f"model_receipts={finished['usage']['model_calls']}", flush=True)
        assert re.search(
            "上海|Shanghai", page.locator("#messages .assistant").last.inner_text(), re.IGNORECASE
        )
        expect(page.locator("#usage")).to_contain_text("估算费用")
        expect(page.locator("#execution-log")).to_contain_text("执行日志")
        expect(page.locator("#execution-log .trace-run")).to_have_count(2)
        expect(page.locator("#execution-log")).to_contain_text("weather")
        expect(page.locator("#calls[open], #execution-log[open]")).to_have_count(0)
        page.locator("#jump-log").click()
        page.locator("#execution-log [data-receipt]").last.click()
        expect(page.locator("#calls details[open]").last).to_be_visible()
        before = page.locator("#usage").get_attribute("data-total")
        assert before and int(before) > 0
        page.locator("#composer").fill("继续跟进")
        page.locator("#account-toggle").click()
        page.locator("#locale").select_option("en")
        expect(page.locator("html")).to_have_attribute("lang", "en")
        expect(page.locator("#composer")).to_have_value("继续跟进")
        assert page.url == weather
        if not page.locator("#logout").is_visible():
            page.locator("#account-toggle").click()
        page.locator("#logout").click()
        expect(page.locator("#login-submit")).to_be_visible()
        context.close()
        fresh = browser.new_context(locale="zh-CN")
        p = fresh.new_page()
        p.goto(base)
        sign_in(p)
        expect(p.locator("html")).to_have_attribute("lang", "en")
        p.locator("#tasks-link").click()
        expect(p.locator("[data-task-row]")).to_have_count(2)
        for label in ("Model requests", "Model receipts", "Priced receipts"):
            expect(p.locator(".metrics")).to_contain_text(label)
        expect(p.locator(".metrics")).to_contain_text("Estimated cost")
        usage = p.request.get(base + "/api/usage").json()
        assert usage["requests_complete"]
        assert usage["model_requests"] == usage["model_calls"] >= 2
        assert usage["tool_calls"] >= 2
        assert usage["estimated_usd"] > 0 and usage["priced_calls"] == usage["model_calls"]
        p.locator("#task-filter").select_option("waiting")
        expect(p.locator("[data-task-row]")).to_have_count(0)
        p.locator("#task-filter").select_option("completed")
        expect(p.locator("[data-task-row]")).to_have_count(2)
        p.locator("[data-task-row] a").first.click()
        expect(p.locator("#usage")).to_contain_text("Estimated cost")
        p.goto(weather)
        expect(p.locator("#usage")).to_have_attribute("data-total", before)
        p.goto(github)
        expect(p.locator("#thread-agent")).to_contain_text("仓库阅读助手")
        expect(p.locator("#calls")).to_contain_text("github_readme")
        print(
            "PASS: two persisted threads, GitHub evidence reused without another repository read, request and receipt counts, locale, draft, login restoration."
        )
        if restart_worker:
            task_response = p.request.post(base + "/api/tasks", headers={"X-Workspace-Request": "1"}, data={
                "agent_id": "general", "request_id": "choose-format",
                "text": "Ask me to choose a report format using ask_user with the exact options "
                        "CSV, JSON, XLSX. Wait for my reply and then confirm my selection.",
            })
            assert task_response.ok
            thread_id = task_response.json()["thread_id"]
            p.goto(base + "/#thread/" + thread_id)
            option = p.get_by_role("button", name="JSON", exact=True)
            expect(option).to_be_visible(timeout=240000)
            p.reload()
            option.click()
            expect(p.locator("[data-thread-status]")).to_have_attribute(
                "data-thread-status", "completed", timeout=240000
            )
            choice = p.request.get(base + "/api/threads/" + thread_id).json()
            assert [m["text"] for m in choice["messages"] if m["role"] == "user"][1:] == ["JSON"]
            assert "JSON" in choice["messages"][-1]["text"] and not choice["question_options"]
            print("PASS GLM suggested CSV, JSON, XLSX; JSON click resumed the same thread.", flush=True)
            marker = "river-lantern-42"
            request = p.request.post(base + "/api/tasks", headers={"X-Workspace-Request": "1"}, data={
                "agent_id": "general", "request_id": "framework-file-receipts",
                "text": f"Use write_file to create /receipt-check.txt containing {marker}. "
                        "Then use read_file to read it back and reply with the value you read.",
            })
            assert request.ok
            file_id = request.json()["thread_id"]
            p.goto(base + "/#thread/" + file_id)
            expect(p.locator("#messages")).to_contain_text(marker)
            expect(p.locator("[data-thread-status]")).to_have_attribute(
                "data-thread-status", "completed", timeout=240000
            )
            files = p.request.get(base + "/api/threads/" + file_id).json()
            assert files["thread_id"] == file_id and files["status"] == "completed"
            assert files["messages"][-1]["role"] == "assistant" and marker in files["messages"][-1]["text"]
            calls = files["calls"]
            completed = {c["name"] for c in calls if c["status"] == "completed"}
            assert {"read_file", "write_file"} <= completed, [(c["name"], c["status"]) for c in calls]
            assert len({(c["run"], c["model_turn"], c["call_id"]) for c in calls}) == len(calls)
            assert files["usage"]["tool_calls"] == len(calls)
            for call in calls:
                assert call["run"] and call["model_turn"] and call["call_id"]
                assert marker not in json.dumps([call["args"], call["result"]])
            print(f"PASS GLM virtual file round trip, {len(calls)} correlated tool receipts.", flush=True)
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    args = parser.parse_args()
    run(args.base, os.getenv("AGENTOS_USER", "owner"), os.environ["AGENTOS_PASSWORD"])
