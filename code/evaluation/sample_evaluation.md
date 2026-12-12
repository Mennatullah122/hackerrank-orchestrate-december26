# Campaign Agent Evaluation Report

- **Run:** Sample Run (37 requests)
- **Generated (UTC):** 2026-12-12T19:43:29Z
- **Evaluated CSV:** `sample_predictions.csv`
- **CSV Header Valid:** `True` | **Exact Case Coverage:** `True` (missing: 0)
- **Total Cases Evaluated:** 37
- **Overall Verdicts:** **PASS:** 37 | **WARN:** 0 | **FAIL:** 0
- **Pillar PASS Counts:** Evidence=37/37, Reasoning=37/37, Decision=37/37
- **Total Verifier Self-Correction Retries Used:** 7

## Ground-Truth Benchmark vs. `dataset/sample_output.csv`

| Metric | Matched | Rate |
| --- | ---: | ---: |
| Exact Allocations (`ad_id`, `scope_id`, `allocation_usd`) | 37/37 | 100.0% |
| Exact Unallocated Budget (`unallocated_budget_usd`) | 37/37 | 100.0% |
| Exact Decision-Metric Pairs (`pred == truth`) | 37/37 | 100.0% |
| Citation Recall (micro: `737/752`) | 737/752 | 98.0% (mean 97.5%) |
| Creative Recommendations Presence Match | 36/37 | 97.3% |
| Creative Recommendation `ad_variant_id` Match | 7/7 | 100.0% |
| Comparisons Status Alignment (`analyzed`/`proposed`) | 36/37 | 97.3% |
| Proposed Test Feasibility Fields (`cost`/`avail`/`fits_budget`) | 2/2 | 100.0% |

### Sample Discrepancies vs. Worked Ground Truth

- **`case_04`:** creative_rec pred=[('ad_15', 'Ad copy')] vs truth=[] | comparisons pred=['proposed'] vs truth=[]

## Per-Case Verdicts

| `case_id` | Campaign | Verdict | Evidence | Reasoning | Decision | Steps | Reason |
| --- | --- | :---: | :---: | :---: | :---: | --- | --- |
| `case_01` | `campaign_03` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-06-05) -> media(8) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=8. |
| `case_02` | `campaign_01` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-01-17) -> media(7) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=7. |
| `case_03` | `campaign_02` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-11) -> media(3) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=3. |
| `case_04` | `campaign_03` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-26) -> media(8) -> reason(attempts=2) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=2, media_checked=8. |
| `case_05` | `campaign_04` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-07) -> media(5) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=5. |
| `case_06` | `campaign_05` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-02-04) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_07` | `campaign_06` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-03-10) -> media(8)+rules -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=8. |
| `case_08` | `campaign_07` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-07) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_09` | `campaign_08` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-07) -> media(8) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=8. |
| `case_10` | `campaign_09` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-03-21) -> media(4) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=4. |
| `case_11` | `campaign_10` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-08-07) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_12` | `campaign_11` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-16) -> media(5) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=5. |
| `case_13` | `campaign_12` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-01-19) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_14` | `campaign_13` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-04-01) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_15` | `campaign_14` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-09-20) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_16` | `campaign_15` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-12-17) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_17` | `campaign_16` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-10) -> media(6) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=6. |
| `case_18` | `campaign_17` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-04-13) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_19` | `campaign_18` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-07) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_20` | `campaign_19` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-27) -> media(13) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=13. |
| `case_21` | `campaign_20` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-09-30) -> media(7) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=7. |
| `case_22` | `campaign_21` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-10-16) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_23` | `campaign_22` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-19) -> media(14) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=14. |
| `case_24` | `campaign_23` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-10-08) -> media(9)+rules -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=9. |
| `case_25` | `campaign_24` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-02-15) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_26` | `campaign_25` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-23) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_27` | `campaign_26` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-06-27) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_28` | `campaign_27` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-05-18) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_29` | `campaign_28` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-09-08) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_30` | `campaign_29` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-10-21) -> media(0) -> reason(attempts=2) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=2, media_checked=0. |
| `case_31` | `campaign_30` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-26) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_32` | `campaign_22` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-07-12) -> media(14) -> reason(attempts=3) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=3, media_checked=14. |
| `case_33` | `campaign_19` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-18) -> media(13) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=13. |
| `case_34` | `campaign_03` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-06-15) -> media(8)+rules -> reason(attempts=2) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=2, media_checked=8. |
| `case_35` | `campaign_17` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-04-15) -> media(0) -> reason(attempts=1) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=1, media_checked=0. |
| `case_636` | `campaign_30` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-22) -> media(0)+rules -> reason(attempts=2) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=2, media_checked=0. |
| `case_637` | `campaign_30` | **PASS** | PASS | PASS | PASS | `retrieve(as_of=2026-11-22) -> media(0)+rules -> reason(attempts=2) -> verify(PASS)` | All checks passed (Evidence/Reasoning/Decision); attempts=2, media_checked=0. |
