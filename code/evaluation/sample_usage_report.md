# Token Usage and Cost Analysis

- **Run:** Sample Run (37 requests)
- **Generated (UTC):** 2026-12-12T19:43:17Z
- **Requests in Run:** 37
- **Total Model Calls:** 51
- **Total Input Tokens:** 959,413
- **Total Output Tokens:** 25,253
- **Total Tokens:** 984,666
- **Average Tokens per Request:** 26,612.6
- **Estimated Total Cost (USD):** $0.3724
- **Estimated Cost per Request (USD):** $0.010064

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Google Gemini (google-genai) | `gemini-3.5-flash-lite` | 2 | 7,397 | 5,260 | 12,657 | $0.0028 |
| OpenAI (openai) | `gpt-4.1-mini` | 49 | 952,016 | 19,993 | 972,009 | $0.3695 |
| **Total** | **All Models** | **51** | **959,413** | **25,253** | **984,666** | **$0.3724** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 37 | 805,697 | 12,915 | 818,612 | $0.3243 |
| `media_inspection` | 2 | 7,397 | 5,260 | 12,657 | $0.0028 |
| `rule_extraction` | 5 | 24,770 | 1,239 | 26,009 | $0.0114 |
| `verifier_retry` | 7 | 121,549 | 5,839 | 127,388 | $0.0338 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: | ---: |
| `gemini-3.5-flash-lite` | $0.10 | $0.025 | $0.40 |
| `gpt-4.1-mini` | $0.40 | $0.100 | $1.60 |
