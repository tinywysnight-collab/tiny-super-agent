"""Acceptance panel controls must be real operations, scoped to their own preset."""

import pytest
from peer_scenarios import PeerScenarios

from agentos.store import uid


@pytest.mark.parametrize(
    "fault,expected",
    [
        ("paused_consent", {"capture_pending", "late_response"}),
        ("paused_question", {"capture_pending", "late_response"}),
        ("paused_watchdog", {"capture_pending", "late_response"}),
        ("consent", {"capture_pending", "late_response"}),
        ("decline", {"capture_pending", "repeat_answer"}),
        ("answer_first", {"repeat_answer", "reverse_conflict"}),
        ("first_park", {"history_control"}),
        ("first_queued", {"history_control"}),
        ("before_park", set()),
    ],
)
def test_replay_actions_are_scoped(fault, expected):
    assert set(PeerScenarios.replay_actions(fault)) == expected


def test_history_control_is_never_claimed(pg_dsn, tmp_path):
    from acceptance_multi_agent import _seed_users

    _seed_users(pg_dsn)
    panel = PeerScenarios(pg_dsn, {}, [], None, None, tmp_path)
    try:
        panel.task = panel.db.enqueue(panel.alice, "Ready", uid(), agent="general")
        panel.db.finish(panel.db.claim(), "completed", "Ready")
        action = {"peer_action": "history_control"}
        assert panel.control(action) == {"error": "unsupported_action"}
        panel.actions = panel.replay_actions("first_queued")
        result = panel.control(action)
        assert result["message_seq"] > 0
        assert not panel.db.claim()
        with panel.db.connection() as db:
            row = db.execute(
                """SELECT r.state, r.attempts, m.consumed_by_run, f.display_name
                   FROM messages m JOIN runs r ON r.id=m.run
                   JOIN thread_files f ON f.task=m.task AND f.message_seq=m.seq
                   WHERE m.task=%s AND m.seq=%s AND m.text LIKE '%%SKIPPED-15%%'""",
                (panel.task["id"], result["message_seq"]),
            ).fetchone()
            assert row == {
                "state": "cancelled",
                "attempts": 0,
                "consumed_by_run": None,
                "display_name": "skipped15.txt",
            }
    finally:
        panel.db.close()
