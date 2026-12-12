# Token Usage and Cost Analysis

- **Run:** Scored Subset Run (1 requests)
- **Generated (UTC):** 2026-12-12T20:25:29Z
- **Requests in Run:** 1
- **Total Model Calls:** 57
- **Total Input Tokens:** 445,661
- **Total Output Tokens:** 32,723
- **Total Tokens:** 478,384
- **Average Tokens per Request:** 478,384.0
- **Estimated Total Cost (USD):** $0.1728
- **Estimated Cost per Request (USD):** $0.172765

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Google Gemini (google-genai) | `gemini-3.5-flash-lite` | 17 | 29,029 | 9,084 | 38,113 | $0.0065 |
| OpenAI (openai) | `gpt-4.1-mini` | 40 | 416,632 | 23,639 | 440,271 | $0.1662 |
| **Total** | **All Models** | **57** | **445,661** | **32,723** | **478,384** | **$0.1728** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 15 | 231,763 | 12,171 | 243,934 | $0.1073 |
| `media_inspection` | 17 | 29,029 | 9,084 | 38,113 | $0.0065 |
| `rule_extraction` | 15 | 61,863 | 4,113 | 65,976 | $0.0294 |
| `rule_tiebreak` | 3 | 9,693 | 784 | 10,477 | $0.0051 |
| `verifier_retry` | 7 | 113,313 | 6,571 | 119,884 | $0.0244 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: | ---: |
| `gemini-3.5-flash-lite` | $0.10 | $0.025 | $0.40 |
| `gpt-4.1-mini` | $0.40 | $0.100 | $1.60 |
