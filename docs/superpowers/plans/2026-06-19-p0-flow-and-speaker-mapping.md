# P0 Flow Guidance + Speaker Mapping Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement P0 of `task.md` — a top sticky 5-stage stepper, a post-upload CTA, representative-utterance speaker mapping with playback + skip, cards for empty states, and Pipeline-done auto-scroll, all in `web/index.html`.

**Architecture:** All changes confined to `web/index.html` (Alpine.js v3 SPA). New computed state (`currentStage`, `hasSummary`, `skippedSpeakers`) plus one helper method (`speakerSamples()`) drive both the stepper and the speaker UI. Backend (`web/server.py`) untouched — existing `/api/meetings/{id}/data/meeting` and `/api/meetings/{id}/speakers` are sufficient.

**Tech Stack:** Alpine.js 3, Tailwind (CDN), FastAPI (read-only consumer here).

**Reference spec:** `docs/superpowers/specs/2026-06-19-p0-flow-and-speaker-mapping-design.md` — source of truth. If anything in this plan contradicts the spec, follow the spec.

## Global Constraints

- All UI text in Traditional Chinese (zh-TW), matching the existing app voice.
- No new external dependencies. Tailwind utility classes only; no new CSS files.
- All state lives on the `app()` Alpine root in `web/index.html` (one root component already exists).
- Backend (`web/server.py`) MUST NOT be modified in this plan. Use existing endpoints only:
  - `GET /api/meetings/{id}/data/meeting`
  - `GET /api/meetings/{id}/speakers`
  - `PUT /api/meetings/{id}/speakers`
  - `GET /api/meetings/{id}/data/summary`
- Verification is manual via dev server (no JS test framework). Each task ends with a concrete observable check.
- Frequent commits: one commit per task.
- Persist `skippedSpeakers` to `localStorage` with key `skipped_speakers_${meetingId}`.
- Audio playback must reuse the existing `seekTo(seconds)` method (Alpine root) and the existing `<audio x-ref="audioPlayer">` element — do NOT create a second player.

## File Structure

| File | Responsibility |
|---|---|
| `web/index.html` | All UI + Alpine state for stepper, CTA, enhanced speaker UI, empty-state cards, pipeline-done auto-scroll |
| `web/server.py` | Unchanged |
| `docs/superpowers/specs/2026-06-19-p0-flow-and-speaker-mapping-design.md` | Source spec (read only) |

Approximate growth: `web/index.html` grows by ~330 lines (1525 → ~1855).

## Running the dev server (used in every task's verification)

```bash
cd /Users/ethan/code/meeting
python web/server.py
# open http://localhost:8000
```

Stop with Ctrl-C. If port 8000 is busy, set `PORT=8001` env var (server reads it).

You can reuse an `uploaded` meeting or a `done` meeting from prior runs to exercise the various stages without re-uploading audio.

---

## Task 1: State plumbing — `currentStage`, `hasSummary`, `skippedSpeakers`, `speakerSamples()`

**Files:**
- Modify: `web/index.html` (state block ~line 968-1000 and `loadMeetings`/`loadSpeakers`/`loadSummary` flow)

**Interfaces:**
- Produces (consumed by Tasks 2–6):
  - `this.currentStage` (getter) → integer 0–5
  - `this.STAGE_LABELS` → `['上傳音檔','執行 Pipeline','校正講者','AI 分析','查看結果']`
  - `this.hasSummary` → boolean, set true when `/data/summary` returns a non-empty string
  - `this.skippedSpeakers` → `string[]` of SPEAKER ids the user chose to skip; mirrored to `localStorage[skipped_speakers_${currentMeetingId}]`
  - `this.speakerSamples(spk)` → `Array<{start:number, text:string}>` length 0–3, sorted by start time
  - `this.toggleSkipSpeaker(spk)` → toggles spk in `skippedSpeakers` and persists to localStorage

- [ ] **Step 1: Add state fields**

  In `web/index.html`, the Alpine state block starts at `function app() { return { ... }` (around line 966). Find the existing line:
  ```js
      speakerSaveMsg: '',
  ```
  Immediately AFTER that line, add:
  ```js
      // P0 stepper + speaker mapping state
      STAGE_LABELS: ['上傳音檔', '執行 Pipeline', '校正講者', 'AI 分析', '查看結果'],
      hasSummary: false,
      skippedSpeakers: [],
  ```

- [ ] **Step 2: Add `currentStage` getter**

  Still inside the `return { ... }` block, add the getter just BEFORE the `tabs:` array (around line 969). Insert this property:
  ```js
      get currentStage() {
        if (!this.currentMeetingId) return 0;
        const status = this.currentMeeting?.status;
        if (status === 'uploaded') return 2;
        if (status === 'processing' || this.pipelineStatus === 'running') return 2;
        if (status === 'error') return 2;
        if (status !== 'done') return 0;
        if (!this.speakerMapping) return 3;
        const detected = this.detectedSpeakers || [];
        const unfilled = detected.some(spk =>
          (this.speakerMapping[spk] || '').trim() === ''
          && !this.skippedSpeakers.includes(spk)
        );
        if (unfilled) return 3;
        if (!this.hasSummary) return 4;
        return 5;
      },
  ```

  Note: `currentMeeting` already exists as a getter at line ~1461. Do not redefine it.

- [ ] **Step 3: Add `speakerSamples(spk)` method**

  Find the existing `loadSpeakers()` method (around line 1296). Immediately BEFORE it, add:
  ```js
      speakerSamples(spk) {
        const segs = this.meeting?.segments;
        if (!Array.isArray(segs)) return [];
        const filler = /^(嗯+|對+|喔+|啊+|是+|好+|對阿+|對啊+|嗯嗯+)[\s。、,，.！!？?]*$/;
        return segs
          .filter(s => s.speaker === spk)
          .filter(s => (s.text || '').trim().length >= 5)
          .filter(s => !filler.test((s.text || '').trim()))
          .slice()
          .sort((a, b) => (b.text?.length || 0) - (a.text?.length || 0))
          .slice(0, 3)
          .sort((a, b) => a.start - b.start);
      },
  ```

- [ ] **Step 4: Add `toggleSkipSpeaker(spk)` method**

  Immediately after `speakerSamples`, add:
  ```js
      toggleSkipSpeaker(spk) {
        const i = this.skippedSpeakers.indexOf(spk);
        if (i >= 0) this.skippedSpeakers.splice(i, 1);
        else this.skippedSpeakers.push(spk);
        if (this.currentMeetingId) {
          localStorage.setItem(
            `skipped_speakers_${this.currentMeetingId}`,
            JSON.stringify(this.skippedSpeakers)
          );
        }
      },
  ```

- [ ] **Step 5: Load `skippedSpeakers` from localStorage when meeting changes**

  Find `loadSpeakers()` (around line 1296). At the top of the method, BEFORE the `try` block, add:
  ```js
        // Load skipped-speakers from localStorage for this meeting
        try {
          const raw = localStorage.getItem(`skipped_speakers_${this.currentMeetingId}`);
          this.skippedSpeakers = raw ? JSON.parse(raw) : [];
        } catch (_) {
          this.skippedSpeakers = [];
        }
  ```

- [ ] **Step 6: Set `hasSummary` when results load**

  Find `async loadResults()` at line ~1441. After the existing line:
  ```js
        this.summaryHtml = marked.parse(sumRes.content || '');
  ```
  Add:
  ```js
        this.hasSummary = !!(sumRes && typeof sumRes.content === 'string' && sumRes.content.trim().length > 0);
  ```

  Also reset to `false` when results are cleared. Find line ~1132:
  ```js
          else { this.meeting = {}; this.summaryHtml = ''; this.todos = []; this.decisions = []; this.risks = []; }
  ```
  Replace with:
  ```js
          else { this.meeting = {}; this.summaryHtml = ''; this.hasSummary = false; this.todos = []; this.decisions = []; this.risks = []; }
  ```

- [ ] **Step 7: Manual verification**

  1. Start dev server: `python web/server.py`.
  2. Open `http://localhost:8000`, open browser console.
  3. With no meeting selected: run `Alpine.$data(document.body).currentStage` in console → expect `0`.
  4. Select an `uploaded` meeting (or upload one) → `currentStage` → expect `2`.
  5. Select a `done` meeting → `currentStage` → expect `3`, `4`, or `5` depending on speaker fill / summary presence.
  6. With a `done` meeting selected, run `Alpine.$data(document.body).speakerSamples('SPEAKER_00')` → expect array of up to 3 objects each with `start` and `text`.
  7. Run `Alpine.$data(document.body).toggleSkipSpeaker('SPEAKER_00')` → confirm `skippedSpeakers` contains `'SPEAKER_00'` and `localStorage.getItem('skipped_speakers_<id>')` returns the JSON.

- [ ] **Step 8: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): add stepper + speaker-sample state plumbing"
  ```

---

## Task 2: Top sticky Stepper bar UI

**Files:**
- Modify: `web/index.html` (insert after closing `</header>`, around line 192)

**Interfaces:**
- Consumes from Task 1: `currentStage`, `STAGE_LABELS`, `currentMeetingId`, `switchTab(id)`.
- Produces: a DOM element with id `flow-stepper` (used by tests / no other tasks consume it programmatically).

- [ ] **Step 1: Locate insertion point**

  Find the closing `</header>` tag (around line 192 — search for `</header>`). Confirm the next significant element is `<main>` or a top-level `<nav>` / tab strip. The stepper goes between `</header>` and the tab strip.

- [ ] **Step 2: Insert the stepper component**

  Immediately after `</header>` add:
  ```html
    <!-- P0: Flow Stepper -->
    <div
      id="flow-stepper"
      x-show="currentMeetingId"
      class="sticky top-[57px] z-40 bg-white/95 backdrop-blur border-b border-slate-200"
    >
      <div class="max-w-7xl mx-auto px-4 sm:px-6 py-3">
        <!-- Desktop: 5 circles in a row -->
        <ol class="hidden sm:flex items-center justify-between gap-2" aria-label="會議流程進度">
          <template x-for="(label, i) in STAGE_LABELS" :key="i">
            <li class="flex items-center flex-1 min-w-0">
              <button
                type="button"
                @click="
                  if (i + 1 > currentStage) return;
                  if (i + 1 === 1 || i + 1 === 2) switchTab('control');
                  else if (i + 1 === 3) { switchTab('control'); $nextTick(() => document.getElementById('speaker-mapping-section')?.scrollIntoView({behavior:'smooth', block:'start'})); }
                  else if (i + 1 === 4) switchTab('control');
                  else if (i + 1 === 5) switchTab('summary');
                "
                :disabled="i + 1 > currentStage"
                :class="{
                  'cursor-pointer': i + 1 <= currentStage,
                  'cursor-not-allowed opacity-60': i + 1 > currentStage,
                }"
                class="flex items-center gap-2 min-w-0"
                :aria-current="i + 1 === currentStage ? 'step' : false"
              >
                <span
                  class="w-7 h-7 rounded-full flex items-center justify-center text-xs font-bold flex-shrink-0 transition-all"
                  :class="{
                    'bg-emerald-500 text-white': i + 1 < currentStage,
                    'bg-brand-600 text-white ring-4 ring-brand-100 animate-pulse': i + 1 === currentStage,
                    'bg-slate-100 text-slate-400': i + 1 > currentStage,
                  }"
                >
                  <svg x-show="i + 1 < currentStage" class="w-4 h-4" fill="none" stroke="currentColor" stroke-width="3" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"/></svg>
                  <span x-show="i + 1 >= currentStage" x-text="i + 1"></span>
                </span>
                <span
                  class="text-xs truncate"
                  :class="{
                    'text-brand-700 font-semibold': i + 1 === currentStage,
                    'text-emerald-700': i + 1 < currentStage,
                    'text-slate-400': i + 1 > currentStage,
                  }"
                  x-text="label"
                ></span>
              </button>
              <span
                x-show="i < STAGE_LABELS.length - 1"
                class="flex-1 h-px mx-2"
                :class="i + 1 < currentStage ? 'bg-emerald-300' : 'bg-slate-200'"
              ></span>
            </li>
          </template>
        </ol>
        <!-- Mobile: single line + bar -->
        <div class="sm:hidden">
          <div class="flex items-center justify-between text-xs">
            <span class="font-semibold text-brand-700" x-text="`Step ${currentStage} of 5：${STAGE_LABELS[Math.max(0, currentStage - 1)] || ''}`"></span>
            <span class="text-slate-400" x-text="`${currentStage}/5`"></span>
          </div>
          <div class="mt-1.5 h-1 bg-slate-100 rounded-full overflow-hidden">
            <div
              class="h-full bg-brand-600 transition-all duration-300"
              :style="`width: ${(currentStage / 5) * 100}%`"
            ></div>
          </div>
        </div>
      </div>
    </div>
  ```

  Note: `top-[57px]` matches the existing header height. If the header height differs in practice (test at runtime), adjust the value. Do not exceed `z-40` — header is `z-50`.

- [ ] **Step 3: Manual verification**

  1. Reload `http://localhost:8000`.
  2. With no meeting → stepper hidden.
  3. Pick an `uploaded` meeting → stepper visible, stage 2 highlighted, stages 3–5 grey.
  4. Pick a `done` meeting with unfilled speaker mapping → stage 3 highlighted, 1–2 green ✓.
  5. Resize browser narrow (< 640px) → mobile bar appears instead of circles.
  6. Click stage 1 (green) on a done meeting → page stays on control tab (no scroll target needed).
  7. Click stage 5 on a meeting with summary → switches to summary tab.

- [ ] **Step 4: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): add top sticky 5-stage flow stepper"
  ```

---

## Task 3: Upload-complete CTA card

**Files:**
- Modify: `web/index.html` — insert at top of the control tab content, just inside `<div x-show="tab === 'control'">` block (around line 208–210)

**Interfaces:**
- Consumes from Task 1/existing: `currentMeeting`, `pipelineStatus`.
- Produces: nothing new; calls existing `startPipeline()` indirectly via scroll-to-button.

- [ ] **Step 1: Insert the CTA card**

  Find `<div x-show="tab === 'control'" x-transition>` (around line 208). Inside its inner container `<div class="max-w-3xl mx-auto space-y-6">`, as the FIRST child (before the existing `<div class="text-[11px] font-semibold ...">資料管理</div>` line), insert:
  ```html
          <!-- P0: Upload-complete CTA -->
          <div
            x-show="currentMeetingId && currentMeeting.status === 'uploaded' && pipelineStatus !== 'running'"
            class="bg-emerald-50 border border-emerald-200 rounded-xl p-5"
          >
            <div class="flex items-start gap-3">
              <div class="w-9 h-9 rounded-full bg-emerald-500 text-white flex items-center justify-center flex-shrink-0">
                <svg class="w-5 h-5" fill="none" stroke="currentColor" stroke-width="3" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7"/></svg>
              </div>
              <div class="flex-1 min-w-0">
                <div class="text-sm font-semibold text-emerald-900">
                  上傳完成：<span x-text="currentMeeting.audio_file || ''"></span>
                </div>
                <div class="text-xs text-emerald-700 mt-1">下一步：執行 Pipeline 產生逐字稿</div>
                <button
                  type="button"
                  @click="
                    const el = document.getElementById('pipeline-start-btn');
                    if (el) { el.scrollIntoView({behavior:'smooth', block:'center'}); setTimeout(() => el.focus(), 400); }
                  "
                  class="mt-3 px-4 py-2 bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
                >開始處理這場會議</button>
              </div>
            </div>
          </div>
  ```

- [ ] **Step 2: Tag the Pipeline start button**

  Find the existing "開始執行" button (around line 300–303 — search for `>開始執行</button>`). Add `id="pipeline-start-btn"` to that button:

  Replace:
  ```html
              @click="startPipeline()"
              :disabled="pipelineStatus === 'running'"
              class="px-5 py-2.5 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
            >開始執行</button>
  ```
  With:
  ```html
              id="pipeline-start-btn"
              @click="startPipeline()"
              :disabled="pipelineStatus === 'running'"
              class="px-5 py-2.5 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
            >開始執行</button>
  ```

- [ ] **Step 3: Manual verification**

  1. Reload, pick an `uploaded` meeting.
  2. Verify the green CTA card appears at the top of the control tab with the file name.
  3. Click「開始處理這場會議」→ page smoothly scrolls so the Pipeline 開始執行 button is centered and focused.
  4. Click 開始執行 → Pipeline starts, CTA card disappears (because `pipelineStatus === 'running'`).
  5. Pick a `done` meeting → CTA card not shown.

- [ ] **Step 4: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): add upload-complete next-step CTA card"
  ```

---

## Task 4: Speaker mapping — representative utterances + play + skip

**Files:**
- Modify: `web/index.html` lines ~393-426 (current speaker mapping section)

**Interfaces:**
- Consumes from Task 1: `speakerSamples(spk)`, `skippedSpeakers`, `toggleSkipSpeaker(spk)`.
- Consumes from existing: `seekTo(t)`, `formatTime(t)` (verify exists — search file).
- Produces: an element with id `speaker-mapping-section` (used by Task 6 for scroll target).

- [ ] **Step 1: Verify `formatTime` exists**

  Search for `formatTime(` in `web/index.html`. It should exist (used by the audio player). If not, add this method near `seekTo`:
  ```js
      formatTime(t) {
        if (!Number.isFinite(t)) return '00:00';
        const m = Math.floor(t / 60);
        const s = Math.floor(t % 60);
        return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
      },
  ```

- [ ] **Step 2: Replace speaker mapping section**

  Find the current section (around line 393):
  ```html
          <!-- Speaker Mapping (after pipeline done) -->
          <div x-show="currentMeetingId && currentMeeting.status === 'done'" class="bg-white rounded-xl border border-slate-200 p-6">
            <div class="flex items-center justify-between mb-4">
              <h2 class="text-sm font-semibold text-slate-800">講者名稱設定</h2>
              <button
                @click="loadSpeakers()"
                class="text-xs text-brand-600 hover:text-brand-800 cursor-pointer"
              >重新載入</button>
            </div>
            <div x-show="!speakerMapping" class="text-sm text-slate-400 text-center py-4">請先執行 Pipeline</div>
            <div x-show="speakerMapping" class="space-y-3">
              <template x-for="spk in detectedSpeakers" :key="spk">
                <div class="flex items-center gap-3">
                  <span class="w-28 text-xs font-mono text-slate-500 flex-shrink-0" x-text="spk"></span>
                  <svg class="w-4 h-4 text-slate-300 flex-shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M17 8l4 4m0 0l-4 4m4-4H3"/></svg>
                  <input
                    type="text"
                    :value="speakerMapping[spk] || ''"
                    @input="speakerMapping[spk] = $event.target.value"
                    class="flex-1 px-3 py-1.5 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-brand-500"
                    placeholder="輸入真實姓名"
                  >
                </div>
              </template>
              <div class="flex gap-3 pt-3">
                <button
                  @click="saveSpeakers()"
                  class="px-4 py-2 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
                >儲存</button>
                <span x-show="speakerSaveMsg" class="text-xs text-emerald-600 self-center" x-text="speakerSaveMsg"></span>
              </div>
            </div>
          </div>
  ```

  Replace with:
  ```html
          <!-- Speaker Mapping (after pipeline done) -->
          <div
            id="speaker-mapping-section"
            x-show="currentMeetingId && currentMeeting.status === 'done'"
            class="bg-white rounded-xl border border-slate-200 p-6 transition-all"
          >
            <div class="flex items-center justify-between mb-1">
              <h2 class="text-sm font-semibold text-slate-800">講者名稱設定</h2>
              <button
                @click="loadSpeakers()"
                class="text-xs text-brand-600 hover:text-brand-800 cursor-pointer"
              >重新載入</button>
            </div>
            <p
              x-show="currentStage === 3"
              class="text-xs text-brand-700 mb-4"
            >Pipeline 完成！請校正以下講者姓名 ↓</p>
            <p x-show="currentStage !== 3" class="mb-4"></p>

            <div x-show="!speakerMapping" class="text-sm text-slate-400 text-center py-4">請先執行 Pipeline</div>

            <div x-show="speakerMapping" class="space-y-4">
              <template x-for="spk in detectedSpeakers" :key="spk">
                <div class="border border-slate-200 rounded-lg p-4 bg-slate-50/40">
                  <div class="flex items-center justify-between mb-3 gap-3">
                    <span class="text-xs font-mono font-semibold text-slate-700" x-text="spk"></span>
                    <label class="flex items-center gap-1.5 text-xs text-slate-500 cursor-pointer select-none">
                      <input
                        type="checkbox"
                        :checked="skippedSpeakers.includes(spk)"
                        @change="toggleSkipSpeaker(spk)"
                        class="rounded border-slate-300 text-brand-600 focus:ring-brand-500"
                      >
                      稍後再填
                    </label>
                  </div>
                  <div class="flex items-center gap-2 mb-3">
                    <span class="text-xs text-slate-500 w-12 flex-shrink-0">姓名</span>
                    <input
                      type="text"
                      :value="speakerMapping[spk] || ''"
                      @input="speakerMapping[spk] = $event.target.value"
                      :disabled="skippedSpeakers.includes(spk)"
                      class="flex-1 px-3 py-1.5 border border-slate-300 rounded-lg text-sm focus:outline-none focus:ring-2 focus:ring-brand-500 disabled:bg-slate-100 disabled:text-slate-400"
                      placeholder="輸入真實姓名"
                    >
                  </div>
                  <div class="text-xs text-slate-500 mb-1">代表性語句</div>
                  <div class="space-y-1.5">
                    <template x-for="seg in speakerSamples(spk)" :key="seg.start">
                      <div class="flex items-start gap-2 text-xs">
                        <button
                          type="button"
                          @click="seekTo(seg.start); $refs.audioPlayer?.play?.()"
                          class="flex items-center gap-1 text-brand-600 hover:text-brand-800 font-mono flex-shrink-0 cursor-pointer"
                          :aria-label="'播放 ' + formatTime(seg.start) + ' 的語句'"
                        >
                          <svg class="w-3.5 h-3.5" fill="currentColor" viewBox="0 0 24 24"><path d="M8 5v14l11-7z"/></svg>
                          <span x-text="'[' + formatTime(seg.start) + ']'"></span>
                        </button>
                        <span
                          class="text-slate-700 line-clamp-1"
                          x-text="(seg.text || '').length > 80 ? (seg.text.slice(0, 80) + '…') : seg.text"
                        ></span>
                      </div>
                    </template>
                    <div
                      x-show="speakerSamples(spk).length === 0"
                      class="text-xs text-slate-400 italic"
                    >（無可顯示語句）</div>
                  </div>
                </div>
              </template>

              <div class="flex gap-3 pt-1">
                <button
                  @click="saveSpeakers()"
                  class="px-4 py-2 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
                >儲存</button>
                <span x-show="speakerSaveMsg" class="text-xs text-emerald-600 self-center" x-text="speakerSaveMsg"></span>
              </div>
            </div>
          </div>
  ```

- [ ] **Step 3: Extend `saveSpeakers()` to refresh state**

  Find `saveSpeakers()` (around line 1307). Replace its body with:
  ```js
      async saveSpeakers() {
        if (!this.currentMeetingId) return;
        await fetch(`/api/meetings/${this.currentMeetingId}/speakers`, {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ mapping: this.speakerMapping }),
        });
        localStorage.setItem(
          `skipped_speakers_${this.currentMeetingId}`,
          JSON.stringify(this.skippedSpeakers)
        );
        this.speakerSaveMsg = '已儲存';
        setTimeout(() => { this.speakerSaveMsg = ''; }, 2000);
      },
  ```

  (No change in network call; we just persist `skippedSpeakers` and reuse existing `saveMsg`. The stepper picks up the new state reactively via `currentStage`.)

- [ ] **Step 4: Manual verification**

  1. Reload, pick a `done` meeting with multiple speakers.
  2. Each speaker shows a card with: id, 「稍後再填」 checkbox, 姓名 input, 代表性語句 list with ▶ button.
  3. Up to 3 utterances per speaker, longest first (visually verify they are not just「嗯」「對」filler).
  4. Click ▶ on a sample → audio jumps to that timestamp and plays.
  5. Tick 稍後再填 for one speaker → input becomes disabled and greyed. `localStorage.getItem('skipped_speakers_<id>')` contains the id.
  6. Fill all non-skipped speakers' names, click 儲存 → 「已儲存」 toast appears for 2s; stepper transitions from stage 3 → stage 4 (assuming summary not yet generated).

- [ ] **Step 5: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): speaker mapping with sample utterances + skip"
  ```

---

## Task 5: Empty-state cards for content tabs

**Files:**
- Modify: `web/index.html` — content of `<div x-show="tab === 'transcript'">`, `'summary'`, `'todos'`, `'decisions'`, `'risks'` tabs.

**Interfaces:**
- Consumes from existing: `switchTab(id)`, `meeting.segments`, `summaryHtml`, `todos`, `decisions`, `risks`, `hasSummary` (from Task 1).
- Produces: nothing.

- [ ] **Step 1: Define a small empty-state block to reuse**

  We'll just inline a card 5 times rather than create a component (Alpine has no first-class component primitive in this file). The card markup:
  ```html
            <div class="bg-white rounded-xl border border-slate-200 p-8 text-center">
              <div class="w-12 h-12 mx-auto mb-3 rounded-full bg-slate-100 flex items-center justify-center">
                <svg class="w-6 h-6 text-slate-400" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2"/></svg>
              </div>
              <div class="text-sm text-slate-700 font-semibold mb-1">{{TITLE}}</div>
              <p class="text-xs text-slate-500 mb-4">{{HINT}}</p>
              <button
                @click="switchTab('control')"
                class="px-4 py-2 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
              >回主控台</button>
            </div>
  ```
  This is a template — you substitute `{{TITLE}}` and `{{HINT}}` per usage below.

- [ ] **Step 2: Transcript tab empty state**

  Find the transcript tab content. Search for `tab === 'transcript'` (around line 613). Inside that tab, find the existing "尚未處理" / 空狀態 block (there is likely text like 「請先執行 Pipeline」 around line 720). Replace it with:
  ```html
            <div x-show="!meeting.segments || meeting.segments.length === 0">
              <div class="bg-white rounded-xl border border-slate-200 p-8 text-center">
                <div class="w-12 h-12 mx-auto mb-3 rounded-full bg-slate-100 flex items-center justify-center">
                  <svg class="w-6 h-6 text-slate-400" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2"/></svg>
                </div>
                <div class="text-sm text-slate-700 font-semibold mb-1">尚未產生逐字稿</div>
                <p class="text-xs text-slate-500 mb-4">請先回主控台執行 Pipeline</p>
                <button
                  @click="switchTab('control')"
                  class="px-4 py-2 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
                >回主控台</button>
              </div>
            </div>
  ```

  Wrap the existing transcript list block (the one that renders segments) in `<div x-show="meeting.segments && meeting.segments.length > 0">...</div>` so the two states are mutually exclusive.

- [ ] **Step 3: Summary tab empty state**

  Find `tab === 'summary'`. Locate the summary content render. Add an empty card before it:
  ```html
            <div x-show="!hasSummary">
              <div class="bg-white rounded-xl border border-slate-200 p-8 text-center">
                <div class="w-12 h-12 mx-auto mb-3 rounded-full bg-slate-100 flex items-center justify-center">
                  <svg class="w-6 h-6 text-slate-400" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
                </div>
                <div class="text-sm text-slate-700 font-semibold mb-1">尚未產生分析結果</div>
                <p class="text-xs text-slate-500 mb-4">請先回主控台執行 AI 分析</p>
                <button
                  @click="switchTab('control')"
                  class="px-4 py-2 bg-brand-700 hover:bg-brand-800 text-white text-sm font-semibold rounded-lg transition-colors cursor-pointer"
                >回主控台</button>
              </div>
            </div>
  ```
  Wrap the existing summary render in `<div x-show="hasSummary">...</div>`.

- [ ] **Step 4: Todos / Decisions / Risks empty states**

  For each of `tab === 'todos'`, `'decisions'`, `'risks'`: locate the rendered list. Add a card BEFORE the list:
  - Todos: condition `todos.length === 0`
  - Decisions: condition `decisions.length === 0`
  - Risks: condition `risks.length === 0`

  Use the same card template, with text:
  - Todos: title「尚未產生待辦事項」 hint「請先回主控台執行 AI 分析」
  - Decisions: title「尚未產生決議」 hint「請先回主控台執行 AI 分析」
  - Risks: title「尚未產生風險清單」 hint「請先回主控台執行 AI 分析」

  Wrap the existing list render in `<div x-show="<array>.length > 0">...</div>` for each.

- [ ] **Step 5: Manual verification**

  1. Reload, pick an `uploaded` meeting (or one without segments).
  2. Switch to 逐字稿 tab → see the empty card with 「回主控台」 button. Click it → switches to control tab.
  3. Switch to 摘要 / 待辦 / 決議 / 風險 tabs → each shows its empty card if data not yet present.
  4. Pick a meeting with full data → none of the empty cards show.

- [ ] **Step 6: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): card-style empty states for content tabs"
  ```

---

## Task 6: Pipeline-done auto-scroll + highlight

**Files:**
- Modify: `web/index.html` — inside `pollPipeline()` method (around line 1419) where the `done` branch is handled (around line 1424).

**Interfaces:**
- Consumes from Task 4: DOM id `speaker-mapping-section`.
- Consumes existing: `loadMeetings()` (refreshes status), `loadSpeakers()` (loads detected speakers + mapping).

- [ ] **Step 1: Locate the done branch in `pollPipeline`**

  Open `web/index.html` at line ~1419 (`async pollPipeline()`). Inside, around line 1424 you'll see:
  ```js
        if (data.status === 'done') {
          ...
          await this.loadMeetings();
          ...
        }
  ```

- [ ] **Step 2: Add scroll-and-highlight after results reload**

  In the `done` branch, AFTER `await this.loadMeetings()` and AFTER the existing `await this.loadSpeakers()` (line ~1503), append:
  ```js
          // P0: refresh meeting.json + results so segments and summary state are available
          await this.loadResults();
          await this.$nextTick();
          const el = document.getElementById('speaker-mapping-section');
          if (el) {
            el.scrollIntoView({ behavior: 'smooth', block: 'start' });
            el.classList.add('ring-2', 'ring-brand-400', 'animate-pulse');
            setTimeout(() => {
              el.classList.remove('ring-2', 'ring-brand-400', 'animate-pulse');
            }, 1500);
          }
  ```

  `loadResults()` is the existing method at line ~1441 that fetches `meeting.json`, summary, todos, decisions, and risks in parallel. If `loadResults` is already called elsewhere in the done branch, do not call it twice — only keep the `$nextTick` + scroll/highlight block.

- [ ] **Step 3: Manual verification**

  1. Reload, pick an `uploaded` meeting.
  2. Click 開始執行 Pipeline. Scroll up to header so the speaker section is off-screen.
  3. Wait for Pipeline to complete (or use a small audio for quick test).
  4. Verify: page auto-scrolls so the speaker mapping section is at top of viewport, AND it pulses with a brand-colored ring for ~1.5 seconds before settling.
  5. Verify stepper transitions from stage 2 → stage 3.

- [ ] **Step 4: Commit**

  ```bash
  git add web/index.html
  git commit -m "feat(web): auto-scroll + highlight speaker section on pipeline done"
  ```

---

## Final integration verification

After all 6 tasks are merged, run through the acceptance checklist from the spec end-to-end with a fresh upload:

- [ ] Start dev server. Upload a new audio file → stepper appears at stage 2, CTA card visible, 「開始處理這場會議」 prominent.
- [ ] Click CTA → scrolls to Pipeline button, focused.
- [ ] Run Pipeline → on completion, auto-scrolls + pulses speaker section; stepper at stage 3.
- [ ] Speaker cards each show up to 3 representative utterances with ▶. Click ▶ → audio jumps and plays.
- [ ] Tick 稍後再填 → input disables; stepper does not block on it.
- [ ] Fill remaining names → 儲存 → stepper at stage 4.
- [ ] Trigger AI 分析 → on completion, stepper at stage 5.
- [ ] Switch to 摘要 / 待辦 / 決議 / 風險 tabs → all show content (no empty cards).
- [ ] Switch to a fresh uploaded meeting → 逐字稿/摘要/etc. tabs show empty cards with 「回主控台」 button that works.

If all 9 boxes tick, the plan delivers everything in the spec's 驗收標準.

## Spec coverage check

| Spec requirement | Task |
|---|---|
| Sticky top 5-stage stepper, visible across tabs | Task 2 |
| Stepper stage logic from meeting status / mapping / summary | Task 1 + Task 2 |
| Mobile single-line stepper | Task 2 |
| Upload-complete CTA card with audio file name | Task 3 |
| 「開始處理這場會議」 scrolls + focuses Pipeline button | Task 3 |
| Empty-state cards for 逐字稿/摘要/待辦/決議/風險 | Task 5 |
| Speaker mapping shows 3 longest representative utterances per speaker | Task 1 + Task 4 |
| Filler-word filtering | Task 1 |
| ▶ button calls `seekTo()` to play sample | Task 4 |
| 「稍後再填」 checkbox + localStorage persistence | Task 1 + Task 4 |
| Stepper doesn't block on skipped speakers | Task 1 |
| Pipeline-done auto-scroll + 1.5s ring pulse | Task 6 |
| `id="speaker-mapping-section"` anchor | Task 4 |
| No backend changes | All tasks |
| 「Pipeline 完成！請校正以下講者姓名 ↓」 hint above speaker cards | Task 4 |

All spec items covered.
