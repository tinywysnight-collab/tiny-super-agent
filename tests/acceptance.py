"""Browser acceptance against a running API and Worker (use an empty QA database)."""

import argparse
import os
from collections.abc import Callable
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright


def run(
    base: str,
    user: str,
    password: str,
    restart_worker: Callable[[str], None] | None = None,
) -> None:
    del restart_worker
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        page = browser.new_page(base_url=base)
        page.goto(base)
        page.locator("[name=username]").fill(user)
        page.locator("[name=password]").fill(password)
        page.locator("#login-submit").click()
        expect(page.locator("#logout")).to_be_attached()
        agents = page.request.get("/api/agents").json()
        general = next(agent for agent in agents if agent["id"] == "general")
        assert general["name"] == "General Agent" and general["tools"] == []
        assert not {"weather", "github_readme"}.intersection(page.request.get("/api/tools").json()["tools"])
        page.goto(base + "/#edit/general")
        expect(page.locator("[name=instructions]")).to_be_visible()
        assert page.locator('[name=tools][value=weather], [name=tools][value=github_readme]').count() == 0
        created = page.request.post("/api/tasks", headers={"X-Workspace-Request": "1"}, data={
            "agent_id": "general", "text": "Reply with the single word READY.", "request_id": uuid4().hex,
        })
        assert created.ok
        thread = created.json()["thread_id"]
        page.goto(base + "/#thread/" + thread)
        expect(page.locator("[data-thread-status]")).to_have_attribute("data-thread-status", "completed", timeout=240000)
        detail = page.request.get("/api/threads/" + thread).json()
        assert "READY" in detail["messages"][-1]["text"].upper() and detail["usage"]["model_calls"] > 0
        assert not detail["calls"]
        browser.close()
        print("PASS: clean General Agent, retired tools absent, completed conversation and real model receipt.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    args = parser.parse_args()
    run(args.base, os.getenv("AGENTOS_USER", "owner"), os.environ["AGENTOS_PASSWORD"])
