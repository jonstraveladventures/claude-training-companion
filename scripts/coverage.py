"""Training coverage check: when was each quality your goals need last trained?

Per-session checks (zones, logging, sleep) can't see a quality that has quietly stopped being
trained: every day looks fine on its own. This reads the actual logs and reports, per quality,
the days since it was last trained, the count over the last 28 days, and an alarm when the gap
passes its limit. The limits are in src/fitness/plan_items.py. A deliberate pause is recorded in
data/coverage_pauses.json with a review date; a pause past its review date alarms too, so a pause
can't become open-ended by default:

    {"threshold": {"decided": "2026-01-05, base block", "from": "2026-01-05", "review_by": "2026-03-01"}}

Keys are the quality keys: threshold, vo2, easy, row, and those in STRENGTH_LIMITS.

Run it in every weekly review, before any time trial or test, and whenever a block is changed:

    .venv/bin/python scripts/coverage.py [--as-of YYYY-MM-DD]

Runs are classified from the stored streams first:
  VO2:       "VO2" or "interval" in the title, or, with VO2_W set, at least two stretches of
             2 min or more with the 60 s mean power at or above it. A bike session titled VO2 counts too
  threshold: in a run that isn't a VO2 session, a stretch of 8 min or more after the warm-up with the
             60 s mean heart rate in zone 4 or above (src/fitness/zones.py), or "threshold" or "tempo"
             in the title. THRESHOLD_W is used only when the heart rate is unusable
  easy:      any other run
A title saying the session was cancelled, a run with nothing to judge it by ("unknown"), and a time trial
("trial", kept apart from training) are none of these. So title your interval sessions.

It then counts hard sets a week for each muscle (src/fitness/muscles.py) over the last 28 days.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.fitness.exercise_names import canon as canonical  # noqa: E402
from src.fitness import muscles as M  # noqa: E402
from src.fitness import plan_items as P  # noqa: E402
from src.fitness.strength import active_entries, bad_lines  # noqa: E402
from src.fitness.zones import PERSONAL_ZONE_UPPERS  # noqa: E402

DB = ROOT / "data" / "fitness.db"
ROWING = ROOT / "data" / "rowing_log.jsonl"
PAUSES = ROOT / "data" / "coverage_pauses.json"
TREADMILL = ROOT / "data" / "treadmill_log.jsonl"
CARDIO = ROOT / "data" / "cardio_log.jsonl"

THR_HR, THR_MIN_S = PERSONAL_ZONE_UPPERS[2][0], 8 * 60  # the top of zone 3
VO2_MIN_S = 2 * 60
DIP_ALLOW_S = 60  # a dip in the 60 s mean shorter than this (a ~20 s stop) doesn't break a stretch
WARMUP_S = 12 * 60  # threshold stretches must start after this, so a brisk warm-up isn't one
WINDOW = 28
EASY_HR = PERSONAL_ZONE_UPPERS[1][0]  # an average at or below the top of zone 2 makes an easy session
CALLED_OFF = r"cancel|skipped|abandon|instead of|\bno (vo2|threshold|intervals)\b"
TRIAL = r"time[- ]trial|\btt\b|parkrun"
VO2_TITLE = r"\bvo2|\bintervals?\b"

RUN_LABELS = {"threshold": "Threshold run (>=8 min continuous)", "vo2": "VO2 session", "easy": "Easy run"}


def muscle_status(sets, since, as_of):
    """{muscle: {"wk", "floor", "last", "gap", "limit", "overdue", "low", "why"}} from (date, canonical
    exercise) pairs. "wk" is fractional hard sets a week over the window; "last" is the last
    day with direct work (a full-set credit). Rehab and isometrics don't count, and
    strength_sets() has already left the warm-ups out. "overdue" means the direct-work gap has
    passed its limit; "low" means overdue or under the weekly floor."""
    hyp = [(d, e, M.credits(e) or {}) for d, e in sets if not re.search(M.NOT_HYPERTROPHY, e)]
    out = {}
    for m, (label, floor, limit) in M.MUSCLES.items():
        n = sum(cr.get(m, 0) for d, e, cr in hyp if d >= since.isoformat())
        last = max((d for d, e, cr in hyp if cr.get(m, 0) >= 1), default=None)
        gap = (as_of - date.fromisoformat(last)).days if last else None
        wk = n / (WINDOW / 7)
        why = []
        if wk < floor:
            why.append(f"{wk:.1f} < {floor} sets a week")
        overdue = limit is not None and (gap is None or gap > limit)
        if overdue:
            why.append(f"no direct work for {gap} d (limit {limit})" if gap is not None
                       else "no direct work in the last year")
        out[m] = {"label": label, "wk": wk, "floor": floor, "last": last, "gap": gap,
                  "limit": limit, "overdue": overdue, "low": bool(why), "why": "; ".join(why)}
    return out


def strength_sets(as_of, entries=None):
    """(date, canonical exercise) for each working set in the year to as_of, from the log
    (corrections honoured). Sets flagged as warm-ups are left out."""
    first, last = (as_of - timedelta(days=365)).isoformat(), as_of.isoformat()
    return [(e["session_date"], canonical(x["name"].strip().lower()).lower())
            for e in (active_entries() if entries is None else entries)
            if first <= e["session_date"] <= last
            for x in e.get("exercises") or [] if x.get("name")
            for s in x.get("sets") or [] if not s.get("warmup")]


def low_muscles(as_of: date | None = None) -> dict:
    """The overdue and low muscles as of a date, as muscle_status gives them. Used by check_prescription.py
    to put the most neglected muscles near the top of every strength session."""
    as_of = as_of or date.today()
    since = as_of - timedelta(days=WINDOW - 1)
    st = muscle_status(strength_sets(as_of), since, as_of)
    return {m: v for m, v in st.items() if v["low"]}


def neglect_order(low: dict) -> list:
    """Overdue and low muscles, most neglected first: the most weekly sets missing against the floor over the
    window, then longest without direct work. Ranked by days alone, one session would send a muscle down the
    list while it was still well short."""
    return sorted(low, key=lambda m: (-missing_sets(low[m]), -neglect_days(low[m])))


def missing_sets(v):
    """Hard sets a week short of the floor, 0 once the four-week average reaches it."""
    return max(0.0, v["floor"] - v["wk"])


def neglect_days(v):
    """Days without direct work, counted only for muscles with a gap limit (a year if never)."""
    if v["limit"] is None:
        return 0
    return v["gap"] if v["gap"] is not None else 365


def local_date(start_time, raw):
    """The day it happened locally; Strava's start_time is UTC."""
    return (raw.get("start_date_local") or start_time)[:10]


def bike_intervals(c):
    """A cardio-log session that was VO2 intervals, by its title or the description in its "manual" block."""
    text = f"{c.get('name') or ''} {(c.get('manual') or {}).get('description') or ''}"
    return bool(re.search(VO2_TITLE, text, re.I)) and not re.search(CALLED_OFF, c.get("name") or "", re.I)


def row_hr(r):
    """Average heart rate of a row: the time-weighted splits, as Concept2's own average runs high."""
    sp = [(s[0], s[3]) for s in r.get("splits") or [] if s[0] and s[3]]
    return sum(t * h for t, h in sp) / sum(t for t, _ in sp) if sp else r.get("avg_hr")


def easy_row(r):
    """True for a row of 15 min or more at an easy heart rate, None when no heart rate was recorded."""
    if r.get("type") != "RowErg" or (r.get("work_time_s") or 0) < 15 * 60:
        return False
    hr = row_hr(r)
    return None if hr is None else hr <= EASY_HR


def runs(con, start, end):
    q = """select a.id, a.name, substr(a.start_time,1,10) d, a.raw_json, s.streams_json
           from activities a left join activity_streams s on s.activity_id=a.id
           where a.sport='Run' and substr(a.start_time,1,10) between ? and ? order by a.start_time"""
    day = lambda s, n: (date.fromisoformat(s) + timedelta(days=n)).isoformat()  # noqa: E731
    rows = [(i, name, local_date(d, json.loads(raw) if raw else {}), raw, s)
            for i, name, d, raw, s in con.execute(q, (day(start, -1), day(end, 1)))]
    return [r for r in rows if start <= r[2] <= end]


def stretches(t, w, line, dip=DIP_ALLOW_S, after=0):
    """Lengths (s) of stretches where the 60 s mean power stays >= line, short dips allowed.
    Only stretches starting at least `after` seconds into the run are returned."""
    t = np.asarray(t, float)
    w = np.asarray([x if x is not None else 0 for x in w], float)
    if len(t) < 10:
        return []
    grid = np.arange(t[0], t[-1] + 1)
    p = np.interp(grid, t, w)
    k = 60
    roll = np.convolve(p, np.ones(k) / k, mode="same")
    above = roll >= line - 1e-6  # a mean exactly on the line counts, whatever the rounding
    out, start, last_above = [], None, None
    for i, a in enumerate(above):
        if a and i >= after:
            if start is None:
                start = i
            last_above = i
        elif start is not None and i - last_above > dip:
            out.append(last_above - start + 1)
            start = None
    if start is not None:
        out.append(last_above - start + 1)
    return out


def classify_run(row):
    _id, name, d, raw, sj = row
    name_l = (name or "").lower()
    raw = json.loads(raw) if raw else {}
    treadmill = bool(raw.get("trainer")) or not raw.get("start_latlng")  # as build_run_log.py
    kinds, how = set(), "power"
    s = json.loads(sj) if sj else {}
    t, w, hr = s.get("time"), s.get("watts"), s.get("heartrate")
    outdoor_power = not treadmill and t and w
    if re.search(TRIAL, name_l):
        return d, {"trial"}, "name"
    called_off = bool(re.search(CALLED_OFF, name_l))
    if re.search(VO2_TITLE, name_l) and not re.search(r"threshold|tempo", name_l) and not called_off:
        kinds.add("vo2")
        how = "name"
    elif P.VO2_W and outdoor_power and sum(1 for x in stretches(t, w, P.VO2_W) if x >= VO2_MIN_S) >= 2:
        kinds.add("vo2")
    if "vo2" not in kinds:
        hr_ok = bool(hr) and max(x or 0 for x in hr) > EASY_HR  # never past zone 2: a dropout, or no hard work
        p_long = bool(P.THRESHOLD_W and outdoor_power) and any(
            x >= THR_MIN_S for x in stretches(t, w, P.THRESHOLD_W, after=WARMUP_S))
        if hr_ok and t and any(x >= THR_MIN_S for x in stretches(t, hr, THR_HR, after=WARMUP_S)):
            kinds.add("threshold")
            how = "heart rate"
        elif not hr_ok and p_long:
            kinds.add("threshold")
            how = "power (HR unusable)"
        elif re.search(r"threshold|tempo", name_l) and not called_off:
            kinds.add("threshold")
            how = "name"
    if kinds & {"vo2", "threshold"} and d in P.TRIALS:
        kinds = {"trial"}
    if not kinds and not (t and hr) and not outdoor_power:
        avg = raw.get("average_heartrate")  # no streams: only an easy average settles it
        kinds.add("easy" if avg and avg <= EASY_HR else "unknown")
        how = "average heart rate" if avg else "nothing recorded"
    if not kinds:
        kinds.add("easy")
    return d, kinds, how


def treadmill_walks():
    """Ids of walks the watch recorded as runs (the treadmill log's "activity": "walk")."""
    if not TREADMILL.exists():
        return set()
    lines = filter(str.strip, TREADMILL.read_text().splitlines())
    return {e.get("activity_id") for e in map(json.loads, lines) if e.get("activity") == "walk"}


def load_pauses():
    if not PAUSES.exists():
        return {}
    return json.loads(PAUSES.read_text())


def status(key, last, limit, as_of, pauses):
    gap = (as_of - date.fromisoformat(last)).days if last else None
    p = pauses.get(key)
    active = p and date.fromisoformat(p.get("from", "1900-01-01")) <= as_of
    if active and as_of <= date.fromisoformat(p["review_by"]):
        return gap, f"PAUSED to {p['review_by']} ({p['decided']})"
    expired = f"; pause ended {p['review_by']}" if active else ""
    if gap is None:
        return gap, "ALARM: none in the last year of logs" + expired
    return gap, "ok" if gap <= limit else f"ALARM: {gap} d > {limit} d{expired}"


def row_of(key, label, days, limit, since):
    ds = sorted(days)
    return key, label, ds[-1] if ds else None, sum(d >= since.isoformat() for d in ds), limit


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    a = ap.parse_args()
    as_of = date.fromisoformat(a.as_of)
    since = as_of - timedelta(days=WINDOW - 1)
    lookback = (as_of - timedelta(days=365)).isoformat()
    if not DB.exists():
        sys.exit("No data/fitness.db yet: run scripts/init_db.py, then scripts/sync.py.")
    con = sqlite3.connect(DB)
    pauses = load_pauses()
    rows = []

    # Runs
    dates = {k: [] for k in RUN_LABELS}
    by_name, other = set(), []
    unread = bad_lines()
    walks = treadmill_walks()
    for r in runs(con, lookback, as_of.isoformat()):
        if r[0] in walks:
            continue
        d, kinds, how = classify_run(r)
        for k in kinds:
            if k not in dates:  # a time trial, or a run that can't be judged
                other.append(f"{d} {r[1]} ({k})")
                continue
            dates[k].append(d)
            if how != "power" and k != "easy":
                by_name.add(f"{d} {k} by {how}")
    if CARDIO.exists():
        dates["vo2"] += [c["date"] for c in map(json.loads, filter(str.strip, CARDIO.read_text().splitlines()))
                         if lookback <= c["date"] <= as_of.isoformat() and bike_intervals(c)]
    for key, limit in P.RUN_LIMITS.items():
        rows.append(row_of(key, RUN_LABELS[key], dates[key], limit, since))

    # Strength (the log itself: corrections honoured, warm-ups left out)
    sets = strength_sets(as_of)
    for key, label, limit, pat in P.STRENGTH_LIMITS:
        rows.append(row_of(key, label, {d for d, e in sets if re.search(pat, e)}, limit, since))

    # Rowing
    rd = []
    if P.ROW_LIMIT and ROWING.exists():
        for line in ROWING.read_text().splitlines():
            r = json.loads(line)
            if r["date"] <= as_of.isoformat() and easy_row(r) is not False:
                rd.append(r["date"])
                if easy_row(r) is None and r["date"] >= since.isoformat():
                    other.append(f"{r['date']} row (no heart rate, taken as easy)")
    if P.ROW_LIMIT:
        rows.append(row_of("row", "Easy row", rd, P.ROW_LIMIT, since))

    print(f"Coverage as of {as_of} (window {WINDOW} d from {since})\n")
    if unread:
        print(f"DATA: strength_log.jsonl line(s) {', '.join(map(str, unread))} can't be read, so the strength and "
              "muscle alarms below may be a session that was done. Repair the line first.\n")
    in_log = {k for k, *_ in P.STRENGTH_LIMITS}
    print(f"{'quality':38} {'last':10} {'days':>4} {'n28':>4}  status")
    alarms = 0
    for key, label, last, n28, limit in rows:
        gap, st = status(key, last, limit, as_of, pauses)
        if unread and key in in_log and st.startswith("ALARM"):
            st = "UNKNOWN: unreadable log line" + st[5:]
        alarms += st.startswith("ALARM")
        print(f"{label:38} {last or '-':10} {gap if gap is not None else '-':>4} {n28:>4}  {st}")
    if by_name:
        print("\nClassified without power: " + "; ".join(sorted(by_name)[-6:]))
    if other:
        print("Not counted as training runs, or unsure: " + "; ".join(sorted(other)[-6:]))

    # Hypertrophy volume, per muscle
    print(f"\nHard sets a week by muscle (last {WINDOW} d; a full set to the muscles an exercise mainly "
          f"trains, half to the ones that assist; 'direct' is a full-set credit):")
    print(f"  {'muscle':32} {'sets/wk':>7} {'floor':>5}  {'last direct':11} {'days':>4}  status")
    st = muscle_status(sets, since, as_of)
    order = neglect_order({m: v for m, v in st.items() if v["low"]})
    for m in order + [m for m in st if m not in order]:
        v = st[m]
        alarms += v["overdue"] and not unread
        print(f"  {v['label']:32} {v['wk']:7.1f} {v['floor']:5}  {v['last'] or '-':11} "
              f"{v['gap'] if v['gap'] is not None else '-':>4}  {('UNKNOWN: ' if unread else 'OVERDUE: ') + v['why'] if v['overdue'] else 'behind: ' + v['why'] if v['low'] else 'on target'}")
    n_over = sum(v["overdue"] for v in st.values())
    n_low = sum(v["low"] and not v["overdue"] for v in st.values())
    print(f"  {n_over} overdue (no direct work within the limit), {n_low} trained recently but behind "
          f"on weekly sets, {len(st) - n_over - n_low} on target. One session clears OVERDUE; only the "
          f"four-week average clears behind")
    unmapped = sorted({e for d, e in sets if d >= lookback and M.credits(e) is None
                       and not re.search(M.NOT_HYPERTROPHY, e)})
    if unmapped:
        print("  not in src/fitness/muscles.py (add a line): " + ", ".join(unmapped))

    print(f"\n{alarms} item(s) need a session in the plan or a dated pause in data/coverage_pauses.json.")


if __name__ == "__main__":
    main()
