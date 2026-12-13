"""Run with pytest tests/acceptance_ui.py to check the bilingual workspace in Chrome."""

import os
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import pytest
import uvicorn
from playwright.sync_api import expect, sync_playwright

from agentos.api import create_app
from agentos.rollouts import Rollouts
from agentos.store import Settings, Store


@pytest.fixture
def store(tmp_path):
    store = Store(Settings(database=tmp_path / "workspace.db", password="test-only"))
    store.initialize()
    return store


@pytest.fixture
def base(store, monkeypatch):
    monkeypatch.setenv("AGENTOS_PLUGIN_ADMIN", "owner")
    # Bind once so parallel browser suites never race for a free port.
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_app(store), log_level="error"))
        running = pool.submit(server.run, sockets=[listener])
        try:
            while not server.started:
                if running.done():
                    running.result()
                time.sleep(0.01)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            running.result(timeout=10)


@pytest.fixture
def browser():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        yield browser
        browser.close()


@pytest.fixture
def page(base, browser):
    return browser.new_page(base_url=base)


def login(page, destination, username="owner"):
    page.goto("/#" + destination)
    page.locator("[name=username]").fill(username)
    page.locator("[name=password]").fill("test-only")
    page.locator("#login-submit").click()


def enqueue(store, text):
    return store.enqueue({"ws": "workspace", "id": "owner"}, text, text, agent="general")


def test_mcp_management_and_personal_thread_choices(page, store, monkeypatch):
    from cryptography.fernet import Fernet

    import agentos.mcp_connections as mcp

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY",Fernet.generate_key().decode())
    tool_name = "read_pr"
    async def discover(url, token):
        return [{"name":tool_name,"description":"Read","inputSchema":{"type":"object"}}], None
    monkeypatch.setattr(mcp,"discover",discover)
    login(page,"connections")
    expect(page.locator("#register-mcp")).to_be_hidden()
    page.get_by_role("button", name="Add server").click()
    expect(page.locator("#register-mcp [name=name]")).to_be_focused()
    page.get_by_role("button", name="Use GitHub settings").click()
    expect(page.locator("#register-mcp [name=auth]")).to_have_value("oauth")
    page.get_by_role("button", name="Cancel", exact=True).click()
    page.get_by_role("button", name="Add server").click()
    page.locator("#register-mcp [name=name]").fill("Demo GitHub")
    page.locator("#register-mcp [name=url]").fill("http://127.0.0.1:5190/bearer")
    page.locator("#register-mcp [name=auth]").select_option("bearer")
    page.locator("#register-mcp [name=github]").check()
    page.locator("#register-mcp button[type=submit]").click()
    page.locator(".mcp-credential input").fill("alice-read")
    page.locator(".mcp-credential button").click()
    pending_refresh = []
    page.route("**/refresh", lambda route: pending_refresh.append(route), times=1)
    page.locator("[data-mcp-action=refresh]").click()
    discover_button = page.locator("[data-mcp-action=refresh]")
    expect(discover_button).to_be_disabled()
    expect(discover_button).to_have_text("Discover tools")
    expect(discover_button).to_have_attribute("aria-busy", "true")
    expect(discover_button.locator("svg")).to_have_css("animation-name", "discovery-spin")
    expect(page.locator("[data-discovery-status]")).to_be_empty()
    page.emulate_media(reduced_motion="reduce")
    expect(discover_button.locator("svg")).to_have_css("animation-name", "none")
    page.emulate_media(reduced_motion="no-preference")
    pending_refresh.pop().continue_()
    expect(page.locator(".connection-meta")).to_contain_text("Tools")
    expect(page.locator("#register-mcp")).to_be_hidden()
    feedback = page.locator("[data-discovery-status]")
    expect(feedback).to_contain_text("1 added")
    expect(discover_button).to_be_enabled()
    expect(discover_button.locator("svg")).to_have_css("animation-name", "none")
    page.locator("[data-mcp-action=refresh]").click()
    expect(feedback).to_contain_text("0 added")
    tool_name = "replacement"
    page.locator("[data-mcp-action=refresh]").click()
    expect(feedback).to_contain_text("1 added · 1 removed")
    page.route("**/refresh", lambda r: r.fulfill(status=502, json={"error": "mcp_discovery_failed"}), times=1)
    page.locator("[data-mcp-action=refresh]").click()
    expect(feedback).to_contain_text("Check")
    tool_name = "read_pr"
    page.locator("[data-mcp-action=refresh]").click()
    expect(feedback).to_contain_text("1 added · 1 removed")
    page.goto("/#new")
    page.get_by_label("Demo GitHub · read_pr").check()
    page.locator("[name=name]").fill("MCP Reader")
    page.locator("[name=instructions]").fill("Read PRs")
    page.locator("#save-agent").click()
    expect(page.locator("#start-agent")).to_be_visible()
    owner={"id":"owner","ws":"workspace"}
    agent=next(a for a in store.agents(owner) if a["name"]=="MCP Reader")
    thread=store.enqueue(owner,"Read PR 17","web-mcp",agent=agent["id"])["thread_id"]
    page.goto("/#thread/"+thread)
    page.locator(".thread-content details:has([data-mcp-action=disconnect]) summary").click()
    page.locator("[data-mcp-action=disconnect]").click()
    expect(page.get_by_role("button",name="View conversation only")).to_be_visible()
    page.get_by_role("button",name="View conversation only").click()
    page.reload()
    expect(page.get_by_role("button",name="View conversation only")).to_have_count(0)
    expect(page.locator("#composer")).to_be_visible()

def test_connections_layout_on_phone_and_member_access(page, store):
    store.add_member("teammate", "test-only")
    with store.connection(True) as db:
        db.execute("""INSERT INTO mcp_servers(id,ws,name,url,auth,github)
                      VALUES ('gh','workspace','GitHub','https://example.test/mcp','oauth',1)""")
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "connections")
    page.locator("#mobile-menu").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    page.get_by_role("button", name="添加服务器").click()
    expect(page.locator("#register-mcp button[type=submit]")).to_have_text("登记 MCP 服务")
    page.locator("[data-github-preset]").click()
    for label in ("客户端 ID", "客户端密钥", "回调地址"):
        expect(page.get_by_label(label, exact=True)).to_be_visible()
    expect(page.locator("#register-mcp option[value=bearer]")).to_have_text("Bearer 令牌")
    assert page.locator(".connections-page").evaluate("e => e.scrollWidth <= e.clientWidth")
    page.context.clear_cookies()
    page.reload()
    login(page, "connections", "teammate")
    expect(page.locator(".connection-card [data-mcp-action=authorize]")).to_be_visible()
    page.locator(".sync-entry").click()
    expect(page.locator("#sync-dialog")).to_be_visible()
    page.locator("#sync-dialog [data-close]").click()
    expect(page.locator("#sync-dialog")).not_to_be_visible()
    expect(page.locator("[data-add-server]")).to_have_count(0)
    expect(page.locator("[data-mcp-action=refresh]")).to_have_count(0)


def test_connections_registration_draft(page):
    page.route("**/api/mcp/servers", lambda r: r.fulfill(json=[{
        "id": "fixture", "name": "Fixture", "url": "http://localhost/mcp",
        "auth": "anonymous", "connected": True, "tool_count": 0,
    }]))
    page.route("**/fixture/refresh", lambda r: r.fulfill(json={"tools": 0}))
    login(page, "connections")
    page.locator("[data-add-server]").click()
    form = page.locator("#register-mcp")
    form.locator("[data-github-preset]").click()
    form.locator("[name=name]").fill("Draft server")
    form.locator("[name=client_id]").fill("draft-client")
    form.locator("[name=client_secret]").fill("dummy-form-value")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(form).to_be_visible()
    expect(form.locator("button[type=submit]")).to_have_text("登记 MCP 服务")
    page.locator("[data-mcp-action=refresh]").click()
    expect(page.locator("[data-discovery-status]")).to_contain_text("已刷新")
    expect(form.locator("[name=name]")).to_have_value("Draft server")
    expect(form.locator("[name=github]")).to_be_checked()
    expect(form.locator("[name=client_id]")).to_be_enabled()
    expect(form.locator("[name=client_secret]")).to_have_value("dummy-form-value")
    form.locator("[data-cancel-server]").click()
    page.locator("[data-add-server]").click()
    expect(form.locator("[name=name]")).to_have_value("")
    expect(form.locator("[name=client_secret]")).to_have_value("")
    form.locator("[name=name]").fill("Temporary")
    page.goto("/#tasks")
    expect(page.locator("main.tasks")).to_be_visible()
    page.goto("/#connections")
    page.locator("[data-add-server]").click()
    expect(form.locator("[name=name]")).to_have_value("")


def test_question_choices_and_custom_answer(page, store):
    user = {"ws": "workspace", "id": "owner"}
    thread = enqueue(store, "Plan a visit")["thread_id"]
    options = ["A · 中山公园", "B · <外滩>", "C · 徐家汇"]
    store.finish(store.claim(), "waiting", "Where?", question_options=options)
    login(page, "thread/" + thread)
    group = page.get_by_role("group", name="Suggested replies")
    expect(group.get_by_role("button")).to_have_text(options)
    page.reload()
    expect(group.get_by_role("button")).to_have_text(options)
    question = store.thread(user, thread)["question_id"]
    page.locator("#composer").fill("Keep this draft")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    group = page.get_by_role("group", name="建议回复")
    expect(group.get_by_role("button")).to_have_text(options)
    expect(page.locator("#composer")).to_have_value("Keep this draft")
    def lose_confirmation(route):
        assert route.fetch().ok
        route.abort("failed")

    page.route("**/messages", lose_confirmation, times=1)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as sent:
        group.get_by_role("button", name=options[1]).press("Enter")
    assert sent.value.post_data_json["question_id"] == question
    assert sent.value.post_data_json["text"] == options[1]
    expect(page.locator("#notice")).to_be_visible()
    page.reload()
    expect(page.locator("#composer")).to_have_value(options[1])
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as retried:
        page.locator("#composer").press("Enter")
    assert retried.value.post_data_json == sent.value.post_data_json
    expect(page.locator("#messages .user").last).to_contain_text(options[1])
    expect(group).to_have_count(0)
    expect(page.locator("#composer")).to_have_value("Keep this draft")

    store.finish(store.claim(), "waiting", "Which day?", question_options=["Monday", "Friday"])
    expect(group.get_by_role("button")).to_have_text(["Monday", "Friday"])
    question = store.thread(user, thread)["question_id"]
    page.locator("#composer").fill("我想下周六去")
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as custom:
        page.locator("#composer").press("Enter")
    assert custom.value.post_data_json["question_id"] == question
    expect(group).to_have_count(0)
    store.finish(store.claim(), "completed", "Here is your list:\nA. One\nB. Two")
    expect(page.locator("#messages .assistant").last).to_contain_text("B. Two")
    expect(page.locator("#messages button")).to_have_count(0)
    assert [m["text"] for m in store.thread(user, thread)["messages"] if m["role"] == "user"] == [
        "Plan a visit", options[1], "我想下周六去",
    ]


def test_expired_choice_cannot_answer_from_another_window(browser, base, store):
    ctx = browser.new_context(base_url=base)
    first = ctx.new_page()
    second = ctx.new_page()
    thread = enqueue(store, "Pick a city")["thread_id"]
    store.finish(store.claim(), "waiting", "City?", question_options=["上海", "杭州"])
    login(first, "thread/" + thread)
    expect(first.get_by_role("button", name="上海")).to_be_visible()
    second.goto("/#thread/" + thread)
    second.locator("#composer").fill("My draft")
    held = []
    second.route("**/messages", lambda route: held.append(route))
    with second.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")):
        second.get_by_role("button", name="杭州").click()
    first.get_by_role("button", name="上海").click()
    expect(first.locator("#messages .user").last).to_contain_text("上海")
    (stale,) = held
    response = stale.fetch()
    assert response.status == 409
    stale.fulfill(response=response)
    expect(second.locator("#messages .user").last).to_contain_text("上海")
    expect(second.get_by_role("group", name="Suggested replies")).to_have_count(0)
    expect(second.locator("#composer")).to_have_value("My draft")
    assert store.claim()["input"] == "上海"
    assert store.claim() is None


def test_plugin_admin_upload_progress_and_retry(page):
    release = {
        "digest": "abc", "name": "demo-clock", "version": "1.0", "state": "installing",
        "ready": 1, "total": 2, "workers": [
            {"id": "worker-a", "instance": "12345678-a", "target": True,
             "state": "ready", "online": True},
            {"id": "worker-b", "instance": "87654321-b", "target": True,
             "state": "pending", "online": True},
        ],
    }
    uploads = []
    retries = []
    filename = "demo_clock-1.0-py3-none-any.whl"

    def management(route):
        request = route.request
        if request.method == "GET":
            route.fulfill(json={"releases": [release] if uploads else []})
        elif "/retry/" in request.url:
            retries.append(urlsplit(request.url).path)
            release["workers"][1].update(state="pending", error=None)
            route.fulfill(json=release)
        else:
            uploads.append((urlsplit(request.url).query, request.post_data_buffer))
            route.fulfill(json=release)

    page.route("**/api/plugins**", management)
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "router")
    page.locator("#mobile-menu").click()
    page.locator("#plugins-link").click(timeout=5000)
    upload = page.locator("#upload-wheel")
    upload.locator("input[type=file]").set_input_files(
        {"name": filename, "mimeType": "application/octet-stream", "buffer": b"wheel bytes"}
    )
    upload.get_by_role("button", name="Upload wheel").click()
    row = page.locator("[data-release-digest=abc]")
    expect(row).to_contain_text("demo-clock")
    expect(row).to_contain_text("1.0")
    expect(row.locator("[data-plugin-progress]")).to_contain_text("1/2")
    assert uploads == [("filename=" + filename, b"wheel bytes")]
    release["workers"][1].update(state="failed", error="Tool entry point is missing")
    worker = row.locator("[data-worker-id=worker-b]")
    expect(worker).to_contain_text("Tool entry point is missing")
    page.locator("#mobile-menu").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(upload.locator("button[type=submit]")).to_have_text("上传 wheel")
    worker.get_by_role("button", name="重试").click()
    expect(worker.get_by_role("button")).to_have_count(0)
    assert retries == ["/api/plugins/abc/retry/worker-b"]
    release.update(ready=2, state="published")
    release["workers"][1]["state"] = "ready"
    expect(row.locator("[data-plugin-progress]")).to_contain_text("2/2")
    expect(row).to_contain_text("已发布")
    # After a restart the original target and its replacement share a stable Worker ID.
    release["workers"][0].update(state="drained", online=False)
    release["workers"].append({"id": "worker-a", "instance": "abcdef01-new", "target": False,
                               "state": "ready", "online": True})
    expect(row.locator("[data-worker-id=worker-a]")).to_have_count(2)
    expect(row.locator("[data-worker-id=worker-a]").first).to_contain_text("12345678")
    expect(row.locator("[data-worker-id=worker-a]").last).to_contain_text("abcdef01")
    expect(row.locator("[data-worker-id=worker-a]").last).to_contain_text("未计入本次进度")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_plugin_management_is_hidden_from_an_ordinary_member(page, store):
    store.add_member("author", "test-only")
    diagnostics = []
    page.on("request", lambda r: diagnostics.append(r.url) if "/api/plugins" in r.url else None)
    login(page, "plugins", "author")
    expect(page.locator("#composer")).to_be_visible()
    expect(page.locator("#plugins-link, #upload-wheel")).to_have_count(0)
    assert diagnostics == []


def test_worker_diagnostics_follow_the_selected_language(page, store):
    fleet = Rollouts(store)
    for name in ("a", "b", "c", "d", "e"):
        fleet.register(name, name)
    release = fleet.upload("clock", "1.0", "clock-1.0-py3-none-any.whl", b"test")
    digest = release["digest"]
    tool = {
        "id": "clock", "label": "Clock", "description": "Time", "parameters": {"type": "object"},
    }
    fleet.report("a", "a", digest, [tool], None)
    fleet.report("b", "b", digest, [tool | {"label": "Another clock"}], None)
    fleet.report("c", "c", digest, None, "Invalid agentos.tools entry clock (TypeError)")
    external = "Provider XYZ: <clock> is unavailable"
    fleet.report("d", "d", digest, None, external)
    fleet.report("e", "e", digest, None, "Plugin wheel installation failed (exit 2)")
    login(page, "plugins")
    errors = page.locator(".worker-error")
    english = [
        "Tool definitions differ between Workers", "Invalid agentos.tools entry clock (TypeError)",
        external, "Plugin wheel installation failed (exit 2)",
    ]
    expect(errors).to_have_text(english)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(errors).to_have_text([
        "各 Worker 的工具定义不一致", "agentos.tools 入口 clock 无效（TypeError）",
        external, "安装插件包失败（退出码 2）",
    ])
    if not page.locator("#locale").is_visible():
        page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    expect(errors).to_have_text(english)


def test_published_tool_reaches_open_forms_and_reconnecting_editor(browser, base, store):
    store.add_member("author", "test-only")
    context = browser.new_context(base_url=base)
    page = context.new_page()
    tool = {"id": "demo_clock", "label": "Time zone converter", "description": "Convert time"}
    tools = {"tools": ["weather", "github_readme"], "definitions": [], "default_model": "test"}
    tools["model_connections"] = [{"id": "draft-model", "name": "Draft", "model": "draft-model"}]
    page.context.route("**/api/tools", lambda route: route.fulfill(json=tools))
    sockets = []

    def subscribe(socket):
        sockets.append(socket)
        socket.send('{"revision":0,"catalog_revision":1}' if tool["id"] in tools["tools"]
                    else '{"revision":0}')

    page.context.route_web_socket("**/api/events", subscribe)
    writes = []
    page.context.on("request", lambda r: writes.append(r.url)
                    if "/api/agents" in r.url and r.method != "GET" else None)
    login(page, "new", "author")
    create = page.locator("#definition")
    expect(create).to_be_visible()
    editor = page.context.new_page()
    editor.goto("/#edit/general")
    edit = editor.locator("#definition")
    expect(edit).to_be_visible()
    for form in (create, edit):
        form.locator("[name=name]").fill("Draft name")
        form.locator("[name=instructions]").fill("Unsubmitted instructions")
        form.locator("[name=model_connection]").select_option("draft-model")
        form.locator("[value=weather]").check()
        form.locator("[value=github_readme]").uncheck()
        expect(form.locator("[value=demo_clock]")).to_have_count(0)
    create.locator("[value=weather]").focus()
    edit.locator("[name=instructions]").focus()
    assert len(sockets) == 2
    sockets[1].close(code=1000)
    tools["tools"].append(tool["id"])
    tools["definitions"].append(tool)
    sockets[0].send('{"revision":0,"catalog_revision":1}')
    for form in (create, edit):
        option = form.get_by_role("checkbox", name=tool["label"])
        expect(option).to_be_visible()
        expect(option).not_to_be_checked()
        expect(form.locator("[name=name]")).to_have_value("Draft name")
        expect(form.locator("[name=model_connection]")).to_have_value("draft-model")
        expect(form.locator("[name=instructions]")).to_have_value("Unsubmitted instructions")
        expect(form.locator("[value=weather]")).to_be_checked()
        expect(form.locator("[value=github_readme]")).not_to_be_checked()
    expect(create.locator("[value=weather]")).to_be_focused()
    expect(edit.locator("[name=instructions]")).to_be_focused()
    assert not writes
    context.close()


def test_visible_login_error_switches_language(page):
    page.goto("/")
    page.locator("[name=username]").fill("owner")
    page.locator("[name=password]").fill("wrong")
    page.locator("#login-submit").click()
    notice = page.locator("#notice")
    expect(notice).to_have_text("The username or password is incorrect.")
    page.locator("#locale").select_option("zh-CN")
    expect(notice).to_have_text("用户名或密码不正确。")


def test_thread_live_progress_follows_execution(page, store):
    task = enqueue(store, "Read the project")
    login(page, "thread/" + task["thread_id"])
    progress = page.locator("#messages .run-progress")
    expect(progress).to_contain_text("Queued")
    run = store.claim()
    store.trace(run, "model_request", {"model": "glm-5.4"})
    expect(progress).to_contain_text("Waiting for the model")
    expect(progress.locator(".progress-dots i")).to_have_count(3)
    page.reload()
    expect(progress).to_contain_text("Waiting for the model")
    elapsed = progress.locator("time")
    initial = elapsed.inner_text()
    expect(elapsed).not_to_have_text(initial)
    store.model_call(run, "one", "glm-5.4", 5, 1)
    store.trace(run, "tool_request", {"name": "github_readme"})
    expect(progress).to_contain_text("GitHub README")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(progress).to_contain_text("正在调用")
    store.finish(run, "waiting", "Which repository?")
    expect(page.locator("#messages")).to_contain_text("Which repository?")
    expect(progress).to_have_count(0)


def test_thread_reconciles_concurrent_operations_after_refresh(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    thread = enqueue(store, "Compare records A and B")["thread_id"]
    run = store.claim()
    a = {"model_turn": "first", "name": "lookup", "id": "A"}
    b = {**a, "id": "B"}
    store.trace(run, "tool_request", a)
    store.trace(run, "tool_request", b)
    denied = {"error": "mcp_access_denied", "source": "private source body"}
    assert store.tool_call(run, "lookup", {}, denied, "failed", "first", "B", duration_ms=140)
    store.trace(run, "tool_request", b)
    store.trace(run, "tool_result", {**b, "status": "failed", "error": "mcp_access_denied"})
    events = store.thread(owner, thread)["execution_log"][-1]["events"]
    start = next(e["created"] for e in events if e["kind"] == "tool_request")
    login(page, "thread/" + thread)
    progress = page.locator("#messages .run-progress")
    for _ in range(2):
        expect(progress).to_contain_text("Using lookup")
        assert float(progress.locator("time").get_attribute("data-since")) == start
        page.reload()
    assert store.tool_call(run, "lookup", {}, {}, "completed", "first", "A", duration_ms=390)
    store.trace(run, "model_request", {"request_id": "one", "model": "Reader"})
    store.model_call(run, "one", "Reader", 100, 15, 40)
    store.model_call(run, "one", "Reader", 100, 15, 40)
    store.trace(run, "model_request", {"request_id": "retry", "model": "Reader"})
    store.trace(run, "model_response", {"call_id": "one", "model": "Reader"})
    page.reload()
    expect(progress).to_contain_text("Waiting for the model")
    store.model_call(run, "retry", "Reader", None, None)
    store.trace(run, "tool_request", {**a, "model_turn": "retry"})
    store.trace(run, "tool_result", {**a, "model_turn": "retry", "status": "completed", "duration_ms": 88})
    store.trace(run, "tool_request", {"name": "legacy"})
    store.trace(run, "tool_result", {"name": "legacy", "status": "completed"})
    store.finish(run, "completed", "A only")
    page.reload()
    expect(page.locator("#usage")).to_have_attribute("data-total", "115")
    page.locator("#jump-log").click()
    entries = page.locator("#execution-log li")
    lookup = entries.filter(has_text="lookup")
    expect(lookup).to_have_count(3)
    expect(lookup.nth(0)).to_contain_text("390 ms")
    expect(lookup.nth(1)).to_contain_text("140 ms")
    expect(lookup.nth(1)).to_contain_text("The provider denied access for this account.")
    expect(lookup.nth(1)).not_to_contain_text("private source body")
    expect(lookup.nth(2)).to_contain_text("88 ms")
    attempts = entries.filter(has_text="Reader")
    expect(attempts).to_have_count(2)
    expect(attempts.first).to_contain_text("Input 100")
    expect(attempts.last).to_contain_text("Usage unknown")
    expect(entries.filter(has_text="legacy")).to_have_count(1)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(lookup.nth(1)).to_contain_text("此账号没有对应的服务权限。")
    expect(page.locator("#messages .assistant .message-body")).to_have_text("A only")


def test_evidence_repair_and_missing_inputs_in_both_languages(page, store):
    thread = enqueue(store, "Compare the regional totals")["thread_id"]
    run = store.claim()
    store.trace(run, "mcp_input_rejected", {"error": "mcp_missing_required", "missing_count": 2})
    check = {"status": "passed", "reason": "verified", "trigger": "criteria", "attempts": 3,
             "required": True, "references": [1]}
    store.trace(run, "answer_verification", {
        **check, "search_checks": {"requested": True, "complete": True, "delivered": True,
                                   "checks": 3, "matched": 3, "repair_attempted": True,
                                   "missing_sections": [2, 3], "unresolved_sections": [], "citations": 1},
    })
    store.finish(run, "completed", "East 3, West 6.")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    for label in ("Missing required inputs · 2", "Matched checks 3/3", "Recovered sections 2, 3",
                  "Cited ranges 1"):
        expect(log).to_contain_text(label)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    for label in ("缺少必填参数 2 项", "命中 3/3 项", "补查成功的段落 2, 3", "引用范围 1 处"):
        expect(log).to_contain_text(label)
    page.reload()
    expect(log).to_contain_text("补查成功的段落 2, 3")


def test_partial_evidence_assessment_in_both_languages(page, store):
    thread = enqueue(store, "Compare three regional totals")["thread_id"]
    run = store.claim()
    gaps = {"requested": True, "complete": False, "repair_attempted": True,
            "checks": 16, "matched": 13, "unresolved_sections": [2, 3]}
    store.trace(run, "answer_verification", {
        "status": "unverified", "search_checks": {**gaps, "delivered": False},
    })
    store.trace(run, "answer_verification", {
        "status": "passed", "search_checks": {
            **gaps, "delivered": True, "partial_graded": True, "term": "private phrase",
        },
    })
    store.finish(run, "completed", "East 3, West 6, North 4.")
    login(page, "thread/" + thread)
    checks = page.locator("#execution-log li[id^=check-]")
    for locale, graded, passed, matched, unresolved, blocked in [
        ("en", "Graded with partial evidence", "Verified", "Matched checks 13/16",
         "Unresolved sections 2, 3", "Follow-up incomplete"),
        ("zh-CN", "已根据部分证据评分", "核验通过", "命中 13/16 项", "未解决的段落 2, 3", "补查未完成"),
    ]:
        if locale == "zh-CN":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option(locale)
            page.reload()
        expect(checks).to_have_count(2)
        for label in (graded, passed, matched, unresolved):
            expect(checks.last).to_contain_text(label)
        expect(checks.last).not_to_contain_text(blocked)
        expect(checks.last).not_to_contain_text("private phrase")
        expect(checks.first).to_contain_text(blocked)
        expect(checks.first).not_to_contain_text(graded)


def test_native_evidence_tools_in_both_languages(page, store):
    thread = enqueue(store, "Check the regional totals")["thread_id"]
    run = store.claim()
    calls = {"ls": 1, "glob": 2, "grep": 3, "read_file": 4}
    store.trace(run, "answer_verification", {
        "status": "unverified", "attempts": 1,
        "evidence_tools": {"calls": {}, "checked": 0, "citations": 0},
    })
    store.trace(run, "answer_verification", {
        "status": "passed", "attempts": 4, "checked_references": [2, 8],
        "evidence_tools": {
            "calls": {**calls, "private_tool": 1}, "checked": 2, "citations": 1,
            "arguments": {"path": "/private/path", "pattern": "private query"},
            "source": "private excerpt", "reasoning": "private thoughts",
        },
    })
    store.finish(run, "completed", "East 3, West 6.")
    login(page, "thread/" + thread)
    checks = page.locator("#execution-log li[id^=check-]")
    for locale, requests, tools, checked, empty, cited, outcome in [
        ("en", "Grader requests · 4", "Evidence tools", "Checked receipts · 2",
         "Checked receipts · 0", "Cited ranges 1", "Verified"),
        ("zh-CN", "评分模型请求 4 次", "取证工具", "已查阅回执 2 条", "已查阅回执 0 条",
         "引用范围 1 处", "核验通过"),
    ]:
        if locale == "zh-CN":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option(locale)
            page.reload()
        expect(checks).to_have_count(2)
        expect(checks.first).to_contain_text(f"{tools} · 0")
        expect(checks.first).to_contain_text(empty)
        counts = f"{tools} · ls × 1, glob × 2, grep × 3, read_file × 4"
        for label in (requests, counts, checked, cited, outcome):
            expect(checks.last).to_contain_text(label)
        expect(checks.last).not_to_contain_text("private")
        expect(checks.last.locator(".event-data")).to_contain_text('"read_file": 4')


def test_automatic_evidence_ranges_in_both_languages(page, store):
    thread = enqueue(store, "Check the current limit")["thread_id"]
    run = store.claim()
    for count in (None, 0, -1, 1.5, 2**53, True, "3", {"source": "private excerpt"}, 3):
        store.trace(run, "answer_verification", {
            "status": "passed", "attempts": 1,
            "evidence_tools": {
                "calls": {"read_file": 1}, "checked": 2, "citations": 1 if count is None else 0,
                **({"handoff": count} if count is not None else {}),
                "ranges": ["private path"], "reasoning": "private thoughts",
            },
        })
    store.finish(run, "completed", "The current limit is seven.")
    login(page, "thread/" + thread)
    checks = page.locator("#execution-log li[id^=check-]")
    for locale, ranges, cited, checked in [
        ("en", "Automatically supplied ranges", "Cited ranges", "Checked receipts · 2"),
        ("zh-CN", "自动传递原文", "引用范围", "已查阅回执 2 条"),
    ]:
        if locale == "zh-CN":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option(locale)
            page.reload()
        page.locator("#jump-log").click()
        expect(checks).to_have_count(9)
        expect(checks.last).to_be_visible()
        expect(checks.first).to_contain_text(f"{cited} 1")
        expect(checks.filter(has_text=ranges)).to_have_count(1)
        expect(checks.last).to_contain_text(f"{ranges} 3")
        expect(checks.last).not_to_contain_text(cited)
        expect(checks.last).to_contain_text(checked)
        expect(checks.last).to_contain_text("read_file × 1")
        expect(checks.filter(has_text="private")).to_have_count(0)
        expect(checks.filter(has_text='"handoff"')).to_have_count(1)
        checks.last.locator(".event-data summary").click()
        details = checks.last.locator(".event-data pre")
        expect(details).to_be_visible()
        expect(details).to_contain_text('"handoff": 3')


def test_required_lookup_attempts_in_both_languages(page, store):
    thread = enqueue(store, "Check both totals")["thread_id"]
    run = store.claim()
    for index, (phase, retry, result) in enumerate([
        ("initial", False, "returned"), ("repair", False, "omitted"),
        ("repair", True, "returned"), ("initial", False, "unexpected"),
        ("initial", False, "invalid"),
    ]):
        store.trace(run, "model_request", {
            "request_id": str(index), "model": "Reader", "stage": "verification", "lookup_phase": phase,
            "lookup_retry": retry, "lookup_required": result != "invalid",
        })
        store.model_call(run, str(index), "Reader", 20, 5, decision={"lookup_result": result})
    store.trace(run, "model_request", {"request_id": "older", "model": "Older model", "stage": "verification"})
    store.model_call(run, "older", "Older model", 12, 2)
    store.finish(run, "completed", "East 3, West 6.")
    login(page, "thread/" + thread)
    rows = page.locator("#execution-log li").filter(has_text="Reader")
    older = page.locator("#execution-log li").filter(has_text="Older model")
    expect(rows).to_have_count(5)
    for locale, labels in [
        ("en", ("Initial evidence search", "Follow-up search", "Search tool required",
                "Search tool not required", "Retry after missing call", "No tool call returned",
                "Search call returned", "Unexpected tool call", "Invalid model response")),
        ("zh-CN", ("首次证据检索", "证据补查", "必须调用检索工具", "未强制调用检索工具",
                   "漏调后重试", "未返回工具调用", "已返回检索调用", "工具调用不符合预期", "模型响应无效")),
    ]:
        if locale == "zh-CN":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option(locale)
        initial, repair, required, optional, retried, omitted, returned, unexpected, invalid = labels
        expect(rows.nth(0)).to_contain_text(initial)
        expect(rows.nth(0)).to_contain_text(required)
        expect(rows.nth(1)).to_contain_text(repair)
        expect(rows.nth(1)).to_contain_text(omitted)
        expect(rows.nth(1)).not_to_contain_text(retried)
        expect(rows.nth(2)).to_contain_text(retried)
        expect(rows.nth(2)).to_contain_text(returned)
        expect(rows.nth(3)).to_contain_text(unexpected)
        expect(rows.nth(4)).to_contain_text(optional)
        expect(rows.nth(4)).to_contain_text(invalid)
        expect(older).to_have_count(1)
        expect(older).not_to_contain_text(optional)


def test_grader_action_diagnostics_and_actual_correction_in_both_languages(page, store):
    thread = enqueue(store, "Compare two totals")["thread_id"]
    run = store.claim()
    issues = [
        ("invalid_arguments", "Invalid tool arguments", "工具参数无效"),
        ("missing_call", "No action returned", "未返回调用"),
        ("batch_limit", "Too many calls in one batch", "单批调用超限"),
        ("duplicate_id", "Duplicate call ID", "调用 ID 重复"),
        ("mixed_verdict", "Conflicting verdict and tool calls", "评分与工具调用冲突"),
        ("unknown_tool", "Unavailable tool", "工具不可用"),
        ("verdict_only", "Only a verdict was allowed", "仅允许提交评分"),
        ("malformed_call", "Malformed tool call", "工具调用格式错误"),
    ]
    for number, (issue, _, _) in enumerate(issues, start=1):
        request = {"model": "Grader", "stage": "verification", "round": number}
        store.trace(run, "model_request", request | {"request_id": issue})
        decision = {
            "stage": "verification", "round": number, "grader_issue": issue,
            "grader_call_count": {"missing_call": 0, "batch_limit": 17}.get(issue, 2),
            "grader_can_retry": issue in {"invalid_arguments", "missing_call"},
            **({"grader_call_index": 2} if number == 1 else {}),
            # Rejected content cannot become a tool trace or leak through expanded details.
            "requests": [{"name": "PRIVATE-GR", "arguments": {"pattern": "PRIVATE-GR"}}],
            "reasoning_content": "PRIVATE-GR",
        }
        if issue == "malformed_call":
            # The transport reports this failure before recording partial usage.
            store.trace(run, "model_attempt_failed", {
                **decision, "request_id": issue, "error": "model_stream_incomplete",
            })
        store.model_call(run, issue, "Grader", 30, 10, decision=decision)
        if number == 1:
            store.trace(run, "model_request", request | {
                "request_id": "correction", "grader_retry_for": issue,
            })
            store.model_call(run, "correction", "Grader", 31, 4, decision={"stage": "verification"})
    store.trace(run, "model_request", {
        "model": "Historical", "stage": "verification", "request_id": "old",
    })
    store.model_call(run, "old", "Historical", 12, 2)
    store.trace(run, "answer_verification", {"status": "passed", "revision_attempted": False})
    store.finish(run, "completed", "East 3, West 6.")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    rows = log.locator("li").filter(has_text="Grader")
    for language, retry, grading_round, count, position, verdict in [
        (1, "Grader correction request", "Grading round 1", "Proposed calls {n}", "Failed call #2", "Verified"),
        (2, "核验调用纠错请求", "第 1 轮核验", "拟调用 {n} 次", "第 2 个调用无效", "核验通过"),
    ]:
        if language == 2:
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option("zh-CN")
            page.reload()
        expect(rows).to_have_count(len(issues) + 1)
        if not log.evaluate("element => element.open"):
            log.locator(":scope > summary").click()
        expect(rows.first).to_be_visible()
        for index, issue in enumerate(issues):
            row = rows.nth(index + (index > 0))
            expect(row).to_contain_text(issue[language])
            expect(row).not_to_contain_text(retry)
        for text in (grading_round, count.format(n=2), position):
            expect(rows.first).to_contain_text(text)
        expect(rows.nth(1)).to_contain_text(retry)
        expect(rows.nth(2)).to_contain_text(count.format(n=0))
        expect(rows.nth(2)).not_to_contain_text(position)
        expect(rows.nth(3)).to_contain_text(count.format(n=17))
        expect(rows.last).to_contain_text("The model stream ended" if language == 1 else "模型流在本轮完成前结束")
        expect(log.locator("li").filter(has_text=retry)).to_have_count(1)
        expect(log.locator("li").filter(has_text="Historical")).to_have_count(1)
        expect(log.locator("li[id^=check-]")).to_contain_text(verdict)
        expect(log).not_to_contain_text("PRIVATE-GR")
        expect(rows.first.locator(".event-data")).to_contain_text('"grader_call_index": 2')


@pytest.mark.parametrize("recheck", ["satisfied", "max_iterations_reached", None])
def test_native_grading_history_is_localized_and_private(page, store, recheck):
    thread = enqueue(store, "Return the limit")["thread_id"]
    run = store.claim()
    store.trace(run, "answer_verification", {"status": "checking"})
    store.trace(run, "grader_evaluation", {
        "round": 1, "request_id": "a" * 32, "result": "needs_revision",
        "criteria": [
            {"criterion": "Fulfillment", "passed": True, "reason": "missing", "receipt": 123},
            {"criterion": "Contradiction", "passed": False, "reason": "conflict",
             "section": 2, "receipt": 37, "gap": "PRIVATE_MARKER"},
            {"criterion": "Task", "passed": False, "reason": "PRIVATE_MARKER",
             "section": 17, "receipt": -1},
            {"criterion": "PRIVATE_MARKER", "passed": True},
            {"criterion": "Plan", "passed": "PRIVATE_MARKER"},
        ],
        "feedback": "PRIVATE_MARKER", "requests": [{"name": "PRIVATE_MARKER"}],
    })
    store.trace(run, "model_request", {"stage": "revision", "request_id": "rev", "model": "Writer"})
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    expect(log).to_contain_text("Revision requested")
    expect(page.locator("#messages .run-progress")).to_contain_text("Revising the answer")
    passed = recheck == "satisfied"
    if recheck:
        store.model_call(run, "rev", "Writer", 20, 5)
        store.trace(run, "grader_evaluation", {
            "round": 2, "request_id": "b" * 32, "result": recheck,
            "criteria": [{"criterion": "Contradiction", "passed": passed}],
        })
        store.trace(run, "answer_verification", {"status": "passed"} if passed else {
            "status": "contradicted", "reason": "conflicting_evidence",
        })
    else:
        store.trace(run, "model_attempt_failed", {
            "stage": "revision", "request_id": "rev", "error": "model_stream_stalled",
        })
        store.trace(run, "answer_verification", {"status": "unverified", "reason": "verification_timeout"})
    answer = "7" if passed else "8"
    store.finish(run, "completed", answer)
    for localized in (False, True):
        if localized:
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option("zh-CN")
        page.reload()
        label = "模型评分" if localized else "Grader assessment"
        rows = log.locator("li").filter(has=page.locator("strong", has_text=label))
        expect(rows).to_have_count(2 if recheck else 1)
        log.locator(":scope > summary").click()
        checks = rows.first.locator(".trace-request")
        expect(checks).to_have_count(3)
        expect(checks.first).to_be_visible()
        expect(rows.first).to_contain_text("第 1 轮核验" if localized else "Grading round 1")
        expect(rows.first).to_contain_text("要求修订" if localized else "Revision requested")
        expect(checks.first).to_contain_text("完成度 · 通过" if localized else "Fulfillment · Passed")
        expect(checks.nth(1)).to_contain_text("矛盾检查 · 未通过" if localized else "Contradiction · Failed")
        expect(checks.nth(1)).to_contain_text("第 2 段 · 回执 #37" if localized else "Section 2 · Receipt #37")
        expect(checks.nth(1)).to_contain_text("核对来源并纠正矛盾" if localized else "Check the source and resolve the conflict")
        expect(checks.last).to_contain_text("未说明原因" if localized else "Reason unspecified")
        rows.first.locator(".event-data summary").click()
        details = rows.first.locator(".event-data pre")
        expect(details).to_contain_text("a" * 32)
        expect(details).to_contain_text('"reason": "unspecified"')
        for private in ('"section": 17', '"receipt": -1', '"receipt": 123', '"reason": "missing"', "PRIVATE_MARKER"):
            expect(log).not_to_contain_text(private)
        expect(page.locator("#messages .assistant .message-body")).to_have_text(answer)
        notes = page.locator("#messages .assistant").get_by_role("note")
        if recheck:
            expect(rows.last).to_contain_text("第 2 轮核验" if localized else "Grading round 2")
            expect(rows.last).to_contain_text("b" * 32)
        if passed:
            expect(rows.last).to_contain_text("满足评分标准" if localized else "Criteria met")
            expect(notes).to_have_count(0)
        elif recheck:
            expect(rows.last).to_contain_text("已达修订上限" if localized else "Revision limit reached")
            expect(notes).to_contain_text("矛盾" if localized else "conflicts")
        else:
            expect(notes).to_contain_text("核验超时" if localized else "timed out")


def test_native_stream_windows_are_localized_and_grouped(page, store):
    thread = enqueue(store, "Count records")["thread_id"]
    run = store.claim()
    for model, stage in [("Writer", "revision"), ("Evaluator", "verification"), ("Historical", "agent")]:
        store.trace(run, "model_request", {"request_id": model, "model": model, "stage": stage})
    store.model_call(run, "Historical", "Historical", 20, 4, decision={"first_output_ms": 1})
    store.trace(run, "model_attempt_failed", {
        "request_id": "Evaluator", "stage": "verification", "error": "model_stream_stalled",
        "grader_issue": "malformed_call", "first_reasoning_ms": 0, "last_reasoning_ms": 0,
        "first_content_ms": 100, "last_content_ms": 5, "reasoning_content": "PRIVATE_MARKER",
    })
    store.model_call(run, "Writer", "Writer", 30, 5, decision={
        "duration_ms": 100, "first_output_ms": 0, "last_output_ms": 90,
        "first_reasoning_ms": 0, "last_reasoning_ms": 90,
        "first_content_ms": 45, "last_content_ms": 80, "content": "PRIVATE_MARKER",
    })
    store.trace(run, "model_attempt_failed", {
        "model": "OnlyText", "stage": "agent", "first_reasoning_ms": -1,
        "last_reasoning_ms": "PRIVATE_MARKER", "first_content_ms": 4, "last_content_ms": 9,
    })
    store.finish(run, "completed", "Seven records.")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    for reasoning, content in [("Reasoning window", "Text window"), ("推理输出区间", "正文输出区间")]:
        if reasoning == "推理输出区间":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option("zh-CN")
            page.reload()
        writer = log.locator("li").filter(has_text="Writer")
        expect(writer).to_have_count(1)
        expect(writer).to_contain_text(f"{reasoning} 0–90 ms")
        expect(writer).to_contain_text(f"{content} 45–80 ms")
        expect(writer.locator(".event-data")).to_contain_text('"first_reasoning_ms": 0')
        grader = log.locator("li").filter(has_text="Evaluator")
        expect(grader).to_have_count(1)
        expect(grader).to_contain_text(f"{reasoning} 0–0 ms")
        expect(grader).not_to_contain_text(content)
        expect(grader).not_to_contain_text("first_content_ms")
        text = log.locator("li").filter(has_text="OnlyText")
        expect(text).to_contain_text(f"{content} 4–9 ms")
        expect(text).not_to_contain_text(reasoning)
        historical = log.locator("li").filter(has_text="Historical")
        expect(historical).to_have_count(1)
        expect(historical).not_to_contain_text(reasoning)
        expect(historical).not_to_contain_text(content)
        expect(log).not_to_contain_text("PRIVATE_MARKER")


def test_verification_progress_times_are_localized(page, store):
    thread = enqueue(store, "Compare two totals")["thread_id"]
    run = store.claim()
    store.trace(run, "model_attempt_failed", {
        "stage": "verification", "error": "model_stream_stalled",
        "first_output_ms": 0, "last_output_ms": 823, "duration_ms": 30823,
    })
    store.finish(run, "completed", "No confirmed total.")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    expect(log).to_contain_text("First output 0 ms")
    expect(log).to_contain_text("Last output 823 ms")
    expect(log).to_contain_text("The model stream stopped")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(log).to_contain_text("首次输出 0 ms")
    expect(log).to_contain_text("最后输出 823 ms")
    expect(log).to_contain_text("模型流在传输中停止返回数据")


@pytest.mark.parametrize("stage,english,chinese,phase,zh_phase", [
    ("grader", "Retry initial grading", "重试初评", "Initial grading", "初评"),
    ("revision", "Retry revision", "重试修订", "Revision", "修订"),
    ("recheck", "Retry recheck", "重试复评", "Recheck", "复评"),
])
def test_verification_retry_from_latest_reply(page, store, stage, english, chinese, phase, zh_phase):
    owner = {"id": "owner", "ws": "workspace"}
    thread = enqueue(store, "Check the number")["thread_id"]
    for i in range(2):
        if i:
            store.enqueue(owner, "Check again", "again", thread=thread)
        run = store.claim()
        check = {"status": "unverified", "reason": "verification_timeout"}
        if i:
            check["limit_detail"] = {
                "stage": "initial_grading" if stage == "grader" else stage,
                "kind": "first_output", "used": 0, "limit": 5,
            }
        store.trace(run, "answer_verification", check)
        store.finish(run, "completed", f"Original {i}")
    detail = store.thread(owner, thread)
    detail["verification_retry"] = {"run_id": run["id"], "stage": stage}
    page.route("**/api/threads/" + thread, lambda route: route.fulfill(json=detail))
    login(page, "thread/" + thread)
    notes = page.locator("#messages .answer-warning")
    action = notes.locator("[data-retry-verification]")
    expect(notes).to_have_count(2)
    expect(notes.first.locator("[data-retry-verification]")).to_have_count(0)
    expect(notes.first).not_to_contain_text("Used 0")
    expect(notes.last).to_contain_text(phase + " · Wait for first output · Used 0 s · Limit 5 s")
    expect(action).to_have_accessible_name(english, timeout=2500)
    expect(action).to_have_accessible_description("Additional model calls may incur charges.")
    page.locator("#composer").fill("Keep my draft")
    endpoint = f"**/api/tasks/{detail['id']}/retry-verification"
    held = []
    page.route(endpoint, lambda route: held.append(route))
    with page.expect_request(endpoint) as sent:
        action.evaluate("button => { button.click(); button.click(); }")
    assert sent.value.method == "POST" and sent.value.post_data_json == {"run_id": run["id"]}
    expect(action).to_be_disabled()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(action).to_have_accessible_name(chinese)
    expect(notes.last).to_contain_text(zh_phase + " · 首包等待时间 · 已用 0 秒 · 上限 5 秒")
    expect(action).to_have_accessible_description("重试会调用模型，可能产生额外费用。")
    expect(action).to_be_disabled()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(notes.last.locator("#retry-cost")).to_be_visible()
    assert notes.last.evaluate("""e => {
        const box = e.getBoundingClientRect(), reply = e.closest('article').getBoundingClientRect();
        return e.scrollWidth <= e.clientWidth && box.left >= reply.left && box.right <= reply.right &&
               box.top >= reply.top && box.bottom <= reply.bottom;
    }""")
    [request] = held
    detail.pop("verification_retry")
    detail["status"] = "queued"
    data = {"mode": "verification_retry", "stage": stage, "retry_of": run["id"]}
    detail["execution_log"].append({"run": "new", "state": "queued", "events": [
        {"kind": "queued", "data": data, "created": time.time()},
    ]})
    request.fulfill(json={"thread_id": thread, "run_id": "new", "status": "queued", "stage": stage})
    expect(action).to_have_count(0)
    expect(page.locator("#messages .run-progress")).to_contain_text(chinese)
    expect(page.locator("#composer")).to_have_value("Keep my draft")
    page.locator("#execution-log > summary").click(timeout=3500)
    latest = page.locator("#execution-log .trace-run").last
    expect(latest).to_contain_text(chinese)
    latest.get_by_role("button", name="原执行 2").click()
    expect(page.locator(".trace-run").nth(1).locator("li:focus")).to_contain_text("核验超时")
    expect(notes).to_have_count(2)
    assert page.url.endswith("#thread/" + thread)
    assert len(held) == 1


def test_verification_retry_conflict_refreshes_without_sending_draft(page, store):
    thread = enqueue(store, "Count the entries")["thread_id"]
    run = store.claim()
    store.trace(run, "answer_verification", {"status": "unverified", "reason": "verification_timeout"})
    store.finish(run, "completed", "Original")
    detail = store.thread({"id": "owner", "ws": "workspace"}, thread)
    detail["verification_retry"] = {"run_id": run["id"], "stage": "revision"}
    page.route("**/api/threads/" + thread, lambda route: route.fulfill(json=detail))
    login(page, "thread/" + thread)
    action = page.locator("[data-retry-verification]")
    expect(action).to_be_visible(timeout=2500)
    page.locator("#composer").fill("Keep my draft")

    def stale(route):
        detail.pop("verification_retry")
        route.fulfill(status=409, json={"error": "verification_retry_unavailable"})

    page.route("**/retry-verification", stale)
    action.click()
    expect(action).to_have_count(0)
    expect(page.locator("#notice")).to_have_text("This step can no longer be retried.")
    expect(page.locator("#composer")).to_have_value("Keep my draft")
    expect(page.locator("#messages .user")).to_have_count(1)
    expect(page.locator("#messages .assistant .message-body")).to_have_text("Original")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#notice")).to_have_text("当前阶段已无法重试。")
    page.reload()
    expect(page.locator(".answer-warning")).to_contain_text("核验超时")
    expect(action).to_have_count(0)


def test_thread_verification_limits_stay_with_the_exact_reply(page, store, base, browser):
    owner = {"id": "owner", "ws": "workspace"}
    thread = enqueue(store, "Return the limit as JSON")["thread_id"]
    run = store.claim()
    check = {"required": True, "attempts": 1, "references": [12]}
    store.trace(run, "answer_verification", {**check, "trigger": "plan", "status": "checking"})
    login(page, "thread/" + thread)
    expect(page.locator("#messages .run-progress")).to_contain_text("Checking the answer")
    store.trace(run, "model_request", {"stage": "revision", "request_id": "retry", "model": "Reader"})
    page.reload()
    expect(page.locator("#messages .run-progress")).to_contain_text("Revising the answer")
    store.model_call(run, "retry", "Reader", 100, 20)
    store.trace(run, "answer_verification", {
        **check, "status": "contradicted", "reason": "conflicting_evidence", "duration_ms": 205,
        "trigger": "plan", "revision_attempted": True, "open_todos": 2,
    })
    store.finish(run, "completed", '{"limit":30}')
    for status, reason, reply, trigger in (
        ("gap", "source_unavailable", "Unknown", "criteria"),
        ("unverified", "verification_timeout", "7", "designated"),
        ("passed", "verified", '{"limit":7}', "workflow"),
    ):
        store.enqueue(owner, "Check again", status, thread=thread)
        run = store.claim()
        store.trace(run, "answer_verification", {
            **check, "status": status, "reason": reason, "trigger": trigger,
        })
        store.finish(run, "completed", reply)
    page.reload()
    replies = page.locator("#messages .assistant")
    expected = ['{"limit":30}', "Unknown", "7", '{"limit":7}']
    expect(replies.locator(".message-body")).to_have_text(expected)
    expect(replies.last).not_to_contain_text("Verified")
    expect(page.locator("#compose")).not_to_contain_text("Verify")
    notes = replies.get_by_role("note")
    expect(notes).to_have_count(3)
    expect(notes.nth(0)).to_contain_text("conflicts")
    expect(notes.nth(1)).to_contain_text("source")
    expect(notes.nth(2)).to_contain_text("timed out")
    notes.first.get_by_role("button", name="Execution log").click()
    row = page.locator("#execution-log[open] .trace-run").first.locator("li:focus")
    expect(row).to_contain_text("205 ms")
    expect(row).to_contain_text("Contradiction")
    expect(row).to_contain_text("Unfinished plan")
    expect(row).to_contain_text("Revision attempted")
    expect(row).to_contain_text("Open tasks · 2")
    expect(page.locator("#execution-log")).to_contain_text("Revising the answer")
    expect(page.locator("#execution-log")).to_contain_text("Agent policy")
    expect(page.locator("#execution-log")).to_contain_text("Task criteria")
    expect(page.locator("#execution-log")).to_contain_text("Review workflow")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(notes.first).to_contain_text("矛盾")
    expect(notes.last).to_contain_text("核验超时")
    expect(replies.locator(".message-body")).to_have_text(expected)
    notes.last.get_by_role("button", name="执行日志").click()
    expect(page.locator("#execution-log li:focus")).to_contain_text("未核验")
    expect(page.locator("#execution-log li:focus")).to_contain_text("助手策略")
    expect(page.locator("#execution-log")).to_contain_text("已尝试修订")
    expect(page.locator("#execution-log")).to_contain_text("未完成事项 2 项")
    expect(page.locator("#execution-log")).to_contain_text("正在修订回答")
    expect(page.locator("#execution-log")).to_contain_text("计划未完成")
    expect(page.locator("#execution-log")).to_contain_text("任务核验标准")
    expect(page.locator("#execution-log")).to_contain_text("评审工作流")
    store.add_member("outside", "test-only")
    outsider = browser.new_page(base_url=base)
    login(outsider, "thread/" + thread, "outside")
    expect(outsider.locator(".view.thread")).to_contain_text("This item could not be found.")
    assert outsider.request.get("/api/threads/" + thread).status == 404


@pytest.mark.parametrize(("code", "english", "chinese"), [
    ("model_http_503", "Model service returned HTTP 503", "模型服务返回 HTTP 503"),
    (
        "model_context_exhausted",
        "The required context exceeds the model window. Reduce the task scope or choose a larger window.",
        "所需上下文超出模型窗口，请缩小任务范围或选择更大的上下文窗口。",
    ),
])
def test_thread_translates_each_failed_run_after_retry(page, store, code, english, chinese):
    task = enqueue(store, code)
    store.finish(store.claim(), "failed", code)
    login(page, "thread/" + task["thread_id"])
    replies = page.locator("#messages .assistant div")
    expect(replies).to_have_text(english)
    expect(page.locator("#messages .user div")).to_have_text(code)

    page.locator("#composer").fill("Continue")
    page.locator("#composer").press("Enter")
    status = page.locator("[data-thread-status]")
    expect(status).to_have_attribute("data-thread-status", "queued")
    expect(replies).to_have_text(english)
    expect(page.locator(".inspector .task-card p")).to_have_text(english)
    run = store.claim()
    expect(status).to_have_attribute("data-thread-status", "running")

    page.locator("#router-link").click()
    card = page.locator(".timeline .task-card")
    expect(card.locator("p")).to_have_text(english)
    card.click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(replies).to_have_text(chinese)

    store.finish(run, "completed", code)
    expect(status).to_have_attribute("data-thread-status", "completed")
    expect(replies).to_have_text([chinese, code])
    expect(page.locator(".inspector .task-card p")).to_have_text(code)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    expect(replies).to_have_text([english, code])


def test_recheck_context_shows_output_reserve(page, store):
    thread = enqueue(store, "Recheck")["thread_id"]
    run = store.claim()
    store.trace(run, "answer_verification", {
        "status": "unverified", "reason": "verification_budget", "grade_detail": "context_limit",
        "limit_detail": {"stage": "recheck", "kind": "context", "limit": 32000,
                         "estimated_input": 31000, "reserved_output": 2048},
    })
    store.finish(run, "completed", "Draft")
    login(page, "thread/" + thread)
    note = page.locator("#messages .answer-warning")
    expect(note).to_contain_text("Reserved output tokens 2,048")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(note).to_contain_text("预留输出 Token 2,048")


def test_stage_limits_keep_drafts_and_failure_causes_with_their_run(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    thread = enqueue(store, "Return the number")["thread_id"]
    run = store.claim()
    store.trace(run, "answer_verification", {
        "status": "unverified", "reason": "verification_budget", "grade_detail": "shared_input_limit",
        "limit_detail": {"stage": "revision", "kind": "shared_input", "used": 995, "limit": 1000,
                         "estimated_input": 20, "feedback": "private fixture"},
    })
    store.finish(run, "completed", "Eight")
    store.enqueue(owner, "Try again", "again", thread=thread)
    run = store.claim()
    store.finish(run, "failed", "model_http_503", partial_text="Saved receipt #1")
    with store.connection(True) as db:
        db.execute("""UPDATE run_events SET data=json_set(data,'$.limit_detail',json_object(
            'stage','summary','kind','turns','trigger','run_turn_limit','used',3,'limit',3))
            WHERE run=? AND kind='failed'""", (run["id"],))
    store.enqueue(owner, "Retry", "retry", thread=thread)
    run = store.claim()
    store.finish(run, "failed", "model_stream_stalled")
    with store.connection(True) as db:
        db.execute("""UPDATE run_events SET data=json_set(data,'$.limit_detail',json_object(
            'stage','collection','kind','stall','limit',2.5,'trigger','private fixture'))
            WHERE run=? AND kind='failed'""", (run["id"],))

    login(page, "thread/" + thread)
    replies = page.locator("#messages .assistant .message-body")
    note = page.locator("#messages .answer-warning")
    log = page.locator("#execution-log")
    expect(replies).to_have_count(4)
    for locale, draft, summary, failure in (
        ("en", ["Unverified", "Revision", "Shared input tokens", "Used 995", "Limit 1,000",
                "Estimated input tokens 20"],
         ["Summary", "Run model turn limit reached", "Used 3", "Limit 3", "Model service returned HTTP 503"],
         ["Collection", "Limit 2.5 s", "The model stream stopped sending data."]),
        ("zh-CN", ["未核验", "修订", "共享输入 Token", "已用 995", "上限 1,000", "预估输入 Token 20"],
         ["汇总", "达到本轮模型调用上限", "已用 3", "上限 3", "模型服务返回 HTTP 503"],
         ["取证", "上限 2.5 秒", "模型流在传输中停止返回数据。"]),
    ):
        if locale == "zh-CN":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option(locale)
            page.reload()
        expect(replies.nth(0)).to_have_text("Eight")
        expect(replies.nth(1)).to_have_text("Saved receipt #1")
        targets = ((note, draft), (replies.nth(2), summary), (replies.nth(3), failure))
        for index, (target, texts) in enumerate(targets):
            for text in texts:
                expect(target).to_contain_text(text)
                expect(log.locator(".trace-run").nth(index)).to_contain_text(text)
        expect(log).not_to_contain_text("private fixture")
        expect(replies.nth(3)).not_to_contain_text("503")


def test_verified_partial_reply_and_localized_failure_survive_refresh(page, store):
    task = enqueue(store, "Read the README and check the weather")
    passage = "Run make serve.\nhttps://github.com/example/service/blob/main/README.md"
    run = store.claim()
    store.trace(run, "readme_source", {"source": "saved"})
    store.finish(run, "failed", "incomplete_tool_result", partial_text=passage)
    login(page, "thread/" + task["thread_id"])
    replies = page.locator("#messages .assistant div")
    expect(replies).to_have_text([passage, "The agent did not obtain all requested tool results."])
    expect(page.locator("#execution-log")).to_contain_text("Use the saved README", timeout=2000)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    page.reload()
    expect(replies).to_have_text([passage, "助手未能取得所有请求的工具结果。"])
    expect(page.locator("#execution-log")).to_contain_text("使用已读 README")
    expect(page.locator("[data-thread-status]")).to_have_attribute("data-thread-status", "failed")


def test_partial_usage_in_task_row_and_thread(page, store):
    enqueue(store, "partial weather")
    run = store.claim()
    store.model_call(run, "one", "glm-5.4", 100, None)
    store.finish(run, "completed", "Done")
    login(page, "tasks")
    row = page.locator("[data-task-row]").filter(has_text="partial weather")
    expect(row).to_contain_text("100")
    expect(row).not_to_contain_text("Partially reported")
    row.get_by_role("link").click()
    expect(page.locator("#usage")).not_to_contain_text("Partially reported")
    expect(page.locator("#usage .metrics")).to_contain_text("100")


def test_workspace_usage_only_requested_on_task_list(page, store):
    usage_views = []

    def record_usage(request):
        if urlsplit(request.url).path == "/api/usage":
            usage_views.append(page.url.split("#")[-1])

    page.on("request", record_usage)
    enqueue(store, "Meter scope")
    login(page, "router")
    card = page.locator(".timeline .task-card").filter(has_text="Meter scope")
    expect(card).to_contain_text("Queued")
    run = store.claim()
    expect(card).to_contain_text("Running")
    assert not usage_views

    page.locator("#tasks-link").click()
    expect(page.locator(".metrics")).to_be_visible()
    assert usage_views
    initial_count = len(usage_views)
    store.model_call(run, "first", "glm-5.4", 100, 23)
    expect(page.locator(".metrics")).to_contain_text("123")
    assert len(usage_views) > initial_count

    page.locator("[data-task-row]").get_by_role("link").click()
    expect(page.locator("#usage .metrics")).to_contain_text("123")
    store.model_call(run, "second", "glm-5.4", 100, 11)
    expect(page.locator("#usage .metrics")).to_contain_text("234")
    assert set(usage_views) == {"tasks"}


def test_panel_tracks_selected_thread_and_siblings(page, store):
    first = enqueue(store, "selected task")
    other = enqueue(store, "sibling task")
    login(page, "thread/" + first["thread_id"])
    page.locator("#thread-index > summary").click()
    selected = page.locator(".inspector .task-card").filter(has_text="selected task")
    sibling = page.locator(".inspector .task-card").filter(has_text="sibling task")
    expect(selected).to_contain_text("Queued")
    job = store.claim()
    store.finish(job, "completed", "first result")
    expect(page.locator("[data-thread-status]")).to_have_attribute(
        "data-thread-status", "completed"
    )
    expect(selected).to_contain_text("Completed")
    expect(selected).to_contain_text("first result")
    page.locator("#composer").fill("keep this draft")
    job = store.claim()
    assert job["thread_id"] == other["thread_id"]
    store.finish(job, "waiting", "Which city?")
    expect(sibling).to_contain_text("Which city?")
    expect(page.locator("#composer")).to_have_value("keep this draft")


@pytest.mark.usefixtures("demo_tools")
def test_failed_selection_and_late_receipt_labels(page, store):
    owner = {"ws": "workspace", "id": "owner"}
    store.save_agent(
        owner, {"name": "Reader", "instructions": "read", "tools": ["github_readme"], "model": ""}
    )
    store.enqueue(owner, "Read the README", "auto")
    store.finish(store.claim(), "failed", "model_http_503")
    old = enqueue(store, "Weather")
    job = store.claim()
    store.finish(job, "completed", "Done")
    assert not store.tool_call(job, "weather", {}, {"city": "late"}, "completed")

    login(page, "router")
    card = page.locator(".timeline .task-card").filter(has_text="Read the README")
    expect(card).to_contain_text("Agent selection failed")
    card.click()
    expect(page.locator("#thread-agent")).to_have_text("Agent selection failed")
    expect(page.locator("#messages .assistant .message-sender")).to_have_text("Agent selection failed")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#thread-agent")).to_have_text("Agent 选派失败")
    page.goto("/#thread/" + old["thread_id"])
    page.locator("#calls > summary").click()
    expect(page.locator("#calls details > summary")).to_contain_text("回执已过期")


def test_invited_accounts_and_windows_share_replies(base, browser, store):
    owner = browser.new_context(base_url=base)
    first = owner.new_page()
    second = owner.new_page()
    colleague = browser.new_page(base_url=base)
    login(first, "router")
    expect(first.locator("#composer")).to_be_visible()
    second.goto("/#router")
    expect(second.locator("#composer")).to_be_visible()
    private = enqueue(store, "Private agenda")
    store.finish(store.claim(), "completed", "Private result")
    first.locator("#composer").fill("Weather today")
    first.locator("#composer").press("Enter")
    card = second.locator(".timeline .task-card").filter(has_text="Weather today")
    expect(card).to_have_count(1)
    expect(second.locator(".user-turn").filter(has_text="Weather today").locator("div")).to_have_css("background-color", "rgb(232, 246, 237)")
    expect(card.locator("..")).to_have_css("background-color", "rgb(244, 245, 247)")
    card.click()
    roster = second.locator("#thread-members")
    expect(roster).to_be_visible()
    expect(roster.get_by_role("listitem")).to_have_count(1)
    expect(roster.get_by_role("listitem")).to_contain_text("owner")
    expect(roster.get_by_text("Creator", exact=True)).to_be_visible()
    expect(roster.get_by_role("button", name="Invite a teammate").locator("svg")).to_be_visible()
    expect(second.locator(".shell header #invite-thread")).to_have_count(0)
    assert roster.bounding_box()["y"] < second.locator("#thread-index").bounding_box()["y"]

    store.add_member("river", "test-only")
    login(colleague, "router", "river")
    expect(colleague.locator("#composer")).to_be_visible()
    expect(colleague.locator(".timeline .task-card")).to_have_count(0)
    assert colleague.request.get("/api/threads/" + private["thread_id"]).status == 404
    colleague.goto("/#thread/" + private["thread_id"])
    expect(colleague.locator(".view.thread")).to_contain_text("This item could not be found.")
    expect(colleague.locator("#thread-members")).to_have_count(0)
    colleague.locator("#router-link").click()
    first.locator(".timeline .task-card").filter(has_text="Weather today").click()
    run = store.claim()
    store.finish(run, "waiting", "Which city?")
    expect(second.locator("#messages .assistant")).to_contain_text("Which city?")

    # The dialog and feedback stay local to the inviting window.
    first.locator("#invite-thread").click()
    form = first.locator("#invite-member")
    form.locator("[name=username]").fill("missing")
    form.get_by_role("button", name="Invite", exact=True).click()
    expect(first.locator("#invite-status")).to_contain_text("No workspace member")
    expect(first.locator("#invite-dialog")).to_be_visible()
    expect(form.locator("[name=username]")).to_have_value("missing")
    form.locator("[name=username]").fill("river")
    form.get_by_role("button", name="Invite", exact=True).click()
    expect(first.locator("#invite-dialog")).to_be_hidden()
    confirmation = first.locator("#invite-confirmation")
    expect(confirmation).to_have_text("river can now open and reply to this thread.")
    first.locator("#account-toggle").click()
    first.locator("#locale").select_option("zh-CN")
    expect(confirmation).to_have_text("river 现在可以查看和回复这条子会话。")
    expect(first.locator("#thread-members summary")).to_contain_text("会话成员")
    expect(first.locator("#thread-members").get_by_text("创建者", exact=True)).to_be_visible()
    # Membership changes are visible before the new participant has posted.
    expect(roster.get_by_text("river", exact=True)).to_be_visible()

    feed = colleague.locator(".timeline .exchange")
    expect(feed).to_have_count(1)
    expect(feed.locator(".user-turn small")).to_contain_text("owner")
    expect(feed.locator(".user-turn > div")).to_have_css("background-color", "rgb(237, 245, 253)")
    feed.locator(".task-card").click()
    expect(colleague.locator("#invite-thread")).to_have_count(0)
    expect(colleague.locator("#thread-members li")).to_have_count(2)
    expect(colleague.locator("#thread-members li").filter(has_text="owner")).to_contain_text("Creator")
    expect(colleague.locator("#messages .assistant")).to_contain_text("Which city?")
    second.locator("#composer").fill("Keep my draft")
    second.locator("#composer").evaluate("el => el.setSelectionRange(4, 4)")
    second.locator("#execution-log").evaluate("el => (el.open = true)")
    colleague.locator("#composer").fill("Shanghai")
    colleague.locator("#composer").press("Enter")
    expect(colleague.locator("#messages .user").last).to_contain_text("Shanghai")
    store.finish(store.claim(), "completed", "Sunny in Shanghai")

    for tab in (first, second, colleague):
        messages = tab.locator("#messages article")
        expect(messages.locator("div")).to_have_text(
            ["Weather today", "Which city?", "Shanghai", "Sunny in Shanghai"]
        )
        expect(messages.locator(".message-sender")).to_have_text(
            ["owner", "General Agent", "river", "General Agent"]
        )
        member_messages = tab.locator("#messages article.user")
        own, peer = (1, 0) if tab == colleague else (0, 1)
        expect(member_messages.nth(own)).to_have_css("background-color", "rgb(232, 246, 237)")
        expect(member_messages.nth(peer)).to_have_css("background-color", "rgb(237, 245, 253)")
        expect(tab.locator("#messages article.assistant").first).to_have_css("background-color", "rgb(244, 245, 247)")
    if folder := os.environ.get("AGENTOS_UI_SCREENSHOTS"):
        second.locator("#messages").screenshot(path=Path(folder) / "actual-authors.png")
    expect(second.locator("#composer")).to_have_value("Keep my draft")
    expect(second.locator("#composer")).to_be_focused()
    assert second.locator("#composer").evaluate("el => el.selectionStart") == 4
    expect(second.locator("#execution-log[open]")).to_have_count(1)

    # Both owner's windows also see each other's intentional submissions.
    second.locator("#composer").fill("Tomorrow too")
    second.locator("#composer").press("Enter")
    expect(first.locator("#messages .user").last).to_contain_text("Tomorrow too")
    expect(colleague.locator("#messages .user").last).to_contain_text("Tomorrow too")
    colleague.reload()
    expect(colleague.locator("#messages .user").last).to_contain_text("Tomorrow too")
    colleague.locator("#tasks-link").click()
    expect(colleague.locator("[data-task-row]")).to_have_count(1)
    expect(colleague.locator("[data-task-row]")).to_contain_text("Weather today")
    expect(colleague.locator("[data-task-row] td").first).to_contain_text("owner")


def test_socket_reconnect_fetches_missed_updates(page, store):
    # Disconnect the first browser socket. Hold subsequent sockets until the Worker
    # has committed its result; release the connection through the actual endpoint.
    held = []
    sockets = []

    def intercept(ws):
        sockets.append(ws)
        if len(sockets) == 1:
            ws.connect_to_server()
        else:
            held.append(ws)

    page.route_web_socket("**/api/events", intercept)
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    assert sockets, "The workspace did not establish its WebSocket subscription"
    task = enqueue(store, "Weather")
    page.goto("/#thread/" + task["thread_id"])
    expect(page.locator("#messages .user")).to_have_count(1)
    sockets[0].close(code=1000)
    page.locator("#composer").fill("Local only")
    store.finish(store.claim(), "completed", "Result while offline")
    deadline = time.monotonic() + 5
    while not held and time.monotonic() < deadline:
        page.wait_for_timeout(25)
    assert held, "No subscription was opened after the initial socket closed"
    expect(page.locator("#messages .assistant")).to_have_count(0)
    held[0].connect_to_server()
    expect(page.locator("#messages .assistant .message-sender")).to_have_text("General Agent")
    expect(page.locator("#messages .assistant div")).to_have_text("Result while offline")
    expect(page.locator("#messages .assistant time")).to_be_visible()
    expect(page.locator("#composer")).to_have_value("Local only")


def test_mobile_thread_members_and_invitation(page, store):
    page.set_viewport_size({"width": 390, "height": 844})
    task = enqueue(store, "Mobile thread")
    login(page, "thread/" + task["thread_id"])
    roster = page.locator("#thread-members")
    expect(roster).to_be_hidden()
    page.locator("#mobile-threads").click()
    expect(roster).to_be_in_viewport()
    expect(roster.get_by_role("listitem")).to_contain_text("owner")
    expect(page.locator("#composer")).to_be_in_viewport()
    index = page.locator("#thread-index")
    tree = page.locator("#conversation-tree")
    expect(index.locator("summary")).to_be_in_viewport()
    expect(tree.locator("summary")).to_be_in_viewport()
    index.locator("summary").click()
    expect(index.locator(".task-card")).to_be_visible()
    expect(page.locator("#composer")).to_be_in_viewport()
    index.locator("summary").click()
    tree.locator("summary").click()
    expect(tree.locator("a")).to_be_visible()
    tree.locator("summary").click()
    roster.locator("summary").click()
    expect(roster.get_by_role("list")).to_be_hidden()
    roster.locator("summary").click()
    roster.get_by_role("button", name="Invite a teammate").click()
    expect(page.get_by_role("dialog")).to_be_visible()
    page.keyboard.press("Escape")
    page.locator("#mobile-menu").click()
    page.locator("#router-link").click()
    expect(page.locator("#thread-members")).to_have_count(0)


@pytest.mark.parametrize("width", [390, 850])
@pytest.mark.parametrize("entry", ["direct", "from_thread"])
def test_narrow_router_panels(page, store, width, entry):
    page.set_viewport_size({"width": width, "height": 844})
    task = enqueue(store, "First Router task")
    for number in range(5):
        enqueue(store, f"Related task {number + 1}")
    if entry == "from_thread":
        login(page, "thread/" + task["thread_id"])
        if width <= 640:
            page.locator("#mobile-menu").click()
        else:
            expect(page.locator("#thread-members")).to_be_visible()
        page.locator("#router-link").click()
    else:
        login(page, "router")
    composer = page.locator(".view.router #composer")
    expect(composer).to_be_visible()
    if width <= 640:
        expect(page.locator(".inspector")).to_be_hidden()
        page.locator("#mobile-threads").click()

    index = page.locator("#thread-index")
    tree = page.locator("#conversation-tree")
    index_heading = index.locator("summary")
    tree_heading = tree.locator("summary")
    filters = index.locator(".segments")
    card = index.locator(".task-card").first
    tree_link = tree.locator("a").first
    expect(index_heading).to_be_in_viewport(ratio=1)
    expect(tree_heading).to_be_in_viewport(ratio=1)
    expect(filters).to_be_visible()
    expect(card).to_be_visible()
    expect(tree_link).to_be_hidden()

    tree_heading.press("Enter")
    expect(tree_link).to_be_visible()
    expect(filters).to_be_visible()
    expect(card).to_be_visible()
    expect(composer).to_be_in_viewport(ratio=1)

    index_heading.click()
    expect(filters).to_be_hidden()
    expect(card).to_be_hidden()
    expect(tree_link).to_be_visible()
    tree_heading.click()
    expect(tree_link).to_be_hidden()
    expect(filters).to_be_hidden()
    expect(index_heading).to_be_in_viewport(ratio=1)
    expect(tree_heading).to_be_in_viewport(ratio=1)
    index_heading.press("Space")
    expect(filters).to_be_visible()
    expect(card).to_be_visible()
    expect(tree_link).to_be_hidden()
    composer.fill("Router draft")
    expect(composer).to_have_value("Router draft")


def test_sidebar_sections_keep_independent_disclosure_state(page, store):
    task = enqueue(store, "Disclosure state")
    login(page, "router")
    members = page.locator("#thread-members")
    index = page.locator("#thread-index")
    tree = page.locator("#conversation-tree")
    expect(index.locator(".segments")).to_be_visible()
    expect(tree.locator("a")).to_be_hidden()
    expect(members).to_have_count(0)
    page.locator(".timeline .task-card").click()
    expect(members.locator("ul")).to_be_visible()
    expect(index.locator(".segments")).to_be_hidden()
    expect(tree.locator("a")).to_be_hidden()
    members.locator("summary").press("Enter")
    tree.locator("summary").press("Space")
    index.locator("summary").click()
    store.finish(store.claim(), "completed", "A live update")
    expect(page.locator("#messages")).to_contain_text("A live update")
    expect(members.locator("ul")).to_be_hidden()
    expect(index.locator(".segments")).to_be_visible()
    expect(tree.get_by_role("link", name=task["title"])).to_be_visible()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(members.locator("ul")).to_be_hidden()
    expect(index.locator(".segments")).to_be_visible()
    expect(tree.get_by_role("link", name=task["title"])).to_be_visible()


def test_navigation_retires_previous_composer_before_router_loads(page, store):
    task = enqueue(store, "Already open")
    login(page, "thread/" + task["thread_id"])
    expect(page.locator("#composer")).to_be_visible()
    held = []
    page.route("**/api/agents", lambda route: held.append(route))
    with page.expect_request(lambda request: urlsplit(request.url).path == "/api/agents"):
        page.locator("#router-link").click()
    expect(page.locator("#composer")).to_have_count(0, timeout=1000)
    expect(page.locator("#thread-members")).to_have_count(0, timeout=1000)
    expect(page.locator("#invite-thread")).to_have_count(0, timeout=1000)
    expect(page.locator("#invite-dialog[open]")).to_have_count(0, timeout=1000)
    held.pop().continue_()
    page.unroute("**/api/agents")
    composer = page.locator("#composer")
    composer.fill("New Router task")
    composer.press("Enter")
    expect(page.locator(".timeline .task-card")).to_have_count(2)
    detail = store.thread({"ws": "workspace", "id": "owner"}, task["thread_id"])
    assert [m["text"] for m in detail["messages"]] == ["Already open"]


def test_agent_rename_across_windows_preserves_selection_and_history(browser, base, store):
    page = browser.new_context(base_url=base).new_page()
    user = {"ws": "workspace", "id": "owner"}
    task = enqueue(store, "@General Agent earlier")
    # A legacy event has only the ID, with no reliable name snapshot.
    with store.connection(True) as db:
        db.execute("""UPDATE run_events SET data=json_remove(data,'$.agent') WHERE kind='queued'""")
    login(page, "router")
    page.locator("#mention").click()
    page.locator('[data-mention="general"]').click()
    page.locator("#composer").press("End")
    page.locator("#composer").press_sequentially("draft")
    editor = page.context.new_page()
    editor.goto(page.url.split("#")[0] + "#edit/general")
    editor.locator("[name=name]").fill("出行助手")
    # A different editor publishes a config while the name-only form is open.
    current = store.agents(user)[0]
    store.save_agent(user, current | {"tools": []}, "general")
    with editor.expect_request(lambda r: r.url.endswith("/api/agents/general") and r.method != "GET") as req:
        editor.locator("#save-agent").click()
    assert req.value.method == "PATCH" and req.value.post_data_json == {"name": "出行助手"}
    expect(editor.locator("h1")).to_have_text("出行助手")
    assert store.agents(user)[0]["tools"] == []
    other = store.save_agent(user, current, None)
    expect(page.locator(".timeline .task-card footer")).to_contain_text("出行助手")
    composer = page.locator("#composer")
    expect(composer).to_have_value("@General Agent draft")
    composer.focus()
    composer.evaluate("(field) => field.setSelectionRange(0, 0)")
    page.keyboard.insert_text("请转给")
    page.keyboard.insert_text("：")
    expect(composer).to_have_value("请转给：@General Agent draft")
    def task_response(response):
        return response.url.endswith("/api/tasks") and response.request.method == "POST"

    with page.expect_response(task_response) as sent:
        page.locator("#send").click()
    assert sent.value.json()["agent_id"] == "general"
    assert sent.value.request.post_data_json["agent_id"] == "general"
    for locale in ("en", "zh-CN"):
        editor.goto(editor.url.split("#")[0] + "#agents")
        if locale == "zh-CN":
            editor.locator("#account-toggle").click()
            editor.locator("#locale").select_option(locale)
        expect(editor.locator('a.agent-card[href="#agent/general"]')).to_contain_text("出行助手")
        editor.locator('a.agent-card[href="#agent/general"]').click()
        expect(editor.locator("h1")).to_have_text("出行助手")
        editor.locator("#router-link").click()
        expect(editor.locator(".timeline .task-card footer").first).to_contain_text("出行助手")
        editor.locator("#composer").fill("交给：@")
        expect(editor.locator('[data-mention="general"]')).to_contain_text("出行助手")
        expect(editor.locator(f'[data-mention="{other["id"]}"]')).to_contain_text("General Agent")
        editor.locator("#composer").fill("")
        editor.locator("#tasks-link").click()
        row = editor.locator("[data-task-row]").filter(has_text="earlier")
        expect(row).to_contain_text("出行助手")
        row.locator("a").first.click()
        expect(editor.locator("#thread-agent")).to_contain_text("出行助手")
        expect(editor.locator("#messages")).to_contain_text("@General Agent earlier")
        expect(editor.locator("#execution-log li").first).to_contain_text("general", ignore_case=False)
        expect(editor.locator("#execution-log li").first).not_to_contain_text("出行助手")
        assert editor.url.endswith("#thread/" + task["thread_id"])
    editor.locator("#composer").fill("未发送")
    editor.locator("#account-toggle").click()
    editor.locator("#locale").select_option("en")
    expect(editor.locator("#composer")).to_have_value("未发送")
    assert editor.url.endswith("#thread/" + task["thread_id"])

    # Deleting the chosen token leaves a hand-typed copy with the same spelling.
    composer.fill("手写：@出行助手，另选 ")
    page.locator("#mention").click()
    page.locator('[data-mention="general"]').click()
    composer.evaluate("""field => {
        const start = field.value.lastIndexOf("@");
        field.setSelectionRange(start, field.value.length);
    }""")
    composer.press("Backspace")
    expect(composer).to_have_value("手写：@出行助手，另选 ")
    with page.expect_response(task_response) as typed:
        page.locator("#send").click()
    assert "agent_id" not in typed.value.request.post_data_json
    assert typed.value.json()["agent_id"] == "general"


@pytest.mark.usefixtures("demo_tools")
def test_configured_delegates_survive_language_switch_and_publish(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    github = store.save_agent(owner, {
        "name": "Repo reader", "instructions": "Read README", "model": "", "tools": ["github_readme"],
    })
    login(page, "new")
    form = page.locator("#definition")
    choices = form.get_by_role("group", name="Subagents")
    expect(choices.get_by_role("checkbox")).to_have_count(2)
    expect(choices.locator(":checked")).to_have_count(0)
    form.locator("[name=name]").fill("Project desk")
    form.locator("[name=instructions]").fill("Prepare the demo")
    choices.get_by_role("checkbox", name="Repo reader").check()
    choices.get_by_role("checkbox", name="General Agent").check()
    store.rename_agent(owner, github["id"], "GitHub specialist")
    expect(choices.get_by_role("checkbox", name="GitHub specialist")).to_be_checked()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    choices = form.get_by_role("group", name="可委派的助手")
    expect(choices.locator(":checked")).to_have_count(2)
    expect(form.locator("[name=instructions]")).to_have_value("Prepare the demo")
    page.locator("#save-agent").click()
    expect(page.locator("h1")).to_have_text("Project desk")
    parent = next(a for a in store.agents(owner) if a["name"] == "Project desk")
    assert set(parent["delegate_ids"]) == {"general", github["id"]}
    page.goto("/#edit/" + parent["id"])
    expect(choices.get_by_role("checkbox", name="Project desk")).to_have_count(0)
    choices.get_by_role("checkbox", name="General Agent").uncheck()
    page.locator("#save-agent").click()
    expect(page.locator("h1")).to_have_text("Project desk")
    revised = next(a for a in store.agents(owner) if a["id"] == parent["id"])
    assert revised["version"] == parent["version"] + 1
    assert revised["delegate_ids"] == [github["id"]]


@pytest.mark.usefixtures("demo_tools")
def test_parent_routes_each_child_answer_across_windows(browser, base, store):
    owner = {"id": "owner", "ws": "workspace"}
    repo = store.save_agent(owner, {
        "name": "Repository", "instructions": "Read a repository", "tools": ["github_readme"],
        "model": "",
    })
    parent = store.save_agent(owner, {
        "name": "Project", "instructions": "Delegate to the specialists", "tools": [],
        "model": "", "delegate_ids": ["general", repo["id"]],
    })
    thread = store.enqueue(owner, "@Project Prepare the demo", "demo", agent=parent["id"])["thread_id"]
    store.add_member("teammate", "test-only")
    store.invite(owner, thread, "teammate")
    run = store.claim()
    store.delegate(run, [
        {"agent_id": "general", "brief": "Check venue weather", "required_tools": []},
        {"agent_id": repo["id"], "brief": "Read the README", "required_tools": ["github_readme"]},
    ], checkpoint_ref={"lease": run["lease"], "checkpoint_id": "demo"}, interrupt_id="demo")
    weather = store.claim()
    store.finish(weather, "waiting", "Which city?\nName the venue.\nInclude the city.\nOr choose below.",
                 question_options=["Shanghai", "London"])
    readme = store.claim()
    store.finish(readme, "waiting", "Which repository?\nGive the owner.\nGive the name.\nOr paste the URL.")
    context = browser.new_context(base_url=base)
    page = context.new_page()
    other = browser.new_page(base_url=base)
    login(page, "thread/" + thread, "teammate")
    expect(page.locator("#delegated-tasks")).to_be_visible()
    login(other, "thread/" + thread)
    weather_card = page.locator("[data-child-thread]").filter(has_text="Check venue weather")
    repo_card = page.locator("[data-child-thread]").filter(has_text="Read the README")
    expect(other.get_by_role("button", name="Shanghai")).to_be_visible()
    expect(weather_card).to_contain_text("Which city?")
    expect(weather_card.get_by_role("button", name="Show more")).to_have_attribute("aria-expanded", "false")
    expect(repo_card).to_contain_text("Which repository?")
    expect(repo_card.get_by_role("button", name="Show less")).to_have_attribute("aria-expanded", "true")
    repo_card.get_by_role("button", name="Show less").click()
    expect(repo_card.get_by_role("textbox")).to_be_visible()
    expect(page.locator("#thread-index .task-card")).to_have_count(1)
    page.locator("#composer").fill("Parent draft")
    repo_card.get_by_role("textbox").fill("pallets/flask")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
    expect(repo_card.get_by_role("button", name="展开全文")).to_have_attribute("aria-expanded", "false")
    expect(repo_card.get_by_role("textbox")).to_have_value("pallets/flask")
    expect(page.locator("#composer")).to_have_value("Parent draft")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/messages")) as sent:
        weather_card.get_by_role("button", name="Shanghai").click()
    assert sent.value.url.endswith("/threads/" + weather["thread_id"] + "/messages")
    expect(other.get_by_role("button", name="Shanghai")).to_have_count(0)
    expect(weather_card.locator(".child-answer")).to_contain_text("teammate 已回复")
    other_weather = other.locator(f'[data-child-thread="{weather["thread_id"]}"]')
    expect(other_weather.locator(".child-answer")).to_contain_text("teammate replied")
    expect(repo_card.locator(".child-result")).to_have_css("background-color", "rgb(244, 245, 247)")
    expect(weather_card.locator(".child-answer")).to_have_css("background-color", "rgb(232, 246, 237)")
    expect(other_weather.locator(".child-answer")).to_have_css("background-color", "rgb(237, 245, 253)")
    expect(other_weather.locator(".child-answer")).to_contain_text("Shanghai")
    expect(other_weather.locator(".child-answer time")).to_be_visible()
    expect(other_weather).not_to_contain_text("Which city?")
    other.reload()
    expect(other_weather.locator(".child-answer")).to_contain_text("Shanghai")
    expect(other.locator(f'[data-child-thread="{readme["thread_id"]}"]')).to_contain_text("Which repository?")
    expect(repo_card.get_by_role("textbox")).to_have_value("pallets/flask")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/messages")) as sent:
        repo_card.get_by_role("textbox").press("Enter")
    assert sent.value.url.endswith("/threads/" + readme["thread_id"] + "/messages")
    assert sent.value.post_data_json["text"] == "pallets/flask"
    expect(other.locator(f'[data-child-thread="{readme["thread_id"]}"] .child-answer')).to_contain_text("pallets/flask")
    expect(page.locator("#composer")).to_have_value("Parent draft")
    store.finish(store.claim(), "completed", "Shanghai has an observation.")
    store.finish(store.claim(), "completed", "The README cites the installation guide.\nFirst step.\nSecond step.\nThird step.\nLast step.")
    expect(other.locator("[data-child-thread]").filter(has_text="Read the README")).to_contain_text(
        "The README cites the installation guide."
    )
    expect(other_weather).to_contain_text("Shanghai has an observation.")
    expect(other_weather.locator(".child-answer")).to_contain_text("Shanghai")
    expect(other_weather.get_by_role("button", name="Show more")).to_have_count(0)
    expect(repo_card.locator(".child-result .message-sender")).to_have_text("Repository")
    expect(repo_card.locator(".child-answer .message-sender")).to_contain_text("teammate")
    result = repo_card.locator(".child-result .message-body")
    assert_plain_action(repo_card.locator(".child-result .reply-disclosure"))
    expect(repo_card.get_by_role("button", name="收起")).to_have_attribute("aria-expanded", "true")
    repo_card.get_by_role("button", name="收起").click()
    assert result.evaluate("e => Math.abs(e.clientHeight - 3 * parseFloat(getComputedStyle(e).lineHeight)) < 2")
    repo_card.get_by_role("button", name="展开全文").press("Enter")
    expect(repo_card.get_by_role("button", name="收起")).to_have_attribute("aria-expanded", "true")
    assert result.evaluate("e => e.scrollHeight === e.clientHeight")
    repo_card.get_by_role("button", name="收起").click()
    repo_card.get_by_role("link").click()
    expect(page.locator("#messages .user").last).to_contain_text("pallets/flask")
    expect(page.locator("#composer")).to_have_count(0)
    page.get_by_role("link", name="返回主任务").click()
    expect(page.locator("#delegated-tasks")).to_be_visible()
    assert page.url.endswith("#thread/" + thread)
    context.close()


def check_brand(page):
    expect(page).to_have_title("Super Agent")
    expect(page.locator(".brand")).to_be_visible()
    expect(page.locator(".brand")).to_have_text("Super Agent")
    mark = page.locator(".brand img")
    expect(mark).to_have_attribute("src", "/assets/images/super-agent.svg")
    expect(mark).to_have_attribute("alt", "")
    expect(mark).to_have_js_property("complete", True)
    assert mark.evaluate("img => img.naturalWidth > 0")
    expect(page.locator('link[rel="icon"]')).to_have_attribute("href", "/assets/images/super-agent.svg")


@pytest.mark.parametrize("width", [390, 1440])
@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_brand_views(page, store, base, width, language):
    page.set_viewport_size({"width": width, "height": 900})
    requests = []
    page.on("request", lambda req: requests.append((req.resource_type, req.url)))
    thread = enqueue(store, "Review the project README")["thread_id"]
    store.finish(store.claim(), "waiting", "Which repository should I read?",
                 question_options=["Flask", "FastAPI"])
    page.goto("/")
    page.locator("#locale").select_option(language)

    def inspect_view(name, selector):
        expect(page.locator("html")).to_have_attribute("lang", language)
        expect(page.locator(selector).first).to_be_visible()
        check_brand(page)
        family = page.locator("body").evaluate("el => getComputedStyle(el).fontFamily")
        assert "Segoe UI" in family
        for heading in page.locator("h1:visible").all():
            expect(heading).to_have_css("font-family", family)
        if name in {"login", "router", "thread"}:
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            logo = page.locator(".brand").bounding_box()
            for el in page.locator("#composer, .inspector summary:visible").all():
                assert logo["y"] + logo["height"] <= el.bounding_box()["y"]
        if folder := os.environ.get("AGENTOS_BRAND_SCREENSHOTS"):
            path = Path(folder) / f"{language}-{width}-{name}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=path, animations="disabled")

    inspect_view("login", "#login-submit")
    expect(page.locator("#login-submit")).to_have_css("background-color", "rgb(4, 115, 234)")
    expect(page.locator("body")).to_have_css("background-color", "rgb(246, 246, 246)")
    page.locator("[name=username]").fill("owner")
    page.locator("[name=password]").fill("test-only")
    page.locator("#login-submit").click()
    inspect_view("router", ".view.router #composer")
    for name, route, selector in [
        ("tasks", "tasks", "#task-filter"),
        ("thread", "thread/" + thread, "#thread-agent"),
        ("agents", "agents", "#new-agent"),
        ("editor", "edit/general", "#save-agent"),
        ("plugins", "plugins", "#plugin-wheel"),
    ]:
        page.goto("/#" + route)
        inspect_view(name, selector)
    assert not [url for kind, url in requests if kind == "font"]
    assert all(urlsplit(url).netloc == urlsplit(base).netloc
               for kind, url in requests if kind in {"image", "stylesheet", "font"})


def test_public_workspace_uses_its_own_product_artwork(page):
    requested = []
    page.on("request", lambda req: requested.append(urlsplit(req.url).path)
            if req.resource_type == "image" else None)
    page.goto("/")
    check_brand(page)
    asset = page.request.get("/assets/images/super-agent.svg")
    assert asset.ok
    assert asset.body() == (Path(__file__).resolve().parents[1]
                            / "src/agentos/static/images/super-agent.svg").read_bytes()
    assert page.request.get("/assets/images/missing.svg").status == 404
    assert page.request.get("/api/me").status == 401
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    check_brand(page)
    assert set(requested) == {"/assets/images/super-agent.svg"}
    page.route("**/assets/images/super-agent.svg", lambda route: route.abort())
    page.reload()
    expect(page.locator(".brand b")).to_have_text("Super Agent")
    expect(page.locator(".brand b")).to_be_visible()
    expect(page.locator("#composer")).to_be_visible()
    assert page.locator(".brand img").evaluate("img => img.complete && img.naturalWidth === 0")


def contrast(element, property_name="color"):
    """Compute relative luminance against the nearest painted surface."""
    return element.evaluate("""(el, property) => {
      const style = getComputedStyle(el);
      let parent = el;
      if (property === 'outlineColor') parent = el.parentElement;
      while (parent && getComputedStyle(parent).backgroundColor === 'rgba(0, 0, 0, 0)')
        parent = parent.parentElement;
      const background = parent ? getComputedStyle(parent).backgroundColor : 'rgb(255,255,255)';
      function luminance(rgb) {
        const [r,g,b] = rgb.match(/[\\d.]+/g).slice(0,3).map(Number).map(x => {
          const s = x / 255;
          return s <= .04045 ? s / 12.92 : ((s + .055) / 1.055) ** 2.4;
        });
        return .2126*r + .7152*g + .0722*b;
      }
      const a = luminance(style[property]), b = luminance(background);
      return (Math.max(a,b)+.05)/(Math.min(a,b)+.05);
    }""", property_name)


def test_brand_contrast_and_keyboard(page, store):
    thread = enqueue(store, "Select a format")["thread_id"]
    store.finish(store.claim(), "waiting", "Which format?", question_options=["CSV", "JSON"])
    page.goto("/")

    def tab_through(selectors, limit=80):
        # Check every intermediate stop and require the named stops in DOM order.
        targets = list(selectors)
        for _ in range(limit):
            page.keyboard.press("Tab")
            active = page.locator(":focus")
            if not active.count():
                continue
            assert active.evaluate("el => getComputedStyle(el).outlineStyle !== 'none'")
            assert active.evaluate("""el => {
              const style = getComputedStyle(el);
              return style.outlineWidth === '2px' && style.outlineOffset === '2px';
            }""")
            assert contrast(active, "outlineColor") >= 3
            if active.evaluate("(el, sel) => el.matches(sel)", targets[0]):
                targets.pop(0)
                if not targets:
                    return
        pytest.fail(f"Missing keyboard stops: {targets}")

    tab_through(["[name=username]", "[name=password]", "#login-submit", "#locale"])
    for selector, prop, threshold in [
        ("body", "color", 4.5), ("h1", "color", 3), (".login p", "color", 4.5),
        ("#login-submit", "color", 4.5), ("[name=username]", "color", 4.5),
        ("[name=username]", "borderTopColor", 3),
    ]:
        assert contrast(page.locator(selector), prop) >= threshold, selector
    page.locator("[name=username]").fill("owner")
    page.locator("[name=password]").fill("wrong-password")
    page.locator("#login-submit").click()
    expect(page.locator("#notice")).to_be_visible()
    assert contrast(page.locator("#notice")) >= 4.5
    login(page, "router")
    expect(page.locator(".timeline .task-card")).to_be_visible()
    tab_through(["#router-link", ".timeline .task-card", "#composer", ".panel-group summary"])
    assert contrast(page.locator("#router-link")) >= 4.5
    page.goto("/#thread/" + thread)
    option = page.locator(".reply-choices button").first
    expect(option).to_be_visible()
    assert contrast(option) >= 4.5
    tab_through([".reply-choices button", "#composer", "#thread-members summary", "#invite-thread"])
    page.keyboard.press("Enter")
    expect(page.locator("#invite-dialog")).to_be_visible()
    tab_through(["#invite-dialog button", "#invite-dialog input"])


@pytest.mark.parametrize("language", ["en", "zh-CN"])
def test_brand_status_labels(page, store, language):
    labels = {
        "queued": ("Queued", "排队中"), "running": ("Running", "执行中"),
        "waiting": ("Waiting for your reply", "等你回复"),
        "awaiting_children": ("Waiting for subagents", "等待子助手"),
        "completed": ("Completed", "已完成"), "failed": ("Failed", "执行失败"),
    }
    threads = {}
    for status in labels:
        task = enqueue(store, "Sample " + status)
        threads[status] = task["thread_id"]
        with store.connection(True) as db:
            db.execute("UPDATE tasks SET status=? WHERE id=?", (status, task["id"]))
    login(page, "router")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option(language)
    expect(page.locator("html")).to_have_attribute("lang", language)
    for route, scope in [("router", ".timeline .task-card"), ("tasks", "[data-task-row]")]:
        page.goto("/#" + route)
        for status, names in labels.items():
            badge = page.locator(f"{scope} .pill.{status}")
            expect(badge).to_have_text(names[language == "zh-CN"])
            assert contrast(badge) >= 4.5, status
    for status, thread in threads.items():
        page.goto("/#thread/" + thread)
        expect(page.locator("[data-thread-status]")).to_have_text(labels[status][language == "zh-CN"])


def test_brand_language_switch_keeps_thread_and_draft(page, store):
    thread = enqueue(store, "Plan the trip")["thread_id"]
    login(page, "thread/" + thread)
    page.locator("#calls summary").first.click()
    page.locator("#composer").fill("Keep my draft")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
    expect(page.locator("#composer")).to_have_value("Keep my draft")
    expect(page.locator("#calls")).to_have_attribute("open", "")
    assert page.url.endswith("#thread/" + thread)
    check_brand(page)


def test_brand_blue_and_green_roles(page, store):
    enqueue(store, "Review today's tasks")
    page.goto("/")
    expect(page.locator("#login-submit")).to_have_css("background-color", "rgb(4, 115, 234)")
    assert "rgb(0, 166, 71)" in page.locator(".login").evaluate("el => getComputedStyle(el).backgroundImage")
    login(page, "router")
    expect(page.locator("#router-link")).to_have_css("color", "rgb(27, 102, 0)")
    hero = page.locator(".router .hero")
    expect(hero).to_be_visible()
    gradient = hero.evaluate("el => getComputedStyle(el).backgroundImage")
    assert "rgb(200, 226, 255)" in gradient and "rgb(214, 255, 199)" in gradient


def test_wheel_drop_selects_file_until_explicit_upload(page):
    uploads = []
    def plugins(route):
        if route.request.method == "POST":
            uploads.append((urlsplit(route.request.url).query, route.request.post_data_buffer))
        route.fulfill(json={"releases": []})
    page.route("**/api/plugins**", plugins)
    login(page, "plugins")
    zone = page.locator("#wheel-drop")
    expect(zone).to_be_visible(timeout=2000)
    input_file = zone.locator("input[type=file]")
    input_file.focus()
    with page.expect_file_chooser() as keyboard_picker:
        page.keyboard.press("Enter")
    keyboard_picker.value.set_files({"name": "first.whl", "mimeType": "", "buffer": b"first"})
    expect(zone).to_contain_text("first.whl")
    multiple = page.evaluate_handle("""() => { const data = new DataTransfer();
        for (const n of ['one.whl', 'two.whl']) data.items.add(new File(['x'], n)); return data; }""")
    zone.dispatch_event("drop", {"dataTransfer": multiple})
    expect(page.locator("#wheel-message")).to_have_text("Select one .whl file.")
    expect(page.locator("#upload-wheel button[type=submit]")).to_be_disabled()
    transfer = page.evaluate_handle("""() => { const data = new DataTransfer();
        data.items.add(new File(['sample wheel'], 'example.whl')); return data; }""")
    zone.dispatch_event("dragover", {"dataTransfer": transfer})
    expect(zone).to_have_attribute("data-dragging", "true")
    zone.dispatch_event("drop", {"dataTransfer": transfer})
    expect(zone).to_contain_text("example.whl")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(zone).to_contain_text("example.whl")
    assert uploads == []
    page.locator("#upload-wheel button[type=submit]").click()
    expect(zone).not_to_contain_text("example.whl")
    assert uploads == [("filename=example.whl", b"sample wheel")]
    with page.expect_file_chooser() as picker:
        zone.click()
    picker.value.set_files({"name": "invalid.txt", "mimeType": "text/plain", "buffer": b"x"})
    expect(page.locator("#wheel-message")).to_contain_text(".whl")
    expect(page.locator("#upload-wheel button[type=submit]")).to_be_disabled()

def test_phone_menu_and_thread_disclosures(page, store):
    page.set_viewport_size({"width": 360, "height": 740})
    enqueue(store, "Phone task")
    login(page, "router")
    menu = page.get_by_role("button", name="Menu", exact=True)
    panels = page.get_by_role("button", name="Task threads", exact=True)
    composer = page.locator("#composer")
    composer.fill("Phone draft")
    expect(page.locator("#router-link")).to_be_hidden()
    expect(page.locator(".inspector")).to_be_hidden()
    expect(page.locator(".hero h1")).to_have_css("font-size", "18px")
    panels.click()
    tree = page.locator("#conversation-tree")
    tree.locator("summary").click()
    menu.click()
    expect(menu).to_have_attribute("aria-expanded", "true")
    expect(page.locator(".inspector")).to_be_hidden()
    expect(page.locator(".recent")).to_have_text("Phone task")
    page.keyboard.press("Escape")
    expect(menu).to_be_focused()
    panels.press("Enter")
    expect(tree.locator("a")).to_be_visible()
    page.keyboard.press("Escape")
    expect(panels).to_be_focused()
    expect(composer).to_have_value("Phone draft")
    menu.click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.get_by_role("button", name="菜单", exact=True)).to_have_attribute("aria-expanded", "false")
    expect(page.get_by_role("button", name="任务线程", exact=True)).to_be_visible()
    expect(composer).to_have_value("Phone draft")
    page.locator("#mobile-menu").click()
    page.locator(".recent").click()
    expect(page.locator("#thread-agent")).to_be_visible()
    expect(page.locator("#thread-members")).to_be_hidden()
    expect(page.locator("#mobile-menu")).to_have_attribute("aria-expanded", "false")
    expect(composer).to_be_in_viewport(ratio=1)


@pytest.mark.parametrize("width", [390, 1280])
def test_thread_send_has_clearance_from_focused_input(page, store, width):
    page.set_viewport_size({"width": width, "height": 844})
    thread = enqueue(store, "Reply to the city question")["thread_id"]
    store.finish(store.claim(), "waiting", "Which city?")
    login(page, "thread/" + thread)
    field = page.locator("#composer")
    field.fill("Kuala Lumpur")
    field.press("Shift+Enter")
    field.press("A")
    expect(field).to_be_focused()
    clearance = field.evaluate("""el => {
        const style = getComputedStyle(el);
        const outline = parseFloat(style.outlineWidth) + parseFloat(style.outlineOffset);
        return document.querySelector('#send').getBoundingClientRect().top
          - el.getBoundingClientRect().bottom - outline;
    }""")
    assert clearance >= 4
    expect(page.locator("#send")).to_be_in_viewport(ratio=1)
    if folder := os.environ.get("AGENTOS_BRAND_SCREENSHOTS"):
        page.locator("#compose").screenshot(path=Path(folder) / f"focused-reply-{width}.png")
    page.locator("#send").click()
    expect(page.locator("#messages .user").last).to_contain_text("Kuala Lumpur")


@pytest.mark.parametrize("width,height,view", [
    (390, 844, "router"), (375, 667, "router"), (850, 844, "router"),
    (375, 667, "thread"),
])
def test_narrow_tree_links_with_expanded_task_index(page, store, width, height, view):
    page.set_viewport_size({"width": width, "height": height})
    for number in range(12):
        enqueue(store, f"Review the README and weather report for meeting {number + 1}")
    current = enqueue(store, "Plan the next visit")["thread_id"]
    login(page, view if view == "router" else "thread/" + current)
    if width <= 640:
        page.locator("#mobile-threads").click()
    index = page.locator("#thread-index")
    if view == "thread":
        index.locator("summary").click()
    tree = page.locator("#conversation-tree")
    tree.locator("summary").click()
    links = tree.locator("a")
    expect(links.first).to_be_in_viewport(ratio=1)
    expect(page.locator("#composer")).to_be_in_viewport(ratio=1)
    expect(index).to_have_attribute("open", "")
    if view == "router" and width == 390 and (folder := os.environ.get("AGENTOS_BRAND_SCREENSHOTS")):
        page.screenshot(path=Path(folder) / "expanded-conversation-tree-390.png")
    tree.evaluate("el => { el.scrollTop = el.scrollHeight; }")
    expect(links.last).to_be_in_viewport(ratio=1)
    expect(tree.locator("summary")).to_be_in_viewport(ratio=1)
    destination = links.last.get_attribute("href")
    links.last.click()
    expect(page).to_have_url(page.url.split("#")[0] + destination)
    expect(page.locator("#thread-agent")).to_be_visible()


@pytest.mark.parametrize("tree_open", [False, True])
def test_scrolled_cards_stay_below_task_heading(page, store, tree_open):
    page.set_viewport_size({"width": 400, "height": 800})
    for number in range(4):
        enqueue(store, f"Weather report for meeting {number + 1}")
    login(page, "router")
    page.locator("#mobile-threads").click()
    if tree_open:
        page.locator("#conversation-tree summary").click()

    index = page.locator("#thread-index")
    index.evaluate("""panel => {
        const card = panel.querySelector('.task-card');
        panel.scrollTop += card.getBoundingClientRect().top - panel.getBoundingClientRect().top;
    }""")
    heading = index.locator("summary")
    expect(heading).to_be_in_viewport(ratio=1)
    assert heading.evaluate("""el => {
        const rect = el.getBoundingClientRect();
        return [0.1, 0.5, 0.95].every(fraction =>
            el.contains(document.elementFromPoint(rect.left + rect.width * fraction,
                                                  rect.top + rect.height / 2)));
    }""")
    if not tree_open and (folder := os.environ.get("AGENTOS_BRAND_SCREENSHOTS")):
        page.screenshot(path=Path(folder) / "scrolled-task-heading-400.png",
                        clip={"x": 0, "y": 0, "width": 400, "height": 230})
    heading.click()
    expect(index.locator(".task-card").first).to_be_hidden()
    expect(page.locator(".view.router #composer")).to_be_in_viewport()


@pytest.mark.parametrize("width,language", [(390, "en"), (1440, "zh-CN")])
def test_task_panel_empty_state(page, store, width, language):
    page.set_viewport_size({"width": width, "height": 844})
    page.goto("/")
    page.locator("#locale").select_option(language)
    login(page, "router")
    if width == 390:
        page.locator("#mobile-threads").click()
    index = page.locator("#thread-index")
    empty = index.locator(".thread-empty")
    expect(empty).to_have_text("No tasks yet." if language == "en" else "暂无任务。")
    expect(empty.locator("svg")).to_have_attribute("aria-hidden", "true")
    expect(empty).to_have_css("border-top-width", "1px")

    enqueue(store, "Review the README")
    page.reload()
    if width == 390:
        page.locator("#mobile-threads").click()
    expect(index.locator(".task-card")).to_have_count(1)
    expect(empty).to_have_count(0)
    for status, label in [
        ("waiting", "No tasks are waiting for your reply." if language == "en" else "暂无等待你回复的任务。"),
        ("completed", "No completed tasks yet." if language == "en" else "暂无已完成的任务。"),
    ]:
        index.locator(f'[data-filter="{status}"]').click()
        expect(empty).to_have_text(label)
        expect(empty).to_be_in_viewport(ratio=1)
        if status == "waiting" and width == 390 and (folder := os.environ.get("AGENTOS_BRAND_SCREENSHOTS")):
            index.screenshot(path=Path(folder) / "empty-task-filter-390.png")
    index.locator('[data-filter="all"]').click()
    expect(empty).to_have_count(0)
    expect(index.locator(".task-card")).to_contain_text("Review the README")


def test_router_mention_keyboard_selection(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    base_agent = store.agents(owner)[0]
    for name in ["Travel One", "Travel Two", "Travel Three"]:
        store.save_agent(owner, base_agent | {"name": name}, None)
    login(page, "router")
    composer = page.locator("#composer")
    composer.fill("Ask @Travel")
    menu = page.locator("#suggestions")
    options = menu.get_by_role("button")
    expect(options).to_have_count(3)
    composer.press("ArrowDown")
    expect(options.nth(0)).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(options.nth(1)).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(options.nth(0)).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(composer).to_be_focused()
    expect(composer).to_have_value("Ask @Travel")
    composer.press("End")
    page.keyboard.insert_text(" ")
    composer.press("Backspace")
    composer.press("ArrowUp")
    expect(options.last).to_be_focused()
    page.keyboard.press("ArrowDown")
    expect(options.first).to_be_focused()
    target = options.first.get_attribute("data-mention")
    page.keyboard.press("Enter")
    expect(composer).to_be_focused()
    expect(composer).to_have_value("Ask @Travel One ")
    expect(menu).to_be_hidden()
    expect(page.locator(".timeline .task-card")).to_have_count(0)
    page.keyboard.insert_text("about Shanghai")
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/tasks")) as sent:
        composer.press("Enter")
    assert sent.value.post_data_json["agent_id"] == target


def test_thread_timeline_promotes_updated_conversation(page, store):
    old = enqueue(store, "First task")
    run = store.claim()
    store.finish(run, "completed", "Original reply")
    enqueue(store, "Second task")
    login(page, "router")
    card = page.locator(".timeline .task-card").filter(has_text="First task")
    published = card.locator("time")
    expect(published).to_be_visible()
    original = published.get_attribute("datetime")
    tree = page.locator("#conversation-tree")
    tree.locator("summary").click()
    threads = tree.locator("a")
    expect(threads.first).to_contain_text("Second task")
    activity = threads.last.locator("time").get_attribute("datetime")
    store.enqueue({"ws": "workspace", "id": "owner"}, "Another question", "follow-up", thread=old["thread_id"])
    expect(threads.first).to_contain_text("First task")
    assert threads.first.locator("time").get_attribute("datetime") > activity
    expect(published).to_have_attribute("datetime", original)
    expect(page.locator(".timeline .task-card").first).to_contain_text("First task")
    page.reload()
    page.locator("#conversation-tree summary").click()
    expect(threads.first).to_contain_text("First task")
    threads.first.click()
    expect(page).to_have_url(page.url.split("#")[0] + "#thread/" + old["thread_id"])
    stamps = page.locator("#messages article time")
    expect(stamps).to_have_count(3)
    originals = stamps.evaluate_all("items => items.map(time => time.dateTime)")
    assert all(originals) and originals == sorted(originals)
    page.reload()
    expect(stamps).to_have_count(3)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(stamps.first).to_have_attribute("aria-label", re.compile("发送时间"))
    assert stamps.evaluate_all("items => items.map(time => time.dateTime)") == originals


@pytest.mark.usefixtures("demo_tools")
def test_mention_rows_show_agent_identity_and_model(page, store):
    page.set_viewport_size({"width": 390, "height": 844})
    owner = {"id": "owner", "ws": "workspace"}
    base_agent = store.agents(owner)[0]
    name = "旅行 " + "Long Agent Name " * 5 + "X"
    store.save_agent(owner, base_agent | {"name": name, "tools": ["weather", "github_readme"]}, None)
    login(page, "router")
    page.locator("#composer").fill("@")
    candidates = page.locator("#suggestions")
    option = candidates.get_by_role("button", name=name, exact=True)
    expect(option).to_be_visible()
    expect(option.locator('.agent-identity')).to_have_text("旅")
    expect(candidates.get_by_role("button", name="General Agent", exact=True).locator(".agent-identity")).to_have_text("G")
    expect(option.locator("b")).to_have_text(name)
    expect(option.locator("small")).to_have_text(base_agent["effective_model"])
    assert candidates.evaluate("el => el.getBoundingClientRect().right <= innerWidth")
    if folder := os.environ.get("AGENTOS_BRAND_SCREENSHOTS"):
        candidates.screenshot(path=Path(folder) / "agent-mentions-390.png")
    option.click()
    expect(page.locator("#composer")).to_have_value("@" + name + " ")


def test_skill_preview_publish_and_choose_bound_release(page, store):
    from test_skills import package

    page.set_viewport_size({"width": 1280, "height": 720})
    login(page, "skills")
    picker = page.locator("#skill-zip")
    picker.set_input_files({"name":"demo.zip","mimeType":"application/zip","buffer":package(extra="__MACOSX/demo-brief/._SKILL.md")})
    page.get_by_role("button", name="Preview skill").click()
    expect(page.locator("#skill-preview")).to_contain_text("Prepare demo closings")
    page.locator("#skill-preview summary").filter(has_text="references/closing.txt").click()
    expect(page.locator("#skill-preview")).to_contain_text("First edition closing.")
    page.get_by_role("button", name="Publish skill").click()
    expect(page.locator("#skill-releases")).to_contain_text("demo-brief v1")
    page.goto("/#new")
    page.get_by_label("demo-brief", exact=True).check()
    page.locator("[name=name]").fill("Skill Writer")
    page.locator("[name=instructions]").fill("Follow selected skills.")
    page.locator("#save-agent").click()
    expect(page.locator(".view")).to_contain_text("demo-brief v1")
    agent_url = page.url
    page.goto("/#skills")
    picker.set_input_files({"name":"v2.zip","mimeType":"application/zip","buffer":package("Second edition closing.")})
    page.get_by_role("button",name="Preview skill").click()
    page.get_by_role("button",name="Publish skill").click()
    expect(page.locator("#skill-releases")).to_contain_text("demo-brief v2")
    page.goto(agent_url.replace("#agent/", "#edit/"))
    version = page.locator(".skill-choice select")
    expect(version.locator("option:checked")).to_have_text("v1")
    version.select_option(label="v2")
    page.locator("#save-agent").click()
    expect(page.locator(".view")).to_contain_text("demo-brief v2")
    page.goto("/#skills")
    picker.set_input_files({"name":"bad.zip","mimeType":"application/zip","buffer":package(extra="code.py")})
    page.get_by_role("button", name="Preview skill").click()
    expect(page.locator("#notice")).to_contain_text("Only non-executable Markdown")
    expect(page.get_by_role("button", name="Publish skill")).to_have_count(0)
    page.locator("#account-toggle").click(timeout=3000)
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#skill-upload [role=alert]")).to_contain_text("无执行权限")


def test_invited_member_views_live_pr_and_approves_in_thread(browser, base, store, monkeypatch):
    from cryptography.fernet import Fernet

    from agentos import mcp_connections as mcp
    from agentos.pr_tracking import GitHubPoller, save_sync_token, track

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store.add_member("teammate","test-only")
    store.add_member("outsider","test-only")
    owner={"id":"owner","ws":"workspace"}
    with store.connection(True) as db:
        db.execute("INSERT INTO mcp_servers VALUES(?,?,?,?,?,?,?,?,?)", ("local","workspace","GitHub Demo","http://127.0.0.1:5190/oauth","oauth",1,"client",None,"http://localhost/api/mcp/callback"))
    mcp.replace_catalog(store,"local",[{"name":"read_pr","inputSchema":{"type":"object"}}])
    reader=store.save_agent(owner,{"name":"PR Reader","instructions":"Read PRs","model":"","tools":[mcp.catalog(store,"workspace")[0]["id"]]})
    thread=store.enqueue(owner,"Track this PR","root",agent=reader["id"])["thread_id"]
    run=store.claim()
    save_sync_token(store,owner,"fixture-only")
    track(store,run,"https://github.com/demo/billing/pull/17")
    store.finish(run,"completed","Summary from owner")
    store.invite(owner,thread,"teammate")
    page=browser.new_page(base_url=base)
    login(page,"thread/"+thread,"teammate")
    page.get_by_role("button",name="View conversation only").click()
    expect(page.locator("#messages")).to_contain_text("Summary from owner")
    expect(page.locator("#composer")).to_be_enabled()
    import httpx
    with httpx.Client() as unused:
        poller=GitHubPoller(store,unused)
        claimed=poller.claim()
        poller.finish(claimed,[("issues:1:initial","sam: @Agent review the change\nhttps://github.com/demo/billing/pull/17#issuecomment-1")],None,0,True)
    expect(page.locator("article.external .message-sender")).to_have_text("sam")
    expect(page.locator("article.external.github-comment .message-source")).to_have_text("GitHub comment")
    expect(page.get_by_role("link", name="View comment")).to_have_attribute("href", re.compile("#issuecomment-1$"))
    expect(page.locator(".review-actions button svg")).to_have_count(3)
    expect(page.locator("article.external .message-body")).to_contain_text("@Agent review the change")
    expect(page.locator("article.external")).to_contain_text("demo/billing #17")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.get_by_role("button",name="忽略",exact=True)).to_be_visible()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    page.get_by_role("button",name="Approve review in thread").click()
    expect(page.locator("article.external")).to_contain_text("teammate")
    assert store.claim()["author"]==store.login("teammate","test-only",None)[1]["id"]
    with httpx.Client() as client:
        poller = GitHubPoller(store, client)
        with store.connection(True) as db:
            db.execute("UPDATE pr_tracks SET next_due=0")
        poller.finish(poller.claim(), [("issues:2:new", "pat: Looks good.\nhttps://github.com/demo/billing/pull/17#issuecomment-2")], None, 0, True)
    comment = page.locator(".github-comment").filter(has_text="Looks good.")
    comment.get_by_role("button", name="Request agent review").click()
    expect(comment.get_by_role("button", name="Approve review in thread")).to_be_visible()
    comment.get_by_role("button", name="Ignore").click()
    expect(comment).to_contain_text("Ignored")
    assert store.claim() is None
    page.reload()
    expect(page.get_by_role("button",name="View conversation only")).to_have_count(0)
    outsider=browser.new_page(base_url=base)
    login(outsider,"thread/"+thread,"outsider")
    expect(outsider.locator("#composer")).to_have_count(0)
    expect(outsider.get_by_text("Summary from owner")).to_have_count(0)


def test_pr_thread_reload_with_previous_review_module_in_browser_cache(page, store):
    task = enqueue(store, "Track the PR")
    run = store.claim()
    with store.connection(True) as db:
        db.execute("INSERT INTO messages(task,run,role,text) VALUES (?,?,'external',?)",
                   (run["task"], run["id"], "Update from GitHub"))
    store.finish(run, "completed", "Summary ready")

    # The previous module at this URL expected the complete thread as its first argument.
    page.route(re.compile(r"/assets/mcp\.js$"), lambda route: route.fulfill(
        content_type="text/javascript",
        body="""
        export function connectionPage() { return ""; }
        export function threadConnections() { return ""; }
        export function trackingCards() { return ""; }
        export function reviewCard(thread, message) {
          return thread.pr_actions?.find(action => action.message === message.seq) || "";
        }
        """,
    ))
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    page.goto("/#thread/" + task["thread_id"])
    page.reload()
    expect(page.locator("#messages .sync-event")).to_contain_text("Update from GitHub")
    expect(page.locator("#notice")).to_be_hidden()


def assert_plain_action(control):
    expect(control.locator("svg")).to_have_count(0)
    expect(control).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(control).to_have_css("border-top-style", "none")


@pytest.mark.parametrize("width", [390, 1280])
def test_thread_reply_preview_and_sender(page, store, width):
    page.set_viewport_size({"width": width, "height": 844})
    task = enqueue(store, "Outline the review")
    owner = {"id": "owner", "ws": "workspace"}
    run = store.claim()
    with store.connection(True) as db:
        db.execute("INSERT INTO messages(task,run,role,text) VALUES (?,?,'external',?)",
                   (run["task"], run["id"], "docs: update the guide · " + "a" * 40 + "\nhttps://github.com/demo/billing/pull/17"))
    store.finish(run, "completed", "First line\nSecond line\nThird line\nFourth line\nLast line")
    login(page, "thread/" + task["thread_id"])
    expect(page.locator("article.user .message-sender")).to_have_text("owner")
    expect(page.locator("article.sync-event .message-sender")).to_have_text("PR update")
    expect(page.locator(".sync-event .message-source")).to_have_text("GitHub sync")
    expect(page.locator(".sync-event code")).to_have_text("aaaaaaa")
    expect(page.get_by_role("link", name="View pull request")).to_have_attribute("href", "https://github.com/demo/billing/pull/17")
    reply = page.locator("article.assistant").first
    expect(reply.locator(".message-sender")).to_have_text("General Agent")
    jump = page.locator("#jump-log")
    assert_plain_action(jump)
    jump.press("Enter")
    expect(page.locator("#execution-log > summary")).to_be_focused()
    expect(page.locator("#execution-log")).to_have_attribute("open", "")
    page.locator("#execution-log > summary").press("Enter")
    expect(page.locator("#execution-log")).not_to_have_attribute("open", "")
    assert_plain_action(reply.locator(".reply-disclosure"))
    more = reply.get_by_role("button", name="Show more")
    expect(reply.get_by_role("button", name="Show less")).to_have_attribute("aria-expanded", "true")
    reply.get_by_role("button", name="Show less").click()
    expect(more).to_have_attribute("aria-expanded", "false")
    if folder := os.environ.get("AGENTOS_UI_SCREENSHOTS"):
        page.locator("#messages").screenshot(path=Path(folder) / f"reply-disclosure-{width}.png")
    body = reply.locator(".message-body")
    assert body.evaluate("el => Math.abs(el.clientHeight - 3 * parseFloat(getComputedStyle(el).lineHeight)) < 2")
    more.focus()
    more.press("Enter")
    expect(reply.get_by_role("button", name="Show less")).to_have_attribute("aria-expanded","true")
    assert body.evaluate("el => el.scrollHeight === el.clientHeight")
    store.enqueue(owner, "Explain the next step", "long-second", thread=task["thread_id"])
    store.finish(store.claim(), "completed", "A wrapped sentence with no explicit newline. " * 20)
    second = page.locator("article.assistant").nth(1)
    expect(second.get_by_role("button", name="Show less")).to_have_attribute("aria-expanded", "true")
    expect(reply.get_by_role("button", name="Show less")).to_have_attribute("aria-expanded", "true")
    store.enqueue(owner, "Acknowledge", "ack", thread=task["thread_id"])
    store.finish(store.claim(), "completed", "Done.")
    expect(page.locator("article.assistant").last).to_contain_text("Done.")
    expect(page.locator("article.assistant").last.get_by_role("button")).to_have_count(0)
    expect(second.get_by_role("button", name="Show more")).to_have_attribute("aria-expanded", "false")
    expect(reply.get_by_role("button", name="Show less")).to_be_visible()
    if width == 390:
        page.locator("#mobile-menu").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("article.external .message-sender")).to_have_text("PR 更新")
    reply.get_by_role("button", name="收起").click()
    expect(reply.get_by_role("button", name="展开全文")).to_have_attribute("aria-expanded", "false")


def test_model_connection_editor(page, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    login(page, "models")
    form = page.locator(".model-connection").first
    form.locator("[name=name]").fill("Local Qwen")
    form.locator("[name=base_url]").fill("http://localhost:9000/v1")
    form.locator("[name=model]").fill("qa-qwen")
    form.locator("[name=api_key]").fill("qa-disposable")
    form.get_by_text("Pricing (optional)", exact=False).click()
    form.locator("[name=input_rate]").fill("1.4")
    form.locator("[name=cached_rate]").fill("0")
    form.locator("[name=default]").check()
    form.get_by_role("button").click()
    page.locator(".model-card summary").filter(has_text="Local Qwen").first.click()
    expect(page.locator(".model-connection").first.locator("[name=api_key]")).to_have_value("")
    form.get_by_text("Pricing (optional)", exact=False).click()
    expect(form.locator("[name=input_rate]")).to_have_value("1.4")
    expect(form.locator("[name=cached_rate]")).to_have_value("0")
    expect(form.locator("[name=output_rate]")).to_have_value("")
    expect(page.get_by_text("API key configured", exact=False)).to_be_visible()
    # Exercise a newer editor with the deployed API's original definition schema.
    policy_fields = {"fallback_model_connection", "history_budget_fraction"}

    def original_definitions(route):
        response = route.fetch()
        route.fulfill(response=response, json=[
            {key: value for key, value in agent.items() if key not in policy_fields}
            for agent in response.json()
        ])

    def save_definition(route):
        if route.request.method == "PUT" and policy_fields.intersection(route.request.post_data_json):
            route.fulfill(status=422, json={"error": "invalid_input"})
        else:
            route.continue_()

    page.route("**/api/agents", original_definitions)
    page.route("**/api/agents/general", save_definition)
    page.goto("/#edit/general")
    choice = page.locator("[name=model_connection]")
    choice.select_option(label="Local Qwen · qa-qwen")
    page.locator("#save-agent").click()
    expect(page.locator("#start-agent")).to_be_visible()
    page.goto("/#edit/general")
    expect(choice.locator("option:checked")).to_have_text("Local Qwen · qa-qwen")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
    expect(choice.locator("option:checked")).to_have_text("Local Qwen · qa-qwen")
    choice.select_option("")
    page.locator("#save-agent").click()
    expect(page.locator("#start-agent")).to_be_visible()
    page.goto("/#edit/general")
    expect(choice.locator("option:checked")).to_contain_text("工作区默认")


def test_cache_receipts_in_thread_and_workspace(page, store):
    task = enqueue(store, "Inspect cache coverage")
    run = store.claim()
    store.model_call(run, "known", "sample", 120, 10, 0)
    store.model_call(run, "unknown", "sample", 80, 5)
    store.finish(run, "completed", "Done")
    login(page, "thread/" + task["thread_id"])
    for view in ("thread/" + task["thread_id"], "tasks"):
        page.goto("/#" + view)
        metrics = page.locator(".metrics").first
        expect(metrics.get_by_text("Cache-hit input tokens").locator("..")).to_contain_text("0")
        expect(metrics.get_by_text("Cache-miss input tokens").locator("..")).to_contain_text("120")
        row = page.get_by_role("row").filter(has=page.get_by_role("cell", name="sample", exact=True))
        expect(row.locator("td").last).to_have_text("—")
        expect(metrics).not_to_contain_text("Partially reported")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.get_by_role("columnheader", name="缓存命中输入 token")).to_be_visible()
    expect(page.locator(".view")).not_to_contain_text("部分上报")


def test_thread_shows_why_parent_kept_the_assignment(page, store):
    thread = enqueue(store, "Review the fixture change")["thread_id"]
    run = store.claim()
    store.trace(run, "delegation_declined", {"reason": "delegation_parent_file"})
    store.finish(run, "completed", "Reviewed the saved material.")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    log.locator("summary").first.click()
    expect(log).to_contain_text("Work retained by parent")
    expect(log).to_contain_text("The saved file belongs to the parent thread")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(log).to_contain_text("原助手继续处理")
    expect(log).to_contain_text("子助手无法读取父会话的文件")


def test_harness_limits_and_recovery_are_localized(page, store):
    thread = enqueue(store, "Compare the saved material")["thread_id"]
    run = store.claim()
    store.trace(run, "batch_input_budget", {"input_tokens": 750, "input_limit": 750})
    store.trace(run, "compaction_degraded", {"error": "compaction_input_budget"})
    store.trace(run, "model_cooldown", {"stage": "verification"})
    store.trace(run, "review_synthesis", {"reason": "synthesis_retry"})
    store.trace(run, "review_summary_failed", {"error": "mcp_request_timeout"})
    store.trace(run, "review_summary_failed", {"error": "synthesis_unavailable"})
    store.finish(run, "failed", "synthesis_unavailable")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    log.locator("summary").first.click()
    for text in ("Shared input budget reached", "Model paused after quota exhaustion",
                 "Too little input budget for the summary and next turn",
                 "Summarize saved results", "MCP request timed out", "No saved results available"):
        expect(log).to_contain_text(text)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    for text in ("达到共享输入预算", "模型额度耗尽，已暂停调用", "重新汇总已保存的结果",
                 "剩余输入预算不足以同时完成压缩和下一轮取证",
                 "MCP 请求超时", "没有可用于汇总的已保存结果"):
        expect(log).to_contain_text(text)


def test_review_budget_and_summary_failure_are_visible(page, store):
    thread = enqueue(store, "Review the fixture")["thread_id"]
    run = store.claim()
    store.trace(run, "review_synthesis", {
        "reason": "review_input_budget", "input_tokens": 3_000_010, "input_limit": 3_000_000,
    })
    store.trace(run, "review_summary_failed", {"error": "model_http_429"})
    store.finish(run, "failed", "model_http_429")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    log.locator("summary").first.click()
    expect(log).to_contain_text("Run input budget reached")
    expect(log).to_contain_text("3,000,010 / 3,000,000")
    expect(log).to_contain_text("Review summary failed")
    expect(log).to_contain_text("model_http_429")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(log).to_contain_text("达到本轮输入预算")
    expect(log).to_contain_text("审查汇总失败")


@pytest.mark.parametrize("width", [1440, 768, 375])
def test_refined_controls_and_activity(page, store, width, monkeypatch):
    from cryptography.fernet import Fernet

    from agentos.pr_tracking import save_sync_token

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    page.set_viewport_size({"width": width, "height": 900})
    owner = {"id": "owner", "ws": "workspace"}
    store.save_agent(owner, store.agents(owner)[0] | {"name": "Code Assistant"}, None)
    save_sync_token(store, owner, "fixture-only")
    task = enqueue(store, "Compare stock and delivery")
    run = store.claim()
    store.model_call(run, "sample-response", "Inventory model", 16384, 843, 9550)
    login(page, "agents")
    agent = page.locator("[data-agent-card=general]")
    expect(agent.locator(".agent-identity")).to_have_text("G")
    expect(agent.locator(".progress-dots i")).to_have_count(3)
    expect(page.locator(".agent-card").filter(has_text="Code Assistant").locator(".progress-dots")).to_have_count(0)
    assert contrast(agent.locator(".agent-identity")) >= 4.5
    avatar_color = agent.locator(".agent-identity").evaluate("el => getComputedStyle(el).backgroundColor")
    create = page.locator("#new-agent")
    assert create.bounding_box()["height"] == (44 if width == 375 else 32)
    expect(create.locator("svg")).to_have_count(1)
    assert contrast(create) >= 4.5
    expect(create).to_have_css("background-color", "rgb(4, 115, 234)")
    if folder := os.environ.get("AGENTOS_UI_SCREENSHOTS"):
        page.screenshot(path=Path(folder) / f"agents-{width}.png")
    page.goto("/#tasks")
    expect(page.locator("[data-task-row] .progress-dots i")).to_have_count(3)
    expect(page.locator("#task-filter")).to_have_css("appearance", "none")
    page.goto("/#thread/" + task["thread_id"])
    expect(page.locator("#messages .run-progress")).to_be_visible()
    expect(page.locator("#compose .progress-dots i")).to_have_count(3)
    if folder:
        page.screenshot(path=Path(folder) / f"thread-{width}.png")
    page.emulate_media(reduced_motion="reduce")
    expect(page.locator("#compose .progress-dots i").first).to_have_css("animation-name", "none")
    store.finish(run, "completed", "Delivery arrives Monday.")
    expect(page.locator("#messages .assistant")).to_contain_text("Delivery arrives Monday.")
    expect(page.locator(".progress-dots")).to_have_count(0)
    expect(page.locator("#messages .assistant .agent-identity")).to_have_css("background-color", avatar_color)
    expect(page.locator(".metrics .usage-cost")).to_contain_text("Estimated cost")
    if folder:
        page.locator(".metrics").screenshot(path=Path(folder) / f"usage-{width}.png")
    page.goto("/#router")
    page.locator("#composer").fill("@")
    row = page.locator("[data-mention=general]")
    expect(row.locator(".agent-identity")).to_have_css("background-color", avatar_color)
    expect(row.locator("small")).not_to_be_empty()
    page.locator("#composer").press("ArrowDown")
    expect(row).to_be_focused()
    expect(row.locator(".mention-tick")).to_be_visible()
    if folder:
        page.screenshot(path=Path(folder) / f"mention-{width}.png")
    page.keyboard.press("Escape")
    if width == 375:
        page.locator("#mobile-menu").click()
    page.locator("#account-toggle").click()
    account = page.locator(".account aside")
    expect(account.locator("#sync-settings")).to_have_count(0)
    expect(account.locator("#logout svg")).to_have_count(1)
    if folder:
        page.screenshot(path=Path(folder) / f"account-{width}.png")
    account.get_by_role("link", name="Connections").click()
    page.locator("[data-sync-settings]").click()
    dialog = page.locator("#sync-dialog")
    expect(dialog.locator(".connection-state.connected")).to_be_visible()
    assert contrast(dialog.locator("[data-disconnect]")) >= 4.5
    assert dialog.locator("[data-disconnect]").bounding_box()["x"] < dialog.locator(".primary-action").bounding_box()["x"]
    expect(dialog.locator("[data-close] svg")).to_be_visible()
    assert contrast(dialog.locator("[data-close]"), "borderTopColor") >= 3
    assert contrast(dialog.locator(".primary-action")) >= 4.5
    if folder:
        page.screenshot(path=Path(folder) / f"polling-{width}.png")
    page.keyboard.press("Escape")
    expect(page.locator("[data-sync-settings]")).to_be_focused()
    page.locator("[data-sync-settings]").click()
    dialog.locator("[data-close]").focus()
    page.keyboard.press("Enter")
    expect(page.locator("[data-sync-settings]")).to_be_focused()

    for name, model, default in [
        ("Local workspace", "local / workspace-chat", True),
        ("Cloud assistant", "hosted / general-instruct", False),
    ]:
        response = page.request.post("/api/model-connections", headers={"X-Workspace-Request": "1"}, data={
            "name": name, "model": model, "base_url": "https://fixture.example/v1",
            "default": default, "input_rate": 1.5,
        })
        assert response.ok
    page.goto("/#models")
    summaries = page.locator("details.model-card > summary")
    expect(summaries.filter(has_text="Local workspace").locator(".model-default")).to_be_visible()
    expect(summaries.filter(has_text="Cloud assistant")).to_contain_text("hosted / general-instruct")
    assert not page.evaluate("document.body.scrollWidth > innerWidth")
    if folder:
        page.screenshot(path=Path(folder) / f"models-{width}.png")
    summaries.filter(has_text="Cloud assistant").press("Enter")
    editor = page.locator(".model-card[open] form").first
    editor.get_by_text("Pricing (optional)").click()
    expect(editor.locator("[name=input_rate]")).to_have_value("1.5")


def test_conductor_display_name_and_existing_route(page, store):
    task = enqueue(store, "Router controls test")
    login(page, "router")
    for language, name in [("en", "Conductor"), ("zh-CN", "协调助手")]:
        if language != "en":
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option(language)
        expect(page.locator("#router-link")).to_have_text(name)
        expect(page.locator(".hero h1")).to_have_text(name)
        expect(page.locator(".router-turn strong").first).to_have_text(name)
        expect(page.locator("#conversation-tree > strong")).to_have_text(name)
        expect(page.locator("#composer")).to_have_attribute("placeholder", re.compile(name))
        page.goto("/#thread/" + task["thread_id"])
        expect(page.locator(".thread-content a[href='#router']").first).to_contain_text(name)
        expect(page.locator(".thread-content h1")).to_have_text("Router controls test")
        page.locator(".thread-content a[href='#router']").first.click()
        expect(page).to_have_url(re.compile("#router$"))


def test_harness_model_settings_round_trip(page):
    """BH-17. Automatic history limits leave model choices and reasoning editable."""
    login(page, "models")
    form = page.locator(".model-connection").first
    form.locator("[name=name]").fill("Beta")
    form.locator("[name=base_url]").fill("https://backup.example/v1")
    form.locator("[name=model]").fill("small")
    form.locator("[name=context_window]").fill("32000")
    form.get_by_role("button").click()
    page.locator(".model-card summary").filter(has_text="Beta").first.click()
    expect(form.locator("[name=context_window]")).to_have_value("32000")
    primary = page.request.post("/api/model-connections", headers={"X-Workspace-Request": "1"}, data={
        "name": "Alpha", "model": "large", "base_url": "https://primary.example/v1",
        "context_window": 128000,
    })
    assert primary.ok
    page.goto("/#agents")
    page.locator("#new-agent").click()
    editor = page.locator("#definition")
    editor.locator("[name=name]").fill("Reader")
    editor.locator("[name=instructions]").fill("Read the document.")
    editor.locator("[name=model_connection]").select_option(primary.json()["id"])
    editor.get_by_text("Model settings").click()
    expect(editor.locator("[name=history_budget_fraction]")).to_have_count(0)
    expect(editor).not_to_contain_text("History budget")
    fallback = editor.locator("[name=fallback_model_connection]")
    [beta] = fallback.select_option(label="Beta · small")
    editor.locator("[name=reasoning_enabled]").check()
    editor.locator("[name=reasoning_effort]").select_option("high")
    with page.expect_request(lambda r: r.url.endswith("/api/agents") and r.method != "GET") as create:
        page.locator("#save-agent").click()
    assert create.value.method == "POST"
    assert "history_budget_fraction" not in create.value.post_data_json
    assert create.value.post_data_json["fallback_model_connection"] == beta
    expect(page.locator("#start-agent")).to_be_visible()
    edit_url = page.url.replace("#agent/", "#edit/")
    page.goto(edit_url)
    expect(editor).to_be_visible()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    editor.get_by_text("模型设置").click()
    expect(editor.locator("[name=history_budget_fraction]")).to_have_count(0)
    expect(editor).not_to_contain_text("历史预算")
    expect(editor.get_by_label("备用模型")).to_have_value(beta)
    expect(editor.locator("[name=reasoning_effort]")).to_have_value("high")
    editor.locator("[name=instructions]").fill("Read the entire document.")
    with page.expect_request("**/api/agents/*") as update:
        page.locator("#save-agent").click()
    assert update.value.method == "PUT"
    body = update.value.post_data_json
    assert "history_budget_fraction" not in body
    assert body["model_connection"] == primary.json()["id"]
    assert body["fallback_model_connection"] == beta and body["reasoning_effort"] == "high"
    expect(page.locator("#start-agent")).to_be_visible()
    agents = page.request.get("/api/agents").json()
    assert all("history_budget_fraction" not in agent for agent in agents)

    # Changing only the fallback must create a new version, even when clearing it.
    page.goto(edit_url)
    editor.get_by_text("模型设置").click()
    expect(fallback).to_have_value(beta)
    fallback.select_option("")
    with page.expect_request("**/api/agents/*") as clear:
        page.locator("#save-agent").click()
    assert clear.value.method == "PUT"
    assert clear.value.post_data_json["fallback_model_connection"] is None
    expect(page.locator("#start-agent")).to_be_visible()
    page.goto(edit_url)
    expect(fallback).to_have_value("")


def test_reasoning_settings_and_bilingual_composer(page, store):
    login(page, "edit/general")
    policy = page.locator("#definition details").filter(has=page.locator("[name=reasoning_enabled]"))
    policy.locator("summary").click()
    expect(policy.locator("[name=fallback_model_connection]")).to_have_value("")
    expect(policy.locator("[name=api_compatibility]")).to_have_value("openai")
    effort = policy.locator("[name=reasoning_effort]")
    expect(effort).to_be_disabled()
    policy.locator("[name=reasoning_enabled]").check()
    effort.select_option("max")
    page.locator("#save-agent").click()
    expect(page.locator("#start-agent")).to_be_visible()
    page.goto("/#edit/general")
    policy.locator("summary").click()
    expect(effort).to_have_value("max")

    thread = enqueue(store, "Check the plan")
    page.goto("/#thread/" + thread["thread_id"])
    selector = page.locator("#reasoning-effort")
    expect(selector).to_have_value("max")
    selector.select_option("low")
    composer = page.locator("#composer")
    composer.fill("Draft for localization")
    for locale, label, option in [("zh-CN", "推理强度", "低"), ("en", "Reasoning effort", "Low")]:
        if not page.locator("#locale").is_visible():
            page.locator("#account-toggle").click()
        page.locator("#locale").select_option(locale)
        expect(selector).to_have_attribute("aria-label", label)
        expect(selector.locator("option[value=low]")).to_have_text(option)
        expect(selector).to_have_value("low")
        expect(composer).to_have_value("Draft for localization")

    page.goto("/#router")
    selector.select_option("high")
    composer.fill("Review the plan")
    with page.expect_request("**/api/tasks") as request:
        composer.press("Enter")
    assert request.value.post_data_json["reasoning_effort"] == "high"


def test_workspace_static_urls_change_with_asset_content(page):
    """A fresh document must not reuse an older cached stylesheet or module."""
    import hashlib

    page.goto("/")
    assets = Path(__file__).resolve().parents[1] / "src/agentos/static"
    urls = page.locator("link[rel=stylesheet],script[type=module]").evaluate_all(
        "nodes => nodes.map(n => n.getAttribute('href') || n.getAttribute('src'))"
    )
    urls.extend(re.findall(r'from "(\./[^"]+)"', (assets / "workspace.js").read_text()))
    for url in urls:
        path = urlsplit(url)
        content = (assets / Path(path.path).name).read_bytes()
        assert path.query == "v=" + hashlib.sha256(content).hexdigest()[:12], url
        response = page.request.get("/assets/" + Path(path.path).name + "?" + path.query)
        assert response.ok and response.body() == content


def test_http_urls_in_conversations_are_clickable_without_altering_text(page, store):
    pr = "https://github.com/demo/project/pull/2?x=1&y=2#discussion"
    ref = "http://example.test/wiki/API_(v2)"
    prompt = f"请看{pr}，然后看 ({ref})."
    task = enqueue(store, prompt)
    run = store.claim()
    with store.connection(True) as db:
        db.execute("INSERT INTO messages(task,run,role,text) VALUES (?,?,'external',?)",
                   (run["task"], run["id"], f"Source {ref}\nhttps://github.com/demo/project/pull/2"))
    store.finish(run, "completed", f"<b>Result</b>: {ref}。 javascript:noop()")
    login(page, "thread/" + task["thread_id"])
    message = page.locator("article.user .message-body")
    expect(message).to_have_text(prompt)
    assert message.get_by_role("link").evaluate_all("links => links.map(a => a.getAttribute('href'))") == [pr, ref]
    result = page.locator("article.assistant .message-body")
    expect(result.get_by_role("link")).to_have_attribute("href", ref)
    expect(result.get_by_role("link")).to_have_attribute("rel", "noopener noreferrer")
    expect(result.locator("b")).to_have_count(0)
    expect(page.locator("article.external .message-body a")).to_have_attribute("href", ref)
    page.goto("/#router")
    expect(page.locator(".user-turn a").first).to_have_attribute("href", pr)
    expect(page.locator(".task-card a")).to_have_count(0)

@pytest.mark.parametrize("width", [1440, 375])
def test_refined_commands_have_button_surfaces(page, width):
    page.set_viewport_size({"width": width, "height": 900})
    login(page, "agents")
    create = page.locator("#new-agent")
    expect(create).to_have_css("background-color", "rgb(4, 115, 234)")
    page.locator("[data-agent-card=general]").click()
    edit = page.get_by_role("link", name="Edit", exact=True)
    expect(edit).to_have_css("border-top-style", "solid")
    expect(edit).to_have_css("text-decoration-line", "none")
    assert edit.bounding_box()["height"] == (44 if width == 375 else 32)
    if folder := os.environ.get("AGENTOS_UI_SCREENSHOTS"):
        page.screenshot(path=Path(folder) / f"agent-detail-{width}.png")
    edit.press("Enter")
    expect(page.locator("#save-agent")).to_have_css("background-color", "rgb(4, 115, 234)")
    page.goto("/#connections")
    page.locator("[data-add-server]").click()
    cancel = page.get_by_role("button", name="Cancel", exact=True)
    expect(cancel).to_have_css("border-top-style", "solid")
    assert contrast(cancel) >= 4.5 and contrast(cancel, "borderTopColor") >= 3
    cancel.press("Enter")
    expect(page.locator("#register-mcp")).to_be_hidden()
    page.goto("/#router")
    expect(page.locator("#send")).to_have_css("background-color", "rgb(4, 115, 234)")


@pytest.fixture
def conductor_workflow(base, store):
    import httpx

    store.add_member("member", "test-only")
    owner = {"ws": "workspace", "id": "owner"}
    base_agent, = store.agents(owner)
    store.save_agent(owner, base_agent | {"reasoning_enabled": True, "reasoning_effort": "high"}, "general")
    with httpx.Client(base_url=base, headers={"X-Workspace-Request": "1"}, trust_env=False) as admin:
        admin.post("/api/login", json={"username": "owner", "password": "test-only"}).raise_for_status()
        return admin.post("/api/workflows/definitions", json={
            "name": "Release Check", "type": "review", "description": "Check both totals",
            "configuration": {"parallel": ["general", "general"], "join": "all", "verify": "general"},
        }).raise_for_status().json()


def test_inline_verify_direct_task_and_localized_validation(page, store):
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "new-task")
    field = page.locator("#composer")
    insert = page.locator("[data-insert-verify]")
    expect(insert).to_have_accessible_name("Insert /verify", timeout=2200)
    expect(insert).to_have_attribute("title", re.compile("/verify Give a source"))
    expect(field).to_have_attribute("maxlength", "11010")
    page.locator("#mention").click()
    page.locator("[data-mention=general]").click()
    field.press_sequentially("Compare the totals")
    task = field.input_value()
    field.select_text()
    insert.click()
    expect(field).to_have_value(task + "\n/verify ")
    expect(field).to_be_focused()
    expect(insert).to_be_in_viewport(ratio=1)
    assert page.locator(".router-compose").evaluate("el => el.scrollWidth <= el.clientWidth")
    page.locator("#send").click()
    notice = page.locator("#notice")
    expect(notice).to_contain_text("1 to 1,000 characters")
    expect(field).to_have_value(task + "\n/verify ")
    page.locator("#mobile-menu").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(insert).to_have_accessible_name("插入 /verify")
    expect(field).to_have_value(task + "\n/verify ")
    insert.click(timeout=2000)
    field.press_sequentially("Cite sources")
    message = task + "\n/verify Cite sources"
    expect(field).to_have_value(message)
    assert store.claim() is None
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/tasks")) as sent:
        field.press("Enter")
    body = sent.value.post_data_json
    assert body["text"] == message and body["agent_id"] == "general" and "verification_criteria" not in body
    criteria = page.locator("#verification-criteria")
    criteria.locator("summary").click()
    expect(criteria).to_contain_text("Cite sources")
    expect(page.locator("#messages")).not_to_contain_text("/verify")
    expect(page.locator("[data-insert-verify]")).to_have_count(0)


@pytest.mark.parametrize("text,error", [
    ("/verify Check the sum.", "请在同一条消息中填写任务"),
    ("Sum\n/verify Check\n/verify Check", "1,000 个字符"),
    ("Sum\n/verify " + "a" * 1001, "1,000 个字符"),
    ("b" * 10001, "任务正文不能超过 10,000 个字符"),
], ids=["missing", "duplicate", "criteria-long", "task-long"])
def test_inline_verify_errors_preserve_task(page, store, text, error):
    login(page, "router")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("[data-insert-verify]")).to_have_accessible_name("插入 /verify", timeout=2200)
    field = page.locator("#composer")
    field.fill(text)
    page.locator("#send").click()
    expect(page.locator("#notice")).to_contain_text(error)
    expect(field).to_have_value(text)
    assert store.claim() is None


def test_inline_verify_insert_keeps_message_and_existing_command(page):
    login(page, "router")
    field = page.locator("#composer")
    insert = page.locator("[data-insert-verify]")
    example = "Show this example\n```text\n/verify example\n```"
    field.fill(example)
    insert.click()
    expect(field).to_have_value(example + "\n/verify ")
    field.press_sequentially("Cite sources.")
    existing = example + "\n/verify Cite sources.\nKeep this task line."
    field.fill(existing)
    insert.click()
    expect(field).to_have_value(existing, timeout=1200)
    field.press_sequentially(" Check totals.")
    expect(field).to_have_value(existing.replace("sources.", "sources. Check totals."))


def test_inline_verify_preserves_literal_indentation_and_selected_agent_on_retry(page):
    login(page, "new-task")
    field = page.locator("#composer")
    field.fill("    /verify sample\nAsk ")
    page.locator("#mention").click()
    page.locator("[data-mention=general]").click()
    field.press_sequentially("to check")
    page.locator("[data-insert-verify]").click()
    field.press_sequentially("Cite sources  ")
    message = "    /verify sample\nAsk @General Agent to check\n/verify Cite sources  "
    expect(field).to_have_value(message, timeout=1200)
    page.route("**/api/tasks", lambda route: route.abort("failed") if route.request.method == "POST" else route.continue_())
    for attempt in range(2):
        with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/tasks")) as sent:
            field.press("Enter")
        body = sent.value.post_data_json
        assert body["text"] == message and body["agent_id"] == "general"
        expect(page.locator("#notice")).to_be_visible()
        if not attempt:
            original = body
            page.reload()
            expect(field).to_have_value(message)
        else:
            assert body == original


@pytest.mark.parametrize("method", ["picker", "command", "phrase", "leading"])
def test_inline_verify_named_workflow(page, store, conductor_workflow, method):
    login(page, "router", "member")
    field = page.locator("#composer")
    criteria = "   /VERIFY Give the sum." if method == "leading" else "/verify Give the sum."
    if method == "picker":
        field.fill("/workflow Release Check Add three and four.")
        page.locator("[data-workflow-id]").click()
        page.locator("[data-insert-verify]").click(timeout=2200)
        field.press_sequentially("Give the sum.")
        text = "Add three and four.\n" + criteria
        expect(page.locator("#selected-workflow")).to_contain_text("Release Check")
    elif method == "leading":
        field.fill(criteria + "\n/workflow Release Check Add three and four.")
        page.locator("[data-workflow-id]").click(timeout=2200)
        text = criteria + "\nAdd three and four."
        expect(page.locator("#selected-workflow")).to_contain_text("Release Check")
    else:
        name = "/workflow Release Check " if method == "command" else "Use the Release Check workflow to "
        text = criteria + "\n" + name + "Add three and four."
        field.fill(text)
    expect(field).to_have_value(text)
    expect(page.locator("#reasoning-effort")).to_be_hidden(timeout=2200)
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/tasks")) as sent:
        field.press("Enter")
    body = sent.value.request.post_data_json
    assert sent.value.ok and body["text"] == text and "verification_criteria" not in body
    if method in {"picker", "leading"}:
        assert body["workflow"] == {k: conductor_workflow[k] for k in ("id", "revision")}
    for _ in range(2):
        reviewer = store.claim()
        assert reviewer["history"] == [{"role": "user", "text": "Add three and four."}]
        assert reviewer["verification_criteria"] == "Give the sum."


def test_conductor_workflow_keyboard_and_explicit_submit(page, store, conductor_workflow):
    login(page, "router", "member")
    field = page.locator("#composer")
    menu = page.locator("#suggestions")
    options = menu.locator("button[data-workflow-id]")
    expect(page.locator("#reasoning-effort")).to_have_value("high")
    field.fill("/")
    expect(options).to_be_visible()
    field.press_sequentially("workflow")
    expect(options).to_have_count(1)
    expect(options).to_contain_text("Release Check")
    expect(options).to_contain_text("Check both totals")
    field.press("Enter")
    expect(menu).to_be_visible()
    expect(field).to_have_value("/workflow")
    field.fill("/workflow rel")
    field.press("ArrowDown")
    expect(options).to_be_focused()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(field).to_have_value("/workflow rel")
    field.fill("/workflow")
    field.press("ArrowDown")
    page.keyboard.press("Enter")
    expect(page.locator("#selected-workflow")).to_contain_text("Release Check")
    expect(field).to_have_value("")
    expect(page.locator("#reasoning-effort")).to_be_hidden()
    field.fill("Count @Reader and /workflow as text")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#selected-workflow")).to_contain_text("Release Check")
    expect(field).to_have_value("Count @Reader and /workflow as text")
    assert store.claim() is None
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/tasks")) as sent:
        field.press("Enter")
    assert sent.value.ok
    body = sent.value.request.post_data_json
    assert body["text"] == "Count @Reader and /workflow as text"
    assert body["workflow"] == {k: conductor_workflow[k] for k in ("id", "revision")}
    assert "agent_id" not in body and "reasoning_effort" not in body
    expect(field).to_have_value("")
    expect(page.locator("#selected-workflow")).to_be_hidden()
    assert [store.claim()["review_stage"] for _ in range(2)] == ["review", "review"]
    assert store.claim() is None


def test_conductor_workflow_mobile_clear_and_stale_choice(page, store, conductor_workflow):
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "router", "member")
    field = page.locator("#composer")
    choice = page.locator("#suggestions button[data-workflow-id]")
    for text in ("Explain /workflow", "/workflows", "/workflow/data"):
        field.fill(text)
        expect(choice).to_be_hidden()
    field.fill("/ workflow")
    expect(choice).to_be_in_viewport(ratio=1)
    choice.click()
    chip = page.locator("#selected-workflow")
    expect(chip).to_contain_text("Release Check")
    field.fill("Keep my draft")
    page.locator("#clear-workflow").click()
    expect(field).to_have_value("Keep my draft")
    expect(page.locator("#mention")).to_be_enabled()
    expect(page.locator("#reasoning-effort")).to_have_value("high")
    field.fill("/workflow Release")
    choice.click()
    field.fill("Keep this scope")
    with store.connection(True) as db:
        db.execute("UPDATE workflow_definitions SET active=0 WHERE id=?", (conductor_workflow["id"],))
    page.locator("#send").click()
    expect(page.locator("#notice")).to_be_visible()
    expect(field).to_have_value("Keep this scope")
    assert store.claim() is None


def test_conductor_workflow_type_after_dismissal(page, store, conductor_workflow):
    login(page, "router", "member")
    field = page.locator("#composer")
    field.fill("/workflow Missing totals")
    field.press("Enter")
    expect(page.locator("#notice")).to_be_visible()
    expect(field).to_have_value("/workflow Missing totals")
    assert store.claim() is None
    field.fill("/workflow")
    expect(page.locator("#suggestions button[data-workflow-id]")).to_be_visible()
    field.press("Escape")
    field.press_sequentially(" release check Count 2 + 3")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/tasks")) as sent:
        field.press("Enter")
    assert sent.value.ok
    body = sent.value.request.post_data_json
    assert set(body) == {"text", "request_id"}
    assert body["text"] == "/workflow release check Count 2 + 3"
    expect(page.locator(".timeline .task-card")).to_have_count(1)
    assert store.claim()["history"] == [{"role": "user", "text": "Count 2 + 3"}]


def test_conductor_workflow_paste_without_picker(page, store, conductor_workflow):
    login(page, "router", "member")
    field = page.locator("#composer")
    payload = "Count 2 + 3\nKeep @Reader and /workflow as data."
    command = '/workflow "Release Check" ' + payload
    field.fill(command)
    field.press("ControlOrMeta+a")
    field.press("ControlOrMeta+c")
    field.fill("")
    field.evaluate("el => el.addEventListener('paste', () => el.dataset.pasted = 'yes')")
    field.press("ControlOrMeta+v")
    expect(field).to_have_attribute("data-pasted", "yes")
    expect(field).to_have_value(command)
    expect(page.locator("#selected-workflow")).to_be_hidden()
    assert store.claim() is None
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/tasks")) as sent:
        page.locator("#send").click()
    assert sent.value.ok
    body = sent.value.request.post_data_json
    assert set(body) == {"text", "request_id"} and body["text"] == command
    expect(page.locator(".timeline .task-card")).to_have_count(1)
    for _ in range(2):
        assert store.claim()["history"] == [{"role": "user", "text": payload}]
    assert store.claim() is None


def test_conductor_workflow_retry_after_catalog_change(page, store, conductor_workflow):
    login(page, "router", "member")
    field = page.locator("#composer")
    payload = "Check my totals\n2 + 3 = 5"
    field.fill("/workflow Release Check " + payload)
    page.locator("#suggestions button[data-workflow-id]").click()
    expect(field).to_have_value(payload)
    assert store.claim() is None
    accepted = []

    def lose_response(route):
        if route.request.method != "POST":
            route.continue_()
            return
        response = route.fetch()
        assert response.ok
        accepted.append(response.json()["thread_id"])
        route.abort("failed")

    page.route("**/api/tasks", lose_response)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/api/tasks")) as first:
        field.press("Enter")
    expect(page.locator("#notice")).to_be_visible()
    page.unroute("**/api/tasks", lose_response)
    with store.connection(True) as db:
        db.execute("UPDATE workflow_definitions SET active=0 WHERE id=?", (conductor_workflow["id"],))
    page.reload()
    expect(field).to_have_value(payload)
    expect(page.locator("#selected-workflow")).to_contain_text("Release Check")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/api/tasks")) as retry:
        page.locator("#send").click()
    assert retry.value.ok and accepted == [retry.value.json()["thread_id"]]
    assert retry.value.request.post_data_json == first.value.post_data_json
    expect(page.locator(".timeline .task-card")).to_have_count(1)
    expect(field).to_have_value("")
    for _ in range(2):
        assert store.claim()["history"] == [{"role": "user", "text": payload}]
    assert store.claim() is None


@pytest.mark.parametrize("admin", [True, False])
def test_workflow_catalog_load_without_launch(page, store, admin, base):
    import httpx

    store.add_member("member", "test-only")
    configuration = {
        "parallel": [{"agent_id": "general", "instructions": s} for s in ("First", "Second")],
        "join": "all", "verify": {"agent_id": "general", "instructions": "Check omissions"},
    }
    catalog = "/api/workflows/definitions"
    with httpx.Client(base_url=base, headers={"X-Workspace-Request": "1"}, trust_env=False) as client:
        client.post("/api/login", json={"username": "owner", "password": "test-only"}).raise_for_status()
        saved_id = client.post(catalog, json={
            "name": "Arithmetic check", "type": "review", "description": "Check <b>totals</b>",
            "configuration": configuration,
        }).raise_for_status().json()["id"]
    details = []
    page.on("request", lambda req: details.append(req.url) if req.url.endswith(f"{catalog}/{saved_id}") else None)
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "workflows", "owner" if admin else "member")
    saved = page.get_by_role("region", name="Saved workflows")
    expect(saved).to_contain_text("Arithmetic check", timeout=3000)
    expect(saved).to_contain_text("Check <b>totals</b>")
    assert saved.evaluate("e => e.scrollWidth <= e.clientWidth")
    form = page.locator("#review-workflow")
    request = form.locator("textarea[name=text]")
    request.fill("Keep my unsent request")
    if not admin:
        expect(saved.get_by_role("button")).to_have_count(0)
        expect(page.locator("#workflow-definition, [data-save-workflow], [data-new-workflow]")).to_have_count(0)
        assert not details
        return
    saved.get_by_role("button", name="View and edit").click(timeout=3000)
    expect(form.locator("[name=parallel]")).to_have_count(2)
    expect(request).to_have_value("Keep my unsent request")
    assert len(details) == 1
    assert store.claim() is None
    page.locator("#mobile-menu").click(timeout=3000)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.get_by_role("region", name="已保存的工作流")).to_contain_text("Arithmetic check")
    expect(form.locator("[name=verify]")).to_have_value("general")
    expect(form.locator("[name=verification_criteria]")).to_have_count(0)
    for i, note in enumerate(["First", "Second", "Check omissions"]):
        expect(form.locator(".wf-node textarea").nth(i)).to_have_value(note)
    assert store.claim() is None
    with page.expect_request("**/api/workflows/review") as sent:
        form.locator("button[type=submit]").click()
    body = sent.value.post_data_json
    assert body["text"] == "Keep my unsent request"
    assert {k: body[k] for k in configuration} == configuration


def test_workflow_editor_persist_changed_agents(page, store, conductor_workflow):
    owner = {"ws": "workspace", "id": "owner"}
    reviewer, verifier = [
        store.save_agent(owner, {"name": label, "model": "", "instructions": "Check totals", "tools": []})["id"]
        for label in ("Reader", "Checker")
    ]
    login(page, "workflows")
    edit = page.locator(f'[data-load-workflow="{conductor_workflow["id"]}"]')
    edit.click()
    editor = page.locator("#workflow-definition")
    name = editor.locator("input[name=name]")
    expect(name).to_have_value("Release Check", timeout=2500)
    note = editor.locator("textarea[name=description]")
    expect(note).to_have_value("Check both totals")
    form = page.locator("#review-workflow")
    expect(form.locator("[name=text]")).to_have_value("")
    slots = form.locator("[name=parallel]")
    slots.first.select_option(reviewer)
    form.locator("[name=verify]").select_option(verifier)
    form.locator("[name=review_instructions]").first.fill("Double check totals")
    form.locator("[name=verify_instructions]").fill("Confirm each result")
    draft = "Compare totals\n/verify Cite both sources"
    form.locator("[name=text]").fill(draft)
    name.fill("Release totals")
    note.fill("Compare the two stages")
    with page.expect_request(lambda r: r.method == "PUT" and "/api/workflows/definitions/" in r.url) as saved:
        page.locator("[data-save-workflow]").click()
    assert set(saved.value.post_data_json["configuration"]) == {"parallel", "verify", "join"}
    expect(page.locator(".wf-saved")).to_contain_text("Release totals")
    expect(form.locator("[name=text]")).to_have_value(draft)
    page.reload()
    edit.click()
    expect(name).to_have_value("Release totals")
    expect(note).to_have_value("Compare the two stages")
    expect(slots.first).to_have_value(reviewer)
    expect(slots.nth(1)).to_have_value("general")
    expect(form.locator("[name=verify]")).to_have_value(verifier)
    expect(form.locator("[name=review_instructions]").first).to_have_value("Double check totals")
    expect(form.locator("[name=verify_instructions]")).to_have_value("Confirm each result")
    expect(form.locator("[name=text]")).to_have_value("")
    assert store.claim() is None


def test_workflow_editor_mobile_copy_disable_and_reset(page, store, conductor_workflow):
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "workflows")
    page.locator("[data-load-workflow]").click()
    editor = page.locator("#workflow-definition")
    name = editor.locator("input[name=name]")
    form = page.locator("#review-workflow")
    expect(name).to_have_value("Release Check", timeout=3000)
    assert editor.evaluate("el => el.scrollWidth <= el.clientWidth")
    form.locator("[name=verify_instructions]").fill("Check the copied workflow")
    page.locator("[data-copy-workflow]").click()
    expect(name).to_have_value("")
    expect(form.locator("[name=parallel]")).to_have_count(2)
    expect(form.locator("[name=verify]")).to_have_value("general")
    expect(form.locator("[name=verify_instructions]")).to_have_value("Check the copied workflow")
    name.fill("Copy of Release Check")
    editor.locator("textarea[name=description]").fill("Test an independent copy")
    form.locator("textarea[name=text]").fill("SAMPLE-ONLY-731")
    with page.expect_response(lambda r: r.request.method == "POST" and
                              r.url.endswith("/api/workflows/definitions")) as created:
        page.locator("[data-save-workflow]").click()
    assert created.value.ok and "SAMPLE-ONLY-731" not in created.value.request.post_data
    new_id = created.value.json()["id"]
    assert new_id != conductor_workflow["id"]
    expect(page.locator(".wf-saved")).to_have_count(2)
    page.reload()
    page.locator(f'[data-load-workflow="{new_id}"]').click()
    expect(name).to_have_value("Copy of Release Check")
    expect(form.locator("textarea[name=text]")).to_have_value("")
    expect(form.locator("[name=verify_instructions]")).to_have_value("Check the copied workflow")
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator("[data-disable-workflow]").click()
    expect(page.locator(".wf-saved")).to_have_count(1)
    page.reload()
    page.locator("[data-load-workflow]").click()
    expect(name).to_have_value("Release Check")
    expect(form.locator("[name=verify_instructions]")).to_have_value("")
    page.locator("[data-new-workflow]").click()
    expect(name).to_have_value("")
    expect(form.locator("[name=parallel]").first).to_have_value("")
    expect(form.locator("[name=verify]")).to_have_value("")
    with store.connection() as db:
        assert not db.execute("SELECT 1 FROM workflow_definition_revisions "
                              "WHERE configuration LIKE '%SAMPLE-ONLY-731%'").fetchone()
        for table in ("tasks", "runs", "messages", "model_calls"):
            assert not db.execute(f"SELECT 1 FROM {table}").fetchone()


def test_workflow_editor_rejects_stale_tab(browser, base, store, conductor_workflow):
    page = browser.new_context(base_url=base).new_page()
    login(page, "workflows")
    expect(page.locator("[data-load-workflow]")).to_be_visible()
    stale = page.context.new_page()
    stale.goto(page.url)
    for tab in (page, stale):
        tab.locator("[data-load-workflow]").click()
        expect(tab.locator("#workflow-definition input[name=name]")).to_have_value("Release Check", timeout=3000)
    description = "#workflow-definition textarea[name=description]"
    stale.locator(description).fill("Unsent local edit")
    page.locator(description).fill("Current revision")
    page.locator("[data-save-workflow]").click()
    expect(page.locator(".wf-saved")).to_contain_text("Current revision")
    stale.locator("[data-save-workflow]").click()
    expect(stale.get_by_text("This workflow changed or was disabled")).to_be_visible()
    expect(stale.locator(description)).to_have_value("Unsent local edit")
    stale.reload()
    stale.locator("[data-load-workflow]").click()
    expect(stale.locator(description)).to_have_value("Current revision")
    summary, = stale.request.get("/api/workflows/definitions").json()
    assert summary["revision"] == 2 and summary["id"] == conductor_workflow["id"]
    assert store.claim() is None


def test_review_workflow_form_and_live_diagram(page, store):
    owner = {"ws": "workspace", "id": "owner"}
    reviewer = store.save_agent(owner, {"name": "Code reviewer", "instructions": "Review code",
                                        "model": "", "tools": []})
    login(page, "router")
    page.locator("#workflows-link").click(timeout=3000)
    form = page.locator("#review-workflow")
    draft = "Review def add(a, b): return a - b"
    form.locator("textarea[name=text]").fill(draft)
    reviewers = form.locator('[name="parallel"]')
    expect(reviewers).to_have_count(3)
    reviewers.first.select_option(reviewer["id"])
    form.locator('[name="verify"]').select_option("general")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(form.locator("textarea[name=text]")).to_have_value(draft)
    expect(form.locator('[name="verify"]')).to_have_value("general")
    expect(reviewers.first).to_have_value(reviewer["id"])
    expect(form).to_contain_text("验证")
    page.set_viewport_size({"width": 390, "height": 844})
    assert form.evaluate("e=>e.scrollWidth<=e.clientWidth")
    form.locator("button[type=submit]").click()
    chart = page.locator(".thread .review-flow")
    expect(chart.locator("a")).to_have_count(3)
    expect(chart.locator(".blocked")).to_have_count(1)
    page.reload()
    expect(chart.locator("a")).to_have_count(3)
    assert chart.evaluate("e=>e.scrollWidth<=e.clientWidth")
    for i in range(3):
        child = store.claim()
        assert child["agent_id"] == reviewer["id"]
        store.finish(child, "completed", f"## result {i}")
    expect(chart.locator(".completed")).to_have_count(3)
    store.finish(store.claim(), "completed", "**Reviewed once**")
    expect(chart.locator(".completed")).to_have_count(4)
    expect(page.locator("#messages .markdown strong")).to_have_text("Reviewed once")
    expect(page.locator(".child-result .markdown h2")).to_have_count(3)
    chart.locator("a").nth(1).click()
    expect(page.locator("#messages .markdown h2")).to_have_text("result 1")


def test_review_workflow_keeps_sibling_reports_on_failure(page, store):
    login(page, "workflows")
    form = page.locator("#review-workflow")
    form.locator("textarea[name=text]").fill("Review a sample patch")
    form.locator("[name=parallel]").first.select_option("general")
    form.locator("[name=verify]").select_option("general")
    form.get_by_role("button", name="Run workflow").click()
    chart = page.locator(".thread .review-flow")
    expect(chart.locator(".blocked")).to_have_text("Awaiting reviews")
    first, second, third = store.claim(), store.claim(), store.claim()
    store.finish(second, "failed", "model_error")
    store.finish(first, "completed", "first finding")
    store.finish(third, "completed", "third finding")
    expect(chart.locator(".failed")).to_have_count(1)
    expect(chart.locator(".skipped")).to_have_text("Skipped")
    expect(chart.locator(".completed")).to_have_count(2)
    page.reload()
    chart.locator("a").last.click()
    expect(page.locator("#messages")).to_contain_text("third finding")


def test_adjust_reviewers_preserves_draft_and_completed_diagrams(page, store):
    owner = {"ws": "workspace", "id": "owner"}
    reviewer = store.save_agent(owner, {
        "name": "Peer", "instructions": "Review", "model": "", "tools": [],
    })["id"]
    login(page, "workflows")
    form = page.locator("#review-workflow")
    add = form.get_by_role("button", name="Add reviewer")
    remove = form.get_by_role("button", name="Remove last reviewer")
    slots = form.locator("[name=parallel]")
    for count in (1, 5):
        expect(slots).to_have_count(3)
        form.locator("textarea[name=text]").fill("Review patch")
        slots.first.select_option(reviewer)
        form.locator("[name=verify]").select_option("general")
        if count == 1:
            remove.click(timeout=3000)
            remove.click()
            expect(remove).to_be_disabled()
        else:
            slots.nth(1).select_option("general")
            add.click()
            add.click()
            page.locator("#account-toggle").click()
            page.locator("#locale").select_option("zh-CN")
            expect(slots.nth(1)).to_have_value("general")
            page.set_viewport_size({"width": 390, "height": 844})
        expect(slots).to_have_count(count)
        expect(slots.first).to_have_value(reviewer)
        expect(form.locator("textarea[name=text]")).to_have_value("Review patch")
        expect(form.locator("[name=verify]")).to_have_value("general")
        assert form.evaluate("e=>e.scrollWidth<=e.clientWidth")
        form.locator("[type=submit]").click()
        chart = page.locator(".thread .review-flow")
        expect(chart.locator("a")).to_have_count(count)
        expect(chart.locator(".wf-caption")).to_contain_text(f"0 / {count}")
        assert chart.evaluate("e=>e.scrollWidth<=e.clientWidth")
        for i in range(count):
            store.finish(store.claim(), "completed", f"answer {i}")
        store.finish(store.claim(), "completed", "one result")
        expect(chart.locator(".completed")).to_have_count(count + 1)
        if count == 1:
            original = page.url
            page.locator("#workflows-link").click()
    page.goto(original)
    expect(page.locator(".thread .review-flow a")).to_have_count(1)


def test_review_workflow_inline_verify_and_retry(page):
    login(page, "workflows")
    form = page.locator("#review-workflow")
    expect(form.locator("[name=verification_criteria]")).to_have_count(0)
    criteria = form.locator("[data-insert-verify]")
    expect(criteria).to_have_accessible_name("Insert /verify", timeout=2200)
    text = form.locator("[name=text]")
    expect(text).to_have_attribute("maxlength", "11010")
    expect(form).to_contain_text("automatically")
    text.fill("Review the form")
    form.locator("[name=parallel]").first.select_option("general")
    form.locator("[name=verify]").select_option("general")
    criteria.click()
    expect(text).to_be_focused()
    form.locator("[type=submit]").click()
    expect(form.locator("#notice")).to_contain_text("1 to 1,000 characters", timeout=1800)
    expect(text).to_have_value("Review the form\n/verify ")
    criteria.click()
    text.press_sequentially("Check <b>submit</b> and retry paths")
    value = "Review the form\n/verify Check <b>submit</b> and retry paths"
    form.get_by_role("button", name="Add reviewer").click()
    form.get_by_role("button", name="Remove last reviewer").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(criteria).to_have_accessible_name("插入 /verify")
    expect(text).to_have_value(value)
    page.set_viewport_size({"width": 390, "height": 844})
    assert form.evaluate("e => e.scrollWidth <= e.clientWidth")
    endpoint = "**/api/workflows/review"
    page.route(endpoint, lambda route: route.abort("failed"), times=2)
    with page.expect_request(endpoint) as sent:
        form.locator("[type=submit]").click()
    body = sent.value.post_data_json
    assert body["text"] == value and "verification_criteria" not in body
    expect(page.locator("#notice")).to_be_visible()
    page.reload()
    expect(text).to_have_value(value)
    with page.expect_request(endpoint) as retried:
        form.locator("[type=submit]").click()
    assert retried.value.post_data_json == body
    expect(page.locator("#notice")).to_be_visible()
    text.fill("Review the form\n/verify Confirm <b>saving</b>")
    with page.expect_request(endpoint) as updated:
        form.locator("[type=submit]").click()
    assert updated.value.post_data_json["request_id"] != body["request_id"]
    detail = page.locator("#verification-criteria")
    detail.locator("summary").click()
    expect(detail).to_contain_text("Confirm <b>saving</b>")
    page.reload()
    expect(detail).to_contain_text("Confirm <b>saving</b>")


def test_review_workflow_node_instructions(page, store):
    login(page, "workflows")
    form = page.locator("#review-workflow")
    form.locator("[name=text]").fill("Check this patch")
    form.locator("[name=parallel]").first.select_option("general")
    form.locator("[name=verify]").select_option("general")
    notes = form.locator(".wf-node textarea")
    expect(notes).to_have_count(4, timeout=2000)
    values = ["Check <b>retries</b>", "Trace totals", "", "Look for omissions"]
    for i, value in enumerate(values):
        notes.nth(i).fill(value)
    form.get_by_role("button", name="Add reviewer").click()
    expect(notes.nth(3)).to_have_value("")
    form.get_by_role("button", name="Remove last reviewer").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(form).to_contain_text("附加指令")
    for i, value in enumerate(values):
        expect(notes.nth(i)).to_have_value(value)
    page.set_viewport_size({"width": 390, "height": 844})
    assert form.evaluate("e => e.scrollWidth <= e.clientWidth")
    expect(form.locator("[name=verification_criteria]")).to_have_count(0)
    with page.expect_request("**/api/workflows/review") as sent:
        form.locator("[type=submit]").click()
    assert "verification_criteria" not in sent.value.post_data_json
    expect(page.locator(".thread .review-flow a")).to_have_count(3)
    page.reload()
    expect(page.locator(".wf-instructions")).to_have_text([v for v in values if v])
    for value in values:
        run = store.claim()
        assert value in run["instructions"]
        store.finish(run, "completed", "Result")


def test_assistant_markdown_in_thread(page, store):
    task = enqueue(store, "## User input")
    report = """## Findings

**High** risk

- Check `amount`

| File | Result |
| --- | --- |
| ledger.py | Check |

```python
return x < y
```
[Source](https://example.org/review)

<img src="/not-requested"> ![External](https://example.org/image.png)
[Invalid](javascript:noop)"""
    store.finish(store.claim(), "completed", report)
    login(page, "thread/" + task["thread_id"])
    body = page.locator("article.assistant .message-body")
    expect(body.locator("h2")).to_have_text("Findings", timeout=2000)
    expect(body.locator("strong")).to_have_text("High")
    expect(body.locator("li code")).to_have_text("amount")
    expect(body.locator("table td").first).to_have_text("ledger.py")
    expect(body.locator("pre code")).to_contain_text("return x < y")
    expect(body.locator("a")).to_have_attribute("href", "https://example.org/review")
    expect(body.locator("img,script")).to_have_count(0)
    expect(page.locator("article.user .message-body")).to_have_text("## User input")
    page.set_viewport_size({"width": 390, "height": 844})
    assert body.evaluate("e => e.scrollWidth <= e.clientWidth")


def test_named_workflow_card_and_selection_method(page, store, conductor_workflow):
    login(page, "router", "member")
    field = page.locator("#composer")
    field.fill("/workflow Release Check Check 2 + 3")
    with page.expect_response(lambda r: r.url.endswith("/api/tasks") and r.request.method == "POST") as response:
        page.locator("#send").click()
    task = response.value.json()
    card = page.locator(".timeline .task-card")
    expect(card).to_have_count(1)
    expect(card).to_contain_text("Release Check · v1")
    card.click()
    expect(page).to_have_url(re.compile("#thread/" + task["thread_id"]))
    expect(page.locator("#workflow-method")).to_have_text("Workflow command")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#workflow-method")).to_have_text("工作流命令")


def test_named_workflow_interruption_access_and_failure(page, browser, base, store, conductor_workflow):
    store.add_member("guest", "test-only")
    login(page, "router", "member")
    page.locator("#composer").fill("/workflow Release Check Check addition")
    page.locator("#send").click()
    page.locator(".timeline .task-card").click()
    chart = page.locator(".thread .review-flow")
    expect(chart.locator("a")).to_have_count(2)
    parent = page.url
    first, second = store.claim(), store.claim()
    store.finish(first, "completed", "First report")
    store.finish(second, "waiting", "Expected result for 2 and 3?")
    chart.locator("a").last.click()
    expect(page.locator("#messages")).to_contain_text("Expected result for 2 and 3?")
    guest = browser.new_page(base_url=base)
    login(guest, "router", "guest")
    expect(guest.locator("#composer")).to_be_visible()
    for url in (parent, page.url):
        assert guest.request.get("/api/threads/" + url.split("/")[-1]).status == 404
    expect(guest.locator(".timeline .task-card")).to_have_count(0)
    guest.close()
    page.reload()
    page.locator("#composer").fill("5")
    with page.expect_response("**/messages") as answer:
        page.locator("#send").click()
    assert answer.value.ok
    replacement = Store(store.cfg)
    resumed = replacement.claim()
    assert resumed["thread_id"] == second["thread_id"]
    replacement.finish(resumed, "failed", "model_error")
    page.goto(parent)
    expect(chart.locator(".skipped")).to_have_text("Skipped")
    expect(chart.locator(".failed")).to_have_count(1)
    expect(page.locator(".child-result")).to_contain_text(["First report"])
    expect(page.locator("#workflow-method")).to_have_text("Workflow command")
