# Token Usage and Cost Analysis

- **Run:** Sample Run (37 requests)
- **Generated (UTC):** 2026-12-12T20:16:19Z
- **Requests in Run:** 37
- **Total Model Calls:** 57
- **Total Input Tokens:** 1,103,407
- **Total Output Tokens:** 29,420
- **Total Tokens:** 1,132,827
- **Average Tokens per Request:** 30,616.9
- **Estimated Total Cost (USD):** $0.4180
- **Estimated Cost per Request (USD):** $0.011298

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Google Gemini (google-genai) | `gemini-3.5-flash-lite` | 2 | 7,397 | 5,260 | 12,657 | $0.0028 |
| OpenAI (openai) | `gpt-4.1-mini` | 55 | 1,096,010 | 24,160 | 1,120,170 | $0.4152 |
| **Total** | **All Models** | **57** | **1,103,407** | **29,420** | **1,132,827** | **$0.4180** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 40 | 887,693 | 14,385 | 902,078 | $0.3583 |
| `media_inspection` | 2 | 7,397 | 5,260 | 12,657 | $0.0028 |
| `rule_extraction` | 5 | 24,770 | 1,239 | 26,009 | $0.0114 |
| `verifier_retry` | 10 | 183,547 | 8,536 | 192,083 | $0.0455 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: | ---: |
| `gemini-3.5-flash-lite` | $0.10 | $0.025 | $0.40 |
| `gpt-4.1-mini` | $0.40 | $0.100 | $1.60 |
