# P0：流程引導 + 講者校正範例片段 設計文件

更新日期：2026-06-19
範圍：`task.md` 第一階段（流程引導）+ 第二階段（講者校正體驗）。其餘 P1+ 不在本次範圍。

## 背景

`web/index.html`（Alpine.js 單頁）目前已有：

- 會議列表、上傳、刪除、改名
- Pipeline 子步驟 stepper（音訊轉換 / VAD / ASR / 語者分離 / 段落合併）
- 講者名稱設定區（只有空白姓名輸入框）
- AI 分析觸發、逐字稿/摘要/待辦/決議/風險分頁
- 底部音訊播放器與 `seekTo(t)` 函式

`web/server.py` 已提供：

- `GET /api/meetings/{id}/data/meeting` → 回傳 `meeting.json`（含 `segments[]`：`speaker`、`start`、`end`、`text`）
- `GET /api/meetings/{id}/speakers` → `{detected_speakers, mapping}`
- `PUT /api/meetings/{id}/speakers` → 寫入 `config/speakers.yaml`（per-meeting 與 global）

問題：使用者上傳後不知道下一步要做什麼；講者校正時只看得到 `SPEAKER_00` 這種 id，無從判斷對應誰。

## 目標

1. 使用者上傳後不需要猜測下一步。
2. 任何狀態下，目前該做什麼都顯而易見。
3. 講者校正時可以從代表性語句判斷身分，可點擊播放原音。
4. Pipeline 完成後自動引導到下一步。

## 不在範圍

- 互動式 AI 問答、跨會議分析、翻譯、文字編輯器、場景模板（屬 P1+）。
- 講者校正儲存後**重新跑** AI 分析（本次只更新前端 mapping 顯示；AI 已產生的字串內若含 `SPEAKER_00` 不會改寫，作為 follow-up）。
- 自動辨識錄音情境、全網搜尋、深度分析模式。

## 設計

### 1. 頂部固定 Stepper Bar

五段固定流程：

1. **上傳音檔**
2. **執行 Pipeline**
3. **校正講者**
4. **AI 分析**
5. **查看結果**

#### 1.1 目前階段推導

在 Alpine root state 加 `currentStage` getter：

```
if !currentMeetingId                                          → 0  (未開始，全暗)
elif status === 'uploaded'                                    → 2  (該執行 Pipeline)
elif status === 'processing' || pipelineStatus === 'running'  → 2  (Pipeline 進行中)
elif status === 'error'                                       → 2  (失敗，停在 Pipeline)
elif status === 'done':
    if !speakerMapping || Object.values(speakerMapping)
       .some(v => v === '' && !skippedSpeakers.includes(spk)) → 3  (校正講者)
    elif !summaryExists                                       → 4  (執行 AI 分析)
    else                                                      → 5  (結果)
```

`summaryExists` 由抓 summary API 結果是否非空字串決定，存到 state 變數 `hasSummary`。
`skippedSpeakers` 是「稍後再填」的講者 id 陣列，存在 `localStorage` 中 key 為 `skipped_speakers_${meetingId}`。

#### 1.2 視覺

- Sticky 頂部 bar，placed 在現有 header 下方，所有分頁可見。
- 桌機（≥ 640px）：5 個圓圈 + 標題，水平排列，圓圈之間連線。
  - 完成階段：實心綠 + 打勾 ✓
  - 目前階段：實心 brand 色 + 標題粗體 + `ring-2 ring-brand-200` 脈動（已有 Pipeline 內部 stepper 同款動畫，可套用）
  - 未來階段：灰底灰字
- 行動（< 640px）：縮成單行「Step 2 of 5：執行 Pipeline」+ 細進度條（`width: stage/5 * 100%`）。
- 點擊已完成圓圈：捲到對應 section（上傳/Pipeline → 主控台對應卡片；講者校正 → 講者卡片；AI 分析 → 分析卡片；結果 → 切到摘要分頁）。
- 點擊未來/不可用圓圈：disable、無反應。

#### 1.3 元件位置

放在 `<body>` 最頂層 sticky header 之後、各分頁 main 之前。用 `x-show="currentMeetingId"` 隱藏未選會議時。

### 2. 講者校正：代表性語句 + 播放

#### 2.1 挑選邏輯

在 Alpine 加 method `speakerSamples(spk)`：

```js
speakerSamples(spk) {
  if (!this.meeting?.segments) return [];
  const segs = this.meeting.segments
    .filter(s => s.speaker === spk)
    .filter(s => (s.text || '').trim().length >= 5)  // 過濾過短填充詞
    .filter(s => !/^(嗯+|對+|喔+|啊+|是+|好+)[\s。、,，.]*$/.test(s.text.trim()));
  // 依文字長度排序取前 3，再依時間先後排序顯示
  return segs
    .slice()
    .sort((a, b) => (b.text?.length || 0) - (a.text?.length || 0))
    .slice(0, 3)
    .sort((a, b) => a.start - b.start);
}
```

#### 2.2 卡片 UI

每個 speaker 一張卡片：

```
┌───────────────────────────────────────────────────────┐
│ SPEAKER_00                          [□ 稍後再填]     │
│ ┌──────────────────────────────────────────────────┐ │
│ │ 姓名：[___________________________________]      │ │
│ └──────────────────────────────────────────────────┘ │
│ 代表性語句：                                          │
│   ▶ [00:12] 我們今天先看內溪路案子的進度…(80字截斷)  │
│   ▶ [01:35] 這個部分我這邊會再確認，下週給大家…      │
│   ▶ [03:08] 我覺得我們應該要先把預算算清楚…         │
└───────────────────────────────────────────────────────┘
```

- ▶ 鈕點擊呼叫現有 `seekTo(seg.start)` 並 `audioEl.play()`。
- 文字截斷在 80 字，加 `text-ellipsis whitespace-nowrap overflow-hidden`。
- 「稍後再填」打勾：input 變 disabled、灰底、提示「將於儲存後略過此講者」。同時把 spk 加入 `skippedSpeakers` 陣列並寫入 `localStorage`。
- 沒有 segments（罕見邊界情形）：顯示「（無可顯示語句）」。

#### 2.3 儲存行為

維持現有 `saveSpeakerMapping()`：

1. PUT `/api/meetings/{id}/speakers` body `{mapping}`（被略過者送空字串）。
2. 寫入 `localStorage.skipped_speakers_${id}`。
3. 重新抓 meeting 資料（讓 stepper 重新計算階段）。
4. 顯示 toast「已儲存講者姓名」。

### 3. 空狀態與下一步 CTA

#### 3.1 上傳完成卡片（主控台頂部，stage 2）

`x-show="currentMeeting?.status === 'uploaded' && pipelineStatus !== 'running'"`：

```
┌────────────────────────────────────────────────────────┐
│ ✅ 上傳完成：meeting.m4a                              │
│ 下一步：執行 Pipeline 產生逐字稿                       │
│                                                        │
│              [ 開始處理這場會議 ]                       │
└────────────────────────────────────────────────────────┘
```

按鈕點擊：捲到 Pipeline 卡片並 focus「開始執行」按鈕。

#### 3.2 各分頁空狀態

| 分頁 | 條件 | 內容 |
|---|---|---|
| 逐字稿 | `!meeting.segments` | 「尚未產生逐字稿，請先回主控台執行 Pipeline」+ 主按鈕「回主控台」（切回主控台分頁） |
| 摘要 / 待辦 / 決議 / 風險 | 對應檔案不存在或字串為空 | 「尚未產生分析結果，請先執行 AI 分析」+ 主按鈕「回主控台」 |

實作：取代現有 `「請先執行 Pipeline 並進行 AI 分析」` 文字（line 721 等），改成卡片型的 empty state。

#### 3.3 Pipeline 完成提示

Pipeline `done` 後，講者卡片頂部加一行：「Pipeline 完成！請校正以下講者姓名 ↓」。

### 4. Pipeline 完成自動捲動

修改 `pollPipelineStatus`（或現有的 status 切換點），當 `pipelineStatus` 由 `running` 變為 `done`：

```js
await this.loadMeetingData();
await this.$nextTick();
const el = document.getElementById('speaker-mapping-section');
if (el) {
  el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  el.classList.add('ring-2', 'ring-brand-400', 'animate-pulse');
  setTimeout(() => el.classList.remove('ring-2', 'ring-brand-400', 'animate-pulse'), 1500);
}
```

替既有講者區外層 `<div>` 加 `id="speaker-mapping-section"`。

## 改動清單

| 檔案 | 改動 |
|---|---|
| `web/index.html` | 加頂部 Stepper bar（HTML + Alpine state `currentStage`、`hasSummary`、`skippedSpeakers`）；改寫講者區 HTML + 加 `speakerSamples(spk)` method；加上傳完成 CTA 卡片；改空狀態文案為卡片；加 Pipeline-done 自動捲動 |
| `web/server.py` | 無改動（現有 API 足夠） |

預計改動規模：~250 行 HTML + ~80 行 JS，全部集中在 `index.html`。

## 驗收標準（對齊 task.md）

### 流程引導

- [ ] 使用者上傳音檔後，不需要猜測下一步：主控台頂端有明顯「開始處理這場會議」按鈕。
- [ ] 新會議 `status === 'uploaded'` 時，頁面上唯一明顯的主按鈕是 Pipeline 觸發。
- [ ] Stepper bar 在所有分頁可見，目前階段標示明顯。
- [ ] 逐字稿/摘要等分頁在無資料時顯示卡片提示，不再是空白頁或無上下文文字。

### 講者校正

- [ ] 使用者可根據語句片段判斷 speaker 身分（每位至少 3 句、附時間戳）。
- [ ] 點擊 ▶ 可跳到該語句並播放音訊。
- [ ] 可標記「稍後再填」，stepper 不會卡住。
- [ ] 儲存後 stepper 自動推進到 stage 4（AI 分析）。

## 測試計畫

人工驗證（這是純前端 UX 改動，沒有 unit test 基礎建設）：

1. 全新空狀態：開啟頁面沒有會議 → stepper 隱藏。
2. 上傳一個音檔 → 主控台出現上傳完成 CTA、stepper 在 stage 2。
3. 點「開始處理這場會議」→ 捲到 Pipeline 卡片，「開始執行」按鈕 focus。
4. Pipeline 跑完 → 自動捲到講者卡片並有 1.5 秒脈動。Stepper 切到 stage 3。
5. 看到至少 3 句代表性語句，每位 speaker 文字長度合理且非「嗯/對」等填充。
6. 點 ▶ → 音訊跳到該段並播放。
7. 把所有 speaker 填名儲存 → stepper 切到 stage 4。
8. 點稍後再填 → 該講者不卡住 stepper。
9. 切到逐字稿分頁但 segments 尚未產生（找一個 uploaded 會議）→ 看到卡片型 empty state。
10. AI 分析完成後 → stepper 切到 stage 5。

## Follow-up（不在本次範圍，建議下一輪）

- 講者改名後，重新跑 AI 分析（或字串替換現有摘要/待辦/決議/風險中的 SPEAKER_xx）。
- 「不確定」狀態獨立於「稍後再填」，並提示 AI 在分析時也標示不確定。
- Stepper 點擊跨分頁時的捲動目標更精準（例如點 stage 4 直接 focus AI 分析按鈕）。
