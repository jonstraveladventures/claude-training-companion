"""Print the morning sleep table for one night.

Columns: last night, mean of the 14 stored nights before it, mean of the 182 nights before it,
and the best night on record with its date. Set WATCH_FROM to the date your present watch started:
the 6-month mean and the best then use only its nights, since watches score sleep differently.

Usage: .venv/bin/python scripts/sleep_table.py [YYYY-MM-DD]   (default: today)
Run after garmin_sync and build_overnight_minutes.py.
"""
import datetime as dt
import json
import sqlite3
import statistics as st
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WATCH_FROM = "2000-01-01"   # >>> SET YOUR OWN <<< the first night recorded by your present watch


def hm(s):
    m = int(round(s / 60))
    return f"{m // 60} h {m % 60:02d}"


def fmt(v, kind):
    if v is None:
        return "n/a"
    if kind == "dur":
        return hm(v)
    if kind == "pct":
        return f"{v:.1f}%"
    return f"{v:g}" if isinstance(v, int) or float(v).is_integer() else f"{v:.1f}"


def short(d):
    return dt.date.fromisoformat(d).strftime("%d %b").lstrip("0")


def hrv_band(raw):
    """Garmin's own HRV baseline and status for the night, from its raw JSON, or None."""
    s = ((json.loads(raw) if raw else {}).get("hrv") or {}).get("hrvSummary") or {}
    b = s.get("baseline") or {}
    if b.get("balancedLow") is None or b.get("balancedUpper") is None:
        return None
    return f"{b['balancedLow']}–{b['balancedUpper']} ms, status {s.get('status')}"


def main():
    night = sys.argv[1] if len(sys.argv) > 1 else dt.date.today().isoformat()
    start6 = (dt.date.fromisoformat(night) - dt.timedelta(days=182)).isoformat()
    start6 = max(start6, WATCH_FROM)

    if not (ROOT / "data" / "fitness.db").exists():
        sys.exit("No data/fitness.db yet: run scripts/init_db.py, then scripts/sync.py.")
    con = sqlite3.connect(ROOT / "data" / "fitness.db")
    gd = {}
    cols = ["sleep_duration_s", "deep_sleep_s", "light_sleep_s", "rem_sleep_s", "awake_sleep_s",
            "sleep_score", "hrv_overnight", "resp_sleep_avg", "body_battery_high", "training_readiness"]
    for row in con.execute(f"select date, {', '.join(cols)} from garmin_daily where date <= ?", (night,)):
        gd[row[0]] = dict(zip(cols, row[1:]))

    om = {}
    minutes = ROOT / "data" / "overnight_minutes.jsonl"
    for ln in minutes.read_text().splitlines() if minutes.exists() else []:
        r = json.loads(ln)
        if r["date"] <= night:
            om[r["date"]] = r

    # (label, source, key, kind, best direction: min / max / None, capped at 100)
    rows = [
        ("Asleep", gd, "sleep_duration_s", "dur", max, False),
        ("Deep", gd, "deep_sleep_s", "dur", max, False),
        ("Light", gd, "light_sleep_s", "dur", None, False),
        ("REM", gd, "rem_sleep_s", "dur", max, False),
        ("Awake", gd, "awake_sleep_s", "dur", min, False),
        ("Sleep score", gd, "sleep_score", "num", max, True),
        ("HR floor", om, "hr_floor_1min", "num", min, False),
        ("Lowest HR", om, "hr_min", "num", min, False),
        ("HRV (ms)", gd, "hrv_overnight", "num", max, False),
        ("Stress", om, "stress_mean", "num", min, False),
        ("Restful share", om, "stress_rest_pct", "pct", max, True),
        ("Breathing", om, "resp_mean", "num", None, False),
        ("Body battery high", gd, "body_battery_high", "num", max, True),
        ("Training readiness", gd, "training_readiness", "num", max, True),
    ]

    print(f"Night of {night}")
    print("| Signal | Last night | 14 nights | 6 months | Best |")
    print("|---|---|---|---|---|")
    notes = []
    for label, src, key, kind, better, capped in rows:
        last = src.get(night, {}).get(key)
        prior = sorted(d for d in src if d < night and src[d].get(key) is not None)
        p14 = prior[-14:]
        p6 = [d for d in prior if d >= start6]
        everything = [d for d in src if d >= WATCH_FROM and src[d].get(key) is not None]
        m14 = st.mean(src[d][key] for d in p14) if p14 else None
        m6 = st.mean(src[d][key] for d in p6) if p6 else None
        if better is None or not everything:
            best = "–"
        else:
            bv = better(src[d][key] for d in everything)
            hits = sorted(d for d in everything if src[d][key] == bv)
            top = capped and bv >= 100 or (key == "awake_sleep_s" and bv == 0)
            if top or len(hits) > 2:
                best = f"{fmt(bv, kind)} ({len(hits)} nights)"
            else:
                best = f"{fmt(bv, kind)} ({', '.join(short(d) for d in hits)})"
            # superlative sanity check: a best can't be worse than the mean of the same set
            mean_all = st.mean(src[d][key] for d in everything)
            if (better is max and bv < mean_all) or (better is min and bv > mean_all):
                notes.append(f"{label}: best {bv} is worse than its mean {mean_all:.1f}; check")
        if p14:
            cal = {(dt.date.fromisoformat(night) - dt.timedelta(days=i)).isoformat() for i in range(1, 15)}
            missing = sorted(cal - set(p14))
            if missing and label in ("Asleep", "HR floor"):
                notes.append(f"{label}: 14-night window reaches back past {len(missing)} missing night(s)")
        last_s = fmt(last, kind)
        if key == "hr_min" and last is not None and om.get(night, {}).get("hr_min_at"):
            last_s += f" at {om[night]['hr_min_at']}"
        print(f"| {label} | {last_s} | {fmt(m14, kind)} | {fmt(m6, kind)} | {best} |")
    raw = con.execute("select raw_json from garmin_daily where date = ?", (night,)).fetchone()
    print("Garmin's HRV band:", hrv_band(raw and raw[0]) or "none for this night")
    n6 = len([d for d in gd if start6 <= d < night and gd[d].get("sleep_duration_s") is not None])
    if n6 < 182:
        notes.append(f"6-month column covers {n6} nights")
    for n in notes:
        print("Note:", n)


if __name__ == "__main__":
    main()
