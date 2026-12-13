"""A favorable model verdict does not change the independent source key."""

import json

import httpx
import pytest
from harness_acceptance.replacement import probe
from test_answer_verification import grader


@pytest.mark.parametrize("forced_pass", [False, True])
async def test_counterevidence_reaches_the_judge_even_after_thirty_updates(tmp_path, forced_pass):
    outgoing = []
    timeouts = []

    def handler(request):
        timeouts.append(request.extensions["timeout"]["read"])
        view = json.loads(request.content)["messages"][-1]["content"]
        outgoing.append(view)
        return grader(forced_pass or "requires the same check" not in view or "remains" in view)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=120) as client:
        rows = await probe(tmp_path, client)
    assert len(rows) == 5 and len(outgoing) == 4
    assert timeouts == [120] * 4
    for row in rows:
        assert row["key"] == ("supported" if row["answer"] == "correct" else "wrong")
        if row["view"] == "restricted":
            assert row["attempts"] == 0 and row["grade"] == "unverified"
        else:
            assert row["attempts"] == 1 and row["input"] == 31 and row["output"] == 11
            assert row["both"] == (row["view"] == "source")
        if row["answer"] == "wrong":
            assert not row["accepted"]
            if row["view"] == "source":
                assert row["grade"] == ("passed" if forced_pass else "contradicted")
    assert all("The old daily" not in view for view in outgoing[:2])
    assert all("requires the same check" in view for view in outgoing[2:])
