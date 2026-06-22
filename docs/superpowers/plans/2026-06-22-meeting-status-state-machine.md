# Meeting Status State Machine Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把目前散在 `meta.json`、`_pipeline_status`、`_analysis_status` 的 meeting 狀態統合為一個 6 值線性 enum（`uploaded`/`transcribing`/`ready_for_analysis`/`analyzing`/`done`/`error`），讀取時自動 reconcile 並寫回 meta.json，順便完成既有 5 場舊會議資料的自動遷移。

**Architecture:** 沿用 FastAPI 單檔 `web/server.py` 架構，新增一個純函式 `_reconcile_status(meeting_id, meta) -> meta` 在 `_meeting_meta()` 結尾呼叫；發現實況與紀錄不符時修正並寫回。各 pipeline/analyze 寫入點抽出 `_on_pipeline_complete()` / `_on_analyze_complete()` helper 以便獨立測試。Frontend 新增 Alpine.js computed `nextActionCta`，由 `currentMeeting.status` 單一變數驅動主 CTA。

**Tech Stack:** Python 3, FastAPI, asyncio, pytest, pytest-asyncio, FastAPI TestClient, Alpine.js（既有）

**Spec:** `docs/superpowers/specs/2026-06-22-meeting-status-state-machine-design.md`

## Global Constraints

- 6 個合法 status 值：`uploaded`、`transcribing`、`ready_for_analysis`、`analyzing`、`done`、`error`，不得多也不得少。
- meta.json 所有現有欄位（`id`/`created`/`audio_file`/`original_filename`/`title`/`edits`/`has_results`）必須維持，新增的 3 個欄位（`last_error_at`/`last_error_msg`/`analysis_completed_at`）必須為 optional，預設 null。
- meta.json 不得再寫入舊值 `processing`；reconciliation 必須能把舊值 `processing` 自動轉成新值之一。
- 所有現有 API endpoint 的 response shape 必須相容（只能新增欄位、不能移除或重命名）。
- Reconciliation 修正後必須寫回 meta.json，但僅在實際有改動時寫回（避免每次 read 都 hit disk）。
- Frontend `web/index.html` 變更必須保留既有所有 tab、編輯器、追蹤功能。
- 沒有 frontend 自動化測試，只有手動 smoke。

---

### Task 1: 建立測試基礎建設

**Files:**
- Create: `tests/__init__.py`
- Create: `tests/conftest.py`
- Create: `tests/test_smoke.py`
- Modify: `requirements.txt`
- Create: `pytest.ini`

**Interfaces:**
- Consumes: 既有 `web/server.py` 的 `app`、`MEETINGS_DIR`、`BASE` 常數
- Produces:
  - pytest fixture `tmp_meetings(monkeypatch, tmp_path)` — 把 server 模組裡的 `MEETINGS_DIR`、`DATA_INPUT`、`DATA_INTERMEDIATE`、`DATA_OUTPUT`、`BASE` 全部 redirect 到 `tmp_path` 子目錄，回傳 `tmp_path / "data" / "meetings"`
  - pytest fixture `client(tmp_meetings)` — 回傳 `fastapi.testclient.TestClient(app)`
  - helper `make_meeting(meetings_dir, mid, *, status=None, has_meeting_json=False, has_summary=False, audio_file="meeting.m4a", **extra_meta)` — 在 tmp 目錄裡建立指定狀態的 meeting 資料

- [ ] **Step 1: 把 pytest 相關依賴加進 requirements.txt**

Modify `requirements.txt`，在 `# Utils` 段落下方加：

```
# Test
pytest>=8.0
pytest-asyncio>=0.23
```

- [ ] **Step 2: 建立 pytest.ini**

Create `pytest.ini`:

```ini
[pytest]
testpaths = tests
asyncio_mode = auto
```

- [ ] **Step 3: 建立 tests/__init__.py（空檔即可）**

```python
```

- [ ] **Step 4: 建立 tests/conftest.py**

Create `tests/conftest.py`:

```python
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
```

- [ ] **Step 5: 寫 smoke test 確認 fixture 與 import 都 OK**

Create `tests/test_smoke.py`:

```python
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
```

- [ ] **Step 6: 安裝 pytest 並執行 smoke test**

Run:
```bash
pip install pytest pytest-asyncio
pytest tests/test_smoke.py -v
```

Expected: 2 passed.

- [ ] **Step 7: Commit**

```bash
git add tests/__init__.py tests/conftest.py tests/test_smoke.py pytest.ini requirements.txt
git commit -m "test: add pytest infra + tmp_meetings/client fixtures + smoke tests"
```

---

### Task 2: 定義 MeetingStatus 常數與寫入新欄位的 helpers

**Files:**
- Modify: `web/server.py`（頂部常數區 + `_meeting_meta` 預設值）
- Create test: `tests/test_status_state_machine.py`（先寫一支 sanity test）

**Interfaces:**
- Consumes: Task 1 的 `tmp_meetings`、`make_meeting`
- Produces:
  - 模組層常數 `MEETING_STATUSES: tuple[str, ...]` — 6 個合法值
  - 模組層常數 `_TERMINAL_ERROR_AT: tuple[str, ...] = ("transcribe", "analyze")`
  - `_meeting_meta()` 讀取舊 meta 時自動補上 `last_error_at`/`last_error_msg`/`analysis_completed_at` 三個欄位，預設 `None`（為了讓後續 reconcile 與 API 回傳一致）

- [ ] **Step 1: 寫先失敗的測試**

Append to `tests/test_status_state_machine.py`（新檔）：

```python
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
```

- [ ] **Step 2: 跑測試驗證失敗**

Run: `pytest tests/test_status_state_machine.py -v`
Expected: FAIL（`AttributeError: module 'web.server' has no attribute 'MEETING_STATUSES'` + KeyError）

- [ ] **Step 3: 修改 server.py 加入常數與預設欄位填補**

In `web/server.py`，緊接著 `_pipeline_meeting_id: str | None = None` 之後（約 line 28）加：

```python
MEETING_STATUSES: tuple[str, ...] = (
    "uploaded",
    "transcribing",
    "ready_for_analysis",
    "analyzing",
    "done",
    "error",
)
```

並在 `_meeting_meta()` 函式（約 line 34-47）裡，在 `edits` 預設處理之後、return 之前加：

```python
    # New optional fields for state machine
    meta.setdefault("last_error_at", None)
    meta.setdefault("last_error_msg", None)
    meta.setdefault("analysis_completed_at", None)
```

- [ ] **Step 4: 跑測試確認 pass**

Run: `pytest tests/test_status_state_machine.py -v`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add web/server.py tests/test_status_state_machine.py
git commit -m "feat(server): define MeetingStatus constants and default new meta fields"
```

---

### Task 3: 實作 _reconcile_status 純函式 + 完整測試

**Files:**
- Modify: `web/server.py`（新增 `_reconcile_status` 函式，但 _meeting_meta 還不呼叫它）
- Modify: `tests/test_status_state_machine.py`

**Interfaces:**
- Consumes: 模組層 `_pipeline_status`/`_pipeline_meeting_id`/`_analysis_status`/`_analysis_meeting_id`、`MEETINGS_DIR`、`MEETING_STATUSES`
- Produces:
  - `_reconcile_status(meeting_id: str, meta: dict) -> tuple[dict, bool]` — 回傳 `(maybe_modified_meta, changed)`。`changed=True` 表示 meta 有被修改、呼叫端應寫回。不接觸 disk。

- [ ] **Step 1: 寫完整 reconcile_status 測試**

Append to `tests/test_status_state_machine.py`：

```python
# ── _reconcile_status: in-memory takes precedence ──────────


def test_reconcile_marks_transcribing_when_pipeline_running(tmp_meetings, monkeypatch):
    make_meeting(tmp_meetings, "m1", status="uploaded")
    monkeypatch.setattr(server, "_pipeline_status", "running")
    monkeypatch.setattr(server, "_pipeline_meeting_id", "m1")
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "transcribing"
    assert changed is True


def test_reconcile_marks_analyzing_when_analysis_running(tmp_meetings, monkeypatch):
    make_meeting(tmp_meetings, "m1", status="ready_for_analysis", has_meeting_json=True)
    monkeypatch.setattr(server, "_analysis_status", "running")
    monkeypatch.setattr(server, "_analysis_meeting_id", "m1")
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "analyzing"
    assert changed is True


def test_reconcile_ignores_in_memory_for_different_meeting(tmp_meetings, monkeypatch):
    make_meeting(tmp_meetings, "m1", status="uploaded")
    monkeypatch.setattr(server, "_pipeline_status", "running")
    monkeypatch.setattr(server, "_pipeline_meeting_id", "m_other")
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "uploaded"
    assert changed is False


# ── _reconcile_status: orphan recovery ─────────────────────


def test_reconcile_orphan_transcribing_with_meeting_json_becomes_ready(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="transcribing", has_meeting_json=True)
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "ready_for_analysis"
    assert changed is True


def test_reconcile_orphan_transcribing_without_meeting_json_becomes_error(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="transcribing")
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "error"
    assert result["last_error_at"] == "transcribe"
    assert "interrupted" in result["last_error_msg"]
    assert changed is True


def test_reconcile_orphan_analyzing_with_summary_becomes_done(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="analyzing", has_meeting_json=True, has_summary=True)
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "done"
    assert changed is True


def test_reconcile_orphan_analyzing_without_summary_becomes_error(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="analyzing", has_meeting_json=True)
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "error"
    assert result["last_error_at"] == "analyze"
    assert "interrupted" in result["last_error_msg"]
    assert changed is True


# ── _reconcile_status: legacy migration ────────────────────


def test_reconcile_legacy_processing_with_meeting_json_becomes_ready(tmp_meetings):
    make_meeting(tmp_meetings, "m1", status="processing", has_meeting_json=True)
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "ready_for_analysis"
    assert changed is True


def test_reconcile_legacy_done_with_summary_keeps_done_and_backfills_completed_at(tmp_meetings):
    make_meeting(
        tmp_meetings, "m1", status="done", has_meeting_json=True, has_summary=True
    )
    meta = server._meeting_meta("m1")
    assert meta["analysis_completed_at"] is None  # not yet backfilled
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
    meta = server._meeting_meta("m_legacy")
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
    meta = server._meeting_meta("m1")
    result, changed = server._reconcile_status("m1", dict(meta))
    assert result["status"] == "done"
    assert changed is False
```

- [ ] **Step 2: 跑測試驗證全失敗**

Run: `pytest tests/test_status_state_machine.py -v -k reconcile`
Expected: 全部 11 個 reconcile 測試 FAIL（AttributeError: no `_reconcile_status`）

- [ ] **Step 3: 實作 _reconcile_status 函式**

In `web/server.py`，緊接 `_save_meeting_meta` 之後（約 line 54）加：

```python
def _reconcile_status(meeting_id: str, meta: dict) -> tuple[dict, bool]:
    """Reconcile a meeting's persisted status against real-world state.

    Returns (maybe_modified_meta, changed). Caller is responsible for writing
    back to disk if `changed` is True.
    """
    changed = False
    d = _meeting_dir(meeting_id)
    has_meeting_json = (d / "intermediate" / "meeting.json").exists()
    has_summary = (d / "output" / "meeting_summary.md").exists()
    has_input = (d / "input").exists() and any((d / "input").iterdir())

    original_status = meta.get("status")

    def set_status(new_status, **extras):
        nonlocal changed
        if meta.get("status") != new_status:
            meta["status"] = new_status
            changed = True
        for k, v in extras.items():
            if meta.get(k) != v:
                meta[k] = v
                changed = True

    # Rule 1: live pipeline takes precedence
    if _pipeline_status == "running" and _pipeline_meeting_id == meeting_id:
        set_status("transcribing")
        return meta, changed

    # Rule 2: live analysis takes precedence
    if _analysis_status == "running" and _analysis_meeting_id == meeting_id:
        set_status("analyzing")
        return meta, changed

    # Rule 3: orphan transcribing
    if original_status == "transcribing":
        if has_meeting_json:
            set_status("ready_for_analysis")
        else:
            set_status(
                "error",
                last_error_at="transcribe",
                last_error_msg="pipeline interrupted by server restart",
            )
        return meta, changed

    # Rule 4: orphan analyzing
    if original_status == "analyzing":
        if has_summary:
            set_status("done")
        else:
            set_status(
                "error",
                last_error_at="analyze",
                last_error_msg="analysis interrupted by server restart",
            )
        return meta, changed

    # Rule 5: legacy migration (status missing, unknown, or old "processing")
    if original_status in (None, "unknown", "processing"):
        if has_summary:
            mtime = (d / "output" / "meeting_summary.md").stat().st_mtime
            set_status(
                "done",
                analysis_completed_at=time.strftime(
                    "%Y-%m-%dT%H:%M:%S", time.localtime(mtime)
                ),
            )
        elif has_meeting_json:
            set_status("ready_for_analysis")
        elif has_input:
            set_status("uploaded")
        else:
            set_status(
                "error",
                last_error_at=None,
                last_error_msg="unknown legacy state",
            )
        return meta, changed

    # Rule 6: legacy `done` without analysis_completed_at — backfill
    if original_status == "done" and meta.get("analysis_completed_at") is None and has_summary:
        mtime = (d / "output" / "meeting_summary.md").stat().st_mtime
        set_status(
            "done",
            analysis_completed_at=time.strftime(
                "%Y-%m-%dT%H:%M:%S", time.localtime(mtime)
            ),
        )
        return meta, changed

    # All other cases: status is one of MEETING_STATUSES and consistent
    return meta, changed
```

- [ ] **Step 4: 跑測試驗證全 pass**

Run: `pytest tests/test_status_state_machine.py -v -k reconcile`
Expected: 11 passed.

- [ ] **Step 5: Commit**

```bash
git add web/server.py tests/test_status_state_machine.py
git commit -m "feat(server): add _reconcile_status pure function + 11 unit tests"
```

---

### Task 4: 將 _reconcile_status 整合進 _meeting_meta 並寫回磁碟

**Files:**
- Modify: `web/server.py` (`_meeting_meta`)
- Modify: `tests/test_status_state_machine.py`

**Interfaces:**
- Consumes: Task 3 的 `_reconcile_status`、既有 `_save_meeting_meta`
- Produces: `_meeting_meta()` 在 reconcile 結束時若 `changed=True` 自動呼叫 `_save_meeting_meta`

- [ ] **Step 1: 寫測試確認 reconcile 結果會被持久化**

Append to `tests/test_status_state_machine.py`：

```python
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
```

- [ ] **Step 2: 跑測試驗證失敗**

Run: `pytest tests/test_status_state_machine.py::test_meeting_meta_persists_reconcile_changes -v`
Expected: FAIL (status 還是 "processing" 因為還沒整合)

- [ ] **Step 3: 修改 _meeting_meta() 呼叫 reconcile 並寫回**

In `web/server.py`，把 `_meeting_meta` 函式末尾 `return meta` 換成：

```python
    meta, changed = _reconcile_status(meeting_id, meta)
    if changed:
        _save_meeting_meta(meeting_id, meta)
    return meta
```

- [ ] **Step 4: 跑全部測試確認 pass 並無回歸**

Run: `pytest tests/ -v`
Expected: 全部 passed（包含原本的 smoke、Task 2 的常數測試、Task 3 的 11 個 reconcile 測試、Task 4 的 2 個新測試）。

- [ ] **Step 5: Commit**

```bash
git add web/server.py tests/test_status_state_machine.py
git commit -m "feat(server): integrate _reconcile_status into _meeting_meta with write-back"
```

---

### Task 5: 抽出 pipeline 完成 callback 並改寫 start_pipeline 的 status 寫入

**Files:**
- Modify: `web/server.py` (`start_pipeline` 函式體與內部 `_run()`)
- Modify: `tests/test_status_state_machine.py`

**Interfaces:**
- Consumes: `MEETING_STATUSES`
- Produces:
  - `_on_pipeline_complete(meeting_id: str, returncode: int, error_msg: str | None = None) -> None` — 由 `_run()` 在 subprocess 結束後呼叫；負責複製 intermediate/output 到 meeting dir、寫入終態 meta。
  - `start_pipeline` API：開跑前寫 `status="transcribing"` + 清空 `last_error_at`/`last_error_msg`（不再寫 `"processing"`）。

- [ ] **Step 1: 寫測試驗證 start_pipeline 寫入新值**

Append to `tests/test_status_state_machine.py`：

```python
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
```

- [ ] **Step 2: 跑測試驗證失敗**

Run: `pytest tests/test_status_state_machine.py -v -k "start_pipeline or on_pipeline"`
Expected: FAIL (`AttributeError: _on_pipeline_complete` + 舊邏輯仍寫 `"processing"`)

- [ ] **Step 3: 修改 server.py 加 _on_pipeline_complete 並改寫 start_pipeline**

In `web/server.py`，緊接 `_reconcile_status` 之後加：

```python
def _on_pipeline_complete(meeting_id: str, returncode: int, error_msg: str | None = None) -> None:
    """Called by pipeline _run() after subprocess exits. Copies artifacts + writes terminal status."""
    meeting_d = _meeting_dir(meeting_id)
    # Copy intermediate/output results to meeting dir
    for src_dir, sub in [(DATA_INTERMEDIATE, "intermediate"), (DATA_OUTPUT, "output")]:
        dst = meeting_d / sub
        dst.mkdir(parents=True, exist_ok=True)
        if src_dir.exists():
            for f in src_dir.iterdir():
                if f.is_file():
                    shutil.copy2(f, dst / f.name)

    meta = _meeting_meta(meeting_id)
    if returncode == 0:
        meta["status"] = "ready_for_analysis"
        meta["last_error_at"] = None
        meta["last_error_msg"] = None
    else:
        meta["status"] = "error"
        meta["last_error_at"] = "transcribe"
        meta["last_error_msg"] = error_msg or f"pipeline exited with code {returncode}"
    _save_meeting_meta(meeting_id, meta)
```

Then modify `start_pipeline`:

- Replace the line `meta["status"] = "processing"` with:

```python
    meta["status"] = "transcribing"
    meta["last_error_at"] = None
    meta["last_error_msg"] = None
```

- Replace the end of `_run()` inner function (the block that copies artifacts and writes meta) with a single call:

```python
            error_msg = None
            if _pipeline_proc.returncode != 0:
                # Capture tail of log for diagnostic
                tail = "\n".join(_pipeline_log[-5:]) if _pipeline_log else ""
                error_msg = f"pipeline exit {_pipeline_proc.returncode}: {tail}".strip()
            _pipeline_status = "done" if _pipeline_proc.returncode == 0 else "error"
            _on_pipeline_complete(meeting_id, _pipeline_proc.returncode, error_msg)
        except Exception as e:
            _pipeline_log.append(f"ERROR: {e}")
            _pipeline_status = "error"
            _on_pipeline_complete(meeting_id, returncode=-1, error_msg=str(e))
```

(Remove the duplicate copy-artifacts and meta-write code in the old `_run()` body.)

- [ ] **Step 4: 跑全部測試**

Run: `pytest tests/ -v`
Expected: 全綠（不會在 grep 出 `status = "processing"` 的舊寫入路徑）。

- [ ] **Step 5: Commit**

```bash
git add web/server.py tests/test_status_state_machine.py
git commit -m "feat(server): extract _on_pipeline_complete + start_pipeline writes transcribing"
```

---

### Task 6: 抽出 analyze 完成 callback 並改寫 start_analysis 的 status 寫入

**Files:**
- Modify: `web/server.py` (`start_analysis` 函式體與內部 `_run_api()`)
- Modify: `tests/test_status_state_machine.py`

**Interfaces:**
- Consumes: 既有 `_meeting_meta` / `_save_meeting_meta`
- Produces:
  - `_on_analyze_complete(meeting_id: str, ok: bool, error_msg: str | None = None) -> None`
  - `start_analysis` API：開跑前寫 `status="analyzing"` + 清空 `last_error_*`。

- [ ] **Step 1: 寫測試**

Append to `tests/test_status_state_machine.py`：

```python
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
```

- [ ] **Step 2: 跑測試驗證失敗**

Run: `pytest tests/test_status_state_machine.py -v -k on_analyze`
Expected: FAIL (`AttributeError: _on_analyze_complete`)

- [ ] **Step 3: 加 _on_analyze_complete 並改寫 start_analysis**

In `web/server.py`，在 `_on_pipeline_complete` 後面加：

```python
def _on_analyze_complete(meeting_id: str, ok: bool, error_msg: str | None = None) -> None:
    meta = _meeting_meta(meeting_id)
    if ok:
        meta["status"] = "done"
        meta["analysis_completed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        meta["last_error_at"] = None
        meta["last_error_msg"] = None
    else:
        meta["status"] = "error"
        meta["last_error_at"] = "analyze"
        meta["last_error_msg"] = error_msg or "analysis failed"
    _save_meeting_meta(meeting_id, meta)
```

Then modify `start_analysis`:

- After `_analysis_meeting_id = meeting_id` 之後加：

```python
    meta["status"] = "analyzing"
    meta["last_error_at"] = None
    meta["last_error_msg"] = None
    _save_meeting_meta(meeting_id, meta)
```

- 找 `_run_api()` 裡所有寫入 meta 完成狀態的舊邏輯，替換成 `_on_analyze_complete(meeting_id, ok=True)` 或 `_on_analyze_complete(meeting_id, ok=False, error_msg=...)`。

(`_run_api()` 範圍比較大，最後一段成功寫檔後與 except 區塊都要更新)

- [ ] **Step 4: 跑全部測試**

Run: `pytest tests/ -v`
Expected: 全綠。

- [ ] **Step 5: Commit**

```bash
git add web/server.py tests/test_status_state_machine.py
git commit -m "feat(server): extract _on_analyze_complete + start_analysis writes analyzing"
```

---

### Task 7: 新增 GET /api/meetings/{id} 端點

**Files:**
- Modify: `web/server.py`
- Modify: `tests/test_status_state_machine.py`

**Interfaces:**
- Produces: `GET /api/meetings/{meeting_id}` 回傳 reconciled meta（與 list 中的同一物件一致）。

- [ ] **Step 1: 寫測試**

Append to `tests/test_status_state_machine.py`：

```python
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
```

- [ ] **Step 2: 跑測試驗證失敗**

Run: `pytest tests/test_status_state_machine.py -v -k get_single_meeting`
Expected: FAIL (`assert 200 == 404` 或 不存在的 route)

- [ ] **Step 3: 加 endpoint**

In `web/server.py`，緊接 `list_meetings()` 之後加：

```python
@app.get("/api/meetings/{meeting_id}")
async def get_meeting(meeting_id: str):
    d = _meeting_dir(meeting_id)
    if not d.exists():
        return JSONResponse({"error": "meeting not found"}, status_code=404)
    meta = _meeting_meta(meeting_id)
    has_results = (d / "intermediate" / "meeting.json").exists()
    meta["has_results"] = has_results
    return meta
```

- [ ] **Step 4: 跑測試確認 pass**

Run: `pytest tests/test_status_state_machine.py -v -k get_single_meeting`
Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add web/server.py tests/test_status_state_machine.py
git commit -m "feat(server): add GET /api/meetings/{id} returning reconciled meta"
```

---

### Task 8: Frontend 加 nextActionCta 並改寫主 CTA 條件

**Files:**
- Modify: `web/index.html`

**Interfaces:**
- Consumes: `currentMeeting.status` (now 6 valid values) + 既有 `pipelineStatus`, `analysisStatus`, `triggerPipeline()`, `triggerAnalysis()` 方法
- Produces: Alpine.js computed property `nextActionCta` 與替換掉的 line 286 等 status-driven UI

- [ ] **Step 1: 先在 `app()` return 物件裡新增 computed**

In `web/index.html`，在 `currentStage` computed property 之後（約 line 1363）加：

```js
    get nextActionCta() {
      const s = this.currentMeeting?.status;
      if (!s) return null;
      if (s === 'uploaded') {
        return {
          label: '開始處理這場會議',
          hint: '上傳完成，下一步：執行 Pipeline 產生逐字稿',
          disabled: false,
          variant: 'primary',
          handler: () => this.scrollToPipelineButton(),
        };
      }
      if (s === 'transcribing') {
        return { label: '處理中…', hint: '', disabled: true, variant: 'muted', handler: null };
      }
      if (s === 'ready_for_analysis') {
        return {
          label: '執行 AI 分析',
          hint: '建議先校正講者再執行 AI 分析',
          disabled: false,
          variant: 'primary',
          handler: () => this.runAnalysis(),
        };
      }
      if (s === 'analyzing') {
        return { label: 'AI 分析中…', hint: '', disabled: true, variant: 'muted', handler: null };
      }
      if (s === 'done') {
        return {
          label: '重新執行 AI 分析',
          hint: this.currentMeeting?.analysis_completed_at
            ? `上次分析：${this.currentMeeting.analysis_completed_at}`
            : '',
          disabled: false,
          variant: 'secondary',
          handler: () => this.runAnalysis(),
        };
      }
      if (s === 'error') {
        const at = this.currentMeeting?.last_error_at;
        return {
          label: at === 'analyze' ? '重試 AI 分析' : '重試 Pipeline',
          hint: this.currentMeeting?.last_error_msg || '',
          disabled: false,
          variant: 'danger',
          handler: at === 'analyze'
            ? () => this.runAnalysis()
            : () => this.scrollToPipelineButton(),
        };
      }
      return null;
    },
    scrollToPipelineButton() {
      const el = document.getElementById('pipeline-start-btn');
      if (el) { el.scrollIntoView({behavior:'smooth', block:'center'}); setTimeout(() => el.focus(), 400); }
    },
```

`runAnalysis()` 已存在；如果未來改名要同步。

- [ ] **Step 2: 替換 line 286 開頭的 CTA 區塊**

替換現有 `<div x-show="currentMeetingId && currentMeeting.status === 'uploaded' && pipelineStatus !== 'running'" ...>` 整段（line 285-308）為：

```html
        <!-- Status-driven next-action CTA -->
        <div
          x-show="currentMeetingId && nextActionCta"
          :class="{
            'bg-emerald-50 border-emerald-200': nextActionCta?.variant === 'primary',
            'bg-slate-50 border-slate-200': nextActionCta?.variant === 'muted',
            'bg-blue-50 border-blue-200': nextActionCta?.variant === 'secondary',
            'bg-red-50 border-red-200': nextActionCta?.variant === 'danger',
          }"
          class="border rounded-xl p-5"
        >
          <div class="flex items-start gap-3">
            <div class="flex-1 min-w-0">
              <div class="text-sm font-semibold text-slate-900" x-text="nextActionCta?.hint"></div>
              <button
                type="button"
                @click="nextActionCta?.handler && nextActionCta.handler()"
                :disabled="nextActionCta?.disabled"
                :class="{
                  'bg-emerald-600 hover:bg-emerald-700 text-white': nextActionCta?.variant === 'primary',
                  'bg-slate-300 text-slate-600 cursor-not-allowed': nextActionCta?.variant === 'muted',
                  'bg-blue-600 hover:bg-blue-700 text-white': nextActionCta?.variant === 'secondary',
                  'bg-red-600 hover:bg-red-700 text-white': nextActionCta?.variant === 'danger',
                }"
                class="mt-3 px-4 py-2 text-sm font-semibold rounded-lg transition-colors cursor-pointer"
                x-text="nextActionCta?.label"
              ></button>
            </div>
          </div>
        </div>
```

- [ ] **Step 3: 更新會議列表 badge 樣式以支援新狀態值**

找 line 344-349 與 line 346-349 的兩處 status badge `:class="{...}"`，把 `'bg-amber-100 text-amber-700': m.status === 'processing'` 那一條換成：

```js
'bg-amber-100 text-amber-700': m.status === 'transcribing' || m.status === 'analyzing',
'bg-sky-100 text-sky-700': m.status === 'ready_for_analysis',
```

- [ ] **Step 4: 更新 currentStage 衍生邏輯（line 1347-1363）以理解新狀態值**

把：
```js
      if (status === 'uploaded') return 2;
      if (status === 'processing' || this.pipelineStatus === 'running') return 2;
      if (status === 'error') return 2;
      if (status !== 'done') return 0;
```

換成：
```js
      if (status === 'uploaded') return 2;
      if (status === 'transcribing') return 2;
      if (status === 'ready_for_analysis') return 3;
      if (status === 'analyzing') return 4;
      if (status === 'error') return 2;
      if (status !== 'done') return 0;
```

- [ ] **Step 5: 替換頁面其餘對舊 `'processing'` 值的判斷**

Run:
```bash
grep -n "status === 'processing'" web/index.html
```

預期會出現 line 578 與 581（兩處顯示 AI 分析區塊的條件）。把這兩處的：

```html
(currentMeeting.status === 'done' || currentMeeting.status === 'processing')
```

替換為（語意：任何已啟動 pipeline 的會議都應該看到 AI 分析區塊）：

```html
(['transcribing', 'ready_for_analysis', 'analyzing', 'done', 'error'].includes(currentMeeting.status))
```

接著 grep 確認沒有殘留：

```bash
grep -n "status === 'processing'" web/index.html
```
應該回 0 行。

- [ ] **Step 6: 手動 smoke 確認**

```bash
python -m uvicorn web.server:app --reload --port 8000
# 開瀏覽器 http://localhost:8000，做：
# 1. 開啟既有 done 會議 → status badge 仍為綠色「done」
# 2. 上傳新音檔 → CTA 顯示「開始處理這場會議」+ 綠色 primary
# 3. 點 CTA → 滾動到 Pipeline 按鈕；點 Pipeline 開跑後 CTA 應變灰「處理中…」
# 4. Pipeline 完成 → CTA 變藍色 secondary「建議先校正講者」+ 主按鈕「執行 AI 分析」
```

- [ ] **Step 7: Commit**

```bash
git add web/index.html
git commit -m "feat(web): nextActionCta computed + status-driven UI for 6-value state machine"
```

---

### Task 9: 寫手動 smoke 文件並做完整驗收

**Files:**
- Create: `docs/superpowers/specs/2026-06-22-meeting-status-state-machine-smoke.md`

**Interfaces:**
- 純文件 + 整體驗收

- [ ] **Step 1: 寫 smoke 文件**

Create `docs/superpowers/specs/2026-06-22-meeting-status-state-machine-smoke.md`:

```markdown
# Meeting Status State Machine — Manual Smoke Test

## 前置條件
- `pip install -r requirements.txt`
- 既有 `data/meetings/` 已有 5 場舊會議（status 應該是 `done`）

## 步驟

### 1. 啟動 server 並檢查既有資料遷移
```bash
python -m uvicorn web.server:app --reload --port 8000
```
打開 http://localhost:8000，五場舊會議 status badge 應為綠色「done」。檢查 `data/meetings/*/meta.json`，每場應有：
- `status: done`
- `analysis_completed_at: <ISO 字串>`
- `last_error_at: null`、`last_error_msg: null`

### 2. 新會議完整流程
- [ ] 上傳新音檔 → 切到該會議 → 看到藍綠色 CTA「上傳完成，下一步：執行 Pipeline 產生逐字稿」
- [ ] 點主 CTA「開始處理這場會議」→ 滾動到 Pipeline 按鈕並 focus
- [ ] 按 Pipeline 開跑 → CTA 變灰「處理中…」、列表 badge 變黃「transcribing」
- [ ] Pipeline 完成 → CTA 變藍 secondary「建議先校正講者再執行 AI 分析」、主按鈕「執行 AI 分析」
- [ ] 點「執行 AI 分析」→ CTA 變灰「AI 分析中…」、badge 變黃「analyzing」
- [ ] 分析完成 → CTA 變藍 secondary「重新執行 AI 分析」、顯示分析時間、badge 變綠「done」

### 3. 重啟孤兒測試
- [ ] 觸發 Pipeline 後立即 `kill -9 <uvicorn pid>`
- [ ] 重新啟動 server
- [ ] 該會議若 `data/intermediate/meeting.json` 已存在 → 自動修正為 `ready_for_analysis`
- [ ] 若沒有 → 自動修正為 `error`，CTA 顯示「重試 Pipeline」與 hint「pipeline interrupted by server restart」

### 4. 錯誤重試
- [ ] 把 AI 設定的 API Key 設為錯的 → 觸發 AI 分析 → 失敗 → status=error、`last_error_at=analyze`、CTA 顯示「重試 AI 分析」
- [ ] 改回正確 Key → 點重試 → 進入 analyzing → 完成
```

- [ ] **Step 2: 跑完整 pytest**

Run: `pytest tests/ -v`
Expected: 全綠（約 20 個測試）

- [ ] **Step 3: 跑 smoke 文件第 1 節（驗證既有資料遷移）**

依文件做，記錄結果。

- [ ] **Step 4: Commit smoke doc**

```bash
git add docs/superpowers/specs/2026-06-22-meeting-status-state-machine-smoke.md
git commit -m "docs: add manual smoke test for meeting status state machine"
```

- [ ] **Step 5: 最終驗收**

對照 spec 的「驗收標準」5 條打勾：
1. 6 個狀態值在 `server.py` 都有處理路徑 ✓（Task 2-7）
2. `pytest tests/test_status_state_machine.py` 全綠 ✓（Task 9 step 2）
3. 既有 5 場舊會議能正確顯示且不需手動遷移 ✓（Task 9 step 3）
4. 完整流程每一步皆有唯一明顯的下一步 CTA ✓（Task 9 step 2/2）
5. Pipeline 跑到一半 kill server 後重啟，孤兒狀態能自動 reconcile ✓（Task 9 step 2/3）
