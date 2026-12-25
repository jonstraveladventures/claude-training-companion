"""The weekly review in one command: sync, rebuild the logs, then planned against done and coverage.

    .venv/bin/python scripts/weekly_review.py [--no-sync] [--as-of YYYY-MM-DD]

Prints the report and keeps it in data/reviews/<date>.md. It is a single command, so a scheduled task or cron
job can run it every Sunday evening without meeting a permission prompt. A step that fails is named at
the top of the report and the rest still runs, since a review on slightly old data beats none.
"""
import argparse
import json
import re
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
import coverage  # noqa: E402
from fitness import setfmt, strength  # noqa: E402
from fitness.exercise_names import canon  # noqa: E402
from fitness.plan_items import MAIN_LIFT  # noqa: E402

OUT = ROOT / "data" / "reviews"
REFRESH = [("sync.py", 240), ("build_run_log.py", 60), ("build_cardio_log.py", 60), ("build_rowing_log.py", 60),
           ("build_weight_log.py", 60), ("build_recovery_log.py", 60), ("build_actuals_sheet.py", 60)]


def run(script, timeout, *args):
    """(output, problem or None)"""
    try:
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / script), *args], cwd=ROOT,
                           capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return "", f"{script} took over {timeout} s"
    if r.returncode:
        return r.stdout, f"{script} failed: {(r.stderr.strip().splitlines() or ['no message'])[-1][:200]}"
    warned = [ln.strip()[:200] for ln in r.stderr.splitlines() if ln.startswith("WARN")]
    return r.stdout, f"{script}: " + "; ".join(warned) if warned else None


def rows(name, as_of):
    p = ROOT / "data" / name
    out = [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()] if p.exists() else []
    return sorted((r for r in out if r["date"] <= as_of), key=lambda r: r["date"])


def recovery(as_of):
    """The heart-rate floor and HRV Status over the last seven mornings, against a deload rule."""
    days = rows("recovery_log.jsonl", as_of)
    since = (date.fromisoformat(as_of) - timedelta(days=6)).isoformat()
    week = [r for r in days if r["date"] >= since]
    floors = [(r["date"], r["hr_floor"]) for r in days if r.get("hr_floor")]
    if not week:
        return ["Recovery: no nights recorded in the last seven days, so it can't be judged."]
    out, run, longest = [], 0, 0
    for d, f in floors:
        before = [x for e, x in floors if e < d][-14:]
        high = len(before) >= 7 and f >= mean(before) + 2
        if d >= since:
            run = run + 1 if high else 0
            longest = max(longest, run)
    now = [f for d, f in floors if d >= since]
    base = [f for d, f in floors if d < since][-14:]
    if now and base:
        out.append(f"Overnight heart-rate floor: {mean(now):.1f} on average this week ({len(now)} nights), against "
                   f"{mean(base):.1f} over the {len(base)} nights before.")
    else:
        out.append("Overnight heart-rate floor: not enough nights to judge.")
    status = [r.get("hrv_status") or "none" for r in week]
    out.append(f"HRV Status, oldest first: {', '.join(status)}.")
    bad = 0
    for s in reversed(status):
        if s not in ("UNBALANCED", "LOW", "POOR"):
            break
        bad += 1
    if longest >= 3 or bad >= 3:
        out.append("CONSIDER A LIGHTER WEEK: "
                   + ("the floor was 2 or more above its 14-night mean three mornings running" if longest >= 3
                      else f"HRV Status has been low for {bad} mornings") + ".")
    return out


def main_lift(as_of):
    """The latest working sets of the lift the plan is built on."""
    got = [(e["session_date"], setfmt.compact(x["sets"], "kg")) for e in strength.active_entries()
           if e["session_date"] <= as_of for x in e.get("exercises") or []
           if canon(x["name"].strip().lower()) == MAIN_LIFT]
    return [f"{MAIN_LIFT.capitalize()}, last three: " + "; ".join(f"{s} on {d}" for d, s in sorted(got)[-3:]) + "."] if got else []


def trials(as_of):
    """The latest time trials in the run log, so each can be read against the last."""
    got = [r for r in rows("run_log.jsonl", as_of) if r.get("counts_as_run")
           and (r["date"] in coverage.P.TRIALS or re.search(coverage.TRIAL, r.get("name") or "", re.I))]
    return ["Time trials (the whole recording, warm-up included): " + "; ".join(f"{r['date']} {r['distance_km']} km in "
            f"{r['moving_time_s'] // 60}:{r['moving_time_s'] % 60:02d}" for r in got[-4:])] if got else []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--no-sync", action="store_true")
    a = ap.parse_args()
    problems, fresh = [], []
    for script, limit in [] if a.no_sync else REFRESH:
        out, problem = run(script, limit)
        if script == "sync.py":
            fresh = [ln for ln in out.splitlines() if ln.startswith(("Newest data", "Last 30 days")) or "FAILED" in ln]
        if problem:
            problems.append(problem)
    parts = [f"Weekly review, {a.as_of}"]
    body = []
    for script in ("plan_check.py", "coverage.py"):
        out, problem = run(script, 60, "--as-of", a.as_of)
        body.append(out.strip())
        if problem:
            problems.append(problem)
    body.append("\n".join(main_lift(a.as_of) + trials(a.as_of) + recovery(a.as_of)))
    parts.append("\n".join(fresh) if fresh else "Not synced for this review: the logs are as they were.")
    if problems:
        problems = list(dict.fromkeys(problems))
        parts.append("PROBLEMS (figures may be out of date):\n" + "\n".join("  " + p for p in problems))
    text = "\n\n".join(parts + body) + "\n"
    OUT.mkdir(exist_ok=True)
    (OUT / f"{a.as_of}.md").write_text(text)
    print(text)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
