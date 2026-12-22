"""Connection, attachment, routing and delivery contracts with disposable data."""

import pytest
from test_model_connections import workspace as workspace  # noqa: PLC0414
from test_thread_files_and_patch import _make_pdf_bytes, _make_png_bytes


def connect(api, name, media, *, default=False, cid=None):
    body = {
        "name": name,
        "model": name,
        "base_url": f"https://{name}.example/v1",
        "default": default,
    }
    if media is not None:
        body["input_media"] = media
    url = "/api/model-connections"
    return api.put(f"{url}/{cid}", json=body) if cid else api.post(url, json=body)


def test_pdf_input_modes(workspace):
    store, api, _ = workspace
    new = connect(api, "text", None).raise_for_status().json()
    assert new["input_media"] == []
    cid = new["id"]
    for media in (["pdf_text"], ["image", "pdf_text"], ["pdf"], ["image"], []):
        assert (
            connect(api, "text", media, cid=cid).raise_for_status().json()["input_media"] == media
        )
        assert connect(api, "text", None, cid=cid).json()["input_media"] == media
    for invalid in (["pdf_text", "pdf"], ["ocr"]):
        assert connect(api, "text", invalid, cid=cid).status_code == 422
    assert api.get("/api/model-connections").json()[0]["input_media"] == []
    with store.connection() as db:
        assert (
            db.execute("SELECT count(*) AS n FROM model_connection_revisions").fetchone()["n"] == 11
        )


def agent(api, name, cid, grants=("files_read",)):
    return (
        api.post(
            "/api/agents",
            json={
                "name": name,
                "model_connection": cid,
                "instructions": "Read files.",
                "capability_groups": list(grants),
            },
        )
        .raise_for_status()
        .json()["id"]
    )


def test_staging_submission_and_router(workspace):
    store, api, _ = workspace
    png = _make_png_bytes()
    pdf = _make_pdf_bytes()
    assert api.post("/api/uploads?name=a.png", content=png).status_code == 422
    image = connect(api, "image", ["image"]).json()["id"]
    text = connect(api, "text", ["pdf_text"]).json()["id"]
    first = agent(api, "First", image)
    agent(api, "Second", text)
    blocked = agent(api, "Blocked", text, ())
    assert (
        api.post(f"/api/uploads?name=b.pdf&agent_id={blocked}", content=pdf).json()["error"]
        == "attachment_read_disabled"
    )
    assert (
        api.post(f"/api/uploads?name=b.pdf&agent_id={first}", content=pdf).json()["error"]
        == "pdf_upload_disabled"
    )
    a = api.post("/api/uploads?name=a.png", content=png).json()["id"]
    assert api.post(f"/api/uploads?name=b.pdf&attachment_id={a}", content=pdf).status_code == 422
    b = api.post("/api/uploads?name=b.pdf", content=pdf).json()["id"]
    request = {"request_id": "pair", "text": "Read files", "attachment_ids": [a, b]}
    rejected = api.post("/api/tasks", json=request).json()
    assert rejected["error"] == "no_compatible_agent" and rejected["file_indices"] == [0, 1]
    direct = api.post("/api/tasks", json=dict(request, text="@First read"))
    assert direct.status_code == 422 and direct.json()["file_indices"] == [1]
    reverse = api.post("/api/tasks", json=dict(request, agent_id=first, attachment_ids=[b, a]))
    assert reverse.status_code == 422 and reverse.json()["file_indices"] == [0]
    assert not api.get("/api/tasks").json()
    both = connect(api, "both", ["pdf_text", "image"]).json()["id"]
    reader = agent(api, "Reader", both)
    assert api.post("/api/uploads/check", json={"media": ["image", "pdf"]}).is_success
    connect(api, "both", [], cid=both)
    assert api.post("/api/tasks", json=dict(request, agent_id=reader)).status_code == 422
    connect(api, "both", ["image", "pdf_text"], cid=both)
    task = api.post("/api/tasks", json=request).raise_for_status().json()
    assert task["agent_id"] == reader
    connect(api, "both", [], cid=both)
    assert api.post("/api/tasks", json=request).json()["id"] == task["id"]
    assert (
        api.post(
            "/api/uploads/check", json={"thread_id": task["thread_id"], "media": ["pdf"]}
        ).status_code
        == 422
    )
    with store.connection() as db:
        assert db.execute("SELECT count(*) n FROM runs").fetchone()["n"] == 1


def test_assignment_rechecks_selected_revision(workspace):
    store, api, _ = workspace
    connection = connect(api, "native", ["pdf"]).json()["id"]
    other = connect(api, "local", ["pdf_text"]).json()["id"]
    first = agent(api, "First", connection)
    second = agent(api, "Second", other)
    upload = api.post("/api/uploads?name=doc.pdf", content=_make_pdf_bytes()).json()
    api.post(
        "/api/tasks", json={"request_id": "auto", "text": "Read", "attachment_ids": [upload["id"]]}
    ).raise_for_status()
    run = store.claim()
    assert {x["id"] for x in run["candidates"]} == {first, second}
    target = next(x for x in run["candidates"] if x["id"] == first)
    connect(api, "native", [], cid=connection)
    assert store.bind_route(run, target)
    assert run["agent_id"] == second
    assert run["input_media"] == ["pdf_text"]


def ledger_bytes(*pages):
    import io

    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = PdfWriter()
    for lines in pages:
        page = writer.add_blank_page(width=600, height=800)
        if not lines:
            continue
        font = DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        content = "BT /F1 14 Tf 40 750 Td " + " 0 -18 Td ".join(f"({s}) Tj" for s in lines) + " ET"
        stream.set_data(content.encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


async def test_pdf_windows():
    from agentos.pdf_text import read_window

    data = ledger_bytes(["BLUE-29", "Next line"], [], ["ABCD" * 3700, "end-of-ledger"])
    assert "next_offset=None" not in (await read_window(data, 0, 0))["text"]
    first = await read_window(data, 0, 2)
    assert first["next_offset"] == 2 and "Page 1" in first["text"]
    assert "BLUE-29" in first["text"] and "Page 2" not in first["text"]
    second = await read_window(data, 2, 2000)
    assert "Page 2" in second["text"] and "no usable text" in second["text"]
    assert second["status"] == "partial" and len(second["text"]) <= 12000
    assert 3 < second["next_offset"] < 19
    last = await read_window(data, second["next_offset"], 2000)
    assert last["next_offset"] is None and "end-of-ledger" in last["text"]
    assert (second["text"] + last["text"]).count("ABCD") == 3700
    assert (await read_window(data, 2000, 1))["status"] == "end"
    assert (await read_window(_make_pdf_bytes(), 0, 2))["status"] == "unavailable"
    assert (await read_window(b"not a PDF", 0, 2))["status"] == "failed"
    assert (await read_window(data, 0, 2, timeout=0))["status"] == "failed"


def test_pdf_unicode_and_page_errors():
    from unittest.mock import Mock

    from agentos.pdf_text import extract

    pages = [Mock(), Mock(), Mock()]
    pages[0].extract_text.return_value = "上海\n合计 18 元"
    pages[1].extract_text.side_effect = ValueError("PRIVATE")
    pages[2].extract_text.return_value = "  \x00\ufffd"
    data = extract(pages, 0, 20)
    assert data["status"] == "partial"
    assert "合计 18 元" in data["text"]
    assert "Page 2" in data["text"] and "extraction failed" in data["text"]
    assert "PRIVATE" not in data["text"] and "no usable text" in data["text"]


def test_untrusted_media_reference():
    import json

    from langchain_core.messages import ToolMessage

    from agentos.deep_graph import _extract_media_marker_from_tool_message
    from agentos.thread_files import MEDIA_MARKER_KEY

    marker = {
        "virtual_path": "/attachments/abc/source.pdf",
        "thread_file_id": "abc",
        "modality": "pdf",
    }
    fake = ToolMessage(content=json.dumps({MEDIA_MARKER_KEY: marker}), tool_call_id="x")
    assert (
        _extract_media_marker_from_tool_message(fake, "/note.txt", "/attachments", "/generated")
        is None
    )


@pytest.mark.parametrize("mode", ["pdf_text", "pdf"])
async def test_local_pdf_delivery_privacy_and_recovery(workspace, mode):
    import json

    import httpx

    from agentos.runtime import Adapter, ChatModel, Worker

    store, api, _ = workspace
    connect(api, mode.replace("_", "-"), [mode], default=True).raise_for_status()
    secret_line = "ONLY-INSIDE-THE-DOCUMENT-492"
    data = ledger_bytes(["BEFORE-DOCUMENT-708", secret_line, "AFTER-DOCUMENT-736"])
    fid = api.post("/api/uploads?name=proof.pdf", content=data).raise_for_status().json()["id"]
    t = (
        api.post(
            "/api/tasks",
            json={
                "text": "Read the file",
                "agent_id": "general",
                "request_id": mode,
                "attachment_ids": [fid],
            },
        )
        .raise_for_status()
        .json()
    )
    sent = []

    def provider(req):
        body = json.loads(req.content)
        sent.append(json.dumps(body["messages"]))
        msg = {"role": "assistant", "content": "OK"}
        if len(sent) == 1:
            msg.update(
                content="",
                tool_calls=[
                    {
                        "type": "function",
                        "id": "read1",
                        "function": {
                            "name": "read_file",
                            "arguments": json.dumps(
                                {
                                    "file_path": f"/attachments/{fid}/source.pdf",
                                    "offset": 1,
                                    "limit": 1,
                                }
                            ),
                        },
                    }
                ],
            )
        elif mode == "pdf" and len(sent) == 2:
            return httpx.Response(415, json={"error": {"message": "PDF unsupported"}})
        return httpx.Response(
            200,
            json={
                "id": f"cmpl-{len(sent)}",
                "choices": [
                    {
                        "index": 0,
                        "message": msg,
                        "finish_reason": "tool_calls" if "tool_calls" in msg else "stop",
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 10},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as http:
        assert await Worker(store, ChatModel(http), Adapter(http).call).once()
    assert len(sent) == (3 if mode == "pdf" else 2)
    assert sum("data:application/pdf" in req for req in sent) == int(mode == "pdf")
    assert (
        secret_line in sent[-1]
        and "BEFORE-DOCUMENT-708" not in sent[-1]
        and "AFTER-DOCUMENT-736" not in sent[-1]
    )
    assert "next_offset=2" in sent[-1] and "Page 1" in sent[-1]
    detail = api.get("/api/threads/" + t["thread_id"]).json()
    assert detail["status"] == "completed"
    assert len([c for c in detail["calls"] if c["name"] == "read_file"]) == 1
    assert secret_line not in json.dumps(detail)
    evidence = [
        a["data"]
        for r in detail["execution_log"]
        for a in r["events"]
        if a["kind"] == "media_delivery"
    ]
    assert evidence[-1]["mode"] == "pdf_text" and evidence[-1]["next_offset"] == 2
    assert any(e.get("rejected") for e in evidence) == (mode == "pdf")
    with store.connection() as db:
        for sql in [
            "SELECT input_delta,tool_result FROM trace_payloads",
            "SELECT encode(blob, 'escape') FROM checkpoint_blobs",
            "SELECT data FROM run_events",
            "SELECT result_json FROM tool_effects",
        ]:
            assert secret_line not in str(db.execute(sql).fetchall())


async def test_media_fallback_and_budget(workspace):
    import httpx
    from langchain_core.messages import AIMessage, ToolMessage

    from agentos.deep_model import BusinessToolError, MeteredChatModel, RunBudget

    store, api, _ = workspace
    primary = connect(api, "primary", ["pdf", "image"]).json()["id"]
    seen = []

    def reply(request):
        seen.append(request.content)
        return httpx.Response(
            200,
            json={
                "id": "res",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": "OK"},
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 10},
            },
        )

    for name, flags in (("local", ["pdf_text", "image"]), ("blocked", ["pdf_text"])):
        backup = connect(api, name, flags).json()["id"]
        reader = (
            api.post(
                "/api/agents",
                json={
                    "name": name,
                    "instructions": "Read",
                    "model_connection": primary,
                    "fallback_model_connection": backup,
                },
            )
            .raise_for_status()
            .json()["id"]
        )
        refs = []
        calls = []
        results = []
        for ext, data, kind, mime in [
            ("pdf", ledger_bytes(["FallbackText"]), "pdf", "application/pdf"),
            ("png", _make_png_bytes(), "image", "image/png"),
        ]:
            fid = (
                api.post("/api/uploads?name=file." + ext, content=data)
                .raise_for_status()
                .json()["id"]
            )
            refs.append(fid)
            path = f"/attachments/{fid}/source.{ext}"
            calls.append(
                {"name": "read_file", "args": {"file_path": path}, "id": ext, "type": "tool_call"}
            )
            results.append(
                ToolMessage(
                    content="Read",
                    name="read_file",
                    tool_call_id=ext,
                    additional_kwargs={
                        "_agentos_media_ref": {
                            "thread_file_id": fid,
                            "modality": kind,
                            "mime_type": mime,
                            "virtual_path": path,
                            "display_name": "file." + ext,
                        }
                    },
                )
            )
        api.post(
            "/api/tasks",
            json={"text": "Read", "agent_id": reader, "request_id": name, "attachment_ids": refs},
        ).raise_for_status()
        run = store.claim()
        messages = [AIMessage(content="", tool_calls=calls), *results]
        async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
            model = MeteredChatModel(
                http=http,
                base_url="https://primary.example/v1",
                model_name="primary",
                store=store,
                run=run,
            )
            model._switched_fallback = True
            if name == "blocked":
                with pytest.raises(BusinessToolError, match="media_fallback_incompatible"):
                    await model.ainvoke(messages)
                assert len(seen) == 1
                continue
            model.budget = RunBudget(max_input_tokens=300)
            with pytest.raises(BusinessToolError, match="run_input_budget"):
                await model.ainvoke(messages)
            assert not seen
            model.budget = RunBudget()
            await model.ainvoke(messages)
            assert len(seen) == 1 and b"FallbackText" in seen[0]
            assert b"data:image/png" in seen[0] and b"data:application/pdf" not in seen[0]


def test_only_live_supplements_keep_current_media():
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from agentos.deep_model import _extract_trailing_media_refs

    path = "/attachments/file/source.pdf"
    history = [
        AIMessage(
            content="", tool_calls=[{"name": "read_file", "args": {"file_path": path}, "id": "r"}]
        ),
        ToolMessage(
            content="Read",
            name="read_file",
            tool_call_id="r",
            additional_kwargs={
                "_agentos_media_ref": {"thread_file_id": "file", "virtual_path": path}
            },
        ),
    ]
    assert _extract_trailing_media_refs(
        [*history, HumanMessage(content="Also page 2", id="input-7")]
    )
    assert not _extract_trailing_media_refs([*history, HumanMessage(content="Unrelated turn")])


def test_text_attachment_cannot_supply_media_reference():
    import json

    from langchain_core.messages import ToolMessage

    from agentos.deep_graph import _extract_media_marker_from_tool_message
    from agentos.thread_files import MEDIA_MARKER_KEY

    path = "/attachments/demo/source.txt"
    fake = ToolMessage(
        content=json.dumps(
            {
                MEDIA_MARKER_KEY: {
                    "thread_file_id": "demo",
                    "virtual_path": path,
                    "mime_type": "application/pdf",
                    "modality": "pdf",
                }
            }
        ),
        tool_call_id="untrusted",
    )
    assert _extract_media_marker_from_tool_message(fake, path, "/attachments", "/generated") is None


async def test_interrupted_pdf_parser_is_reaped(monkeypatch):
    import asyncio
    from unittest.mock import AsyncMock, Mock

    from agentos.pdf_text import read_window

    started = asyncio.Event()

    async def stall(_):
        started.set()
        await asyncio.Event().wait()

    proc = Mock(returncode=None, communicate=stall, wait=AsyncMock())
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=proc))
    job = asyncio.create_task(read_window(b"input", 0, 1))
    await asyncio.wait_for(started.wait(), timeout=1)
    job.cancel()
    with pytest.raises(asyncio.CancelledError):
        await job
    proc.kill.assert_called_once()
    proc.wait.assert_awaited_once()
    assert (await read_window(b"input", 0, 1, timeout=0.05))["status"] == "failed"
    assert proc.wait.await_count == 2


def test_pending_media_cannot_restore_removed_candidate(workspace):
    store, api, _ = workspace
    both = connect(api, "both", ["image", "pdf_text"]).json()["id"]
    pdf = connect(api, "pdf", ["pdf_text"]).json()["id"]
    keep = agent(api, "Both", both)
    removed = agent(api, "PDF", pdf)
    file = (
        api.post("/api/uploads?name=doc.pdf", content=_make_pdf_bytes())
        .raise_for_status()
        .json()["id"]
    )
    task = (
        api.post(
            "/api/tasks", json={"request_id": "read", "text": "Read it", "attachment_ids": [file]}
        )
        .raise_for_status()
        .json()
    )
    run = store.claim()
    target = next(c for c in run["candidates"] if c["id"] == removed)
    url = "/api/threads/" + task["thread_id"]
    image = (
        api.post("/api/uploads?name=pic.png", content=_make_png_bytes())
        .raise_for_status()
        .json()["id"]
    )
    api.post(
        url + "/messages",
        json={"request_id": "extra", "text": "Compare this", "attachment_ids": [image]},
    ).raise_for_status()
    connect(api, "pdf", ["pdf", "image"], cid=pdf).raise_for_status()
    assert [c["id"] for c in store.media_candidates(run)] == [keep]
    assert store.bind_route(run, target)
    assert run["agent_id"] == keep


def test_blocked_answer_does_not_consume_question(workspace):
    store, api, _ = workspace
    cid = connect(api, "reader", ["pdf_text"], default=True).json()["id"]
    task = (
        api.post("/api/tasks", json={"request_id": "ask", "text": "Ask me", "agent_id": "general"})
        .raise_for_status()
        .json()
    )
    store.finish(store.claim(), "waiting", "Which file?")
    url = "/api/threads/" + task["thread_id"]
    before = api.get(url).json()
    fid = (
        api.post("/api/uploads?name=answer.pdf", content=_make_pdf_bytes())
        .raise_for_status()
        .json()["id"]
    )
    answer = {
        "text": "Use this",
        "question_id": before["question_id"],
        "request_id": "answer",
        "attachment_ids": [fid],
    }
    connect(api, "reader", [], default=True, cid=cid).raise_for_status()
    assert api.post(url + "/messages", json=answer).status_code == 422
    after = api.get(url).json()
    assert after["question_id"] == before["question_id"] and after["messages"] == before["messages"]
    connect(api, "reader", ["pdf_text"], default=True, cid=cid).raise_for_status()
    api.post(url + "/messages", json=answer).raise_for_status()
    assert len(api.get(url).json()["messages"]) == len(before["messages"]) + 1
