"""Live single-slot acceptance, driven by acceptance_tool_wheels.py --workspace-delegation."""

import os
import re
import time

from playwright.sync_api import expect, sync_playwright


def check_flask_installation(answer, readme):
    assert readme["source"] in answer and not readme["truncated"]
    commands = re.findall(r"(?im)^\s*\$?\s*((?:python -m )?pip install [^\n`]+)", readme["text"])
    if commands:
        for command in commands:
            assert command.strip() in answer, (command, answer)
        return "documented install command"
    # If the upstream document gains installation prose, review the live fixture.
    assert not re.search(r"\binstall(?:ing|ation)?\b", readme["text"], re.IGNORECASE)
    absence = r"\b(?:no|not|absent|missing|omits?|without)\b|n['’]t|未|没有|不(?:含|包含|提供)|缺少"
    topic = r"\binstall(?:ation|ing)?\b|安装"
    assert re.search(rf"(?:{absence})[^.!?。！？]{{0,160}}(?:{topic})|"
                     rf"(?:{topic})[^.!?。！？]{{0,160}}(?:{absence})", answer, re.IGNORECASE), answer
    return "README explicitly reported to omit installation steps"


def verify(base, password, restart_worker):
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        page = browser.new_page()
        page.goto(base)
        page.locator("[name=username]").fill("owner")
        page.locator("[name=password]").fill(password)
        page.locator("#login-submit").click()
        expect(page.locator("#logout")).to_be_attached()
        api = page.request

        def create(name, instructions, tools=(), delegates=()):
            page.goto(base + "/#new")
            page.locator("[name=name]").fill(name)
            page.locator("[name=instructions]").fill(instructions)
            for item in tools:
                page.locator(f'input[name=tools][value="{item}"]').check()
            for child in delegates:
                page.locator(f'input[name=delegate_ids][value="{child}"]').check()
            page.locator("#save-agent").click()
            expect(page.locator("#start-agent")).to_be_visible()
            return page.url.split("#agent/")[1]

        weather = create("Venue Weather", "Get observed venue weather using the weather tool. "
                         "When the venue city is missing, ask the member for the city.", ["weather"])
        repo = create("Repository Reader", "Read the requested public README. Cite its source URL, "
                      "quote documented install commands exactly or say they are absent.", ["github_readme"])
        leader = create("Project Assistant", "Coordinate independent work using the configured workspace "
                        "assistants. Dispatch venue work first when its location may require clarification. "
                        "After the results come back, give one concise answer with the exact README source, "
                        "documented commands if available, city and observed temperature.", delegates=[weather, repo])
        definitions = api.get(base + "/api/agents").json()
        assert set(next(a["delegate_ids"] for a in definitions if a["id"] == leader)) == {weather, repo}
        page.goto(base + "/#router")
        page.locator("#composer").fill("@Project Assistant Prepare tomorrow's demo. Start with current "
                                      "weather at the venue. If its city is missing, ask me and let the "
                                      "README work go ahead while I reply. Report the install steps in "
                                      "https://github.com/pallets/flask's README (or say if absent).")
        page.locator("#send").click()
        page.locator(".timeline .task-card").last.click()
        expect(page.locator("[data-thread-status]")).to_be_attached()
        parent_url = page.url
        root_endpoint = base + "/api/threads/" + parent_url.split("#thread/")[1]

        def wait_for(predicate):
            expires = time.monotonic() + 240
            while True:
                root = api.get(root_endpoint).json()
                state = [(c["agent_name"], c["status"]) for c in root["children"]]
                if root["status"] == "failed":
                    last_run = root["execution_log"][-1]
                    tool_names = [
                        call["name"]
                        for event in last_run["events"] if event["kind"] == "model_response"
                        for call in event["data"].get("requests", [])
                    ]
                    raise AssertionError((state, last_run["error"], tool_names))
                if predicate(root):
                    return root
                if root["status"] == "completed" or time.monotonic() > expires:
                    raise AssertionError((root["status"], state, root["messages"][-1]["text"]))
                time.sleep(0.3)

        def both_children(root):
            for child in root["children"]:
                if child["agent_id"] == repo and child["status"] in {"waiting", "failed"}:
                    raise AssertionError(("README reader already has its repository", child["status"]))
            return {c["agent_id"]: c["status"] for c in root["children"]} == {
                weather: "waiting", repo: "completed"
            }

        pending = wait_for(both_children)
        assert len(api.get(base + "/api/tasks").json()) == 1
        children = {c["agent_id"]: c for c in pending["children"]}
        weather_pending = api.get(base + "/api/threads/" + children[weather]["thread_id"]).json()
        repo_child = api.get(base + "/api/threads/" + children[repo]["thread_id"]).json()
        def event_time(child, kind):
            return next(e["created"] for run in child["execution_log"] for e in run["events"] if e["kind"] == kind)

        assert event_time(weather_pending, "waiting") <= event_time(repo_child, "completed")
        read, = [c for c in repo_child["calls"] if c["name"] == "github_readme" and c["status"] == "completed"]
        assert "github.com/pallets/flask/" in read["result"]["source"]
        reader_answer, = [m["text"] for m in repo_child["messages"]
                          if m["role"] == "assistant" and m["run_state"] == "completed"]
        reader_finding = check_flask_installation(reader_answer, read["result"])
        turns = [
            [call["name"] for call in e["data"].get("requests", [])]
            for e in pending["execution_log"][0]["events"] if e["kind"] == "model_response"
        ]
        print(f"PASS single root, configured GitHub child completed; weather child waiting. "
              f"Dispatch model calls: {turns}", flush=True)
        restart_worker(children[weather]["id"])
        page.reload()
        form = page.locator(f'[data-child-thread="{children[weather]["thread_id"]}"] .child-reply')
        form.locator('[name=answer]').fill("上海")
        form.locator('[name=answer]').press("Enter")
        result = wait_for(lambda r: r["status"] == "completed")
        assert page.url == parent_url
        assert all(c["status"] == "completed" for c in result["children"])
        weather_child = api.get(base + "/api/threads/" + children[weather]["thread_id"]).json()
        forecast, = [c for c in weather_child["calls"] if c["name"] == "weather" and c["status"] == "completed"]
        assert forecast["result"]["source"] == "https://open-meteo.com/"
        assert forecast["result"]["city"].casefold() in {"上海", "上海市", "shanghai"}
        temperature = forecast["result"]["current"]["temperature_2m"]
        summaries = [m["text"] for m in result["messages"] if m["role"] == "assistant" and m["run_state"] == "completed"]
        assert len(summaries) == 1, summaries
        summary = summaries[0]
        finding = check_flask_installation(summary, read["result"])
        assert finding == reader_finding
        readings = re.findall(r"([-+]?\d+(?:\.\d+)?)\s*(?:°\s*C|℃|degrees? Celsius)",
                              summary.replace("−", "-").replace("*", ""), re.IGNORECASE)
        assert {float(value) for value in readings} == {temperature}, summary
        assert "上海" in summary or "shanghai" in summary.lower(), summary
        assert result["agent_id"] == leader and result["usage"] == api.get(base + "/api/usage").json()
        usages = [result["own_usage"], *(c["usage"] for c in result["children"])]
        for metric in ["model_calls", "model_requests", "tool_calls", "total"]:
            assert result["usage"][metric] == sum(u[metric] for u in usages), metric
        assert all(u["model_calls"] > 0 for u in usages)
        assert {m["model"].lower() for m in result["usage"]["models"]} == {"glm-5.4"}
        print(f'PASS one parent synthesis, {temperature} °C; {finding} ({read["result"]["source"]}); '
              f'{result["usage"]["model_calls"]} model receipts; root and workspace totals reconcile.', flush=True)
        browser.close()
