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


# ── start_pipeline writes new status fields ────────────────


def test_start_pipeline_writes_transcribing_and_clears_errors(client, tmp_meetings, monkeypatch):
    # Prepare a meeting in error state with leftover error msgs
    make_meeting(
        tmp_meetings,
        "m1",
        status="error",
        last_error_at="transcribe",
        last_error_msg="prev failure",
    )

    # Stub subprocess so _run() does not actually invoke `make`
    class _AsyncIter:
        def __init__(self, lines):
            self._lines = list(lines)
        def __aiter__(self):
            return self
        async def __anext__(self):
            if not self._lines:
                raise StopAsyncIteration
            return self._lines.pop(0).encode("utf-8")

    class _FakeProc:
        returncode = 0
        stdout = _AsyncIter([])
        async def wait(self):
            return 0

    async def _fake_exec(*args, **kwargs):
        return _FakeProc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)

    resp = client.post("/api/pipeline/start", json={"meeting_id": "m1"})
    assert resp.status_code == 200
    body = resp.json()
    assert body.get("status") == "started"

    # Immediately re-read meta — _run() is async so it may or may not have completed,
    # but the synchronous write should have set transcribing before returning.
    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] in ("transcribing", "ready_for_analysis")  # depending on timing
    assert raw["last_error_at"] is None
    assert raw["last_error_msg"] is None


def test_on_pipeline_complete_success_sets_ready_for_analysis(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="transcribing")
    # Simulate that pipeline produced meeting.json in DATA_INTERMEDIATE
    server.DATA_INTERMEDIATE.mkdir(parents=True, exist_ok=True)
    (server.DATA_INTERMEDIATE / "meeting.json").write_text("{}", encoding="utf-8")

    server._on_pipeline_complete("m1", returncode=0)

    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] == "ready_for_analysis"
    assert raw["last_error_at"] is None


def test_on_pipeline_complete_failure_sets_error(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="transcribing")
    server._on_pipeline_complete("m1", returncode=1, error_msg="make failed: exit 1")

    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] == "error"
    assert raw["last_error_at"] == "transcribe"
    assert "make failed" in raw["last_error_msg"]


# ── analyze completion ─────────────────────────────────────


def test_on_analyze_complete_success_sets_done_with_timestamp(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="analyzing", has_meeting_json=True, has_summary=True)
    server._on_analyze_complete("m1", ok=True)

    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] == "done"
    assert raw["analysis_completed_at"] is not None
    assert raw["last_error_at"] is None


def test_on_analyze_complete_failure_sets_error(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="analyzing", has_meeting_json=True)
    server._on_analyze_complete("m1", ok=False, error_msg="API quota exceeded")

    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] == "error"
    assert raw["last_error_at"] == "analyze"
    assert "quota" in raw["last_error_msg"]


def test_run_claude_has_no_raw_meta_status_writes():
    """Regression: _run_claude must use _on_analyze_complete, not manual meta writes."""
    import inspect
    from web import server
    src = inspect.getsource(server.start_analysis)
    # Find the _run_claude body within start_analysis
    # Assert no raw 'meta["status"] =' inside _run_claude region
    claude_start = src.find("async def _run_claude")
    assert claude_start != -1, "_run_claude not found in start_analysis"
    claude_end = src.find("\n    if ai_cfg[\"provider\"]", claude_start)
    assert claude_end != -1, "end marker not found"
    claude_body = src[claude_start:claude_end]
    assert 'meta["status"]' not in claude_body, "_run_claude should use _on_analyze_complete, not raw meta writes"


# ── GET /api/meetings/{id} ─────────────────────────────────


def test_get_single_meeting_returns_reconciled(client, tmp_meetings):
    # Legacy meeting in old "processing" state with meeting.json present
    make_meeting(tmp_meetings, "m1", status="processing", has_meeting_json=True)
    resp = client.get("/api/meetings/m1")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ready_for_analysis"
    assert body["last_error_at"] is None
    assert body["analysis_completed_at"] is None


def test_get_single_meeting_404_when_missing(client):
    resp = client.get("/api/meetings/m_does_not_exist")
    assert resp.status_code == 404


# ── Regression: completion helpers bypass reconcile ────────


def test_on_pipeline_complete_failure_does_not_emit_reconcile_interrupted_message(tmp_meetings):
    """Regression: _on_pipeline_complete must bypass reconcile to avoid double-write
    of 'pipeline interrupted by server restart' before the real error is recorded."""
    make_meeting(tmp_meetings, "m1", status="transcribing")  # meta says transcribing
    # Simulate live state: _pipeline_status has flipped to "error" before helper runs
    # (this matches the actual call sequence in _run())
    server._on_pipeline_complete("m1", returncode=2, error_msg="make: target failed")

    raw = json.loads((tmp_meetings / "m1" / "meta.json").read_text(encoding="utf-8"))
    assert raw["status"] == "error"
    assert raw["last_error_at"] == "transcribe"
    assert "make: target failed" in raw["last_error_msg"]
    assert "interrupted by server restart" not in raw["last_error_msg"]
