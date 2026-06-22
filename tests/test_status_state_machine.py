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


# ── _reconcile_status: in-memory takes precedence ──────────


def test_reconcile_marks_transcribing_when_pipeline_running(tmp_meetings, monkeypatch):
    make_meeting(tmp_meetings, "m1", status="uploaded")
    monkeypatch.setattr(server, "_pipeline_status", "running")
    monkeypatch.setattr(server, "_pipeline_meeting_id", "m1")
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "transcribing"
    assert changed is True


def test_reconcile_marks_analyzing_when_analysis_running(tmp_meetings, monkeypatch):
    make_meeting(tmp_meetings, "m1", status="ready_for_analysis", has_meeting_json=True)
    monkeypatch.setattr(server, "_analysis_status", "running")
    monkeypatch.setattr(server, "_analysis_meeting_id", "m1")
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "analyzing"
    assert changed is True


def test_reconcile_ignores_in_memory_for_different_meeting(tmp_meetings, monkeypatch):
    make_meeting(tmp_meetings, "m1", status="uploaded")
    monkeypatch.setattr(server, "_pipeline_status", "running")
    monkeypatch.setattr(server, "_pipeline_meeting_id", "m_other")
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "uploaded"
    assert changed is False


# ── _reconcile_status: orphan recovery ─────────────────────


def test_reconcile_orphan_transcribing_with_meeting_json_becomes_ready(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="transcribing", has_meeting_json=True)
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "ready_for_analysis"
    assert changed is True


def test_reconcile_orphan_transcribing_without_meeting_json_becomes_error(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="transcribing")
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "error"
    assert result["last_error_at"] == "transcribe"
    assert "interrupted" in result["last_error_msg"]
    assert changed is True


def test_reconcile_orphan_analyzing_with_summary_becomes_done(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="analyzing", has_meeting_json=True, has_summary=True)
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "done"
    assert changed is True


def test_reconcile_orphan_analyzing_without_summary_becomes_error(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="analyzing", has_meeting_json=True)
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "error"
    assert result["last_error_at"] == "analyze"
    assert "interrupted" in result["last_error_msg"]
    assert changed is True


# ── _reconcile_status: legacy migration ────────────────────


def test_reconcile_legacy_processing_with_meeting_json_becomes_ready(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="processing", has_meeting_json=True)
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "ready_for_analysis"
    assert changed is True


def test_reconcile_legacy_done_with_summary_keeps_done_and_backfills_completed_at(tmp_meetings):
    make_meeting(
        tmp_meetings, "m1", status="done", has_meeting_json=True, has_summary=True
    )
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert meta.get("analysis_completed_at") is None  # not yet backfilled
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "done"
    assert result["analysis_completed_at"] is not None
    assert changed is True


def test_reconcile_missing_status_with_only_audio_becomes_uploaded(tmp_meetings):
    d = tmp_meetings / "m_legacy"
    (d / "input").mkdir(parents=True, exist_ok=True)
    (d / "input" / "meeting.m4a").write_bytes(b"\x00")
    (d / "meta.json").write_text(
        json.dumps({"id": "m_legacy", "audio_file": "meeting.m4a"}),
        encoding="utf-8",
    )
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = d / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m_legacy", dict(meta))
    assert result["status"] == "uploaded"
    assert changed is True


def test_reconcile_noop_when_status_matches_reality(tmp_meetings):
    # done state with all artifacts and analysis_completed_at already set
    make_meeting(
        tmp_meetings,
        "m1",
        status="done",
        has_meeting_json=True,
        has_summary=True,
        analysis_completed_at="2026-06-01T12:00:00",
    )
    # Load meta directly without calling _meeting_meta (which reconciles)
    meta_file = tmp_meetings / "m1" / "meta.json"
    meta = json.loads(meta_file.read_text(encoding="utf-8"))
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "done"
    assert changed is False


# ── _meeting_meta integration: reconcile result persists ───


def test_meeting_meta_persists_reconcile_changes(tmp_meetings):
    # Legacy meeting: status="processing" but meeting.json exists
    make_meeting(tmp_meetings, "m1", status="processing", has_meeting_json=True)
    meta1 = server._meeting_meta("m1")
    assert meta1["status"] == "ready_for_analysis"

    # Second read from disk (bypass cache) — must also be ready_for_analysis
    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] == "ready_for_analysis"


def test_meeting_meta_does_not_write_when_no_change(tmp_meetings, monkeypatch):
    make_meeting(
        tmp_meetings,
        "m1",
        status="done",
        has_meeting_json=True,
        has_summary=True,
        analysis_completed_at="2026-06-01T12:00:00",
    )
    meta_path = tmp_meetings / "m1" / "meta.json"
    mtime_before = meta_path.stat().st_mtime
    # Sleep tiny to ensure mtime granularity would differ if we wrote
    import time as _t
    _t.sleep(0.05)
    server._meeting_meta("m1")
    assert meta_path.stat().st_mtime == mtime_before
