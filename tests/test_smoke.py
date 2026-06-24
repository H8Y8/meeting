"""Smoke test — confirms test infra works."""

from tests.conftest import make_meeting


def test_app_can_import_and_listing_empty(client):
    resp = client.get("/api/meetings")
    assert resp.status_code == 200
    assert resp.json() == []


def test_make_meeting_helper(tmp_meetings):
    d = make_meeting(tmp_meetings, "m1", status="uploaded")
    assert (d / "meta.json").exists()
    assert (d / "input" / "meeting.m4a").exists()
