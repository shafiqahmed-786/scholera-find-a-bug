#!/usr/bin/env python3
"""
Scholera "Find a Bug" - reproducible analysis of api_calls.jsonl
================================================================

Reads the ORIGINAL, unmodified JSONL (directly from the candidate ZIP, an
extracted folder, or the .jsonl file) and:

  1. validates data integrity,
  2. computes usage-pattern metrics (feature / user / course / model / day / hour),
  3. investigates the three high-priority leads plus independent anomalies,
  4. writes evidence tables, evidence.csv, metrics.json and the report charts.

Usage
-----
    python3 analysis.py                              # auto-discovers the input
    python3 analysis.py --input scholera-qa-candidate-files.zip
    python3 analysis.py --input candidate_files/api_calls.jsonl --outdir /tmp/run2

Outputs (under --outdir, default = the folder holding this script)
-----------------------------------------------------------------
    evidence.csv                 machine-readable evidence (all findings)
    charts/*.png                 the four charts used in the PDF
    analysis_output/metrics.json every number quoted in the report / FINDINGS.md
    analysis_output/tables/*.csv supporting tables

Dependencies: Python >= 3.9, pandas, numpy, matplotlib. The input is only read.
All line numbers are ONE-based positions in api_calls.jsonl.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import zipfile
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
EXPECTED_KEYS = [
    "timestamp", "request_id", "user_id", "course_id", "feature", "model",
    "prompt_tokens", "completion_tokens", "cached_tokens", "latency_ms",
    "status", "object_id", "request_hash",
]
INT_FIELDS = ["prompt_tokens", "completion_tokens", "cached_tokens", "latency_ms"]
STR_FIELDS = ["timestamp", "request_id", "user_id", "course_id", "feature", "model", "status", "request_hash"]
PROFESSOR_FEATURES = {"title_suggest", "quiz_generation", "grading"}
PAIR_KEY = ["user_id", "course_id", "feature", "object_id", "request_hash",
            "prompt_tokens", "completion_tokens"]
BURST_GAP_S = 10.0          # gap that separates two title-typing bursts
NEAR_DUP_S = 5.0            # "near-duplicate" window for same-operation rows

# Chart colours: reference palette (slot 1 blue, slot 2 orange; status "critical" red).
BLUE, ORANGE, RED = "#257de0", "#f47230", "#dc3c3d"
INK, INK2, GRID = "#191919", "#666666", "#e4e4e4"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def py(o):
    """Make numpy / pandas scalars JSON-serialisable."""
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return None if np.isnan(o) else float(o)
    if isinstance(o, (pd.Timestamp,)):
        return o.isoformat()
    if isinstance(o, dict):
        return {str(k): py(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [py(v) for v in o]
    if isinstance(o, float) and np.isnan(o):
        return None
    return o


def pct(a, b, nd=2):
    return round(100.0 * a / b, nd) if b else float("nan")


def pctile(s, p):
    return float(np.percentile(np.asarray(s, dtype=float), p))


def section(title):
    print("\n" + "=" * 100)
    print(title)
    print("=" * 100)


def show(df, **kw):
    with pd.option_context("display.width", 250, "display.max_columns", 60,
                           "display.max_rows", 200):
        print(df.to_string(**kw))


def ts_iso(ts):
    """Format a UTC pandas Timestamp back to the file's own format (ms, Z)."""
    return ts.strftime("%Y-%m-%dT%H:%M:%S.") + f"{ts.microsecond // 1000:03d}Z"


# --------------------------------------------------------------------------- #
# Loading
# --------------------------------------------------------------------------- #
def find_default_input(script_dir: Path) -> Path:
    roots = [Path.cwd(), script_dir, script_dir.parent, Path.cwd().parent]
    for r in roots:
        for rel in ("candidate_files/api_calls.jsonl", "api_calls.jsonl",
                    "scholera-qa-candidate-files.zip"):
            p = r / rel
            if p.exists():
                return p
        for z in r.glob("*scholera-qa-candidate-files*.zip"):
            return z
    sys.exit("Could not find the input. Pass --input <zip | folder | api_calls.jsonl>.")


def read_input_bytes(path: Path):
    if path.is_dir():
        for cand in (path / "api_calls.jsonl", path / "candidate_files" / "api_calls.jsonl"):
            if cand.exists():
                return cand.read_bytes(), str(cand)
        sys.exit(f"No api_calls.jsonl under {path}")
    if path.suffix.lower() == ".zip":
        with zipfile.ZipFile(path) as z:
            names = [n for n in z.namelist() if n.endswith("api_calls.jsonl")]
            if not names:
                sys.exit(f"No api_calls.jsonl inside {path}")
            return z.read(names[0]), f"{path}!{names[0]}"
    return path.read_bytes(), str(path)


def load_records(path: Path):
    raw, label = read_input_bytes(path)
    info = {
        "input": label,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "crlf_count": raw.count(b"\r\n"),
        "ends_with_newline": raw.endswith(b"\n"),
    }
    lines = raw.decode("utf-8").split("\n")
    if lines and lines[-1] == "":
        lines = lines[:-1]
    info["lines"] = len(lines)
    rows, errors, blank = [], [], 0
    for i, line in enumerate(lines, 1):          # i = one-based line number
        if not line.strip():
            blank += 1
            continue
        try:
            d = json.loads(line)
        except json.JSONDecodeError as e:
            errors.append((i, str(e)))
            continue
        d["source_line"] = i
        rows.append(d)
    info["blank_lines"] = blank
    info["parse_errors"] = errors
    df = pd.DataFrame(rows)
    df["ts"] = pd.to_datetime(df["timestamp"], utc=True, format="ISO8601")
    df["ok"] = df["status"].eq("ok")
    df["total_tokens"] = df["prompt_tokens"] + df["completion_tokens"]
    return df, rows, info


# --------------------------------------------------------------------------- #
# 1. Validation
# --------------------------------------------------------------------------- #
def validate(df, rows, info):
    section("1. DATA INTEGRITY")
    V = {}
    V["total_records"] = len(df)
    V["json_parse_errors"] = len(info["parse_errors"])
    V["blank_lines"] = info["blank_lines"]
    V["file_bytes"] = info["bytes"]
    V["input_sha256"] = info["sha256"]
    key_sets = {tuple(sorted(k for k in r if k != "source_line")) for r in rows}
    V["records_with_exact_13_field_schema"] = int(sum(
        sorted(k for k in r if k != "source_line") == sorted(EXPECTED_KEYS) for r in rows))
    V["distinct_key_sets"] = len(key_sets)
    nulls = {c: int(df[c].isna().sum()) for c in EXPECTED_KEYS}
    V["null_counts"] = nulls
    V["object_id_null_by_feature"] = df[df.object_id.isna()].feature.value_counts().to_dict()
    V["object_id_nonnull_by_feature"] = df[df.object_id.notna()].feature.value_counts().to_dict()
    type_bad = 0
    for r in rows:
        for f in INT_FIELDS:
            if not (isinstance(r[f], int) and not isinstance(r[f], bool)):
                type_bad += 1
        for f in STR_FIELDS:
            if not isinstance(r[f], str):
                type_bad += 1
        if r["object_id"] is not None and not isinstance(r["object_id"], str):
            type_bad += 1
    V["type_violations"] = type_bad
    V["duplicate_request_ids"] = int(df.request_id.duplicated().sum())
    V["unique_request_ids"] = int(df.request_id.nunique())
    V["unique_request_hashes"] = int(df.request_hash.nunique())
    V["rows_sharing_a_hash_with_an_earlier_row"] = int(df.request_hash.duplicated().sum())
    V["hash_shared_across_features"] = int((df.groupby("request_hash").feature.nunique() > 1).sum())
    V["request_id_format_ok"] = int(df.request_id.str.fullmatch(r"req_[0-9a-f]{16}").sum())
    V["request_hash_format_ok"] = int(df.request_hash.str.fullmatch(r"[0-9a-f]{16}").sum())
    V["timestamp_format_ok"] = int(df.timestamp.str.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z").sum())
    prefix = {"grading": "as_", "quiz_generation": "qz_", "tutor": "th_"}
    V["object_id_prefix_ok"] = {f: bool(df[(df.feature == f)].object_id.str.startswith(p).all())
                               for f, p in prefix.items()}
    V["ts_min"] = ts_iso(df.ts.min())
    V["ts_max"] = ts_iso(df.ts.max())
    V["ts_monotonic_nondecreasing"] = bool(df.ts.is_monotonic_increasing)
    d = df.ts.diff().dt.total_seconds()
    V["ts_backwards_steps"] = int((d < 0).sum())
    V["ts_zero_gap_consecutive"] = int((d == 0).sum())
    V["feature_to_model"] = {f: sorted(g.model.unique()) for f, g in df.groupby("feature")}
    V["features"] = sorted(df.feature.unique())
    V["models"] = sorted(df.model.unique())
    V["statuses"] = df.status.value_counts().to_dict()
    V["courses"] = sorted(df.course_id.unique())
    prof_users = sorted(df[df.feature.isin(PROFESSOR_FEATURES)].user_id.unique())
    sys_users = sorted(u for u in df.user_id.unique() if u.startswith("u_system"))
    stu_users = sorted(set(df[df.feature == "tutor"].user_id) - set(prof_users) - set(sys_users))
    V["professor_users"] = prof_users
    V["system_users"] = sys_users
    V["student_user_count"] = len(stu_users)
    V["unclassified_users"] = sorted(set(df.user_id) - set(prof_users) - set(sys_users) - set(stu_users))
    V["professor_course_map"] = {u: sorted(df[df.user_id == u].course_id.unique()) for u in prof_users}
    V["students_in_all_three_courses"] = int(sum(
        df[df.user_id == u].course_id.nunique() == 3 for u in stu_users))
    for c in ["prompt_tokens", "completion_tokens", "cached_tokens", "latency_ms"]:
        V[f"{c}_min"] = int(df[c].min())
        V[f"{c}_max"] = int(df[c].max())
    V["cached_tokens_nonzero_rows"] = int((df.cached_tokens != 0).sum())
    V["latency_nonpositive_rows"] = int((df.latency_ms <= 0).sum())
    # per-feature token ranges (outlier screen)
    rng = df.groupby("feature").agg(prompt_min=("prompt_tokens", "min"), prompt_max=("prompt_tokens", "max"),
                                    comp_min=("completion_tokens", "min"), comp_max=("completion_tokens", "max"),
                                    lat_min=("latency_ms", "min"), lat_max=("latency_ms", "max"))
    V["token_latency_range_by_feature"] = rng.to_dict("index")
    # outliers: IQR fence per feature on ok rows
    out = {}
    for f, g in df[df.ok].groupby("feature"):
        for c in ("prompt_tokens", "completion_tokens", "latency_ms"):
            q1, q3 = np.percentile(g[c], [25, 75])
            lo, hi = q1 - 3 * (q3 - q1), q3 + 3 * (q3 - q1)
            n = int(((g[c] < lo) | (g[c] > hi)).sum())
            if n:
                out[f"{f}.{c}"] = n
    V["ok_rows_beyond_3xIQR_fence"] = out

    rows_out = [
        ("records parsed", V["total_records"]),
        ("JSON parse errors", V["json_parse_errors"]),
        ("records matching the 13-field schema", V["records_with_exact_13_field_schema"]),
        ("type violations", V["type_violations"]),
        ("null object_id (assistant + title_suggest only)", nulls["object_id"]),
        ("duplicate request_id", V["duplicate_request_ids"]),
        ("unique request_hash", V["unique_request_hashes"]),
        ("timestamps: monotonic non-decreasing", V["ts_monotonic_nondecreasing"]),
        ("timestamps: zero-gap consecutive pairs", V["ts_zero_gap_consecutive"]),
        ("span", f'{V["ts_min"]} -> {V["ts_max"]}'),
        ("latency <= 0 rows", V["latency_nonpositive_rows"]),
        ("cached_tokens != 0 rows", V["cached_tokens_nonzero_rows"]),
        ("professors / students / system", f'{len(prof_users)} / {len(stu_users)} / {len(sys_users)}'),
        ("hash reused across features", V["hash_shared_across_features"]),
        ("OK rows beyond 3xIQR fence", out or "none"),
    ]
    for k, v in rows_out:
        print(f"  {k:<52} {v}")
    return V, prof_users, stu_users, sys_users


# --------------------------------------------------------------------------- #
# 2. Usage patterns
# --------------------------------------------------------------------------- #
def usage(df, prof_users, sys_users, tables):
    section("2. USAGE PATTERNS")
    U = {}
    n, tot_tok = len(df), int(df.total_tokens.sum())
    U["total_requests"] = n
    U["ok_requests"] = int(df.ok.sum())
    U["failed_requests"] = int((~df.ok).sum())
    U["failed_by_status"] = df[~df.ok].status.value_counts().to_dict()
    U["prompt_tokens_total"] = int(df.prompt_tokens.sum())
    U["completion_tokens_total"] = int(df.completion_tokens.sum())
    U["tokens_total"] = tot_tok

    def lat(s, p):
        return pctile(s, p)

    feat = df.groupby("feature").agg(
        requests=("request_id", "count"), ok=("ok", "sum"),
        users=("user_id", "nunique"), courses=("course_id", "nunique"),
        model=("model", lambda s: ",".join(sorted(s.unique()))),
        lat_mean=("latency_ms", "mean"), lat_median=("latency_ms", "median"),
        lat_p90=("latency_ms", lambda s: lat(s, 90)), lat_p95=("latency_ms", lambda s: lat(s, 95)),
        lat_max=("latency_ms", "max"),
        prompt_tokens=("prompt_tokens", "sum"), completion_tokens=("completion_tokens", "sum"),
    )
    feat["failed"] = feat.requests - feat.ok
    feat["fail_rate_pct"] = (feat.failed / feat.requests * 100).round(2)
    feat["share_requests_pct"] = (feat.requests / n * 100).round(2)
    feat["total_tokens"] = feat.prompt_tokens + feat.completion_tokens
    feat["share_tokens_pct"] = (feat.total_tokens / tot_tok * 100).round(2)
    feat = feat.sort_values("requests", ascending=False)
    for c in ("lat_mean", "lat_median", "lat_p90", "lat_p95"):
        feat[c] = feat[c].round(0)
    tables["feature_summary"] = feat.reset_index()
    print("\n-- by feature")
    show(feat)
    U["feature_summary"] = feat.to_dict("index")

    # ok-only latency by feature
    okfeat = df[df.ok].groupby("feature").latency_ms.agg(
        ok_median="median", ok_p95=lambda s: lat(s, 95), ok_max="max")
    U["ok_latency_by_feature"] = okfeat.round(0).to_dict("index")

    # model
    mod = df.groupby("model").agg(requests=("request_id", "count"), failed=("ok", lambda s: int((~s).sum())),
                                  prompt_tokens=("prompt_tokens", "sum"),
                                  completion_tokens=("completion_tokens", "sum"))
    mod["total_tokens"] = mod.prompt_tokens + mod.completion_tokens
    mod["fail_rate_pct"] = (mod.failed / mod.requests * 100).round(2)
    mod["share_requests_pct"] = (mod.requests / n * 100).round(2)
    mod["share_tokens_pct"] = (mod.total_tokens / tot_tok * 100).round(2)
    tables["model_summary"] = mod.reset_index()
    print("\n-- by model")
    show(mod)
    U["model_summary"] = mod.to_dict("index")

    # users
    u = df.groupby("user_id").agg(requests=("request_id", "count"), failed=("ok", lambda s: int((~s).sum())),
                                  total_tokens=("total_tokens", "sum"))
    u["role"] = ["system" if x in sys_users else "professor" if x in prof_users else "student" for x in u.index]
    u = u.sort_values("requests", ascending=False)
    tables["user_summary"] = u.reset_index()
    print("\n-- top users")
    show(u.head(8))
    stu = u[u.role == "student"]
    U["students"] = {"n": int(len(stu)), "requests_min": int(stu.requests.min()),
                     "requests_median": float(stu.requests.median()), "requests_max": int(stu.requests.max())}

    # course
    c = df.groupby("course_id").agg(requests=("request_id", "count"), failed=("ok", lambda s: int((~s).sum())),
                                    total_tokens=("total_tokens", "sum"))
    pro = df[df.model == "gemini-2.5-pro"]
    c["pro_requests"] = pro.groupby("course_id").size()
    c["pro_fail_rate_pct"] = (c.failed / c.pro_requests * 100).round(2)
    tables["course_summary"] = c.reset_index()
    print("\n-- by course (failures are all Pro-model)")
    show(c)
    U["course_summary"] = c.to_dict("index")

    # day / hour
    df = df.assign(date=df.ts.dt.strftime("%Y-%m-%d"), hour=df.ts.dt.hour)
    day = pd.crosstab(df.date, df.feature)
    day["failed"] = df[~df.ok].groupby("date").size()
    day = day.fillna(0).astype(int)
    day["pro_requests"] = pro.assign(date=pro.ts.dt.strftime("%Y-%m-%d")).groupby("date").size()
    day = day.fillna(0).astype(int)
    day["pro_fail_rate_pct"] = (day.failed / day.pro_requests.replace(0, np.nan) * 100).round(2)
    tables["daily_summary"] = day.reset_index()
    print("\n-- by UTC date")
    show(day)
    U["daily_summary"] = day.to_dict("index")
    hour = pd.crosstab(df.hour, df.feature)
    tables["hourly_by_feature"] = hour.reset_index()
    U["hourly_by_feature"] = {int(k): v for k, v in hour.to_dict("index").items()}

    # status x feature
    sf = pd.crosstab(df.feature, df.status)
    tables["status_by_feature"] = sf.reset_index()
    print("\n-- status x feature")
    show(sf)

    # latency by feature x status
    ls = df.groupby(["feature", "status"]).latency_ms.agg(["count", "min", "median", "max"]).reset_index()
    tables["latency_by_feature_status"] = ls
    U["latency_failed_by_status"] = {
        s: {"n": int(len(g)), "min": int(g.latency_ms.min()), "median": float(g.latency_ms.median()),
            "max": int(g.latency_ms.max()), "mean": round(float(g.latency_ms.mean()), 0)}
        for s, g in df[~df.ok].groupby("status")}
    return U


# --------------------------------------------------------------------------- #
# 3. Primary finding: failed Pro-model calls and their immediate sibling
# --------------------------------------------------------------------------- #
def primary_finding(df, tables):
    section("3. PRIMARY FINDING - FAILED PRO-MODEL CALLS + SIBLING RECORD")
    P = {}
    fails = df[~df.ok]
    oks = df[df.ok]
    P["failed_total"] = int(len(fails))
    P["failed_by_feature"] = fails.feature.value_counts().to_dict()
    P["failed_by_status"] = fails.status.value_counts().to_dict()
    P["failed_by_feature_status"] = {f: g.status.value_counts().to_dict() for f, g in fails.groupby("feature")}
    P["failed_models"] = sorted(fails.model.unique())
    flash = df[df.model == "gemini-2.5-flash"]
    pro = df[df.model == "gemini-2.5-pro"]
    P["flash_calls"] = int(len(flash))
    P["flash_failed"] = int((~flash.ok).sum())
    P["pro_calls"] = int(len(pro))
    P["pro_failed"] = int((~pro.ok).sum())
    P["pro_fail_rate_pct"] = pct(P["pro_failed"], P["pro_calls"])
    for f in ("grading", "quiz_generation"):
        g = df[df.feature == f]
        P[f"{f}_calls"] = int(len(g))
        P[f"{f}_failed"] = int((~g.ok).sum())
        P[f"{f}_fail_rate_pct"] = pct(int((~g.ok).sum()), len(g))
    # ---- strict pairing ----
    f = fails.copy()
    s = oks.copy()
    m = f.merge(s, on=PAIR_KEY, how="left", suffixes=("_f", "_s"))
    P["strict_match_counts"] = {int(k): int(v) for k, v in
                                m.groupby("request_id_f").request_id_s.count().value_counts().sort_index().items()}
    assert m.request_id_f.is_unique, "a failed row matched >1 sibling under strict key"
    assert m.request_id_s.notna().all(), "a failed row has no sibling under strict key"
    assert m.request_id_s.is_unique, "a sibling matched >1 failed row"
    m["dt_s"] = (m.ts_s - m.ts_f).dt.total_seconds()
    # hash-only matching (the naive join) -> ambiguity
    h = f[["request_id", "request_hash"]].merge(
        oks[["request_id", "request_hash"]], on="request_hash", suffixes=("_f", "_s"))
    hm = h.groupby("request_id_f").size()
    P["hash_only_matches_per_failed"] = {int(k): int(v) for k, v in hm.value_counts().sort_index().items()}
    P["hash_only_ambiguous_failed"] = int((hm > 1).sum())
    # ---- timing ----
    m = m.sort_values("source_line_f").reset_index(drop=True)
    m["pair_id"] = [f"P{i:03d}" for i in range(1, len(m) + 1)]
    P["pairs"] = int(len(m))
    P["dt_min_s"] = float(m.dt_s.min())
    P["dt_median_s"] = float(m.dt_s.median())
    P["dt_max_s"] = float(m.dt_s.max())
    P["dt_p90_s"] = pctile(m.dt_s, 90)
    P["dt_all_positive"] = bool((m.dt_s > 0).all())
    P["sibling_is_next_line"] = int((m.source_line_s - m.source_line_f == 1).sum())
    P["sibling_after_failed_in_file"] = int((m.source_line_s > m.source_line_f).sum())
    P["sibling_status_ok"] = int((m.status_s == "ok").sum())
    P["sibling_latency_min_ms"] = int(m.latency_ms_s.min())
    P["sibling_latency_median_ms"] = float(m.latency_ms_s.median())
    P["sibling_latency_max_ms"] = int(m.latency_ms_s.max())
    P["failed_latency_min_ms"] = int(m.latency_ms_f.min())
    P["failed_latency_median_ms"] = float(m.latency_ms_f.median())
    P["failed_latency_max_ms"] = int(m.latency_ms_f.max())
    P["failed_latency_within_28_31s"] = int(((m.latency_ms_f >= 28000) & (m.latency_ms_f <= 31000)).sum())
    P["failed_latency_by_status"] = {st: {"n": int(len(g)), "median": float(g.latency_ms_f.median()),
                                          "min": int(g.latency_ms_f.min()), "max": int(g.latency_ms_f.max())}
                                     for st, g in m.groupby("status_f")}
    pro_ok = pro[pro.ok]
    P["pro_ok_latency_max_ms"] = int(pro_ok.latency_ms.max())
    P["pro_ok_latency_p99_ms"] = pctile(pro_ok.latency_ms, 99)
    P["grading_ok_latency_max_ms"] = int(df[(df.feature == "grading") & df.ok].latency_ms.max())
    P["quiz_ok_latency_max_ms"] = int(df[(df.feature == "quiz_generation") & df.ok].latency_ms.max())
    P["failures_faster_than_28s"] = int((fails.latency_ms < 28000).sum())
    # timestamp precision split
    P["failed_rows_with_ms_component"] = int((m.ts_f.dt.microsecond > 0).sum())
    P["sibling_rows_with_ms_component"] = int((m.ts_s.dt.microsecond > 0).sum())
    ok_gq = oks[oks.feature.isin(["grading", "quiz_generation"])]
    P["ok_grading_quiz_rows"] = int(len(ok_gq))
    P["ok_grading_quiz_rows_with_ms_component"] = int((ok_gq.ts.dt.microsecond > 0).sum())
    P["ok_rows_with_ms_by_feature"] = {ft: int((g.ts.dt.microsecond > 0).sum()) for ft, g in oks.groupby("feature")}
    # token telemetry on failed rows
    P["failed_rows_completion_tokens_gt0"] = int((fails.completion_tokens > 0).sum())
    P["failed_rows_tokens_equal_sibling"] = int(((m.prompt_tokens == m.prompt_tokens) &
                                                 (m.completion_tokens == m.completion_tokens)).sum())  # key-guaranteed
    # ---- timestamp-semantics matrix ----
    f_lat, s_lat = m.latency_ms_f / 1000.0, m.latency_ms_s / 1000.0
    ovS = f_lat - m.dt_s          # S: all ts = start. seconds the failed call still ran after sibling start
    ovE = s_lat - m.dt_s          # E: all ts = end.   seconds sibling ran BEFORE failed call ended
    P["sem_all_start"] = {"concurrent_pairs": int((ovS > 0).sum()),
                          "overlap_min_s": float(ovS.min()), "overlap_median_s": float(ovS.median()),
                          "overlap_max_s": float(ovS.max())}
    P["sem_all_end"] = {"concurrent_pairs": int((ovE > 0).sum()),
                        "overlap_min_s": float(ovE.min()), "overlap_median_s": float(ovE.median()),
                        "overlap_max_s": float(ovE.max())}
    P["sem_mixed_sequential"] = {"pairs": int(len(m)), "retry_delay_min_s": float(m.dt_s.min()),
                                 "retry_delay_median_s": float(m.dt_s.median()),
                                 "retry_delay_max_s": float(m.dt_s.max())}
    # operation-level latency if the sibling is a sequential retry (mixed semantics)
    op_lat = f_lat + m.dt_s + s_lat
    P["op_latency_if_sequential_median_s"] = float(op_lat.median())
    P["op_latency_if_sequential_p95_s"] = pctile(op_lat, 95)
    P["op_latency_if_sequential_by_feature_median_s"] = {
        ft: float(op_lat[m.feature == ft].median()) for ft in ("grading", "quiz_generation")}
    # ---- no OK/OK near duplicates; max attempts per logical operation ----
    k = df.assign(obj=df.object_id.fillna("NA")).sort_values(["user_id", "course_id", "feature", "request_hash", "obj", "ts", "source_line"])
    grp = ["user_id", "course_id", "feature", "request_hash", "obj"]
    k["gap"] = k.groupby(grp).ts.diff().dt.total_seconds()
    k["prev_status"] = k.groupby(grp).status.shift(1)
    nd = k[k.gap <= NEAR_DUP_S]
    P["near_dup_rows"] = int(len(nd))
    P["near_dup_prev_status_counts"] = nd.prev_status.value_counts().to_dict()
    P["near_dup_ok_after_ok"] = int(((nd.status == "ok") & (nd.prev_status == "ok")).sum())
    P["near_dup_by_feature"] = nd.feature.value_counts().to_dict()
    sizes = df[df.model == "gemini-2.5-pro"].groupby(PAIR_KEY).size()
    P["attempts_per_operation_max"] = int(sizes.max())
    P["pro_operations_keyed"] = int(len(sizes))
    P["operations_with_2_attempts"] = int((sizes == 2).sum())
    P["operations_with_3plus_attempts"] = int((sizes >= 3).sum())
    P["sibling_failed_count"] = int((m.status_s != "ok").sum())
    base = P["pro_failed"] / P["pro_calls"]
    P["p_all_retries_succeed_if_independent"] = float((1 - base) ** len(m))
    # ---- operations (logical) view ----
    ops = P["pro_calls"] - P["pro_failed"]
    P["pro_logical_ops_assuming_sibling_is_same_op"] = int(ops)
    P["pro_ops_needing_second_attempt_pct"] = pct(P["pro_failed"], ops)
    for ft in ("grading", "quiz_generation"):
        n_ops = P[f"{ft}_calls"] - P[f"{ft}_failed"]
        P[f"{ft}_ops"] = int(n_ops)
        P[f"{ft}_ops_second_attempt_pct"] = pct(P[f"{ft}_failed"], n_ops)
    # ---- waste ----
    P["failed_prompt_tokens"] = int(fails.prompt_tokens.sum())
    P["failed_completion_tokens"] = int(fails.completion_tokens.sum())
    P["failed_total_tokens"] = int(fails.total_tokens.sum())
    P["failed_tokens_by_feature"] = {ft: int(g.total_tokens.sum()) for ft, g in fails.groupby("feature")}
    P["all_tokens"] = int(df.total_tokens.sum())
    P["pro_tokens"] = int(pro.total_tokens.sum())
    P["failed_share_of_all_tokens_pct"] = pct(P["failed_total_tokens"], P["all_tokens"])
    P["failed_share_of_pro_tokens_pct"] = pct(P["failed_total_tokens"], P["pro_tokens"])
    P["failed_inflight_seconds"] = float(fails.latency_ms.sum() / 1000.0)
    P["failed_inflight_minutes"] = round(P["failed_inflight_seconds"] / 60.0, 1)
    # ---- latency distortion ----
    for ft in ("grading", "quiz_generation"):
        g = df[df.feature == ft]
        P[f"{ft}_p95_all_ms"] = pctile(g.latency_ms, 95)
        P[f"{ft}_p95_ok_ms"] = pctile(g[g.ok].latency_ms, 95)
        P[f"{ft}_p99_all_ms"] = pctile(g.latency_ms, 99)
        P[f"{ft}_median_all_ms"] = float(g.latency_ms.median())
    # ---- concentration & correlates ----
    pro = pro.assign(date=pro.ts.dt.strftime("%Y-%m-%d"), hour=pro.ts.dt.hour)

    def rate_table(by):
        t = pro.groupby(by).agg(pro_calls=("ok", "count"), failed=("ok", lambda s: int((~s).sum())))
        t["fail_rate_pct"] = (t.failed / t.pro_calls * 100).round(1)
        return t

    for name, by in (("user", "user_id"), ("course", "course_id"), ("date", "date"), ("hour", "hour")):
        t = rate_table(by)
        P[f"failure_rate_by_{name}"] = t.to_dict("index")
        tables[f"failure_rate_by_{name}"] = t.reset_index()
    gg = df[df.feature == "grading"]
    runs = gg.groupby("object_id").agg(calls=("ok", "count"), failed=("ok", lambda s: int((~s).sum())))
    P["grading_runs"] = int(len(runs))
    P["grading_runs_with_failure"] = int((runs.failed > 0).sum())
    P["grading_run_failures_max"] = int(runs.failed.max())
    P["grading_ok_calls_per_run_min"] = int((runs.calls - runs.failed).min())
    P["grading_ok_calls_per_run_max"] = int((runs.calls - runs.failed).max())
    P["grading_ok_unique_hashes_equal_ok_calls"] = bool(
        (gg[gg.ok].groupby("object_id").request_hash.nunique() == gg[gg.ok].groupby("object_id").size()).all())
    for ft in ("grading", "quiz_generation"):
        x = df[df.feature == ft]
        P[f"{ft}_prompt_tokens_mean_ok_vs_failed"] = [round(float(x[x.ok].prompt_tokens.mean()), 0),
                                                      round(float(x[~x.ok].prompt_tokens.mean()), 0)]
    # concurrency of OK Pro calls at start of each Pro call, by outcome
    okp = pro[pro.ok].copy()
    okp["end"] = okp.ts + pd.to_timedelta(okp.latency_ms, unit="ms")
    starts = pro.ts.values
    cc = []
    for rid, st in zip(pro.request_id.values, starts):
        mk = (okp.ts.values <= st) & (okp.end.values > st) & (okp.request_id.values != rid)
        cc.append(int(mk.sum()))
    pro = pro.assign(conc_ok=cc)
    P["pro_concurrency_at_start_mean_ok_vs_failed"] = [
        round(float(pro[pro.ok].conc_ok.mean()), 2), round(float(pro[~pro.ok].conc_ok.mean()), 2)]
    # run-cadence ('bubble') test on grading runs
    g = df[df.feature == "grading"].sort_values(["object_id", "ts", "source_line"]).copy()
    g["prev_ts"] = g.groupby("object_id").ts.shift(1)
    g["gap_prev_s"] = (g.ts - g.prev_ts).dt.total_seconds()
    ok_gaps = g[g.ok & g.gap_prev_s.notna()]
    fail_gaps = g[(~g.ok) & g.gap_prev_s.notna()]
    P["grading_gap_prev_to_ok_row_s"] = {"n": int(len(ok_gaps)), "median": float(ok_gaps.gap_prev_s.median()),
                                         "mean": round(float(ok_gaps.gap_prev_s.mean()), 2)}
    P["grading_gap_prev_to_failed_row_s"] = {"n": int(len(fail_gaps)), "median": float(fail_gaps.gap_prev_s.median()),
                                             "mean": round(float(fail_gaps.gap_prev_s.mean()), 2),
                                             "p90": pctile(fail_gaps.gap_prev_s, 90)}
    gf = m[m.feature == "grading"]
    n_s, n_e = [], []
    gall = df[df.feature == "grading"]
    for r in gf.itertuples():
        run = gall[(gall.object_id == r.object_id) & (~gall.request_id.isin([r.request_id_f, r.request_id_s]))]
        end_s = r.ts_f + pd.Timedelta(milliseconds=int(r.latency_ms_f))
        n_s.append(int(((run.ts > r.ts_f) & (run.ts < end_s)).sum()))
        beg_e = r.ts_f - pd.Timedelta(milliseconds=int(r.latency_ms_f))
        n_e.append(int(((run.ts > beg_e) & (run.ts < r.ts_f)).sum()))
    P["grading_other_rows_in_failed_window_start_sem"] = {"mean": round(float(np.mean(n_s)), 2), "min": int(min(n_s)), "max": int(max(n_s))}
    P["grading_other_rows_in_failed_window_end_sem"] = {"mean": round(float(np.mean(n_e)), 2), "min": int(min(n_e)), "max": int(max(n_e))}

    print(f"  failed rows                                 {P['failed_total']}  {P['failed_by_status']}")
    print(f"  by feature                                  {P['failed_by_feature']}")
    print(f"  Flash failures                              {P['flash_failed']} of {P['flash_calls']}")
    print(f"  Pro failures                                {P['pro_failed']} of {P['pro_calls']} ({P['pro_fail_rate_pct']}%)")
    print(f"  strict-key matches per failed row           {P['strict_match_counts']}")
    print(f"  hash-only matches per failed row            {P['hash_only_matches_per_failed']}")
    print(f"  sibling dt (s) min/median/max               {P['dt_min_s']:.3f} / {P['dt_median_s']:.3f} / {P['dt_max_s']:.3f}")
    print(f"  failed latency (ms) min/median/max          {P['failed_latency_min_ms']} / {P['failed_latency_median_ms']:.0f} / {P['failed_latency_max_ms']}")
    print(f"  sibling latency (ms) min/median/max         {P['sibling_latency_min_ms']} / {P['sibling_latency_median_ms']:.0f} / {P['sibling_latency_max_ms']}")
    print(f"  timestamp semantics: all-start concurrent   {P['sem_all_start']}")
    print(f"  timestamp semantics: all-end   concurrent   {P['sem_all_end']}")
    print(f"  OK-after-OK near-duplicates                 {P['near_dup_ok_after_ok']}")
    print(f"  max attempts per operation                  {P['attempts_per_operation_max']}")
    print(f"  failed-attempt tokens                       {P['failed_total_tokens']:,} "
          f"({P['failed_share_of_all_tokens_pct']}% of all, {P['failed_share_of_pro_tokens_pct']}% of Pro)")
    print(f"  failed in-flight time                       {P['failed_inflight_minutes']} min")
    print(f"  grading cadence: gap prev->failed vs ok     {P['grading_gap_prev_to_failed_row_s']}  vs  {P['grading_gap_prev_to_ok_row_s']}")

    show_cols = ["pair_id", "source_line_f", "request_id_f", "status_f", "ts_f", "latency_ms_f",
                 "source_line_s", "request_id_s", "ts_s", "latency_ms_s", "dt_s"]
    print("\n-- first 8 pairs")
    show(m[show_cols].head(8))
    tables["primary_pairs"] = m[["pair_id", "feature", "user_id", "course_id", "object_id", "request_hash",
                                  "prompt_tokens", "completion_tokens", "source_line_f", "request_id_f",
                                  "status_f", "timestamp_f", "latency_ms_f", "source_line_s", "request_id_s",
                                  "timestamp_s", "latency_ms_s", "dt_s"]]
    return P, m


# --------------------------------------------------------------------------- #
# 4. Lead A: title_suggest cadence
# --------------------------------------------------------------------------- #
def title_suggest(df, tables):
    section("4. LEAD A - title_suggest REQUEST CADENCE")
    A = {}
    t = df[df.feature == "title_suggest"].sort_values(["user_id", "course_id", "source_line"]).copy()
    A["requests"] = int(len(t))
    A["share_of_all_requests_pct"] = pct(len(t), len(df))
    A["users"] = sorted(t.user_id.unique())
    A["prompt_tokens"] = int(t.prompt_tokens.sum())
    A["completion_tokens"] = int(t.completion_tokens.sum())
    A["total_tokens"] = int(t.total_tokens.sum())
    A["share_of_all_tokens_pct"] = pct(t.total_tokens.sum(), df.total_tokens.sum())
    A["model"] = sorted(t.model.unique())
    A["failed"] = int((~t.ok).sum())
    A["latency_ms"] = {"min": int(t.latency_ms.min()), "median": float(t.latency_ms.median()),
                       "p95": pctile(t.latency_ms, 95), "max": int(t.latency_ms.max())}
    A["prompt_tokens_range"] = [int(t.prompt_tokens.min()), int(t.prompt_tokens.max())]
    A["completion_tokens_mean"] = round(float(t.completion_tokens.mean()), 1)
    A["unique_hashes"] = int(t.request_hash.nunique())
    t["interval_s"] = t.groupby(["user_id", "course_id"]).ts.diff().dt.total_seconds()
    iv = t.interval_s.dropna()
    A["intervals_total"] = int(len(iv))
    A["interval_median_ms"] = round(float(iv.median()) * 1000, 0)
    A["intervals_le_2s"] = int((iv <= 2).sum())
    A["intervals_le_1s"] = int((iv <= 1).sum())
    A["intervals_lt_500ms"] = int((iv < 0.5).sum())
    A["interval_p95_s"] = round(pctile(iv, 95), 3)
    new_burst = t.interval_s.isna() | (t.interval_s > BURST_GAP_S)
    t["burst_no"] = new_burst.groupby([t.user_id, t.course_id]).cumsum()
    t["burst_id"] = t.user_id + "|" + t.course_id + "|" + t.burst_no.astype(str)
    b = t.groupby("burst_id").agg(user_id=("user_id", "first"), calls=("request_id", "count"),
                                  t0=("ts", "min"), t1=("ts", "max"), line0=("source_line", "min"),
                                  prompt_tokens=("prompt_tokens", "sum"))
    b["duration_s"] = (b.t1 - b.t0).dt.total_seconds()
    A["bursts"] = int(len(b))
    A["burst_gap_threshold_s"] = BURST_GAP_S
    A["burst_calls"] = {"min": int(b.calls.min()), "median": float(b.calls.median()),
                        "mean": round(float(b.calls.mean()), 1), "max": int(b.calls.max())}
    A["burst_duration_s"] = {"median": float(b.duration_s.median()), "max": float(b.duration_s.max())}
    A["bursts_by_user"] = b.groupby("user_id").agg(bursts=("calls", "count"), calls=("calls", "sum")).to_dict("index")
    within = t[t.interval_s.notna() & (t.interval_s <= BURST_GAP_S)]
    A["within_burst_intervals"] = int(len(within))
    A["within_burst_interval_median_ms"] = round(float(within.interval_s.median()) * 1000, 0)
    A["within_burst_le_2s"] = int((within.interval_s <= 2).sum())
    A["within_burst_le_2s_pct"] = pct((within.interval_s <= 2).sum(), len(within), 1)
    # prompt-token growth inside a burst (would be expected if each call carried a longer partial title)
    t["pos"] = t.groupby("burst_id").cumcount()
    slopes = []
    for _, g in t.groupby("burst_id"):
        if len(g) >= 5:
            slopes.append(np.polyfit(g.pos.values, g.prompt_tokens.values, 1)[0])
    A["prompt_token_slope_per_call_mean"] = round(float(np.mean(slopes)), 3)
    A["bursts_with_positive_slope"] = int(sum(s > 0 for s in slopes))
    A["bursts_slope_tested"] = len(slopes)
    A["prompt_tokens_first_call_mean"] = round(float(t[t.pos == 0].prompt_tokens.mean()), 1)
    A["prompt_tokens_last_call_mean"] = round(float(t.sort_values("pos").groupby("burst_id").tail(1).prompt_tokens.mean()), 1)
    # in-flight overlap / out-of-order (assumes timestamp = request start)
    t["prev_lat_ms"] = t.groupby("burst_id").latency_ms.shift(1)
    t["end"] = t.ts + pd.to_timedelta(t.latency_ms, unit="ms")
    t["prev_end"] = t.groupby("burst_id").end.shift(1)
    inb = t.interval_s.notna() & (t.interval_s <= BURST_GAP_S)
    A["calls_issued_while_previous_in_flight"] = int((inb & (t.interval_s * 1000 < t.prev_lat_ms)).sum())
    A["calls_issued_while_previous_in_flight_pct"] = pct(A["calls_issued_while_previous_in_flight"], A["within_burst_intervals"], 1)
    A["out_of_order_completions"] = int((inb & (t.end < t.prev_end)).sum())
    A["out_of_order_pct"] = pct(A["out_of_order_completions"], A["within_burst_intervals"], 1)
    # savings if one call per burst (the final call) survives a debounce
    last = t.sort_values("pos").groupby("burst_id").tail(1)
    A["calls_if_one_per_burst"] = int(len(last))
    A["calls_avoidable"] = int(len(t) - len(last))
    A["calls_avoidable_pct_of_title"] = pct(A["calls_avoidable"], len(t), 1)
    A["calls_avoidable_pct_of_all_requests"] = pct(A["calls_avoidable"], len(df), 1)
    A["tokens_avoidable"] = int(t.total_tokens.sum() - last.total_tokens.sum())
    A["tokens_avoidable_pct_of_all"] = pct(A["tokens_avoidable"], df.total_tokens.sum())
    # coupling with quiz_generation
    q = df[df.feature == "quiz_generation"]
    A["quiz_generation_calls"] = int(len(q))
    A["quiz_generation_unique_objects"] = int(q.object_id.nunique())
    A["bursts_vs_quiz_objects_ratio"] = round(A["bursts"] / q.object_id.nunique(), 2)
    print(f"  requests {A['requests']} ({A['share_of_all_requests_pct']}% of all) | tokens {A['total_tokens']:,} ({A['share_of_all_tokens_pct']}%)")
    print(f"  intervals: n={A['intervals_total']} median={A['interval_median_ms']:.0f} ms, <=2s: {A['intervals_le_2s']}")
    print(f"  bursts (gap>{BURST_GAP_S:.0f}s): {A['bursts']}  calls/burst {A['burst_calls']}  duration {A['burst_duration_s']}")
    print(f"  prompt-token slope per call (mean): {A['prompt_token_slope_per_call_mean']}  positive in {A['bursts_with_positive_slope']}/{A['bursts_slope_tested']}")
    print(f"  in-flight overlap: {A['calls_issued_while_previous_in_flight']} ({A['calls_issued_while_previous_in_flight_pct']}%)  out-of-order: {A['out_of_order_completions']}")
    print(f"  avoidable if 1 call/burst: {A['calls_avoidable']} calls, {A['tokens_avoidable']:,} tokens")
    tables["title_suggest_bursts"] = b.reset_index()
    return A, t


# --------------------------------------------------------------------------- #
# 5. Lead B: u_system assistant calls
# --------------------------------------------------------------------------- #
def system_assistant(df, sys_users, tables):
    section("5. LEAD B - u_system ASSISTANT CALLS")
    B = {}
    s = df[df.user_id.isin(sys_users)].sort_values("source_line").copy()
    B["requests"] = int(len(s))
    B["features"] = sorted(s.feature.unique())
    B["courses"] = sorted(s.course_id.unique())
    B["unique_hashes"] = sorted(s.request_hash.unique())
    B["prompt_tokens_values"] = sorted(int(x) for x in s.prompt_tokens.unique())
    B["completion_tokens_values"] = sorted(int(x) for x in s.completion_tokens.unique())
    B["cached_tokens_values"] = sorted(int(x) for x in s.cached_tokens.unique())
    B["statuses"] = s.status.value_counts().to_dict()
    B["model"] = sorted(s.model.unique())
    B["object_id_null"] = int(s.object_id.isna().sum())
    B["line_min"], B["line_max"] = int(s.source_line.min()), int(s.source_line.max())
    B["total_tokens"] = int(s.total_tokens.sum())
    B["prompt_tokens"] = int(s.prompt_tokens.sum())
    B["completion_tokens"] = int(s.completion_tokens.sum())
    B["share_of_all_tokens_pct"] = pct(B["total_tokens"], df.total_tokens.sum())
    B["share_of_all_requests_pct"] = pct(len(s), len(df))
    asst = df[df.feature == "assistant"]
    B["assistant_requests_total"] = int(len(asst))
    B["share_of_assistant_requests_pct"] = pct(len(s), len(asst))
    B["share_of_assistant_tokens_pct"] = pct(s.total_tokens.sum(), asst.total_tokens.sum())
    B["latency_ms"] = {"min": int(s.latency_ms.min()), "median": float(s.latency_ms.median()),
                       "max": int(s.latency_ms.max())}
    s["date"] = s.ts.dt.strftime("%Y-%m-%d")
    s["gap_s"] = s.ts.diff().dt.total_seconds()
    s["burst_start"] = s.gap_s.isna() | (s.gap_s > 3600)
    s["burst_no"] = s.burst_start.cumsum()
    d = s.groupby("date").agg(calls=("request_id", "count"), first=("ts", "min"), last=("ts", "max"),
                              line0=("source_line", "min"), line1=("source_line", "max"))
    d["duration_s"] = (d["last"] - d["first"]).dt.total_seconds()
    B["daily_calls"] = d.calls.to_dict()
    B["daily_calls_min"], B["daily_calls_max"] = int(d.calls.min()), int(d.calls.max())
    B["daily_duration_s"] = d.duration_s.to_dict()
    B["daily_first_time_utc"] = {k: v.strftime("%H:%M:%S") for k, v in d["first"].items()}
    ingap = s.gap_s[~s.burst_start]
    B["in_burst_interval_s_counts"] = {str(int(k)): int(v) for k, v in ingap.value_counts().items()}
    B["in_burst_intervals"] = int(len(ingap))
    # relationship to the rest of the platform: earliest non-system row each date
    other = df[~df.user_id.isin(sys_users)].copy()
    other["date"] = other.ts.dt.strftime("%Y-%m-%d")
    first_other = other.groupby("date").ts.min()
    B["first_other_activity_utc_by_date"] = {k: v.strftime("%H:%M:%S") for k, v in first_other.items()}
    quiet = other[(other.ts.dt.hour >= 1) & (other.ts.dt.hour <= 7)]
    B["non_system_requests_01_to_0759_utc"] = int(len(quiet))
    B["system_requests_01_to_0759_utc"] = int(((s.ts.dt.hour >= 1) & (s.ts.dt.hour <= 7)).sum())
    B["system_requests_outside_02h_utc"] = int((s.ts.dt.hour != 2).sum())
    B["burst_start_second_all_zero"] = bool(((d["first"].dt.minute == 7) & (d["first"].dt.second == 0)).all())
    B["prof_assistant_hours_utc"] = sorted(int(h) for h in asst[~asst.user_id.isin(sys_users)].ts.dt.hour.unique())
    B["prof_assistant_requests"] = int(len(asst) - len(s))
    B["prof_assistant_per_professor"] = asst[~asst.user_id.isin(sys_users)].user_id.value_counts().to_dict()
    B["prof_assistant_hash_dups"] = int(asst[~asst.user_id.isin(sys_users)].request_hash.duplicated().sum())
    B["prof_assistant_prompt_tokens_range"] = [int(asst[~asst.user_id.isin(sys_users)].prompt_tokens.min()),
                                                int(asst[~asst.user_id.isin(sys_users)].prompt_tokens.max())]
    print(f"  requests {B['requests']} | hashes {B['unique_hashes']} | tokens/call {B['prompt_tokens_values']}+{B['completion_tokens_values']} | cached {B['cached_tokens_values']}")
    print(f"  daily calls {B['daily_calls']}  durations(s) {B['daily_duration_s']}")
    print(f"  in-burst intervals {B['in_burst_interval_s_counts']}")
    print(f"  total tokens {B['total_tokens']:,} ({B['share_of_all_tokens_pct']}% of all)")
    print(f"  non-system requests 01:00-07:59 UTC: {B['non_system_requests_01_to_0759_utc']}; system requests in that window: {B['system_requests_01_to_0759_utc']}")
    tables["system_assistant_daily"] = d.reset_index()
    return B, s


# --------------------------------------------------------------------------- #
# 6. Independent observations
# --------------------------------------------------------------------------- #
def other_observations(df, prof_users, tables):
    section("6. INDEPENDENT OBSERVATIONS")
    O = {}
    # --- cached tokens ---
    O["cached_tokens_nonzero_rows"] = int((df.cached_tokens != 0).sum())
    O["repeat_hash_rows_with_same_tokens_as_an_earlier_row"] = int(
        df.duplicated(["request_hash", "prompt_tokens", "completion_tokens"]).sum())
    # --- grading concurrency ---
    g = df[(df.feature == "grading") & df.ok].sort_values(["object_id", "ts", "source_line"]).copy()
    g["end"] = g.ts + pd.to_timedelta(g.latency_ms, unit="ms")
    g["prev_end"] = g.groupby("object_id").end.shift(1)
    g["prev_lat"] = g.groupby("object_id").latency_ms.shift(1)
    g["gap"] = g.groupby("object_id").ts.diff().dt.total_seconds()
    trans = g.gap.notna()
    O["grading_ok_transitions"] = int(trans.sum())
    O["grading_transitions_start_overlaps_prev_call_start_sem"] = int((trans & (g.gap * 1000 < g.prev_lat)).sum())
    O["grading_transitions_overlap_end_sem"] = int((trans & (g.gap * 1000 < g.latency_ms)).sum())
    O["grading_same_second_ok_pairs"] = int((trans & (g.gap == 0)).sum())
    O["grading_ok_gap_s"] = {"median": float(g.gap.median()), "p95": pctile(g.gap.dropna(), 95),
                             "max": float(g.gap.max())}
    mx = {}
    for oid, r in g.groupby("object_id"):
        ev = [(a, 1) for a in r.ts] + [(b, -1) for b in r.end]
        ev.sort(key=lambda x: (x[0], x[1]))
        c = peak = 0
        for _, d in ev:
            c += d
            peak = max(peak, c)
        mx[oid] = peak
    O["grading_peak_inflight_per_run"] = {"min": int(min(mx.values())), "median": float(np.median(list(mx.values()))),
                                          "max": int(max(mx.values())),
                                          "distribution": {str(k): int(v) for k, v in pd.Series(mx).value_counts().sort_index().items()}}
    same = g[trans & (g.gap == 0)]
    # --- tutor threads ---
    t = df[df.feature == "tutor"].sort_values("source_line").copy()
    th = t.groupby("object_id").agg(calls=("ok", "count"), courses=("course_id", "nunique"), users=("user_id", "nunique"))
    O["tutor_calls"] = int(len(t))
    O["tutor_threads"] = int(len(th))
    O["tutor_threads_multi_call"] = int((th.calls > 1).sum())
    O["tutor_threads_multi_course"] = int((th.courses > 1).sum())
    O["tutor_threads_multi_user"] = int((th.users > 1).sum())
    O["tutor_threads_2_courses"] = int((th.courses == 2).sum())
    O["tutor_threads_3_courses"] = int((th.courses == 3).sum())
    t["pos"] = t.groupby("object_id").cumcount()
    t["first_course"] = t.groupby("object_id").course_id.transform("first")
    fu = t[t.pos > 0]
    O["tutor_followup_calls"] = int(len(fu))
    O["tutor_followups_in_different_course_than_first"] = int((fu.course_id != fu.first_course).sum())
    O["tutor_followups_diff_course_pct"] = pct((fu.course_id != fu.first_course).sum(), len(fu), 1)
    t["prev_ts"] = t.groupby("object_id").ts.shift(1)
    t["prev_course"] = t.groupby("object_id").course_id.shift(1)
    sw = t[(t.pos > 0) & (t.course_id != t.prev_course)]
    O["tutor_course_switch_gap_median_h"] = round(float((sw.ts - sw.prev_ts).dt.total_seconds().median()) / 3600, 2)
    # --- hash semantics ---
    O["tutor_unique_hashes"] = int(t.request_hash.nunique())
    O["tutor_hashes_per_course"] = t.groupby("course_id").request_hash.nunique().to_dict()
    hg = t.groupby("request_hash").agg(users=("user_id", "nunique"), n=("ok", "count"), courses=("course_id", "nunique"),
                                       p_tok=("prompt_tokens", "nunique"))
    O["tutor_hash_groups_users_min_max"] = [int(hg.users.min()), int(hg.users.max())]
    O["tutor_hash_groups_span_multiple_courses"] = int((hg.courses > 1).sum())
    O["tutor_hash_groups_with_identical_prompt_tokens"] = int((hg.p_tok == 1).sum())
    t["prev_same_user_hash_s"] = t.groupby(["user_id", "request_hash"]).ts.diff().dt.total_seconds()
    rep = t.prev_same_user_hash_s.dropna()
    O["tutor_same_user_same_hash_repeats"] = int(len(rep))
    O["tutor_same_user_repeat_min_gap_s"] = float(rep.min())
    O["tutor_same_user_repeat_under_60s"] = int((rep < 60).sum())
    O["tutor_min_gap_between_student_calls_s"] = float(t.groupby("user_id").ts.diff().dt.total_seconds().min())
    q = df[(df.feature == "quiz_generation")]
    qh = q[q.ok].groupby("request_hash").agg(objects=("object_id", "nunique"), users=("user_id", "nunique"))
    O["quiz_ok_unique_hashes"] = int(len(qh))
    O["quiz_ok_calls"] = int(q.ok.sum())
    O["quiz_hashes_shared_by_multiple_quizzes"] = int((qh.objects > 1).sum())
    O["quiz_hashes_shared_by_multiple_professors"] = int((qh.users > 1).sum())
    qq = q[q.ok].groupby("request_hash").agg(p=("prompt_tokens", "nunique"))
    O["quiz_shared_hash_groups_with_differing_prompt_tokens"] = int(
        (q[q.ok].groupby("request_hash").prompt_tokens.nunique() > 1).sum())
    # tutor volume by hour (flat?)
    th_h = t.groupby(t.ts.dt.hour).size()
    O["tutor_calls_by_hour_min_max"] = [int(th_h[th_h.index >= 8].min()), int(th_h[th_h.index >= 8].max())]
    print(f"  cached_tokens != 0 rows: {O['cached_tokens_nonzero_rows']}")
    print(f"  grading: transitions {O['grading_ok_transitions']}, overlapping(start sem) {O['grading_transitions_start_overlaps_prev_call_start_sem']}, "
          f"overlapping(end sem) {O['grading_transitions_overlap_end_sem']}, same-second {O['grading_same_second_ok_pairs']}, peak in-flight {O['grading_peak_inflight_per_run']}")
    print(f"  tutor threads {O['tutor_threads']} (multi-call {O['tutor_threads_multi_call']}), multi-course {O['tutor_threads_multi_course']}, "
          f"follow-ups in a different course {O['tutor_followups_in_different_course_than_first']}/{O['tutor_followup_calls']}")
    print(f"  tutor hashes {O['tutor_unique_hashes']} ({O['tutor_hashes_per_course']}); same-user repeats {O['tutor_same_user_same_hash_repeats']} min gap {O['tutor_same_user_repeat_min_gap_s']} s")
    print(f"  quiz hashes shared by multiple quizzes: {O['quiz_hashes_shared_by_multiple_quizzes']} of {O['quiz_ok_unique_hashes']}")
    return O, same, t


# --------------------------------------------------------------------------- #
# 7. evidence.csv
# --------------------------------------------------------------------------- #
EVIDENCE_COLS = ["finding_id", "role", "pair_id", "feature", "user_id", "course_id", "object_id", "model",
                 "request_id", "timestamp", "request_hash", "status", "latency_ms", "prompt_tokens",
                 "completion_tokens", "cached_tokens", "source_line", "partner_source_line",
                 "delta_to_partner_s", "burst_id", "interval_ms", "evidence_description"]


def build_evidence(df, pairs, title_t, sys_s, same_pairs, tutor_t):
    ev = []

    def base(r, fid, role, desc, **extra):
        d = {"finding_id": fid, "role": role, "feature": r["feature"], "user_id": r["user_id"],
             "course_id": r["course_id"], "object_id": r["object_id"] if isinstance(r["object_id"], str) else "",
             "model": r["model"], "request_id": r["request_id"], "timestamp": r["timestamp"],
             "request_hash": r["request_hash"], "status": r["status"], "latency_ms": int(r["latency_ms"]),
             "prompt_tokens": int(r["prompt_tokens"]), "completion_tokens": int(r["completion_tokens"]),
             "cached_tokens": int(r["cached_tokens"]), "source_line": int(r["source_line"]),
             "evidence_description": desc}
        d.update(extra)
        ev.append(d)

    byline = df.set_index("source_line")
    # F1 - primary
    for p in pairs.itertuples():
        f = byline.loc[p.source_line_f].to_dict(); f["source_line"] = p.source_line_f
        s = byline.loc[p.source_line_s].to_dict(); s["source_line"] = p.source_line_s
        base(f, "F1", "failed_attempt",
             f"{p.status_f} after {p.latency_ms_f} ms; identical-key successful sibling follows {p.dt_s:.3f}s later (line {p.source_line_s})",
             pair_id=p.pair_id, partner_source_line=p.source_line_s, delta_to_partner_s=round(p.dt_s, 3))
        base(s, "F1", "successful_sibling",
             f"ok in {p.latency_ms_s} ms; same hash/user/course/object/tokens as failed row (line {p.source_line_f}); {p.dt_s:.3f}s after it",
             pair_id=p.pair_id, partner_source_line=p.source_line_f, delta_to_partner_s=round(p.dt_s, 3))
    # F2 - title_suggest
    for r in title_t.sort_values("source_line").itertuples():
        d = df.loc[df.source_line == r.source_line].iloc[0].to_dict()
        iv = "" if pd.isna(r.interval_s) else int(round(r.interval_s * 1000))
        base(d, "F2", "title_suggest_call",
             f"position {r.pos + 1} in burst; interval from previous call by same professor/course shown (ms)",
             burst_id=r.burst_id, interval_ms=iv)
    # F3 - u_system
    prev = None
    for r in sys_s.itertuples():
        d = df.loc[df.source_line == r.source_line].iloc[0].to_dict()
        iv = "" if pd.isna(r.gap_s) or r.gap_s > 3600 else int(round(r.gap_s * 1000))
        base(d, "F3", "system_assistant_call",
             "u_system assistant call; identical hash, 2048/512 tokens, cached_tokens=0", interval_ms=iv,
             burst_id=r.date)
    # F4 - tutor threads spanning courses
    th = tutor_t.groupby("object_id").course_id.nunique()
    multi = set(th[th > 1].index)
    for r in tutor_t[tutor_t.object_id.isin(multi)].sort_values("source_line").itertuples():
        d = df.loc[df.source_line == r.source_line].iloc[0].to_dict()
        courses = sorted(tutor_t[tutor_t.object_id == r.object_id].course_id.unique())
        base(d, "F4", "tutor_thread_call",
             f"thread {r.object_id} appears under {len(courses)} courses: {'/'.join(courses)}")
    # F5 - same-second grading OK pairs
    ids = []
    for r in same_pairs.itertuples():
        prev = df[(df.object_id == r.object_id) & df.ok & (df.ts == r.ts) & (df.source_line != r.source_line)]
        for _, pr in prev.iterrows():
            ids.append((r.source_line, int(pr.source_line)))
    seen = set()
    for a, b in ids:
        for ln, partner in ((a, b), (b, a)):
            if (ln, partner) in seen:
                continue
            seen.add((ln, partner))
            d = df.loc[df.source_line == ln].iloc[0].to_dict()
            base(d, "F5", "grading_same_second_call",
                 "two successful grading calls in the same run share one timestamp second (cannot be strictly sequential)",
                 partner_source_line=partner, delta_to_partner_s=0.0)
    out = pd.DataFrame(ev)
    for c in EVIDENCE_COLS:
        if c not in out:
            out[c] = ""
    return out[EVIDENCE_COLS]


# --------------------------------------------------------------------------- #
# 8. Charts
# --------------------------------------------------------------------------- #
def style_axes(ax, grid_axis="y"):
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color("#bdbdbd")
        ax.spines[sp].set_linewidth(0.8)
    ax.tick_params(colors=INK2, labelsize=8, length=3, width=0.8, color="#bdbdbd")
    ax.set_axisbelow(True)
    if grid_axis:
        ax.grid(axis=grid_axis, color=GRID, linewidth=0.8, linestyle="-")
    ax.xaxis.label.set_color(INK2)
    ax.yaxis.label.set_color(INK2)
    ax.title.set_color(INK)


def chart_volume_vs_tokens(df, U, outdir):
    feat = pd.DataFrame(U["feature_summary"]).T
    order = ["grading", "tutor", "title_suggest", "assistant", "quiz_generation"]
    feat = feat.loc[order]
    labels = {"grading": "grading (Pro)", "tutor": "tutor (Flash)", "title_suggest": "title_suggest (Flash)",
              "assistant": "assistant (Flash)", "quiz_generation": "quiz_generation (Pro)"}
    fig, ax = plt.subplots(figsize=(7.0, 2.7), dpi=200)
    y = np.arange(len(order))[::-1]
    h = 0.30
    rq = feat.share_requests_pct.astype(float).values
    tk = feat.share_tokens_pct.astype(float).values
    ax.barh(y + h / 2 + 0.02, rq, height=h, color=BLUE, label="share of requests", zorder=3)
    ax.barh(y - h / 2 - 0.02, tk, height=h, color=ORANGE, label="share of tokens", zorder=3)
    for yy, a, b in zip(y, rq, tk):
        ax.text(a + 0.8, yy + h / 2 + 0.02, f"{a:.1f}%", va="center", fontsize=7.5, color=INK)
        ax.text(b + 0.8, yy - h / 2 - 0.02, f"{b:.1f}%", va="center", fontsize=7.5, color=INK)
    ax.set_yticks(y)
    ax.set_yticklabels([labels[o] for o in order], fontsize=8.5, color=INK)
    ax.set_xlim(0, 78)
    ax.set_xlabel("% of all 3,820 requests / 9,348,132 tokens", fontsize=8)
    style_axes(ax, "x")
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    ax.legend(loc="lower right", frameon=False, fontsize=8, labelcolor=INK)
    fig.tight_layout()
    p = outdir / "charts" / "fig1_requests_vs_tokens_by_feature.png"
    fig.savefig(p)
    plt.close(fig)
    return p


def chart_primary(df, P, pairs, outdir):
    fig = plt.figure(figsize=(7.0, 5.2), dpi=200)
    gs = fig.add_gridspec(2, 2, height_ratios=[1, 1.3], hspace=0.66, wspace=0.28)
    # (a) delta-t histogram
    ax = fig.add_subplot(gs[0, 0])
    bins = np.arange(0.10, 0.425, 0.025)
    ax.hist(pairs.dt_s, bins=bins, color=BLUE, edgecolor="white", linewidth=1.5, zorder=3)
    ax.set_xlabel("sibling timestamp minus failed timestamp (s)", fontsize=8)
    ax.set_ylabel("pairs (n = 84)", fontsize=8)
    ax.set_title("(a) Gap between failed row and sibling", fontsize=8.5, loc="left", fontweight="bold")
    style_axes(ax, "y")
    ax.set_xlim(0.1, 0.4)
    # (b) latency distributions
    ax = fig.add_subplot(gs[0, 1])
    okp = df[(df.model == "gemini-2.5-pro") & df.ok].latency_ms / 1000.0
    fl = df[~df.ok].latency_ms / 1000.0
    bins = np.arange(0, 33, 1.0)
    ax.hist(okp, bins=bins, color=BLUE, edgecolor="white", linewidth=0.8, zorder=3, label="successful Pro calls (938)")
    ax.hist(fl, bins=bins, color=RED, edgecolor="white", linewidth=0.8, zorder=3, label="failed attempts (84)")
    ax.set_xlabel("call latency (s)", fontsize=8)
    ax.set_ylabel("calls", fontsize=8)
    ax.set_title("(b) Latency: failures cluster at 28-31 s", fontsize=8.5, loc="left", fontweight="bold")
    ax.legend(frameon=False, fontsize=7, loc="upper right", labelcolor=INK)
    style_axes(ax, "y")
    # (c),(d) Gantt
    sel = pairs.iloc[::4].reset_index(drop=True)      # every 4th pair, chronological (21 pairs)
    for j, (sem, title) in enumerate((("S", "(c) If every timestamp = request START"),
                                      ("E", "(d) If every timestamp = request END"))):
        ax = fig.add_subplot(gs[1, j])
        for i, r in sel.iterrows():
            yy = len(sel) - i
            fl_s = r.latency_ms_f / 1000.0
            sb_s = r.latency_ms_s / 1000.0
            if sem == "S":
                ax.barh(yy + 0.2, fl_s, left=0, height=0.34, color=RED, zorder=3)
                ax.barh(yy - 0.2, sb_s, left=r.dt_s, height=0.34, color=BLUE, zorder=3)
            else:
                ax.barh(yy + 0.2, fl_s, left=-fl_s, height=0.34, color=RED, zorder=3)
                ax.barh(yy - 0.2, sb_s, left=r.dt_s - sb_s, height=0.34, color=BLUE, zorder=3)
        ax.axvline(0, color=INK, linewidth=0.9, zorder=4)
        ax.set_yticks([])
        ax.set_xlabel("seconds relative to the failed row's timestamp", fontsize=8)
        ax.set_title(title, fontsize=8.5, loc="left", fontweight="bold")
        ax.set_xlim((-1, 32) if sem == "S" else (-32, 17))
        style_axes(ax, "x")
        ax.spines["left"].set_visible(False)
        if j == 0:
            ax.set_ylabel("21 of 84 pairs (every 4th, chronological)", fontsize=7.5)
    h1 = plt.Rectangle((0, 0), 1, 1, color=RED)
    h2 = plt.Rectangle((0, 0), 1, 1, color=BLUE)
    fig.legend([h1, h2], ["failed attempt (timeout / error_500)", "successful sibling row"], loc="lower center",
               ncol=2, frameon=False, fontsize=8, labelcolor=INK, bbox_to_anchor=(0.5, 0.0))
    fig.subplots_adjust(top=0.95, bottom=0.15, left=0.07, right=0.98)
    p = outdir / "charts" / "fig2_failed_attempt_vs_sibling.png"
    fig.savefig(p)
    plt.close(fig)
    return p


def chart_title(t, A, outdir):
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 2.5), dpi=200, gridspec_kw={"wspace": 0.28})
    ax = axs[0]
    iv = (t.interval_s.dropna() * 1000)
    iv = iv[iv <= BURST_GAP_S * 1000]
    ax.hist(iv.clip(upper=3000), bins=np.arange(0, 3100, 100), color=BLUE, edgecolor="white", linewidth=1.0, zorder=3)
    med = A["within_burst_interval_median_ms"]
    ax.axvline(med, color=INK, linewidth=1.0, zorder=4)
    ax.text(med + 60, ax.get_ylim()[1] * 0.92, f"within-burst median {med:.0f} ms", fontsize=7.5, color=INK, va="top")
    ax.set_xlabel("ms since previous call (same professor/course); >3 s clipped into last bin", fontsize=7.2)
    ax.set_ylabel("calls", fontsize=8)
    ax.set_title("(a) Gap between consecutive calls", fontsize=8.5, loc="left", fontweight="bold")
    style_axes(ax, "y")
    ax = axs[1]
    bs = t.groupby("burst_id").size()
    vc = bs.value_counts().sort_index()
    ax.bar(vc.index, vc.values, width=0.7, color=BLUE, zorder=3)
    ax.set_xlabel("calls in one burst (a burst ends after a >10 s pause)", fontsize=7.5)
    ax.set_ylabel("bursts", fontsize=8)
    ax.set_title(f"(b) {len(bs)} bursts, median {A['burst_calls']['median']:.0f} calls each", fontsize=8.5,
                 loc="left", fontweight="bold")
    style_axes(ax, "y")
    fig.subplots_adjust(left=0.07, right=0.99, bottom=0.2, top=0.88)
    p = outdir / "charts" / "fig3_title_suggest_cadence.png"
    fig.savefig(p)
    plt.close(fig)
    return p


def chart_system(s, B, outdir):
    fig, axs = plt.subplots(1, 2, figsize=(7.0, 2.1), dpi=200, gridspec_kw={"wspace": 0.30, "width_ratios": [1, 1.5]})
    ax = axs[0]
    d = s.groupby("date").size()
    x = np.arange(len(d))
    ax.bar(x, d.values, width=0.6, color=BLUE, zorder=3)
    for xi, v in zip(x, d.values):
        ax.text(xi, v + 0.6, str(v), ha="center", fontsize=7.5, color=INK)
    ax.set_xticks(x)
    ax.set_xticklabels([k[5:] for k in d.index], fontsize=7.5)
    ax.set_ylim(0, 18)
    ax.set_ylabel("u_system calls", fontsize=8)
    ax.set_xlabel("UTC date (2026)", fontsize=8)
    ax.set_title("(a) Calls per day", fontsize=8.5, loc="left", fontweight="bold")
    style_axes(ax, "y")
    ax = axs[1]
    for i, (date, g) in enumerate(s.groupby("date")):
        off = (g.ts - g.ts.min()).dt.total_seconds()
        ax.scatter(off, np.full(len(off), i), s=22, color=BLUE, edgecolor="white", linewidth=1.0, zorder=3)
    ax.set_yticks(range(len(d)))
    ax.set_yticklabels([k[5:] for k in d.index], fontsize=7.5)
    ax.invert_yaxis()
    ax.set_xlabel("seconds since first call of the day's burst", fontsize=8)
    ax.set_title("(b) Bursts start 02:07:00Z; one call / 11 s", fontsize=8.5, loc="left", fontweight="bold")
    style_axes(ax, "x")
    ax.spines["left"].set_visible(False)
    ax.tick_params(axis="y", length=0)
    fig.subplots_adjust(left=0.07, right=0.99, bottom=0.25, top=0.86, wspace=0.30)
    p = outdir / "charts" / "fig4_system_assistant_daily.png"
    fig.savefig(p)
    plt.close(fig)
    return p


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", help="ZIP, folder, or api_calls.jsonl (default: auto-discover)")
    ap.add_argument("--outdir", help="where to write outputs (default: folder of this script)")
    args = ap.parse_args()
    script_dir = Path(__file__).resolve().parent
    src = Path(args.input).expanduser() if args.input else find_default_input(script_dir)
    outdir = Path(args.outdir).expanduser() if args.outdir else script_dir
    (outdir / "charts").mkdir(parents=True, exist_ok=True)
    (outdir / "analysis_output" / "tables").mkdir(parents=True, exist_ok=True)

    df, rows, info = load_records(src)
    print(f"Input: {info['input']}  ({info['bytes']:,} bytes, sha256 {info['sha256'][:16]}...)")
    tables = {}
    metrics = {"input": {k: v for k, v in info.items() if k != "parse_errors"}}

    V, prof_users, stu_users, sys_users = validate(df, rows, info)
    metrics["validation"] = V
    metrics["usage"] = usage(df, prof_users, sys_users, tables)
    P, pairs = primary_finding(df, tables)
    metrics["primary"] = P
    A, title_t = title_suggest(df, tables)
    metrics["title_suggest"] = A
    B, sys_s = system_assistant(df, sys_users, tables)
    metrics["system_assistant"] = B
    O, same_pairs, tutor_t = other_observations(df, prof_users, tables)
    metrics["other"] = O

    section("7. WRITING OUTPUTS")
    ev = build_evidence(df, pairs, title_t, sys_s, same_pairs, tutor_t)
    ev.to_csv(outdir / "evidence.csv", index=False)
    print(f"  evidence.csv: {len(ev)} rows  {ev.finding_id.value_counts().sort_index().to_dict()}")
    metrics["evidence_rows_by_finding"] = {k: int(v) for k, v in ev.finding_id.value_counts().sort_index().items()}
    for name, tb in tables.items():
        tb.to_csv(outdir / "analysis_output" / "tables" / f"{name}.csv", index=False)
    chart_volume_vs_tokens(df, metrics["usage"], outdir)
    chart_primary(df, P, pairs, outdir)
    chart_title(title_t, A, outdir)
    chart_system(sys_s, B, outdir)
    print("  charts: fig1..fig4 written to", outdir / "charts")
    with open(outdir / "analysis_output" / "metrics.json", "w") as fh:
        json.dump(py(metrics), fh, indent=2, sort_keys=True, default=str)
    print("  metrics.json written")
    print("\nDONE. The input file was only read, never modified.")


if __name__ == "__main__":
    main()
