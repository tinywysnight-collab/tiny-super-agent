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
from conftest import launch_module_playwright_browser, managed_browser_test_contexts
from playwright.sync_api import expect

from agentos.api import create_app
from agentos.rollouts import Rollouts
from agentos.store import Settings, Store


@pytest.fixture
def store(pg_dsn):
    store = Store(Settings(database=pg_dsn, password="test-only"))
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


@pytest.fixture(scope="module")
def _module_browser(pytestconfig):
    with launch_module_playwright_browser(pytestconfig) as shared_browser:
        yield shared_browser


@pytest.fixture
def browser(_module_browser, request):
    with managed_browser_test_contexts(_module_browser, request):
        yield _module_browser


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
    page.locator(".connection-settings-link").click()
    page.locator(".mcp-credential input").fill("alice-read")
    page.locator(".mcp-credential button").click()
    expect(page.locator(".connection-state.connected")).to_be_visible()
    page.locator("#connections-link").click()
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
                      VALUES ('gh','workspace','GitHub','https://example.test/mcp','oauth',TRUE)""")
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
    expect(page.locator("[data-add-server]")).to_have_count(0)
    expect(page.locator("[data-mcp-action=refresh]")).to_have_count(0)
    expect(page.locator(".connection-card [data-mcp-action=authorize]")).to_have_count(0)
    page.locator(".connection-settings-link").click()
    expect(page).to_have_url(re.compile("#settings$"))
    expect(page.locator(".connection-card [data-mcp-action=authorize]")).to_be_visible()
    expect(page.locator("[data-sync-settings]")).to_have_count(0)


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


def test_plugin_management_is_read_only_for_an_ordinary_member(page, store):
    store.add_member("author", "test-only")
    fleet = Rollouts(store)
    fleet.register("a", "a1")
    digest = fleet.upload("clock", "1.0", "clock-1.0-py3-none-any.whl", b"test")["digest"]
    fleet.report(
        "a",
        "a1",
        digest,
        [{"id": "clock", "label": "Clock", "description": "Time", "parameters": {"type": "object"}}],
        None,
    )
    login(page, "plugins", "author")
    expect(page.locator("#plugins-link")).to_be_visible()
    expect(page.locator("#upload-wheel")).to_have_count(0)
    expect(page.locator(".plugin-release")).to_contain_text("clock")
    expect(page.locator("[data-retry-worker]")).to_have_count(0)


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
    login(page, "new", "owner")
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


def test_thread_translates_each_failed_run_after_retry(page, store):
    code = "model_http_503"
    english = "Model service returned HTTP 503"
    chinese = "模型服务返回 HTTP 503"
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


def test_builtin_search_localized_selection(page, store):
    login(page, "edit/general")
    cap_boxes = page.locator('#tool-choices input[name="capability_groups"]')
    expect(cap_boxes).to_have_count(5)
    expect(page.locator('#tool-choices input[name="system_tools"]')).to_have_count(0)
    expect(page.locator('[name="watchdog_mode"]')).to_have_count(0)
    for gid in ("files_read", "files_write", "web", "collaboration", "conversation"):
        expect(page.locator(f'[data-capability-group-row="{gid}"]')).to_have_count(1)
    web_field = page.locator('#tool-choices input[name="capability_groups"][value="web"]')
    files_read_field = page.locator('#tool-choices input[name="capability_groups"][value="files_read"]')
    expect(web_field).to_be_checked()
    expect(files_read_field).to_be_checked()
    expect(files_read_field).to_be_disabled()
    expect(page.get_by_role("checkbox", name="Public web access", exact=True)).to_be_visible()
    expect(page.locator("#cap-group-help-web")).to_contain_text("Search the web and read public pages and JSON")
    expect(page.locator("#cap-group-help-web")).to_contain_text("web_search, web_fetch")
    expect(page.locator("#cap-group-help-collaboration")).to_contain_text("general-purpose")
    expect(page.locator("#cap-group-help-collaboration")).to_contain_text("multi-Agent")
    web_field.uncheck()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.get_by_role("checkbox", name="文件读取与检索", exact=True)).to_be_checked()
    expect(files_read_field).to_be_disabled()
    expect(web_field).not_to_be_checked()
    expect(page.locator("#cap-group-help-collaboration")).to_contain_text("general-purpose")
    expect(page.locator("#cap-group-help-collaboration")).to_contain_text("多 Agent")
    page.locator("#save-agent").click()
    expect(page.locator("h1")).to_have_text("General Agent")
    saved_agent = store.agents({"id": "owner", "ws": "workspace"})[0]
    assert saved_agent["capability_groups"] == [
        "files_read",
        "files_write",
        "collaboration",
        "conversation",
    ]
    assert "web_search" not in saved_agent["system_tools"]
    assert "web_fetch" not in saved_agent["system_tools"]
    assert "write_todos" in saved_agent["system_tools"]
    assert len(saved_agent["system_tools"]) == 20
    expect(page.locator(".readonly-tool-list").first.locator("li")).to_have_count(5)
    expect(page.locator('[data-capability-group-detail="web"]')).to_contain_text("已停用")
    expect(page.locator('[data-capability-group-detail="files_read"]')).to_contain_text("已启用")
    assert saved_agent["tools"] == []
    page.reload()
    expect(page.locator("body")).to_contain_text("公开网络访问")


def test_agent_rename_across_windows_preserves_selection_and_history(browser, base, store):
    page = browser.new_context(base_url=base).new_page()
    user = {"ws": "workspace", "id": "owner"}
    task = enqueue(store, "@General Agent earlier")
    # A legacy event has only the ID, with no reliable name snapshot.
    with store.connection(True) as db:
        db.execute("""UPDATE run_events SET data=data - 'agent' WHERE kind='queued'""")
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
def test_agent_editor_omits_specialists_in_both_languages(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    login(page, "new")
    form = page.locator("#definition")
    expect(form.locator("#delegate-choices, [name=delegate_ids]")).to_have_count(0)
    expect(form).to_contain_text("general-purpose")
    form.locator("[name=name]").fill("Project desk")
    form.locator("[name=instructions]").fill("Prepare the demo")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(form.locator("[name=instructions]")).to_have_value("Prepare the demo")
    expect(form).to_contain_text("general-purpose")
    expect(form.locator("#delegate-choices, [name=delegate_ids]")).to_have_count(0)
    with page.expect_request(
        lambda r: r.method == "POST" and r.url.endswith("/api/agents")
    ) as sent:
        page.locator("#save-agent").click()
    assert "delegate_ids" not in sent.value.post_data_json
    expect(page.locator("h1")).to_have_text("Project desk")
    parent = next(a for a in store.agents(owner) if a["name"] == "Project desk")
    assert "delegate_ids" not in parent
    page.goto("/#edit/" + parent["id"])
    expect(form.locator("[name=instructions]")).to_have_value("Prepare the demo")
    expect(form.locator("#delegate-choices, [name=delegate_ids]")).to_have_count(0)
    form.locator("[name=instructions]").fill("Review the demo")
    with page.expect_request(
        lambda r: r.method == "PUT" and r.url.endswith(parent["id"])
    ) as edited:
        page.locator("#save-agent").click()
    assert "delegate_ids" not in edited.value.post_data_json
    expect(page.locator("h1")).to_have_text("Project desk")


@pytest.mark.usefixtures("demo_tools")
def test_parent_routes_each_child_answer_across_windows(browser, base, store):
    owner = {"id": "owner", "ws": "workspace"}
    store.save_agent(owner, {
        "name": "Repository", "instructions": "Read a repository", "tools": ["github_readme"],
        "model": "",
    })
    parent = store.save_agent(
        owner,
        {
            "name": "Project",
            "instructions": "Delegate to the specialists",
            "tools": [],
            "model": "",
        },
    )
    task = store.enqueue(owner, "@Project Prepare the demo", "demo", agent=parent["id"])
    thread = task["thread_id"]
    store.add_member("teammate", "test-only")
    store.invite(owner, thread, "teammate")
    run = store.claim()
    pending_qs = [
        {
            "question_id": "q-weather",
            "interrupt_id": "int-weather",
            "text": "Which city?\nName the venue.\nInclude the city.\nOr choose below.",
            "options": ["Shanghai", "London"],
            "mcp_server": None,
        },
        {
            "question_id": "q-repo",
            "interrupt_id": "int-repo",
            "text": "Which repository?\nGive the owner.\nGive the name.\nOr paste the URL.",
            "options": [],
            "mcp_server": None,
        },
    ]
    store.finish(
        run,
        "waiting",
        pending_qs[0]["text"],
        checkpoint_ref={"lease": run["lease"], "checkpoint_id": "demo"},
        interrupt_id="int-weather",
        question_options=pending_qs[0]["options"],
        pending_questions=pending_qs,
    )
    context = browser.new_context(base_url=base)
    page = context.new_page()
    other = browser.new_page(base_url=base)
    login(page, "thread/" + thread, "teammate")
    expect(page.locator("#pending-questions")).to_be_visible()
    login(other, "thread/" + thread)
    weather_card = page.locator('[data-pending-question="q-weather"]')
    repo_card = page.locator('[data-pending-question="q-repo"]')
    expect(other.get_by_role("button", name="Shanghai")).to_be_visible()
    expect(weather_card).to_contain_text("Which city?")
    expect(repo_card).to_contain_text("Which repository?")
    expect(repo_card.get_by_role("textbox")).to_be_visible()
    expect(page.locator("#thread-index .task-card")).to_have_count(1)
    page.locator("#composer").fill("Parent draft")
    repo_card.get_by_role("textbox").fill("pallets/flask")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
    expect(repo_card.get_by_role("textbox")).to_have_value("pallets/flask")
    expect(page.locator("#composer")).to_have_value("Parent draft")
    with page.expect_response(lambda r: r.request.method == "POST" and r.url.endswith("/messages")) as sent_resp:
        weather_card.get_by_role("button", name="Shanghai").click()
    sent_req = sent_resp.value.request
    assert sent_req.url.endswith("/threads/" + thread + "/messages")
    assert sent_req.post_data_json["question_id"] == "q-weather"
    assert sent_req.post_data_json["text"] == "Shanghai"
    # Worker resumes q-weather and re-surfaces remaining q-repo:
    next_run = store.claim()
    store.finish(
        next_run,
        "waiting",
        pending_qs[1]["text"],
        checkpoint_ref={"lease": next_run["lease"], "checkpoint_id": "demo-2"},
        interrupt_id="int-repo",
        pending_questions=[pending_qs[1]],
    )
    expect(other.get_by_role("button", name="Shanghai")).to_have_count(0)
    expect(other.locator("#messages")).to_contain_text("Which repository?")
    expect(page.locator("#composer")).to_have_value("Parent draft")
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
        "queued": ("Queued", "排队中"),
        "running": ("Running", "执行中"),
        "waiting": ("Waiting for your reply", "等你回复"),
        "awaiting_children": ("Waiting for results", "等待结果"),
        "completed": ("Completed", "已完成"),
        "failed": ("Failed", "执行失败"),
    }
    threads = {}
    for status in labels:
        task = enqueue(store, "Sample " + status)
        threads[status] = task["thread_id"]
        with store.connection(True) as db:
            db.execute("UPDATE tasks SET status=%s WHERE id=%s", (status, task["id"]))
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
    expect(page.locator("#notice")).to_contain_text("Python or JavaScript under scripts/")
    expect(page.get_by_role("button", name="Publish skill")).to_have_count(0)
    page.locator("#account-toggle").click(timeout=3000)
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#skill-upload [role=alert]")).to_contain_text("请移除执行权限")


def test_pr_thread_reload_renders_external_github_card(page, store):
    task = enqueue(store, "Check PR")
    run = store.claim()
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO messages(task,run,role,text) VALUES (%s,%s,'external',%s)",
            (run["task"], run["id"], "GitHub Pull Request: demo/billing#17 — Fix totals\nURL: https://github.com/demo/billing/pull/17"),
        )
    store.finish(run, "completed", "Summary ready")
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    page.goto("/#thread/" + task["thread_id"])
    page.reload()
    expect(page.locator("#messages .sync-event")).to_contain_text("demo/billing#17")
    expect(page.locator("#messages .review-actions")).to_have_count(0)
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
        db.execute("INSERT INTO messages(task,run,role,text) VALUES (%s,%s,'external',%s)",
                   (run["task"], run["id"], "GitHub Pull Request: demo/billing#17 — docs: update the guide\nURL: https://github.com/demo/billing/pull/17"))
    store.finish(run, "completed", "First line\nSecond line\nThird line\nFourth line\nLast line")
    login(page, "thread/" + task["thread_id"])
    expect(page.locator("article.user .message-sender")).to_have_text("owner")
    expect(page.locator("article.sync-event .message-sender")).to_have_text("PR update")
    expect(page.locator(".sync-event .message-source")).to_have_text("GitHub channel")
    expect(page.get_by_role("link", name="View on GitHub")).to_have_attribute("href", "https://github.com/demo/billing/pull/17")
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


@pytest.mark.parametrize("width", [1440, 768, 375])
def test_refined_controls_and_activity(page, store, width, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    page.set_viewport_size({"width": width, "height": 900})
    owner = {"id": "owner", "ws": "workspace"}
    store.save_agent(owner, store.agents(owner)[0] | {"name": "Code Assistant"}, None)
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
    account.get_by_role("link", name="Personal Settings").click()
    expect(page).to_have_url(re.compile("#settings$"))
    expect(page.locator(".settings-card")).to_have_count(2)
    expect(page.locator("[data-sync-settings]")).to_have_count(0)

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


def test_workspace_static_urls_change_with_asset_content(page):
    """A fresh document must not reuse an older cached stylesheet or module."""
    import hashlib

    page.goto("/")
    assets = Path(__file__).resolve().parents[1] / "src/agentos/static"
    urls = page.locator("link[rel=stylesheet],script[type=module]").evaluate_all(
        "nodes => nodes.map(n => n.getAttribute('href') || n.getAttribute('src'))"
    )
    urls.extend(re.findall(r'from "(\./[^"]+)"', (assets / "workspace.js").read_text()))
    cb_html = page.request.get("/api/mcp/callback").text()
    urls.extend(re.findall(r'src="(/assets/[^"]+)"', cb_html))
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
        db.execute("INSERT INTO messages(task,run,role,text) VALUES (%s,%s,'external',%s)",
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


def test_markdown_rendering_unverified_report_and_checkpoint_rerun_controls(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    md_report = (
        "# Audit Report\n\n"
        "| Check | Status |\n"
        "| --- | --- |\n"
        "| Auth | `PASS` |\n\n"
        "<script>window.__xss = 1</script>\n"
        "<iframe src='https://evil.test'></iframe>\n"
        "[Unsafe](javascript:alert(1)) and [Safe](https://example.com/report)"
    )
    t1 = store.enqueue(owner, "Review security", "ui-md-1", agent="general")
    r1 = store.claim()
    store.finish(
        r1,
        "failed",
        "run_turn_limit",
        partial_text=md_report,
        failed_checkpoint_ref={"lease": r1["lease"], "checkpoint_id": "cp-1"},
    )

    login(page, "thread/" + t1["thread_id"])
    draft_article = page.locator("article.assistant.unverified-draft")
    expect(draft_article.locator("h1")).to_have_text("Audit Report")
    expect(draft_article.locator(".md-table table td code")).to_have_text("PASS")
    expect(draft_article.locator("script")).to_have_count(0)
    expect(draft_article.locator("iframe")).to_have_count(0)
    assert page.evaluate("() => window.__xss === undefined")
    links = draft_article.locator("a").evaluate_all("els => els.map(a => a.getAttribute('href'))")
    assert all(href.startswith("https://") for href in links) and "https://example.com/report" in links
    expect(draft_article.locator(".unverified-pill")).to_have_text("Unverified")
    expect(page.locator("#rerun-task")).to_be_visible()

    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith(f"/api/tasks/{t1['id']}/rerun")) as rerun_req:
        page.locator("#rerun-task").click()
    assert "request_id" in rerun_req.value.post_data_json
    expect(page.locator("[data-thread-status]")).to_have_attribute("data-thread-status", "queued")
    r1_rerun = store.claim()
    assert r1_rerun["task"] == t1["id"] and r1_rerun["mode"] == "rerun"
    store.finish(r1_rerun, "completed", "Audit verified.")

    # Write-outcome-unknown task hides rerun button and displays external-verification alert!
    t2 = store.enqueue(owner, "Mutate external", "ui-md-2", agent="general")
    r2 = store.claim()
    assert r2["task"] == t2["id"]
    store.finish(r2, "failed", "tool_outcome_unknown")
    page.goto("/#thread/" + t2["thread_id"])
    expect(page.locator("#rerun-task")).to_have_count(0)
    expect(page.locator(".rerun-blocked")).to_contain_text("Verify external state")


def test_grouped_nav_readonly_member_views_and_personal_settings(page, store, monkeypatch):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store.add_member("teammate", "test-only")
    login(page, "models")
    expect(page.locator("#models-link")).to_be_visible()
    # Admin registers a model connection, a system workspace_bearer server, and a personal bearer server
    resp = page.request.post(
        "/api/model-connections",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Shared GLM", "model": "glm-5.4", "base_url": "https://glm.example/v1", "api_key": "sk-secret-hide"},
    )
    assert resp.ok
    page.goto("/#connections")
    page.locator("[data-add-server]").click()
    form = page.locator("#register-mcp")
    form.locator("[name=name]").fill("Team Shared")
    form.locator("[name=url]").fill("https://shared.example/mcp")
    form.locator("[name=auth]").select_option("workspace_bearer")
    form.locator("[name=shared_token]").fill("secret-shared-pat")
    form.locator("[data-mcp-submit]").click()
    team_card = page.locator(".connection-card").filter(has_text="Team Shared")
    expect(team_card).to_be_visible()
    expect(team_card).to_contain_text("System")
    del_btn = team_card.locator(".connection-danger")
    assert contrast(del_btn) >= 4.5 and contrast(del_btn, "borderTopColor") >= 3
    icon_box = team_card.locator(".connection-icon").bounding_box()
    badges_box = team_card.locator(".connection-badges").bounding_box()
    assert badges_box["x"] > icon_box["x"] + icon_box["width"]

    pers_resp = page.request.post(
        "/api/mcp/servers",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Personal Bearer", "url": "https://personal-a.example/mcp", "auth": "bearer"},
    )
    assert pers_resp.ok
    pers_id = pers_resp.json()["id"]

    # Switch to ordinary member: verify 3 grouped sidebar sections in EN and zh-CN + read-only Platform & Agents views
    page.context.clear_cookies()
    page.reload()
    login(page, "agents", "teammate")
    expect(page.locator('[data-nav-group="workspace"] .nav-group-label')).to_have_text("Workspace")
    expect(page.locator('[data-nav-group="platform"] .nav-group-label')).to_have_text("Platform")
    expect(page.locator('[data-nav-group="personal"] .nav-group-label')).to_have_text("Personal")
    # Agents read-only for member: no Create/Edit buttons, #new redirects to #agents, Start still works
    expect(page.locator("#new-agent")).to_have_count(0)
    page.locator("[data-agent-card=general]").click()
    expect(page.locator("#start-agent")).to_be_visible()
    expect(page.locator('a[href^="#edit/"]')).to_have_count(0)
    page.goto("/#new")
    expect(page).to_have_url(re.compile("#agents$"))
    # Models read-only for member with zero secret disclosure
    page.locator("#models-link").click()
    expect(page.locator(".model-readonly")).to_contain_text("Shared GLM")
    expect(page.locator("form.model-connection")).to_have_count(0)
    assert "sk-secret-hide" not in page.content()
    # Connections read-only catalog without personal token form or empty action bar on system card
    page.locator("#connections-link").click()
    expect(page.locator("[data-add-server], [data-edit-server], [data-delete-server], .mcp-credential")).to_have_count(0)
    expect(page.locator(".connection-card").filter(has_text="Team Shared").locator(".connection-actions")).to_have_count(0)
    assert "secret-shared-pat" not in page.content()
    # Personal Settings shows account, language toggle, and only personal-scope MCP servers (no Personal Sync section)
    page.locator("#settings-link").click()
    expect(page.locator(".settings-card")).to_have_count(2)
    expect(page.locator("[data-sync-settings]")).to_have_count(0)
    expect(page.locator("[data-personal-server]")).to_have_count(1)
    expect(page.locator("[data-personal-server]")).to_contain_text("Personal Bearer")
    expect(page.locator(".mcp-credential")).to_have_attribute("data-server-url", "https://personal-a.example/mcp")
    # Switch language inside Personal Settings -> groups localize in place
    page.locator("#settings-locale").select_option("zh-CN")
    expect(page.locator('[data-nav-group="workspace"] .nav-group-label')).to_have_text("工作区")
    expect(page.locator('[data-nav-group="platform"] .nav-group-label')).to_have_text("平台配置")
    expect(page.locator('[data-nav-group="personal"] .nav-group-label')).to_have_text("个人")
    # While teammate's Personal Settings form is still open against personal-a.example, admin edits URL -> personal-b.example
    with store.connection(True) as db:
        db.execute("UPDATE mcp_servers SET url='https://personal-b.example/mcp' WHERE id=%s", (pers_id,))
    page.locator(".mcp-credential [name=token]").fill("stale-token-for-a")
    page.locator(".mcp-credential button").click()
    expect(page.locator("#notice")).to_be_visible()
    expect(page.locator("#notice")).to_contain_text("此 MCP 服务器配置已更新")
    # Form auto-reloaded the updated server URL in place after 409
    expect(page.locator(".mcp-credential")).to_have_attribute("data-server-url", "https://personal-b.example/mcp")
    with store.connection() as db:
        assert db.execute("SELECT COUNT(*) AS cnt FROM mcp_credentials WHERE server=%s", (pers_id,)).fetchone()["cnt"] == 0



def test_channels_admin_crud_yaml_member_view_and_channel_thread_ui(page, store, tmp_path, monkeypatch):
    from cryptography.fernet import Fernet

    from agentos.channels import ensure_channel_thread, load_channel_map

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    map_file = tmp_path / "channel-map.yaml"
    map_file.write_text(
        """
users:
  owner: alice
  gb1: gh-gb1
  gb2: gh-gb2
repositories:
  demo/billing:
    developers: [gb1]
    testers: [gb2]
  demo/payments:
    developers: [gb1]
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(map_file))
    store.add_member("gb1", "test-only")
    store.add_member("gb2", "test-only")
    store.add_member("outsider_dev", "test-only")

    login(page, "channels")
    expect(page.locator('[data-nav-group="platform"] #channels-link')).to_have_text("Channels")
    expect(page.locator("[data-channel-map-status=ok]")).to_be_visible()

    # Admin creates a GitHub polling Channel
    page.locator("[data-add-channel]").click()
    form = page.locator("#channel-form")
    expect(form).to_be_visible()
    expect(form.locator(".channel-helper-note")).to_contain_text("newly created PR/Issue threads")
    form.locator("[name=name]").fill("Engineering GitHub")
    form.locator("[name=trigger_handle]").fill("agent")
    form.locator("[name=interval_seconds]").fill("30")
    form.locator("[name=token]").fill("ghp_ui_secret_123")
    form.locator("[name=repositories]").fill("demo/billing\ndemo/payments")
    form.locator("[data-channel-submit]").click()

    card = page.locator("[data-channel-card]").filter(has_text="Engineering GitHub")
    expect(card).to_be_visible()
    expect(card.locator("[data-channel-repos]")).to_contain_text("demo/billing")
    expect(card.locator("[data-channel-repos]")).to_contain_text("demo/payments")
    assert "ghp_ui_secret_123" not in page.content()

    # Pause and resume Channel
    card.locator("[data-toggle-channel]").click()
    expect(card).to_contain_text("Paused")
    card.locator("[data-toggle-channel]").click()
    expect(card).to_contain_text("Enabled")

    # Localize to Simplified Chinese
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#channels-link")).to_have_text("渠道")
    expect(page.locator(".channels-page h1")).to_have_text("渠道")
    expect(card).to_contain_text("已启用")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")

    # Seed one canonical Channel PR thread and inspect as gb2
    with store.connection(True) as db:
        task_id, _ = ensure_channel_thread(
            db,
            store,
            ws="workspace",
            repo="demo/billing",
            item={
                "number": 17,
                "title": "Fix checkout totals",
                "body": "Rounds totals cleanly.",
                "user": {"login": "gh-gb1"},
                "pull_request": {"url": "https://api.github.com/repos/demo/billing/pulls/17"},
                "html_url": "https://github.com/demo/billing/pull/17",
            },
            snap=load_channel_map(),
            agent_id="general",
        )
        thread_id = db.execute("SELECT thread_id FROM tasks WHERE id=%s", (task_id,)).fetchone()["thread_id"]
        db.execute("UPDATE channel_threads SET github_state='merged' WHERE task=%s", (task_id,))

    # Switch to ordinary member gb2: sees ONLY demo/billing on #channels, read-only, no admin controls
    page.context.clear_cookies()
    page.reload()
    login(page, "channels", "gb2")
    expect(page.locator("[data-add-channel], [data-edit-channel], [data-delete-channel], [data-toggle-channel]")).to_have_count(0)
    expect(page.locator("[data-channel-map-status]")).to_have_count(0)
    gb2_card = page.locator("[data-channel-card]").filter(has_text="Engineering GitHub")
    expect(gb2_card.locator("[data-channel-repos]")).to_contain_text("demo/billing")
    expect(gb2_card.locator("[data-channel-repos]")).not_to_contain_text("demo/payments")

    page.goto("/#tasks")
    expect(page.locator('[data-task-row] [data-github-state="merged"]').first).to_contain_text("Merged")
    page.goto("/#router")
    expect(page.locator('.task-card [data-github-state="merged"]').first).to_contain_text("Merged")
    expect(page.locator('#conversation-tree [data-github-state="merged"]')).to_contain_text("Merged")
    # Open the Channel thread as gb2: sees external PR card, zero approval buttons, zero Invite button
    page.goto("/#thread/" + thread_id)
    expect(page.locator("#messages article.external")).to_contain_text("demo/billing#17")
    expect(page.locator('[data-github-state="merged"]').first).to_contain_text("Merged")
    expect(page.locator('[data-thread-status="completed"]')).to_be_visible()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator('[data-github-state="merged"]').first).to_contain_text("已合并")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    expect(page.locator("#messages .review-actions")).to_have_count(0)
    expect(page.locator("[data-invite]")).to_have_count(0)

    # Revoke gb2 from YAML -> #channels hides demo/billing and thread returns not found
    map_file.write_text(
        "users:\n  gb1: gh-gb1\n  gb2: gh-gb2\nrepositories:\n  demo/billing:\n    developers: [gb1]\n",
        encoding="utf-8",
    )
    page.goto("/#channels")
    expect(page.locator("[data-channel-card]")).to_have_count(0)
    expect(page.locator(".connection-empty")).to_be_visible()

    # Admin deletes the Channel cleanly
    page.context.clear_cookies()
    page.reload()
    login(page, "channels")
    page.on("dialog", lambda d: d.accept())
    page.locator("[data-delete-channel]").click()
    expect(page.locator("[data-channel-card]")).to_have_count(0)


def test_observability_dashboard_privacy_and_bilingual_turn_trace_inspector(
    page, store, tmp_path, monkeypatch
):
    import httpx
    from cryptography.fernet import Fernet

    from agentos import model_recovery
    from agentos.crypto import cipher as fernet_cipher
    from agentos.telemetry import RunTelemetry, compute_input_delta, new_span_id

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    cmap = tmp_path / "obs-ui-channels.yaml"
    cmap.write_text(
        "users:\n"
        "  owner: gh-owner\n"
        "  bob: gh-bob\n"
        "repositories:\n"
        "  demo/billing:\n"
        "    developers: [bob]\n"
        "  demo/secret-repo:\n"
        "    developers: []\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AGENTOS_CHANNEL_MAP", str(cmap))
    store.add_member("bob", "test-only")
    owner = {"id": "owner", "ws": "workspace"}

    # 1. Live streaming, XSS escaping, lease takeover attempt_reset, and persisted waterfall in #thread/<id>
    traced_task = store.enqueue(owner, "Inspect auth traces", "ui-obs-trace-1", agent="general")
    login(page, "thread/" + traced_task["thread_id"])

    jump_trace = page.locator("#jump-trace")
    assert_plain_action(jump_trace)
    # Confirm #send remains the sole #0473EA primary button inside #thread/<id>
    primary_in_thread = page.locator(".view.thread button, .view.thread .btn").evaluate_all(
        "els => els.filter(e => getComputedStyle(e).backgroundColor === 'rgb(4, 115, 234)').map(e => e.id)"
    )
    assert primary_in_thread == ["send"]

    jump_trace.click()
    inspector = page.locator("#turn-trace-inspector")
    expect(inspector).to_have_attribute("open", "")

    run_a = store.claim()
    assert run_a is not None
    tel_a = RunTelemetry.from_run(store, run_a)
    live_turn_a = new_span_id()
    # Wait briefly so the browser WebSocket subscription finishes its live_trace handshake
    page.wait_for_timeout(120)
    tel_a.emit_live(
        "turn_start",
        span_id=live_turn_a,
        parent_span_id=tel_a.root_span_id,
        stage="agent",
        model="glm-primary",
    )
    tel_a.emit_live(
        "reasoning_delta",
        span_id=live_turn_a,
        parent_span_id=tel_a.root_span_id,
        stage="agent",
        delta="流式推理进行中 <script>window.__trace_xss=1</script>",
    )
    tel_a.emit_live(
        "tool_start",
        span_id=new_span_id(),
        parent_span_id=live_turn_a,
        stage="agent",
        tool="grep",
    )
    expect(page.locator("#live-trace-stream")).to_contain_text("流式推理进行中")
    expect(page.locator("#live-trace-stream")).to_contain_text("<script>window.__trace_xss=1</script>")
    assert page.evaluate("() => window.__trace_xss === undefined")

    # Record Turn 1 on Worker A, expire lease, and reclaim on Worker B (triggers attempt_reset!)
    store.record_trace_span(
        run_a,
        span_id=live_turn_a,
        parent_span_id=tel_a.root_span_id,
        operation="chat",
        stage="agent",
        name="chat glm-attempt-1",
        status="ok",
        started_at=time.time() - 2.0,
        ended_at=time.time() - 1.5,
        attributes={"gen_ai.usage.input_tokens": 40, "gen_ai.usage.output_tokens": 10},
        payload={"reasoning_content": "Attempt 1 superseded thought"},
    )
    with store.connection(True) as db:
        db.execute("UPDATE runs SET lease_until = 1.0 WHERE id = %s", (run_a["id"],))
    run_b = store.claim()
    assert run_b is not None and run_b["attempts"] == 2
    tel_b = RunTelemetry.from_run(store, run_b)

    t0 = time.time() - 1.2
    chat_sid = new_span_id()
    sub_sid = new_span_id()
    grep_sid = new_span_id()
    pruned_sid = new_span_id()
    _, trunc_delta, is_trunc = compute_input_delta(
        [
            {"role": "system", "content": "sys"},
            {"role": "assistant", "content": "prev"},
            {"role": "user", "content": "预览前缀_UI_C7_" + ("长" * 20000)},
        ],
        2,
    )
    assert is_trunc is True
    store.record_trace_span(
        run_b,
        span_id=chat_sid,
        parent_span_id=tel_b.root_span_id,
        operation="chat",
        stage="fallback",
        name="chat glm-fallback",
        status="ok",
        started_at=t0,
        ended_at=t0 + 0.4,
        attributes={
            "gen_ai.usage.input_tokens": 200,
            "gen_ai.usage.output_tokens": 50,
            "gen_ai.usage.cache_read_input_tokens": 100,
            "agentos.timing.first_data_ms": 35,
            "agentos.timing.first_reasoning_ms": 40,
            "agentos.timing.first_content_ms": 180,
            "agentos.retry_count": 1,
            "agentos.fallback_used": True,
            "agentos.budget.remaining_calls": 79,
        },
        payload={
            "prior_message_count": 2,
            "input_delta": trunc_delta,
            "reasoning_content": "核查认证路径与空检索上下文",
            "truncated": is_trunc,
        },
    )
    store.record_trace_span(
        run_b,
        span_id=sub_sid,
        parent_span_id=chat_sid,
        operation="invoke_agent",
        stage="sub:specreviewer",
        name="invoke_agent specreviewer",
        status="ok",
        started_at=t0 + 0.41,
        ended_at=t0 + 0.7,
    )
    store.record_trace_span(
        run_b,
        span_id=grep_sid,
        parent_span_id=sub_sid,
        operation="execute_tool",
        stage="sub:specreviewer",
        name="grep",
        status="ok",
        started_at=t0 + 0.45,
        ended_at=t0 + 0.55,
        attributes={
            "agentos.vfs.path": "src/auth.py",
            "agentos.vfs.pattern": "401",
            "agentos.vfs.empty_result": True,
        },
        payload={"tool_args": {"path": "src/auth.py", "pattern": "401"}, "tool_result": "No matches found"},
    )
    store.record_trace_span(
        run_b,
        span_id=pruned_sid,
        parent_span_id=tel_b.root_span_id,
        operation="chat",
        stage="grader",
        name="chat glm-grader",
        status="ok",
        started_at=t0 + 0.75,
        ended_at=t0 + 0.95,
        payload={"reasoning_content": "Will simulate 30d payload pruning"},
    )
    with store.connection(True) as db:
        db.execute("DELETE FROM trace_payloads WHERE span_id = %s", (pruned_sid,))
    store.finish(run_b, "completed", "Observability report complete.")

    expect(page.locator("#messages .assistant")).to_contain_text("Observability report complete.")
    expect(page.locator(".progress-dots")).to_have_count(0)
    expect(inspector).to_contain_text("50%")
    expect(inspector.locator('[data-trace-anomaly="empty_result"]')).to_have_text("Empty result")
    expect(inspector.locator('[data-trace-anomaly="retry"]')).to_have_text("Retried ×1")
    expect(inspector.locator('[data-trace-anomaly="fallback"]')).to_have_text("Fallback model")
    assert contrast(inspector.locator('[data-trace-anomaly="empty_result"]')) >= 4.5

    # Expand payload & pruned notice, plus superseded Attempt #1
    chat_payload = page.locator(f"#trace-payload-{chat_sid}")
    chat_payload.locator("summary").click()
    expect(chat_payload).to_contain_text("Truncated at 16 KB")
    expect(chat_payload).to_contain_text("预览前缀_UI_C7_")
    expect(chat_payload).to_contain_text("核查认证路径与空检索上下文")
    expect(chat_payload).to_contain_text("Incremental input delta (+1 messages after 2 prior)")

    pruned_payload = page.locator(f"#trace-payload-{pruned_sid}")
    pruned_payload.locator("summary").click()
    expect(pruned_payload).to_contain_text("30-day retention window")

    sup_btn = inspector.locator("[data-toggle-superseded]")
    expect(sup_btn).to_have_attribute("aria-expanded", "false")
    sup_btn.click()
    expect(sup_btn).to_have_attribute("aria-expanded", "true")
    expect(inspector).to_contain_text("Attempt #1 · Superseded")
    expect(inspector).to_contain_text("chat glm-attempt-1")

    # Preserve open drawer, open payload, and unsent draft across language switches & #settings round-trip
    page.locator("#composer").fill("保留未发送草稿")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(inspector).to_have_attribute("open", "")
    expect(chat_payload).to_have_attribute("open", "")
    expect(page.locator("#composer")).to_have_value("保留未发送草稿")
    expect(inspector.locator('[data-trace-anomaly="empty_result"]')).to_have_text("空检索结果")
    expect(inspector.locator('[data-trace-anomaly="retry"]')).to_have_text("已重试 ×1")
    expect(inspector.locator('[data-trace-anomaly="fallback"]')).to_have_text("已切换备用模型")

    page.locator("#settings-link").click()
    page.locator("#settings-locale").select_option("en")
    page.goto("/#thread/" + traced_task["thread_id"])
    expect(inspector).to_have_attribute("open", "")
    expect(chat_payload).to_have_attribute("open", "")
    expect(page.locator("#composer")).to_have_value("保留未发送草稿")

    # Legacy untraced run renders graceful empty notice
    legacy_task = store.enqueue(owner, "Legacy untraced run", "ui-obs-legacy-1", agent="general")
    legacy_run = store.claim()
    assert legacy_run is not None
    with store.connection(True) as db:
        db.execute("DELETE FROM trace_spans WHERE run = %s", (legacy_run["id"],))
    store.finish(legacy_run, "completed", "Legacy done.")
    with store.connection(True) as db:
        db.execute("DELETE FROM trace_spans WHERE run = %s", (legacy_run["id"],))
    page.goto("/#thread/" + legacy_task["thread_id"])
    page.locator("#jump-trace").click()
    expect(page.locator("#turn-trace-inspector")).to_contain_text(
        "Detailed per-turn trace spans were not recorded for this run."
    )

    # 2. #observability platform view: Worker heartbeats, active_run privacy, cooldowns, and YAML-filtered Channels
    now_ts = time.time()
    bob_user = {"id": store.login("bob", "test-only", None)[1]["id"], "ws": "workspace", "username": "bob"}
    bob_task = store.enqueue(bob_user, "Bob private task", "ui-bob-priv-1", agent="general")
    with store.connection(True) as db:
        bob_run_id = str(
            db.execute("SELECT id FROM runs WHERE task = %s", (bob_task["id"],)).fetchone()["id"]
        )
        db.execute(
            "UPDATE runs SET state = 'running', lease = 'lb1', lease_until = %s WHERE id = %s",
            (now_ts + 120.0, bob_run_id),
        )
        db.execute("UPDATE tasks SET status = 'running' WHERE id = %s", (bob_task["id"],))
        db.execute(
            """INSERT INTO worker_heartbeats (
                   worker_id, instance, hostname, pid, managed, state, active_run, started_at, last_seen
               ) VALUES
               ('vm-a', 'inst-1', 'worker-host', 4242, TRUE, 'busy', %s, %s, %s),
               ('crashed-60s', 'inst-2', 'dead-host', 9999, FALSE, 'busy', NULL, %s, %s)""",
            (bob_run_id, now_ts - 20.0, now_ts, now_ts - 120.0, now_ts - 65.0),
        )
        for cid, cname, crepo in (
            ("ch_ui_1", "BillingChannel", "demo/billing"),
            ("ch_ui_2", "SecretChannel", "demo/secret-repo"),
        ):
            db.execute(
                """INSERT INTO event_channels (
                       id, ws, provider, name, agent_id, trigger_handle, events, repositories,
                       secret, secret_revision, interval_seconds, enabled, next_due, last_sync, created
                   ) VALUES (%s, 'workspace', 'github', %s, 'general', 'agent', '["pr_mention"]'::jsonb,
                             %s::jsonb, %s, 'rev1', 60, TRUE, %s, %s, %s)""",
                (
                    cid,
                    cname,
                    f'["{crepo}"]',
                    fernet_cipher().encrypt(b"ghp_ui_obs_pat_999"),
                    now_ts + 60.0,
                    now_ts - 5.0,
                    now_ts - 60.0,
                ),
            )
    q_resp = httpx.Response(
        402,
        json={"error": {"message": "insufficient credit"}},
        request=httpx.Request("POST", "https://glm.example/v1/chat/completions"),
    )
    q_exc = httpx.HTTPStatusError("402", request=q_resp.request, response=q_resp)
    run_cd = {"ws": "workspace", "revision": None, "model": "glm-5.4"}
    model_recovery.open_cooldown(
        store,
        model_recovery.binding_scope(run_cd, "https://glm.example/v1", "sk-hidden"),
        q_exc,
        run=run_cd,
    )

    # Uninvited admin (`owner`) opens #observability -> sees Busy worker WITHOUT bob_run_id!
    page.locator("#observability-link").click()
    expect(page.locator("[data-observability-page] h1")).to_have_text("Observability")
    vm_row = page.locator('[data-obs-worker-row="vm-a"]')
    expect(vm_row.locator('[data-worker-state="busy"]')).to_have_text("Busy")
    expect(vm_row).to_contain_text("Active run (private)")
    assert bob_run_id not in page.content()
    stale_row = page.locator('[data-obs-worker-row="crashed-60s"]')
    expect(stale_row.locator('[data-worker-state="stale"]')).to_have_text("Stale")
    assert contrast(vm_row.locator('[data-worker-state="busy"]')) >= 4.5
    assert contrast(stale_row.locator('[data-worker-state="stale"]')) >= 4.5
    expect(page.locator("[data-obs-cooldowns]")).to_contain_text("glm-5.4")
    expect(page.locator('[data-obs-channel-row="BillingChannel"]')).to_be_visible()
    expect(page.locator('[data-obs-channel-row="SecretChannel"]')).to_be_visible()

    # Non-admin `bob` opens #observability -> read-only, no bob_run_id, sees ONLY BillingChannel
    page.context.clear_cookies()
    page.reload()
    login(page, "observability", "bob")
    expect(page.locator(".read-only-note")).to_be_visible()
    expect(page.locator('[data-obs-worker-row="vm-a"]')).to_contain_text("Active run (private)")
    assert bob_run_id not in page.content()
    expect(page.locator('[data-obs-channel-row="BillingChannel"]')).to_be_visible()
    expect(page.locator('[data-obs-channel-row="SecretChannel"]')).to_have_count(0)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#observability-link")).to_have_text("可观测性")
    expect(page.locator("[data-observability-page] h1")).to_have_text("可观测性")
    expect(page.locator('[data-obs-worker-row="vm-a"] [data-worker-state="busy"]')).to_have_text("忙碌")

    # Bob invites owner to bob_task -> invited admin `owner` refreshes #observability and sees bob_run_id link!
    store.invite(bob_user, bob_task["thread_id"], "owner")
    page.context.clear_cookies()
    page.reload()
    login(page, "observability", "owner")
    expect(page.locator(f'[data-active-run="{bob_run_id}"]')).to_be_visible()


def test_trace_explorer_links_filters_and_comparison(page, store):
    from test_trace_explorer import finish, new, reply

    owner = {"ws": "workspace", "id": "owner"}
    first = new(store, owner, "Calendar <b>example</b>")
    older = finish(store, 2, 250, "waiting")
    reply(store, owner, first)
    finish(store, 1, 500)
    for name in ("Budget", "Restaurants"):
        new(store, owner, name)
        finish(store, 1, 1000)
    login(page, "observability")
    area = page.locator("#trace-explorer")
    expect(area).to_be_visible(timeout=4000)
    rows = area.locator("[data-trace-row]")
    expect(rows).to_have_count(3)
    children = area.locator("[data-trace-child]")
    expect(children).to_have_count(0)
    field = page.locator("#trace-search")
    field.fill("calendar")
    field.press("Enter")
    expect(rows).to_have_count(1)
    toggle = rows.first.locator("[data-toggle-task]")
    expect(toggle).to_contain_text("<b>example</b>")
    expect(rows.first.locator(".obs-pill")).to_have_text("Completed")
    expect(rows.first).to_contain_text("360")
    toggle.click()
    expect(toggle).to_have_attribute("aria-expanded", "true")
    expect(children).to_have_count(2)
    expect(children.locator("a")).to_have_text(["Run 1", "Run 2"])
    expect(children.locator(".obs-pill")).to_have_text(["Waited for reply", "Completed"])
    expect(children.locator("input")).to_have_count(0)
    expect(area.locator(".te-list input")).to_have_count(1)
    rows.first.locator("input").check()
    expect(children).to_have_count(2)
    toggle.click()
    expect(children).to_have_count(0)
    expect(page.locator("#compare-traces")).to_be_disabled()
    field.fill("Unknown-999")
    field.press("Enter")
    expect(rows).to_have_count(0)
    area.locator("[data-trace-action=reset]").click()
    expect(rows).to_have_count(3)
    rows.nth(0).locator("input").check()
    rows.nth(1).locator("input").check()
    page.locator("#compare-traces").click()
    table = page.locator("#trace-comparison")
    expect(table.locator("thead a")).to_have_count(3)
    expect(table.locator('[data-metric="runs"] td')).to_have_text(["2", "1", "1"])
    expect(table.locator('[data-metric="task_status"] td').first).to_have_text("Completed")
    expect(table.locator('[data-metric="turns"] td')).to_have_text(["3", "1", "1"])
    expect(table.locator('[data-metric="tokens"] td')).to_have_text(["360", "120", "120"])
    expect(table.locator('[data-metric="duration_ms"] td').first).to_contain_text("750")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(table).to_contain_text("模型轮数")
    expect(table.locator("thead a")).to_have_count(3)
    table.locator("[data-remove-task]").last.click()
    expect(table.locator("thead a")).to_have_count(2)
    area.locator("[data-trace-action=clear]").click()
    expect(table).to_have_count(0)
    field.fill(older["trace_id"])
    field.press("Enter")
    expect(rows).to_have_count(1)
    expect(rows.first.locator(".obs-pill")).to_have_text("已完成")
    expect(children).to_have_count(2)
    match = area.locator("[data-trace-child].te-hit")
    expect(match).to_contain_text(older["trace_id"])
    expect(match).to_contain_text("当时等待回复")
    match.locator("a").click()
    card = page.locator(f'[data-trace-run="{older["id"]}"]')
    expect(card.locator("h3")).to_contain_text("当时等待回复")
    expect(page.locator("#turn-trace-inspector > summary")).to_contain_text("已完成")
    expect(page.locator("#turn-trace-inspector")).to_have_attribute("open", "")
    expect(card).to_be_in_viewport()
    page.reload()
    expect(card).to_be_in_viewport()
    page.go_back()
    expect(area).to_be_visible()
    page.set_viewport_size({"width": 390, "height": 844})
    expect(area.locator("#trace-search")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_trace_explorer_updates_expanded_task_after_reply(page, store):
    from test_trace_explorer import finish, new, reply

    owner = {"ws": "workspace", "id": "owner"}
    task = new(store, owner, "Check the forecast")
    finish(store, 1, 250, "waiting")
    login(page, "observability")
    row = page.locator("[data-trace-row]")
    expect(row.locator(".obs-pill")).to_have_text("Waiting for your reply")
    row.locator("[data-toggle-task]").click()
    runs = page.locator("[data-trace-child]")
    expect(runs.locator(".obs-pill")).to_have_text("Waiting for your reply")
    reply(store, owner, task)
    finish(store, 1, 500)
    expect(row.locator(".obs-pill")).to_have_text("Completed")
    expect(runs.locator(".obs-pill")).to_have_text(["Waited for reply", "Completed"])
    page.set_viewport_size({"width": 390, "height": 844})
    expect(row.locator(".obs-pill")).to_be_in_viewport(ratio=1)
    expect(runs.first.locator(".obs-pill")).to_be_in_viewport(ratio=1)


def test_trace_explorer_paging_and_refresh(page, store):
    for i in range(12):
        enqueue(store, f"Trial {i} with a long title to test a narrow mobile comparison view")
    login(page, "observability")
    rows = page.locator("[data-trace-row]")
    expect(rows).to_have_count(10)
    rows.first.locator("input").check()
    page.locator('[data-trace-action="next"]').click()
    expect(rows).to_have_count(2)
    rows.first.locator("input").check()
    page.locator("#compare-traces").click()
    expect(page.locator("#trace-comparison thead a")).to_have_count(2)
    page.locator("[data-refresh-observability]").click()
    expect(page.locator("#trace-comparison thead a")).to_have_count(2)
    page.locator('[data-trace-action="prev"]').click()
    expect(rows).to_have_count(10)
    expect(rows.first.locator("input")).to_be_checked()
    rows.nth(1).locator("input").check()
    expect(page.locator("#trace-comparison thead a")).to_have_count(3)
    page.locator('#trace-filters [name=state]').select_option("failed")
    expect(rows).to_have_count(0)
    page.locator('[data-trace-action="reset"]').click()
    expect(rows).to_have_count(10)
    page.set_viewport_size({"width": 390, "height": 844})
    table = page.locator("#trace-comparison")
    visible_right = table.locator("..").bounding_box()
    cell = table.locator('[data-metric="runs"] td').first.bounding_box()
    assert cell["x"] + cell["width"] <= visible_right["x"] + visible_right["width"]


def test_execution_report_and_step_table(page, store):
    from test_trace_explorer import finish, new, reply

    owner = {"ws": "workspace", "id": "owner"}
    first = new(store, owner, "PR 17 earlier")
    older = finish(store, 2, 250, "waiting")
    reply(store, owner, first)
    finish(store, 1, 500)
    new(store, owner, "PR 17 later")
    finish(store, 1, 700)
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created,github_state)
               VALUES('workspace','github','demo/billing',17,'pr',%s,0,'merged')""", (first["id"],)
        )
        row = db.execute(
            """SELECT span_id FROM trace_spans WHERE run=%s AND operation='chat'
               ORDER BY started_at LIMIT 1""", (older["id"],)
        ).fetchone()
        db.execute(
            """UPDATE trace_spans SET duration_ms=125,
               attributes='{"gen_ai.request.model":"test-max","gen_ai.usage.input_tokens":100,
               "gen_ai.usage.output_tokens":20,"gen_ai.usage.cache_read_input_tokens":25}'
               WHERE span_id=%s""", (row["span_id"],)
        )
        db.execute(
            """INSERT INTO trace_spans
               (created,span_id,trace_id,parent_span_id,task,run,ws,lease,attempt,
                operation,stage,name,status,started_at)
               SELECT created,'test-failed-tool',trace_id,span_id,task,run,ws,lease,attempt,
                      'execute_tool','agent','get_pr_diff','error',started_at+0.01
               FROM trace_spans WHERE span_id=%s""", (row["span_id"],)
        )
    login(page, "observability")
    checks = page.locator("[data-trace-task]")
    expect(page.locator('[data-trace-row] [data-github-state="merged"]')).to_contain_text("Merged")
    checks.nth(1).check()
    page.locator("#compare-runs").click(timeout=4000)
    rows = page.locator("#run-report tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.first).to_contain_text("Waited for reply")
    expect(rows.first).to_contain_text("240")
    checks.first.check()
    expect(rows).to_have_count(3)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#run-report")).to_contain_text("模型轮数")
    rows.first.locator("a").click()
    expect(page).to_have_url(page.url.split("#")[0] + "#thread/" + first["thread_id"] + "?trace=" + older["trace_id"])
    steps = page.locator("[data-linked-run] .step-report")
    expect(steps.locator("tbody tr")).to_have_count(2)
    expect(steps).to_contain_text("125ms")
    expect(steps).to_contain_text("test-max")
    expect(steps).to_contain_text("get_pr_diff")
    expect(steps.locator("tbody tr").first).to_contain_text("1 / 1")
    expect(steps.locator("tbody tr").last).to_contain_text("—")
    expect(steps).not_to_contain_text("sensitive-preview")
    page.set_viewport_size({"width": 390, "height": 844})
    assert steps.evaluate("e => e.scrollWidth > e.clientWidth && e.clientWidth <= 390")


def test_watchdog_wait_banner_localized_options_and_ask_user_isolation(page, store, browser):
    wd_task = enqueue(store, "Enforced Watchdog task")
    wd_run = store.claim()
    store.trace(
        wd_run,
        "watchdog_child_returned",
        {"stage": "sub:spec1", "decision_id": "wd_child_1", "reason": "repeat_read"},
    )
    store.finish(
        wd_run,
        "waiting",
        "Watchdog paused execution because `repeat_error` persisted after wrap-up guidance.",
        checkpoint_ref={"lease": wd_run["lease"], "checkpoint_id": "cp-ui-wd"},
        interrupt_id="intr-ui-wd",
        question_options=["Continue", "Finish with available evidence"],
        pending_questions=[
            {
                "question_id": "q-ui-wd",
                "interrupt_id": "intr-ui-wd",
                "kind": "watchdog",
                "text": "Watchdog paused execution because `repeat_error` persisted after wrap-up guidance.",
                "options": ["Continue", "Finish with available evidence"],
                "option_defs": [
                    {"value": "Continue", "label_key": "wdOptContinue"},
                    {"value": "Finish with available evidence", "label_key": "wdOptFinishEvidence"},
                ],
                "watchdog": {
                    "decision_id": "wd_pause_1",
                    "reason": "repeat_error",
                    "reasons": ["repeat_error"],
                    "observed_value": 3,
                    "threshold": 3,
                },
            }
        ],
        watchdog_summary={
            "coverage": "full",
            "policy_version": "v1",
            "worker_mode": "enforce",
            "mode": "enforce",
            "observed_count": 0,
            "action_count": 3,
            "highest_action": "pause",
            "primary_reason": "repeat_error",
            "outcome": "waiting",
            "decision_id": "wd_pause_1",
            "paused": True,
            "last_event_at": 1700000000.0,
        },
    )

    ask_task = enqueue(store, "Ordinary ask_user task")
    ask_run = store.claim()
    store.finish(
        ask_run,
        "waiting",
        "Choose deployment target:",
        checkpoint_ref={"lease": ask_run["lease"], "checkpoint_id": "cp-ui-ask"},
        interrupt_id="intr-ui-ask",
        question_options=["Continue", "Staging only"],
    )

    login(page, "thread/" + wd_task["thread_id"])
    # Second window of the same user for live two-window synchronization
    second_ctx = browser.new_context(base_url=page.url.split("#")[0].rstrip("/"))
    second_page = second_ctx.new_page()
    try:
        login(second_page, "thread/" + wd_task["thread_id"])

        # Diagnostics collapsed by default
        assert not page.locator("#execution-log").evaluate("el => el.open")
        assert not page.locator("#turn-trace-inspector").evaluate("el => el.open")
        assert not page.locator("#calls").evaluate("el => el.open")

        banner = page.locator("[data-watchdog-wait]")
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("Watchdog paused")
        expect(banner).to_contain_text("Repeated tool error")
        trace_link = banner.locator("[data-watchdog-trace-link]")
        expect(trace_link).to_be_visible()

        # Type an unsent draft, then switch to zh-CN in place
        page.locator("#composer").fill("My custom recovery draft")
        page.locator("#account-toggle").click()
        page.locator("#locale").select_option("zh-CN")
        expect(page.locator("html")).to_have_attribute("lang", "zh-CN")
        expect(page.locator("#composer")).to_have_value("My custom recovery draft")

        # Watchdog diagnosis, buttons, and Execution log translate immediately
        expect(banner).to_contain_text("看门狗已暂停")
        expect(banner).to_contain_text("重复工具报错")
        wd_buttons = page.locator("[data-question='q-ui-wd'] button")
        expect(wd_buttons.nth(0)).to_contain_text("继续尝试")
        expect(wd_buttons.nth(1)).to_contain_text("基于现有证据收敛回答")

        page.locator("#jump-log").click()
        expect(page.locator("#execution-log")).to_contain_text("看门狗暂停等待指示")
        expect(page.locator("#execution-log")).to_contain_text("看门狗提前收回受阻子代理")

        # Verify ordinary ask_user options stay verbatim untranslated even when "Continue" appears!
        page.goto("/#thread/" + ask_task["thread_id"])
        ask_buttons = page.locator(".reply-choices button")
        expect(ask_buttons.nth(0)).to_have_text("Continue")
        expect(ask_buttons.nth(1)).to_have_text("Staging only")

        # Return to Watchdog thread, verify draft preserved, and submit localized button via keyboard Enter -> sends canonical English!
        page.goto("/#thread/" + wd_task["thread_id"])
        expect(page.locator("#composer")).to_have_value("My custom recovery draft")
        second_btn = page.locator("[data-question='q-ui-wd'] button").nth(1)
        second_btn.focus()
        with page.expect_response(
            lambda r: r.url.endswith(f"/api/threads/{wd_task['thread_id']}/messages")
            and r.request.method == "POST"
        ) as sent_resp:
            page.keyboard.press("Enter")
        assert sent_resp.value.status == 200
        assert sent_resp.value.request.post_data_json["text"] == "Finish with available evidence"

        # Both windows update to show the canonical user instruction and queued status, then completion after Worker restart/claim
        expect(second_page.locator("#messages article.user")).to_have_count(2)
        expect(second_page.locator("#messages article.user").nth(1)).to_contain_text(
            "Finish with available evidence"
        )
        resumed_run = store.claim()
        assert resumed_run is not None
        store.finish(resumed_run, "completed", "Finished cleanly after Watchdog resumption.")
        expect(second_page.locator("#messages")).to_contain_text(
            "Finished cleanly after Watchdog resumption."
        )
    finally:
        second_ctx.close()


def test_observability_watchdog_drift_filters_badges_and_replay_ui(page, store):
    import time as _time
    from uuid import uuid4

    from agentos.watchdog import RunWatchdogCollector

    now = _time.time()
    owner = {"ws": "workspace", "id": "owner"}

    # Mixed-mode live Workers (`enforce` and `observe`)
    store.upsert_worker_heartbeat(
        worker_id="worker-enf",
        instance="inst-1",
        hostname="host-a",
        pid=2001,
        managed=True,
        state="idle",
        active_run=None,
        started_at=now - 30,
        watchdog_mode="enforce",
        now=now - 2,
    )
    store.upsert_worker_heartbeat(
        worker_id="worker-obs",
        instance="inst-2",
        hostname="host-b",
        pid=2002,
        managed=False,
        state="idle",
        active_run=None,
        started_at=now - 30,
        watchdog_mode="observe",
        now=now - 3,
    )

    # Task 1: Historical Watchdog pause (Run 1) later completed (Run 2)
    t_paused = store.enqueue(owner, "Paused PR Investigation", uuid4().hex, agent="general")
    r_p1 = store.claim()
    col_p1 = RunWatchdogCollector(
        run_id=r_p1["id"], worker_mode="enforce", main_effective_mode="enforce"
    )
    col_p1.record_confirmed_action(
        decision_id="wd_dec_link_1",
        action="pause",
        reason="repeat_error",
        stage="agent",
        timestamp=now - 120,
    )
    store.record_trace_span(
        r_p1,
        span_id="c100000000000001",
        parent_span_id=r_p1["root_span_id"],
        operation="chat",
        stage="agent",
        name="chat wd",
        status="ok",
        started_at=now - 125,
        attributes={
            "gen_ai.request.model": "wd-m",
            "gen_ai.usage.input_tokens": 500,
            "gen_ai.usage.output_tokens": 20,
            "agentos.watchdog.delivered_action": "wrap_up",
            "agentos.watchdog.slow_call": True,
        },
    )
    store.finish(
        r_p1,
        "waiting",
        "Paused for instruction",
        checkpoint_ref={"lease": r_p1["lease"], "checkpoint_id": "cp-obs-1"},
        interrupt_id="intr-obs-1",
        question_options=["Continue", "Finish with available evidence"],
        pending_questions=[
            {
                "question_id": "q-obs-1",
                "interrupt_id": "intr-obs-1",
                "kind": "watchdog",
                "text": "Paused for instruction",
                "options": ["Continue", "Finish with available evidence"],
                "watchdog": {
                    "decision_id": "wd_dec_link_1",
                    "reason": "repeat_error",
                    "observed_value": 3,
                    "threshold": 3,
                    "evidence_span_ids": ["c100000000000001"],
                },
            }
        ],
        watchdog_summary=col_p1.summary(),
    )
    store.enqueue(owner, "Continue", uuid4().hex, thread=t_paused["thread_id"], question="q-obs-1")
    r_p2 = store.claim()
    store.finish(
        r_p2,
        "completed",
        "Completed after resume",
        watchdog_summary=RunWatchdogCollector(
            run_id=r_p2["id"], worker_mode="enforce", main_effective_mode="enforce"
        ).summary(),
    )

    # Task 2: Observed-only task with 3 repeat_error spans in `observe` mode
    store.enqueue(owner, "Observed Loop Candidate", uuid4().hex, agent="general")
    r_obs = store.claim()
    for idx in (1, 2, 3):
        cs = f"c20000000000000{idx}"
        ts = f"t20000000000000{idx}"
        store.record_trace_span(
            r_obs,
            span_id=cs,
            parent_span_id=r_obs["root_span_id"],
            operation="chat",
            stage="agent",
            name="chat obs",
            status="ok",
            started_at=now - 60 + idx,
            attributes={"gen_ai.usage.input_tokens": 400, "gen_ai.usage.output_tokens": 15},
        )
        store.record_trace_span(
            r_obs,
            span_id=ts,
            parent_span_id=cs,
            operation="execute_tool",
            stage="agent",
            name="read_repo",
            status="error",
            error_code="tool_http_404",
            started_at=now - 60 + idx + 0.1,
            attributes={
                "gen_ai.tool.name": "read_repo",
                "agentos.watchdog.call_order": 0,
                "agentos.watchdog.target_label": "t#1",
                "agentos.watchdog.outcome_label": "o#1",
                "agentos.watchdog.immutable_read": True,
                "agentos.watchdog.polling": False,
            },
        )
    col_obs = RunWatchdogCollector(
        run_id=r_obs["id"], worker_mode="observe", main_effective_mode="observe"
    )
    col_obs.record_observation(
        decision_id="wd_obs_ui_1",
        reason="repeat_error",
        stage="agent",
        timestamp=now - 50,
    )
    store.finish(r_obs, "completed", "Done in observe", watchdog_summary=col_obs.summary())

    login(page, "observability")

    # 1. Worker mode badges + 24h Watchdog cards (mixed-mode drift banner retired)
    expect(page.locator("[data-watchdog-mixed-alert]")).to_have_count(0)
    expect(
        page.locator('[data-obs-worker-row="worker-enf"] [data-worker-watchdog-mode="enforce"]')
    ).to_be_visible()
    expect(
        page.locator('[data-obs-worker-row="worker-obs"] [data-worker-watchdog-mode="observe"]')
    ).to_be_visible()
    expect(page.locator('[data-obs-gauge="watchdog_paused_24h"]')).to_contain_text("1")
    expect(page.locator('[data-obs-gauge="watchdog_observed_24h"]')).to_contain_text("1")

    # 2. Filter Trace Explorer by Watchdog `paused`, `intervened`, and `observed`, and switch language in place
    wd_select = page.locator('#trace-filters [name="watchdog"]')
    wd_select.select_option("paused")
    expect(page.locator("[data-trace-row]")).to_have_count(1)
    expect(page.locator("[data-trace-row]").first).to_contain_text("Paused PR Investigation")
    expect(page.locator("[data-trace-row]").first.locator(".wd-badge")).to_contain_text("WD Paused")

    wd_select.select_option("observed")
    expect(page.locator("[data-trace-row]")).to_have_count(1)
    expect(page.locator("[data-trace-row]").first).to_contain_text("Observed Loop Candidate")

    # Switch to zh-CN while filter is active -> filter & results preserved, labels translate
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(wd_select).to_have_value("observed")
    expect(page.locator("[data-trace-row]").first.locator(".wd-badge")).to_contain_text("看门狗观测")

    # 3. Direct decision deep-link `#thread/<thread>?trace=<trace>&decision=wd_dec_link_1` highlights decision & step markers
    page.goto(
        f"/#thread/{t_paused['thread_id']}?trace={r_p1['trace_id']}&decision=wd_dec_link_1"
    )
    expect(page.locator("#turn-trace-inspector")).to_have_attribute("open", "")
    linked_dec = page.locator('[data-watchdog-decision="wd_dec_link_1"]')
    expect(linked_dec).to_be_visible()
    expect(linked_dec).to_have_class(re.compile(r"is-linked"))
    expect(page.locator("[data-linked-run] .step-report")).to_contain_text("收敛总结")
    # Simulated Replay Watchdog button/panel is retired
    expect(page.locator("[data-watchdog-replay]")).to_have_count(0)
    expect(page.locator("[data-watchdog-replay-panel]")).to_have_count(0)

    # Mobile responsive check (390px) -> zero horizontal page overflow
    page.goto("/#observability")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 1")


def test_general_tools_grouped_editor_uploads_media_progress_and_rename_ui(
    page, store, monkeypatch, tmp_path
):
    from cryptography.fernet import Fernet

    import agentos.mcp_connections as mcp

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store.add_member("bea", "test-only")

    # Seed an MCP server with resources, markup description, and missing description
    login(page, "connections")
    expect(page.locator("[data-add-server]")).to_be_visible()
    srv_resp = page.request.post(
        "/api/mcp/servers",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Docs & Markup", "url": "http://127.0.0.1:5190/res", "auth": "anonymous"},
    )
    assert srv_resp.ok
    srv_id = srv_resp.json()["id"]
    mcp.replace_catalog(
        store,
        srv_id,
        [
            {
                "name": "markup_op",
                "description": "<b>unsafe markup</b> & long text " + ("word " * 20),
                "inputSchema": {"type": "object"},
            },
            {
                "name": "silent_op",
                "description": "",
                "inputSchema": {"type": "object"},
            },
        ],
        None,
        supports_resources=True,
    )

    # 1. Model connection input_media checkboxes (Admin)
    page.goto("/#models")
    mform = page.locator("form.model-connection").last
    expect(mform).to_be_visible()
    mform.locator("[name=name]").fill("Multimodal Studio")
    mform.locator("[name=base_url]").fill("https://studio.model.local/v1")
    mform.locator("[name=model]").fill("studio-mm-1")
    mform.locator('input[name="input_media"][value="image"]').check()
    mform.locator('select[name="pdf_mode"]').select_option("pdf")
    mform.locator("button.primary-action").click()
    expect(page.locator("details.model-card > summary").filter(has_text="Multimodal Studio")).to_be_visible()

    # 2. Create Agent screen: 5 checked capability groups, files_write -> files_read lock, external/resource unchecked, inert markup, missing-desc fallback, 360px & 390px layout
    page.goto("/#new")
    expect(page.locator('#tool-choices input[name="capability_groups"]:checked')).to_have_count(5)
    expect(page.locator('#tool-choices input[name="tools"]:checked')).to_have_count(0)
    expect(page.locator("#tool-choices")).to_contain_text("<b>unsafe markup</b>")
    assert page.locator("#tool-choices b", has_text="unsafe markup").count() == 0
    expect(page.locator("#tool-choices")).to_contain_text("No description provided by this tool source.")
    expect(page.locator("#tool-choices")).to_contain_text("Docs & Markup · Resources")

    # While files_write is checked, files_read is checked & disabled with lock explanation;
    # unchecking files_write enables files_read, and re-checking files_write checks & locks files_read again!
    fr_box = page.locator('#tool-choices input[name="capability_groups"][value="files_read"]')
    fw_box = page.locator('#tool-choices input[name="capability_groups"][value="files_write"]')
    expect(fr_box).to_be_disabled()
    expect(page.locator("[data-files-read-lock]")).to_be_visible()
    fw_box.uncheck()
    expect(fr_box).to_be_enabled()
    expect(page.locator("[data-files-read-lock]")).to_be_hidden()
    fr_box.uncheck()
    fw_box.check()
    expect(fr_box).to_be_checked()
    expect(fr_box).to_be_disabled()
    expect(page.locator("[data-files-read-lock]")).to_be_visible()

    # 360px and 390x844 mobile checks on grouped capability editor -> no horizontal page overflow
    page.set_viewport_size({"width": 360, "height": 800})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
    page.set_viewport_size({"width": 1280, "height": 860})

    # Save Agent with resource grant
    res_box = page.locator(f'#tool-choices input[name="tools"][value="builtin:mcp_resources:{srv_id}:1"]')
    res_box.check()
    page.locator("#definition [name=name]").fill("Resource & Media Assistant")
    page.locator("#definition [name=instructions]").fill("Help with files and titles.")
    page.locator("#save-agent").click()
    expect(page.locator("h1")).to_have_text("Resource & Media Assistant")
    expect(page.locator(".readonly-tool-list").nth(1)).to_contain_text("Docs & Markup · Resources")

    # 3. Composer upload: valid .txt + invalid .exe -> switch language while error is visible -> draft & valid file survive!
    valid_txt = tmp_path / "notes.txt"
    valid_txt.write_text("hello world\n", encoding="utf-8")
    bad_zip = tmp_path / "bad.txt"
    bad_zip.write_bytes(b"PK\x03\x04fake-zip")

    page.locator("#start-agent").click()
    page.locator("#composer").fill("Inspect attached notes")
    page.locator("#composer-file-input").set_input_files([str(valid_txt), str(bad_zip)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    expect(page.locator('[data-attach-chip][data-status="error"]')).to_have_count(1)

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#composer")).to_have_value("Inspect attached notes")
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    expect(page.locator('[data-attach-chip][data-status="error"]')).to_contain_text("请选择 PNG")

    # Remove invalid chip, switch back to English, and dispatch task with valid attachment!
    page.locator('[data-attach-chip][data-status="error"] [data-attach-remove]').click()
    expect(page.locator('[data-attach-chip]')).to_have_count(1)
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    page.locator("#send").click()
    expect(page).to_have_url(re.compile(r"#thread/"))

    # Verify attachment chip renders on the user message
    expect(page.locator("[data-attachment-download]")).to_contain_text("notes.txt")

    # 4. Seed a progress note, an exported deliverable, and an open rename_thread proposal -> confirm rename in UI!
    assert "#thread/" in page.url
    run = store.claim()
    assert run is not None
    now_ts = 1_700_000_100.0
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO messages (task, run, role, kind, text, created) VALUES (%s, %s, 'assistant', 'progress', %s, %s)",
            (run["task"], run["id"], "Step 1 of 2 complete", now_ts),
        )
        db.execute(
            """INSERT INTO thread_files (
                   id, ws, creator, task, run, message_seq, role, scope,
                   digest, display_name, mime_type, suffix, width, height,
                   page_count, size_bytes, created, expires_at, content
               ) VALUES (
                   'exp_ui_1', 'workspace', 'owner', %s, %s, NULL, 'export', 'main',
                   'abc123', 'report.md', 'text/markdown', '.md', NULL, NULL,
                   NULL, 14, %s, NULL, %s
               )""",
            (run["task"], run["id"], now_ts, b"# Report Done\n"),
        )
    store.finish(
        run,
        "waiting",
        "Rename thread to “Reviewed Notes”?",
        checkpoint_ref={"lease": run["lease"], "checkpoint_id": "cp-ren-ui"},
        interrupt_id="intr-ren-ui",
        pending_questions=[
            {
                "question_id": "q-ren-ui-1",
                "interrupt_id": "intr-ren-ui",
                "text": "Rename thread to “Reviewed Notes”?",
                "options": [],
                "mcp_server": None,
                "kind": "rename_thread",
                "proposed_title": "Reviewed Notes",
                "title_revision": 0,
                "owner": "owner",
            }
        ],
    )
    page.reload()
    expect(page.locator("article.progress-note")).to_contain_text("Step 1 of 2 complete")
    expect(page.locator("[data-export-download='exp_ui_1']")).to_contain_text("report.md")
    expect(page.locator("[data-rename-question='q-ren-ui-1']")).to_contain_text("Reviewed Notes")
    page.locator('[data-rename-decision="confirm"][data-question-id="q-ren-ui-1"]').click()
    expect(page.locator("h1")).to_have_text("Reviewed Notes")

    # 5. Member read-only inspection of #models and #agent/<id>
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="Sign out").click()
    expect(page.locator("#login-submit")).to_be_visible()
    login(page, "models", "bea")
    page.get_by_role("link", name="Model connections").click()
    expect(page.locator(".model-readonly").filter(has_text="Multimodal Studio")).to_contain_text(
        "Images (PNG, JPEG) · Send original PDF"
    )
    page.get_by_role("link", name="Agents").click()
    page.get_by_role("link", name="Resource & Media Assistant").click()
    expect(page.locator(".readonly-tool-list").nth(1)).to_contain_text("Docs & Markup · Resources")


def _fault_next_post(page_obj, url_pattern: str, *, forward_to_server: bool):
    seen_methods: list[str] = []
    intercepted_posts: list[dict] = []

    def _handler(route):
        method = route.request.method
        seen_methods.append(method)
        if method != "POST" or intercepted_posts:
            route.fallback()
            return
        intercepted_posts.append(
            {
                "url": route.request.url,
                "body": route.request.post_data_json,
            }
        )
        if forward_to_server:
            resp = route.fetch()
            assert resp.ok, f"expected 2xx before dropping response, got {resp.status}"
        route.abort("failed")

    page_obj.route(url_pattern, _handler)

    def _finish_and_unroute() -> tuple[list[str], list[dict]]:
        page_obj.unroute(url_pattern, _handler)
        assert len(intercepted_posts) == 1, f"expected 1 intercepted POST, got {seen_methods!r}"
        return seen_methods, intercepted_posts

    return _finish_and_unroute


def _enable_test_media(page):
    response = page.request.post("/api/model-connections", headers={"X-Workspace-Request":"1"},
        data={"name":"Media test", "base_url":"https://media.example/v1","model":"media",
              "default":True,"input_media":["image","pdf"]})
    assert response.ok
    return response.json()["id"]


def test_attachment_lost_response_retry_and_account_switch_isolation(page, store, tmp_path):
    import io

    from PIL import Image
    from pypdf import PdfWriter

    store.add_member("bea", "test-only")
    owner = {"ws": "workspace", "id": "owner"}

    png_file = tmp_path / "chart.png"
    p_buf = io.BytesIO()
    Image.new("RGB", (12, 12), (30, 120, 200)).save(p_buf, format="PNG")
    png_file.write_bytes(p_buf.getvalue())

    pdf_file = tmp_path / "spec.pdf"
    pdf_buf = io.BytesIO()
    pw = PdfWriter()
    pw.add_blank_page(width=140, height=140)
    pw.write(pdf_buf)
    pdf_file.write_bytes(pdf_buf.getvalue())

    txt_file = tmp_path / "reply.txt"
    txt_file.write_text("reply attachment payload\n", encoding="utf-8")

    # GT-C1 (a) + GT-C13: Router new task with ordered PNG + PDF; trigger background GET /api/tasks refresh BEFORE submit
    # while fault injector is armed -> GET passes through, target POST reaches server and drops response -> reload & retry!
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    _enable_test_media(page)
    page.locator("#composer").fill("Compare chart and spec")
    page.locator("#composer-file-input").set_input_files([str(png_file), str(pdf_file)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(2)

    finish_drop_post = _fault_next_post(page, "**/api/tasks", forward_to_server=True)
    assert page.evaluate("() => fetch('/api/tasks').then((r) => r.ok)") is True
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as sent_task:
        page.locator("#send").click()
    first_payload = sent_task.value.post_data_json
    assert len(first_payload["attachment_ids"]) == 2
    expect(page.locator("#notice")).to_be_visible()
    seen_a, posts_a = finish_drop_post()
    assert seen_a[0] == "GET" and "POST" in seen_a
    assert posts_a[0]["body"] == first_payload
    assert len(store.tasks(owner)) == 1

    page.reload()
    expect(page.locator("#composer")).to_have_value("Compare chart and spec")
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(2)
    expect(page.locator('[data-attach-chip] b')).to_have_text(["chart.png", "spec.pdf"])

    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as retried_task:
        page.locator("#send").click()
    assert retried_task.value.post_data_json == first_payload
    # The accepted task already appeared before retry. Wait for the retry acknowledgement
    # to clear its two chips before selecting a file for the next independent draft.
    expect(page.locator("[data-attach-chip]")).to_have_count(0)
    expect(page.locator("#composer")).to_have_value("")
    expect(page.locator(".timeline .task-card")).to_have_count(1)
    tasks_after_retry = store.tasks(owner)
    assert len(tasks_after_retry) == 1
    thread_id = tasks_after_retry[0]["thread_id"]
    first_detail = store.thread(owner, thread_id)
    assert [a["name"] for a in first_detail["messages"][0]["attachments"]] == ["chart.png", "spec.pdf"]

    # GT-C1 (b) + GT-C13: Server-not-received POST failure both with a pre-submit background GET refresh
    # and without a background refresh; active attachment removal after reload starts a fresh request_id!
    mod_txt = tmp_path / "removable.txt"
    mod_txt.write_text("to be removed\n", encoding="utf-8")
    page.locator("#composer").fill("Task with removable file")
    page.locator("#composer-file-input").set_input_files([str(mod_txt)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)

    finish_abort_with_get = _fault_next_post(page, "**/api/tasks", forward_to_server=False)
    assert page.evaluate("() => fetch('/api/tasks').then((r) => r.ok)") is True
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as aborted_mod:
        page.locator("#send").click()
    aborted_payload = aborted_mod.value.post_data_json
    assert len(aborted_payload["attachment_ids"]) == 1
    expect(page.locator("#notice")).to_be_visible()
    seen_b1, posts_b1 = finish_abort_with_get()
    assert seen_b1[0] == "GET" and "POST" in seen_b1
    assert posts_b1[0]["body"] == aborted_payload
    assert len(store.tasks(owner)) == 1

    # Also verify POST-only interception without any pre-submit GET refresh keeps exact same request_id before edit!
    finish_abort_no_get = _fault_next_post(page, "**/api/tasks", forward_to_server=False)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")):
        page.locator("#send").click()
    expect(page.locator("#notice")).to_be_visible()
    seen_b2, posts_b2 = finish_abort_no_get()
    assert "POST" in seen_b2
    assert posts_b2[0]["body"] == aborted_payload
    assert len(store.tasks(owner)) == 1

    page.reload()
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    page.locator("[data-attach-remove]").click()
    expect(page.locator("[data-attach-chip]")).to_have_count(0)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as fresh_mod:
        page.locator("#send").click()
    fresh_payload = fresh_mod.value.post_data_json
    assert fresh_payload["request_id"] != aborted_payload["request_id"]
    assert "attachment_ids" not in fresh_payload
    expect(page.locator(".timeline .task-card")).to_have_count(2)

    # GT-C1 (c): Question reply with attachment -> lost response -> reload & retry keeps request_id, question_id, attachment_ids & message count!
    run1 = store.claim()
    assert run1 is not None
    store.finish(run1, "waiting", "Which section?", question_options=["Overview", "Appendix"])
    waiting_qid = store.thread(owner, thread_id)["question_id"]

    page.goto("/#thread/" + thread_id)
    expect(page.get_by_role("button", name="Appendix")).to_be_visible()
    page.locator("#composer-file-input").set_input_files([str(txt_file)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)

    finish_drop_reply = _fault_next_post(page, "**/messages", forward_to_server=True)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as sent_reply:
        page.get_by_role("button", name="Appendix").click()
    sent_reply_json = sent_reply.value.post_data_json
    assert sent_reply_json["question_id"] == waiting_qid
    assert len(sent_reply_json["attachment_ids"]) == 1
    expect(page.locator("#notice")).to_be_visible()
    finish_drop_reply()

    page.reload()
    expect(page.locator("#composer")).to_have_value("Appendix")
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/messages")) as retried_reply:
        page.locator("#composer").press("Enter")
    assert retried_reply.value.post_data_json == sent_reply_json
    after_reply = store.thread(owner, thread_id)
    assert [m["text"] for m in after_reply["messages"] if m["role"] == "user"] == [
        "Compare chart and spec",
        "Appendix",
    ]
    assert [a["name"] for a in after_reply["messages"][-1]["attachments"]] == ["reply.txt"]

    # GT-C2: Account switch in same tab isolates ready, failed-retryable, and in-flight uploading attachments!
    ready_a = tmp_path / "draft-owner-ready.txt"
    ready_a.write_text("owner ready\n", encoding="utf-8")
    fail_a = tmp_path / "draft-owner-fail.txt"
    fail_a.write_text("owner fail\n", encoding="utf-8")
    inflight_a = tmp_path / "draft-owner-inflight.txt"
    inflight_a.write_text("owner inflight\n", encoding="utf-8")

    page.goto("/#router")
    expect(page.locator("#composer")).to_be_visible()
    page.locator("#composer-file-input").set_input_files([str(ready_a)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)

    page.route(
        "**/api/uploads*draft-owner-fail.txt*",
        lambda route: route.fulfill(status=503, content_type="application/json", body='{"detail":"busy"}'),
        times=1,
    )
    page.locator("#composer-file-input").set_input_files([str(fail_a)])
    expect(page.locator('[data-attach-chip][data-status="error"]')).to_have_count(1)
    expect(page.locator("[data-attach-retry]")).to_have_count(1)

    held_uploads = []
    page.route("**/api/uploads*draft-owner-inflight.txt*", lambda route: held_uploads.append(route), times=1)
    page.goto("/#new-task")
    expect(page.locator("#composer")).to_be_visible()
    page.locator("#composer-file-input").set_input_files([str(inflight_a)])
    expect(page.locator('[data-attach-chip][data-status="uploading"]')).to_have_count(1)
    assert len(held_uploads) == 1

    # Sign out owner and sign in bea in the SAME tab, then release owner's in-flight upload callback!
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="Sign out").click()
    expect(page.locator("#login-submit")).to_be_visible()
    login(page, "router", "bea")
    expect(page.locator("#composer")).to_be_visible()
    held_uploads.pop().fulfill(
        status=201,
        content_type="application/json",
        body='{"id":"up_stale_owner","size_bytes":15}',
    )
    expect(page.locator("[data-attach-chip]")).to_have_count(0)
    expect(page.locator("[data-attach-retry]")).to_have_count(0)
    assert "draft-owner" not in page.locator("#app").inner_text()

    page.goto("/#new-task")
    expect(page.locator("#composer")).to_be_visible()
    expect(page.locator("[data-attach-chip]")).to_have_count(0)
    assert "draft-owner" not in page.locator("#app").inner_text()


def test_inflight_submission_preserves_later_draft_attachments_and_reasoning_effort_retry(page, store, tmp_path):
    import io

    from PIL import Image
    from pypdf import PdfWriter

    owner = {"ws": "workspace", "id": "owner"}
    second_txt = tmp_path / "second.txt"
    second_txt.write_text("second attachment\n", encoding="utf-8")
    third_txt = tmp_path / "third.txt"
    third_txt.write_text("third attachment\n", encoding="utf-8")

    png_file = tmp_path / "effort-chart.png"
    p_buf = io.BytesIO()
    Image.new("RGB", (10, 10), (80, 160, 40)).save(p_buf, format="PNG")
    png_file.write_bytes(p_buf.getvalue())

    pdf_file = tmp_path / "effort-spec.pdf"
    pdf_buf = io.BytesIO()
    pw = PdfWriter()
    pw.add_blank_page(width=120, height=120)
    pw.write(pdf_buf)
    pdf_file.write_bytes(pdf_buf.getvalue())

    # GT-C9 (a): First plain-text send held in flight; user types 2nd message and uploads second.txt to "ready"
    # BEFORE first response arrives -> releasing first 200 preserves second.txt and 2nd send includes it!
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()

    held_post_1 = []

    def _hold_first_task_post(route):
        if route.request.method != "POST" or held_post_1:
            route.fallback()
            return
        held_post_1.append(route)

    page.route("**/api/tasks", _hold_first_task_post)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")):
        page.locator("#composer").fill("First plain message")
        page.locator("#send").click()
    assert len(held_post_1) == 1

    page.locator("#composer").fill("Second message with ready file")
    page.locator("#composer-file-input").set_input_files([str(second_txt)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    expect(page.locator("[data-attach-chip] b")).to_have_text(["second.txt"])

    r1 = held_post_1.pop()
    r1.fulfill(response=r1.fetch())
    expect(page.locator(".timeline .task-card")).to_have_count(1)
    page.unroute("**/api/tasks", _hold_first_task_post)

    expect(page.locator("#composer")).to_have_value("Second message with ready file")
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    expect(page.locator("[data-attach-chip] b")).to_have_text(["second.txt"])

    # GT-C9 (b): Now send 2nd message (carrying second.txt) while holding its POST response, AND stage third.txt
    # whose upload is STILL IN FLIGHT ("uploading") when 2nd POST completes -> second.txt is removed, third.txt stays!
    held_post_2 = []
    second_sent_payloads: list[dict] = []

    def _hold_second_task_post(route):
        if route.request.method != "POST" or held_post_2:
            route.fallback()
            return
        second_sent_payloads.append(route.request.post_data_json)
        held_post_2.append(route)

    held_upload_3 = []

    def _hold_third_upload(route):
        if held_upload_3:
            route.fallback()
            return
        held_upload_3.append(route)

    page.route("**/api/tasks", _hold_second_task_post)
    page.route("**/api/uploads*third.txt*", _hold_third_upload)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")):
        page.locator("#send").click()
    assert len(held_post_2) == 1
    assert len(second_sent_payloads[0].get("attachment_ids") or []) == 1

    page.locator("#composer").fill("Third message with uploading file")
    page.locator("#composer-file-input").set_input_files([str(third_txt)])
    expect(page.locator('[data-attach-chip][data-status="uploading"]')).to_have_count(1)
    assert len(held_upload_3) == 1

    r2 = held_post_2.pop()
    r2.fulfill(response=r2.fetch())
    expect(page.locator(".timeline .task-card")).to_have_count(2)
    page.unroute("**/api/tasks", _hold_second_task_post)

    # Confirm second.txt was removed while third.txt remained uploading, then finishes to ready and sends!
    expect(page.locator("#composer")).to_have_value("Third message with uploading file")
    expect(page.locator("[data-attach-chip] b")).to_have_text(["third.txt"])
    u3 = held_upload_3.pop()
    u3.continue_()
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(1)
    page.unroute("**/api/uploads*third.txt*", _hold_third_upload)

    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as third_req:
        page.locator("#send").click()
    third_payload = third_req.value.post_data_json
    assert len(third_payload.get("attachment_ids") or []) == 1
    assert third_payload["attachment_ids"] != second_sent_payloads[0]["attachment_ids"]
    expect(page.locator(".timeline .task-card")).to_have_count(3)

    # GT-C10: Agent with default reasoning_effort="low" -> select "high", lost response -> reload preserves "high" & request_id!
    effort_agent = store.save_agent(
        owner,
        {
            "name": "Reasoning Specialist",
            "instructions": "Think carefully.",
            "reasoning_enabled": True,
            "reasoning_effort": "low",
        },
    )
    baseline_task_count = len(store.tasks(owner))

    # (1) With PNG + PDF attachments:
    _enable_test_media(page)
    page.goto("/#start/" + effort_agent["id"])
    expect(page.locator("#turn-reasoning-effort")).to_have_value("low")
    page.locator("#turn-reasoning-effort").select_option("high")
    page.locator("#composer").fill("Analyze with high reasoning and attachments")
    page.locator("#composer-file-input").set_input_files([str(png_file), str(pdf_file)])
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(2)

    finish_effort_att_drop = _fault_next_post(page, "**/api/tasks", forward_to_server=True)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as eff_att_1:
        page.locator("#send").click()
    eff_att_payload = eff_att_1.value.post_data_json
    assert eff_att_payload["reasoning_effort"] == "high"
    assert len(eff_att_payload["attachment_ids"]) == 2
    expect(page.locator("#notice")).to_be_visible()
    finish_effort_att_drop()
    assert len(store.tasks(owner)) == baseline_task_count + 1

    page.reload()
    expect(page.locator("#composer")).to_have_value("Analyze with high reasoning and attachments")
    expect(page.locator("#turn-reasoning-effort")).to_have_value("high")
    expect(page.locator('[data-attach-chip][data-status="ready"]')).to_have_count(2)

    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as eff_att_retry:
        page.locator("#send").click()
    assert eff_att_retry.value.post_data_json == eff_att_payload
    expect(page).to_have_url(re.compile(r".*#thread/.*"))
    assert len(store.tasks(owner)) == baseline_task_count + 1

    # (2) Without attachments (server received, response dropped -> reload & retry creates only ONE task):
    page.goto("/#start/" + effort_agent["id"])
    page.reload()
    expect(page.locator("#turn-reasoning-effort")).to_have_value("low")
    page.locator("#turn-reasoning-effort").select_option("high")
    page.locator("#composer").fill("Plain high reasoning prompt")

    finish_effort_plain_drop = _fault_next_post(page, "**/api/tasks", forward_to_server=True)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as eff_plain_1:
        page.locator("#send").click()
    eff_plain_payload = eff_plain_1.value.post_data_json
    assert eff_plain_payload["reasoning_effort"] == "high"
    expect(page.locator("#notice")).to_be_visible()
    finish_effort_plain_drop()
    assert len(store.tasks(owner)) == baseline_task_count + 2

    page.reload()
    expect(page.locator("#composer")).to_have_value("Plain high reasoning prompt")
    expect(page.locator("#turn-reasoning-effort")).to_have_value("high")

    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as eff_plain_retry:
        page.locator("#send").click()
    assert eff_plain_retry.value.post_data_json == eff_plain_payload
    expect(page).to_have_url(re.compile(r".*#thread/.*"))
    assert len(store.tasks(owner)) == baseline_task_count + 2

    # (3) Manual reasoning_effort change after reload generates a fresh request_id with the new effort:
    page.goto("/#start/" + effort_agent["id"])
    page.reload()
    expect(page.locator("#turn-reasoning-effort")).to_have_value("low")
    page.locator("#turn-reasoning-effort").select_option("high")
    page.locator("#composer").fill("Manual effort override after reload")

    finish_effort_manual_abort = _fault_next_post(page, "**/api/tasks", forward_to_server=False)
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as eff_manual_1:
        page.locator("#send").click()
    eff_manual_first = eff_manual_1.value.post_data_json
    assert eff_manual_first["reasoning_effort"] == "high"
    expect(page.locator("#notice")).to_be_visible()
    finish_effort_manual_abort()

    page.reload()
    expect(page.locator("#turn-reasoning-effort")).to_have_value("high")
    page.locator("#turn-reasoning-effort").select_option("max")
    with page.expect_request(lambda req: req.method == "POST" and req.url.endswith("/api/tasks")) as eff_manual_2:
        page.locator("#send").click()
    eff_manual_second = eff_manual_2.value.post_data_json
    assert eff_manual_second["reasoning_effort"] == "max"
    assert eff_manual_second["request_id"] != eff_manual_first["request_id"]
    expect(page).to_have_url(re.compile(r".*#thread/.*"))
    assert len(store.tasks(owner)) == baseline_task_count + 3


def test_media_composer_preflight_and_retry(page, store):
    from test_thread_files_and_patch import _make_pdf_bytes

    login(page, "start/general")
    expect(page.locator("#composer")).to_be_visible()
    page.locator("#composer").fill("@General Agent Check the invoice")
    uploads = []
    page.on("request", lambda req: uploads.append(req.url) if "/api/uploads?" in req.url else None)
    page.locator("#composer-file-input").set_input_files(
        {"name": "invoice.pdf", "mimeType": "application/pdf", "buffer": _make_pdf_bytes()}
    )
    chip = page.locator("[data-attach-chip]")
    expect(chip).to_have_attribute("data-status", "error")
    expect(chip).to_contain_text("PDF uploads")
    expect(page.locator("#send")).to_be_disabled()
    assert not uploads
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(chip).to_contain_text("PDF")
    expect(page.locator("#composer")).to_have_value("@General Agent Check the invoice")
    assert page.request.post(
        "/api/model-connections",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "PDF reader",
            "base_url": "https://reader.example/v1",
            "model": "reader",
            "default": True,
            "input_media": ["pdf_text"],
        },
    ).ok
    page.locator("[data-attach-retry]").click()
    expect(chip).to_have_attribute("data-status", "ready")
    assert len(uploads) == 1
    expect(page.locator("#send")).to_be_enabled()
    page.goto("/#models")
    page.locator("details.model-card summary").first.click()
    expect(page.locator("select[name=pdf_mode]").first).to_have_value("pdf_text")


def test_partial_legacy_group_edit_requires_confirmation(page, store):
    with store.connection(True) as db:
        db.execute("UPDATE versions SET system_tools = NULL WHERE agent = 'general'")
    login(page, "edit/general")
    write = page.locator('#tool-choices input[value="files_write"]')
    expect(write).to_have_js_property("indeterminate", True)
    page.locator('#tool-choices input[value="web"]').check()
    prompts = []

    def cancel_change(dialog):
        prompts.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", cancel_change)
    page.locator("#save-agent").click()
    assert prompts and "partial" in prompts[0].lower()
    assert store.agents({"id": "owner", "ws": "workspace"})[0]["version"] == 1


def test_partial_only_legacy_grants_clear_to_empty_with_confirm_and_locale_switch(page, store):
    owner = {"id": "owner", "ws": "workspace"}
    with store.connection(True) as db:
        db.execute(
            """UPDATE versions
               SET system_tools = '["web_fetch", "current_time"]'::jsonb
               WHERE agent = 'general'"""
        )

    # 1. Untouched partial-only grants must remain preserved when editing only instructions.
    login(page, "edit/general")
    web_box = page.locator('#tool-choices input[name="capability_groups"][value="web"]')
    conv_box = page.locator('#tool-choices input[name="capability_groups"][value="conversation"]')
    expect(web_box).to_have_js_property("indeterminate", True)
    expect(conv_box).to_have_js_property("indeterminate", True)
    expect(web_box).not_to_be_checked()
    expect(conv_box).not_to_be_checked()
    page.locator("#definition [name=instructions]").fill("Keep legacy partial snapshot.")
    with page.expect_response(
        lambda r: r.url.endswith("/api/agents/general") and r.request.method == "PUT"
    ) as keep_resp:
        page.locator("#save-agent").click()
    assert keep_resp.value.ok
    assert "capability_groups" not in keep_resp.value.request.post_data_json
    kept = store.agents(owner)[0]
    assert kept["version"] == 2
    assert kept["capability_groups"] == []
    assert kept["capability_groups_partial"] == ["web", "conversation"]
    assert kept["system_tools"] == ["web_fetch", "current_time"]

    # 2. Explicitly checking and clearing both partial groups must clear indeterminate state,
    # show the zero-system-tools warning, survive locale redraw, require confirmation, and PUT [].
    page.goto("/#edit/general")
    expect(web_box).to_have_js_property("indeterminate", True)
    expect(conv_box).to_have_js_property("indeterminate", True)
    web_box.check()
    conv_box.check()
    web_box.uncheck()
    conv_box.uncheck()
    expect(web_box).not_to_be_checked()
    expect(conv_box).not_to_be_checked()
    expect(web_box).to_have_js_property("indeterminate", False)
    expect(conv_box).to_have_js_property("indeterminate", False)
    warning = page.locator("[data-clear-system]")
    expect(warning).to_be_visible()
    expect(warning).to_contain_text("core planning and discovery operations")

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(web_box).not_to_be_checked()
    expect(conv_box).not_to_be_checked()
    expect(web_box).to_have_js_property("indeterminate", False)
    expect(conv_box).to_have_js_property("indeterminate", False)
    expect(warning).to_be_visible()
    expect(warning).to_contain_text("核心规划与发现操作")

    dismissed_msgs = []
    page.once("dialog", lambda d: (dismissed_msgs.append(d.message), d.dismiss()))
    page.locator("#save-agent").click()
    assert dismissed_msgs
    assert store.agents(owner)[0]["version"] == 2
    assert store.agents(owner)[0]["system_tools"] == ["web_fetch", "current_time"]

    accepted_msgs = []
    page.once("dialog", lambda d: (accepted_msgs.append(d.message), d.accept()))
    with page.expect_response(
        lambda r: r.url.endswith("/api/agents/general") and r.request.method == "PUT"
    ) as clear_resp:
        page.locator("#save-agent").click()
    assert accepted_msgs
    assert clear_resp.value.ok
    assert clear_resp.value.request.post_data_json["capability_groups"] == []
    expect(page.locator('[data-capability-group-detail="web"]')).to_contain_text("已停用")
    cleared = store.agents(owner)[0]
    assert cleared["version"] == 3
    assert cleared["capability_groups"] == []
    assert cleared["capability_groups_partial"] == []
    assert cleared["system_tools"] == []


def test_core_only_legacy_grants_clear_to_empty_preserve_existing_thread_and_distinguish_empty(
    page, store
):
    owner = {"id": "owner", "ws": "workspace"}
    core_only = ["write_todos", "tool_search", "context_info", "compact_conversation"]
    with store.connection(True) as db:
        db.execute(
            """UPDATE versions
               SET system_tools = '["write_todos", "tool_search", "context_info", "compact_conversation"]'::jsonb
               WHERE agent = 'general'"""
        )

    # Start an existing thread pinned to version 1 before any edits.
    existing_task = store.enqueue(owner, "Pinned to core-only v1", "core-legacy-t1", agent="general")

    # 1. Untouched core-only grants: 0 checked, 0 indeterminate, warning hidden; editing only instructions preserves all 4 core tools.
    login(page, "edit/general")
    choices = page.locator('#tool-choices input[name="capability_groups"]')
    expect(choices).to_have_count(5)
    for gid in ("files_read", "files_write", "web", "collaboration", "conversation"):
        box = page.locator(f'#tool-choices input[name="capability_groups"][value="{gid}"]')
        expect(box).not_to_be_checked()
        expect(box).to_have_js_property("indeterminate", False)
    warning = page.locator("[data-clear-system]")
    expect(warning).to_be_hidden()

    page.locator("#definition [name=instructions]").fill("Keep core-only legacy snapshot.")
    with page.expect_response(
        lambda r: r.url.endswith("/api/agents/general") and r.request.method == "PUT"
    ) as keep_resp:
        page.locator("#save-agent").click()
    assert keep_resp.value.ok
    assert "capability_groups" not in keep_resp.value.request.post_data_json
    v2 = store.agents(owner)[0]
    assert v2["version"] == 2
    assert v2["capability_groups"] == []
    assert v2["capability_groups_partial"] == []
    assert v2["system_tools"] == core_only

    # 2. Check all 5 capability groups, then uncheck write -> read -> web -> conversation -> collaboration:
    # warning must appear, survive locale switch, require confirmation, and PUT capability_groups: [].
    page.goto("/#edit/general")
    for gid in ("files_read", "files_write", "web", "collaboration", "conversation"):
        box = page.locator(f'#tool-choices input[name="capability_groups"][value="{gid}"]')
        if not box.is_disabled():
            box.check()
    for gid in ("files_write", "files_read", "web", "conversation", "collaboration"):
        page.locator(f'#tool-choices input[name="capability_groups"][value="{gid}"]').uncheck()

    expect(warning).to_be_visible()
    expect(warning).to_contain_text("core planning and discovery operations")

    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    for gid in ("files_read", "files_write", "web", "collaboration", "conversation"):
        box = page.locator(f'#tool-choices input[name="capability_groups"][value="{gid}"]')
        expect(box).not_to_be_checked()
        expect(box).to_have_js_property("indeterminate", False)
    expect(warning).to_be_visible()
    expect(warning).to_contain_text("核心规划与发现操作")

    page.locator("#definition [name=instructions]").fill("Explicitly clear core-only legacy grants.")
    dismissed = []
    page.once("dialog", lambda d: (dismissed.append(d.message), d.dismiss()))
    page.locator("#save-agent").click()
    assert dismissed
    assert store.agents(owner)[0]["version"] == 2
    assert store.agents(owner)[0]["system_tools"] == core_only

    accepted = []
    page.once("dialog", lambda d: (accepted.append(d.message), d.accept()))
    with page.expect_response(
        lambda r: r.url.endswith("/api/agents/general") and r.request.method == "PUT"
    ) as clear_resp:
        page.locator("#save-agent").click()
    assert accepted
    assert clear_resp.value.ok
    assert clear_resp.value.request.post_data_json["capability_groups"] == []
    v3 = store.agents(owner)[0]
    assert v3["version"] == 3
    assert v3["capability_groups"] == []
    assert v3["capability_groups_partial"] == []
    assert v3["system_tools"] == []

    # Existing thread pinned to v1 retains its original 4 core tools unchanged.
    pinned_detail = store.thread(owner, existing_task["thread_id"])
    assert pinned_detail["version"] == 1
    with store.connection() as db:
        v1_row = db.execute(
            "SELECT system_tools FROM versions WHERE agent = 'general' AND version = 1"
        ).fetchone()
    assert v1_row["system_tools"] == core_only

    # 3. Reopen v3 (genuinely empty: system_tools == []) and verify toggling back to 0 checked
    # treats it as an already-empty version (no warning, no confirm dialog, omits capability_groups).
    page.goto("/#edit/general")
    expect(warning).to_be_hidden()
    web_box = page.locator('#tool-choices input[name="capability_groups"][value="web"]')
    web_box.check()
    web_box.uncheck()
    expect(warning).to_be_hidden()
    unexpected_dialogs = []
    page.once("dialog", lambda d: (unexpected_dialogs.append(d.message), d.dismiss()))
    page.locator("#definition [name=instructions]").fill("Already empty version instructions edit.")
    with page.expect_response(
        lambda r: r.url.endswith("/api/agents/general") and r.request.method == "PUT"
    ) as empty_resp:
        page.locator("#save-agent").click()
    assert empty_resp.value.ok
    assert not unexpected_dialogs
    assert "capability_groups" not in empty_resp.value.request.post_data_json
    v4 = store.agents(owner)[0]
    assert v4["version"] == 4
    assert v4["system_tools"] == []


def test_clear_visible_system_tools(page, store):
    login(page, "edit/general")
    choices = page.locator('#tool-choices input[name="capability_groups"]')
    expect(choices).to_have_count(5)
    # Uncheck files_write first so files_read unlocks, then clear all remaining capability groups
    page.locator('#tool-choices input[name="capability_groups"][value="files_write"]').uncheck()
    for gid in ("files_read", "web", "collaboration", "conversation"):
        page.locator(f'#tool-choices input[name="capability_groups"][value="{gid}"]').uncheck()
    warning = page.locator("[data-clear-system]")
    expect(warning).to_contain_text("core planning and discovery operations")
    expect(warning).to_be_visible()
    choices.first.check()
    expect(warning).to_be_hidden()
    choices.first.uncheck()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(warning).to_be_visible()
    expect(warning).to_contain_text("核心规划与发现操作")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth + 2")
    page.set_viewport_size({"width": 1280, "height": 800})
    page.locator("#save-agent").click()
    expect(page.locator('[data-capability-group-detail="files_read"]')).to_contain_text("已停用")
    saved_zero = store.agents({"id": "owner", "ws": "workspace"})[0]
    assert saved_zero["capability_groups"] == []
    assert saved_zero["system_tools"] == []
    page.goto("/#edit/general")
    expect(choices.first).not_to_be_checked()
    expect(warning).to_be_hidden()
    page.locator("#definition [name=instructions]").fill("Changed")
    with page.expect_request(
        lambda r: r.url.endswith("/api/agents/general") and r.method == "PUT"
    ) as captured:
        page.locator("#save-agent").click()
    assert not {"system_tools", "visible_system_tools", "capability_groups", "watchdog_mode"}.intersection(
        captured.value.post_data_json
    )
    expect(page.locator('[data-capability-group-detail="files_read"]')).to_contain_text("已停用")
    assert store.agents({"id": "owner", "ws": "workspace"})[0]["system_tools"] == []


def test_media_setting_changes_and_language_switch(page):
    from test_thread_files_and_patch import _make_pdf_bytes

    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    cid = _enable_test_media(page)
    page.locator("#composer").fill("Read the report")
    page.locator("#composer-file-input").set_input_files(
        {"name": "file.pdf", "mimeType": "application/pdf", "buffer": _make_pdf_bytes()}
    )
    chip = page.locator("[data-attach-chip]")
    expect(chip).to_have_attribute("data-status", "ready")
    response = page.request.put(
        f"/api/model-connections/{cid}",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Media test",
            "base_url": "https://media.example/v1",
            "model": "media",
            "default": True,
            "input_media": [],
        },
    )
    assert response.ok
    expect(chip).to_have_attribute("data-status", "error")
    expect(page.locator("#composer")).to_have_value("Read the report")
    expect(page.locator("#send")).to_be_disabled()
    response = page.request.put(
        f"/api/model-connections/{cid}",
        headers={"X-Workspace-Request": "1"},
        data={
            "name": "Media test",
            "base_url": "https://media.example/v1",
            "model": "media",
            "default": True,
            "input_media": ["pdf"],
        },
    )
    assert response.ok
    expect(chip).to_have_attribute("data-status", "ready")
    page.goto("/#models")
    form = page.locator(".model-connection").first
    page.locator("details.model-card summary").first.click()
    form.locator("[name=pdf_mode]").select_option("pdf_text")
    form.locator("[name=input_media]").check()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("h1")).to_contain_text("模型")
    expect(form.locator("[name=pdf_mode]")).to_be_visible()
    expect(form.locator("[name=pdf_mode]")).to_have_value("pdf_text")
    expect(form.locator("[name=input_media]")).to_be_checked()


def test_multi_agent_war_room_roster_autocomplete_and_bilingual_switch(page, store):
    login(page, "new-task")
    expect(page.locator("#composer")).to_be_visible()
    # Create two additional workspace Agents so + New Task shows multi-Agent selection chips
    a_arch = page.request.post(
        "/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Architect", "instructions": "Design APIs.", "tools": []},
    ).json()
    a_sec = page.request.post(
        "/api/agents",
        headers={"X-Workspace-Request": "1"},
        data={"name": "Security Reviewer", "instructions": "Audit security.", "tools": []},
    ).json()
    page.reload()
    expect(page.locator("[data-task-agent-picker]")).to_be_visible()
    page.locator(f'[data-pick-agent="{a_arch["id"]}"]').click()
    page.locator(f'[data-pick-agent="{a_sec["id"]}"]').click()
    expect(page.locator(f'[data-pick-agent="{a_arch["id"]}"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator(f'[data-pick-agent="{a_sec["id"]}"]')).to_have_attribute("aria-pressed", "true")

    # Submit a multi-Agent task -> redirects to the shared thread showing roster in #thread-agents
    page.locator("#composer").fill("Design and audit the auth flow")
    page.locator("#send").click()
    expect(page.locator("#thread-agents")).to_be_visible()
    expect(page.locator(f'[data-roster-agent="{a_arch["id"]}"]')).to_be_visible()
    expect(page.locator(f'[data-roster-agent="{a_sec["id"]}"]')).to_be_visible()
    expect(page.locator("#thread-agent")).to_contain_text("Architect")
    expect(page.locator("#thread-agent")).to_contain_text("Security Reviewer")

    # Invite General Agent into the thread roster via #invite-agent-form, then remove it
    expect(page.locator("#invite-agent-select")).to_be_visible()
    page.locator("#invite-agent-select").select_option("general")
    page.locator("#invite-agent-btn").click()
    expect(page.locator('[data-roster-agent="general"]')).to_be_visible()
    page.locator('[data-remove-agent="general"]').click()
    expect(page.locator('[data-roster-agent="general"]')).to_have_count(0)

    # Test offset-tracking @handle autocomplete inside the thread composer + EN <-> ZH-CN in-place switch!
    composer = page.locator("#composer")
    composer.click()
    composer.type("@arch")
    expect(page.locator("#suggestions")).to_be_visible()
    page.locator(f'#suggestions [data-mention="{a_arch["id"]}"]').click()
    expect(composer).to_have_value("@architect ")
    composer.type("draft stays intact")
    expect(composer).to_have_value("@architect draft stays intact")

    # Switch UI language EN -> ZH-CN in place: chrome translates, draft + Agent names stay intact!
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#thread-agents summary")).to_contain_text("会话 Agent")
    expect(composer).to_have_value("@architect draft stays intact")
    expect(page.locator("#thread-agent")).to_contain_text("Architect")
    expect(page.locator("#thread-agent")).to_contain_text("Security Reviewer")

    # Verify Trace Explorer attributes the stage_plan run to Router (not Architect!)
    page.goto("/#observability")
    expect(page.locator("#trace-explorer")).to_be_visible()
    page.locator("#trace-search").fill("Architect")
    page.locator('#trace-filters button[type="submit"]').click()
    expect(page.locator("#trace-explorer")).not_to_contain_text("Design and audit the auth flow")


def test_multi_agent_mixed_mentions_emoji_offsets_and_execution_log_ui(page, store):
    """Regression UI test for MAT-C05 (mixed manual+menu mentions), MAT-C15 (emoji offsets), MAT-C16 (execution log)."""
    login(page, "router")
    expect(page.locator("#composer")).to_be_visible()
    headers = {"X-Workspace-Request": "1"}
    a_rev = page.request.post(
        "/api/agents",
        headers=headers,
        data={"name": "Reviewer", "instructions": "Review.", "tools": []},
    ).json()
    a_synth = page.request.post(
        "/api/agents",
        headers=headers,
        data={"name": "Synth", "instructions": "Synthesize.", "tools": []},
    ).json()
    a_arch = page.request.post(
        "/api/agents",
        headers=headers,
        data={"name": "Architect", "instructions": "Design.", "tools": []},
    ).json()
    page.reload()

    # MAT-C05: Manually type @Reviewer @Synth, select Architect from @ menu, plus fenced-code @General Agent!
    composer = page.locator("#composer")
    composer.click()
    composer.type("@Reviewer @Synth @Arch")
    expect(page.locator("#suggestions")).to_be_visible()
    page.locator(f'#suggestions [data-mention="{a_arch["id"]}"]').click()
    composer.type("Audit plan\n```\n@General Agent\n```")

    def is_create_task(resp):
        return resp.url.endswith("/api/tasks") and resp.request.method == "POST"

    with page.expect_response(is_create_task) as resp_c05:
        page.locator("#send").click()
    assert resp_c05.value.status == 200
    body_c05 = resp_c05.value.request.post_data_json
    assert "agent_id" not in body_c05
    created_c05 = resp_c05.value.json()
    # Verify 3 ordered targets created a stage_plan run (not a single-agent task)
    det_c05 = page.request.get(
        f"/api/threads/{created_c05['thread_id']}", headers=headers
    ).json()
    assert [a["agent_id"] for a in det_c05["agents"]] == [
        a_rev["id"],
        a_synth["id"],
        a_arch["id"],
    ]
    assert det_c05["execution_log"][0]["mode"] == "stage_plan"
    assert det_c05["execution_log"][0]["executor_kind"] == "router"

    # MAT-C16: Open thread and verify Execution Log shows Conductor + Stage planning in EN and ZH-CN
    page.goto(f"/#thread/{created_c05['thread_id']}")
    expect(page.locator("#execution-log")).to_be_visible()
    page.locator("#execution-log summary").first.click()
    expect(page.locator('#execution-log .trace-run[data-exec-kind="router"]')).to_contain_text(
        "Conductor"
    )
    expect(page.locator('#execution-log .trace-run[data-exec-kind="router"]')).to_contain_text(
        "Stage planning"
    )
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator('#execution-log .trace-run[data-exec-kind="router"]')).to_contain_text(
        "协调助手"
    )
    expect(page.locator('#execution-log .trace-run[data-exec-kind="router"]')).to_contain_text(
        "阶段规划"
    )

    # MAT-C15: Leading spaces + emoji + menu-selected @architect + repeated mention + language switch
    # First complete the stage_plan so thread accepts replies cleanly
    plan_run = store.claim()
    assert plan_run is not None
    assert store.publish_stage_plan(plan_run, [[a_rev["id"]], [a_synth["id"]], [a_arch["id"]]])
    for _ in range(3):
        rr = store.claim()
        assert rr is not None
        store.finish(rr, "completed", "Done.")
    page.reload()
    expect(page.locator("#execution-log")).to_be_visible()
    page.locator("#execution-log summary").first.click()
    expect(page.locator('#execution-log .trace-run[data-exec-kind="agent"]').first).to_contain_text(
        "Reviewer (@reviewer)"
    )

    t_composer = page.locator("#composer")
    t_composer.click()
    t_composer.type("  🎯 @arch")
    expect(page.locator("#suggestions")).to_be_visible()
    page.locator(f'#suggestions [data-mention="{a_arch["id"]}"]').click()
    t_composer.type("check 🚀 @arch")
    expect(page.locator("#suggestions")).to_be_visible()
    page.locator(f'#suggestions [data-mention="{a_arch["id"]}"]').click()
    t_composer.type("done  ")
    # Switch language ZH-CN -> EN while draft contains emoji + menu tokens!
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")

    def is_reply_msg(resp):
        return f"/api/threads/{created_c05['thread_id']}/messages" in resp.url and resp.request.method == "POST"

    with page.expect_response(is_reply_msg) as resp_c15:
        page.locator("#send").click()
    assert resp_c15.value.status == 200, resp_c15.value.text()
    sent_c15 = resp_c15.value.request.post_data_json
    # Trimmed text starts with '🎯 @architect ...' so first @architect MUST start at codepoint index 2!
    assert sent_c15["mention_tokens"][0]["start"] == 2
    assert sent_c15["text"][2 : sent_c15["mention_tokens"][0]["end"]] == "@architect"
    assert len(sent_c15["mention_tokens"]) == 2


@pytest.mark.parametrize("remove", [True, False])
def test_peer_mixed_question_controls(page, store, remove):
    from uuid import uuid4

    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    task = enqueue(store, "Review the plan")
    reviewer = store.save_agent(
        owner, {"name": "Reviewer", "instructions": "Review", "model": "", "tools": []}
    )
    store.invite_thread_agent(owner, task["thread_id"], reviewer["id"])
    run = store.claim()
    store.finish(
        run,
        "awaiting_children",
        "Which city?",
        checkpoint_ref={"lease": run["lease"], "checkpoint_id": uuid4().hex},
        cancel_checkpoint={"lease": uuid4().hex, "checkpoint_id": uuid4().hex},
        pending_questions=[
            {"interrupt_id": "city", "question_id": "q-city", "text": "Which city?"}
        ],
        interrupt_id="city",
        peer_calls=[
            {
                "interrupt_id": "review",
                "call_id": "consult",
                "model_turn": "turn",
                "agent_ids": [reviewer["id"]],
                "mode": "parallel",
                "prompt": "Check",
            }
        ],
    )
    if remove:
        store.remove_thread_agent(owner, task["thread_id"], reviewer["id"])
    else:
        peer = store.claim()
    page.set_viewport_size({"width": 390, "height": 844})
    login(page, "thread/" + task["thread_id"])
    card = page.locator('[data-pending-question="q-city"]')
    expect(card).to_have_count(1)
    if not remove:
        expect(page.locator("[data-peer-wait]")).to_contain_text("Reviewer")
    page.locator("#composer").fill("Keep draft")
    card.locator("[name=answer]").fill("Shanghai")
    page.locator("#mobile-menu").click()
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    if page.locator("#account-toggle").is_visible():
        page.locator("#mobile-menu").click()
    expect(card.locator("[name=answer]")).to_have_value("Shanghai")
    expect(page.locator("#composer")).to_have_value("Keep draft")
    card.locator("input[type=file]").set_input_files(
        {"name": "city.txt", "mimeType": "text/plain", "buffer": b"private body"}
    )
    expect(card.locator("[data-status=ready]")).to_have_count(1)
    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/messages")) as sent:
        card.locator(".child-send").click()
    body = sent.value.post_data_json
    assert body["question_id"] == "q-city" and len(body["attachment_ids"]) == 1
    expect(card).to_have_count(0)
    page.reload()
    expect(page.locator("#composer")).to_be_visible()
    expect(card).to_have_count(0)
    if not remove:
        store.finish(peer, "completed", "Reviewed")
    successor = store.claim()
    assert successor["peer_resume"]
    answer = successor["resume_payload"]["city"]
    assert answer["member_answer"] == "Shanghai"
    assert answer["files"][0]["display_name"] == "city.txt"


def test_peer_cancelled_log_translates_reason(page, store):
    from uuid import uuid4

    owner = {"id": "owner", "ws": "workspace", "username": "owner"}
    task = enqueue(store, "Review the plan")
    peer = store.save_agent(owner, {"name": "Reviewer", "instructions": "Review", "tools": []})
    thread = task["thread_id"]
    store.invite_thread_agent(owner, thread, peer["id"])
    run = store.claim()
    store.finish(
        run,
        "awaiting_children",
        "",
        checkpoint_ref={"lease": run["lease"], "checkpoint_id": uuid4().hex},
        cancel_checkpoint={"lease": uuid4().hex, "checkpoint_id": uuid4().hex},
        peer_calls=[{
            "interrupt_id": "review",
            "call_id": "consult",
            "model_turn": "turn",
            "agent_ids": [peer["id"]],
            "mode": "parallel",
            "prompt": "Check",
        }],
    )
    store.enqueue(owner, "@reviewer Stop review", uuid4().hex, thread=thread)
    store.finish(store.claim(), "completed", "Ready")
    login(page, "thread/" + thread)
    log = page.locator("#execution-log")
    if log.get_attribute("open") is None:
        log.locator("summary").first.click()
    expect(log).to_contain_text("Preempted by new user message")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(log).to_contain_text("已被用户新消息抢占取消")
    expect(page.locator("[data-pending-question]")).to_have_count(0)


def test_model_protocol_selector_draft_preservation_and_no_api_compatibility(
    page, store, monkeypatch
):
    from cryptography.fernet import Fernet

    monkeypatch.setenv("AGENTOS_CREDENTIAL_KEY", Fernet.generate_key().decode())
    store.add_member("alice", "test-only")

    login(page, "models")
    add_form = page.locator("form.model-connection").first
    expect(add_form.locator("[name=protocol]")).to_have_value("openai")

    # Switching protocol prefills canonical default URLs when blank or untouched default
    add_form.locator("[name=protocol]").select_option("anthropic")
    expect(add_form.locator("[name=base_url]")).to_have_value("https://api.anthropic.com")
    expect(add_form.locator("[data-protocol-url-hint]")).to_contain_text("https://api.anthropic.com")

    add_form.locator("[name=protocol]").select_option("gemini")
    expect(add_form.locator("[name=base_url]")).to_have_value(
        "https://generativelanguage.googleapis.com"
    )
    add_form.locator("[name=name]").fill("Unsaved Gemini Draft")
    add_form.locator("[name=model]").fill("gemini-2.5-pro")

    # Toggle UI language to Simplified Chinese and confirm unsaved protocol & inputs survive
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    add_form_zh = page.locator("form.model-connection").first
    expect(add_form_zh.locator("[name=protocol]")).to_have_value("gemini")
    expect(add_form_zh.locator("[name=name]")).to_have_value("Unsaved Gemini Draft")
    expect(add_form_zh.locator("[name=base_url]")).to_have_value(
        "https://generativelanguage.googleapis.com"
    )
    expect(add_form_zh.locator("[data-protocol-url-hint]")).to_contain_text(
        "默认地址：https://generativelanguage.googleapis.com"
    )

    # Custom non-default base_url is NOT overwritten when switching protocol
    add_form_zh.locator("[name=base_url]").fill("http://127.0.0.1:18980/anthropic")
    add_form_zh.locator("[name=protocol]").select_option("anthropic")
    expect(add_form_zh.locator("[name=base_url]")).to_have_value("http://127.0.0.1:18980/anthropic")
    add_form_zh.locator("[name=name]").fill("Claude Primary")
    add_form_zh.locator("[name=model]").fill("claude-sonnet-4-6")
    add_form_zh.locator("[name=api_key]").fill("sk-ant-ui-test")
    add_form_zh.locator("button.primary-action").click()

    expect(page.locator("details.model-card > summary").filter(has_text="Claude Primary")).to_contain_text(
        "Anthropic · claude-sonnet-4-6"
    )

    # Switch back to English and verify Agent create, edit, and detail views have zero api_compatibility controls
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    for route in ("edit/general", "agent/general"):
        page.goto("/#" + route)
        expect(page.locator("[name=api_compatibility]")).to_have_count(0)

    # Create a reasoning-enabled Agent and verify per-turn effort + unsent Chinese draft survive locale toggles
    page.goto("/#agents")
    page.locator("#new-agent").click()
    expect(page.locator("[name=api_compatibility]")).to_have_count(0)
    page.locator("#definition [name=name]").fill("Polyglot Analyst")
    page.locator("#definition [name=instructions]").fill("Analyze carefully.")
    page.locator("#definition details.panel summary").click()
    page.locator("#definition [name=reasoning_enabled]").check()
    page.locator("#definition [name=reasoning_effort]").select_option("high")
    page.locator("#save-agent").click()
    expect(page.locator("#start-agent")).to_be_visible()
    page.locator("#start-agent").click()

    expect(page.locator("#turn-reasoning-effort")).to_have_value("high")
    page.locator("#turn-reasoning-effort").select_option("low")
    page.locator("#composer").fill("请用中文分析跨协议模型的推理预算")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("zh-CN")
    expect(page.locator("#turn-reasoning-effort")).to_have_value("low")
    expect(page.locator("#composer")).to_have_value("请用中文分析跨协议模型的推理预算")
    page.locator("#account-toggle").click()
    page.locator("#locale").select_option("en")
    expect(page.locator("#turn-reasoning-effort")).to_have_value("low")
    expect(page.locator("#composer")).to_have_value("请用中文分析跨协议模型的推理预算")

    # Non-admin member `alice` sees read-only protocol badges with zero edit forms or api_compatibility controls
    page.locator("#account-toggle").click()
    page.locator("#logout").click()
    expect(page.locator("#login [name=username]")).to_be_visible()
    login(page, "models", username="alice")
    page.get_by_role("link", name="Model connections").click()
    readonly_card = page.locator(".model-readonly").filter(has_text="Claude Primary")
    expect(readonly_card).to_be_visible()
    expect(readonly_card.locator("[data-protocol-badge]")).to_have_text("Anthropic")
    expect(page.locator("form.model-connection")).to_have_count(0)
