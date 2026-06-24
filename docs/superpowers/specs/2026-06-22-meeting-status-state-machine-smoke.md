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
