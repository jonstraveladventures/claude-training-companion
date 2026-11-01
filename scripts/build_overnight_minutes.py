"""Export each night's minute-by-minute readings to a durable JSONL, and report the latest.

Downloads the wellness FIT files for any night not yet held (src/fitness/garmin_monitoring.py
says what is in them), keeps them in data/garmin_fit/, and writes:

data/overnight_minutes.jsonl: one line per night, starting from the last DAYS_BACK nights:
  {"date","offset_h","start_local","end_local","hr_n","hr_coverage","hr_min","hr_min_at",
   "hr_floor_1min","hr_low_held","hr_median","hr_second_half","stress_mean",
   "stress_rest_pct","resp_mean","resp_max","hr":[[min_from_start, bpm], ...],
   "stress":[[min, value], ...],"resp":[[min, br_per_min], ...]}

MERGES with the existing file and never drops a night. The last two nights are rebuilt on
each run, since the watch can upload a night in parts, and so is any night missing a day's
files after a failed download.

Run: .venv/bin/python scripts/build_overnight_minutes.py [--no-download]
"""
import datetime as dt
import json
import statistics as st
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
load_dotenv(ROOT / ".env")
from fitness import garmin_monitoring as gm, safe_write  # noqa: E402

CURVES = ROOT / "data" / "sleep_curves.jsonl"
OUT = ROOT / "data" / "overnight_minutes.jsonl"
DAYS_BACK = 120          # one download a day on the first run; raise it to reach further back
REFRESH = 2


def nights():
    if not CURVES.exists():
        raise SystemExit("No data/sleep_curves.jsonl yet: run scripts/build_sleep_curves.py first.")
    rows = (json.loads(l) for l in CURVES.read_text().splitlines() if l.strip())
    first = str(dt.date.today() - dt.timedelta(days=DAYS_BACK))
    return [r for r in rows if r["date"] >= first]


def days(r):
    """A night runs across two of Garmin's calendar days."""
    return [str(dt.date.fromisoformat(r["date"]) - dt.timedelta(days=1)), r["date"]]


def load_existing():
    if not OUT.exists():
        return {}
    return {r["date"]: r for r in
            (json.loads(l) for l in OUT.read_text().splitlines() if l.strip())}


def report(merged, date):
    r = merged[date]
    prev = [merged[d] for d in sorted(merged) if d < date][-14:]
    mean = lambda k: (round(st.mean(v), 1) if (v := [p[k] for p in prev if p.get(k) is not None])
                      else None)
    print(f"{date}: {r['hr_n']} HR readings ({r['hr_coverage']:.0%} of the minutes asleep)")
    print(f"  lowest {r['hr_min']} at {r['hr_min_at']}; held low {r['hr_low_held']} "
          f"(14-night mean {mean('hr_low_held')}); floor {r['hr_floor_1min']} "
          f"({mean('hr_floor_1min')}); median {r['hr_median']} ({mean('hr_median')})")
    print(f"  stress {r['stress_mean']} ({mean('stress_mean')}), {r['stress_rest_pct']}% rest; "
          f"respiration {r['resp_mean']} ({mean('resp_mean')}), peak {r['resp_max']}")


def main():
    merged = load_existing()
    todo = nights()
    fresh = {r["date"] for r in todo[-REFRESH:]}
    todo = [r for r in todo if r["date"] not in merged or r["date"] in fresh
            or not all((gm.FIT_DIR / d).exists() for d in days(r))]
    failed, skipped = [], []
    for r in todo:
        dates = days(r)
        if "--no-download" not in sys.argv:
            for d in dates:
                try:
                    held = (gm.FIT_DIR / d).exists()
                    gm.download(d, force=r["date"] in fresh)
                    if not held:
                        time.sleep(1)
                except Exception as e:
                    failed.append(f"{d}: {type(e).__name__}")
        series, bad = gm.read_days(dates)
        skipped += bad
        off = dt.timedelta(hours=r["offset_h"])
        start = dt.datetime.fromisoformat(r["start_local"]) - off
        end = dt.datetime.fromisoformat(r["end_local"]) - off
        s = gm.summarise(series, start, end, r["offset_h"])
        if s:
            merged[r["date"]] = {"date": r["date"], "offset_h": r["offset_h"],
                                 "start_local": r["start_local"], "end_local": r["end_local"], **s}
        else:
            failed.append(f"{r['date']}: no heart rate in the sleep window")

    if not merged:
        print("No nights to write yet: data/sleep_curves.jsonl has none in the last "
              f"{DAYS_BACK} days, or their downloads failed.")
        return
    safe_write.write_jsonl(OUT, [merged[d] for d in sorted(merged)])
    print(f"Wrote {OUT.relative_to(ROOT)} ({len(merged)} nights, {len(todo)} built)")
    for name, items in (("Failed", failed), ("Files that would not parse", skipped)):
        if items:
            print(f"{name}: {len(items)}: {sorted(set(items))[:10]}")
    report(merged, max(merged))


if __name__ == "__main__":
    main()
