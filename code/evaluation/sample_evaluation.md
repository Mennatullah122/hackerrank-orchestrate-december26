# Campaign Agent Evaluation Report

- **Run:** Sample Run (37 requests)
- **Generated (UTC):** 2026-12-12T16:05:39Z
- **Evaluated CSV:** `sample_predictions.csv`
- **CSV Header Valid:** `True` | **Exact Case Coverage:** `True` (missing: 0)
- **Total Cases Evaluated:** 37
- **Overall Verdicts:** **PASS:** 36 | **WARN:** 1 | **FAIL:** 0
- **Pillar PASS Counts:** Evidence=37/37, Reasoning=37/37, Decision=36/37
- **Total Verifier Self-Correction Retries Used:** 1

## Ground-Truth Benchmark vs. `dataset/sample_output.csv`

| Metric | Matched | Rate |
| --- | ---: | ---: |
| Exact Allocations (`ad_id`, `scope_id`, `allocation_usd`) | 35/37 | 94.6% |
| Exact Unallocated Budget (`unallocated_budget_usd`) | 36/37 | 97.3% |
| Decision Metrics Pair Coverage | 37/37 | 100.0% |
| Creative Recommendations Presence Match | 37/37 | 100.0% |
| Comparisons Status Alignment (`analyzed`/`proposed`) | 37/37 | 100.0% |

### Sample Discrepancies vs. Worked Ground Truth

- **`case_09`:** alloc pred={('ad_38', 'scope_118'): 98.0, ('ad_38', 'scope_90'): 66.0} vs truth={('ad_38', 'scope_118'): 98.0, ('ad_40', 'scope_90'): 66.0}
- **`case_637`:** alloc pred={('ad_139', 'scope_328'): 40.0} vs truth={('ad_139', 'scope_328'): 120.0} | unalloc pred=110.0 vs truth=30.0

## Flagged Cases (WARN / FAIL)

- **`case_09` (WARN)** [Evidence=PASS, Reasoning=PASS, Decision=WARN]: WARN: In scope_90, funded ad_38 ($4.46/outcome) while cheaper passing ad_40 ($4.29/outcome) appears uncapped (alloc=$0.0).

## Per-Case Verdicts

| `case_id` | Campaign | Verdict | Evidence | Reasoning | Decision | Steps | Reason |
| --- | --- | :---: | :---: | :---: | :---: | --- | --- |
| `case_01` | `campaign_03` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-06-05) -> media(8) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=8. |
| `case_02` | `campaign_01` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-01-17) -> media(5) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=5. |
| `case_03` | `campaign_02` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-11) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_04` | `campaign_03` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-26) -> media(8) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=8. |
| `case_05` | `campaign_04` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-07) -> media(5) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=5. |
| `case_06` | `campaign_05` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-02-04) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_07` | `campaign_06` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-03-10) -> media(4) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=4. |
| `case_08` | `campaign_07` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-07) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_09` | `campaign_08` | **WARN** | PASS | PASS | WARN | `retrieve(as_of=2026-11-07) -> media(0) -> reason(attempts=1) -> verify(WARN)` | WARN: In scope_90, funded ad_38 ($4.46/outcome) while cheaper passing ad_40 ($4.29/outcome) appears uncapped (alloc=$0.0). |
| `case_10` | `campaign_09` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-03-21) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_11` | `campaign_10` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-08-07) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_12` | `campaign_11` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-16) -> media(5) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=5. |
| `case_13` | `campaign_12` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-01-19) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_14` | `campaign_13` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-04-01) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_15` | `campaign_14` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-09-20) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_16` | `campaign_15` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-17) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_17` | `campaign_16` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-10) -> media(6) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=6. |
| `case_18` | `campaign_17` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-04-13) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_19` | `campaign_18` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-07) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_20` | `campaign_19` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-27) -> media(11) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=11. |
| `case_21` | `campaign_20` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-09-30) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_22` | `campaign_21` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-10-16) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_23` | `campaign_22` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-19) -> media(14) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=14. |
| `case_24` | `campaign_23` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-10-08) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_25` | `campaign_24` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-02-15) -> media(0) -> reason(attempts=2) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=2, media_checked=0. |
| `case_26` | `campaign_25` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-23) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_27` | `campaign_26` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-06-27) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_28` | `campaign_27` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-18) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_29` | `campaign_28` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-09-08) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_30` | `campaign_29` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-10-21) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_31` | `campaign_30` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-26) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_32` | `campaign_22` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-12) -> media(14) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=14. |
| `case_33` | `campaign_19` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-18) -> media(11) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=11. |
| `case_34` | `campaign_03` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-06-15) -> media(8) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=8. |
| `case_35` | `campaign_17` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-04-15) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_636` | `campaign_30` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-22) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_637` | `campaign_30` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-22) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
