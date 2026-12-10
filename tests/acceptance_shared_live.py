"""Run against a fresh workspace with a real worker and two configured accounts."""

import argparse
import os

from playwright.sync_api import Page, expect, sync_playwright


def sign_in(page: Page, base: str, username: str, password: str) -> None:
    page.goto(base + "/#router")
    page.locator("[name=username]").fill(username)
    page.locator("[name=password]").fill(password)
    page.locator("#login-submit").click()
    expect(page.locator("#composer")).to_be_visible()


def publish(page: Page, message: str) -> None:
    page.locator("#composer").fill(message)
    page.locator("#composer").press("Enter")


def verify(base: str, member: str) -> None:
    owner = os.getenv("AGENTOS_USER", "owner")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        first = browser.new_context()
        second = browser.new_context()
        alice, twin, bob = first.new_page(), first.new_page(), second.new_page()
        sign_in(alice, base, owner, os.environ["AGENTOS_PASSWORD"])
        twin.goto(base + "/#router")
        sign_in(bob, base, member, os.environ["AGENTOS_MEMBER_PASSWORD"])

        publish(alice, "查一下当前天气，先问我在哪个城市。")
        cards = ".timeline .task-card"
        for page in (alice, twin):
            expect(page.locator(cards)).to_have_count(1)
            page.locator(cards).click()
            expect(page.locator("[data-thread-status]")).to_have_attribute(
                "data-thread-status", "waiting", timeout=240_000
            )
        assert alice.url == twin.url
        endpoint = base + "/api/threads/" + alice.url.split("#thread/")[1]
        assert bob.request.get(endpoint).status == 404
        expect(bob.locator(cards)).to_have_count(0)
        twin.locator("#composer").fill("我的未发送草稿")

        alice.locator("#invite-thread").click()
        alice.locator("#invite-member [name=username]").fill(member)
        alice.locator("#invite-member [name=username]").press("Enter")
        expect(bob.locator(cards)).to_have_count(1)
        expect(alice.locator("#invite-dialog")).to_be_hidden()
        bob.locator(cards).click()
        expect(bob.locator("[data-thread-status]")).to_have_attribute(
            "data-thread-status", "waiting"
        )
        publish(bob, "上海")

        for page in (alice, twin, bob):
            expect(page.locator("[data-thread-status]")).to_have_attribute(
                "data-thread-status", "completed", timeout=240_000
            )
            expect(page.locator("#messages .user small")).to_have_text([owner, member])
            expect(page.locator("#messages .assistant").last).to_contain_text("上海")
        expect(twin.locator("#composer")).to_have_value("我的未发送草稿")
        bob.reload()
        expect(bob.locator("#messages .user")).to_have_count(2)
        history = alice.request.get(endpoint).json()
        assert bob.request.get(endpoint).json()["messages"] == history["messages"]
        assert any(c["name"] == "weather" and c["status"] == "completed" for c in history["calls"])
        assert any(m["model"] == "glm-5.4" and m["calls"] > 0 for m in history["usage"]["models"])

        # A subsequent private publication stays out of the collaborator's Router.
        bob.locator("#router-link").click()
        alice.locator("#router-link").click()
        for page in (alice, bob):
            expect(page.locator(cards)).to_have_count(1)
        publish(alice, "这是仅创建者可见的任务")
        expect(alice.locator(cards)).to_have_count(2)
        alice.locator(cards).last.click()
        private = base + "/api/threads/" + alice.url.split("#thread/")[1]
        assert bob.request.get(private).status == 404
        assert len(bob.request.get(base + "/api/tasks").json()) == 1
        expect(bob.locator(cards)).to_have_count(1)
        print(
            "PASS: two accounts, three windows, private and invited tasks, authors, drafts, "
            "persisted messages, GLM-5.4 and Shanghai weather receipt."
        )
        browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("base")
    parser.add_argument("member")
    args = parser.parse_args()
    verify(args.base.rstrip("/"), args.member)
