"""Meeting Insight — FastAPI 本地伺服器（多場會議管理）"""

import asyncio
import json
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, UploadFile, File
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse

BASE = Path(__file__).resolve().parent.parent
MEETINGS_DIR = BASE / "data" / "meetings"

# Legacy paths (used by Makefile)
DATA_INPUT = BASE / "data" / "input"
DATA_INTERMEDIATE = BASE / "data" / "intermediate"
DATA_OUTPUT = BASE / "data" / "output"

app = FastAPI(title="Meeting Insight")

# Pipeline state
_pipeline_proc: asyncio.subprocess.Process | None = None
_pipeline_log: list[str] = []
_pipeline_status: str = "idle"  # idle | running | done | error
_pipeline_meeting_id: str | None = None

# Analysis state (declared here so _reconcile_status can reference these globals early)
_analysis_log: list[str] = []
_analysis_status: str = "idle"  # idle | running | done | error
_analysis_meeting_id: str | None = None
_analysis_task: asyncio.Task | None = None

# Meeting status constants
MEETING_STATUSES: tuple[str, ...] = (
    "uploaded",
    "transcribing",
    "ready_for_analysis",
    "analyzing",
    "done",
    "error",
)


def _meeting_dir(meeting_id: str) -> Path:
    return MEETINGS_DIR / meeting_id


def _meeting_meta_raw(meeting_id: str) -> dict:
    """Read meta.json without reconciliation. For internal use in completion helpers."""
    d = _meeting_dir(meeting_id)
    meta_file = d / "meta.json"
    if meta_file.exists():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
    else:
        meta = {"id": meeting_id, "created": "", "audio_file": "", "status": "unknown"}
    edits = meta.get("edits") or {}
    meta["edits"] = {
        "summary": bool(edits.get("summary", False)),
        "todos": bool(edits.get("todos", False)),
    }
    meta.setdefault("last_error_at", None)
    meta.setdefault("last_error_msg", None)
    meta.setdefault("analysis_completed_at", None)
    return meta


def _meeting_meta(meeting_id: str) -> dict:
    """Read meeting index metadata with reconciliation."""
    meta = _meeting_meta_raw(meeting_id)
    meta, changed = _reconcile_status(meeting_id, meta)
    if changed:
        _save_meeting_meta(meeting_id, meta)
    return meta


def _save_meeting_meta(meeting_id: str, meta: dict):
    d = _meeting_dir(meeting_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")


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
                analysis_completed_at=datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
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
            analysis_completed_at=datetime.fromtimestamp(mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        return meta, changed

    # All other cases: status is one of MEETING_STATUSES and consistent
    return meta, changed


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

    meta = _meeting_meta_raw(meeting_id)
    if returncode == 0:
        meta["status"] = "ready_for_analysis"
        meta["last_error_at"] = None
        meta["last_error_msg"] = None
    else:
        meta["status"] = "error"
        meta["last_error_at"] = "transcribe"
        meta["last_error_msg"] = error_msg or f"pipeline exited with code {returncode}"
    _save_meeting_meta(meeting_id, meta)


def _on_analyze_complete(meeting_id: str, ok: bool, error_msg: str | None = None) -> None:
    meta = _meeting_meta_raw(meeting_id)
    if ok:
        meta["status"] = "done"
        meta["analysis_completed_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        meta["last_error_at"] = None
        meta["last_error_msg"] = None
    else:
        meta["status"] = "error"
        meta["last_error_at"] = "analyze"
        meta["last_error_msg"] = error_msg or "analysis failed"
    _save_meeting_meta(meeting_id, meta)


@app.get("/", response_class=HTMLResponse)
async def index():
    return FileResponse(Path(__file__).parent / "index.html")


# ── Meeting Management APIs ────────────────────────────────

@app.get("/api/meetings")
async def list_meetings():
    """List all meetings with metadata."""
    MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
    meetings = []
    for d in sorted(MEETINGS_DIR.iterdir(), reverse=True):
        if d.is_dir():
            meta = _meeting_meta(d.name)
            # Check if results exist
            has_results = (d / "intermediate" / "meeting.json").exists()
            meta["has_results"] = has_results
            meetings.append(meta)
    return meetings


@app.get("/api/meetings/{meeting_id}")
async def get_meeting(meeting_id: str):
    """Get a single meeting's reconciled metadata."""
    d = _meeting_dir(meeting_id)
    if not d.exists():
        return JSONResponse({"error": "meeting not found"}, status_code=404)
    meta = _meeting_meta(meeting_id)
    has_results = (d / "intermediate" / "meeting.json").exists()
    meta["has_results"] = has_results
    return meta


@app.post("/api/meetings")
async def create_meeting(file: UploadFile = File(...)):
    """Create a new meeting by uploading audio."""
    # Use timestamp-only ID to avoid non-ASCII chars in paths
    meeting_id = str(int(time.time()))
    d = _meeting_dir(meeting_id)
    d.mkdir(parents=True, exist_ok=True)
    (d / "input").mkdir(exist_ok=True)

    # Save with safe ASCII filename, preserving extension
    ext = Path(file.filename).suffix.lower() or ".m4a"
    safe_name = f"meeting{ext}"
    dest = d / "input" / safe_name
    with open(dest, "wb") as f:
        shutil.copyfileobj(file.file, f)

    meta = {
        "id": meeting_id,
        "created": time.strftime("%Y-%m-%d %H:%M"),
        "audio_file": safe_name,
        "original_filename": file.filename,
        "status": "uploaded",
        "title": file.filename.rsplit(".", 1)[0],
    }
    _save_meeting_meta(meeting_id, meta)
    return meta


@app.delete("/api/meetings/{meeting_id}")
async def delete_meeting(meeting_id: str):
    d = _meeting_dir(meeting_id)
    if d.exists():
        shutil.rmtree(d)
    return {"deleted": meeting_id}


@app.put("/api/meetings/{meeting_id}/title")
async def rename_meeting(meeting_id: str, body: dict):
    meta = _meeting_meta(meeting_id)
    meta["title"] = body.get("title", meta.get("title", meeting_id))
    _save_meeting_meta(meeting_id, meta)
    return meta


# ── Data APIs (per meeting) ────────────────────────────────

def _get_data_path(meeting_id: str, subdir: str, filename: str) -> Path:
    """Resolve data file path: meeting-specific or legacy."""
    meeting_path = _meeting_dir(meeting_id) / subdir / filename
    if meeting_path.exists():
        return meeting_path
    # Fallback to legacy paths
    if subdir == "intermediate":
        return DATA_INTERMEDIATE / filename
    return DATA_OUTPUT / filename


@app.get("/api/meetings/{meeting_id}/data/meeting")
async def get_meeting_data(meeting_id: str):
    p = _get_data_path(meeting_id, "intermediate", "meeting.json")
    if not p.exists():
        return {"error": "meeting.json not found"}
    return json.loads(p.read_text(encoding="utf-8"))


@app.get("/api/meetings/{meeting_id}/data/summary")
async def get_summary(meeting_id: str):
    p = _get_data_path(meeting_id, "output", "meeting_summary.md")
    if not p.exists():
        return {"content": ""}
    return {"content": p.read_text(encoding="utf-8")}


@app.put("/api/meetings/{meeting_id}/data/summary")
async def put_summary(meeting_id: str, body: dict):
    content = body.get("content")
    if not isinstance(content, str):
        return JSONResponse({"error": "content must be a string"}, status_code=400)
    d = _meeting_dir(meeting_id)
    if not d.exists():
        return JSONResponse({"error": "meeting not found"}, status_code=404)
    out_dir = d / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "meeting_summary.md").write_text(content, encoding="utf-8")
    meta = _meeting_meta(meeting_id)
    meta["edits"]["summary"] = True
    _save_meeting_meta(meeting_id, meta)
    return {"ok": True, "edits": meta["edits"]}


@app.get("/api/meetings/{meeting_id}/data/todos")
async def get_todos(meeting_id: str):
    p = _get_data_path(meeting_id, "output", "meeting_todos.json")
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8"))


@app.put("/api/meetings/{meeting_id}/data/todos")
async def put_todos(meeting_id: str, body: dict):
    todos = body.get("todos")
    if not isinstance(todos, list):
        return JSONResponse({"error": "todos must be a list"}, status_code=400)
    for i, item in enumerate(todos):
        if not isinstance(item, dict):
            return JSONResponse({"error": f"todos[{i}] must be an object"}, status_code=400)
        if not isinstance(item.get("task"), str):
            return JSONResponse({"error": f"todos[{i}].task must be a string"}, status_code=400)
    d = _meeting_dir(meeting_id)
    if not d.exists():
        return JSONResponse({"error": "meeting not found"}, status_code=404)
    out_dir = d / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "meeting_todos.json").write_text(
        json.dumps(todos, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    meta = _meeting_meta(meeting_id)
    meta["edits"]["todos"] = True
    _save_meeting_meta(meeting_id, meta)
    return {"ok": True, "edits": meta["edits"]}


@app.put("/api/meetings/{meeting_id}/edit-lock")
async def put_edit_lock(meeting_id: str, body: dict):
    field = body.get("field")
    locked = body.get("locked")
    if field not in ("summary", "todos"):
        return JSONResponse({"error": "field must be 'summary' or 'todos'"}, status_code=400)
    if not isinstance(locked, bool):
        return JSONResponse({"error": "locked must be a boolean"}, status_code=400)
    d = _meeting_dir(meeting_id)
    if not d.exists():
        return JSONResponse({"error": "meeting not found"}, status_code=404)
    meta = _meeting_meta(meeting_id)
    meta["edits"][field] = locked
    _save_meeting_meta(meeting_id, meta)
    return {"ok": True, "edits": meta["edits"]}


@app.get("/api/meetings/{meeting_id}/data/decisions")
async def get_decisions(meeting_id: str):
    p = _get_data_path(meeting_id, "output", "meeting_decisions.json")
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8"))


@app.get("/api/meetings/{meeting_id}/data/risks")
async def get_risks(meeting_id: str):
    p = _get_data_path(meeting_id, "output", "meeting_risks.json")
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding="utf-8"))


@app.get("/api/meetings/{meeting_id}/audio")
async def get_audio(meeting_id: str):
    d = _meeting_dir(meeting_id)
    # Prefer WAV (converted), then any audio in input
    for search_dir in [d / "intermediate", d / "input"]:
        if not search_dir.exists():
            continue
        for f in sorted(search_dir.iterdir()):
            if f.suffix.lower() in {".wav", ".m4a", ".mp3", ".ogg", ".flac"}:
                media = {"wav": "audio/wav", "mp3": "audio/mpeg", "m4a": "audio/mp4",
                         "ogg": "audio/ogg", "flac": "audio/flac"}
                return FileResponse(f, media_type=media.get(f.suffix.lower().lstrip("."), "audio/wav"))
    # Fallback legacy
    wav = DATA_INPUT / "meeting.wav"
    if wav.exists():
        return FileResponse(wav, media_type="audio/wav")
    return {"error": "audio not found"}


# ── Speakers API ───────────────────────────────────────────

@app.get("/api/meetings/{meeting_id}/speakers")
async def get_speakers(meeting_id: str):
    """Get detected speakers and name mapping."""
    import yaml
    # Get detected speakers from diarization
    diar_path = _get_data_path(meeting_id, "intermediate", "diarization.json")
    detected = []
    if diar_path.exists():
        diar = json.loads(diar_path.read_text(encoding="utf-8"))
        detected = sorted(set(s["speaker"] for s in diar.get("segments", [])))

    # Get current mapping
    mapping = {}
    # Check meeting-specific first
    meeting_speakers = _meeting_dir(meeting_id) / "config" / "speakers.yaml"
    global_speakers = BASE / "config" / "speakers.yaml"
    speakers_path = meeting_speakers if meeting_speakers.exists() else global_speakers

    if speakers_path.exists():
        mapping = yaml.safe_load(speakers_path.read_text(encoding="utf-8")) or {}
        # Filter out comments (yaml load handles this)
        mapping = {k: v for k, v in mapping.items() if isinstance(v, str)}

    return {"detected_speakers": detected, "mapping": mapping}


@app.put("/api/meetings/{meeting_id}/speakers")
async def update_speakers(meeting_id: str, body: dict):
    """Update speaker name mapping for a meeting."""
    import yaml
    mapping = body.get("mapping", {})

    # Save to meeting-specific config
    config_dir = _meeting_dir(meeting_id) / "config"
    config_dir.mkdir(parents=True, exist_ok=True)
    speakers_path = config_dir / "speakers.yaml"
    content = "# 講者名稱映射\n"
    for k, v in sorted(mapping.items()):
        if v:  # Only save non-empty mappings
            content += f"{k}: {v}\n"
    speakers_path.write_text(content, encoding="utf-8")

    # Also update global config
    global_path = BASE / "config" / "speakers.yaml"
    global_path.parent.mkdir(parents=True, exist_ok=True)
    global_path.write_text(content, encoding="utf-8")

    return {"saved": True, "mapping": mapping}


# ── Cross-meeting Tracking API ─────────────────────────────

@app.get("/api/tracking/todos")
async def track_todos():
    """Aggregate todos across all meetings with tracking status."""
    MEETINGS_DIR.mkdir(parents=True, exist_ok=True)
    all_todos = []
    for d in sorted(MEETINGS_DIR.iterdir()):
        if not d.is_dir():
            continue
        meta = _meeting_meta(d.name)
        todos_path = d / "output" / "meeting_todos.json"
        if not todos_path.exists():
            continue
        todos = json.loads(todos_path.read_text(encoding="utf-8"))
        for t in todos:
            all_todos.append({
                **t,
                "meeting_id": d.name,
                "meeting_title": meta.get("title", d.name),
                "meeting_date": meta.get("created", ""),
            })
    return all_todos


# ── Legacy APIs (backward compat) ─────────────────────────

@app.get("/api/meeting")
async def get_meeting_legacy():
    p = DATA_INTERMEDIATE / "meeting.json"
    if not p.exists():
        return {"error": "meeting.json not found"}
    return json.loads(p.read_text(encoding="utf-8"))


@app.get("/api/audio")
async def get_audio_legacy():
    wav = DATA_INPUT / "meeting.wav"
    if not wav.exists():
        return {"error": "meeting.wav not found"}
    return FileResponse(wav, media_type="audio/wav")


# ── Pipeline APIs ──────────────────────────────────────────

@app.post("/api/pipeline/start")
async def start_pipeline(body: dict | None = None):
    global _pipeline_proc, _pipeline_log, _pipeline_status, _pipeline_meeting_id

    if _pipeline_status == "running":
        return {"error": "Pipeline 正在執行中"}

    body = body or {}
    meeting_id = body.get("meeting_id", "")
    num_speakers = body.get("num_speakers", 0)

    if not meeting_id:
        return {"error": "未指定 meeting_id"}

    meta = _meeting_meta(meeting_id)
    audio_file = meta.get("audio_file", "")
    if not audio_file:
        return {"error": "找不到音檔"}

    meeting_d = _meeting_dir(meeting_id)
    audio_src = meeting_d / "input" / audio_file

    if not audio_src.exists():
        return {"error": f"音檔不存在: {audio_src}"}

    # Copy audio to safe ASCII path for Makefile
    DATA_INPUT.mkdir(parents=True, exist_ok=True)
    for d in [DATA_INTERMEDIATE, DATA_OUTPUT]:
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True, exist_ok=True)

    ext = audio_src.suffix
    safe_input = DATA_INPUT / f"meeting{ext}"
    shutil.copy2(audio_src, safe_input)

    cmd = ["make", "-C", str(BASE), "all", f"AUDIO_IN=data/input/meeting{ext}"]
    if num_speakers and int(num_speakers) > 0:
        cmd.append(f"NUM_SPK={int(num_speakers)}")

    _pipeline_log = []
    _pipeline_status = "running"
    _pipeline_meeting_id = meeting_id

    meta["status"] = "transcribing"
    meta["last_error_at"] = None
    meta["last_error_msg"] = None
    _save_meeting_meta(meeting_id, meta)

    async def _run():
        global _pipeline_proc, _pipeline_status
        try:
            _pipeline_proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            async for line in _pipeline_proc.stdout:
                text = line.decode("utf-8", errors="replace").rstrip()
                _pipeline_log.append(text)
            await _pipeline_proc.wait()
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

    asyncio.create_task(_run())
    return {"status": "started", "meeting_id": meeting_id, "command": " ".join(cmd)}


@app.get("/api/pipeline/status")
async def pipeline_status():
    # Derive file-based progress from data/intermediate
    file_steps = _detect_file_progress()
    return {
        "status": _pipeline_status,
        "meeting_id": _pipeline_meeting_id,
        "log_lines": len(_pipeline_log),
        "last_lines": _pipeline_log[-20:] if _pipeline_log else [],
        "all_lines": _pipeline_log,
        "file_steps": file_steps,
    }


# Pipeline step → output file mapping (in order)
_STEP_FILES = [
    ("preprocess", "meeting.wav", DATA_INPUT),
    ("vad", "vad_chunks.json", DATA_INTERMEDIATE),
    ("asr", "asr.json", DATA_INTERMEDIATE),
    ("s2tw", "asr.json", DATA_INTERMEDIATE),  # overwrites in place, detect via asr_words
    ("words", "asr_words.json", DATA_INTERMEDIATE),
    ("diar", "diarization.json", DATA_INTERMEDIATE),
    ("assign", "aligned.json", DATA_INTERMEDIATE),
    ("merge", "meeting.json", DATA_INTERMEDIATE),
]


def _detect_file_progress() -> list[str]:
    """Return list of completed step keys based on existing files."""
    done = []
    for key, filename, directory in _STEP_FILES:
        if (directory / filename).exists():
            done.append(key)
    return done


@app.post("/api/pipeline/stop")
async def stop_pipeline():
    global _pipeline_status
    if _pipeline_proc and _pipeline_proc.returncode is None:
        _pipeline_proc.terminate()
        _pipeline_status = "idle"
        return {"status": "stopped"}
    return {"status": _pipeline_status}


# ── Glossary APIs ─────────────────────────────────────────

import yaml as _yaml

GLOSSARY_PATH = BASE / "config" / "glossary.yaml"


def _load_glossary() -> list[dict]:
    if GLOSSARY_PATH.exists():
        data = _yaml.safe_load(GLOSSARY_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    return []


def _save_glossary(terms: list[dict]):
    GLOSSARY_PATH.parent.mkdir(parents=True, exist_ok=True)
    GLOSSARY_PATH.write_text(
        _yaml.dump(terms, allow_unicode=True, default_flow_style=False, sort_keys=False),
        encoding="utf-8",
    )


@app.get("/api/glossary")
async def get_glossary():
    return _load_glossary()


@app.put("/api/glossary")
async def update_glossary(body: dict):
    terms = body.get("terms", [])
    _save_glossary(terms)
    return terms


# ── AI Analysis APIs ──────────────────────────────────────

import httpx
import re

# AI provider config
AI_CONFIG_PATH = BASE / "config" / "ai.json"

_DEFAULT_AI_CONFIG = {
    "provider": "nvidia",  # nvidia | groq | claude
    "api_key": "",
    "model": "qwen/qwen3.5-397b-a17b",
    "base_url": "https://integrate.api.nvidia.com/v1",
}

PROVIDER_PRESETS = {
    "nvidia": {"base_url": "https://integrate.api.nvidia.com/v1", "model": "qwen/qwen3.5-397b-a17b"},
    "groq":   {"base_url": "https://api.groq.com/openai/v1",     "model": "qwen-qwq-32b"},
}


def _load_ai_config() -> dict:
    if AI_CONFIG_PATH.exists():
        cfg = json.loads(AI_CONFIG_PATH.read_text(encoding="utf-8"))
        return {**_DEFAULT_AI_CONFIG, **cfg}
    return dict(_DEFAULT_AI_CONFIG)


def _save_ai_config(cfg: dict):
    AI_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    AI_CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


@app.get("/api/ai/config")
async def get_ai_config():
    cfg = _load_ai_config()
    # Mask API key for safety
    masked = {**cfg}
    if masked.get("api_key"):
        k = masked["api_key"]
        masked["api_key_masked"] = k[:8] + "..." + k[-4:] if len(k) > 12 else "***"
    else:
        masked["api_key_masked"] = ""
    return masked


@app.put("/api/ai/config")
async def update_ai_config(body: dict):
    cfg = _load_ai_config()
    for key in ("provider", "api_key", "model", "base_url"):
        if key in body and body[key] is not None:
            cfg[key] = body[key]
    # Auto-fill base_url/model from provider preset
    if "provider" in body and body["provider"] in PROVIDER_PRESETS:
        preset = PROVIDER_PRESETS[body["provider"]]
        if "base_url" not in body:
            cfg["base_url"] = preset["base_url"]
        if "model" not in body:
            cfg["model"] = preset["model"]
    _save_ai_config(cfg)
    return await get_ai_config()


def _build_analysis_prompt(title: str, transcript_text: str) -> str:
    # Build glossary section if available
    glossary_section = ""
    glossary = _load_glossary()
    if glossary:
        lines = []
        for t in glossary:
            term = t.get("term", "")
            defn = t.get("definition", "")
            if term:
                lines.append(f"- {term}：{defn}")
        if lines:
            glossary_section = "\n\n公司專有名詞對照表（分析時請參考）：\n" + "\n".join(lines)

    return f"""你是一位會議分析助理。請分析以下會議逐字稿，以繁體中文產出四個區塊的內容。

會議標題：「{title}」{glossary_section}

逐字稿內容：
{transcript_text}

請嚴格按照以下格式輸出，每個區塊用 === 分隔：

===SUMMARY===
（用 Markdown 格式撰寫會議摘要，包含：會議資訊、核心討論摘要（分主題）、關鍵爭論點）

===TODOS===
（輸出 JSON 陣列，每項格式：{{"task":"描述","owner":"負責人或null","deadline":"日期或null","source_segment_idx":[],"confidence":"high或medium","notes":"補充"}}）

===DECISIONS===
（輸出 JSON 陣列，每項格式：{{"decision":"決議內容","rationale":"理由","source_segment_idx":[]}}）

===RISKS===
（輸出 JSON 陣列，每項格式：{{"risk":"風險描述","mitigation":"緩解措施","source_segment_idx":[]}}）

===END===

注意：
- source_segment_idx 請根據逐字稿中的段落順序填入相關的索引號碼
- 所有內容必須為繁體中文
- JSON 區塊只輸出純 JSON，不要加 markdown code block
- 如果某個區塊沒有相關內容，輸出空陣列 []"""


def _parse_analysis_response(text: str) -> dict:
    """Parse the LLM response into 4 sections."""
    sections = {}

    # Extract summary
    m = re.search(r'===SUMMARY===(.*?)===TODOS===', text, re.DOTALL)
    sections["summary"] = m.group(1).strip() if m else ""

    # Extract todos
    m = re.search(r'===TODOS===(.*?)===DECISIONS===', text, re.DOTALL)
    if m:
        try:
            raw = m.group(1).strip()
            raw = re.sub(r'^```json\s*', '', raw)
            raw = re.sub(r'\s*```$', '', raw)
            sections["todos"] = json.loads(raw)
        except json.JSONDecodeError:
            sections["todos"] = []
    else:
        sections["todos"] = []

    # Extract decisions
    m = re.search(r'===DECISIONS===(.*?)===RISKS===', text, re.DOTALL)
    if m:
        try:
            raw = m.group(1).strip()
            raw = re.sub(r'^```json\s*', '', raw)
            raw = re.sub(r'\s*```$', '', raw)
            sections["decisions"] = json.loads(raw)
        except json.JSONDecodeError:
            sections["decisions"] = []
    else:
        sections["decisions"] = []

    # Extract risks
    m = re.search(r'===RISKS===(.*?)===END===', text, re.DOTALL)
    if m:
        try:
            raw = m.group(1).strip()
            raw = re.sub(r'^```json\s*', '', raw)
            raw = re.sub(r'\s*```$', '', raw)
            sections["risks"] = json.loads(raw)
        except json.JSONDecodeError:
            sections["risks"] = []
    else:
        sections["risks"] = []

    return sections


@app.post("/api/ai/test")
async def test_ai_connection():
    """Send a short test prompt to verify API key and model work."""
    cfg = _load_ai_config()
    if cfg["provider"] == "claude":
        return {"ok": True, "message": "Claude CLI 模式不需要測試連線"}
    if not cfg.get("api_key"):
        return {"ok": False, "message": "尚未設定 API Key"}
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(
                f"{cfg['base_url']}/chat/completions",
                headers={
                    "Authorization": f"Bearer {cfg['api_key']}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": cfg["model"],
                    "messages": [{"role": "user", "content": "請用繁體中文回答：1+1=？只回答數字"}],
                    "max_tokens": 32,
                    "temperature": 0,
                },
            )
            if resp.status_code != 200:
                err = resp.text[:300]
                return {"ok": False, "message": f"API 錯誤 {resp.status_code}: {err}"}
            result = resp.json()
            content = result["choices"][0]["message"]["content"].strip()
            model_used = result.get("model", cfg["model"])
            usage = result.get("usage", {})
            return {
                "ok": True,
                "message": f"連線成功！模型 {model_used} 回應：{content}",
                "tokens_used": usage.get("total_tokens", 0),
            }
    except httpx.TimeoutException:
        return {"ok": False, "message": "連線逾時（30秒），請確認網路狀態"}
    except Exception as e:
        return {"ok": False, "message": f"連線失敗：{e}"}


@app.post("/api/analyze/start")
async def start_analysis(body: dict | None = None):
    global _analysis_log, _analysis_status, _analysis_meeting_id, _analysis_task

    if _analysis_status == "running":
        return {"error": "分析正在執行中"}

    body = body or {}
    meeting_id = body.get("meeting_id", "")
    provider = body.get("provider")  # optional override
    if not meeting_id:
        return {"error": "未指定 meeting_id"}

    meeting_d = _meeting_dir(meeting_id)
    meeting_json = meeting_d / "intermediate" / "meeting.json"
    if not meeting_json.exists():
        return {"error": "meeting.json 不存在，請先執行 Pipeline"}

    ai_cfg = _load_ai_config()
    if provider and provider in PROVIDER_PRESETS:
        ai_cfg.update(PROVIDER_PRESETS[provider])
        ai_cfg["provider"] = provider

    if ai_cfg["provider"] != "claude" and not ai_cfg.get("api_key"):
        return {"error": "請先設定 API Key（控制台 → AI 設定）"}

    meta = _meeting_meta(meeting_id)
    title = meta.get("title", meeting_id)

    _analysis_log = []
    _analysis_status = "running"
    _analysis_meeting_id = meeting_id

    meta["status"] = "analyzing"
    meta["last_error_at"] = None
    meta["last_error_msg"] = None
    _save_meeting_meta(meeting_id, meta)

    async def _run_api():
        global _analysis_status
        try:
            out_dir = meeting_d / "output"
            out_dir.mkdir(parents=True, exist_ok=True)
            DATA_OUTPUT.mkdir(parents=True, exist_ok=True)

            # Read transcript
            _analysis_log.append(f"[1/4] 讀取逐字稿...")
            meeting_data = json.loads(meeting_json.read_text(encoding="utf-8"))
            segments = meeting_data.get("segments", [])

            # Build text from segments
            lines = []
            for i, seg in enumerate(segments):
                spk = seg.get("speaker", "UNKNOWN")
                txt = seg.get("text", "")
                lines.append(f"[{i}] {spk}: {txt}")
            transcript_text = "\n".join(lines)

            # Truncate if too long (keep ~60K chars for safety)
            if len(transcript_text) > 60000:
                transcript_text = transcript_text[:60000] + "\n...(截斷)"
                _analysis_log.append(f"  逐字稿過長，已截斷至 60000 字元")

            _analysis_log.append(f"  共 {len(segments)} 段，{len(transcript_text)} 字元")
            prompt = _build_analysis_prompt(title, transcript_text)

            # Call API
            _analysis_log.append(f"[2/4] 呼叫 {ai_cfg['provider'].upper()} API ({ai_cfg['model']})...")
            async with httpx.AsyncClient(timeout=180) as client:
                resp = await client.post(
                    f"{ai_cfg['base_url']}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {ai_cfg['api_key']}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": ai_cfg["model"],
                        "messages": [{"role": "user", "content": prompt}],
                        "max_tokens": 8192,
                        "temperature": 0.3,
                    },
                )
                if resp.status_code != 200:
                    err_msg = f"API 錯誤 {resp.status_code}: {resp.text[:500]}"
                    _analysis_log.append(f"  {err_msg}")
                    _on_analyze_complete(meeting_id, ok=False, error_msg=err_msg)
                    _analysis_status = "error"
                    return

                result = resp.json()
                content = result["choices"][0]["message"]["content"]
                usage = result.get("usage", {})
                _analysis_log.append(f"  回應完成 (tokens: {usage.get('total_tokens', '?')})")

            # Parse response
            _analysis_log.append(f"[3/4] 解析分析結果...")
            sections = _parse_analysis_response(content)

            if not sections["summary"]:
                _analysis_log.append("  警告：未能解析出摘要，嘗試直接使用回應全文")
                sections["summary"] = content

            # Seed stable id + done flag on every todo before write
            for t in sections.get("todos", []):
                if isinstance(t, dict):
                    t.setdefault("id", str(uuid.uuid4()))
                    t.setdefault("done", False)

            # Write files (respect manual edit locks for summary/todos)
            _analysis_log.append(f"[4/4] 寫入檔案...")
            current_meta = _meeting_meta(meeting_id)
            current_edits = current_meta.get("edits", {})

            if current_edits.get("summary"):
                _analysis_log.append("  摘要已手動鎖定，跳過更新")
            else:
                (out_dir / "meeting_summary.md").write_text(sections["summary"], encoding="utf-8")

            if current_edits.get("todos"):
                _analysis_log.append("  待辦已手動鎖定，跳過更新")
            else:
                (out_dir / "meeting_todos.json").write_text(
                    json.dumps(sections["todos"], ensure_ascii=False, indent=2), encoding="utf-8")

            (out_dir / "meeting_decisions.json").write_text(
                json.dumps(sections["decisions"], ensure_ascii=False, indent=2), encoding="utf-8")
            (out_dir / "meeting_risks.json").write_text(
                json.dumps(sections["risks"], ensure_ascii=False, indent=2), encoding="utf-8")

            # Copy to legacy dir
            for f in out_dir.iterdir():
                if f.is_file():
                    shutil.copy2(f, DATA_OUTPUT / f.name)

            _on_analyze_complete(meeting_id, ok=True)

            _analysis_log.append(f"分析完成！摘要 {len(sections['summary'])} 字 / "
                                 f"待辦 {len(sections['todos'])} 項 / "
                                 f"決議 {len(sections['decisions'])} 項 / "
                                 f"風險 {len(sections['risks'])} 項")
            _analysis_status = "done"

        except Exception as e:
            _analysis_log.append(f"ERROR: {e}")
            _on_analyze_complete(meeting_id, ok=False, error_msg=str(e))
            _analysis_status = "error"

    async def _run_claude():
        global _analysis_status
        try:
            out_dir = meeting_d / "output"
            out_dir.mkdir(parents=True, exist_ok=True)
            DATA_OUTPUT.mkdir(parents=True, exist_ok=True)

            claude_prompt = f"""請分析以下會議逐字稿，並產生四個檔案。會議標題：「{title}」

逐字稿 JSON 檔案位於：{meeting_json}

請依序完成以下步驟：
1. 讀取上述 meeting.json 檔案
2. 分析會議內容後，產生以下四個檔案到 {out_dir} 目錄：
   a) meeting_summary.md — 會議摘要（Markdown）
   b) meeting_todos.json — 待辦事項 JSON 陣列
   c) meeting_decisions.json — 決議 JSON 陣列
   d) meeting_risks.json — 風險 JSON 陣列
所有內容以繁體中文撰寫。"""

            _analysis_log.append("呼叫 Claude Code CLI...")
            proc = await asyncio.create_subprocess_exec(
                "claude", "-p", "--dangerously-skip-permissions", claude_prompt,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                cwd=str(BASE),
            )
            async for line in proc.stdout:
                text = line.decode("utf-8", errors="replace").rstrip()
                _analysis_log.append(text)
            await proc.wait()
            _analysis_status = "done" if proc.returncode == 0 else "error"

            if out_dir.exists():
                for f in out_dir.iterdir():
                    if f.is_file():
                        shutil.copy2(f, DATA_OUTPUT / f.name)

            _on_analyze_complete(meeting_id, ok=(proc.returncode == 0), error_msg=None if proc.returncode == 0 else f"claude CLI exit {proc.returncode}")
        except Exception as e:
            _analysis_log.append(f"ERROR: {e}")
            _on_analyze_complete(meeting_id, ok=False, error_msg=str(e))
            _analysis_status = "error"

    if ai_cfg["provider"] == "claude":
        _analysis_task = asyncio.create_task(_run_claude())
    else:
        _analysis_task = asyncio.create_task(_run_api())

    return {"status": "started", "meeting_id": meeting_id, "provider": ai_cfg["provider"], "model": ai_cfg["model"]}


@app.get("/api/analyze/status")
async def analysis_status():
    return {
        "status": _analysis_status,
        "meeting_id": _analysis_meeting_id,
        "log_lines": len(_analysis_log),
        "last_lines": _analysis_log[-30:] if _analysis_log else [],
    }


@app.post("/api/analyze/stop")
async def stop_analysis():
    global _analysis_status, _analysis_task
    if _analysis_task and not _analysis_task.done():
        _analysis_task.cancel()
        _analysis_status = "idle"
        return {"status": "stopped"}
    return {"status": _analysis_status}


# ── File listing API (legacy) ─────────────────────────────

@app.get("/api/files")
async def list_audio_files():
    DATA_INPUT.mkdir(parents=True, exist_ok=True)
    exts = {".m4a", ".mp3", ".wav", ".ogg", ".flac", ".webm", ".mp4"}
    files = [f.name for f in DATA_INPUT.iterdir() if f.suffix.lower() in exts]
    return sorted(files)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8550)
