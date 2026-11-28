# FINDINGS: Scholera pilot week, Find a Bug

Source: `candidate_files/api_calls.jsonl` (3,820 records, 2026-10-05T02:07:00.000Z to 2026-10-10T00:01:33.000Z) and `flows.md`. All JSONL line numbers are one-based. Every number below is generated from `analysis_output/metrics.json` by `build_report.py`. No application source code was supplied, so root causes are hypotheses.

## Primary bug

**Failed Pro-model calls (grading, quiz generation) have matching successful sibling records 0.123-0.399 s later, without linkable attempt metadata.**

- **Severity:** Medium (reliability, cost, observability). No evidence in the logs of lost user work.
- **Affected:** `grading` (72 failures) and `quiz_generation` (12), both `gemini-2.5-pro`.
- **Confidence:** High that the pattern is real (84/84 strict matches). Low-to-medium on the mechanism.

### Expected vs observed

**Expected** (engineering baseline, not stated in the supplied docs): one logical operation produces one successful call; a retry follows a known failure, after a back-off, and is traceable to the first attempt; an errored call does not report the usage of a completed response.

**Observed:** all 84 failed calls (49 `error_500`, 35 `timeout`) have exactly one successful record with the same `request_hash`, `user_id`, `course_id`, `feature`, `object_id`, `prompt_tokens` and `completion_tokens`, logged 0.123-0.399 s later (median 0.25 s). Failed calls took 28.0-31.0 s; their siblings 3.1-13.9 s (median 6.8 s). Siblings never fail (0/84). No operation has more than 2 records.

### Key evidence (more in `evidence.csv`, finding `F1`, 168 rows)

| Pair | Feature / status | Failed row (line, request_id, timestamp, latency) | Sibling row (line, request_id, timestamp, latency) | Δt | Hash / object |
|---|---|---|---|---|---|
| P001 | grading / timeout | 267, `req_352cc6d853ec8c8c`, 2026-10-05T18:18:17.623Z, 30,664 ms | 268, `req_e69097620706baef`, 2026-10-05T18:18:18.000Z, 3,631 ms | 0.377 s | `d45377f58e05b16a` / `as_1_000` |
| P003 | grading / error_500 | 422, `req_45543849d625055b`, 2026-10-05T20:12:02.826Z, 28,313 ms | 423, `req_dec89f336c2a8381`, 2026-10-05T20:12:03.000Z, 8,446 ms | 0.174 s | `07c80fb583c15f6e` / `as_1_030` |
| P002 | quiz_generation / timeout | 305, `req_f4dfa05b42dd81c6`, 2026-10-05T18:26:59.767Z, 29,681 ms | 306, `req_795202367b2120e7`, 2026-10-05T18:27:00.000Z, 10,816 ms | 0.233 s | `16237b225cbc14bc` / `qz_1_022` |
| P031 | quiz_generation / error_500 | 1676, `req_b7b62da85ef494dd`, 2026-10-07T16:54:59.605Z, 28,259 ms | 1677, `req_b7704798a346913d`, 2026-10-07T16:55:00.000Z, 13,320 ms | 0.395 s | `276ef61ad2329e3e` / `qz_1_091` |

- Pro failure rate 8.22% (84/1,022); grading 7.95% (72/906); quiz generation 10.34% (12/116); Flash 0/2,798.
- Logical operations: 938 Pro operations, 8.96% needed a second attempt (grading 8.63%, quiz 11.54%).
- Duplicate-attempt tokens (upper bound): 519,515 = 459,531 prompt + 59,984 completion; 5.56% of all tokens, 8.21% of Pro tokens; 41.4 min of in-flight time.
- 26 of 29 grading runs affected (max 7 failures in one run). Failure rate by professor 4.7-9.6%, by course 4.7-9.6%.
- Duplication only follows failures: 84 same-key rows within 5 s, all after a failed row; 0 OK-after-OK.
- Failed rows have millisecond timestamps (84/84); successful grading/quiz rows are whole-second (0/938 have ms). Failed rows carry non-zero completion tokens equal to the sibling's (84/84).
- Latency: grading P95 29.3 s (all calls) vs 8.6 s (successful only).

### Timestamp semantics (the documentation does not define them)

| Convention | Result | Reading |
|---|---|---|
| S: every timestamp = start | Sibling starts 0.123-0.399 s after the failed call started; failed call runs another 27.8-30.8 s. Overlap 84/84. | Two live executions; the first is not cancelled. |
| E: every timestamp = end | Sibling finishes 0.123-0.399 s after the failure but needed 3.1-13.9 s, so it started 2.8-13.6 s before the failure returned. Overlap 84/84. | Two live executions. |
| M: failed = completion, sibling = start | Sibling starts 0.123-0.399 s after the failure returned (median 0.25 s). Operation time median 36.5 s. | Consistent with immediate retry; this mixed timestamp convention is not established. |

The retry-on-failure reading (M) is more parsimonious because duplicates exist only after failures, but it needs the two statuses stamped at different lifecycle points. It cannot be proven from this archive; S/E cannot be excluded. All three describe the same defect class and share one remediation.

### Confirmed / inferred / unresolved

- **Confirmed:** the strict 1:1 pairing, the 28-31 s failure signature, Pro-only failures, no attempt/parent/operation ID, failed-row token and timestamp anomalies.
- **Inferred:** a successful sibling is observed only after a failed record; a retry-on-failure explanation is parsimonious, but the actual retry delay is unknown; at most two records appear per matched operation; failures may be first-attempt-specific (P = 0.0007 if independent).
- **Unresolved:** timestamp convention; who re-issues (browser, gateway, queue); whether both attempts were billed; whether professors saw an error; why only Pro calls hang; whether failed-row tokens are real.

### Probable root cause (hypotheses)

- H1: a retry wrapper re-dispatches on timeout/5xx, with distinct timestamp lifecycle points for failure and sibling records.
- H2: a duplicate-dispatch path (double fire, queue redelivery, hedging) whose first request hangs and is never cancelled.
- H3: a shared logging helper copies token usage from the final response onto every attempt.

### Recommended fix

1. **R1 Traceable attempts:** add `operation_id` (also the idempotency key), `attempt`, `parent_request_id`, `retry_reason`, provider request ID, `ts_start`, `ts_end`; record tokens only when the provider reports them.
2. **R2 One retry owner:** max 2 attempts, attempt 2 only after attempt 1 is terminal, exponential back-off with jitter (start: base 1 s, equal jitter, min wait 0.5 s, cap 8 s), retry budget about 10% of Pro calls.
3. **R3 Single-flight per operation:** key on (feature, object_id, input hash); join in-flight attempts; abort the loser.
4. **R4 Per-feature deadlines** after a latency study (successful grading max 9.0 s, quiz max 15.9 s, failures all ~30 s). Only together with R2/R3.
5. **R5 Alerts:** attempts per operation > 1.0x; same-key records < 1 s apart; Pro attempt failure rate > 3% (5 min); token share of failed attempts.
6. **R6 Root cause of Pro hangs:** use provider request IDs/traces for the 84 request IDs.

Directly supported by the logs: the need for attempt-level observability and safeguards against overlapping/duplicate dispatch. The actual retry delay and dispatch owner require code or trace data. Requires infrastructure access: where retries live (R2/R3), deadline values (R4), and the provider-side cause (R6).

### Regression tests

| ID | Scenario | Acceptance criterion |
|---|---|---|
| T1 | Normal single call | 1 record, attempt 1, tokens = provider usage |
| T2 | 5 rapid clicks on Generate quiz within 500 ms | provider calls = 1; no same-operation records < 1 s apart |
| T3 | Two concurrent dispatches, same idempotency key | provider invocations = 1; same result to both |
| T4 | Provider hangs past deadline | attempts ≤ 2; retry start − attempt-1 end ≥ 0.5 s in 1,000 seeded runs; no overlap |
| T5 | Provider returns HTTP 500 | delay of attempt k in [base·2^(k−1)/2, base·2^(k−1)], capped; never < 0.5 s |
| T6 | Provider always fails | records per operation ≤ 2; tokens ≤ 2× one call |
| T7 | 5 workers × 20 submissions, 10% injected hangs | overlapping same-operation attempts = 0; peak in-flight ≤ limit |
| T8 | Attempt 1 fails, attempt 2 succeeds | 1 persisted grade; attempt 2 `parent_request_id` = attempt 1; failed-attempt tokens null or provider-reported |
| T9 | Replay a post-fix week of logs through `analysis.py` | 0 same-key pairs < 1 s (today 84); max 2 records per operation |

## Secondary findings

### 2. `title_suggest` sub-second bursts (low severity)

- 1,303 calls (34.11% of requests, 1.91% of tokens: 163,278 prompt + 15,488 completion), 4 professors, Flash, no failures, median latency 176 ms.
- 65 bursts of 14-26 calls (median 20). All-interval median 445 ms; 1,206/1,299 gaps ≤ 2 s; within-burst median 418 ms.
- Assuming timestamp = start: 286 calls (23.1%) issued while the previous was in flight; 43 (3.5%) would finish before their predecessor.
- Not supported: prompt-token growth inside bursts (mean slope -0.065/call; positive in 33/65); a 1:1 link between bursts and quizzes (65 bursts vs 104 quiz objects).
- Upper-bound saving with one call per burst: 1,238 calls (32.4% of all requests), 169,685 tokens (1.82%). Fix: 300-500 ms trailing debounce, minimum length, abort in-flight request.

### 3. `u_system` assistant bursts (low severity, intent unknown)

- 63 calls, `assistant`, `c_ch201`, one hash `bc9c07a0e53aa4f9`, 2,048+512 tokens, cached 0, all ok; 161,280 tokens (1.73% of all).
- One burst per day starting 02:07:00 UTC: 11/12/15/12/13 calls, spaced exactly 11 s (58/58). No other traffic 01:00-07:59 UTC.
- Reads as scheduled synthetic traffic, not professor-driven. Cannot distinguish a deliberate monitor from a runaway loop. Action: find the owner, label it synthetic, cap iterations.

### Other observations (low-medium confidence)

- `cached_tokens` is 0 on 3,820/3,820 records, including 62 repeats of one identical prompt: caching inactive or field unpopulated.
- Grading is not strictly serial: 407/805 consecutive successes overlap (start convention); 64 same-second pairs; peak 3-5 in flight. `flows.md` is ambiguous.
- 115/266 multi-call tutor threads span more than one `course_id`: mis-attribution or cross-course thread reuse, unverifiable without content.
- Repeated hashes in tutor (30 question hashes) and quiz are consistent with legitimate repeats and shared lecture material.

## Limitations and confidence

- Cannot be determined from the archive: prompts, answers, rubrics, grading outputs, ground truth (so no claim on correctness, hallucination, grading accuracy or educational quality), client-side behaviour, billing, source code.
- Timestamp semantics are undefined; the primary finding is stated so that it holds under every convention.
- One pilot week, UTC, 65 users. Token fields on failed rows look copied, so duplicate-token figures are upper bounds.
- Cost is stated in tokens and shares; provider list prices were not verified.

## Reproduce

```
python3 analysis.py --input scholera-qa-candidate-files.zip
python3 build_report.py
```
