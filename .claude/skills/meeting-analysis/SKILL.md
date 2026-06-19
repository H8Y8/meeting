---
name: meeting-analysis
description: Analyze a structured meeting transcript JSON and produce summary, action items, decisions, and risks in Traditional Chinese.
---

When invoked:

1. Read `data/intermediate/meeting.json`
2. Follow the rules in `prompts/meeting_analysis_prompt.md` strictly
3. Produce:
   - `data/output/meeting_summary.md`
   - `data/output/meeting_todos.json`
   - `data/output/meeting_decisions.json`
   - `data/output/meeting_risks.json`
4. Be conservative about assigning owners and deadlines
5. If `assign_confidence == "LOW_CONFIDENCE"`, do not use as primary source
6. Never fabricate speaker names for unmapped `SPEAKER_XX`
