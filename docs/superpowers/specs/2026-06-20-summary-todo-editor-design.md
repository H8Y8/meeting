# 摘要與待辦事項原地編輯 設計文件

更新日期：2026-06-20
範圍：`task.md` P1「文字編輯器」項目的子集——摘要（markdown）與待辦事項（CRUD），含鎖定機制避免重跑 AI 覆蓋手動編輯。

## 背景

目前 `/api/meetings/{id}/data/summary` 與 `/data/todos` 只開放 `GET`。AI 分析跑完後產出 `output/meeting_summary.md`（markdown）與 `output/meeting_todos.json`（JSON 陣列）；使用者只能整場重跑、無法手動修。重跑會直接覆蓋兩個檔案。

決議 / 風險 / 文字編輯器其他擴充延後到後續 spec。

## 目標

1. 摘要與待辦可在 UI 上直接修改，失焦自動存。
2. 待辦支援新增、刪除、勾選完成、改文字、改負責人/截止日。
3. 編輯過的欄位被鎖定，AI 重跑只更新未鎖定欄位；使用者可主動解鎖再覆蓋。

## 不在範圍

- 決議 / 風險 編輯（下一輪）。
- 跨 session 的 undo / 版本歷史（鎖定即視為最終版）。
- 編輯衝突的 merge（鎖了就跳過，不 merge）。
- AI 重跑時與使用者編輯的 diff UI。

## 資料結構

### Todo schema（擴充）

現況：`{task, owner, deadline, source_segment_idx, confidence, notes}`
新增欄位：

- `done: bool` — 預設 `false`，前端勾選 / 後端視為單純欄位。
- `id: str` — UUIDv4 字串，用於 `<template :key>` 穩定渲染與刪除目標識別。AI 產出時補進；使用者新增時前端先產一個。

新增的待辦欄位預設值：
```json
{
  "id": "<uuid>",
  "task": "",
  "owner": null,
  "deadline": null,
  "source_segment_idx": [],
  "confidence": "medium",
  "notes": "",
  "done": false
}
```

### Meeting meta 擴充

`data/meetings/{id}/meta.json` 增加：
```json
{
  ...既有欄位...,
  "edits": {
    "summary": false,
    "todos": false
  }
}
```

讀檔時若不存在，預設 `{summary: false, todos: false}`。

## 設計

### 1. 摘要編輯（markdown inline）

#### 1.1 UI 狀態機

```
[渲染態]  ─點擊區塊─▶ [編輯態]
   ▲                    │
   │ ESC / 儲存成功     │ blur
   │                    ▼
   └──────────────  PUT 中
```

- **渲染態**：現有 `<div class="prose" x-html="summaryHtml">`，hover 出現邊框 + 右上 ✏️「點擊編輯」提示。
- **編輯態**：`<textarea>` 全寬，內容 = `meeting.summaryMarkdown`（新增 state 儲存原始 markdown），autofocus。
- **PUT 中**：textarea disable + 右上 spinner，「儲存中」文字。
- **失敗**：textarea 邊框轉紅 + toast「儲存失敗，已還原」。

#### 1.2 行為

- 點擊渲染區塊 → `editingSummary = true`，把 `summaryMarkdown` 載入 textarea。
- 失焦（blur）→ debounce 0ms（立即）呼叫 `saveSummary(textarea.value)`。
- ESC → `editingSummary = false`，不存。
- 儲存成功 → 更新 `summaryMarkdown` + `summaryHtml = marked.parse(...)` + `meeting.meta.edits.summary = true`（從 server 回應拿）。

#### 1.3 鎖定指示

當 `meta.edits.summary === true`：

- 摘要區塊上方顯示一條 chip：「🔒 已手動編輯 — 重跑 AI 不會覆蓋。[解鎖]」
- 點「解鎖」→ 確認框「解鎖後下次重跑 AI 分析會覆蓋你的編輯，確定？」→ 確認後 PUT `/api/meetings/{id}/edit-lock` body `{field:'summary', locked:false}`。

### 2. 待辦 CRUD

#### 2.1 卡片新樣式

每張待辦卡片左上角加一個 checkbox：
```
┌──────────────────────────────────────────┐
│ ☐  ↕ task 標題（點擊可編輯）       [垃圾桶] │
│    👤 owner（點擊編輯，未指定顯示「+ 負責人」）│
│    📅 deadline（點擊改 <input type="date">）│
│    📝 notes（點擊編輯）                  │
│    [信心度 chip]  [來源段落 #N]          │
└──────────────────────────────────────────┘
```

`done === true` → 整張卡片 `opacity-50`，task 標題 `line-through`。垃圾桶按鈕僅在卡片 hover 時出現。

#### 2.2 Inline 編輯規則

- **task / owner / notes**：點擊文字 → 變成 `<input>` 或 `<textarea>`（notes 用 textarea）→ blur 存。
- **deadline**：點擊變 `<input type="date" :value="item.deadline">`，change 立即存（不等 blur）。
- **owner = null** 時：顯示「+ 負責人」按鈕，點擊後變空白 input 編輯。
- **done checkbox**：change 立即存。
- 任何欄位修改後，整個 `todos` 陣列做 debounce 500ms 的 PUT。
- ESC 取消單欄編輯不存。

#### 2.3 新增

- 列表底部按鈕「+ 新增待辦」（虛線邊框、灰色）。
- 點下 → 新卡片插入列表尾端、task 欄位自動 focus 為編輯態。
- 使用者填好 task blur → 觸發 debounce PUT。
- 新增的卡片 `confidence: 'medium'`、`source_segment_idx: []`、`done: false`、`id: <uuid>`。

#### 2.4 刪除

- 卡片 hover 時右上角顯示 🗑 icon button。
- 點下 → 立刻從 `todos` 移除（樂觀更新）→ 觸發 PUT → toast「已刪除『xxx』 [復原]」5 秒。
- 點復原 → 把剛刪的還回 `todos` 同位置 → 觸發 PUT。
- 5 秒後 toast 消失，刪除成事實。
- 失敗 → rollback + toast「刪除失敗」。

#### 2.5 樂觀更新

新增 / 刪除 / 勾選都立即改本地狀態。PUT 失敗則 rollback 並 toast。

#### 2.6 鎖定指示

同摘要，待辦清單頂端顯示「🔒 已手動編輯 — 重跑 AI 不會覆蓋。[解鎖]」。

### 3. 鎖定機制

#### 3.1 自動上鎖

server 端 `PUT /api/meetings/{id}/data/summary` 與 `/data/todos` 在寫檔成功後：
1. 讀 `meta.json`
2. `meta.edits[field] = true`
3. 寫回 `meta.json`
4. 回應 body 包含更新後的 `meta.edits`

前端拿到 response 後同步更新 `meeting.meta.edits`。

#### 3.2 手動解鎖

`PUT /api/meetings/{id}/edit-lock` body `{field, locked}`：
- 讀 `meta.json`，`meta.edits[field] = locked`，寫回。
- 回應 `{ok: true, edits: ...}`。
- 解鎖後 chip 消失，下次重跑 AI 會覆蓋。

#### 3.3 AI 重跑流程修改

`web/server.py` 的 `_run_api()` 在 `(out_dir / "meeting_summary.md").write_text(...)` 與 `(out_dir / "meeting_todos.json").write_text(...)` 兩段前各加：

```python
meta = _meeting_meta(meeting_id)
edits = meta.get("edits", {})
if edits.get("summary"):
    _analysis_log.append("摘要已手動鎖定，跳過更新")
else:
    (out_dir / "meeting_summary.md").write_text(...)

if edits.get("todos"):
    _analysis_log.append("待辦已手動鎖定，跳過更新")
else:
    (out_dir / "meeting_todos.json").write_text(...)
```

decisions / risks 不鎖（本次範圍外，照常覆蓋）。

#### 3.4 AI 產出時補 todo id

`_run_api()` parse 完 sections["todos"] 後、寫檔前，為每個 todo 補：
```python
for t in sections["todos"]:
    t.setdefault("id", str(uuid.uuid4()))
    t.setdefault("done", False)
```

舊有 meeting_todos.json 沒 id 沒 done — 前端讀取時若 missing 即時補（不寫回）；下次 PUT 時整個陣列重寫，自然帶上。

### 4. API 變更總表

| 路徑 | 方法 | Body | 行為 |
|---|---|---|---|
| `/api/meetings/{id}/data/summary` | PUT | `{content: str}` | 寫 `meeting_summary.md`，設 `meta.edits.summary=true`；回 `{ok, edits}` |
| `/api/meetings/{id}/data/todos` | PUT | `{todos: [...]}` | 寫 `meeting_todos.json`（驗證每項是 dict 含 task），設 `meta.edits.todos=true`；回 `{ok, edits}` |
| `/api/meetings/{id}/edit-lock` | PUT | `{field: 'summary'\|'todos', locked: bool}` | 設 `meta.edits[field] = locked`；回 `{ok, edits}` |

GET 端點不變。

### 5. 前端狀態

新增 Alpine 狀態：
- `summaryMarkdown: ''` — 原始 markdown 字串
- `editingSummary: false`
- `savingSummary: false`
- `summaryError: ''`
- `meta: {}` — meeting meta（含 `edits`）
- `todosSaveTimer: null` — debounce timer
- `recentlyDeletedTodos: []` — 5 秒復原暫存

`meta.edits` 從現有 `GET /api/meetings` 列表抓——該端點本來就會回每場會議的 `meta`。前端 `currentMeeting` getter 已從 `meetings` 取，自然帶到 `meta.edits`。PUT 端點額外回傳更新後的 `edits` 給前端立即同步，不必重抓列表。不新增 GET 端點。

## 改動清單

| 檔案 | 改動 |
|---|---|
| `web/server.py` | 3 新增 PUT 端點、`_run_api` 加 lock-check + uuid/done 補欄、若需要新增 `GET /meta` 端點 |
| `web/index.html` | 摘要區塊改可編輯 + lock chip；todos tab 改 inline CRUD + 樂觀刪除 + 復原 toast + lock chip；新增 state 變數 + debounce save |

預估規模：`web/server.py` ~+80 行；`web/index.html` ~+300 行。

## 驗收標準

### 摘要

- [ ] 點擊摘要區塊可進入 textarea 編輯。
- [ ] 失焦自動存、ESC 取消。
- [ ] 儲存後渲染回 markdown、鎖定 chip 出現。
- [ ] 解鎖後 chip 消失，再重跑 AI 會覆蓋。

### 待辦

- [ ] 卡片左上有 checkbox，勾選 → `done: true` + 樣式變化（半透明 + 刪除線）。
- [ ] 點 task / owner / notes 文字可改，失焦自動存。
- [ ] deadline 用 date picker，改完立即存。
- [ ] 「+ 新增待辦」插入空白卡可填寫。
- [ ] 垃圾桶刪除 → toast「已刪除 [復原]」5 秒可救回。
- [ ] 任一動作後鎖定 chip 出現；解鎖後重跑 AI 可覆蓋。

### 鎖定 / 重跑

- [ ] AI 重跑 log 含「摘要已手動鎖定，跳過更新」/「待辦已手動鎖定，跳過更新」。
- [ ] 鎖定的檔案不被覆蓋（檔案 mtime 不變）。
- [ ] 解鎖後重跑會覆蓋並把 `meta.edits[field]` 重設為 `false`。

## 測試計畫

人工：

1. AI 分析完成 → 摘要 + 待辦顯示。鎖 chip 不出現。
2. 編輯摘要文字 + 儲存 → 鎖 chip 出現。
3. 編輯 todo task + blur → 鎖 chip 出現、debounce 500ms 後 PUT 成功。
4. 勾選 todo done → 立即存，視覺變化正確。
5. 新增 todo → 卡片出現 + task focus + 填完 blur 後存檔。
6. 刪除 todo → 立刻消失，5 秒內可復原。
7. 重跑 AI 分析 → 摘要 + 待辦保持手動版本；決議 / 風險被更新。
8. 解鎖摘要 → chip 消失 → 重跑 AI → 摘要被新版覆蓋。
9. 重新整理頁面 → 編輯持久化 + 鎖定狀態保留。
10. 重啟 server → 鎖定狀態保留（meta.json 永續）。

## Follow-up（不在本次）

- 決議 / 風險 編輯與鎖定。
- 版本歷史與跨 session undo。
- 編輯時的字數 / token 提示。
- Markdown 編輯器加上 live preview。
- 編輯衝突 merge UI（AI 重跑時把新版 diff 顯示給使用者選）。
