# Token Usage and Cost Analysis

- **Run:** Full Scored Run (500 requests)
- **Generated (UTC):** 2026-12-12T21:44:47Z
- **Requests in Run:** 500
- **Total Model Calls:** 753
- **Total Input Tokens:** 9,055,354
- **Total Output Tokens:** 246,560
- **Total Tokens:** 9,301,914
- **Average Tokens per Request:** 18,603.8
- **Estimated Total Cost (USD):** $3.4958
- **Estimated Cost per Request (USD):** $0.006992

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Google Gemini (google-genai) | `gemini-3.5-flash-lite` | 17 | 24,433 | 6,611 | 31,044 | $0.0051 |
| OpenAI (openai) | `gpt-4.1-mini` | 736 | 9,030,921 | 239,949 | 9,270,870 | $3.4908 |
| **Total** | **All Models** | **753** | **9,055,354** | **246,560** | **9,301,914** | **$3.4958** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 500 | 7,395,742 | 164,520 | 7,560,262 | $2.9404 |
| `media_inspection` | 17 | 24,433 | 6,611 | 31,044 | $0.0051 |
| `rule_extraction` | 185 | 789,997 | 44,921 | 834,918 | $0.3403 |
| `rule_tiebreak` | 4 | 13,934 | 1,167 | 15,101 | $0.0054 |
| `verifier_retry` | 47 | 831,248 | 29,341 | 860,589 | $0.2047 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: | ---: |
| `gemini-3.5-flash-lite` | $0.10 | $0.025 | $0.40 |
| `gpt-4.1-mini` | $0.40 | $0.100 | $1.60 |

## Multimodal Disk Cache Note

- The totals above reflect all **live API calls** executed during this clean 500-case run (`736` OpenAI `gpt-4.1-mini` calls + `17` fresh Google Gemini `gemini-3.5-flash-lite` calls).
- Previously inspected creative assets and native `VideoMetadata`-clipped handoff video windows were reused from the persistent disk cache at `code/cache/media_index.json` (`103` total cached entries: `81` whole creative assets + `22` clipped handoff video windows).
- Across the 500 scored traces, `3,767` total media lookups occurred (`3,741` disk-cache hits at `$0` live API cost + `17` fresh Gemini VLM calls populating the remaining newly seen assets). Re-running with an empty `media_index.json` adds ~`86` one-time Gemini `gemini-3.5-flash-lite` calls (~`$0.03–$0.05` total estimated cost).

