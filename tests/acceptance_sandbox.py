"""Local, synthetic OpenSandbox acceptance. Never executes the supplied shell commands."""

import argparse
import asyncio
import json
import os
import secrets
import socket
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import httpx
import uvicorn
from cryptography.fernet import Fernet
from pg_harness import temporary_test_schema
from test_deep_worker import instruction
from test_sandbox import Controlled
from test_thread_files_and_patch import _make_pdf_bytes, _make_png_bytes

from agentos import sandbox_engine, sandbox_projects, sandbox_provider
from agentos.api import create_app
from agentos.db import assert_test_database_dsn
from agentos.runtime import ChatModel, Worker
from agentos.sandbox_projects import ProfileInput, profile_change
from agentos.store import Settings, Store, uid
from agentos.store_types import salted_password


def guard(dsn):
    info = assert_test_database_dsn(dsn)
    if info["dbname"] != "agentos_test" or "options" in info or "service" in info:
        raise RuntimeError("Use the unscoped agentos_test database only.")
    return dsn


def advance(store, request):
    """Age only disposable project deadlines. Never change process or system clocks."""
    seconds = request.get("seconds")
    if type(seconds) is not int or not 0 < seconds <= 86400:
        raise ValueError("Invalid fixture interval")
    with store.connection(True) as db:
        if not db.execute(
            """UPDATE sandbox_workspaces SET expires=expires-%s,
            deadline=deadline-%s, reap_until=NULL WHERE id=%s AND ws='workspace'
            AND state!='deleted'""",
            (seconds, seconds, request.get("project")),
        ).rowcount:
            raise ValueError("Unknown fixture project")


def _seed_history_variant(store, folder, admin, people, profile, variant):
    """Create a disposable unassigned Developer thread seeded for SC-05 --history variants."""
    dev = people["Developer"]
    rev_id = None
    with store.connection(True) as db:
        other_profile = profile_change(
            db, admin, ProfileInput(expected_revision=1, network="approved_https")
        )["id"]
    t = store.enqueue(
        admin,
        f"History {variant}",
        f"hist-{variant}",
        agent=dev,
        sandbox_choices={dev: "none"},
    )
    tid = t["id"]
    base_ts = time.time() - 3600.0
    created_ids = []

    def add_proj(
        *,
        prof=profile,
        offset=0.0,
        gen=0,
        state="idle",
        vol_state=None,
        incident=False,
        pid=None,
    ):
        p = pid or uid()
        with store.connection(True) as db:
            db.execute(
                """INSERT INTO sandbox_workspaces
                   (id, ws, task, profile, dedicated_agent, prefix, skills, state, generation, created)
                   VALUES (%s, 'workspace', %s, %s, %s, '/workspace', '[]'::jsonb, %s, %s, %s)""",
                (p, tid, prof, dev, state, gen, base_ts + offset),
            )
            if vol_state is not None:
                db.execute(
                    """INSERT INTO sandbox_volumes
                       (name, namespace, project, generation, purpose, correlation, state, uid)
                       VALUES (%s, 'opensandbox', %s, 0, 'primary', %s, %s, %s)""",
                    ("agentos-" + uid(), p, uid(), vol_state, "uid-" + p),
                )
            if incident:
                run_id = db.execute(
                    "SELECT id FROM runs WHERE task=%s ORDER BY seq DESC LIMIT 1", (tid,)
                ).fetchone()["id"]
                db.execute(
                    """INSERT INTO sandbox_operations
                       (id, ws, task, project, run, origin, agent, scope, turn, call, child,
                        digest, generation, fence, attempt, state, created)
                       VALUES (%s, 'workspace', %s, %s, %s, %s, %s, 'main', 't1', 'c1', '',
                               'd', 1, 1, 1, 'unknown', %s)""",
                    (uid(), tid, p, run_id, run_id, dev, base_ts + offset),
                )
        created_ids.append(p)
        return p

    if variant == "one-used":
        p_used = add_proj(offset=10.0, gen=1, vol_state="detached")
        (folder / p_used).mkdir(exist_ok=True)
        (folder / p_used / "keep.txt").write_text("keep-marker")
        add_proj(offset=20.0, gen=0)
    elif variant == "empty-only":
        add_proj(offset=10.0, gen=0, pid="a" + uid()[1:])
        add_proj(offset=20.0, gen=0, pid="b" + uid()[1:])
    elif variant == "empty-mixed":
        add_proj(prof=other_profile, offset=5.0, gen=0)
        add_proj(offset=15.0, gen=0, pid="2" + uid()[1:])
        add_proj(offset=15.0, gen=0, pid="1" + uid()[1:])
    elif variant == "empty-incompatible":
        add_proj(prof=other_profile, offset=10.0, gen=0)
    elif variant == "two-used":
        p1 = add_proj(offset=10.0, gen=1, vol_state="detached")
        p2 = add_proj(offset=20.0, gen=2, vol_state="detached")
        for p in (p1, p2):
            (folder / p).mkdir(exist_ok=True)
            (folder / p / "keep.txt").write_text(p)
    elif variant == "seeded":
        src_t = store.enqueue(admin, "Seed source", "hist-seed-src", agent=dev)
        with store.connection(True) as db:
            src_p = db.execute(
                "SELECT project FROM sandbox_assignments WHERE task=%s", (src_t["id"],)
            ).fetchone()["project"]
            rev_id = uid()
            manifest = {"keep.txt": {"sha256": "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "data": ""}}
            db.execute(
                "INSERT INTO sandbox_revisions VALUES(%s,%s,1,'owner',%s,%s)",
                (rev_id, src_p, json.dumps(manifest), base_ts),
            )
            db.execute(
                "INSERT INTO sandbox_captures VALUES(%s,%s,%s,'[]',0,'ready',%s)",
                (rev_id, src_p, "owner", base_ts),
            )
        p_base = add_proj(offset=10.0, gen=0)
        p_copy = add_proj(offset=20.0, gen=0)
        with store.connection(True) as db:
            db.execute(
                "INSERT INTO sandbox_seeds VALUES(%s,%s,%s,true,false,'owner',%s)",
                (p_base, rev_id, json.dumps(manifest), base_ts + 10.0),
            )
            db.execute(
                "INSERT INTO sandbox_seeds VALUES(%s,%s,%s,false,false,'owner',%s)",
                (p_copy, rev_id, json.dumps(manifest), base_ts + 20.0),
            )
    elif variant == "mixed":
        add_proj(offset=10.0, gen=1, vol_state="detached")
        add_proj(offset=20.0, gen=1, vol_state="missing")
    elif variant == "blocked":
        add_proj(offset=5.0, gen=0)
        add_proj(offset=15.0, gen=1, vol_state="missing")
    return {
        "history_variant": variant,
        "history_thread": t["thread_id"],
        "history_task": tid,
        "history_projects": created_ids,
        **({"history_seed_revision": rev_id} if rev_id else {}),
    }


def seed(store, folder, foreign, history_variant=None):
    admin = {"ws": "workspace", "id": "owner"}
    for role in ("member", "tester", "outsider"):
        store.add_member(role, (folder / "password").read_text())
    with store.connection(True) as db:
        profile = profile_change(db, admin, ProfileInput(expected_revision=0))["id"]
    from fastapi.testclient import TestClient
    from test_media_policy import connect

    api = TestClient(create_app(store), headers={"X-Workspace-Request": "1"})
    try:
        api.post(
            "/api/login", json={"username": "owner", "password": (folder / "password").read_text()}
        ).raise_for_status()
        native = connect(api, "native", ["image", "pdf"]).raise_for_status().json()["id"]
    finally:
        api.close()
    people = {}
    for name in ("Developer", "Tester", "Reviewer", "Coordinator"):
        people[name] = store.save_agent(
            admin,
            {
                "name": name,
                "instructions": "Use the requested tools.",
                "model": "",
                "tools": [],
                "model_connection": native if name == "Developer" else None,
                "sandbox_profile": None if name == "Coordinator" else profile,
            },
        )["id"]
    task = store.enqueue(admin, "Fixture project", "fixture", agent=people["Developer"])
    with store.connection(True) as db:
        db.execute(
            "INSERT INTO task_members SELECT id,%s FROM users WHERE username='member'",
            (task["id"],),
        )
        if foreign:
            ws, member, aid, pid = uid(), uid(), uid(), uid()
            db.execute("INSERT INTO workspaces VALUES (%s)", (ws,))
            db.execute(
                "INSERT INTO users(id,ws,username,password) VALUES(%s,%s,'foreign',%s)",
                (member, ws, salted_password((folder / "password").read_text())),
            )
            db.execute(
                "INSERT INTO agents(id,ws,owner,display_name) VALUES(%s,%s,%s,'Foreign')",
                (aid, ws, member),
            )
            db.execute(
                """INSERT INTO sandbox_profiles SELECT %s,%s,1,image,network,cache_ip,certificate,true,false,created
                        FROM sandbox_profiles WHERE id=%s""",
                (pid, ws, profile),
            )
            db.execute(
                """INSERT INTO versions(agent,version,name,instructions,model,sandbox_profile)
                  VALUES(%s,1,'Foreign','Use tools.','',%s)""",
                (aid, pid),
            )
    with store.connection(True) as db:
        pid = db.execute(
            "SELECT project FROM sandbox_assignments WHERE task=%s", (task["id"],)
        ).fetchone()["project"]
    location = folder / pid
    location.mkdir()
    (location / "sample.png").write_bytes(_make_png_bytes())
    (location / "sample.pdf").write_bytes(_make_pdf_bytes())
    ids = {"agents": people, "thread": task["thread_id"], "task": task["id"], "project": pid}
    channel = store.enqueue(admin, "Channel fixture", "channel", agent=people["Coordinator"])
    with store.connection(True) as db:
        db.execute(
            """INSERT INTO channel_threads(ws,provider,repo,item_number,item_kind,task,created)
            VALUES('workspace','github','demo/billing',42,'issue',%s,%s)""",
            (channel["id"], time.time()),
        )
    ids.update(channel_thread=channel["thread_id"], channel_task=channel["id"])
    if foreign:
        ft = store.enqueue({"id": member, "ws": ws}, "Foreign fixture", "foreign", agent=aid)
        with store.connection(True) as db:
            project = db.execute(
                "SELECT project FROM sandbox_assignments WHERE task=%s", (ft["id"],)
            ).fetchone()["project"]
            revision = uid()
            db.execute(
                "INSERT INTO sandbox_revisions VALUES(%s,%s,1,%s,'{}',%s)",
                (revision, project, member, time.time()),
            )
            db.execute(
                "INSERT INTO sandbox_captures VALUES(%s,%s,%s,'[]',0,'ready',%s)",
                (revision, project, member, time.time()),
            )
            ids.update(
                foreign_thread=ft["thread_id"], foreign_project=project, foreign_revision=revision
            )
    if history_variant:
        ids.update(_seed_history_variant(store, folder, admin, people, profile, history_variant))
    return ids


class Fixture(Controlled):
    def __init__(self, folder):
        super().__init__()
        self.folder = folder
        self.media_requests = 0

    async def barrier(self, name, project):
        while (self.folder / name).exists() or (self.folder / (name + "-" + project)).exists():
            await asyncio.sleep(0.1)

    async def start(self, plan):
        pid = await super().start(plan)
        await self.barrier("hold-create", plan["project"])
        if (self.folder / "lose-create").exists():
            raise TimeoutError
        return pid

    async def stop(self, plan):
        await self.barrier("hold-stop", plan["project"])
        await super().stop(plan)

    async def volume(self, vol, action):
        if action == "delete" and (self.folder / "hold-cleanup").exists():
            raise TimeoutError
        if (self.folder / "missing").exists() and action in {"verify", "detached"}:
            return "missing"
        return await super().volume(vol, action)

    async def files(self, plan, query):
        from agentos.sandbox_io import process

        path = self.folder / (plan["project"] + ("-baseline" if query.get("baseline") else ""))
        path.mkdir(exist_ok=True)
        result = process(path, query)
        await self.barrier("hold-files", plan["project"])
        return result

    async def command(self, plan, command, cwd, timeout, background):
        self.executions.append(plan["project"])
        await self.barrier("hold", plan["project"])
        if (self.folder / "lose-response").exists():
            raise TimeoutError
        return {
            "exit_code": 0,
            "truncated": False,
            "stdout": "Controlled command completed",
            "stderr": "",
        }

    async def prepare(self, plan, files):
        if (self.folder / "fail-prepare").exists():
            raise TimeoutError
        purpose = plan["volumes"][0]["purpose"]
        if purpose in ("primary", "baseline"):
            import base64

            from agentos.sandbox_io import process

            path = self.folder / (plan["project"] + ("-baseline" if purpose == "baseline" else ""))
            path.mkdir(exist_ok=True)
            result = process(
                path,
                {
                    "op": "seed",
                    "changes": [
                        {"path": k, "base": None, "data": base64.b64encode(v).decode()}
                        for k, v in files.items()
                    ],
                },
            )
            if not result.get("ok"):
                raise ValueError("Invalid fixture seed")


def check_browser(base, password, ids, https_configured):
    from playwright.sync_api import expect, sync_playwright

    def open_sandbox_panel(page):
        panel = page.locator("#conversation-panels > details#sb-panel.panel-group.sb-card")
        summary = panel.locator(":scope > summary")
        expect(summary).to_be_visible()
        expect(summary).to_contain_text("Sandbox projects")
        expect(page.locator("#thread-members + #sb-panel + #thread-index")).to_have_count(1)
        expect(page.locator("#sb-panel")).to_have_count(1)
        expect(page.locator(".thread-content #sb-panel")).to_have_count(0)
        expect(panel).to_have_js_property("open", False)
        expect(panel.locator(".sb-projects-body")).to_be_hidden()
        summary.click()
        expect(panel.locator(".sb-projects-body")).to_be_visible()
        chat = page.locator(".thread-scroll").bounding_box()
        sidebar = panel.bounding_box()
        assert chat and sidebar and chat["x"] + chat["width"] <= sidebar["x"]
        expect(page.locator("#composer")).to_be_in_viewport()
        return panel

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel=os.getenv("AGENTOS_BROWSER", "chrome"))
        for role in ["owner", "member"] + (["foreign"] if ids.get("foreign_thread") else []):
            page = browser.new_page(base_url=base)
            page.set_default_timeout(8000)
            page.goto(base)
            page.locator("[name=username]").fill(role)
            page.locator("[name=password]").fill(password)
            page.locator("#login-submit").click()
            expect(page.locator("#logout")).to_be_attached()
            tid = ids["foreign_thread" if role == "foreign" else "thread"]
            page.goto(base + "/#thread/" + tid)
            panel = open_sandbox_panel(page)
            summary = panel.locator(":scope > summary")
            # View files opens published thread files panel for both owner and member without waking compute.
            page.locator("[data-sb-view-files]").click()
            expect(page.locator("#sb-files-panel")).to_be_visible()
            page.locator("[data-sb-close-files]").click()
            expect(page.locator("#sb-files-panel")).to_have_count(0)
            # Member must not see owner-only delete or recycle controls.
            if role == "member":
                expect(page.locator("[data-sb-action=delete]")).to_have_count(0)
                expect(page.locator("[data-sb-action=recycle]")).to_have_count(0)
            else:
                more = page.locator(".sb-more").first
                if more.count():
                    more.locator("summary").click()
                    # When live, Delete is withheld until compute stops and Recycle is offered instead.
                    expect(
                        page.locator("[data-sb-action=recycle], [data-sb-action=delete]").first
                    ).to_be_visible()
            # Language switch preserves draft and any open inline confirmation!
            page.locator("#composer").fill("draft retained")
            summary.click()
            expect(panel.locator("[data-sb-view-files]")).to_be_hidden()
            expect(page.locator("#composer")).to_have_value("draft retained")
            summary.press("Enter")
            expect(panel.locator("[data-sb-view-files]")).to_be_visible()
            opened_confirm = False
            if role == "owner":
                trigger = page.locator("[data-sb-action=recycle], [data-sb-action=delete]").first
                if trigger.count():
                    trigger.click()
                    expect(page.locator("[data-sb-confirm-box]")).to_be_visible()
                    opened_confirm = True
            page.locator("#locale").select_option("zh-CN", force=True)
            expect(summary).to_contain_text("沙箱项目")
            expect(panel).to_have_js_property("open", True)
            expect(page.locator("#composer")).to_have_value("draft retained")
            if opened_confirm:
                expect(page.locator("[data-sb-confirm-box]")).to_be_visible()
                page.locator("[data-sb-confirm-no]").click()
                expect(page.locator("[data-sb-confirm-box]")).to_have_count(0)
            # The phone's thread drawer is independent of the sandbox disclosure.
            summary.click()
            page.set_viewport_size({"width": 390, "height": 844})
            expect(panel).to_be_hidden()
            expect(page.locator("#composer")).to_be_in_viewport()
            drawer = page.locator('#mobile-threads[aria-controls="conversation-panels"]')
            drawer.click()
            expect(summary).to_be_visible()
            expect(panel).to_have_js_property("open", False)
            summary.click()
            expect(panel.locator("[data-sb-view-files]")).to_be_visible()
            expect(page.locator("#composer")).to_be_in_viewport()
            panel.locator("[data-sb-view-files]").click()
            expect(panel.locator("#sb-files-panel")).to_be_visible()
            panel.locator("[data-sb-close-files]").click()
            expect(panel.locator("#sb-files-panel")).to_have_count(0)
            drawer.click()
            expect(panel).to_be_hidden()
            expect(page.locator("#composer")).to_have_value("draft retained")
            page.set_viewport_size({"width": 1280, "height": 800})
            page.locator("#locale").select_option("en", force=True)
            # Agents & profile administration + single-switch Agent editor checks (SC-01).
            page.goto(base + "/#agents")
            expect(page.locator("[data-agent-card]").first).to_be_attached()
            expect(page.locator("[data-sb-action=create]")).to_have_count(
                1 if role == "owner" else 0
            )
            if role == "owner":
                page.locator("#sb-policies summary").click()
                network = page.locator("#sb-network")
                option = network.locator('option[value="approved_https"]')
                hint = page.locator("#sb-https-unavailable")
                expect(network).to_have_value("packages")
                if https_configured:
                    expect(option).to_be_enabled()
                    expect(hint).to_have_count(0)
                    network.select_option("approved_https")
                else:
                    expect(option).to_be_disabled()
                    expect(hint).to_be_visible()
                    expect(hint).to_contain_text("HTTPS proxy")
                    page.locator("#locale").select_option("zh-CN", force=True)
                    expect(hint).to_contain_text("HTTPS 代理")
                    expect(option).to_be_disabled()
                    page.locator("#locale").select_option("en", force=True)
                    expect(hint).to_contain_text("HTTPS proxy")
                    expect(network).to_have_value("packages")
                assert "proxy.invalid" not in page.locator("#sb-policies").inner_text()
                with page.expect_response(
                    lambda r: r.url.endswith("/api/sandbox/profiles") and r.request.method == "POST"
                ) as created_prof:
                    page.locator("[data-sb-action=create]").click()
                assert created_prof.value.ok
                created_policy = created_prof.value.json()
                expected_policy = "approved_https" if https_configured else "packages"
                assert created_policy["network"] == expected_policy
                expect(page.locator("#sb-policies")).to_contain_text(f"v{created_policy['revision']}")
                (original,) = page.request.get("/api/tasks/" + ids["task"] + "/sandboxes").json()
                assert original["profile_network"] == "packages" and original["profile_revision"] == 1
                # Edit Coordinator: check single switch, file-permission gate, and revision chooser with 2 policies.
                page.goto(base + "/#edit/" + ids["agents"]["Coordinator"])
                expect(page.locator("#sb-grant-toggle")).to_be_visible()
                expect(page.locator("#sb-grant-toggle")).not_to_be_checked()
                # Uncheck files_write -> switch becomes disabled with hint.
                files_write = page.locator('input[name="capability_groups"][value="files_write"]')
                if files_write.is_checked():
                    files_write.uncheck()
                expect(page.locator("#sb-grant-toggle")).to_be_disabled()
                expect(page.locator("#sb-files-needed-warn")).to_be_visible()
                files_write.check()
                expect(page.locator("#sb-grant-toggle")).to_be_enabled()
                # Composer simplified preview + Settings + inline shared confirmation (SC-02 / SC-03).
                page.goto(base + "/#router")
                composer = page.locator("#composer")
                expect(composer).to_have_value("")
                composer.click()
                for handle in ["developer", "tester"]:
                    composer.press_sequentially(" @" + handle)
                    page.locator(
                        f'#suggestions [data-mention="{ids["agents"][handle.title()]}"]'
                    ).click()
                composer.press_sequentially(" Check files")
                expect(page.locator("#sb-picker")).to_contain_text("Dedicated sandbox")
                expect(page.locator("[data-sb-toggle-settings]")).to_be_visible()
                page.locator("[data-sb-toggle-settings]").click()
                boxes = page.locator("#sb-picker [data-sb-agent]")
                expect(boxes).to_have_count(2)
                boxes.first.select_option("shared")
                boxes.last.select_option("none")
                # Submit triggers inline confirmation naming affected agents (not window.confirm).
                page.locator("#send").click()
                expect(page.locator("[data-sb-confirm-box]")).to_be_visible()
                expect(page.locator("[data-sb-confirm-box]")).to_contain_text("Developer")
                with page.expect_response(
                    lambda r: r.url.endswith("/api/tasks") and r.request.method == "POST"
                ) as created:
                    page.locator("[data-sb-confirm-yes]").click()
                payload = created.value.request.post_data_json
                assert payload["confirm_shared"] is True
                assert sorted(payload["sandbox_choices"].values()) == ["none", "shared"]
                assert created.value.ok
                projects = page.request.get(
                    "/api/tasks/" + created.value.json()["id"] + "/sandboxes"
                ).json()
                assert len(projects) == 1 and projects[0]["mode"] == "shared"
                # Exercise 409 sandbox_choice_required chooser when --history two-used is seeded (SC-05).
                if ids.get("history_variant") == "two-used" and ids.get("history_thread"):
                    page.goto(base + "/#thread/" + ids["history_thread"])
                    open_sandbox_panel(page)
                    with page.expect_response(
                        lambda r: r.url.endswith("/sandboxes") and r.request.method == "POST"
                    ) as conflict:
                        page.locator("[data-sb-action=enable]").first.click()
                    assert conflict.value.status == 409
                    assert conflict.value.json() == {"error": "sandbox_choice_required"}
                    expect(page.locator("#sb-choice-panel")).to_be_visible()
                    expect(page.locator("#sb-choice-panel [data-sb-action=restore]")).to_have_count(2)
                    with page.expect_response(
                        lambda r: r.url.endswith("/sandboxes") and r.request.method == "POST"
                    ) as restored:
                        page.locator("#sb-choice-panel [data-sb-action=restore]").first.click()
                    assert restored.value.ok
                    expect(page.locator("#sb-choice-panel")).to_have_count(0)
            if role == "foreign":
                assert page.request.get("/api/tasks/" + ids["task"] + "/sandboxes").status == 404
            page.close()
        browser.close()
    print("Browser checks passed", flush=True)


async def serve(store, folder, args, ids):
    fixture = Fixture(folder)
    counter = 0
    model_attempts = 0
    active_scenario = {}
    scenario_contacts = {"dns": 0, "origin": 0, "proxy": 0}

    def read_scenario():
        nonlocal active_scenario
        path = folder / "scenario.json"
        if not path.exists():
            return active_scenario
        try:
            data = json.loads(path.read_text())
            if isinstance(data, dict):
                active_scenario = data
        except (ValueError, OSError):
            pass
        return active_scenario

    def apply_history_scenario(sc):
        hist_cmd = sc.get("history")
        htask = ids.get("history_task")
        hprojs = ids.get("history_projects") or []
        if not hist_cmd or not htask or not hprojs:
            return
        target = hprojs[-1]
        with store.connection(True) as db:
            if hist_cmd == "busy":
                db.execute(
                    "UPDATE sandbox_workspaces SET holder='held-op', deadline=%s WHERE id=%s",
                    (time.time() + 600, target),
                )
            elif hist_cmd == "stopping":
                db.execute("UPDATE sandbox_workspaces SET state='stopping' WHERE id=%s", (target,))
            elif hist_cmd == "quarantined":
                db.execute("UPDATE sandbox_workspaces SET state='quarantined' WHERE id=%s", (target,))
            elif hist_cmd == "incompatible":
                db.execute("UPDATE sandbox_workspaces SET skills='[\"other-skill\"]'::jsonb WHERE id=%s", (target,))
            elif hist_cmd == "input-revoked":
                db.execute(
                    """UPDATE sandbox_workspaces
                       SET sources='[{"kind":"generated","scope":"main-other"}]'::jsonb
                       WHERE id=%s""",
                    (target,),
                )
            elif hist_cmd == "seed-source-revoked":
                db.execute(
                    """UPDATE sandbox_workspaces SET state='deleting'
                       WHERE id IN (
                           SELECT r.project FROM sandbox_revisions r
                           JOIN sandbox_seeds s ON s.source = r.id
                           WHERE s.project = ANY(%s)
                       )""",
                    (hprojs,),
                )
            elif hist_cmd == "seed-manifest-changed":
                db.execute(
                    """UPDATE sandbox_revisions SET manifest='{"tampered":true}'::jsonb
                       WHERE id IN (SELECT source FROM sandbox_seeds WHERE project = ANY(%s))""",
                    (hprojs,),
                )
            elif hist_cmd == "installed-copy":
                db.execute(
                    "UPDATE sandbox_seeds SET installed=true WHERE project = ANY(%s) AND NOT baseline",
                    (hprojs,),
                )

    def model(request):
        nonlocal counter, model_attempts
        sc = read_scenario()
        body = json.loads(request.content)
        if b"data:image/" in request.content or b"data:application/pdf" in request.content:
            fixture.media_requests += 1
        m_mode = sc.get("model")
        if m_mode == "timeout-503-503":
            model_attempts += 1
            if model_attempts == 1:
                raise httpx.ReadTimeout("Simulated model timeout")
            return httpx.Response(503, json={"error": {"message": "Simulated 503"}})
        if m_mode == "timeout-success":
            model_attempts += 1
            if model_attempts == 1:
                raise httpx.ReadTimeout("Simulated model timeout")
            return httpx.Response(200, json={"choices": [{"message": {"content": "Recovered."}}]})
        tools = {t["function"]["name"] for t in body.get("tools", [])}
        if m_mode == "parallel-execute" and "execute" in tools and body["messages"][-1]["role"] == "user":
            counter += 1
            return httpx.Response(
                200,
                json={"choices": [{"message": instruction("execute", {"command": "true"}, f"par-{counter}")}]},
            )
        message = {"content": "Fixture complete."}
        script = folder / "next.json"
        if script.exists():
            calls = json.loads(script.read_text())
            if calls:
                counter += 1
                message = instruction(*calls.pop(0), f"call-{counter}")
                script.write_text(json.dumps(calls))
        elif "execute" in tools and body["messages"][-1]["role"] == "user":
            message = instruction("execute", {"command": "true"}, "fixture")
        return httpx.Response(200, json={"choices": [{"message": message}]})

    server = uvicorn.Server(
        uvicorn.Config(create_app(store), access_log=False, log_level="warning")
    )

    async def worker():
        async with httpx.AsyncClient(transport=httpx.MockTransport(model)) as client:
            w = Worker(store, ChatModel(client), None)
            while not server.should_exit:
                if not await w.once():
                    await asyncio.sleep(0.25)

    def inspect():
        sc = read_scenario()
        if sc.get("history"):
            apply_history_scenario(sc)
        clock = folder / "advance.json"
        if clock.exists():
            try:
                advance(store, json.loads(clock.read_text()))
                clock.rename(folder / "advanced.json")
            except (ValueError, TypeError, AttributeError):
                clock.rename(folder / "rejected.json")
        with store.connection() as db:
            rows = db.execute(
                """SELECT id,project,state,attempt,generation FROM sandbox_operations ORDER BY created"""
            ).fetchall()
            ctrl_counts = db.execute(
                """SELECT task, actor, count(*)::int AS n FROM sandbox_controls GROUP BY task, actor"""
            ).fetchall()
            phases = db.execute(
                """SELECT seq, run, data FROM run_events WHERE kind='sandbox_phase' ORDER BY seq"""
            ).fetchall()
        (folder / "status.json").write_text(
            json.dumps(
                {
                    "calls": len(fixture.executions),
                    "creations": fixture.creates,
                    "stops": len(fixture.stops),
                    "operations": rows,
                    "media_requests": fixture.media_requests,
                    "scenario": sc,
                    "contacts": scenario_contacts,
                    "controls_count": ctrl_counts,
                    "phases": phases,
                }
            )
        )

    async def monitor():
        while not server.should_exit:
            await sandbox_engine.reconcile(store, fixture)
            await asyncio.to_thread(inspect)
            await asyncio.sleep(0.5)

    with (
        socket.socket() as sock,
        patch.object(sandbox_projects, "capable_worker", return_value=True),
        patch.object(sandbox_provider, "OpenSandbox", return_value=fixture),
    ):
        sock.bind(("127.0.0.1", 0))
        url = "http://127.0.0.1:" + str(sock.getsockname()[1])
        running = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if running.done():
                await running
                raise RuntimeError("Fixture startup failed")
            await asyncio.sleep(0.1)
        print(json.dumps({"url": url, "controls": str(folder), **ids}), flush=True)
        tasks = [asyncio.create_task(worker()) for _ in range(args.workers)]
        tasks.append(asyncio.create_task(monitor()))
        try:
            if args.check_browser:
                await asyncio.to_thread(
                    check_browser, url, (folder / "password").read_text(), ids,
                    args.https_proxy == "configured",
                )
                server.should_exit = True
            await running
        finally:
            server.should_exit = True
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await running


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["serve"])
    parser.add_argument("--seed-foreign", action="store_true")
    parser.add_argument("--check-browser", action="store_true")
    parser.add_argument("--https-proxy", choices=["configured", "missing", "blank"], default="configured")
    parser.add_argument("--workers", type=int, choices=[1, 2], default=2)
    parser.add_argument(
        "--history",
        choices=[
            "one-used",
            "empty-only",
            "empty-mixed",
            "empty-incompatible",
            "two-used",
            "seeded",
            "mixed",
            "blocked",
        ],
        default=None,
    )
    args = parser.parse_args()
    if args.history and args.https_proxy != "configured":
        parser.error("--history requires the configured fixture proxy for its second policy")
    dsn = guard(os.getenv("AGENTOS_TEST_DB_URL", "postgresql:///agentos_test"))
    with (
        temporary_test_schema(dsn, prefix="sw_test") as (schema, scoped),
        tempfile.TemporaryDirectory() as temp,
    ):
        folder = Path(temp)
        password = secrets.token_urlsafe(32)
        (folder / "password").write_text(password)
        (folder / "password").chmod(0o600)
        (folder / "channels.yaml").write_text(
            "users: {owner: example-owner, member: example-member}\nrepositories:\n"
            "  Demo/Billing: {developers: [owner], testers: [member], reviewers: []}\n"
        )
        os.environ.update(
            AGENTOS_CREDENTIAL_KEY=Fernet.generate_key().decode(),
            AGENTOS_CHANNEL_MAP=str(folder / "channels.yaml"),
            AGENTOS_SANDBOX_ENABLED="1",
            AGENTOS_SANDBOX_IMAGE="fixture@sha256:" + "a" * 64,
            AGENTOS_SANDBOX_CACHE_IP="10.96.1.2",
            AGENTOS_SANDBOX_CERT_SHA256="b" * 64,
            AGENTOS_MODEL_KEY="controlled-only",
        )
        if args.https_proxy == "missing":
            os.environ.pop("AGENTOS_SANDBOX_HTTPS_PROXY", None)
        else:
            os.environ["AGENTOS_SANDBOX_HTTPS_PROXY"] = (
                "http://proxy.invalid:3128" if args.https_proxy == "configured" else "  "
            )
        store = Store(Settings(scoped, password=password))
        try:
            store.initialize()
            ids = seed(store, folder, args.seed_foreign, history_variant=args.history)
            asyncio.run(serve(store, folder, args, ids | {"schema": schema}))
        finally:
            store.close()


if __name__ == "__main__":
    main()
