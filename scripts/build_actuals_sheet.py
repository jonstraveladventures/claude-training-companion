"""Generate the 'Session Log (actuals)' CSV from strength_log.jsonl.

Two sections:
  1. PER-EXERCISE PROGRESSION — heaviest working set per exercise per session date
  2. FULL SET-BY-SET LOG — every set, chronological

Run: python scripts/build_actuals_sheet.py
Outputs: data/actuals_log.csv  (upload to Google Sheets as a new/refreshed sheet)
"""
import json, csv, io, sys
from pathlib import Path
from collections import defaultdict

ROOT = Path(__file__).resolve().parents[1]
LOG = ROOT / "data" / "strength_log.jsonl"
sys.path.insert(0, str(ROOT / "src"))
from fitness.exercise_names import canon  # noqa: E402  (one alias table for every view)
from fitness import safe_write, setfmt  # noqa: E402

entries = []
with open(LOG) as f:
    for line in f:
        line = line.strip()
        if line:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as e:
                print(f"WARN strength_log: skipped malformed line: {e}", file=sys.stderr)
# Honour corrections: a later entry with correction_of=<logged_at> supersedes that
# original entry (which is dropped). The append-only JSONL stays the source of truth.
superseded = {e.get("correction_of") for e in entries if e.get("correction_of")}
entries = [e for e in entries if e.get("logged_at") not in superseded]
entries.sort(key=lambda e: e["session_date"])

# Collect all exercises and all dates
all_dates = sorted({e["session_date"] for e in entries})
best = defaultdict(dict)   # exercise -> {date: (weight or -1, best reps or 0, cell text)}
for e in entries:
    d = e["session_date"]
    for ex in e["exercises"]:
        name = canon(ex["name"])
        wt, at = setfmt.at_top(ex["sets"])
        # the same exercise twice on one date (two sessions): the heavier top set wins
        cand = (wt if wt is not None else -1, max((s.get("reps") or 0) for s in at) if at else 0,
                setfmt.compact(ex["sets"]))
        if d not in best[name] or cand[:2] > best[name][d][:2]:
            best[name][d] = cand


ex_history = {name: {d: t[2] for d, t in by_date.items()} for name, by_date in best.items()}

out = io.StringIO()
w = csv.writer(out)

w.writerow(["SESSION LOG (actuals) — auto-generated from strength_log.jsonl. Source of truth is the JSONL; this sheet is a view."])
w.writerow([])
w.writerow(["SECTION 1: PER-EXERCISE PROGRESSION (top working set per session: weight×reps×sets, or weight×12/12/7 when reps differ)"])
header = ["Exercise"] + all_dates
w.writerow(header)
# Order exercises by first appearance
first_seen = {}
for e in entries:
    for ex in e["exercises"]:
        first_seen.setdefault(canon(ex["name"]), e["session_date"])
for name in sorted(ex_history, key=lambda n: first_seen[n]):
    row = [name] + [ex_history[name].get(d, "") for d in all_dates]
    w.writerow(row)

w.writerow([])
w.writerow(["SECTION 2: FULL SET-BY-SET LOG (chronological)"])
w.writerow(["Date","Session","Exercise","Set #","Reps","Weight (kg)","RPE","Notes"])
for e in entries:
    for ex in e["exercises"]:
        for i, s in enumerate(ex["sets"], 1):
            w.writerow([
                e["session_date"],
                e.get("session_label",""),
                canon(ex["name"]),
                i,
                s.get("reps",""),
                s.get("weight_kg","") if s.get("weight_kg") is not None else "BW",
                s.get("rpe",""),
                s.get("notes", ex.get("notes","")),
            ])

csv_text = out.getvalue()
safe_write.write_text(ROOT / "data" / "actuals_log.csv", csv_text)
print(f"Wrote data/actuals_log.csv")
print(f"  Sessions: {len(entries)}")
print(f"  Exercises tracked: {len(ex_history)}")
print(f"  Date columns: {len(all_dates)}")
