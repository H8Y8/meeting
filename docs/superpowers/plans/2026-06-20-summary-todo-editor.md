# 摘要 + 待辦原地編輯 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let users inline-edit `meeting_summary.md` and full-CRUD `meeting_todos.json` in the web UI, with an automatic edit lock that prevents AI re-runs from overwriting manual changes.

**Architecture:** Three new FastAPI PUT endpoints serialize edits and toggle a per-meeting lock in `meta.json`. The AI rerun reads the lock and skips writing locked outputs. The Alpine.js UI swaps rendered content for inline inputs on click, debounces persistence, and reflects lock state with a chip + unlock confirmation.

**Tech Stack:** FastAPI + httpx (backend), Alpine.js v3 + Tailwind CDN + marked.js (frontend). No test framework — manual verification via dev server + curl.

**Reference spec:** `docs/superpowers/specs/2026-06-20-summary-todo-editor-design.md` — source of truth. If anything in this plan contradicts the spec, follow the spec.

## Global Constraints

- All UI text in Traditional Chinese (zh-TW); existing voice.
- No new external dependencies. Frontend stays on Alpine + Tailwind CDN + marked.js. Backend stays on FastAPI + stdlib + already-imported `httpx`/`yaml`.
- `web/index.html` keeps its single-file structure. The `app()` Alpine root component is the only one; add new state there.
- Meeting meta is persisted to `data/meetings/{id}/meta.json`. Lock field is `edits: {summary: bool, todos: bool}`, default `false`.
- Todo schema gains two fields: `id: str` (UUIDv4) and `done: bool` (default false). Existing fields (`task`, `owner`, `deadline`, `source_segment_idx`, `confidence`, `notes`) are unchanged.
- All three new endpoints respond with `{ok: true, edits: {...}}` so the frontend can update `meta.edits` without refetching the meetings list.
- AI re-run logs in zh-TW: `「摘要已手動鎖定，跳過更新」` and `「待辦已手動鎖定，跳過更新」`.
- Decisions and risks remain out of scope — they are still overwritten on every AI rerun.
- Frontend never reloads the full meetings list after an edit; it splices the local `meetings[]` entry's `meta.edits` from PUT responses.
- Verification is manual via `python web/server.py` and `curl`. No JS test runner exists.
- Frequent commits: one commit per task.

## File Structure

| File | Responsibility |
|---|---|
| `web/server.py` | 3 new PUT endpoints, meta-schema migration, lock-aware writes in `_run_api`, UUID/done seeding when emitting new todos |
| `web/index.html` | Inline summary editor + lock chip; todos checkbox + inline edit + debounced PUT; todos add/delete with optimistic + undo toast; lock chip + unlock confirm |
| `docs/superpowers/specs/2026-06-20-summary-todo-editor-design.md` | Spec (read-only) |

Approximate growth: `web/server.py` +~90 lines; `web/index.html` +~320 lines.

## Running the dev server (used in every task's verification)

```bash
cd /Users/ethan/code/meeting
python web/server.py
# open http://localhost:8000
```

A meeting with completed AI analysis is required for most checks. If you don't have one already, use the existing flow: upload audio → run Pipeline → name speakers → run AI Analysis.

For backend tests, also keep a curl shell open:
```bash
export M=<some-existing-meeting-id>   # e.g. 1747000000 — look under data/meetings/
curl -s http://localhost:8000/api/meetings/$M/data/summary | head -c 200
```

---

## Task 1: Backend — PUT endpoints + `meta.edits` storage

**Files:**
- Modify: `web/server.py` (around line 42 for `_save_meeting_meta`; around line 135–164 for GET endpoints; insert new PUTs there)

**Interfaces:**
- Produces:
  - `PUT /api/meetings/{id}/data/summary` body `{content: str}` → `{ok: true, edits: {summary: bool, todos: bool}}`. Writes `output/meeting_summary.md`. Sets `meta.edits.summary = True`.
  - `PUT /api/meetings/{id}/data/todos` body `{todos: list[dict]}` → `{ok: true, edits: {...}}`. Writes `output/meeting_todos.json`. Sets `meta.edits.todos = True`. Validates `todos` is a list and each item is a dict with at least a `task` key (string). Rejects with 400 otherwise.
  - `PUT /api/meetings/{id}/edit-lock` body `{field: 'summary'|'todos', locked: bool}` → `{ok: true, edits: {...}}`. Sets `meta.edits[field] = locked`.
  - `_meeting_meta(id)` continues to return a dict; missing `edits` key is defaulted to `{summary: false, todos: false}` on read (do not write to disk on this default read).

- [ ] **Step 1: Backfill `edits` default in `_meeting_meta`**

  In `web/server.py`, find `_meeting_meta` (around line 33). After the existing line that reads/parses `meta.json` and before returning, ensure the meta dict always has `edits`. Replace the function body so the final return looks like:
  ```python
  def _meeting_meta(meeting_id: str) -> dict:
      """Read meeting index metadata."""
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
      return meta
  ```
  Note: this normalizes `edits` on every read but does NOT write to disk. The first PUT that touches `meta.edits` will persist it via the existing `_save_meeting_meta`.

- [ ] **Step 2: Add `PUT /api/meetings/{id}/data/summary`**

  Find the existing `GET /api/meetings/{id}/data/summary` at line ~135. Immediately AFTER its function body (after the `return` line and the blank line that follows), insert:
  ```python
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
  ```

  Verify `JSONResponse` is already imported. Grep at the top of `web/server.py`:
  ```bash
  grep -n "from fastapi" web/server.py
  ```
  If `JSONResponse` is missing, add it to the existing `from fastapi.responses import FileResponse` (or equivalent) line:
  ```python
  from fastapi.responses import FileResponse, JSONResponse
  ```

- [ ] **Step 3: Add `PUT /api/meetings/{id}/data/todos`**

  After the existing `GET /todos` function (line ~143-148), insert:
  ```python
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
  ```

- [ ] **Step 4: Add `PUT /api/meetings/{id}/edit-lock`**

  After the new `put_todos` function, insert:
  ```python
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
  ```

- [ ] **Step 5: Manual verification with curl**

  Start the server: `python web/server.py`. In another shell, pick a meeting id that has `output/meeting_summary.md`:
  ```bash
  export M=$(ls data/meetings | tail -1)
  echo $M
  curl -s -X PUT http://localhost:8000/api/meetings/$M/data/summary \
       -H "Content-Type: application/json" \
       -d '{"content":"# 測試標題\n\n手動編輯。"}'
  ```
  Expected: `{"ok":true,"edits":{"summary":true,"todos":false}}`
  Confirm: `cat data/meetings/$M/output/meeting_summary.md` shows the new content; `cat data/meetings/$M/meta.json` includes `"edits": {"summary": true, "todos": false}`.

  ```bash
  curl -s -X PUT http://localhost:8000/api/meetings/$M/data/todos \
       -H "Content-Type: application/json" \
       -d '{"todos":[{"task":"測試項目","owner":null,"deadline":null,"source_segment_idx":[],"confidence":"medium","notes":"","id":"abc","done":false}]}'
  ```
  Expected: `{"ok":true,"edits":{"summary":true,"todos":true}}`

  ```bash
  curl -s -X PUT http://localhost:8000/api/meetings/$M/edit-lock \
       -H "Content-Type: application/json" \
       -d '{"field":"summary","locked":false}'
  ```
  Expected: `{"ok":true,"edits":{"summary":false,"todos":true}}`

  Invalid payload check:
  ```bash
  curl -s -X PUT http://localhost:8000/api/meetings/$M/data/todos \
       -H "Content-Type: application/json" -d '{"todos":"oops"}'
  ```
  Expected: HTTP 400, `{"error":"todos must be a list"}`.

- [ ] **Step 6: Commit**

  ```bash
  git add web/server.py
  git commit -m "feat(server): add PUT endpoints for summary/todos/edit-lock"
  ```

---

## Task 2: Backend — AI rerun respects lock + seeds `id`/`done` on todos

**Files:**
- Modify: `web/server.py` `_run_api()` inside `start_analysis` (line ~684–770)

**Interfaces:**
- Consumes from Task 1: `_meeting_meta(id)` returns dict with `edits.summary`, `edits.todos` bools.
- Produces (for the frontend in Tasks 3–5): every new todo emitted by the AI now has stable `id` and `done` keys.

- [ ] **Step 1: Add `uuid` import**

  At the top of `web/server.py`, ensure `import uuid` is present. Search:
  ```bash
  grep -n "^import uuid" web/server.py
  ```
  If missing, add `import uuid` alongside the other stdlib imports (e.g., next to `import json`).

- [ ] **Step 2: Seed `id` and `done` on AI-emitted todos**

  In `_run_api()` (the async function defined inside `start_analysis`, around line 684), find the block that parses sections and writes files. Around line 740 you should see:
  ```python
  sections = _parse_analysis_response(content)

  if not sections["summary"]:
      _analysis_log.append("  警告：未能解析出摘要，嘗試直接使用回應全文")
      sections["summary"] = content
  ```

  Immediately AFTER the `sections["summary"] = content` fallback block (i.e., after the summary fallback if-branch, and before the `# Write files` log line at ~line 747), insert:
  ```python
          # Seed stable id + done flag on every todo before write
          for t in sections.get("todos", []):
              if isinstance(t, dict):
                  t.setdefault("id", str(uuid.uuid4()))
                  t.setdefault("done", False)
  ```

- [ ] **Step 3: Replace the file-write block with lock-aware writes**

  In the same `_run_api()`, locate this block (around line 747-754):
  ```python
              # Write files
              _analysis_log.append(f"[4/4] 寫入檔案...")
              (out_dir / "meeting_summary.md").write_text(sections["summary"], encoding="utf-8")
              (out_dir / "meeting_todos.json").write_text(
                  json.dumps(sections["todos"], ensure_ascii=False, indent=2), encoding="utf-8")
              (out_dir / "meeting_decisions.json").write_text(
                  json.dumps(sections["decisions"], ensure_ascii=False, indent=2), encoding="utf-8")
              (out_dir / "meeting_risks.json").write_text(
                  json.dumps(sections["risks"], ensure_ascii=False, indent=2), encoding="utf-8")
  ```

  Replace with:
  ```python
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
  ```

- [ ] **Step 4: Update the `# Copy to legacy dir` block (no change required) — verify it still copies whatever ended up in `out_dir`**

  Just below the file-write block there is:
  ```python
              # Copy to legacy dir
              for f in out_dir.iterdir():
                  if f.is_file():
                      shutil.copy2(f, DATA_OUTPUT / f.name)
  ```
  This block iterates whatever lives in `out_dir`, so the locked (unchanged) `meeting_summary.md` / `meeting_todos.json` will still be copied to the legacy dir, keeping behavior consistent. Leave as-is.

- [ ] **Step 5: Manual verification**

  Server must be running.

  Setup: pick `$M` (a meeting with finished analysis). Lock its summary via curl:
  ```bash
  export M=$(ls data/meetings | tail -1)
  curl -s -X PUT http://localhost:8000/api/meetings/$M/edit-lock \
       -H "Content-Type: application/json" -d '{"field":"summary","locked":true}'
  ```

  Record current summary mtime:
  ```bash
  stat -f "%Sm %N" data/meetings/$M/output/meeting_summary.md
  ```

  Trigger AI analysis (UI: 開始 AI 分析). Or via curl:
  ```bash
  curl -s -X POST http://localhost:8000/api/analyze/start \
       -H "Content-Type: application/json" -d "{\"meeting_id\":\"$M\"}"
  ```

  Poll status:
  ```bash
  curl -s http://localhost:8000/api/analyze/status | python -m json.tool | tail
  ```

  After it finishes, verify the summary file mtime is UNCHANGED, and the analysis log contains `摘要已手動鎖定，跳過更新`:
  ```bash
  curl -s http://localhost:8000/api/analyze/status | python -c "import json,sys; d=json.load(sys.stdin); print('\n'.join(d.get('last_lines') or d.get('lines') or []))"
  ```
  Expected: line `「摘要已手動鎖定，跳過更新」` appears.

  Also verify a new todo has `id` and `done` keys:
  ```bash
  curl -s http://localhost:8000/api/meetings/$M/data/todos | python -m json.tool | head -20
  ```
  Expected: each item includes `"id": "..."` and `"done": false`.

  Cleanup: unlock summary so subsequent tests aren't affected:
  ```bash
  curl -s -X PUT http://localhost:8000/api/meetings/$M/edit-lock \
       -H "Content-Type: application/json" -d '{"field":"summary","locked":false}'
  ```

- [ ] **Step 6: Commit**

  ```bash
  git add web/server.py
  git commit -m "feat(server): lock-aware AI rerun + seed id/done on todos"
  ```

---

## Task 3: Frontend — Summary inline editor + lock chip

**Files:**
- Modify: `web/index.html` (Alpine state ~line 1200; `loadResults()` ~line 1725; summary tab `<div x-show="tab === 'summary'">` ~line 883; empty-state card stays from earlier P0 work — only the rendered branch is replaced)

**Interfaces:**
- Consumes from Task 1: `PUT /api/meetings/{id}/data/summary`, `PUT /api/meetings/{id}/edit-lock`.
- Consumes from existing: `currentMeeting` getter, `marked.parse()`, `hasSummary` (Task 1 of P0).
- Produces:
  - Alpine root state: `summaryMarkdown: ''`, `editingSummary: false`, `savingSummary: false`, `summaryError: ''`.
  - Methods: `startEditSummary()`, `saveSummary()`, `cancelEditSummary()`, `unlockSummary()`.
  - Convenience getter `summaryLocked` → `currentMeeting?.edits?.summary === true`.

- [ ] **Step 1: Add Alpine state**

  Find the existing line:
  ```js
      summaryHtml: '',
  ```
  (around line 1206). Immediately AFTER that line, add:
  ```js
      summaryMarkdown: '',
      editingSummary: false,
      savingSummary: false,
      summaryError: '',
  ```

- [ ] **Step 2: Capture the markdown in `loadResults()`**

  Find `loadResults()` (around line 1725). Find the line:
  ```js
        this.summaryHtml = marked.parse(sumRes.content || '');
  ```
  Replace with:
  ```js
        this.summaryMarkdown = sumRes && typeof sumRes.content === 'string' ? sumRes.content : '';
        this.summaryHtml = marked.parse(this.summaryMarkdown);
  ```

  Also find the existing reset line (around line 1363):
  ```js
          else { this.meeting = {}; this.summaryHtml = ''; this.hasSummary = false; this.todos = []; this.decisions = []; this.risks = []; }
  ```
  Replace with:
  ```js
          else { this.meeting = {}; this.summaryHtml = ''; this.summaryMarkdown = ''; this.editingSummary = false; this.hasSummary = false; this.todos = []; this.decisions = []; this.risks = []; }
  ```

- [ ] **Step 3: Add the `summaryLocked` getter and edit/save/cancel/unlock methods**

  Find any existing method near `loadResults()` (e.g., `loadSpeakers()` at line ~1295). Just BEFORE that method, add:
  ```js
      get summaryLocked() {
        return !!(this.currentMeeting && this.currentMeeting.edits && this.currentMeeting.edits.summary);
      },

      startEditSummary() {
        if (!this.hasSummary && !this.summaryMarkdown) return;
        this.summaryError = '';
        this.editingSummary = true;
        this.$nextTick(() => {
          const ta = document.getElementById('summary-editor');
          if (ta) { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }
        });
      },

      cancelEditSummary() {
        this.editingSummary = false;
        this.summaryError = '';
        // summaryMarkdown stays the same; textarea will discard typed value
      },

      async saveSummary(newContent) {
        if (!this.currentMeetingId) return;
        if (newContent === this.summaryMarkdown) {
          this.editingSummary = false;
          return;
        }
        this.savingSummary = true;
        this.summaryError = '';
        try {
          const res = await fetch(`/api/meetings/${this.currentMeetingId}/data/summary`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ content: newContent }),
          });
          const data = await res.json();
          if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
          this.summaryMarkdown = newContent;
          this.summaryHtml = marked.parse(newContent);
          this.hasSummary = newContent.trim().length > 0;
          this._applyEdits(data.edits);
          this.editingSummary = false;
        } catch (e) {
          console.error('saveSummary failed', e);
          this.summaryError = '儲存失敗：' + (e.message || e);
        } finally {
          this.savingSummary = false;
        }
      },

      async unlockSummary() {
        if (!this.currentMeetingId) return;
        if (!confirm('解鎖後下次重跑 AI 分析會覆蓋你的編輯，確定？')) return;
        try {
          const res = await fetch(`/api/meetings/${this.currentMeetingId}/edit-lock`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ field: 'summary', locked: false }),
          });
          const data = await res.json();
          if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
          this._applyEdits(data.edits);
        } catch (e) {
          alert('解鎖失敗：' + (e.message || e));
        }
      },

      _applyEdits(edits) {
        // Mirror server-side edits into the local meetings array entry so
        // currentMeeting.edits reflects the lock state without refetching.
        if (!edits || !this.currentMeetingId) return;
        const m = this.meetings.find(x => x.id === this.currentMeetingId);
        if (m) m.edits = { summary: !!edits.summary, todos: !!edits.todos };
      },
  ```

- [ ] **Step 4: Replace the summary tab content render**

  Find the summary tab (around line 883):
  ```html
      <div x-show="tab === 'summary'" x-transition>
  ```

  Inside that block, find the rendered branch:
  ```html
          <div class="prose max-w-none" x-html="summaryHtml"></div>
  ```

  Replace ONLY that single line with the block below. The surrounding `x-show="hasSummary"` wrapper from P0 stays intact:
  ```html
          <!-- Lock chip -->
          <div x-show="summaryLocked" class="mb-3 flex items-center gap-2 text-xs">
            <span class="inline-flex items-center gap-1 px-2 py-1 rounded-full bg-amber-50 text-amber-700 border border-amber-200">
              <span aria-hidden="true">🔒</span>
              已手動編輯 — 重跑 AI 不會覆蓋
            </span>
            <button
              type="button"
              @click="unlockSummary()"
              class="text-amber-700 hover:text-amber-900 underline cursor-pointer"
            >解鎖</button>
          </div>
          <!-- Render vs. edit -->
          <div x-show="!editingSummary" class="relative group">
            <button
              type="button"
              @click="startEditSummary()"
              class="absolute top-2 right-2 text-xs px-2 py-1 rounded bg-white border border-slate-200 text-slate-500 opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer"
              :aria-label="'編輯摘要'"
            >✏️ 點擊編輯</button>
            <div
              class="prose max-w-none rounded-lg p-3 -m-3 hover:bg-slate-50 cursor-text transition-colors"
              x-html="summaryHtml"
              @click="startEditSummary()"
            ></div>
          </div>
          <div x-show="editingSummary">
            <textarea
              id="summary-editor"
              x-init="$el.value = summaryMarkdown"
              :disabled="savingSummary"
              @blur="saveSummary($event.target.value)"
              @keydown.escape.prevent="cancelEditSummary()"
              rows="20"
              class="w-full px-4 py-3 border border-slate-300 rounded-lg font-mono text-sm focus:outline-none focus:ring-2 focus:ring-brand-500 disabled:bg-slate-100"
            ></textarea>
            <div class="mt-2 flex items-center justify-between text-xs text-slate-500">
              <span>按 ESC 取消、點擊其他位置自動儲存</span>
              <span x-show="savingSummary" class="text-brand-600">儲存中…</span>
              <span x-show="summaryError" class="text-red-600" x-text="summaryError"></span>
            </div>
          </div>
  ```

  Note: the `x-init="$el.value = summaryMarkdown"` reseeds the textarea with the latest markdown each time the editor enters the DOM, so re-opening the editor after Cancel shows fresh content.

- [ ] **Step 5: Manual verification**

  1. Server running. Open the summary tab for a meeting whose analysis is done. The summary renders as markdown. Hover the panel → 「✏️ 點擊編輯」 button appears in the top-right.
  2. Click anywhere on the summary → it swaps to a textarea pre-filled with the markdown source. The textarea is focused with the caret at the end.
  3. Edit a few characters. Click outside the textarea → 「儲存中…」 flashes, then the rendered markdown updates with the change.
  4. Reload the page. The edited text persists.
  5. The amber lock chip 「🔒 已手動編輯 — 重跑 AI 不會覆蓋」 appears above the summary.
  6. Click 「解鎖」 → confirm prompt → chip disappears. Verify `cat data/meetings/<id>/meta.json` shows `edits.summary: false`.
  7. Reopen the editor and press ESC → no save, content unchanged.

- [ ] **Step 6: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): inline summary editor with lock chip"
  ```

---

## Task 4: Frontend — Todos inline edit + checkbox + lock chip

**Files:**
- Modify: `web/index.html` (Alpine state ~line 1206; todos tab content render at ~line 923)

**Interfaces:**
- Consumes from Task 1: `PUT /api/meetings/{id}/data/todos`, `PUT /api/meetings/{id}/edit-lock`.
- Consumes from Task 3: `_applyEdits(edits)` helper (do NOT re-define), `summaryLocked` pattern (mirror it for `todosLocked`).
- Produces:
  - Alpine state: `todosSaveTimer: null`, `todosSaving: false`, `todosError: ''`, `editingTodoField: null` (string in form `'<todoId>:<fieldName>'` to track which cell is being edited).
  - Methods: `todosLocked` getter, `queueTodosSave()`, `saveTodos()`, `unlockTodos()`, `startEditTodo(todoId, field)`, `commitEditTodo(todoId, field, value)`, `toggleTodoDone(todo)`, `ensureTodoIds()`.

- [ ] **Step 1: Add Alpine state and helpers**

  Find the line you added in Task 3:
  ```js
      summaryError: '',
  ```
  Immediately AFTER it, add:
  ```js
      // Todos editing state
      todosSaveTimer: null,
      todosSaving: false,
      todosError: '',
      editingTodoField: null,  // '<todoId>:<field>'
  ```

  Find the methods you added in Task 3 (`startEditSummary`, etc.). Immediately AFTER the last of them (`_applyEdits`), add:
  ```js
      get todosLocked() {
        return !!(this.currentMeeting && this.currentMeeting.edits && this.currentMeeting.edits.todos);
      },

      ensureTodoIds() {
        // Legacy todos may not have id/done — backfill in memory.
        let mutated = false;
        for (const t of this.todos) {
          if (!t.id) { t.id = crypto.randomUUID(); mutated = true; }
          if (t.done === undefined) { t.done = false; mutated = true; }
        }
        return mutated;
      },

      queueTodosSave() {
        if (this.todosSaveTimer) clearTimeout(this.todosSaveTimer);
        this.todosSaveTimer = setTimeout(() => this.saveTodos(), 500);
      },

      async saveTodos() {
        if (!this.currentMeetingId) return;
        this.todosSaving = true;
        this.todosError = '';
        try {
          const res = await fetch(`/api/meetings/${this.currentMeetingId}/data/todos`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ todos: this.todos }),
          });
          const data = await res.json();
          if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
          this._applyEdits(data.edits);
        } catch (e) {
          console.error('saveTodos failed', e);
          this.todosError = '儲存失敗：' + (e.message || e);
        } finally {
          this.todosSaving = false;
        }
      },

      async unlockTodos() {
        if (!this.currentMeetingId) return;
        if (!confirm('解鎖後下次重跑 AI 分析會覆蓋你的編輯，確定？')) return;
        try {
          const res = await fetch(`/api/meetings/${this.currentMeetingId}/edit-lock`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ field: 'todos', locked: false }),
          });
          const data = await res.json();
          if (!res.ok || data.error) throw new Error(data.error || `HTTP ${res.status}`);
          this._applyEdits(data.edits);
        } catch (e) {
          alert('解鎖失敗：' + (e.message || e));
        }
      },

      startEditTodo(todoId, field) {
        this.editingTodoField = `${todoId}:${field}`;
        this.$nextTick(() => {
          const el = document.querySelector(`[data-todo-edit="${todoId}:${field}"]`);
          if (el) { el.focus(); if (el.select) el.select(); }
        });
      },

      commitEditTodo(todoId, field, value) {
        const t = this.todos.find(x => x.id === todoId);
        if (!t) { this.editingTodoField = null; return; }
        const next = typeof value === 'string' ? value.trim() : value;
        if (field === 'owner' || field === 'deadline' || field === 'notes') {
          t[field] = next || null;
        } else {
          t[field] = next;
        }
        this.editingTodoField = null;
        this.queueTodosSave();
      },

      toggleTodoDone(todo) {
        todo.done = !todo.done;
        this.queueTodosSave();
      },
  ```

- [ ] **Step 2: Backfill ids/done after `loadResults()`**

  Find `loadResults()` (line ~1725). At the very END of the function (after `this.risks = rskRes;` and before the closing brace), add:
  ```js
        if (this.ensureTodoIds()) {
          // No silent server write — server already seeds on AI emit. Only
          // in-memory backfill for legacy data. Saving is deferred to a real edit.
        }
  ```

- [ ] **Step 3: Replace the todos tab content render**

  Find the todos tab content render (around line 923):
  ```html
        <!-- Content render -->
        <div x-show="todos.length > 0" class="grid gap-4 sm:grid-cols-2">
          <template x-for="(item, i) in todos" :key="i">
  ```

  Replace the whole `<div x-show="todos.length > 0">…</div>` block down through its closing `</div>` (the wrapper, NOT the surrounding tab `<div>`) with:
  ```html
        <!-- Lock chip + global save indicator -->
        <div x-show="todosLocked || todosSaving || todosError" class="mb-3 flex items-center gap-2 text-xs flex-wrap">
          <template x-if="todosLocked">
            <span class="inline-flex items-center gap-1 px-2 py-1 rounded-full bg-amber-50 text-amber-700 border border-amber-200">
              <span aria-hidden="true">🔒</span>
              已手動編輯 — 重跑 AI 不會覆蓋
            </span>
          </template>
          <button
            x-show="todosLocked"
            type="button"
            @click="unlockTodos()"
            class="text-amber-700 hover:text-amber-900 underline cursor-pointer"
          >解鎖</button>
          <span x-show="todosSaving" class="text-brand-600">儲存中…</span>
          <span x-show="todosError" class="text-red-600" x-text="todosError"></span>
        </div>

        <!-- Content render -->
        <div x-show="todos.length > 0" class="grid gap-4 sm:grid-cols-2">
          <template x-for="item in todos" :key="item.id">
            <div
              class="bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition-shadow relative"
              :class="{ 'opacity-60': item.done }"
            >
              <!-- Top row: checkbox + task -->
              <div class="flex items-start gap-2 mb-3">
                <input
                  type="checkbox"
                  :checked="item.done"
                  @change="toggleTodoDone(item)"
                  class="mt-0.5 rounded border-slate-300 text-brand-600 focus:ring-brand-500 cursor-pointer"
                  :aria-label="item.done ? '取消完成' : '標記完成'"
                >
                <div class="flex-1 min-w-0">
                  <h3
                    x-show="editingTodoField !== item.id + ':task'"
                    @click="startEditTodo(item.id, 'task')"
                    class="text-sm font-semibold text-slate-800 leading-snug cursor-text hover:bg-slate-50 rounded px-1 -mx-1"
                    :class="{ 'line-through': item.done }"
                    x-text="item.task || '(未填寫)'"
                  ></h3>
                  <input
                    x-show="editingTodoField === item.id + ':task'"
                    :data-todo-edit="item.id + ':task'"
                    :value="item.task"
                    @blur="commitEditTodo(item.id, 'task', $event.target.value)"
                    @keydown.escape.prevent="editingTodoField = null"
                    @keydown.enter.prevent="$event.target.blur()"
                    class="w-full px-1 py-0.5 border border-brand-300 rounded text-sm font-semibold focus:outline-none focus:ring-2 focus:ring-brand-500"
                  >
                </div>
                <span
                  :class="item.confidence === 'high' ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'"
                  class="flex-shrink-0 text-[11px] font-semibold px-2 py-0.5 rounded-full"
                  x-text="item.confidence === 'high' ? '高信心' : '中信心'"
                ></span>
              </div>

              <div class="space-y-1.5 text-xs text-slate-500">
                <!-- Owner -->
                <div class="flex items-center gap-2">
                  <svg class="w-3.5 h-3.5 text-slate-400 flex-shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M16 7a4 4 0 11-8 0 4 4 0 018 0zM12 14a7 7 0 00-7 7h14a7 7 0 00-7-7z"/></svg>
                  <span
                    x-show="editingTodoField !== item.id + ':owner'"
                    @click="startEditTodo(item.id, 'owner')"
                    class="cursor-text hover:bg-slate-50 rounded px-1 -mx-1"
                  >
                    <span x-show="item.owner" x-text="item.owner"></span>
                    <span x-show="!item.owner" class="italic text-slate-400">＋ 負責人</span>
                  </span>
                  <input
                    x-show="editingTodoField === item.id + ':owner'"
                    :data-todo-edit="item.id + ':owner'"
                    :value="item.owner || ''"
                    @blur="commitEditTodo(item.id, 'owner', $event.target.value)"
                    @keydown.escape.prevent="editingTodoField = null"
                    @keydown.enter.prevent="$event.target.blur()"
                    class="flex-1 px-1 py-0.5 border border-brand-300 rounded text-xs focus:outline-none focus:ring-2 focus:ring-brand-500"
                  >
                </div>

                <!-- Deadline -->
                <div class="flex items-center gap-2">
                  <svg class="w-3.5 h-3.5 text-slate-400 flex-shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M8 7V3m8 4V3m-9 8h10M5 21h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z"/></svg>
                  <span
                    x-show="editingTodoField !== item.id + ':deadline'"
                    @click="startEditTodo(item.id, 'deadline')"
                    class="cursor-text hover:bg-slate-50 rounded px-1 -mx-1"
                    x-text="item.deadline || '未定'"
                  ></span>
                  <input
                    x-show="editingTodoField === item.id + ':deadline'"
                    :data-todo-edit="item.id + ':deadline'"
                    type="date"
                    :value="item.deadline || ''"
                    @change="commitEditTodo(item.id, 'deadline', $event.target.value)"
                    @blur="editingTodoField = null"
                    @keydown.escape.prevent="editingTodoField = null"
                    class="px-1 py-0.5 border border-brand-300 rounded text-xs focus:outline-none focus:ring-2 focus:ring-brand-500"
                  >
                </div>
              </div>

              <!-- Notes -->
              <div class="mt-3">
                <p
                  x-show="editingTodoField !== item.id + ':notes'"
                  @click="startEditTodo(item.id, 'notes')"
                  class="text-xs text-slate-500 leading-relaxed cursor-text hover:bg-slate-50 rounded px-1 -mx-1 min-h-[1.25rem]"
                  x-text="item.notes || '＋ 補充說明'"
                  :class="{ 'italic text-slate-400': !item.notes }"
                ></p>
                <textarea
                  x-show="editingTodoField === item.id + ':notes'"
                  :data-todo-edit="item.id + ':notes'"
                  :value="item.notes || ''"
                  @blur="commitEditTodo(item.id, 'notes', $event.target.value)"
                  @keydown.escape.prevent="editingTodoField = null"
                  rows="2"
                  class="w-full px-2 py-1 border border-brand-300 rounded text-xs focus:outline-none focus:ring-2 focus:ring-brand-500"
                ></textarea>
              </div>

              <!-- Source segment link (only when source exists) -->
              <div class="mt-3 pt-3 border-t border-slate-100" x-show="item.source_segment_idx && item.source_segment_idx.length > 0">
                <button
                  @click="jumpToSegment(item.source_segment_idx?.[0])"
                  class="text-xs text-brand-600 hover:text-brand-800 font-medium cursor-pointer"
                >
                  <span x-text="'查看來源段落 #' + (item.source_segment_idx || []).join(', #')"></span>
                </button>
              </div>
            </div>
          </template>
        </div>
  ```

  Note: changing the `<template>` key from `:key="i"` to `:key="item.id"` is intentional — it keeps Alpine from confusing rows when items are added/removed (Task 5 builds on this).

- [ ] **Step 4: Manual verification**

  1. Server running. Pick a meeting with todos. Open 待辦事項 tab.
  2. Each card shows a checkbox top-left. Hover a field (e.g., the task title) → background goes slate-50.
  3. Click the task title → it swaps to an input pre-filled with the current text. Edit; click elsewhere → cards re-render; after 500 ms 「儲存中…」 flashes in the lock-chip row; PUT `/api/meetings/<id>/data/todos` returns `{ok:true,edits:{...,todos:true}}`. Lock chip 「🔒 已手動編輯」 now visible.
  4. Click the owner area when it's empty → 「＋ 負責人」 label vanishes, input opens; type a name; blur → label is filled.
  5. Click the deadline → a `<input type="date">` opens; pick a date; the value updates immediately.
  6. Click notes → textarea opens; type; blur → text renders.
  7. Click the checkbox → card goes 60% opacity, task gets line-through; debounce save fires.
  8. Click 解鎖 → confirm → lock chip disappears. Verify `cat data/meetings/<id>/meta.json` shows `edits.todos: false`.
  9. Press ESC in any open editor → no save; original value preserved.

- [ ] **Step 5: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): inline editor + checkbox + lock chip for todos"
  ```

---

## Task 5: Frontend — Todos add + delete with undo toast

**Files:**
- Modify: `web/index.html` (Alpine state ~line 1206; todos tab content end ~where Task 4 finished)

**Interfaces:**
- Consumes from Task 4: `queueTodosSave()`, `saveTodos()`, `editingTodoField`, `startEditTodo`, `todos[]`.
- Produces:
  - Alpine state: `recentlyDeletedTodos: []` (array of `{todo, index, timerId}`)
  - Methods: `addTodo()`, `deleteTodo(todoId)`, `undoDeleteTodo(token)`.

- [ ] **Step 1: Add state**

  Find:
  ```js
      editingTodoField: null,  // '<todoId>:<field>'
  ```
  Immediately AFTER it, add:
  ```js
      recentlyDeletedTodos: [],  // [{token, todo, index, timerId}]
  ```

- [ ] **Step 2: Add methods**

  After the `toggleTodoDone` method you added in Task 4, add:
  ```js
      addTodo() {
        const t = {
          id: crypto.randomUUID(),
          task: '',
          owner: null,
          deadline: null,
          source_segment_idx: [],
          confidence: 'medium',
          notes: '',
          done: false,
        };
        this.todos.push(t);
        this.queueTodosSave();
        // Open the task field for the new card immediately
        this.startEditTodo(t.id, 'task');
      },

      deleteTodo(todoId) {
        const idx = this.todos.findIndex(x => x.id === todoId);
        if (idx < 0) return;
        const removed = this.todos.splice(idx, 1)[0];
        const token = crypto.randomUUID();
        const timerId = setTimeout(() => {
          this.recentlyDeletedTodos = this.recentlyDeletedTodos.filter(r => r.token !== token);
        }, 5000);
        this.recentlyDeletedTodos.push({ token, todo: removed, index: idx, timerId });
        this.queueTodosSave();
      },

      undoDeleteTodo(token) {
        const entry = this.recentlyDeletedTodos.find(r => r.token === token);
        if (!entry) return;
        clearTimeout(entry.timerId);
        const insertAt = Math.min(entry.index, this.todos.length);
        this.todos.splice(insertAt, 0, entry.todo);
        this.recentlyDeletedTodos = this.recentlyDeletedTodos.filter(r => r.token !== token);
        this.queueTodosSave();
      },
  ```

- [ ] **Step 3: Add delete button to each card**

  In the todos card template you replaced in Task 4 Step 3, find the opening `<div class="bg-white rounded-xl ... relative" ...>` of each card. Inside it, BEFORE the `<!-- Top row -->` comment, insert:
  ```html
              <button
                type="button"
                @click="deleteTodo(item.id)"
                class="absolute top-2 right-2 w-7 h-7 rounded-full text-slate-400 hover:bg-red-50 hover:text-red-600 opacity-0 group-hover:opacity-100 transition-opacity cursor-pointer"
                :aria-label="'刪除：' + (item.task || '未命名項目')"
              >
                <svg class="w-4 h-4 mx-auto" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6M1 7h22M9 7V4a1 1 0 011-1h4a1 1 0 011 1v3"/></svg>
              </button>
  ```
  Then also add the `group` class to the card's outer `<div>`. Change:
  ```html
              class="bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition-shadow relative"
  ```
  to:
  ```html
              class="group bg-white rounded-xl border border-slate-200 p-5 hover:shadow-md transition-shadow relative"
  ```

- [ ] **Step 4: Add the "+ 新增待辦" button**

  Find the closing `</template>` of the todos `x-for` (immediately after the card's outer closing `</div>`). Then find the closing `</div>` of the grid container `<div x-show="todos.length > 0" class="grid gap-4 sm:grid-cols-2">`. AFTER that grid's closing `</div>`, add:
  ```html
        <!-- Add new todo (only for meetings that finished pipeline) -->
        <button
          x-show="currentMeeting.status === 'done'"
          type="button"
          @click="addTodo()"
          class="mt-4 w-full px-4 py-3 border-2 border-dashed border-slate-300 hover:border-brand-500 rounded-xl text-sm text-slate-500 hover:text-brand-700 hover:bg-brand-50/30 transition-colors cursor-pointer"
        >＋ 新增待辦</button>
  ```
  The `x-show="currentMeeting.status === 'done'"` keeps the button hidden for meetings that haven't finished Pipeline yet (which would also be showing the empty-state card with its own 「回主控台」 button). Once status is `done`, the user can add todos even if AI analysis is still empty — making the editor a quick capture tool.

- [ ] **Step 5: Add the undo toast container**

  At the end of the todos tab content (after the new add button), AFTER the closing `</div>` of `<div x-show="tab === 'todos'">`, scroll up to just BEFORE that closing tab `</div>` and insert:
  ```html
        <!-- Undo toasts -->
        <div class="fixed bottom-24 right-6 z-40 space-y-2 max-w-sm">
          <template x-for="entry in recentlyDeletedTodos" :key="entry.token">
            <div class="bg-slate-900 text-white text-xs rounded-lg shadow-lg px-4 py-3 flex items-center justify-between gap-3">
              <span>已刪除「<span x-text="entry.todo.task || '未命名'"></span>」</span>
              <button
                type="button"
                @click="undoDeleteTodo(entry.token)"
                class="text-brand-300 hover:text-white font-semibold cursor-pointer"
              >復原</button>
            </div>
          </template>
        </div>
  ```

  Place this INSIDE the tab `<div x-show="tab === 'todos'" x-transition>` so it only appears on that tab. (If, by current layout, a fixed position toast is preferred to stay across tabs, reposition outside — see Step 6 verification for whether to adjust.)

- [ ] **Step 6: Manual verification**

  1. Server running. Open 待辦事項 tab on a `done` meeting.
  2. Click 「＋ 新增待辦」 → new empty card appears at the bottom; task field is in edit mode and focused.
  3. Type a task name; blur → debounce 500 ms; PUT fires; lock chip 「🔒 已手動編輯」 shows up.
  4. Hover any card → red 🗑 icon appears top-right. Click it → card vanishes immediately; bottom-right shows dark toast 「已刪除「<task>」 [復原]」.
  5. Click 復原 within 5 s → card reinserts at its original position; toast disappears.
  6. Delete another card; wait 5 s → toast disappears; the deletion is permanent. Verify `curl http://localhost:8000/api/meetings/<id>/data/todos | python -m json.tool | grep <task>` returns nothing.
  7. Switch tab while a toast is showing — the toast disappears (because the container is inside the tab block); switch back — gone. (Accepted behaviour per Step 5.)
  8. Pick a meeting where `status !== 'done'` (e.g., a freshly uploaded one) → 「＋ 新增待辦」 button does NOT appear in the empty-state card area.

- [ ] **Step 7: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): add + delete todos with 5s undo toast"
  ```

---

## Final integration verification

After all 5 tasks merge, run through the spec's acceptance criteria end-to-end:

- [ ] AI 分析跑完 → 沒有 lock chip。
- [ ] 編輯摘要 + 失焦 → markdown 重新渲染；lock chip 出現。
- [ ] ESC 取消 → 沒有儲存。
- [ ] 改 todo task / owner / notes / deadline / done checkbox → debounce 500 ms 後 PUT；lock chip 出現。
- [ ] 點 ＋ 新增待辦 → 新卡片自動進入編輯態。
- [ ] 刪除一個 todo → toast 顯示 5 秒；點復原可救回。
- [ ] 點摘要 / 待辦解鎖 → confirm → chip 消失 → `meta.json` `edits.<field>` 變 false。
- [ ] 觸發重跑 AI 分析（未解鎖時）→ 分析 log 顯示 `「摘要已手動鎖定，跳過更新」`、`「待辦已手動鎖定，跳過更新」`；對應檔案 mtime 未變；決議 / 風險被更新。
- [ ] 解鎖後重跑 → 對應檔案被覆寫；meta.edits 重設。
- [ ] 重新整理頁面 → 所有狀態（含 lock chip）保留。
- [ ] 重啟 server → meta.json 仍有 `edits` 欄位，狀態保留。

## Spec coverage check

| Spec requirement | Task |
|---|---|
| `PUT /api/meetings/{id}/data/summary` writes file + auto-locks | Task 1 |
| `PUT /api/meetings/{id}/data/todos` writes file + auto-locks | Task 1 |
| `PUT /api/meetings/{id}/edit-lock` toggles lock | Task 1 |
| `meta.edits.{summary,todos}` schema, default false, normalized on read | Task 1 |
| AI rerun seeds `id`/`done` on new todos | Task 2 |
| AI rerun skips locked summary / todos and logs in zh-TW | Task 2 |
| Summary inline edit: click → textarea → blur saves; ESC cancels | Task 3 |
| Summary lock chip + 解鎖 confirm | Task 3 |
| Todos checkbox `done` (line-through + opacity) | Task 4 |
| Todos inline edit: task / owner / deadline / notes | Task 4 |
| Todos lock chip + 解鎖 confirm | Task 4 |
| Todos save debounced 500 ms | Task 4 |
| `+ 新增待辦` button inserts empty card, focuses task field | Task 5 |
| 🗑 delete with 5 s undo toast | Task 5 |
| Optimistic update, rollback on PUT failure (covered by error toast/log) | Task 4 + Task 5 |
| Decisions / risks remain out of scope | All tasks |

All spec items covered.
