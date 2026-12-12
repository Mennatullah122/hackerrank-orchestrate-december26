# HackerRank Orchestrate · December 2026 — Campaign Allocation & Creative Review Agent

A hybrid **LLM + VLM + deterministic evidence/verification** agent for the *"Are the Campaigns Working?"* challenge. It retrieves strictly `as_of`-filtered campaign evidence from the SQLite databases, inspects visual/video ad creatives natively with multimodal vision (including native `VideoMetadata` segment clipping for trafficking-handoff video placements), applies two-stage structured LLM reasoning for request-specific rules, A/B comparisons, and creative edits, verifies every plan against hard business constraints, and grades every scored case with an independent 3-pillar evaluator.

---

## 1. Repository & Code Layout

```text
code/
├── main.py                      # CLI entry point: generates output.csv, traces/, usage_report.md
├── config.py                    # Paths, model defaults, pricing table, retry/concurrency config
├── requirements.txt             # Pinned Python dependencies
├── .env.example                 # Environment variable template (no secrets)
├── README.md                    # This guide
├── agent/
│   ├── orchestrator.py          # Two-stage LLM+VLM pipeline, handoff tie-break, verifier retry loop
│   ├── prompts.py               # Stage-1 rule extraction, side-by-side tie-break, Stage-2 synthesis prompts
│   ├── schemas.py               # Strict Pydantic output schemas & CSV serialization
│   ├── trace_logger.py          # Atomic per-case JSON trace writer & checkpoint resume
│   └── usage_tracker.py         # Multi-provider token, cached-token, and USD cost tracker
├── tools/
│   ├── data_store.py            # Read-only SQLite/CSV/brief loader enforcing strict as_of cutoffs
│   ├── metrics_engine.py        # Non-decisional metric engine, net-value/test math, creative facts
│   ├── media_inspector.py       # Relevance-gated Gemini VLM inspector + VideoMetadata clipping + cache
│   └── verifier.py              # Deterministic constraint & schema verifier (triggers self-correction)
├── cache/
│   └── media_index.json         # Persistent disk cache of visual/video creative descriptions
├── evaluation/
│   ├── main.py                  # Independent 3-pillar evaluator CLI
│   ├── checks.py                # Evidence, Reasoning, and Decision rubric checks + GT comparison
│   ├── evaluation.md            # Final 500-case per-case evaluation report
│   └── usage_report.md          # Final 500-case model call, token, and USD cost report
└── traces/                      # Scored per-case execution traces (500 JSON files + usage_log.jsonl)
```

---

## 2. Setup & Installation

**Prerequisites:** Python 3.11+ (tested on Python 3.12), an OpenAI API key (`OPENAI_API_KEY`) for structured reasoning, and a Google Gemini API key (`GEMINI_API_KEY`) for native multimodal image/video inspection.

From the repository root (the directory containing `dataset/` and `code/`):

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

# 2. Install pinned dependencies
pip install -r code/requirements.txt

# 3. Configure API keys (never commit .env)
cp code/.env.example .env
# Edit .env and set OPENAI_API_KEY and GEMINI_API_KEY
```

---

## 3. Reproducing `output.csv` and Evaluation Reports

### Reproduce `output.csv` (One Command)

Run from the repository root with the `dataset/` directory intact:

```bash
python code/main.py
```

This runs all **500 scored requests** from `dataset/marketing_requests.csv` (using `--workers 6` by default, `gpt-4.1-mini` for reasoning, and `gemini-3.5-flash-lite` for native multimodal inspection) and writes:

- `output.csv` at the repository root (UTF-8, LF line endings, compact single-line JSON arrays, exact header and case order)
- `code/traces/case_*.json` (per-case structured agent traces and checkpoint state)
- `code/evaluation/usage_report.md` (full-run API calls, input/output tokens, and USD cost breakdown)

> **Note on fresh reproduction:** `code/main.py` resumes completed verified cases from `code/traces/` by default. To force a clean rerun from scratch without reusing prior trace checkpoints, pass `--force`:
> ```bash
> python code/main.py --force --workers 6
> ```

### Run the Independent Evaluator

```bash
python code/evaluation/main.py
```

This independently audits `output.csv` and `code/traces/` against the SQLite databases in `dataset/` and generates `code/evaluation/evaluation.md` with one verdict (`PASS` / `WARN` / `FAIL`), pillar breakdown, trace step summary, and diagnostic reason per scored `case_id`.

### Useful Optional Flags

```bash
# Benchmark on the 37 worked sample cases (writes code/sample_predictions.csv & code/evaluation/sample_evaluation.md)
python code/main.py --sample --force --workers 6
python code/evaluation/main.py --sample

# Run a targeted subset of cases without touching output.csv (writes code/subset_predictions.csv)
python code/main.py --force --cases case_36,case_71,case_192 --workers 2
```

---

## 4. Solution Architecture

Each request flows through a five-stage hybrid pipeline in `code/agent/orchestrator.py`:

1. **Strict `as_of` Evidence Retrieval (`tools/data_store.py` & `tools/metrics_engine.py`)**
   - Opens all eight SQLite databases in read-only mode (`?mode=ro`) and filters every table by `delivery_date <= as_of` and `reported_on <= as_of`.
   - Resolves latest report snapshots per `(delivery_id, event)` and `(delivery_id, metric)`, cleanly separates `active_ad_limits` (`effective_on <= as_of`) from `upcoming_ad_limits` (`effective_on > as_of`), distinguishes `remaining_capacity` (outcome units) from `max_spend_usd` (forward USD spend cap), and preserves historical `delivery_report.spend_usd` separately from forward caps.
   - Parses request-level `net_value` unit prices/incentives (ignoring any terms effective after `as_of`) and active placement contribution terms so `net_value` metrics and floors are computed accurately.

2. **Relevance-Gated Multimodal Creative Inspection (`tools/media_inspector.py`)**
   - Inspects `.jpg` images (including newline-separated multi-image carousels) and `.mp4` videos natively using `gemini-3.5-flash-lite` when visual/video/copy/peer/handoff cues can affect the decision, reusing cached descriptions from `code/cache/media_index.json` at zero API cost whenever already inspected.
   - For **trafficking-handoff video deliveries** that play a specific sub-window of a longer `.mp4` asset (defined by `video_segment_metrics`), clips the video natively via `types.VideoMetadata(start_offset=..., end_offset=..., fps=2.0)` and caches the segment under `media_path#start-end` so visual framing and verbatim on-screen captions are inspected accurately on the exact played footage.
   - Uses per-asset thread locking, gentle Gemini RPM pacing, and automatic fallback to OpenAI vision for images if Gemini daily quota is ever exhausted.

3. **Stage-1 Rule Extraction & Side-by-Side Handoff Tie-Break (`agent/orchestrator.py`)**
   - When `question` or `active_ad_limits.reason` contains special constraints (minimum confirmed outcome floors, visual/creative eligibility rules, language or colorway clearances, signed trafficking handoffs, or holdbacks), `gpt-4.1-mini` evaluates pre-built per-delivery creative facts (copy, detected language, media summary, clipped played video window) and returns explicit `pass`/`fail` verdicts per candidate `ad_variant_id`.
   - If an active handoff placement marks every eligible variant `pass` or every variant `fail`, an automatic unanchored side-by-side tie-break compares the variants directly against all named requirements and explicit exclusion phrases (such as `"outside this slot"`, `"outside this booking"`, `"not in this booking"`, `"cannot substitute"`, `"do not ship"`), without waiving explicitly named requirements.

4. **Tool-Assisted Math + Stage-2 Structured Synthesis (`tools/metrics_engine.py` & `agent/orchestrator.py`)**
   - After applying extracted rules/exclusions, deterministic tool math computes exact baseline `decision_metrics_json` (eligible campaign deliveries only), baseline `evidence_refs_json` (citing exact `outcome-report_*`, `secondary-report_*`, `ad_limit_*`, `ab-test_*`, `video-segment_*`, and `ad_*` IDs), cap-respecting allocations, `unallocated_budget_usd`, concrete A/B arm differences, and test budget/deadline feasibility.
   - `gpt-4.1-mini` (via OpenAI Strict Pydantic Structured Outputs at `temperature=0.0`) synthesizes the complete plan: interpreting A/B comparisons, designing proposed tests, authoring grounded creative recommendations with exact `video-segment_*` timestamps, and writing a concise rationale.

5. **Deterministic Verification & Self-Correction Loop (`tools/verifier.py`)**
   - Checks budget reconciliation (`sum(allocations) + unallocated_budget_usd == budget_usd`), eligible scopes and campaign-only ad sources, scope and active ad caps, confirmed secondary metric guardrails, binding post-filter allocations, `as_of`-valid `source_id`s, exact `video-segment_*` timestamp bounds, null enforcement on unpriced/undeadlined proposed tests, and proposed-test/creative-edit pairing.
   - If any hard check fails, the exact violation list is fed back to the LLM for up to `MAX_VERIFIER_RETRIES=2` self-correction retries (47 retries were used across all 500 scored requests, yielding 500/500 verified plans).

---

## 5. How the Solution Uses Comparison Results (`comparisons_json`)

- **Strict `as_of` and Completion Filtering:** Only rows in `ab_tests` with `reported_on <= as_of` are retrieved. Only `status = "completed"` tests are treated as actionable analyzed evidence; running or pending tests are never prematurely called as winners.
- **Arm Pooling & Concrete `varied` Attribution:** The metrics engine summarizes all deliveries in each arm (pooling multi-delivery arms and preserving exact `source_id` citations) and derives concrete differences (`varied`) directly from the ad catalog and `video_segment_metrics` (e.g., copy/language change, visual asset change, or played video cut window) rather than generic labels like `"ad_id"`.
- **Confounded Test Detection:** When arms differ across multiple creative/targeting dimensions simultaneously (e.g., both visual framing and CTA/copy change), the agent flags the comparison as confounded and avoids over-claiming attribution to a single factor.
- **Proposed Test Design & Feasibility Math:** When a request asks to propose or evaluate a new test, the agent isolates one variable, computes exact `estimated_cost_usd` and `available_for_test_usd` from the request's stated pricing, sets `fits_budget` and `shortfall_usd` accordingly (or strictly `null` when test pricing is not provided in `question`), and checks `fits_deadline` using `delivery_days + window_days <= days_until_deadline` (or `null` when no deadline is specified). Whenever a proposed test modifies copy or creative assets, it is paired with a concrete entry in `creative_recommendations_json`.

---

## 6. How the Independent Evaluator Reviews Decisions (`code/evaluation/`)

`code/evaluation/main.py` and `code/evaluation/checks.py` evaluate `output.csv` independently of the agent runtime by reloading each case directly from `dataset/` and cross-checking against `code/traces/case_*.json` across three rubric pillars:

1. **Evidence Pillar:** Verifies that the campaign brief and all eligible scopes were retrieved, every cited `source_id` in `evidence_refs_json` exists and satisfies `reported_on <= as_of` / `delivery_date <= as_of`, media inspection coverage matches the relevance policy, and no ineligible/future records leaked into evidence.
2. **Reasoning Pillar:** Independently recomputes primary and secondary metrics for every `(ad_variant_id, scope_id)` pair in `decision_metrics_json`, independently checks `comparisons_json` (verifying completed visible `ab_tests` are analyzed and recomputing `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, `fits_deadline`), and verifies creative grounding (checking that cited video timestamps fall within real `as_of`-visible `video-segment_*` bounds and referenced copy appears in `ads.ad_copy` or inspected media descriptions).
3. **Decision Pillar:** Verifies exact budget reconciliation, strict scope/ad spend and capacity caps, confirmed secondary metric guardrails, valid compact JSON schema, and runs an **independent baseline allocation comparison** that flags under-filled caps or dominated ad choices unless justified by an extracted compliance/handoff rule or explicit rationale.

Each case receives an overall verdict (`PASS`, `WARN`, or `FAIL`), per-pillar statuses, compact execution step summary (`retrieve -> media -> reason -> verify`), and specific reason in `code/evaluation/evaluation.md`. When run with `--sample`, the evaluator also computes an exact ground-truth comparison table against `dataset/sample_output.csv`.

---

## 7. Benchmark, Final 500-Case Results, Costs & Reproducibility

### Worked Sample Benchmark (`--sample`, 37 Cases)

Evaluated against `dataset/sample_output.csv` using `gpt-4.1-mini` + `gemini-3.5-flash-lite`:

- **Evaluator Verdicts:** `37/37 PASS` (`0 WARN`, `0 FAIL`)
- **Exact Allocations Match:** `37/37 (100.0%)` | **Exact Unallocated Budget:** `37/37 (100.0%)`
- **Exact `decision_metrics` Pairs:** `37/37 (100.0%)`
- **Citation Recall (`evidence_refs`):** `98.0%` micro / `97.5%` mean
- **Comparisons Status & Test Feasibility:** `37/37 (100.0%)` | **Creative Ad IDs:** `7/7 (100.0%)`

### Final Scored Run (500 Cases -> `output.csv`)

From `code/evaluation/usage_report.md` and `code/evaluation/evaluation.md`:

| Metric | Observed Value |
| --- | --- |
| Requests Processed | `500 / 500` (`resumed = 0`) |
| Runtime Verifier Pass Rate | `500 / 500` (`47` self-correction retries) |
| Independent Evaluator Verdicts | `470 PASS` / `30 WARN` / `0 FAIL` (`Evidence=500/500`, `Decision=496/500`, `Reasoning=470/500`) |
| Wall-Clock Runtime (`--workers 6`) | `606.1s` (~10m 6s) |
| Total Model Calls | `753` (`736` OpenAI `gpt-4.1-mini` + `17` fresh Gemini `gemini-3.5-flash-lite` media inspections; pre-cached assets reused from `code/cache/media_index.json`) |
| Total Tokens | `9,301,914` (`9,055,354` input + `246,560` output; `18,603.8` avg/request) |
| Estimated Total Cost (USD) | **`$3.4958`** (`$0.006992` / request) |

*Note on the 30 `WARN` cases:* Zero hard errors (`0 FAIL`). Most `WARN` flags come from conservative evaluator heuristics (e.g., still-image handoff questions containing the word `"window"` triggering the video-timestamp check, fractional-second played windows vs. integer timestamp parsing, or paraphrased draft questions from the request prompt), plus 4 cases where a visible `ab_test` or unpriced comparison summary was flagged for review.

### Model Costs & Nondeterminism

- **Pricing used (`code/config.py`):** `gpt-4.1-mini` at `$0.40 / 1M` input (`$0.10 / 1M` cached input) and `$1.60 / 1M` output; `gemini-3.5-flash-lite` at `$0.10 / 1M` input (`$0.025 / 1M` cached input) and `$0.40 / 1M` output. Running from an empty `code/cache/media_index.json` adds ~100 one-time Gemini multimodal calls (~$0.03–$0.05 extra) and ~7–8 minutes of gentle 15 RPM pacing.
- **Reproducibility & Nondeterminism:** All tabular retrieval, metric math, cap allocations (post-rule-extraction), `decision_metrics_json`, and baseline `evidence_refs_json` are deterministic, and both LLM and VLM calls use `temperature=0.0` with strict JSON schemas and a persistent `code/cache/media_index.json`. Minor run-to-run variance can still occur in LLM natural-language phrasing (`rationale`, `creative_recommendations`) and borderline Stage-1 visual/handoff compliance classifications due to floating-point/backend nondeterminism in hosted LLM/VLM APIs.
