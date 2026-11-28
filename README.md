# Scholera "Find a Bug" submission

AI Engineering Intern, Evals & Platform QA, Round 3.

**Primary finding:** every failed Gemini 2.5 Pro call (84 of 84: 72 grading, 12 quiz generation) has a matching successful sibling record 0.123-0.399 s later. The log does not define timestamp lifecycle semantics or include attempt/correlation IDs, so a sequential retry cannot be proven; overlapping duplicate dispatch is also consistent with the evidence. Read `Scholera_Find_A_Bug_Report.pdf` first; `FINDINGS.md` is the short technical companion.

## Assignment overview

The task supplied one week of recorded model calls from a pilot course week and a description of what professors and students were doing. The job was to find the strongest genuine platform defect, prove it from the data, and propose a fix and regression tests. No application source code was supplied, so everything here is an observation about behaviour. Root causes are labelled as hypotheses.

## Archive structure (input, not included here)

`scholera-qa-candidate-files.zip` contains:

| File | Content |
|---|---|
| `candidate_files/flows.md` | What professors and students do during the week (the behavioural reference) |
| `candidate_files/api_calls.jsonl` | 3,820 records, one model call each, 13 fields: `timestamp, request_id, user_id, course_id, feature, model, prompt_tokens, completion_tokens, cached_tokens, latency_ms, status, object_id, request_hash` |

Only operations that call a model are logged. Page views, logins, uploads and quiz edits are outside the data and are not treated as missing.

## Methodology

1. **Validate** every record: schema, types, nulls, duplicate IDs and hashes, timestamp validity and ordering, token and latency ranges, expected users, courses, features, models.
2. **Profile** by feature, model, user, course, UTC day and hour, status, tokens and latency (mean, median, P90, P95, max), looking at outliers and clusters rather than averages.
3. **Separate attempts from operations.** A failed row is paired with a successful row on `(request_hash, user_id, course_id, feature, object_id, prompt_tokens, completion_tokens)`. The script stops if that join is not exactly 1:1. Hash alone is not a valid key (11 of 84 failures match 2-3 rows on hash alone).
4. **Test timestamp semantics** rather than assume them: all 84 pairs are replayed under "all timestamps are starts", "all are ends" and "failed = completion, success = start".
5. **Detect bursts** (gap over 10 s) for `title_suggest` and `u_system`, and check run cadence for grading.
6. **Rank** the findings on severity, user impact, reliability, cost, frequency, confidence and fixability.

## Folder structure

```
scholera_find_a_bug_submission/
├── Scholera_Find_A_Bug_Report.pdf   primary deliverable (7 pages, A4)
├── FINDINGS.md                      concise technical companion
├── README.md                        this file
├── analysis.py                      full reproducible analysis (reads the original data, writes everything below)
├── build_report.py                  rebuilds the PDF and FINDINGS.md from the analysis outputs
├── evidence.csv                     machine-readable evidence, findings F1-F5, one-based source_line
├── analysis_output/
│   ├── metrics.json                 every number quoted in the PDF and FINDINGS.md
│   └── tables/*.csv                 supporting tables (by feature, model, user, course, day, hour; failure rates; pairs; bursts)
└── charts/
    ├── fig1_requests_vs_tokens_by_feature.png
    ├── fig2_failed_attempt_vs_sibling.png
    ├── fig3_title_suggest_cadence.png
    └── fig4_system_assistant_daily.png
```

## Prerequisites

- Python 3.9 or newer (developed on 3.13)
- `pandas`, `numpy`, `matplotlib` for `analysis.py`
- `reportlab` and the DejaVu Sans fonts (`/usr/share/fonts/truetype/dejavu/`) for `build_report.py`
- Optional for checking the PDF: `pypdf`, `poppler-utils` (`pdftotext`, `pdftoppm`)

## Run the analysis

From this folder, with the original ZIP next to it (or anywhere, via `--input`):

```bash
python3 analysis.py --input scholera-qa-candidate-files.zip
python3 build_report.py
```

`--input` accepts the ZIP, an extracted `candidate_files/` folder, or `api_calls.jsonl` itself. Without it the script looks in the current folder, its own folder and their parents. Use `--outdir /some/path` to write all outputs elsewhere. The input is only read, never modified, and the run is deterministic: the same input produces identical `evidence.csv`, `metrics.json` and tables.

## Reproduce the findings by hand

The core check needs only the raw file and pandas:

```python
import json, pandas as pd
rows = [dict(json.loads(l), line=i) for i, l in enumerate(open("candidate_files/api_calls.jsonl"), 1)]
df = pd.DataFrame(rows)
key = ["user_id", "course_id", "feature", "object_id", "request_hash", "prompt_tokens", "completion_tokens"]
failed, ok = df[df.status != "ok"], df[df.status == "ok"]
m = failed.merge(ok, on=key, suffixes=("_f", "_s"))
m["dt"] = (pd.to_datetime(m.timestamp_s) - pd.to_datetime(m.timestamp_f)).dt.total_seconds()
print(len(failed), len(m), m.dt.min(), m.dt.max())      # 84 84 0.123 0.399
```

In `evidence.csv`, filter `finding_id == "F1"`: each `pair_id` has a `failed_attempt` row and a `successful_sibling` row with their one-based `source_line`, `request_id`, `timestamp` and `latency_ms`. To check any row, read that line of `api_calls.jsonl`.

## What each deliverable is

| File | Purpose |
|---|---|
| `Scholera_Find_A_Bug_Report.pdf` | Executive summary, ranking of findings, method and validation, evidence for the primary bug, timestamp-semantics analysis, impact, fix, regression tests, secondary findings, limitations |
| `FINDINGS.md` | The same findings in text form, with the representative evidence table and the test matrix |
| `analysis.py` | Validation, metrics, pairing, burst detection, evidence table and charts; prints each section as it runs |
| `build_report.py` | Reads `metrics.json`, `tables/` and `evidence.csv`, so no number in the PDF is typed by hand |
| `evidence.csv` | F1 failed/sibling pairs (168 rows), F2 every `title_suggest` call with burst ID and gap (1,303), F3 every `u_system` call (63), F4 tutor threads spanning courses (279), F5 same-second grading pairs (140) |
| `analysis_output/` | `metrics.json` and the supporting tables |
| `charts/` | The four figures used in the PDF, all drawn from the supplied data |

## Limits

The archive has no prompts, answers, rubrics, grading outputs or ground truth, so nothing here says anything about answer correctness, hallucination, grading accuracy or educational quality. The documentation does not define what `timestamp` marks (start, completion or log creation), so the primary finding is stated to hold under every reading. Token fields on failed rows look copied from their sibling, so duplicate-token figures are upper bounds. Cost is given in tokens and shares because provider list prices were not verified.

## Repository and data handling

This repository contains the analysis deliverables produced for a hiring assessment. Keep the GitHub repository **private** unless Scholera has explicitly permitted public redistribution of the assignment materials and findings. The original candidate ZIP and raw `api_calls.jsonl` are intentionally not included. To reproduce the analysis, obtain the candidate archive through the authorized assignment channel and pass its path to `analysis.py --input`.

Install the Python dependencies with:

```bash
python -m pip install -r requirements.txt
```

The PDF and evidence tables contain pseudonymous user/course identifiers and event-level assessment data. Do not publish them publicly without permission.
