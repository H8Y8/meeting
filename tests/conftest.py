"""Shared pytest fixtures for meeting status state-machine tests."""

import json
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from web import server


@pytest.fixture
def tmp_meetings(monkeypatch, tmp_path):
    """Redirect all server data paths into tmp_path. Reset global pipeline state."""
    base = tmp_path
    meetings_dir = base / "data" / "meetings"
    data_input = base / "data" / "input"
    data_intermediate = base / "data" / "intermediate"
    data_output = base / "data" / "output"
    for d in (meetings_dir, data_input, data_intermediate, data_output):
        d.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(server, "BASE", base)
    monkeypatch.setattr(server, "MEETINGS_DIR", meetings_dir)
    monkeypatch.setattr(server, "DATA_INPUT", data_input)
    monkeypatch.setattr(server, "DATA_INTERMEDIATE", data_intermediate)
    monkeypatch.setattr(server, "DATA_OUTPUT", data_output)

    # Reset global pipeline / analysis state so tests are isolated
    monkeypatch.setattr(server, "_pipeline_proc", None)
    monkeypatch.setattr(server, "_pipeline_log", [])
    monkeypatch.setattr(server, "_pipeline_status", "idle")
    monkeypatch.setattr(server, "_pipeline_meeting_id", None)
    monkeypatch.setattr(server, "_analysis_log", [])
    monkeypatch.setattr(server, "_analysis_status", "idle")
    monkeypatch.setattr(server, "_analysis_meeting_id", None)
    monkeypatch.setattr(server, "_analysis_task", None)

    return meetings_dir


@pytest.fixture
def client(tmp_meetings):
    return TestClient(server.app)


def make_meeting(
    meetings_dir: Path,
    mid: str,
    *,
    status: str | None = None,
    has_meeting_json: bool = False,
    has_summary: bool = False,
    audio_file: str = "meeting.m4a",
    **extra_meta,
) -> Path:
    """Build a meeting dir with the requested artifacts. Returns the meeting dir."""
    d = meetings_dir / mid
    (d / "input").mkdir(parents=True, exist_ok=True)
    (d / "input" / audio_file).write_bytes(b"\x00")

    if has_meeting_json:
        (d / "intermediate").mkdir(parents=True, exist_ok=True)
        (d / "intermediate" / "meeting.json").write_text("{}", encoding="utf-8")

    if has_summary:
        (d / "output").mkdir(parents=True, exist_ok=True)
        (d / "output" / "meeting_summary.md").write_text("dummy", encoding="utf-8")

    meta: dict = {
        "id": mid,
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "audio_file": audio_file,
        "title": mid,
    }
    if status is not None:
        meta["status"] = status
    meta.update(extra_meta)

    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return d
