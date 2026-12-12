# Token Usage and Cost Analysis

- **Run:** Sample Run (37 requests)
- **Generated (UTC):** 2026-12-12T16:05:22Z
- **Requests in Run:** 37
- **Total Model Calls:** 38
- **Total Input Tokens:** 852,672
- **Total Output Tokens:** 259,260
- **Total Tokens:** 1,111,932
- **Average Tokens per Request:** 30,052.2
- **Estimated Total Cost (USD):** $0.1890
- **Estimated Cost per Request (USD):** $0.005107

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Google Gemini (google-genai) | `gemini-3.5-flash-lite` | 38 | 852,672 | 259,260 | 1,111,932 | $0.1890 |
| **Total** | **All Models** | **38** | **852,672** | **259,260** | **1,111,932** | **$0.1890** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 37 | 824,209 | 253,110 | 1,077,319 | $0.1837 |
| `verifier_retry` | 1 | 28,463 | 6,150 | 34,613 | $0.0053 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: |
| `gemini-2.5-flash` | $0.30 | $2.50 |
| `gemini-2.5-flash-lite` | $0.10 | $0.40 |
| `gemini-2.5-pro` | $1.25 | $10.00 |
| `gemini-3.5-flash` | $0.30 | $2.50 |
| `gemini-3.5-flash-lite` | $0.10 | $0.40 |
