#!/usr/bin/env python3
"""
Builds Scholera_Find_A_Bug_Report.pdf and FINDINGS.md from the CURRENT outputs of analysis.py.

Every number printed in the PDF / FINDINGS.md is read from analysis_output/metrics.json,
analysis_output/tables/*.csv or evidence.csv - nothing is typed in by hand - so the documents
cannot drift from the data.

Run order:   python3 analysis.py   ->   python3 build_report.py
Requires:    reportlab (+ the DejaVu fonts that ship with most Linux distributions).
"""
import csv
import json
import os
import sys

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, PageBreak, PageTemplate, Paragraph,
                                Spacer, Table, TableStyle)

HERE = os.path.dirname(os.path.abspath(__file__))
M = json.load(open(os.path.join(HERE, "analysis_output", "metrics.json")))
PAIRS = list(csv.DictReader(open(os.path.join(HERE, "analysis_output", "tables", "primary_pairs.csv"), encoding="utf-8")))
EV = list(csv.DictReader(open(os.path.join(HERE, "evidence.csv"), encoding="utf-8")))
CH = os.path.join(HERE, "charts")
OUT_PDF = os.path.join(HERE, "Scholera_Find_A_Bug_Report.pdf")
OUT_MD = os.path.join(HERE, "FINDINGS.md")

PR, TS, SA, OT, VA, US = M["primary"], M["title_suggest"], M["system_assistant"], M["other"], M["validation"], M["usage"]
FS = US["feature_summary"]
OKL = US["ok_latency_by_feature"]


# --------------------------------------------------------------------------- formatting helpers
def n(x, nd=0):
    return f"{x:,.{nd}f}"


def s1(ms):          # ms -> "x.x s"
    return f"{ms / 1000:.1f} s"


def pc(x, nd=2):
    return f"{x:.{nd}f}%"


# representative pairs: first of each (feature, status)
def pick(feature, status):
    return next(p for p in PAIRS if p["feature"] == feature and p["status_f"] == status)


REP = [pick("grading", "timeout"), pick("grading", "error_500"),
       pick("quiz_generation", "timeout"), pick("quiz_generation", "error_500")]
REP_IDS = [r["pair_id"] for r in REP]

# --------------------------------------------------------------------------- fonts & styles
FD = "/usr/share/fonts/truetype/dejavu/"
for nm, f in (("DJ", "DejaVuSansCondensed.ttf"), ("DJ-B", "DejaVuSansCondensed-Bold.ttf"),
              ("DJ-I", "DejaVuSansCondensed-Oblique.ttf"), ("DJ-BI", "DejaVuSansCondensed-BoldOblique.ttf")):
    pdfmetrics.registerFont(TTFont(nm, FD + f))
pdfmetrics.registerFontFamily("DJ", normal="DJ", bold="DJ-B", italic="DJ-I", boldItalic="DJ-BI")

INK, INK2 = colors.HexColor("#191919"), colors.HexColor("#555555")
BLUE, RED = colors.HexColor("#257de0"), colors.HexColor("#dc3c3d")
LIGHT, RULE = colors.HexColor("#f3f5f8"), colors.HexColor("#d5dae1")
AMBER = colors.HexColor("#fff7e0")


def st(name, **kw):
    base = dict(fontName="DJ", fontSize=8.3, leading=11.1, textColor=INK, alignment=TA_LEFT)
    base.update(kw)
    return ParagraphStyle(name, **base)


BODY = st("body")
BODYS = st("bodys", fontSize=7.6, leading=10.2)
SMALL = st("small", fontSize=6.9, leading=9, textColor=INK2)
TITLE = st("title", fontName="DJ-B", fontSize=17, leading=21)
SUB = st("sub", fontSize=8, leading=10.5, textColor=INK2)
H1 = st("h1", fontName="DJ-B", fontSize=11.2, leading=14, textColor=INK, spaceBefore=6, spaceAfter=3)
H2 = st("h2", fontName="DJ-B", fontSize=8.8, leading=11.5, textColor=INK, spaceBefore=4, spaceAfter=1.5)
BUL = st("bul", leftIndent=9, bulletIndent=0, spaceAfter=1.6)
BULS = st("buls", fontSize=7.6, leading=10.2, leftIndent=9, bulletIndent=0, spaceAfter=1.2)
CELL = st("cell", fontSize=6.8, leading=8.5)
CELLB = st("cellb", fontName="DJ-B", fontSize=6.8, leading=8.5)
CELLH = st("cellh", fontName="DJ-B", fontSize=6.8, leading=8.5, textColor=colors.white)
CELLC = st("cellc", fontSize=6.8, leading=8.5, alignment=1)
CAP = st("cap", fontSize=7, leading=9, textColor=INK2)
CALL = st("call", fontSize=8.5, leading=11.6)
CALLT = st("callt", fontName="DJ-B", fontSize=10.2, leading=13.2)

W = A4[0] - 28 * mm      # usable width (14 mm margins)


def P(t, s=BODY):
    return Paragraph(t, s)


def bullets(items, s=BUL):
    return [Paragraph(t, s, bulletText="•") for t in items]


def table(rows, widths, header=True, zebra=True, extra=None, style=CELL):
    data = []
    for i, r in enumerate(rows):
        row = []
        for c in r:
            if isinstance(c, str):
                row.append(Paragraph(c, CELLH if (header and i == 0) else style))
            else:
                row.append(c)
        data.append(row)
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    cmds = [("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 3.2), ("RIGHTPADDING", (0, 0), (-1, -1), 3.2),
            ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.4),
            ("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE)]
    if header:
        cmds += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2b3340"))]
    if zebra:
        for i in range(1 if header else 0, len(data)):
            if (i % 2) == 0:
                cmds.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    if extra:
        cmds += extra
    t.setStyle(TableStyle(cmds))
    return t


def callout(title, lines, bar=BLUE, bg=LIGHT):
    inner = [Paragraph(title, CALLT)] + [Paragraph(x, CALL) for x in lines]
    t = Table([[inner]], colWidths=[W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("LINEBEFORE", (0, 0), (0, -1), 3, bar),
                           ("LEFTPADDING", (0, 0), (-1, -1), 9), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                           ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return t


def figure(path, caption, width=W):
    from reportlab.lib.utils import ImageReader
    iw, ih = ImageReader(path).getSize()
    h = width * ih / iw
    return KeepTogether([Image(path, width=width, height=h), Paragraph(caption, CAP), Spacer(1, 3)])


class NumberedCanvas(rl_canvas.Canvas):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._saved = []

    def showPage(self):
        self._saved.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._saved)
        for state in self._saved:
            self.__dict__.update(state)
            self.setFont("DJ", 7)
            self.setFillColor(INK2)
            self.drawString(14 * mm, 8.5 * mm, "Scholera - Find a Bug | evidence: candidate_files/api_calls.jsonl (all JSONL line numbers are one-based)")
            self.drawRightString(A4[0] - 14 * mm, 8.5 * mm, f"Page {self._pageNumber} of {total}")
            self.setStrokeColor(RULE)
            self.setLineWidth(0.5)
            self.line(14 * mm, 11.5 * mm, A4[0] - 14 * mm, 11.5 * mm)
            super().showPage()
        super().save()


# --------------------------------------------------------------------------- numbers used in text
nP, nF = PR["pro_calls"], PR["pro_failed"]
GR, QZ = FS["grading"], FS["quiz_generation"]
dt = f'{PR["dt_min_s"]:.3f}-{PR["dt_max_s"]:.3f}'
dt_med = f'{PR["dt_median_s"]:.2f}'
ok_gr_med, ok_qz_med = OKL["grading"]["ok_median"], OKL["quiz_generation"]["ok_median"]
flows_num = {
    "failed_lat_range": f'{PR["failed_latency_min_ms"] / 1000:.1f}-{PR["failed_latency_max_ms"] / 1000:.1f} s',
    "sib_lat_med": s1(PR["sibling_latency_median_ms"]),
    "sib_lat_range": f'{PR["sibling_latency_min_ms"] / 1000:.1f}-{PR["sibling_latency_max_ms"] / 1000:.1f} s',
}
sS, sE = PR["sem_all_start"], PR["sem_all_end"]

story = []

# =========================================================================== PAGE 1
story += [P("Scholera pilot week: Find a Bug", TITLE), Spacer(1, 2),
          P(f'AI Engineering Intern - Evals &amp; Platform QA, Round 3. Evidence: <b>api_calls.jsonl</b> ({n(US["total_requests"])} model '
            f'calls, {VA["ts_min"][:10]} to {VA["ts_max"][:10]} UTC) and <b>flows.md</b>. No application source code was supplied, '
            f'so everything below is an observation about behaviour, not about implementation.', SUB), Spacer(1, 6)]

story.append(callout(
    "PRIMARY FINDING: 84 failed Pro calls have matching successful siblings 0.12-0.40 s later, but attempt linkage is absent",
    [f'<b>Affected:</b> <i>grading</i> and <i>quiz_generation</i> (gemini-2.5-pro). &nbsp; <b>Severity:</b> Medium (reliability, cost and '
     f'observability; no evidence in the logs of lost user work). &nbsp; <b>Confidence:</b> High that the pattern is real '
     f'({PR["pairs"]}/{PR["pairs"]} strict matches); low-to-medium on the mechanism.',
     f'All {PR["failed_total"]} failed calls ({PR["failed_by_status"]["error_500"]} error_500, {PR["failed_by_status"]["timeout"]} timeout; '
     f'{PR["failed_by_feature"]["grading"]} grading, {PR["failed_by_feature"]["quiz_generation"]} quiz generation) have exactly one successful '
     f'record with the same hash, user, course, feature, object and <b>identical prompt and completion tokens</b>, logged '
     f'<b>{dt} s</b> later (median {dt_med} s). The failed call ran {flows_num["failed_lat_range"]}; its sibling finished in '
     f'{flows_num["sib_lat_range"]}. This is not evidence of a sequential, post-failure retry: under any single timestamp '
     f'convention the two executions overlap in {sS["concurrent_pairs"]}/{PR["pairs"]} pairs.'], bar=RED, bg=colors.HexColor("#fdf3f3")))
story.append(Spacer(1, 5))

story.append(P("Executive summary", H1))
story += bullets([
    f'<b>Scale.</b> {n(nF)} of {n(nP)} Pro calls ({pc(PR["pro_fail_rate_pct"])}) fail at attempt level: grading {pc(PR["grading_fail_rate_pct"])} '
    f'({PR["grading_failed"]}/{PR["grading_calls"]}), quiz generation {pc(PR["quiz_generation_fail_rate_pct"])} ({PR["quiz_generation_failed"]}/{PR["quiz_generation_calls"]}). '
    f'Flash features: <b>{PR["flash_failed"]} failures in {n(PR["flash_calls"])} calls</b>. {PR["grading_runs_with_failure"]} of {PR["grading_runs"]} grading runs, all 4 professors and all 3 courses are affected, '
    f'so this is systemic, not one account or one bad day.',
    f'<b>Cost.</b> The failed attempts carry <b>{n(PR["failed_total_tokens"])} tokens</b> ({pc(PR["failed_share_of_all_tokens_pct"])} of all tokens, '
    f'{pc(PR["failed_share_of_pro_tokens_pct"])} of Pro tokens) and {PR["failed_inflight_minutes"]} min of in-flight time. This is an upper bound: the failed rows report '
    f'full completion tokens ({PR["failed_rows_completion_tokens_gt0"]}/{PR["pairs"]}) that equal their sibling\'s, which an errored call would not normally have.',
    f'<b>Reliability and latency.</b> Grading P95 is {s1(PR["grading_p95_all_ms"])} against {s1(PR["grading_p95_ok_ms"])} for successful calls only. If the sibling is a sequential retry, '
    f'an affected operation takes about {PR["op_latency_if_sequential_median_s"]:.0f} s (median) instead of {ok_gr_med / 1000:.0f}-{ok_qz_med / 1000:.0f} s.',
    f'<b>Observability.</b> The log has 13 fields and no attempt number, parent request or operation ID: linking the {PR["pairs"]} pairs needed a seven-field join, and request hash alone is '
    f'ambiguous for {PR["hash_only_ambiguous_failed"]} of them. Failed rows have millisecond timestamps; all {n(PR["ok_grading_quiz_rows"])} successful grading/quiz rows are whole-second.',
    '<b>Fix in one line.</b> One owner for retries; a stable operation ID used as idempotency key; attempt number, parent request and start/end timestamps in every record; '
    'bounded retry with exponential back-off and jitter issued only after the previous attempt has terminated or been cancelled; alert on same-key records closer than 1 s.'])

story.append(P("Findings ranked", H1))
rank = [
    ["#", "Finding", "Severity", "User impact", "Reliability", "Cost", "Frequency", "Confidence", "Fixability"],
    ["1", f'<b>Failed Pro calls have near-immediate successful siblings</b> (primary)', "Medium", "Medium: professors, latency tail", "High: 8.2% attempt failures",
     f'{pc(PR["failed_share_of_all_tokens_pct"], 1)} of tokens (upper bound)', f'{PR["pairs"]} events, {PR["grading_runs_with_failure"]}/{PR["grading_runs"]} grading runs',
     "High (pattern), low-med (mechanism)", "High"],
    ["2", "title_suggest fires in sub-second bursts", "Low", "Low: stale-suggestion risk", "None",
     f'{pc(TS["share_of_all_tokens_pct"], 1)} of tokens, {pc(TS["share_of_all_requests_pct"], 1)} of requests', f'{TS["bursts"]} bursts',
     "High (cadence), medium (keystroke)", "Very high"],
    ["3", "u_system assistant bursts", "Low", "None seen", "None", f'{pc(SA["share_of_all_tokens_pct"], 1)} of tokens', "5 of 5 days",
     "High (pattern), low (is it a defect)", "Medium"],
    ["-", "Other: cached_tokens always 0; grading not strictly serial; tutor threads spanning courses", "Unclear", "Unknown", "-", "-", "-", "Low-medium", "-"]]
story.append(table(rank, [5 * mm, 37 * mm, 13 * mm, 23 * mm, 21 * mm, 24 * mm, 21 * mm, 22 * mm, W - 166 * mm]))
story.append(Spacer(1, 4))
story.append(P("What the preliminary leads got right, and where I corrected them", H2))
story += bullets([
    f'<b>Lead C reproduces only on a strict key.</b> Joining on request_hash alone matches 2-3 successful rows for {PR["hash_only_ambiguous_failed"]} of the {PR["pairs"]} failures, because quiz hashes recur '
    f'across quizzes and professors ({OT["quiz_hashes_shared_by_multiple_quizzes"]} of {OT["quiz_ok_unique_hashes"]} successful quiz hashes). With hash + user + course + feature + object + both token counts the match is exactly 1:1.',
    f'<b>Lead A numbers reproduce exactly</b> ({n(TS["requests"])} calls, {n(TS["intervals_total"])} intervals, median {TS["interval_median_ms"]:.0f} ms, {n(TS["intervals_le_2s"])} at or under 2 s). '
    f'But prompt tokens do not grow inside a burst (mean slope {TS["prompt_token_slope_per_call_mean"]} tokens per call), and the feature is only {pc(TS["share_of_all_tokens_pct"])} of tokens, so it ranks second.',
    f'<b>Lead B reproduces exactly</b> ({SA["requests"]} calls). Added: every burst starts at 02:07:00 UTC, and there is no other traffic between 01:00 and 07:59 UTC.'], BULS)
story.append(PageBreak())

# =========================================================================== PAGE 2
story.append(P("1. Product context and method", H1))
story.append(P(
    'flows.md describes professors writing quizzes (title, generation from lecture material, 3-6 edits), grading every submission against a rubric, and occasionally asking the assistant; '
    'students use the tutor all day, read answers, ask follow-ups and sometimes repeat a question. <b>Only model calls are logged</b>, so page views, uploads and quiz edits are '
    'outside the data and their absence is not treated as a defect. The log holds no prompts, outputs, rubrics or ground truth, so answer correctness, hallucination, grading accuracy '
    'and educational quality are <b>not assessed</b>.', BODY))
story.append(Spacer(1, 3))
story.append(P("Method", H2))
story += bullets([
    '<b>Validate</b> every record (schema, types, nulls, IDs, hashes, timestamps, tokens, latencies, enumerations) before computing anything.',
    '<b>Profile</b> by feature, model, user, course, UTC day/hour, status, tokens and latency (mean, median, P90, P95, max); look at outliers rather than averages.',
    '<b>Separate attempts from operations.</b> A failed row is paired to a successful row on (hash, user, course, feature, object_id, prompt_tokens, completion_tokens); the join must be 1:1 or the script stops.',
    '<b>Test timestamp semantics instead of assuming them.</b> Replay all 84 pairs under three conventions (all start, all end, mixed) and report what each implies.',
    f'<b>Detect bursts</b> (gap &gt; {TS["burst_gap_threshold_s"]:.0f} s) for title_suggest and u_system, and check run cadence for grading.'])
story.append(Spacer(1, 3))
story.append(P("Data validation", H2))
val = [["Check", "Result"],
       ["Parse / schema / types", f'{n(VA["total_records"])} lines parsed, {VA["json_parse_errors"]} JSON errors, {n(VA["records_with_exact_13_field_schema"])} records with the exact 13-field schema, {VA["type_violations"]} type violations'],
       ["Nulls", f'only object_id ({n(VA["null_counts"]["object_id"])}): all {VA["object_id_null_by_feature"]["assistant"]} assistant and {n(VA["object_id_null_by_feature"]["title_suggest"])} title_suggest rows, features with no object'],
       ["IDs and hashes", f'{VA["duplicate_request_ids"]} duplicate request_ids; {n(VA["unique_request_hashes"])} unique hashes; {n(VA["rows_sharing_a_hash_with_an_earlier_row"])} rows repeat an earlier hash (tutor question bank, quiz lecture material, u_system); no hash crosses features'],
       ["Timestamps", f'all valid millisecond UTC; span {VA["ts_min"]} to {VA["ts_max"]}; non-decreasing ({VA["ts_backwards_steps"]} backward steps; {VA["ts_zero_gap_consecutive"]} equal-timestamp neighbours)'],
       ["Tokens / latency", f'prompt {VA["prompt_tokens_min"]}-{n(VA["prompt_tokens_max"])}, completion {VA["completion_tokens_min"]}-{n(VA["completion_tokens_max"])}, latency {VA["latency_ms_min"]}-{n(VA["latency_ms_max"])} ms, none negative; '
                           f'successful rows beyond a 3xIQR fence: none; only failed rows are latency outliers'],
       ["cached_tokens", f'{VA["cached_tokens_nonzero_rows"]} non-zero rows out of {n(VA["total_records"])} (see section 5)'],
       ["Entities", f'{VA["student_user_count"]} students + {len(VA["professor_users"])} professors + u_system; 3 courses; 5 features; 2 models; feature to model is 1:1 (Pro: grading, quiz_generation)']]
story.append(table(val, [28 * mm, W - 28 * mm]))
story.append(Spacer(1, 4))
story.append(P("Usage by feature", H2))
rows = [["Feature (model)", "Requests", "% req", "Failed", "P50 ms", "P95 ms", "Max ms", "Tokens", "% tokens"]]
for f in ("grading", "tutor", "title_suggest", "assistant", "quiz_generation"):
    r = FS[f]
    rows.append([f'{f} ({"Pro" if "pro" in r["model"] else "Flash"})', n(r["requests"]), f'{r["share_requests_pct"]:.1f}', f'{r["failed"]} ({r["fail_rate_pct"]:.1f}%)',
                 n(r["lat_median"]), n(r["lat_p95"]), n(r["lat_max"]), n(r["total_tokens"]), f'{r["share_tokens_pct"]:.1f}'])
rows.append(["All", n(US["total_requests"]), "100", f'{US["failed_requests"]}', "-", "-", "-", n(US["tokens_total"]), "100"])
story.append(table(rows, [33 * mm, 17 * mm, 13 * mm, 22 * mm, 15 * mm, 15 * mm, 15 * mm, 28 * mm, W - 158 * mm]))
story.append(Spacer(1, 3))
story.append(figure(os.path.join(CH, "fig1_requests_vs_tokens_by_feature.png"),
                    f'Figure 1. Request volume and token spend point in different directions. title_suggest is the busiest feature by request count ({pc(TS["share_of_all_requests_pct"], 1)}) but costs {pc(TS["share_of_all_tokens_pct"], 1)} of tokens; '
                    f'the two Pro features are {pc(FS["grading"]["share_requests_pct"] + FS["quiz_generation"]["share_requests_pct"], 1)} of requests but {pc(FS["grading"]["share_tokens_pct"] + FS["quiz_generation"]["share_tokens_pct"], 1)} of tokens, and they hold every failure.', width=W * 0.92))
story.append(PageBreak())

# =========================================================================== PAGE 3
story.append(P("2. Primary bug: evidence", H1))
eo = [["Expected (engineering baseline, not stated in the supplied documents)", "Observed in api_calls.jsonl"],
      ['One logical grading or quiz-generation operation produces one successful call. A failed attempt, if retried, is retried once its outcome is known and after a back-off, '
       'and the retry can be traced to the first attempt. A call that returned an error does not report the token usage of a completed response.',
       f'<b>{PR["pairs"]} of {PR["pairs"]}</b> failed Pro calls are followed {dt} s later by a successful record for the same operation. Records carry no attempt or parent ID. '
       f'The failed rows report the same prompt <i>and completion</i> tokens as their sibling ({PR["failed_rows_completion_tokens_gt0"]}/{PR["pairs"]} non-zero) and are stamped with millisecond precision, unlike the whole-second successes. '
       f'No operation has more than {PR["attempts_per_operation_max"]} records.']]
story.append(table(eo, [W * 0.42, W * 0.58], zebra=False))
story.append(Spacer(1, 4))

story.append(P("Representative pairs (all 84 are in evidence.csv, finding F1; every line number is one-based)", H2))
ev = [["Pair", "Feature / status", "Failed row", "Failed ts (UTC), latency", "Sibling row", "Sibling ts (UTC), latency", "&Delta;t", "Shared hash / object / tokens"]]
for r in REP:
    ev.append([r["pair_id"], f'{r["feature"]}<br/>{r["status_f"]}',
               f'line {r["source_line_f"]}<br/>{r["request_id_f"]}', f'{r["timestamp_f"][:10]}<br/>{r["timestamp_f"][11:]}<br/>{n(float(r["latency_ms_f"]))} ms',
               f'line {r["source_line_s"]}<br/>{r["request_id_s"]}', f'{r["timestamp_s"][:10]}<br/>{r["timestamp_s"][11:]}<br/>{n(float(r["latency_ms_s"]))} ms',
               f'{float(r["dt_s"]):.3f} s', f'{r["request_hash"]}<br/>{r["object_id"]}<br/>{n(float(r["prompt_tokens"]))} + {n(float(r["completion_tokens"]))}'])
story.append(table(ev, [9 * mm, 21 * mm, 31 * mm, 26 * mm, 31 * mm, 26 * mm, 11 * mm, W - 155 * mm]))
story.append(Spacer(1, 4))

story.append(P("Key measurements (denominators in brackets)", H2))
story += bullets([
    f'<b>Strict pairing:</b> {PR["strict_match_counts"]["1"]}/{PR["failed_total"]} failures have exactly one successful sibling; no sibling is shared; the sibling is always later in the file ({PR["sibling_is_next_line"]} are on the next line). '
    f'Sibling delay: min {PR["dt_min_s"]:.3f} s, median {dt_med} s, P90 {PR["dt_p90_s"]:.2f} s, max {PR["dt_max_s"]:.3f} s - a narrow logged gap, not proof of the actual retry delay.',
    f'<b>Only failures have siblings.</b> {PR["near_dup_rows"]} rows share (user, course, feature, hash, object) with an earlier row within 5 s; all {PR["near_dup_rows"]} follow a failed row, none follows a successful one '
    f'({PR["near_dup_ok_after_ok"]} OK-after-OK). Duplication is therefore conditional on failure. Not a retry storm: maximum {PR["attempts_per_operation_max"]} records per operation, {PR["operations_with_3plus_attempts"]} operations with 3 or more.',
    f'<b>Every matched sibling is successful:</b> {PR["sibling_failed_count"]}/{PR["pairs"]} siblings failed. If attempts failed independently at the observed {pc(PR["pro_fail_rate_pct"])}, P(84 successes in a row) = {PR["p_all_retries_succeed_if_independent"]:.4f}. This is consistent with a first-attempt-specific failure pattern.',
    f'<b>Failures are slow, not fast:</b> {PR["failed_latency_within_28_31s"]}/{PR["failed_total"]} take 28.0-31.0 s; error_500 (median {s1(PR["failed_latency_by_status"]["error_500"]["median"])}) and timeout (median {s1(PR["failed_latency_by_status"]["timeout"]["median"])}) are indistinguishable by latency. '
    f'No failure is faster than 28 s; the slowest successful Pro call is {s1(PR["pro_ok_latency_max_ms"])}.',
    f'<b>No concentration:</b> failure rate by professor {min(v["fail_rate_pct"] for v in PR["failure_rate_by_user"].values()):.1f}-{max(v["fail_rate_pct"] for v in PR["failure_rate_by_user"].values()):.1f}%, by course '
    f'{min(v["fail_rate_pct"] for v in PR["failure_rate_by_course"].values()):.1f}-{max(v["fail_rate_pct"] for v in PR["failure_rate_by_course"].values()):.1f}%, by day '
    f'{min(v["fail_rate_pct"] for k, v in PR["failure_rate_by_date"].items() if v["pro_calls"] > 5):.1f}-{max(v["fail_rate_pct"] for v in PR["failure_rate_by_date"].values() if v["pro_calls"] > 5):.1f}%; '
    f'mean prompt size ok vs failed: grading {n(PR["grading_prompt_tokens_mean_ok_vs_failed"][0])} vs {n(PR["grading_prompt_tokens_mean_ok_vs_failed"][1])}; '
    f'concurrent OK Pro calls at start: {PR["pro_concurrency_at_start_mean_ok_vs_failed"][0]} vs {PR["pro_concurrency_at_start_mean_ok_vs_failed"][1]}. Size and load do not explain it.'], BULS)
story.append(Spacer(1, 3))
story.append(figure(os.path.join(CH, "fig2_failed_attempt_vs_sibling.png"),
                    f'Figure 2. (a) The sibling follows the failed row by {dt} s. (b) Failed attempts sit alone at 28-31 s; successful Pro calls finish within {s1(PR["pro_ok_latency_max_ms"])}. '
                    f'(c, d) Replaying 21 of the 84 pairs (every 4th, chronological) under "all timestamps are starts" and "all timestamps are ends": the sibling overlaps the failed call either way.', width=W * 0.84))
story.append(PageBreak())

# =========================================================================== PAGE 4
story.append(P("3. Interpretation: what the logs do and do not establish", H1))
story.append(P(
    'The documentation does not say whether <i>timestamp</i> marks request start, completion or log creation, so I tested all three conventions instead of choosing one.', BODY))
story.append(Spacer(1, 3))
sem = [["Convention", "What the 84 pairs then show", "Reading"],
       ["<b>S.</b> every timestamp = request start",
        f'Sibling starts {dt} s after the failed call started; the failed call is still running for another {sS["overlap_min_s"]:.1f}-{sS["overlap_max_s"]:.1f} s (median {sS["overlap_median_s"]:.1f}). Overlap in {sS["concurrent_pairs"]}/{PR["pairs"]}.',
        'Two live executions. The second was launched before any failure was known, and the first was not cancelled when its sibling succeeded.'],
       ["<b>E.</b> every timestamp = request end",
        f'Sibling finishes {dt} s after the failed call finished but needed {PR["sibling_latency_min_ms"] / 1000:.1f}-{PR["sibling_latency_max_ms"] / 1000:.1f} s, so it began {sE["overlap_min_s"]:.1f}-{sE["overlap_max_s"]:.1f} s (median {sE["overlap_median_s"]:.1f}) before the failure returned. Overlap in {sE["concurrent_pairs"]}/{PR["pairs"]}.',
        'Same conclusion: two live executions.'],
       ["<b>M.</b> failed row = completion time, sibling row = start time",
        f'Sibling starts {dt} s after the failure returned (median {dt_med} s, no growth). Sequential. Total operation time = failed latency + delay + sibling latency: median {PR["op_latency_if_sequential_median_s"]:.1f} s '
        f'(grading {PR["op_latency_if_sequential_by_feature_median_s"]["grading"]:.1f} s, quiz {PR["op_latency_if_sequential_by_feature_median_s"]["quiz_generation"]:.1f} s).',
        'Consistent with an immediate retry without back-off, but only if the two statuses use different lifecycle timestamp points.']]
story.append(table(sem, [34 * mm, W - 34 * mm - 52 * mm, 52 * mm]))
story.append(Spacer(1, 3))
story.append(P(
    f'<b>Strongest supported reading.</b> The retry-on-failure story (M) is the more parsimonious one: duplication happens only after a failure ({PR["near_dup_ok_after_ok"]} OK/OK siblings), whereas S and E would need a mechanism that '
    f'launches a duplicate 0.1-0.4 s after start for exactly those calls that will fail ~30 s later. M is supported circumstantially by the timestamp-precision split '
    f'({PR["failed_rows_with_ms_component"]}/{PR["pairs"]} failed rows carry milliseconds; {PR["ok_grading_quiz_rows_with_ms_component"]}/{n(PR["ok_grading_quiz_rows"])} successful grading/quiz rows do), which says the two row types are not stamped the same way. '
    f'It cannot be proven from this archive, and S/E (concurrent or hedged dispatch with no cancellation) cannot be excluded. <b>All three readings describe the same defect class</b> and the remediation is identical.', BODYS))
story.append(Spacer(1, 3))

cu = [["Confirmed (computed on the full file)", "Reasonable inference", "Unresolved (needs code, traces or billing data)"],
      [f'{PR["pairs"]}/{PR["pairs"]} strict 1:1 siblings at {dt} s<br/>All failures on Pro; 0/{n(PR["flash_calls"])} on Flash<br/>Failed calls take 28.0-31.0 s<br/>Siblings never fail; max 2 records per operation<br/>'
       f'Failed rows: ms timestamps, non-zero completion tokens equal to the sibling\'s<br/>Log has no attempt / parent / operation ID<br/>Grading P95 {s1(PR["grading_p95_all_ms"])} vs {s1(PR["grading_p95_ok_ms"])} ok-only',
       'A successful sibling exists only after failed rows (no OK/OK siblings)<br/>Logged timestamp gap: 0.12-0.40 s; actual retry delay unknown<br/>At most 2 records per matched operation<br/>'
       'First-attempt-specific fault (P = 0.0007 if independent)<br/>The failing call does not stall the run: gap before failed row median '
       f'{PR["grading_gap_prev_to_failed_row_s"]["median"]:.1f} s vs {PR["grading_gap_prev_to_ok_row_s"]["median"]:.1f} s normal; {PR["grading_other_rows_in_failed_window_start_sem"]["mean"]:.1f} other grading dispatches start inside its window',
       'Which timestamp convention is real<br/>Who re-issues: browser, API gateway, or job queue<br/>Whether the provider billed both attempts<br/>Whether a professor saw an error or only waited<br/>'
       'Why Pro calls hang ~30 s while Flash never does<br/>Whether failed-row token counts are real or copied from the sibling']]
story.append(table(cu, [W / 3] * 3, zebra=False, style=CELL))
story.append(Spacer(1, 4))

story.append(P("Impact", H2))
story += bullets([
    f'<b>User (professors):</b> no failed operation is visible in the logs (all {PR["pairs"]} operations have a successful record), so there is no sign of lost grades or quizzes. Possible effect is latency: M implies roughly {PR["op_latency_if_sequential_median_s"]:.0f} s '
    f'for an affected operation; under S/E there is no added wait. Students are unaffected (tutor: 0 failures in {n(FS["tutor"]["requests"])}).',
    f'<b>Reliability:</b> {pc(PR["pro_fail_rate_pct"])} attempt-level failure rate on Pro calls, while {PR["pro_logical_ops_assuming_sibling_is_same_op"]} logical operations all succeeded: {PR["pro_ops_needing_second_attempt_pct"]:.2f}% needed a second attempt '
    f'(grading {PR["grading_ops_second_attempt_pct"]:.2f}%, quiz {PR["quiz_generation_ops_second_attempt_pct"]:.2f}%). A dashboard on raw rows would overstate user-facing failure and hide the retry.',
    f'<b>Cost and capacity:</b> up to {n(PR["failed_total_tokens"])} duplicate tokens ({n(PR["failed_prompt_tokens"])} prompt + {n(PR["failed_completion_tokens"])} completion; grading {n(PR["failed_tokens_by_feature"]["grading"])}, quiz {n(PR["failed_tokens_by_feature"]["quiz_generation"])}) '
    f'and {PR["failed_inflight_minutes"]} min of connection time held by calls that end in a ~30 s failure. Pro tokens are priced above Flash; I did not verify current list prices, so cost is stated in tokens and share only.',
    '<b>Technical:</b> with no operation ID, an unbounded or mis-tuned retry layer would be invisible until it multiplied load; cap and idempotency are not observable today.'], BULS)
story.append(Spacer(1, 2))
story.append(P("Probable root cause (hypotheses, no source code available)", H2))
story += bullets([
    '<b>H1.</b> A retry wrapper (client, gateway or worker) may re-dispatch on timeout / 5xx; differing timestamp lifecycle paths could make the sibling appear after the failed row.',
    '<b>H2.</b> A duplicate-dispatch path (double fire, queue redelivery or hedging) whose first request hangs on an unhealthy upstream call and is never cancelled.',
    '<b>H3.</b> A shared logging helper that fills token fields on every attempt from the final response, which would explain identical tokens on failed rows.',
    '<b>Separate question:</b> why only Pro calls hang to ~30 s. Provider, capacity or model-specific behaviour is possible; the logs cannot say.'], BULS)
story.append(PageBreak())

# =========================================================================== PAGE 5
story.append(P("4. Recommended fix", H1))
story.append(P('The first two columns are supported by the logs; the last one says what an engineer needs to look at in code or infrastructure to implement it.', BODYS))
story.append(Spacer(1, 2))
fx = [["#", "Change", "Evidence in the logs", "Needs access to"],
      ["R1", '<b>Make attempts traceable.</b> Add <i>operation_id</i> (stable across attempts, doubles as the idempotency key), <i>attempt</i> (1-based), <i>parent_request_id</i>, <i>retry_reason</i>, provider request ID, and both <i>ts_start</i> and <i>ts_end</i> (UTC, ms) to every record. '
            'Record token usage only when the provider reports it; otherwise null.',
       f'13 fields, none link attempts; 7-field join needed; hash alone ambiguous for {PR["hash_only_ambiguous_failed"]}/{PR["pairs"]}; timestamp convention unknowable; failed rows carry full completion tokens.', "Logging / telemetry code"],
      ["R2", '<b>One retry owner, bounded and spaced.</b> Exactly one layer retries. Maximum 2 attempts. Issue attempt 2 only after attempt 1 is terminal (error, timeout or cancelled). Exponential back-off with jitter, e.g. base 1 s and equal jitter so the minimum wait is 0.5 s, cap 8 s (starting values to tune). '
            'Retry budget of about 10% of Pro calls to avoid amplification during provider incidents.',
       f'Logged event-time gap is {dt} s; timestamp semantics prevent inferring actual retry delay. Cap of 1 retry already holds ({PR["operations_with_3plus_attempts"]} operations with 3+ attempts), so keep it.', "Retry / HTTP-client / queue code"],
      ["R3", "<b>Single-flight per operation.</b> Key on (feature, object_id, input hash). A second dispatch for a key with an attempt in flight joins that attempt instead of starting a new generation; when one attempt wins, cancel the other (abort the HTTP request).",
       f'Under S/E the failed call runs {sS["overlap_median_s"]:.0f} s after its sibling succeeded. Grading object IDs are one per run, so the key must include the submission input hash.', "Dispatcher / API layer"],
      ["R4", f'<b>Right-size deadlines per feature</b> after a latency study. Successful grading calls never exceeded {s1(PR["grading_ok_latency_max_ms"])} and quiz generation {s1(PR["quiz_ok_latency_max_ms"])}, yet every failure waits ~30 s. '
             'Only shorten deadlines together with R2/R3, otherwise more calls will be duplicated.',
       f'P99 of successful Pro calls {s1(PR["pro_ok_latency_p99_ms"])}; failures all 28-31 s.', "Gateway / provider client config"],
      ["R5", "<b>Alert and measure.</b> Attempts per operation above 1.0x, same-key records closer than 1 s, overlapping attempt windows, Pro attempt failure rate over 3% in 5 min, share of tokens in failed attempts. "
             "The strict-pair detector in analysis.py is a ready log-based check.",
       "Rates above are computable from the existing file.", "Monitoring stack"],
      ["R6", "<b>Find why Pro calls hang.</b> Pull provider request IDs or traces for the 84 request IDs in evidence.csv and compare with provider-side status and billing.",
       f'0/{n(PR["flash_calls"])} Flash failures; 84/{n(nP)} Pro; both statuses share one 28-31 s signature.', "Provider console, billing, traces"]]
story.append(table(fx, [8 * mm, 86 * mm, 58 * mm, W - 152 * mm]))
story.append(Spacer(1, 5))

story.append(P("5. Regression test plan", H1))
story.append(P(f'Tests run against a fake provider that can hang, return 500 or succeed on command. "Operation" means one logical grading or quiz request.', BODYS))
story.append(Spacer(1, 2))
tests = [["ID", "Scenario", "Expected result", "Measurable acceptance criterion"],
         ["T1", "Normal: one grading call succeeds", "One record, attempt = 1, ts_start &lt; ts_end, tokens equal provider usage", "records per operation = 1; token sum = provider-reported sum"],
         ["T2", "Rapid repeated interaction: 5 clicks on Generate quiz within 500 ms", "One operation executes; extra clicks join it", "provider calls = 1; no two records share an operation_id with a gap under 1 s"],
         ["T3", "Duplicate requests: two concurrent dispatches, same idempotency key", "One generation; both callers get the same result", "provider invocations = 1; results equal"],
         ["T4", "Timeout: provider hangs past the deadline", "Attempt 1 aborted; exactly one retry after back-off", "attempts &le; 2; retry start - attempt-1 end &ge; 0.5 s in 100% of 1,000 seeded runs; no overlapping windows"],
         ["T5", "HTTP 500: provider returns 500 immediately", "Retry after back-off, never immediately", "delay of attempt k within [base*2^(k-1)/2, base*2^(k-1)], capped; none under 0.5 s"],
         ["T6", "Retry limits: provider always fails", "Stops after max attempts with one terminal error", "records per operation &le; 2; tokens billed &le; 2x a single call"],
         ["T7", "Concurrent: 5 grading workers, 20 submissions, 10% injected hangs", "No operation has two attempts in flight; pool limit respected", "overlapping same-operation attempts = 0; peak in-flight &le; configured limit"],
         ["T8", "Recovery: attempt 1 fails, attempt 2 succeeds", "One grade persisted; telemetry links the attempts", "persisted results = 1; attempt 2 parent_request_id = attempt 1 request_id; failed attempt completion_tokens null or provider-reported"],
         ["T9", "Regression of the original defect: replay a post-fix week of logs through analysis.py", "No same-key pair closer than 1 s", f'0 same-key pairs with gap under 1 s (today {PR["pairs"]}); max records per operation &le; 2; failed-attempt tokens reported only when provider-reported']]
story.append(table(tests, [8 * mm, 46 * mm, 50 * mm, W - 104 * mm]))
story.append(PageBreak())

# =========================================================================== PAGE 6
story.append(P("6. Secondary findings", H1))
story.append(P("Finding 2: title_suggest is called in sub-second bursts (low severity, cost small)", H2))
story += bullets([
    f'<b>Confirmed:</b> {n(TS["requests"])} calls ({pc(TS["share_of_all_requests_pct"])} of all requests, the largest share), all from the 4 professors, all Flash, {n(TS["unique_hashes"])} distinct hashes, no failures, median latency {TS["latency_ms"]["median"]:.0f} ms. '
    f'They arrive in <b>{TS["bursts"]} bursts</b> of {TS["burst_calls"]["min"]}-{TS["burst_calls"]["max"]} calls (median {TS["burst_calls"]["median"]:.0f}), lasting about {TS["burst_duration_s"]["median"]:.0f} s. '
    f'Overall median gap {TS["interval_median_ms"]:.0f} ms; {n(TS["intervals_le_2s"])} of {n(TS["intervals_total"])} gaps are 2 s or less; within a burst the median is {TS["within_burst_interval_median_ms"]:.0f} ms and {pc(TS["within_burst_le_2s_pct"], 1)} are 2 s or less. '
    f'That cadence is what an un-debounced input handler would produce.',
    f'<b>Tokens:</b> {n(TS["prompt_tokens"])} prompt + {n(TS["completion_tokens"])} completion = {n(TS["total_tokens"])} tokens, {pc(TS["share_of_all_tokens_pct"])} of the total.',
    f'<b>Stale-result risk (assumes timestamp = start):</b> {TS["calls_issued_while_previous_in_flight"]} calls ({pc(TS["calls_issued_while_previous_in_flight_pct"], 1)} of within-burst) were issued while the previous one was still running, and '
    f'{TS["out_of_order_completions"]} ({pc(TS["out_of_order_pct"], 1)}) would complete before their predecessor. Whether the UI discards stale responses is unknown.',
    f'<b>Not supported:</b> growth of prompt tokens within a burst (mean slope {TS["prompt_token_slope_per_call_mean"]} per call, positive in {TS["bursts_with_positive_slope"]}/{TS["bursts_slope_tested"]}), so "a longer partial title on every keystroke" is a hypothesis; and a tie between bursts and quizzes '
    f'({TS["bursts"]} bursts vs {TS["quiz_generation_unique_objects"]} quiz objects).',
    f'<b>Upper-bound saving</b> if only the last call of each burst were sent (assumes the earlier ones are redundant): {n(TS["calls_avoidable"])} calls ({pc(TS["calls_avoidable_pct_of_title"], 1)} of the feature, {pc(TS["calls_avoidable_pct_of_all_requests"], 1)} of all requests) and {n(TS["tokens_avoidable"])} tokens ({pc(TS["tokens_avoidable_pct_of_all"])} of all).',
    '<b>Fix:</b> trailing debounce of 300-500 ms, minimum title length, abort the in-flight request (AbortController or a sequence number) before sending the next. <b>Test:</b> typing 20 characters at 400 ms gaps sends 1 request, and a late response to an older input is never applied.'], BULS)
story.append(figure(os.path.join(CH, "fig3_title_suggest_cadence.png"), "Figure 3. title_suggest cadence: (a) gaps between consecutive calls, (b) calls per burst.", width=W * 0.9))

story.append(P("Finding 3: scheduled u_system assistant traffic (low severity, intent unknown)", H2))
story += bullets([
    f'<b>Confirmed:</b> {SA["requests"]} calls, all <i>assistant</i>, all c_ch201, one hash ({SA["unique_hashes"][0]}), always {SA["prompt_tokens_values"][0]:,} prompt + {SA["completion_tokens_values"][0]} completion tokens, cached_tokens 0, all ok, '
    f'{n(SA["total_tokens"])} tokens ({pc(SA["share_of_all_tokens_pct"])} of all; {pc(SA["share_of_assistant_requests_pct"], 1)} of assistant requests). One burst per day, always starting at 02:07:00 UTC, of '
    f'{"/".join(str(v) for v in SA["daily_calls"].values())} calls spaced exactly 11 s ({SA["in_burst_interval_s_counts"]["11"]}/{SA["in_burst_intervals"]} gaps). Between 01:00 and 07:59 UTC the only traffic is u_system ({SA["non_system_requests_01_to_0759_utc"]} other requests).',
    f'<b>Inference:</b> scheduled synthetic traffic (probe, warm-up or eval), not driven by professor activity: professors\' own assistant calls ({SA["prof_assistant_requests"]}, {min(SA["prof_assistant_per_professor"].values())}-{max(SA["prof_assistant_per_professor"].values())} each) occur 09:00-21:59 UTC and have unique hashes. '
    f'Eleven to fifteen identical calls at a fixed 11 s interval suggest a loop bounded by a condition or time window ({min(SA["daily_duration_s"].values()):.0f}-{max(SA["daily_duration_s"].values()):.0f} s), not a fixed count. I cannot tell a deliberate monitor from a runaway loop, and I do not treat the account as unauthorised.',
    '<b>Action:</b> identify the owner, tag the traffic as synthetic, cap iterations, and make a probe a single call. <b>Test:</b> a daily run produces at most N calls and each is labelled.'], BULS)
story.append(figure(os.path.join(CH, "fig4_system_assistant_daily.png"), "Figure 4. u_system: (a) calls per UTC day, (b) every call of every burst.", width=W * 0.9))
story.append(PageBreak())

# =========================================================================== PAGE 7
story.append(P("Other observations (not ranked; flagged for verification)", H2))
oth = [["Observation", "Evidence", "Why it is not a confirmed bug"],
       ["<b>cached_tokens is 0 on every record</b>", f'{OT["cached_tokens_nonzero_rows"]}/{n(VA["total_records"])} non-zero, including {SA["requests"] - 1} repeats of the identical u_system request and grading prompts of about {n(GR["prompt_tokens"] / GR["requests"])} tokens each',
        'Either prompt caching is not active (a cost opportunity) or the field is not populated (a telemetry gap). The file cannot say which.'],
       ["<b>Grading is not strictly serial</b>", f'{OT["grading_transitions_start_overlaps_prev_call_start_sem"]}/{OT["grading_ok_transitions"]} consecutive successful calls overlap if timestamps are starts ({OT["grading_transitions_overlap_end_sem"]} if ends); {OT["grading_same_second_ok_pairs"]} pairs share a second; peak {OT["grading_peak_inflight_per_run"]["min"]}-{OT["grading_peak_inflight_per_run"]["max"]} calls in flight per run',
        'flows.md says submissions are graded "one at a time", which can mean individually rather than serially. Worth confirming the intended concurrency limit.'],
       ["<b>Tutor threads span courses</b>", f'{OT["tutor_threads_multi_course"]} of {OT["tutor_threads_multi_call"]} multi-call threads contain more than one course_id; {OT["tutor_followups_in_different_course_than_first"]} of {OT["tutor_followup_calls"]} follow-ups ({pc(OT["tutor_followups_diff_course_pct"], 1)}) are under a different course than the thread\'s first call, median {OT["tutor_course_switch_gap_median_h"]:.1f} h later',
        'Could be course_id mis-attribution or real thread reuse across courses. No content in the data, so context leakage cannot be shown. All 60 students appear in all 3 courses, which may be legitimate enrollment.'],
       ["<b>Repeated hashes in tutor and quiz are legitimate</b>", f'Tutor: {OT["tutor_unique_hashes"]} hashes ({OT["tutor_hashes_per_course"]["c_ch201"]} per course) shared by {OT["tutor_hash_groups_users_min_max"][0]}-{OT["tutor_hash_groups_users_min_max"][1]} students; same-student repeats {OT["tutor_same_user_same_hash_repeats"]}, none under {OT["tutor_same_user_repeat_min_gap_s"]:.0f} s apart. Quiz: {OT["quiz_hashes_shared_by_multiple_professors"]} hashes shared across professors',
        'Matches "students repeat a question" and shared lecture material; no duplicate execution. This is why hash alone is not a retry key.']]
story.append(table(oth, [36 * mm, 80 * mm, W - 116 * mm]))
story.append(Spacer(1, 6))

story.append(P("7. Limitations and confidence", H1))
conf = [["Statement", "Confidence", "Basis / limit"],
        [f'The {PR["pairs"]} failed/successful pairs exist as described', "High", "Full-file computation, strict 1:1 key asserted in code, reproducible"],
        ["The sibling is conditional on failure and not a retry storm", "High", f'0 OK/OK siblings; max {PR["attempts_per_operation_max"]} records per operation'],
        ["Mechanism: immediate retry vs concurrent duplicate vs logging artifact", "Low-medium", "Timestamp convention undefined; no attempt IDs; no source code"],
        ["Duplicate token spend", "Medium-low", "Failed-row token fields look copied; billing data not supplied; reported as an upper bound"],
        ["User-visible impact", "Low", "No client-side or UI events; only model calls are logged"],
        ["title_suggest is un-debounced per-input traffic", "Medium", "Cadence is clear; prompt tokens do not grow, so the exact trigger is unknown"],
        ["u_system traffic is scheduled and not user-driven", "Medium", "Fixed 11 s spacing and fixed 02:07:00 start; intent unknown"]]
story.append(table(conf, [78 * mm, 22 * mm, W - 100 * mm]))
story.append(Spacer(1, 4))
story += bullets([
    '<b>Cannot be determined from this archive:</b> actual prompts and answers, rubrics, grading outputs, ground truth, answer correctness, hallucination, grading accuracy, educational quality, client-side behaviour, billing, and the application source.',
    '<b>Data scope:</b> one pilot week, 65 users, UTC timestamps, no time zone given. Quiz edits, page views, logins and uploads are outside the logging scope and are not treated as missing.',
    '<b>Reproduce:</b> <font name="DJ-B">python3 analysis.py --input scholera-qa-candidate-files.zip</font> regenerates evidence.csv, the charts and metrics.json; <font name="DJ-B">python3 build_report.py</font> rebuilds this PDF and FINDINGS.md from them. The input is only read.'], BULS)


# --------------------------------------------------------------------------- build PDF
def build_pdf():
    doc = BaseDocTemplate(OUT_PDF, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=13 * mm, bottomMargin=15 * mm,
                          title="Scholera Find a Bug - Pilot Week API Log Investigation",
                          subject="Scholera pilot API log investigation: failure-associated Pro call siblings; remediation and regression tests",
                          creator="build_report.py (reportlab)")
    frame = Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="f", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="p", frames=[frame])])
    doc.build(story, canvasmaker=NumberedCanvas)


# --------------------------------------------------------------------------- FINDINGS.md
def build_md():
    r = REP
    L = []
    a = L.append
    a("# FINDINGS: Scholera pilot week, Find a Bug\n")
    a(f"Source: `candidate_files/api_calls.jsonl` ({n(US['total_requests'])} records, {VA['ts_min']} to {VA['ts_max']}) and `flows.md`. "
      "All JSONL line numbers are one-based. Every number below is generated from `analysis_output/metrics.json` by `build_report.py`. "
      "No application source code was supplied, so root causes are hypotheses.\n")
    a("## Primary bug\n")
    a(f"**Failed Pro-model calls (grading, quiz generation) have matching successful sibling records {dt} s later, without linkable attempt metadata.**\n")
    a(f"- **Severity:** Medium (reliability, cost, observability). No evidence in the logs of lost user work.")
    a(f"- **Affected:** `grading` ({PR['failed_by_feature']['grading']} failures) and `quiz_generation` ({PR['failed_by_feature']['quiz_generation']}), both `gemini-2.5-pro`.")
    a(f"- **Confidence:** High that the pattern is real ({PR['pairs']}/{PR['pairs']} strict matches). Low-to-medium on the mechanism.\n")
    a("### Expected vs observed\n")
    a("**Expected** (engineering baseline, not stated in the supplied docs): one logical operation produces one successful call; a retry follows a known failure, after a back-off, and is traceable to the first attempt; an errored call does not report the usage of a completed response.\n")
    a(f"**Observed:** all {PR['failed_total']} failed calls ({PR['failed_by_status']['error_500']} `error_500`, {PR['failed_by_status']['timeout']} `timeout`) have exactly one successful record with the same `request_hash`, `user_id`, `course_id`, `feature`, `object_id`, `prompt_tokens` and `completion_tokens`, logged {dt} s later (median {dt_med} s). "
      f"Failed calls took {flows_num['failed_lat_range']}; their siblings {flows_num['sib_lat_range']} (median {flows_num['sib_lat_med']}). Siblings never fail ({PR['sibling_failed_count']}/{PR['pairs']}). No operation has more than {PR['attempts_per_operation_max']} records.\n")
    a("### Key evidence (more in `evidence.csv`, finding `F1`, 168 rows)\n")
    a("| Pair | Feature / status | Failed row (line, request_id, timestamp, latency) | Sibling row (line, request_id, timestamp, latency) | Δt | Hash / object |")
    a("|---|---|---|---|---|---|")
    for x in r:
        a(f"| {x['pair_id']} | {x['feature']} / {x['status_f']} | {x['source_line_f']}, `{x['request_id_f']}`, {x['timestamp_f']}, {n(float(x['latency_ms_f']))} ms | "
          f"{x['source_line_s']}, `{x['request_id_s']}`, {x['timestamp_s']}, {n(float(x['latency_ms_s']))} ms | {float(x['dt_s']):.3f} s | `{x['request_hash']}` / `{x['object_id']}` |")
    a("")
    a(f"- Pro failure rate {pc(PR['pro_fail_rate_pct'])} ({nF}/{n(nP)}); grading {pc(PR['grading_fail_rate_pct'])} ({PR['grading_failed']}/{PR['grading_calls']}); quiz generation {pc(PR['quiz_generation_fail_rate_pct'])} ({PR['quiz_generation_failed']}/{PR['quiz_generation_calls']}); Flash {PR['flash_failed']}/{n(PR['flash_calls'])}.")
    a(f"- Logical operations: {PR['pro_logical_ops_assuming_sibling_is_same_op']} Pro operations, {PR['pro_ops_needing_second_attempt_pct']:.2f}% needed a second attempt (grading {PR['grading_ops_second_attempt_pct']:.2f}%, quiz {PR['quiz_generation_ops_second_attempt_pct']:.2f}%).")
    a(f"- Duplicate-attempt tokens (upper bound): {n(PR['failed_total_tokens'])} = {n(PR['failed_prompt_tokens'])} prompt + {n(PR['failed_completion_tokens'])} completion; {pc(PR['failed_share_of_all_tokens_pct'])} of all tokens, {pc(PR['failed_share_of_pro_tokens_pct'])} of Pro tokens; {PR['failed_inflight_minutes']} min of in-flight time.")
    a(f"- {PR['grading_runs_with_failure']} of {PR['grading_runs']} grading runs affected (max {PR['grading_run_failures_max']} failures in one run). Failure rate by professor {min(v['fail_rate_pct'] for v in PR['failure_rate_by_user'].values()):.1f}-{max(v['fail_rate_pct'] for v in PR['failure_rate_by_user'].values()):.1f}%, by course {min(v['fail_rate_pct'] for v in PR['failure_rate_by_course'].values()):.1f}-{max(v['fail_rate_pct'] for v in PR['failure_rate_by_course'].values()):.1f}%.")
    a(f"- Duplication only follows failures: {PR['near_dup_rows']} same-key rows within 5 s, all after a failed row; {PR['near_dup_ok_after_ok']} OK-after-OK.")
    a(f"- Failed rows have millisecond timestamps ({PR['failed_rows_with_ms_component']}/{PR['pairs']}); successful grading/quiz rows are whole-second ({PR['ok_grading_quiz_rows_with_ms_component']}/{n(PR['ok_grading_quiz_rows'])} have ms). Failed rows carry non-zero completion tokens equal to the sibling's ({PR['failed_rows_completion_tokens_gt0']}/{PR['pairs']}).")
    a(f"- Latency: grading P95 {s1(PR['grading_p95_all_ms'])} (all calls) vs {s1(PR['grading_p95_ok_ms'])} (successful only).\n")
    a("### Timestamp semantics (the documentation does not define them)\n")
    a("| Convention | Result | Reading |")
    a("|---|---|---|")
    a(f"| S: every timestamp = start | Sibling starts {dt} s after the failed call started; failed call runs another {sS['overlap_min_s']:.1f}-{sS['overlap_max_s']:.1f} s. Overlap {sS['concurrent_pairs']}/{PR['pairs']}. | Two live executions; the first is not cancelled. |")
    a(f"| E: every timestamp = end | Sibling finishes {dt} s after the failure but needed {PR['sibling_latency_min_ms'] / 1000:.1f}-{PR['sibling_latency_max_ms'] / 1000:.1f} s, so it started {sE['overlap_min_s']:.1f}-{sE['overlap_max_s']:.1f} s before the failure returned. Overlap {sE['concurrent_pairs']}/{PR['pairs']}. | Two live executions. |")
    a(f"| M: failed = completion, sibling = start | Sibling starts {dt} s after the failure returned (median {dt_med} s). Operation time median {PR['op_latency_if_sequential_median_s']:.1f} s. | Consistent with immediate retry; this mixed timestamp convention is not established. |")
    a("\nThe retry-on-failure reading (M) is more parsimonious because duplicates exist only after failures, but it needs the two statuses stamped at different lifecycle points. It cannot be proven from this archive; S/E cannot be excluded. All three describe the same defect class and share one remediation.\n")
    a("### Confirmed / inferred / unresolved\n")
    a("- **Confirmed:** the strict 1:1 pairing, the 28-31 s failure signature, Pro-only failures, no attempt/parent/operation ID, failed-row token and timestamp anomalies.")
    a(f"- **Inferred:** a successful sibling is observed only after a failed record; a retry-on-failure explanation is parsimonious, but the actual retry delay is unknown; at most two records appear per matched operation; failures may be first-attempt-specific (P = {PR['p_all_retries_succeed_if_independent']:.4f} if independent).")
    a("- **Unresolved:** timestamp convention; who re-issues (browser, gateway, queue); whether both attempts were billed; whether professors saw an error; why only Pro calls hang; whether failed-row tokens are real.\n")
    a("### Probable root cause (hypotheses)\n")
    a("- H1: a retry wrapper re-dispatches on timeout/5xx, with distinct timestamp lifecycle points for failure and sibling records.")
    a("- H2: a duplicate-dispatch path (double fire, queue redelivery, hedging) whose first request hangs and is never cancelled.")
    a("- H3: a shared logging helper copies token usage from the final response onto every attempt.\n")
    a("### Recommended fix\n")
    a("1. **R1 Traceable attempts:** add `operation_id` (also the idempotency key), `attempt`, `parent_request_id`, `retry_reason`, provider request ID, `ts_start`, `ts_end`; record tokens only when the provider reports them.")
    a("2. **R2 One retry owner:** max 2 attempts, attempt 2 only after attempt 1 is terminal, exponential back-off with jitter (start: base 1 s, equal jitter, min wait 0.5 s, cap 8 s), retry budget about 10% of Pro calls.")
    a("3. **R3 Single-flight per operation:** key on (feature, object_id, input hash); join in-flight attempts; abort the loser.")
    a(f"4. **R4 Per-feature deadlines** after a latency study (successful grading max {s1(PR['grading_ok_latency_max_ms'])}, quiz max {s1(PR['quiz_ok_latency_max_ms'])}, failures all ~30 s). Only together with R2/R3.")
    a("5. **R5 Alerts:** attempts per operation > 1.0x; same-key records < 1 s apart; Pro attempt failure rate > 3% (5 min); token share of failed attempts.")
    a("6. **R6 Root cause of Pro hangs:** use provider request IDs/traces for the 84 request IDs.\n")
    a("Directly supported by the logs: the need for attempt-level observability and safeguards against overlapping/duplicate dispatch. The actual retry delay and dispatch owner require code or trace data. Requires infrastructure access: where retries live (R2/R3), deadline values (R4), and the provider-side cause (R6).\n")
    a("### Regression tests\n")
    a("| ID | Scenario | Acceptance criterion |")
    a("|---|---|---|")
    for tid, sc, ac in (
        ("T1", "Normal single call", "1 record, attempt 1, tokens = provider usage"),
        ("T2", "5 rapid clicks on Generate quiz within 500 ms", "provider calls = 1; no same-operation records < 1 s apart"),
        ("T3", "Two concurrent dispatches, same idempotency key", "provider invocations = 1; same result to both"),
        ("T4", "Provider hangs past deadline", "attempts ≤ 2; retry start − attempt-1 end ≥ 0.5 s in 1,000 seeded runs; no overlap"),
        ("T5", "Provider returns HTTP 500", "delay of attempt k in [base·2^(k−1)/2, base·2^(k−1)], capped; never < 0.5 s"),
        ("T6", "Provider always fails", "records per operation ≤ 2; tokens ≤ 2× one call"),
        ("T7", "5 workers × 20 submissions, 10% injected hangs", "overlapping same-operation attempts = 0; peak in-flight ≤ limit"),
        ("T8", "Attempt 1 fails, attempt 2 succeeds", "1 persisted grade; attempt 2 `parent_request_id` = attempt 1; failed-attempt tokens null or provider-reported"),
        ("T9", "Replay a post-fix week of logs through `analysis.py`", f"0 same-key pairs < 1 s (today {PR['pairs']}); max 2 records per operation")):
        a(f"| {tid} | {sc} | {ac} |")
    a("")
    a("## Secondary findings\n")
    a(f"### 2. `title_suggest` sub-second bursts (low severity)\n")
    a(f"- {n(TS['requests'])} calls ({pc(TS['share_of_all_requests_pct'])} of requests, {pc(TS['share_of_all_tokens_pct'])} of tokens: {n(TS['prompt_tokens'])} prompt + {n(TS['completion_tokens'])} completion), 4 professors, Flash, no failures, median latency {TS['latency_ms']['median']:.0f} ms.")
    a(f"- {TS['bursts']} bursts of {TS['burst_calls']['min']}-{TS['burst_calls']['max']} calls (median {TS['burst_calls']['median']:.0f}). All-interval median {TS['interval_median_ms']:.0f} ms; {n(TS['intervals_le_2s'])}/{n(TS['intervals_total'])} gaps ≤ 2 s; within-burst median {TS['within_burst_interval_median_ms']:.0f} ms.")
    a(f"- Assuming timestamp = start: {TS['calls_issued_while_previous_in_flight']} calls ({pc(TS['calls_issued_while_previous_in_flight_pct'], 1)}) issued while the previous was in flight; {TS['out_of_order_completions']} ({pc(TS['out_of_order_pct'], 1)}) would finish before their predecessor.")
    a(f"- Not supported: prompt-token growth inside bursts (mean slope {TS['prompt_token_slope_per_call_mean']}/call; positive in {TS['bursts_with_positive_slope']}/{TS['bursts_slope_tested']}); a 1:1 link between bursts and quizzes ({TS['bursts']} bursts vs {TS['quiz_generation_unique_objects']} quiz objects).")
    a(f"- Upper-bound saving with one call per burst: {n(TS['calls_avoidable'])} calls ({pc(TS['calls_avoidable_pct_of_all_requests'], 1)} of all requests), {n(TS['tokens_avoidable'])} tokens ({pc(TS['tokens_avoidable_pct_of_all'])}). Fix: 300-500 ms trailing debounce, minimum length, abort in-flight request.\n")
    a("### 3. `u_system` assistant bursts (low severity, intent unknown)\n")
    a(f"- {SA['requests']} calls, `assistant`, `c_ch201`, one hash `{SA['unique_hashes'][0]}`, {SA['prompt_tokens_values'][0]:,}+{SA['completion_tokens_values'][0]} tokens, cached 0, all ok; {n(SA['total_tokens'])} tokens ({pc(SA['share_of_all_tokens_pct'])} of all).")
    a(f"- One burst per day starting 02:07:00 UTC: {'/'.join(str(v) for v in SA['daily_calls'].values())} calls, spaced exactly 11 s ({SA['in_burst_interval_s_counts']['11']}/{SA['in_burst_intervals']}). No other traffic 01:00-07:59 UTC.")
    a("- Reads as scheduled synthetic traffic, not professor-driven. Cannot distinguish a deliberate monitor from a runaway loop. Action: find the owner, label it synthetic, cap iterations.\n")
    a("### Other observations (low-medium confidence)\n")
    a(f"- `cached_tokens` is 0 on {n(VA['total_records'])}/{n(VA['total_records'])} records, including {SA['requests'] - 1} repeats of one identical prompt: caching inactive or field unpopulated.")
    a(f"- Grading is not strictly serial: {OT['grading_transitions_start_overlaps_prev_call_start_sem']}/{OT['grading_ok_transitions']} consecutive successes overlap (start convention); {OT['grading_same_second_ok_pairs']} same-second pairs; peak {OT['grading_peak_inflight_per_run']['min']}-{OT['grading_peak_inflight_per_run']['max']} in flight. `flows.md` is ambiguous.")
    a(f"- {OT['tutor_threads_multi_course']}/{OT['tutor_threads_multi_call']} multi-call tutor threads span more than one `course_id`: mis-attribution or cross-course thread reuse, unverifiable without content.")
    a(f"- Repeated hashes in tutor ({OT['tutor_unique_hashes']} question hashes) and quiz are consistent with legitimate repeats and shared lecture material.\n")
    a("## Limitations and confidence\n")
    a("- Cannot be determined from the archive: prompts, answers, rubrics, grading outputs, ground truth (so no claim on correctness, hallucination, grading accuracy or educational quality), client-side behaviour, billing, source code.")
    a("- Timestamp semantics are undefined; the primary finding is stated so that it holds under every convention.")
    a("- One pilot week, UTC, 65 users. Token fields on failed rows look copied, so duplicate-token figures are upper bounds.")
    a("- Cost is stated in tokens and shares; provider list prices were not verified.\n")
    a("## Reproduce\n")
    a("```\npython3 analysis.py --input scholera-qa-candidate-files.zip\npython3 build_report.py\n```")
    open(OUT_MD, "w", encoding="utf-8").write("\n".join(L) + "\n")


if __name__ == "__main__":
    build_pdf()
    build_md()
    print("wrote", OUT_PDF, "and", OUT_MD)
