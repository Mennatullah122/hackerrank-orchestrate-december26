# Token Usage and Cost Analysis

- **Run:** Scored Subset Run (7 requests)
- **Generated (UTC):** 2026-12-12T19:41:34Z
- **Requests in Run:** 7
- **Total Model Calls:** 28
- **Total Input Tokens:** 248,428
- **Total Output Tokens:** 16,048
- **Total Tokens:** 264,476
- **Average Tokens per Request:** 37,782.3
- **Estimated Total Cost (USD):** $0.0887
- **Estimated Cost per Request (USD):** $0.012679

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Google Gemini (google-genai) | `gemini-3.5-flash-lite` | 8 | 12,358 | 3,191 | 15,549 | $0.0025 |
| OpenAI (openai) | `gpt-4.1-mini` | 20 | 236,070 | 12,857 | 248,927 | $0.0862 |
| **Total** | **All Models** | **28** | **248,428** | **16,048** | **264,476** | **$0.0887** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 7 | 109,396 | 5,368 | 114,764 | $0.0512 |
| `media_inspection` | 8 | 12,358 | 3,191 | 15,549 | $0.0025 |
| `rule_extraction` | 7 | 27,250 | 1,810 | 29,060 | $0.0138 |
| `verifier_retry` | 6 | 99,424 | 5,679 | 105,103 | $0.0212 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: | ---: |
| `gemini-3.5-flash-lite` | $0.10 | $0.025 | $0.40 |
| `gpt-4.1-mini` | $0.40 | $0.100 | $1.60 |
