# Token Usage and Cost Analysis

- **Run:** Sample Run (37 requests)
- **Generated (UTC):** 2026-12-12T18:35:04Z
- **Requests in Run:** 37
- **Total Model Calls:** 53
- **Total Input Tokens:** 893,138
- **Total Output Tokens:** 18,919
- **Total Tokens:** 912,057
- **Average Tokens per Request:** 24,650.2
- **Estimated Total Cost (USD):** $0.3394
- **Estimated Cost per Request (USD):** $0.009173

## Breakdown by Provider & Model

| Provider | Model | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| OpenAI (openai) | `gpt-4.1-mini` | 53 | 893,138 | 18,919 | 912,057 | $0.3394 |
| **Total** | **All Models** | **53** | **893,138** | **18,919** | **912,057** | **$0.3394** |

## Breakdown by Pipeline Stage

| Stage | Calls | Input Tokens | Output Tokens | Total Tokens | Est. Cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `case_reasoning` | 42 | 767,720 | 14,297 | 782,017 | $0.3124 |
| `rule_extraction` | 5 | 21,029 | 883 | 21,912 | $0.0091 |
| `verifier_retry` | 6 | 104,389 | 3,739 | 108,128 | $0.0180 |

## Pricing Assumptions (USD per 1M Tokens)

| Model | Input ($ / 1M) | Cached Input ($ / 1M) | Output ($ / 1M) |
| --- | ---: | ---: | ---: |
| `gpt-4.1-mini` | $0.40 | $0.100 | $1.60 |
