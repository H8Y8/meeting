# Meeting Status State Machine 設計（task.md 落地方向 #1）

日期：2026-06-22
範疇：只做 task.md「參考 meetily 後可立即落地的 5 個方向」中的 #1（狀態機地基），不含 #2/#3/#4/#5。
目標：把目前散在 `meta.json`、`_pipeline_status`、`_analysis_status` 的 meeting 狀態統合為一個 6 值線性 enum，並由 reconciliation 機制保證讀取時永遠拿到符合現實的值，為後續 UI Stepper、EmptyState、ChunkProgress、toast 提供穩定的單一變數。

## 背景

目前狀態語義散落在三處：

| 來源 | 值 | 範圍 |
|---|---|---|
| `meta.json["status"]` | `uploaded` / `processing` / `done` / `error` / `unknown` | 持久化 per-meeting |
| `_pipeline_status` (global) | `idle` / `running` / `done` / `error` | in-memory，跨 meeting |
| `_analysis_status` (global) | `idle` / `running` / `done` / `error` | in-memory，跨 meeting |

問題：
- 沒有「Pipeline 完成、待 AI 分析」的中間態，導致 `index.html` 必須組合多個來源才能決定下一步 CTA。
- AI 分析狀態完全不存在於 meta，會議列表頁看不出哪些已分析、哪些只跑了 Pipeline。
- Server 重啟後 in-memory 狀態歸零，但 meta 可能停在已不可能的 `processing`。
- 既有 5 場會議全是 `done`，但其實只是「Pipeline 完成」並不一定有跑過 AI（雖然事實上都有跑過，僅靠檔案存在判斷）。

## 設計決策（已與使用者對齊）

1. **範疇**：只做 #1 狀態機，不含 Stepper / EmptyState / toast / ChunkProgress。
2. **講者校正**：建議但可跳過。Pipeline 完成後狀態為 `ready_for_analysis`，UI 標示「建議先校正講者」但不強制。
3. **存放策略**：meta.json 仍存 `status` 作為 source of truth，但讀取時做 reconciliation；發現不一致自動修正並寫回。
4. **狀態粒度**：6 個線性狀態 + 輔助錯誤欄位（Approach A），不採用 status + processing_kind 拆分。

## 狀態定義

```python
MeetingStatus = Literal[
    "uploaded",            # 剛上傳，等待執行 pipeline
    "transcribing",        # pipeline 執行中（VAD/ASR/diar/merge）
    "ready_for_analysis",  # pipeline 完成，可選擇校正講者後執行 AI
    "analyzing",           # AI 分析執行中
    "done",                # AI 分析完成，可查看結果
    "error",               # 任一階段失敗
]
```

meta.json schema 新增三個 optional 欄位：

```json
{
  "id": "...",
  "status": "done",
  "last_error_at": null,
  "last_error_msg": null,
  "analysis_completed_at": null
}
```

- `last_error_at`: `"transcribe"` | `"analyze"` | `null`
- `last_error_msg`: string | null
- `analysis_completed_at`: ISO 8601 string | null（用來區分舊資料是否真做過 AI）

舊欄位（`id` / `created` / `audio_file` / `original_filename` / `title` / `edits`）全部維持。

## 狀態轉移

```
            ┌──────────────────────────────────────┐
            ↓                                      │
uploaded ──▶ transcribing ──▶ ready_for_analysis ──┴──▶ analyzing ──▶ done
                  │                                          │            │
                  ↓                                          ↓            ↓
                error  ◀────────── (重試後可回到上一個 ready_xxx) ─────────┘
```

- 從 `error` 重試：前端依 `last_error_at` 直接呼叫 `POST /api/pipeline/start`（transcribe 失敗）或 `POST /api/analyze/start`（analyze 失敗），於是狀態直接轉成 `transcribing` 或 `analyzing`，不會經過 `uploaded` / `ready_for_analysis` 中間態。
- 從 `done` 可再次觸發 AI 分析 → 進入 `analyzing` 再回 `done`。

## 寫入時機

| 時機 | 寫入動作 |
|---|---|
| `POST /api/meetings` 上傳完成 | `status="uploaded"` |
| `POST /api/pipeline/start` 開跑前 | `status="transcribing"`、清空 `last_error_*` |
| pipeline `_run()` 完成 returncode==0 | `status="ready_for_analysis"` |
| pipeline `_run()` 完成 returncode!=0 或 exception | `status="error"`, `last_error_at="transcribe"`, `last_error_msg=<msg>` |
| `POST /api/analyze/start` 開跑前 | `status="analyzing"`、清空 `last_error_*` |
| analyze `_run_api()` 完成成功 | `status="done"`, `analysis_completed_at=now_iso()` |
| analyze `_run_api()` 完成失敗 | `status="error"`, `last_error_at="analyze"`, `last_error_msg=<msg>` |

## Reconciliation（在 `_meeting_meta()` 結尾呼叫）

定義 `_reconcile_status(meeting_id, meta) -> meta`，依下列優先順序判斷並修正：

| 條件 | 修正為 |
|---|---|
| `_pipeline_status == "running"` 且 `_pipeline_meeting_id == meeting_id` | `transcribing` |
| `_analysis_status == "running"` 且 `_analysis_meeting_id == meeting_id` | `analyzing` |
| meta=`transcribing` 但無上述 in-memory 旗標（server 重啟孤兒） | 看 `intermediate/meeting.json`：存在 → `ready_for_analysis`；不存在 → `error` + `last_error_at="transcribe"` + `last_error_msg="pipeline interrupted by server restart"` |
| meta=`analyzing` 但無上述 in-memory 旗標 | 看 `output/meeting_summary.md`：存在 → `done`；不存在 → `error` + `last_error_at="analyze"` + `last_error_msg="analysis interrupted by server restart"` |
| meta 缺 `status` 欄位、或值為舊版 `processing` / `unknown`（遷移） | 從檔案推導：<br/>`output/meeting_summary.md` 存在 → `done`（並設 `analysis_completed_at = file mtime`）<br/>`intermediate/meeting.json` 存在 → `ready_for_analysis`<br/>`input/meeting.*` 存在 → `uploaded`<br/>其他 → `error` + `last_error_at=null` + `last_error_msg="unknown legacy state"` |

修正後**寫回 meta.json**，下次讀取無需重算；自然完成既有 5 場舊會議的一次性遷移。

## Backend API 變更

| 端點 | 變更 |
|---|---|
| `GET /api/meetings` | 每個 meeting 多 3 欄位：`status`（保證新 6 值）、`last_error_at`、`last_error_msg` |
| `GET /api/meetings/{id}` | **新增**端點，回傳 reconciled meta；供前端切換會議時取得即時狀態 |
| `POST /api/meetings` | 內部寫 `status="uploaded"`（含預設 null 的新欄位）|
| `POST /api/pipeline/start` | 內部寫 `status="transcribing"` + 清空 `last_error_*` |
| `POST /api/analyze/start` | 內部寫 `status="analyzing"` + 清空 `last_error_*`；完成時寫 `analysis_completed_at` |
| `GET /api/pipeline/status` / `GET /api/analyze/status` | 不變 |

**移除**：meta.json 不再寫入舊值 `processing`。reconciliation 會把舊資料的 `processing` 自動轉成新值。

## Frontend UI 對照（`web/index.html`）

`currentMeeting.status` 單一變數驅動「下一步 CTA」與「分頁可見性」：

| status | 主 CTA | 副提示 | 分頁可見性 |
|---|---|---|---|
| `uploaded` | 「開始處理這場會議」（觸發 pipeline） | 「上傳完成，下一步：執行 Pipeline 產生逐字稿」 | 只顯示控制台 |
| `transcribing` | （disabled）「處理中…」 | 既有 Pipeline 進度條 | 控制台 + 逐字稿（讀取中） |
| `ready_for_analysis` | 「執行 AI 分析」 | 「建議先校正講者再執行 AI 分析」+ 連結到講者映射 | 控制台 + 逐字稿 + 講者映射 |
| `analyzing` | （disabled）「AI 分析中…」 | Analysis log tail（既有） | 全部（AI 結果尚未產生） |
| `done` | 「重新執行 AI 分析」（次要按鈕） | 顯示 `analysis_completed_at` | 全部 |
| `error` | 「重試」（依 `last_error_at` 觸發 pipeline 或 analyze） | 顯示 `last_error_msg` | 已產生的部分（best-effort） |

### Frontend 最小程式碼變更
1. 加 computed property `nextActionCta`：依 `currentMeeting.status` 回傳 `{label, handler, disabled, hint}`
2. 現有 line 286「`status === 'uploaded'` 才顯示 Pipeline 按鈕」改成讀 `nextActionCta`
3. 既有 `pipelineSteps` 衍生邏輯（line 1350-1352）不動，仍用 `pipelineStatus` 全域旗標推導 Pipeline 內部 8 步進度
4. 不動：講者映射、逐字稿、摘要編輯器、待辦追蹤等所有現有元件

## 不做的事（YAGNI）
- 不做 Stepper 元件（#3 範疇）
- 不做 EmptyState 元件（#2 範疇）
- 不做 toast 通知與自動跳轉（#5 範疇）
- 不改後端 pipeline log 結構為 chunk 化（#4 範疇）
- 不寫 frontend 自動化測試（範圍過大）

## 測試策略

### 1. Backend pytest（新增 `tests/test_status_state_machine.py`）

用 `pytest` + FastAPI `TestClient` + `tmp_path` fixture 隔離資料目錄。每個測試獨立。

| 測試 | 預期 |
|---|---|
| 新會議上傳 | status=`uploaded`、meta.json 寫入正確 |
| Pipeline 啟動 | status=`transcribing`、`last_error_*` 為 null |
| Pipeline 完成 returncode=0 | status=`ready_for_analysis` |
| Pipeline 完成 returncode=1 | status=`error`、`last_error_at="transcribe"` |
| Analyze 啟動 | status=`analyzing` |
| Analyze 完成 | status=`done`、`analysis_completed_at` 有值 |
| Reconciliation: meta=`transcribing` + 無旗標 + meeting.json 存在 | 修正為 `ready_for_analysis` 並寫回 meta.json |
| Reconciliation: meta=`analyzing` + 無旗標 + meeting_summary.md 存在 | 修正為 `done` 並寫回 |
| 遷移：meta 無 status + 有 meeting_summary.md | 修正為 `done`、`analysis_completed_at=mtime` |
| 遷移：meta=`processing`（舊值）+ 有 meeting.json 但無 meeting_summary.md | 修正為 `ready_for_analysis` |
| 從 `error` 重試 pipeline | status=`transcribing`、`last_error_*` 清空 |

Mock pipeline subprocess：用 `asyncio.create_subprocess_exec` 的 monkeypatch，讓 returncode 與 stdout 可控。

### 2. 手動驗收（寫入 README 或 spec 同目錄 smoke 文件）

啟動 `python -m uvicorn web.server:app --reload`，依序：

- [ ] 上傳新音檔 → `uploaded` + 「開始處理這場會議」CTA
- [ ] 點 CTA → `transcribing` + CTA disabled
- [ ] Pipeline 完成 → 自動轉 `ready_for_analysis` + 出現「執行 AI 分析」CTA 與「建議先校正講者」副提示
- [ ] 執行 AI 分析 → `analyzing`，完成後 `done`
- [ ] 開啟既有 5 場舊會議（status=`done`）→ 不應被誤改、可正常檢視
- [ ] 故意 `kill -9` server 於 pipeline 跑到一半 → 重啟後該會議自動修正為 `error` 或 `ready_for_analysis`

## 驗收標準

1. 6 個狀態值在 `server.py` 都有處理路徑
2. `pytest tests/test_status_state_machine.py` 全綠
3. 啟動既有資料的 server，前端 5 場舊會議都能正確顯示 status 且不需手動遷移
4. 上傳→Pipeline→分析的完整流程，每一步使用者都能在 UI 看到唯一明顯的下一步 CTA
5. Pipeline 跑到一半 kill server 後重啟，孤兒狀態能自動 reconcile

## 風險與緩解

| 風險 | 緩解 |
|---|---|
| Reconciliation 寫回 meta.json 與其他寫入競態 | Python GIL + 單 process FastAPI，目前單一寫入點不會並行；若未來改 multi-worker 再加 file lock |
| 舊資料 `meta["status"]` 是 `processing`，新邏輯沒處理 | 遷移規則明確涵蓋；測試案例覆蓋 |
| 前端切換會議時拿到舊 cache | 新增 `GET /api/meetings/{id}` 確保切會議時 force fetch 最新 reconciled meta |
| `_pipeline_meeting_id` 是全域單一值，無法處理「同時兩場會議」場景 | 現有設計已限制單一 pipeline 同時跑；本次不擴大範疇 |
