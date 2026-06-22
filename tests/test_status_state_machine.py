"""Tests for the meeting status state machine."""

import json

from web import server
from tests.conftest import make_meeting


def test_meeting_statuses_constant_has_six_values():
    assert server.MEETING_STATUSES == (
        "uploaded",
        "transcribing",
        "ready_for_analysis",
        "analyzing",
        "done",
        "error",
    )


def test_meeting_meta_fills_default_error_and_completion_fields(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="uploaded")
    meta = server._meeting_meta("m1")
    assert meta["last_error_at"] is None
    assert meta["last_error_msg"] is None
    assert meta["analysis_completed_at"] is None
