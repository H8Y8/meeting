# OpenAI vs Qwen for Mandarin Meeting Analysis — Research Brief

**Date:** 2026-06-24
**Context:** Evaluating whether switching to OpenAI models would improve analysis quality for a production Mandarin (繁體中文) meeting analysis service. The workload: 60K-char mixed-speaker transcripts → structured Markdown summary + 3 JSON arrays (todos, decisions, risks).

---

## 1. OpenAI Model Candidates (mid-2026)

Three models are worth considering. Two others are explicitly excluded: **GPT-4o** (128K context ceiling — too tight for 60K-char transcripts with overhead), and **o1/o1-mini** (superseded and expensive).

### GPT-4.1
| Attribute | Value |
|---|---|
| Context window | 1,047,576 tokens (~1M) |
| Max output | 32,768 tokens |
| Input price | $2.00 / 1M tokens |
| Output price | $8.00 / 1M tokens |
| Cached input | $0.50 / 1M tokens |
| Structured Outputs | Supported (strict JSON schema mode) |
| Knowledge cutoff | June 2024 |

OpenAI bills GPT-4.1 as the "smartest non-reasoning model" and trained it explicitly to attend reliably to content across the full 1M context. It surpasses GPT-4o on long-context needle-in-a-haystack tasks and instruction-following benchmarks. The 1M-token window completely eliminates context-length risk even for very long meetings or batched analysis.

### o3
| Attribute | Value |
|---|---|
| Context window | 200,000 tokens |
| Max output | 100,000 tokens |
| Input price | $2.00 / 1M tokens (listed) |
| Output price | $8.00 / 1M tokens (listed) |
| Hidden reasoning tokens | Billed as output at $8.00/M; typically 3,000–10,000 tokens/request |
| Effective per-request cost | 3–10x higher than base rates |
| Structured Outputs | Supported |

o3 is a reasoning model designed for multi-step problem solving (math, science, code). Its 200K context window is adequate for the workload, but hidden reasoning token billing makes it the most expensive option in practice. It is not meaningfully better than GPT-4.1 for structured extraction tasks that do not require deep reasoning chains.

### GPT-4.1 mini *(honorable mention)*
- $0.40 input / $1.60 output per 1M tokens
- Same 1M-token context window as GPT-4.1
- Suitable for high-volume / cost-sensitive deployments where some quality regression is acceptable
- Not recommended as the primary production model; useful as a fallback or batch-processing tier

**Excluded models:** GPT-5 / GPT-5.5 exist but are priced at $5–$30 input / $30–$180 output — unsuitable for per-meeting API calls at production scale without extreme cost justification.

---

## 2. Head-to-Head vs Current Qwen Setup

### Current Qwen3.5-397B-A17B via NVIDIA NIM
- **Price:** $0.39 / 1M input, $0.90 / 1M output (NVIDIA NIM hosted)
- **Context window:** 262,144 tokens
- **Architecture:** Hybrid MoE, 17B active parameters out of 397B total

### Where OpenAI (GPT-4.1) Would WIN

**Long-context fidelity and instruction adherence.** GPT-4.1 was specifically retrained for 1M-token reliable attention. At 60K chars (~30K tokens) the Qwen model is well within its 262K window but MoE models at inference time activate only ~17B parameters — GPT-4.1 may extract subtler signals (e.g., a risk mentioned once in segment 47 of 80) more reliably. OpenAI's internal benchmarks show GPT-4.1 significantly outperforming GPT-4o on long-context table/schema selection tasks.

**Structured output guarantee.** OpenAI's strict JSON Schema mode (not just `json_object` mode) enforces schema compliance at token-generation level using constrained decoding. This means `source_segment_idx` will always be an array, `confidence` will always be `"high"` or `"medium"`, etc. — with zero schema-breaking outputs. Qwen supports structured output via Alibaba Cloud Model Studio but NVIDIA NIM's hosted endpoint may not expose the same grammar-constrained generation.

**Instruction-following on edge cases.** GPT-4.1 is trained to be notably better at following complex, multi-part system prompts. The current prompt has 8+ formatting rules; GPT-4.1 is less likely to slip and wrap JSON in a markdown code block or emit `===TODOS===` twice.

### Where Qwen TIES OR WINS

**繁體中文 vocabulary coverage and token efficiency.** Qwen3.5 was trained on 36 trillion tokens across 119 languages with a 256K-token vocabulary, giving it finer-grained subword tokenization for CJK characters. A 60K-char Mandarin transcript may tokenize to ~25K tokens with Qwen vs ~30K tokens with GPT-4.1 (OpenAI uses cl100k_base, which is less CJK-efficient). This directly affects cost and effective context usage.

**Mandarin idiom and cultural register.** Qwen's training corpus is heavily weighted toward Chinese-language content, including Traditional Chinese. In practice, Qwen's 繁體中文 output reads more naturally for Taiwan-specific business registers (e.g., 釐清、推進、評估可行性). GPT-4.1 produces correct 繁中 but can default to Mainland simplified-style phrasing or overly formal constructions. For meeting summaries read by Taiwanese teams, this matters.

**Cost.** Qwen3.5-397B at NVIDIA NIM is $0.39/$0.90 per 1M tokens — roughly 5x cheaper on input and 9x cheaper on output than GPT-4.1. At scale this is significant.

**Hosting flexibility and data residency.** NVIDIA NIM can be self-hosted on on-prem GPU infrastructure, which is impossible with OpenAI's API. For enterprise customers with data-sovereignty requirements (e.g., financial services, government), this is non-negotiable.

---

## 3. Concrete Recommendation

**Recommended default for production: GPT-4.1**

Rationale:

- **JSON schema reliability eliminates a whole class of production bugs.** The current parser (`_parse_analysis_response`) already handles edge cases like stray markdown fences — this defensive code exists because models occasionally break format. GPT-4.1's strict structured output mode would remove this failure mode entirely in production.

- **The 1M-token context is real headroom, not marketing.** As meeting recordings grow longer or if the app introduces session-level context (e.g., multi-meeting summaries or glossary expansion), GPT-4.1 won't hit a wall. Qwen3.5's 262K window is adequate now but leaves less buffer.

- **繁中 quality is acceptable, not a dealbreaker.** GPT-4o benchmarks on Taiwan medical licensing exams show 98.14% accuracy in Chinese vs 98.48% in English — negligible gap. GPT-4.1 is an improvement over 4o. The register issue is real but addressable with prompt tuning (e.g., explicitly instructing the model to use Taiwan business register, avoid Mainland-specific terms).

**Estimated cost per meeting (GPT-4.1):**
- Input: 30,000 tokens × $2.00/1M = **$0.060**
- Output: 3,000 tokens × $8.00/1M = **$0.024**
- **Total: ~$0.084 / meeting**

**Comparison — current Qwen via NVIDIA NIM:**
- Input: ~25,000 tokens × $0.39/1M = **$0.0098**
- Output: 3,000 tokens × $0.90/1M = **$0.0027**
- **Total: ~$0.013 / meeting**

GPT-4.1 costs roughly **6.5x more per meeting** than the current Qwen setup. At 1,000 meetings/month this is $84 vs $13. At 100,000 meetings/month it's $8,400 vs $1,300. The cost difference is real but small in absolute terms at moderate scale; it only becomes significant at very high volume.

**Alternative:** Keep Qwen as the default and offer GPT-4.1 as a premium tier — a natural upsell for enterprise customers who want guaranteed JSON schema compliance and care less about cost.

---

## 4. Migration Path

The current code already uses an OpenAI-compatible `/v1/chat/completions` endpoint; adding OpenAI as a provider requires adding one entry to `PROVIDER_PRESETS` in `server.py` (setting `base_url` to `https://api.openai.com/v1` and `model` to `gpt-4.1`) and optionally switching the chat completions call to pass `response_format={"type": "json_schema", ...}` for the JSON sections — the latter being optional but strongly recommended for schema enforcement.

---

## 5. Risks and Unknowns

**Hidden reasoning cost with o3.** If the team later considers o3 for "deeper" analysis, the 3–10x reasoning token overhead is easy to underestimate. A meeting that appears to cost $0.10 can quietly cost $0.50–$1.00. Budget accordingly or set `max_completion_tokens` to cap reasoning. **For this workload, o3 is not recommended** — meeting extraction does not require deep multi-step reasoning, so paying the reasoning premium yields no quality benefit.

**OpenAI rate limits.** The free tier allows only 3 RPM on GPT-4.1. Tier 2 (after $50 spend) gives 5,000 RPM, which is sufficient. New accounts should pre-spend to reach Tier 2 before launch.

**Structured Outputs schema restrictions.** OpenAI's strict JSON schema mode does not support all JSON Schema features (e.g., `anyOf` with `null` for optional fields requires using `{"type": ["string", "null"]}`). The current prompt uses plain-text format descriptions rather than a JSON Schema object, so adopting strict mode requires translating the prompt's implicit schema into an explicit JSON Schema definition — a one-time effort of roughly 30–60 minutes.

**繁體中文 drift under fine-tuning or system-prompt changes.** GPT-4.1 may occasionally output simplified characters for low-frequency terms if the instruction emphasis weakens. The prompt already mandates `所有內容必須為繁體中文`, which is sufficient, but worth monitoring in production via automated simplified-character detection on outputs.

**No self-hosting option.** All OpenAI API calls leave the customer's infrastructure. For clients with strict data residency requirements, this is a blocker — Qwen on NVIDIA NIM (or self-hosted Ollama/vLLM) remains the only path.

---

*Research grounded in: OpenAI API docs (developers.openai.com), pricepertoken.com, Qwen3 technical report (arXiv 2505.09388), NVIDIA NIM model page, and academic benchmarks on Traditional Chinese LLM performance.*
