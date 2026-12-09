# ClinicMind memory evals

| Strategy | Accuracy | Stale answers | Avg prompt tokens | p50 latency | p95 latency | Answer cost (USD) | Setup tokens | Errors |
|---|---|---|---|---|---|---|---|---|
| memory | 100% (12/12) | 0% | 448.0 | 5382 ms | 39873 ms | 0.0000 | 8578 | 0 |

## Accuracy by question type

| Strategy | abstain | commitment | update_trap |
|---|---|---|---|
| memory | 100% | 100% | 100% |

## Notes

- Scoring is deterministic string matching (no LLM judge), so results are reproducible.
- 'Stale' = the answer states an outdated value as current (for example the old budget).
- Latency is end to end: for `memory` it includes embedding the question and the database search.
- Setup tokens are the one-off cost of building summaries or memories; answer tokens are per question.
- Small dataset: results show direction, not proof. Add scenarios in evals/fixtures.py.
