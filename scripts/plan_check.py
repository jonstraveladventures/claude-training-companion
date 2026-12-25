"""Planned against done: every weekly item in the plan, from the logs.

    .venv/bin/python scripts/plan_check.py [--as-of YYYY-MM-DD]      the last full week, and what was missed
    .venv/bin/python scripts/plan_check.py --cap 2026-01-18          the longest run allowed that day
    .venv/bin/python scripts/plan_check.py --tick mobility 2026-01-12 "20 min"
    .venv/bin/python scripts/plan_check.py --tick busy 2026-01-19    judge that week as a busy one

coverage.py asks when each quality was last trained; this asks whether each thing the plan names was
done. The items, the kinds of week and the dated jobs are in src/fitness/plan_items.py.

An item missed three weeks running should be moved, shortened or dropped rather than carried on as it is.
Weeks that expect none of it don't count either way. The week still running isn't judged; on its Sunday it
is shown as provisional, since an evening session can still count. A strength log line that can't be read
makes the strength items unknown, not missed.

Long-run limit: no run more than 10% beyond the longest of the 30 days before it. REFERENCES.md has the study.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import coverage as C  # noqa: E402
from src.fitness import plan_items as P  # noqa: E402
from src.fitness.exercise_names import canon  # noqa: E402
from src.fitness.strength import active_entries, bad_lines  # noqa: E402

DATA = ROOT / "data"
TICKS = DATA / "plan_ticks.jsonl"
GYM_SETS = 10        # working sets that make a gym session, so a few after a run aren't one
AEROBIC_HR = 110     # below this a hike or a breathing session isn't aerobic training
EFFORT_SHARE = 0.75  # of a week's exercises, with the effort recorded on the last working set
CAP, CAP_DAYS = 1.10, 30
MISSES = 3


def jsonl(name):
    p = DATA / name
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def surges(t, v):
    """Bursts of 8-45 s at stride speed."""
    T = np.arange(0, t[-1])
    V = np.interp(T, t, v)
    hi = V > max(P.STRIDE_MS, 1.45 * np.median(V))
    n = run = 0
    for x in list(hi) + [False]:
        if x:
            run += 1
        else:
            n += 8 <= run <= 45
            run = 0
    return n


def run_days(runs, as_of, con):
    """{kind: set of dates} for the runs up to as_of. Strides on a treadmill can't be seen in the watch's
    speed, so they count only from a tick. A long run is an easy run that is long enough, or one on the
    long-run day that reached the limit for that day."""
    walks = C.treadmill_walks()
    out = {k: set() for k in ("vo2", "threshold", "easy", "long", "strides", "trial", "unknown")}
    easy_ids = set()
    for r in C.runs(con, (as_of - timedelta(days=120)).isoformat(), as_of.isoformat()):
        if r[0] in walks:
            continue
        d, kinds, _ = C.classify_run(r)
        for k in kinds:
            out[k].add(d)
        if kinds != {"easy"}:
            continue
        easy_ids.add(r[0])
        s, raw = json.loads(r[4]) if r[4] else {}, json.loads(r[3]) if r[3] else {}
        t, v = s.get("time"), s.get("velocity_smooth")
        if t and v and raw.get("start_latlng") and not raw.get("trainer") and surges(t, v) >= 3:
            out["strides"].add(d)
    for r in runs:
        if not (r.get("counts_as_run") and r["activity_id"] in easy_ids):
            continue
        day = date.fromisoformat(r["date"])
        c = cap_for(day, runs)
        at_limit = c and day.weekday() == P.LONG_DAY and (r.get("distance_km") or 0) >= 0.95 * c[0]
        if (r["moving_time_s"] or 0) >= P.LONG_MIN * 60 or at_limit:
            out["long"].add(r["date"])
    return out


def aerobic(runs, rows, cardio):
    """[(date, hours)] of aerobic work: runs and incline walks, rows, and other sessions at 110 bpm or more."""
    return ([(r["date"], (r["moving_time_s"] or 0) / 3600) for r in runs]
            + [(r["date"], (r.get("work_time_s") or 0) / 3600) for r in rows]
            + [(c["date"], c["duration_min"] / 60) for c in cardio if (c.get("avg_hr") or 0) >= AEROBIC_HR])


def easy_cardio(c):
    """An easy bike or machine session: 18 min or more at an easy average, and not intervals."""
    return c["duration_min"] >= 18 and AEROBIC_HR <= (c.get("avg_hr") or 0) <= C.EASY_HR and not C.bike_intervals(c)


def exercises(entries):
    """[(date, canonical name, working sets)]"""
    return [(e["session_date"], canon(x["name"].strip().lower()),
             [s for s in x.get("sets") or [] if not s.get("warmup")])
            for e in entries for x in e.get("exercises") or [] if x.get("name")]


def gym_days(exs):
    n = {}
    for d, name, sets in exs:
        if "rehab" not in name:
            n[d] = n.get(d, 0) + len(sets)
    return {d for d, k in n.items() if k >= GYM_SETS}


def in_week(days, wk):
    a, b = wk.isoformat(), (wk + timedelta(days=6)).isoformat()
    return {d for d in days if a <= d <= b}


def effort_done(exs, wk):
    """1 if the effort was recorded for most of the week's exercises on gym days, 0 if not, None with no gym."""
    days = in_week(gym_days(exs), wk)
    done = [sets[-1].get("rpe") is not None for d, name, sets in exs if d in days and sets and "rehab" not in name]
    return None if not done else int(sum(done) / len(done) >= EFFORT_SHARE)


def count(item, wk, data):
    """How many days this week the item was done, or None if it can't be judged."""
    where, ticks = item["where"], {t["date"] for t in data["ticks"] if t["key"] == item["key"]}
    if data.get("unread") and where.startswith(("ex:", "gym", "effort")):
        return None
    if where == "effort":
        return effort_done(data["ex"], wk)
    if where == "run:hard":
        days = data["runs"]["vo2"] | data["runs"]["threshold"]
    elif where.startswith("run:"):
        days = data["runs"][where[4:]]
    elif where.startswith("ex:"):
        days = {d for d, n, sets in data["ex"] if sets and re.search(where[3:], n)}
    else:
        days = {"gym": gym_days(data["ex"]), "cross": data["cross"], "weigh_in": data["weights"]}.get(where, set())
    return len(in_week(days | ticks, wk))


def misses(item, last_week, data):
    """Weeks in a row, ending with last_week, in which the item fell short."""
    n, wk = 0, last_week
    while P.START and wk.isoformat() >= P.START:
        want = P.wanted(item, wk, data.get("busy", ()))
        got = count(item, wk, data) if want else None
        if want and got is not None:
            if got >= want:
                break
            n += 1
        wk -= timedelta(days=7)
    return n


def cap_for(day, runs):
    """(limit km, longest km, its date): no run on `day` should pass 110% of the longest in the 30 days before."""
    a, b = (day - timedelta(days=CAP_DAYS)).isoformat(), day.isoformat()
    prev = [(r["distance_km"], r["date"]) for r in runs
            if r.get("counts_as_run") and r.get("distance_km") and a <= r["date"] < b]
    if not prev:
        return None
    km, d = max(prev)
    return math.floor(CAP * km * 10 + 1e-6) / 10, km, d  # rounded down: it is a limit


def due_status(as_of, data):
    """[(label, due, state)] for the dated jobs not done yet."""
    out = []
    for label, due, where in P.DUE:
        if where.startswith("tick:"):
            key, _, n = where[5:].partition("*")
            done = len({t["date"] for t in data["ticks"] if t["key"] == key}) >= int(n or 1)
        else:
            done = any(sets and re.search(where[3:], name) for _, name, sets in data["ex"])
        if not done:
            left = (date.fromisoformat(due) - as_of).days
            out.append((label, due, f"OVERDUE by {-left} d" if left < 0 else f"in {left} d"))
    return out


def load(as_of):
    upto = as_of.isoformat()
    runs = [r for r in jsonl("run_log.jsonl") if r["date"] <= upto]
    rows = [r for r in jsonl("rowing_log.jsonl") if r["date"] <= upto]
    cardio = [c for c in jsonl("cardio_log.jsonl") if c["date"] <= upto]
    ticks = jsonl("plan_ticks.jsonl")
    days = run_days(runs, as_of, sqlite3.connect(C.DB))
    days["vo2"] |= {c["date"] for c in cardio if C.bike_intervals(c)}
    return {"run_log": runs, "runs": days, "aerobic": aerobic(runs, rows, cardio),
            "cross": {r["date"] for r in rows if C.easy_row(r) is not False}
            | {c["date"] for c in cardio if easy_cardio(c)},
            "unread": bad_lines(),
            "busy": {P.monday(date.fromisoformat(t["date"])).isoformat() for t in ticks if t["key"] == "busy"},
            "ex": [x for x in exercises(active_entries()) if x[0] <= upto],
            "weights": {w["date"] for w in jsonl("weight_log.jsonl") if w["date"] <= upto},
            "ticks": [t for t in ticks if t["date"] <= upto]}


def report(as_of, data):
    this = P.monday(as_of)
    wk = this if as_of.weekday() == 6 else this - timedelta(days=7)  # the last finished week
    busy = data["busy"]
    kind = P.week_of(wk)[0] + (", busy" if wk.isoformat() in busy else "")
    weeks = [wk - timedelta(days=7 * i) for i in range(3, -1, -1)]
    tonight = as_of == wk + timedelta(days=6) and as_of >= date.today()
    print(f"Planned against done, week of {wk} ({kind})")
    if not P.START:
        print("START isn't set in src/fitness/plan_items.py, so this shows what was done and judges nothing.")
    if tonight:
        print("PROVISIONAL: the week ends tonight. A session done this evening or not synced yet isn't here.")
    if data["unread"]:
        print(f"DATA: strength_log.jsonl line(s) {', '.join(map(str, data['unread']))} can't be read, so every "
              "strength item is unknown (-), not missed. Repair the line before changing the plan.")
    print(f"\n{'item':40} {'done':>4} {'plan':>4}  last four weeks  note")
    acts, short = [], []
    fmt = lambda x: "-" if x is None else str(x)  # noqa: E731
    for it in P.ITEMS:
        got = [count(it, w, data) for w in weeks]
        want = P.wanted(it, wk, busy)
        m = misses(it, wk, data)
        note = ""
        if P.START and not want:
            starts = it["start"] or P.START
            note = f"starts {starts}" if wk.isoformat() < starts else "none planned this week"
        elif want and got[-1] is not None and got[-1] < want:
            note = f"short{' so far' if tonight else ''}, {m} week(s) running"
            short.append(it["label"])
        if m >= MISSES:
            note = f"MISSED {m} WEEKS RUNNING{' unless done tonight' if tonight else ''}: move it, shorten it or drop it"
            acts.append(it["label"])
        print(f"{it['label']:40} {fmt(got[-1]):>4} {want or '-':>4}  {' '.join(fmt(g) for g in got):15}  {note}")

    done = [sum(h for d, h in data["aerobic"] if d in in_week({d}, w)) for w in weeks]
    target = P.hours(wk, busy)
    print(f"\nAerobic hours: {done[-1]:.1f}" + (f" of {target}" if target else "")
          + f"; last four weeks {', '.join(f'{x:.1f}' for x in done)}")
    zs = [(r["zones_pct"], r["moving_time_s"]) for r in data["run_log"]
          if r.get("zones_pct") and r.get("moving_time_s") and not r.get("walk") and r["date"] in in_week({r["date"]}, wk)]
    if zs:
        tot = sum(s for _, s in zs)
        z = {k: sum(p.get(k, 0) * s for p, s in zs) / tot for k in ("Z1", "Z2", "Z3", "Z4", "Z5")}
        print(f"Running time in zones 1-2: {z['Z1'] + z['Z2']:.0f}%; zones 4-5: {z['Z4'] + z['Z5']:.0f}%")
    for r in data["run_log"]:
        if r.get("counts_as_run") and r.get("distance_km") and r["date"] in in_week({r["date"]}, wk):
            c = cap_for(date.fromisoformat(r["date"]), data["run_log"])
            if c and r["distance_km"] > CAP * c[1]:
                print(f"Over the long-run limit: {r['date']}, {r['distance_km']} km against {c[0]} km")

    nxt = wk + timedelta(days=7)
    long_day = nxt + timedelta(days=P.LONG_DAY)
    nh, c = P.hours(nxt, busy), cap_for(long_day, data["run_log"])
    print(f"\nNext week ({nxt}, {P.week_of(nxt)[0]}{', busy' if nxt.isoformat() in busy else ''}): "
          + (f"{nh} aerobic hours; " if nh else "")
          + (f"no run over {c[0]} km on {long_day}, on the runs so far (longest in the {CAP_DAYS} days before: "
             f"{c[1]} km on {c[2]}). Run --cap again on the day." if c else "no run in the 30 days before the long run: start short."))
    dues = due_status(as_of, data)
    if dues:
        print("\nDated jobs:")
        for label, due, st in dues:
            print(f"  {due}  {st:14} {label}")
    print(f"\n{len(short)} item(s) short this week; {len(acts)} to move, shorten or drop"
          + (": " + ", ".join(acts) if acts else "") + ".")


def tick(key, day, note):
    known = {"busy"} | {i["key"] for i in P.ITEMS} | {w[5:].split("*")[0] for *_, w in P.DUE if w.startswith("tick:")}
    if key not in known:
        sys.exit(f"No plan item called {key}. Known: {', '.join(sorted(known))}")
    date.fromisoformat(day)
    with TICKS.open("a") as f:
        f.write(json.dumps({"date": day, "key": key, "notes": note,
                            "logged_at": datetime.now().astimezone().isoformat(timespec="seconds")},
                           ensure_ascii=False) + "\n")
    print(f"Ticked {key} on {day}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--cap", metavar="DATE")
    ap.add_argument("--tick", nargs="+", metavar=("KEY", "DATE"))
    a = ap.parse_args()
    if a.tick:
        return tick(a.tick[0], a.tick[1] if len(a.tick) > 1 else a.as_of, " ".join(a.tick[2:]))
    if a.cap:
        c = cap_for(date.fromisoformat(a.cap), jsonl("run_log.jsonl"))
        print(f"{a.cap}: no run over {c[0]} km (longest in the {CAP_DAYS} days before: {c[1]} km on {c[2]})"
              if c else f"{a.cap}: no run in the {CAP_DAYS} days before; start short")
        return
    if not C.DB.exists():
        sys.exit("No data/fitness.db yet: run scripts/init_db.py, then scripts/sync.py.")
    as_of = date.fromisoformat(a.as_of)
    report(as_of, load(as_of))


if __name__ == "__main__":
    main()
