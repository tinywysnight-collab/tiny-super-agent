"""Run with Python to verify uncertain browser submissions against an isolated workspace."""

import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient
from pg_harness import temporary_test_schema
from playwright.sync_api import expect, sync_playwright

from agentos.api import create_app
from agentos.store import Settings, Store


def run(directory: Path) -> None:
    del directory
    with temporary_test_schema(prefix="acc_retry") as (_schema, pg_dsn):
        store = Store(Settings(database=pg_dsn, password="test-only"))
        try:
            _run_with_store(store)
        finally:
            store.close()


def _run_with_store(store: Store) -> None:
    store.initialize()
    base = "https://workspace.test"
    with TestClient(create_app(store), base_url=base) as api, sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        page = browser.new_page()
        page.set_default_timeout(4000)
        sends = []
        drop_next = True
        hold_next = False
        held = []

        def handle(route):
            nonlocal drop_next, hold_next
            req = route.request
            res = api.request(
                req.method,
                req.url,
                content=req.post_data_buffer,
                headers={
                    "X-Workspace-Request": "1",
                    "Content-Type": "application/json",
                },
            )
            if req.method == "POST" and (
                req.url.endswith("/tasks") or req.url.endswith("/messages")
            ):
                assert res.status_code == 200
                sends.append(req.post_data_json)
                if hold_next:
                    hold_next = False
                    held.append((route, res.json()))
                    return
                if drop_next:
                    drop_next = False
                    route.abort()
                    return
            route.fulfill(
                status=res.status_code,
                content_type=res.headers.get("content-type"),
                body=res.content,
            )

        page.route(base + "/**", handle)
        page.goto(base + "/#new-task")
        page.locator("[name=username]").fill("owner")
        page.locator("[name=password]").fill("test-only")
        page.locator("#login-submit").click()
        composer = page.locator("#composer")
        composer.fill("Check weather")
        composer.press("Enter")
        expect(page.locator("#notice")).to_be_visible()
        page.locator("#tasks-link").click()
        page.locator(".dispatch").click()
        expect(page.locator(".view.new-task")).to_be_visible()
        expect(composer).to_have_value("Check weather")
        composer.press("Enter")
        expect(page.locator("#messages")).to_be_visible()
        assert sends[0] == sends[1], "Retry changed the original task request"
        assert len(api.get("/api/tasks").json()) == 1

        task = api.get("/api/tasks").json()[0]
        job = store.claim()
        store.finish(job, "waiting", "Which city?")
        page.reload()
        expect(page.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "waiting"
        )
        drop_next = True
        composer.fill("Shanghai")
        composer.press("Enter")
        expect(page.locator("#notice")).to_be_visible()
        # The server already consumed the pending question. Reload before retrying its response.
        page.reload()
        expect(composer).to_have_value("Shanghai")
        composer.press("Enter")
        expect(composer).to_have_value("")
        assert sends[2] == sends[3] and sends[2]["question_id"]
        assert sends[2]["request_id"] != sends[0]["request_id"]
        detail = api.get("/api/threads/" + task["thread_id"]).json()
        assert len(detail["execution_log"]) == 2
        assert [m["text"] for m in detail["messages"] if m["role"] == "user"] == [
            "Check weather",
            "Shanghai",
        ]
        composer.fill("Shanghai")
        composer.press("Enter")
        expect(composer).to_have_value("")
        assert sends[-1]["request_id"] != sends[3]["request_id"]
        # A late success belongs to its original form, even if the user has edited and left.
        page.locator(".dispatch").click()
        expect(page.locator(".view.new-task")).to_be_visible()
        composer.fill("Follow-up task")
        hold_next = True
        with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/tasks")):
            composer.press("Enter")
        composer.fill("Keep this draft")
        page.locator("#tasks-link").click()
        expect(page.locator(".view.tasks")).to_be_visible()
        delayed, result = held.pop()
        with page.expect_event(
            "requestfinished",
            predicate=lambda req: req.method == "POST" and req.url.endswith("/tasks"),
        ):
            delayed.fulfill(json=result)
        expect(page).to_have_url(base + "/#tasks")
        page.locator(".dispatch").click()
        expect(composer).to_have_value("Keep this draft")
        browser.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
    print("PASS: lost task and reply responses, navigation, refresh and distinct intentional sends")
