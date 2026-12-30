"""Check a drafted session against the log, then print it ready to paste.

    .venv/bin/python scripts/check_prescription.py draft.json [--force]

Every load in a prescribed session comes from what you have lifted, not from general knowledge of
what is typical. This reads a draft (JSON, below), looks up each exercise in data/strength_log.jsonl
(corrections honoured, names canonicalised), prints the recent working sets of each, and flags:

  ABOVE     the load is above the heaviest working load in the last three sessions of that exercise,
            by any amount: 2.5 kg is half as much again on a 5 kg raise
  NO REF    a load is given, but no recent session of the exercise has a load in the log
  UNIT      "per" is missing beside a load, or disagrees with the exercise or its log notes
            (60 kg per hand on a barbell bench whose 60 kg is the total)
  NEW       no history under this name; a related variant is shown if there is one, but loads don't
            transfer between variants (cable against dumbbell, machine against bar)
  NO LOAD   a loaded exercise with no load and no "load_note"
  OLD KIT   last done before NEW_KIT_FROM, when the gym's machines were replaced
  STALE     last done more than 6 weeks ago
  CONSTRAINT  breaks one of your standing constraints (BANNED and NOT_TOGETHER)
  UNMAPPED  the exercise has no line in src/fitness/muscles.py
  MISSING / ORDER  from coverage.py's list of muscles that are overdue or behind, most weekly sets missing
            first: the first two must get direct work within the first three items, the next two somewhere
            in the session. Abs, obliques and lower back go first or second, or straight after the heavy
            squats and hinges (HEAVY_KG or more in all), and never before one of those lifts. "order_ok"
            (a reason) clears an ORDER flag. A muscle is left out only on the athlete's word:
            "muscle_ok": {"abs": {"said": "their words"}}, shown in the checks above the block. The
            rule starts once the log covers four weeks
  WAIVER    "muscle_ok" names a muscle that isn't in src/fitness/muscles.py, or quotes nobody
  LONG      more than MAX_SETS working sets, besides rehab and power primers. A neglected muscle put in
            takes the place of something else. "long_ok" (a reason) clears it
  TIME      the whole session, run included, is estimated at more than MAX_MIN minutes: SET_MIN a working set
            (rehab included), PRIMER_MIN a primer set, PRE_RUN_MIN for the exercises before a run, and "run_min",
            to the nearest 5. Only the athlete can allow a longer one: "time_ok": {"said": "their words"}.
            A run on its own on LONG_DAY is the long run and is exempt
  DRAFT     the draft says something the printed line would hide or garble: sets or reps that aren't
            positive numbers, a load that isn't a positive number, a load written in "load_note" or a
            heavier one in the cue, a "display" that isn't the exercise named, a "when" on another day
            than "date", or a run that is mentioned but not given as "run". It can't be cleared

The settings (BANNED, NOT_TOGETHER, MAX_SETS, MAX_MIN, SET_MIN, PRIMER_MIN, PRE_RUN, PRE_RUN_MIN, LONG_DAY,
HEAVY_KG, NEW_KIT_FROM, UNIT) are in src/fitness/plan_items.py.

"ok" gives the reason for a flag. As plain text it clears an item's flag only when the item has one; an
item with several needs one reason each, {"ABOVE": "...", "STALE": "..."}, so a reason written for one
can't hide another. CONSTRAINT, UNIT and UNMAPPED can't be cleared: fix the draft, or the table.

When nothing is flagged, or every flag has its reason, it prints the session as plain text with
WhatsApp-style *bold*, each line written as "sets × reps @ load", so a rep range can never be read as a
load. --force prints the block anyway, with a line saying so, unless a muscle is MISSING or there is a
DRAFT flag.

Draft format:
{"date": "2026-01-05", "title": "Full body", "place": "Home gym",
 "intro": "2 reps in reserve on everything.",
 "sections": [{"name": "Main", "items": [
    {"name": "cable lateral raise", "sets": 2, "reps": "12-15", "load_kg": 7.5,
     "per": "side", "cue": "light, no swing"},
    {"name": "leg press", "sets": 3, "reps": "10",
     "load_note": "pick a weight with 2-3 left", "ok": "new machine"}]}],
 "outro": "Last session before the rest day."}

"per" is "hand", "side" or "total" wherever there is a load_kg, and "" for bodyweight.
"pair": "A" on two items in a row prints them as a pair to alternate, one set of each in turn.
"rehab": true marks rehabilitation work: it is outside the set limit and the muscle rule, and BANNED
doesn't apply to it. A draft with "kind": "rehab" and only such items skips the muscle rule altogether.

A session with a run gives it as "run", in words, and "run_min", its whole length in minutes, walks and
recoveries included, which can't be less than the minutes the words name. The exercises in PRE_RUN are printed
before it, so they are never written in the draft. The run comes first unless "run_last" is true. A run on its
own has no sections, and the muscle rule doesn't apply to it:
{"kind": "run", "date": "2026-01-07", "title": "Easy run", "run": "5 min walk, 35 min easy, 5 min walk", "run_min": 45}

Loads are compared only with sessions up to the draft's date. A heavier set in a session marked
"maintenance" still counts as lifted.
"""
import argparse
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.fitness import plan_items as P  # noqa: E402
from src.fitness.exercise_names import canon  # noqa: E402
from src.fitness.strength import active_entries  # noqa: E402

LOG = ROOT / "data" / "strength_log.jsonl"
HISTORY_DAYS = 28    # the muscle rule needs this much log before it says anything

# Movement families, so a new variant still shows what was done on its relatives.
FAMILIES = [
    ("lateral raise", ["lateral raise"]),
    ("shoulder press", ["shoulder press", "overhead press"]),
    ("bench / chest press", ["bench", "chest press", "push-up", "pushup"]),
    ("row", ["row"]),
    ("pulldown", ["pulldown", "pull-up", "pullup", "chin"]),
    ("squat", ["squat", "leg press"]),
    ("hinge", ["deadlift", "rdl", "romanian", "good morning", "hip thrust"]),
    ("leg curl", ["leg curl", "hamstring curl", "nordic"]),
    ("leg extension", ["leg extension"]),
    ("calf", ["calf"]),
    ("triceps", ["pushdown", "triceps", "skull"]),
    ("biceps curl", ["curl", "biceps"]),
    ("carry", ["carry"]),
    ("chest fly", ["fly", "pec deck"]),
]
BODYWEIGHT_OK = ["clamshell", "sit-back", "plank", "tibialis", "dead bug", "bird dog",
                 "knee raise", "push-up", "pushup", "pull-up", "pullup", "copenhagen", "hold",
                 "hyperextension", "back extension", "dragon flag", "ab wheel", "rollout", "nordic",
                 "glute bridge", "leg raise", "jump"]


def family(name: str):
    # Whole words only: "machine" must not match "chin", nor "narrow" match "row".
    for fam, keys in FAMILIES:
        if any(re.search(rf"\b{re.escape(k)}\b", name) for k in keys):
            return fam
    return None


def related(name, hist):
    """The latest session of each other variant in the same family, newest last."""
    fam = family(name)
    if not fam:
        return []
    rel = [(k, v) for k, v in hist.items() if k != name and family(k) == fam]
    return sorted(rel, key=lambda kv: kv[1][-1]["date"])[-4:]


NO_WAIVER = {"CONSTRAINT", "UNIT", "UNMAPPED", "DRAFT"}

# Whether a load is one hand's or side's, or the whole bar or stack. The name settles it for
# free weights; otherwise the latest log note that says. A goblet squat or a pullover holds one
# weight in both hands, so "dumbbell" in its name doesn't mean one in each.
ONE_WEIGHT = r"goblet|pullover"
EACH_NAME = r"dumbbell|\bdb\b|lateral raise|suitcase|(one|1|single)-arm"
TOTAL_NAME = r"barbell|^(back|front) squat$|^romanian deadlift$|^deadlift$|good morning"
EACH_NOTE = r"per (hand|side)\b|\ba hand\b|kg ?/ ?(hand|side)"
TOTAL_NOTE = r"total load|plate total|kg (in )?total"
A_SIDE = r"(\d+(?:\.\d+)?) ?kg (?:a|per|each) (?:side|hand)\b"  # "20 kg a side", beside a logged 40

MACHINE = (r"machine|cable|pec deck|pull-?down|face pull|push-?down|leg (curl|extension|press)|abductor|"
           r"belt squat|hip thrust|kickback|pullover|crunch|^chest-supported row")


def side_or_total(rec):
    """"each" or "total" when the note gives a weight per side that settles what the log stores."""
    m, top = re.search(A_SIDE, rec["notes"], re.I), top_load(rec)
    if not m or not top:
        return None
    return {float(m.group(1)): "each", 2 * float(m.group(1)): "total"}.get(float(top))


def load_unit(name, recs):
    """"each" (per hand or side), "total", or None when neither the name nor the log says."""
    if re.search(ONE_WEIGHT, name):
        return "total"
    if re.search(EACH_NAME, name):
        return "each"
    if re.search(TOTAL_NAME, name):
        return "total"
    for r in reversed(recs[-6:]):
        if side_or_total(r):
            return side_or_total(r)
        if re.search(EACH_NOTE, r["notes"], re.I):
            return "each"
        if re.search(TOTAL_NOTE, r["notes"], re.I):
            return "total"
    return None


def reason(flag, ok, n_flags):
    """The draft's reason for this flag, or None if it still blocks."""
    kind = flag.split(":")[0]
    if not ok or kind in NO_WAIVER:
        return None
    if isinstance(ok, dict):
        return ok.get(kind)
    return ok if n_flags == 1 else None


def load_history():
    hist = {}
    for e in active_entries(LOG):
        for ex in e.get("exercises") or []:
            sets = [s for s in ex.get("sets") or [] if isinstance(s, dict)]
            work = [s for s in sets if not s.get("warmup")]
            if sets and not work:  # warm-ups only: no working load to compare with
                continue
            hist.setdefault(canon(ex["name"].strip().lower()), []).append({
                "date": e["session_date"],
                "sets": work,
                "notes": ex.get("notes") or "",
                "maintenance": bool(ex.get("maintenance") or e.get("maintenance")),
            })
    for v in hist.values():
        v.sort(key=lambda r: r["date"])
    return hist


def fmt_sets(sets):
    parts = []
    for s in sets:
        w = s.get("weight_kg")
        r = s.get("reps") or (f"{s['hold_s']}s" if s.get("hold_s") else "?")
        parts.append(f"{r}@{w:g}" if isinstance(w, (int, float)) else f"{r}@BW")
    return ", ".join(parts)


def top_load(rec):
    ws = [s["weight_kg"] for s in rec["sets"] if isinstance(s.get("weight_kg"), (int, float))]
    return max(ws) if ws else None


def check_item(item, hist, today):
    name = canon(item["name"].strip().lower())
    flags, lines = [], []
    hist = {n: [r for r in rs if r["date"] <= today.isoformat()] for n, rs in hist.items()}
    hist = {n: rs for n, rs in hist.items() if rs}
    recs = hist.get(name, [])
    if P.NEW_KIT_FROM and re.search(MACHINE, name) and today.isoformat() >= P.NEW_KIT_FROM:
        fresh = [r for r in recs if r["date"] >= P.NEW_KIT_FROM]
        if recs and not fresh:
            flags.append(f"OLD KIT: last done {recs[-1]['date']}, before the gym's machines were replaced; "
                         "leave the load to be picked on the day")
        recs = fresh or recs
    load = item.get("load_kg")
    if isinstance(load, list):  # a range: judge the top of it
        load = max(load)
    # done with a weight lately, it needs a load even if it can be done without one
    loaded = not any(k in name for k in BODYWEIGHT_OK) or any(top_load(r) for r in recs[-3:])

    if recs:
        recent = [r for r in recs if not r["maintenance"]][-3:] or recs[-3:]
        # a heavier set on a day marked light was still lifted
        light = [r for r in recs if r["maintenance"] and r["date"] >= recent[0]["date"] and r not in recent]
        for r in recs[-3:]:
            tag = " (maintenance)" if r["maintenance"] else ""
            lines.append(f"    {r['date']}{tag}: {fmt_sets(r['sets'])}")
        for r in recs[-6:]:
            if re.search(r"correct|should (all )?have been|not the .* prescribed", r["notes"], re.I):
                lines.append(f"    note {r['date']}: {r['notes'][:160]}")
        tops = [t for t in (top_load(r) for r in recent + light) if t is not None]
        if load is not None and not tops:
            flags.append("NO REF: no load in the log for its recent sessions")
        if load is not None and tops:
            ref = max(tops)
            if load > ref:
                flags.append(f"ABOVE: {load:g} {P.UNIT} vs {ref:g} {P.UNIT}, the heaviest of the last "
                             f"{len(recent + light)} sessions")
        age = (today - date.fromisoformat(recs[-1]["date"])).days
        if age > 42:
            flags.append(f"STALE: last done {recs[-1]['date']} ({age} days)")
    rel = related(name, hist)
    if not recs:
        flags.append("NEW: no history under this name"
                     + ("; related variants below (loads don't transfer)" if rel else ""))
    for k, v in rel:
        lines.append(f"    related [{k}] {v[-1]['date']}: {fmt_sets(v[-1]['sets'])}")
        for r in v[-6:]:
            if re.search(r"correct|should (all )?have been", r["notes"], re.I):
                lines.append(f"      note {r['date']}: {r['notes'][:160]}")
                break

    from src.fitness import muscles as M
    if not item.get("rehab") and M.credits(name) is None:
        flags.append("UNMAPPED: add a line for it to src/fitness/muscles.py")
    if loaded and item.get("load_kg") is None and not item.get("load_note"):
        flags.append("NO LOAD: give load_kg or a load_note")
    if load is not None:
        per, unit = item.get("per"), load_unit(name, recs)
        if per not in ("hand", "side", "total"):
            flags.append('UNIT: say whether the load is per "hand", "side" or "total"')
        elif unit and (per == "total") != (unit == "total"):
            flags.append(f"UNIT: written as {per}, but this exercise is logged "
                         f"{'as the total' if unit == 'total' else 'per hand or side'}")
        elif not unit and tops_logged(recs) and per in ("hand", "side"):
            flags.append("UNIT: the log doesn't say what its figure is; write it as the total, or ask")
    if not item.get("rehab"):
        flags += [f"CONSTRAINT: {why}" for pat, but, why in P.BANNED
                  if re.search(pat, name) and not (but and re.search(but, name))]
    return name, flags, lines


def tops_logged(recs):
    return any(top_load(r) for r in recs)


def number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def names_match(name, display):
    """The display name is the exercise itself, with or without a note in brackets ("Pallof press (cable)")."""
    words = lambda s: set(re.findall(r"[a-z0-9]+", re.sub(r"\(.*?\)", "", s.lower())))  # noqa: E731
    return canon(display.strip().lower()) == name or words(name) == words(display)


KG = r"(\d+(?:\.\d+)?)\s*(?:kg|kilos?|lbs?|pounds)\b"


RUN_WORD = r"\b(runs?|running|jog(ging)?|strides)\b"


def named_minutes(text):
    """The minutes a run's text names: "2 x 10 min" is 20, and "30-35 min" is 35."""
    pat = r"(?:(\d+)\s*[x×]\s*)?(?:\d+\s*[-–]\s*)?(\d+(?:\.\d+)?)\s*min(?:ute)?s?\b"
    return sum(int(k or 1) * float(m) for k, m in re.findall(pat, text, re.I))


def run_checks(draft):
    """DRAFT flags for the run, so its time is counted and the exercises before it are printed once."""
    out, run = [], draft.get("run")
    secs = draft.get("sections") or []
    if run is not None and not (isinstance(run, str) and run.strip()):
        out.append('DRAFT: "run" must describe the run')
    elif run and not number(draft.get("run_min")):
        out.append('DRAFT: give "run_min", the run\'s whole length in minutes, walks and recoveries included')
    elif run and draft["run_min"] < named_minutes(run):
        out.append(f"DRAFT: run_min is {draft['run_min']:g}, but the run's text names {named_minutes(run):g} minutes")
    if draft.get("kind") == "run" and (not run or secs):
        out.append('DRAFT: a run on its own needs "run" and no sections')
    if not run and any(re.search(RUN_WORD, str(s or ""), re.I) for s in
                       [draft.get("title"), draft.get("intro"), draft.get("outro")] + [s.get("name") for s in secs]):
        out.append('DRAFT: it mentions a run; give the run as "run", so that its time is counted')
    before = {canon(it["name"].strip().lower()) for it in P.PRE_RUN}
    if run and any(canon(it["name"].strip().lower()) in before for s in secs for it in s["items"]):
        out.append('DRAFT: the exercises in PRE_RUN are added by "run"; take them out of the sections')
    return out


def draft_checks(draft):
    """DRAFT flags: anything that would make the printed line differ from what was checked."""
    out = run_checks(draft)
    when = re.search(r"\b(\d{1,2})\b", re.sub(r"\b20\d\d\b", "", str(draft.get("when") or "")))
    if when and int(when.group(1)) != date.fromisoformat(draft["date"]).day:
        out.append(f"DRAFT: \"when\" says {draft['when']}, but the date is {draft['date']}")
    for sec in draft.get("sections") or []:
        for it in sec["items"]:
            name = canon(it["name"].strip().lower())
            if not isinstance(it.get("sets"), int) or isinstance(it["sets"], bool) or it["sets"] < 1:
                out.append(f"DRAFT: {name}: sets must be a whole number, 1 or more")
            m = re.fullmatch(r"(\d+)(?:\s*[-–]\s*(\d+))?(?:\s*m)?", str(it.get("reps", "")).strip())
            if not m or int(m.group(1)) < 1 or (m.group(2) and int(m.group(2)) < int(m.group(1))):
                out.append(f'DRAFT: {name}: reps must read like "8", "8-12" or "30-40 m"')
            load = it.get("load_kg")
            loads = load if isinstance(load, list) else [load] if load is not None else []
            if not all(number(x) for x in loads) or (isinstance(load, list) and (len(load) != 2 or load != sorted(load))):
                out.append(f"DRAFT: {name}: load_kg must be a positive number, or a low and a high one")
                loads = []
            if load is not None and it.get("load_note"):
                out.append(f"DRAFT: {name}: give load_kg or load_note, not both")
            if re.search(KG, str(it.get("load_note") or ""), re.I):
                out.append(f"DRAFT: {name}: a weight goes in load_kg, where it is checked, not in load_note")
            if any(float(x) > max(loads, default=0) for x in re.findall(KG, str(it.get("cue") or ""), re.I)):
                out.append(f"DRAFT: {name}: the cue names a heavier weight than load_kg")
            if it.get("display") and not names_match(name, it["display"]):
                out.append(f"DRAFT: {name}: display \"{it['display']}\" is another exercise")
    return out


def render(draft):
    out = [f"*{draft['title']} – {draft.get('when', draft['date'])}"
           + (f" ({draft['place']})" if draft.get("place") else "") + "*"]
    if draft.get("intro"):
        out.append(draft["intro"])
    n = 0
    sections = draft.get("sections") or []
    if draft.get("run"):
        run = [{"name": "Before the run", "items": P.PRE_RUN}] if P.PRE_RUN else []
        run.append({"name": "Run", "text": draft["run"].strip(), "items": []})
        sections = sections + run if draft.get("run_last") else run + sections
    for sec in sections:
        out += ["", f"*{sec['name']}*"] if sec.get("name") else [""]
        if sec.get("text"):
            out.append(sec["text"])
        for i, it in enumerate(sec["items"]):
            n += 1
            pair, prev = it.get("pair"), sec["items"][i - 1].get("pair") if i else None
            if pair and pair != prev and i + 1 < len(sec["items"]) and sec["items"][i + 1].get("pair") == pair:
                out.append(f"_Pair: alternate {n} and {n + 1}, about 60 s between_")
            reps = str(it["reps"]).replace("-", "–")
            unit = "s" if it.get("hold") else "" if re.search(r"\d\s*m$", reps) else " reps"
            per = {"hand": " per hand", "side": " per side", "total": " total"}.get(it.get("per", ""), "")
            load = it.get("load_kg")
            if isinstance(load, list):
                load_s = f" @ {load[0]:g}–{load[1]:g} {P.UNIT}{per}"
            elif load is not None:
                load_s = f" @ {load:g} {P.UNIT}{per}"
            elif it.get("load_note"):
                load_s = f" @ {it['load_note']}"
            else:
                load_s = " @ bodyweight"
            each = " each side" if it.get("each_side") else ""
            line = f"{n}. {it['display'] if it.get('display') else it['name'].capitalize()} " \
                   f"{it['sets']} set{'' if it['sets'] == 1 else 's'} × {reps}{unit}{each}{load_s}"
            if it.get("cue"):
                line += f" – {it['cue']}"
            out.append(line)
    if draft.get("outro"):
        out += ["", draft["outro"]]
    return "\n".join(out)


PRIMER = r"primer|\bjumps?\b|\bhops?\b|explosive|plyo|med(icine)?[- ]ball|\bthrows?\b"
HEAVY = r"\b(back|front|barbell|box|smith machine|smith) squat|deadlift|romanian|\brdls?\b|good[- ]morning"
CORE = {"abs", "obliques", "lower_back"}  # brace worse when tired: first, or straight after the heavy lift
N_TOP, N_DUE = 2, 2  # muscles required near the top; further muscles required somewhere in the session


def is_heavy(name, item):
    """A squat or hinge of HEAVY_KG or more in all: the top of a range, both hands together."""
    load = item.get("load_kg")
    if isinstance(load, list):
        load = max(load)
    if item.get("per") in ("hand", "side"):
        load = 2 * (load or 0)
    return bool(re.search(HEAVY, name)) and (load or 0) >= P.HEAVY_KG


def said_words(ok):
    """The athlete's words from {"said": "..."}, or None. Any other reason isn't one."""
    return (str(ok.get("said") or "").strip() or None) if isinstance(ok, dict) else None


def waivers(muscle_ok):
    """{muscle: the athlete's words} for the muscles they have said to leave out."""
    return {m: said_words(w) for m, w in (muscle_ok or {}).items() if said_words(w)}


def priority_checks(items, as_of, hist=None, waived=None):
    """Neglected muscles go near the top, where they get done. From coverage.py's overdue and behind muscles,
    most weekly sets missing first: the first N_TOP must get direct work within the first three items, and the
    next N_DUE somewhere in the session. Abs, obliques and lower back go first or second, except on a day with
    a heavy squat or hinge, where they go straight after the last of those lifts, never before one, whatever
    their rank. A draft's "muscle_ok": {muscle: {"said": "..."}} leaves one out, and nothing else does."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import coverage
    from src.fitness import muscles as M
    flags = [f"WAIVER: no muscle called {m} in src/fitness/muscles.py"
             for m in waived or {} if m not in M.MUSCLES]
    said = waivers(waived)
    flags += [f'WAIVER: only the athlete can leave out {m}; quote them as {{"said": "..."}}, or give it a lighter version'
              for m in waived or {} if m in M.MUSCLES and m not in said]
    waived = said
    seq = [(canon(it["name"].strip().lower()), it) for it in items if not it.get("rehab")]
    heavy = [i for i, (n, it) in enumerate(seq, 1) if is_heavy(n, it)]
    last_heavy = heavy[-1] if heavy else 0
    for i, (n, _) in enumerate(seq[:last_heavy], 1):
        if i not in heavy and any(M.trains(n, m) for m in CORE):
            flags.append(f"ORDER: {n} (item {i}) tires the trunk before {seq[last_heavy - 1][0]} "
                         f"(item {last_heavy}); put it after")
    low = coverage.low_muscles(as_of)
    if not low:
        return flags, []
    ranked = coverage.neglect_order(low)
    top, due = ranked[:N_TOP], ranked[N_TOP:N_TOP + N_DUE]
    info = []
    for m in ranked:
        v = low[m]
        tag = " (top)" if m in top else " (due)" if m in due else ""
        info.append(f"{M.MUSCLES[m][0]}: {v['why']}, last direct {v['last'] or 'never'}{tag}")
        if hist and (m in top or m in due):
            opts = sorted(((r[-1]["date"], n) for n, r in hist.items() if M.trains(n, m)), reverse=True)[:4]
            if opts:
                info.append("    logged options: " + "; ".join(f"{n} ({d})" for d, n in opts))
    core_top = sum(1 for m in top if m in CORE)
    for m in top + due:
        if m in waived:
            continue
        pos = next((i for i, (n, _) in enumerate(seq, 1) if M.trains(n, m)), None)
        v = low[m]
        if pos is None:
            flags.append(f"MISSING: {M.MUSCLES[m][0]} ({v['why']}) gets no direct work in the session")
            continue
        if m not in top:
            continue
        if m in CORE:
            if pos < last_heavy and pos not in heavy:
                continue  # flagged above
            # the heavy lifts belong in the first three, so a late one doesn't push this down the session
            limit = (min(last_heavy, 3) if heavy else 1) + core_top
            if pos > limit and last_heavy > 3:
                flags.append(f"ORDER: {M.MUSCLES[m][0]} is item {pos}; move the heavy lifts into the first "
                             "three and put it straight after them")
                continue
        else:
            limit = 3
        if pos > limit:
            flags.append(f"ORDER: {M.MUSCLES[m][0]} is item {pos}; put it at {limit} or higher")
    return flags, info


def too_long(items):
    """The LONG flag, or none: working sets besides rehab and power primers, against MAX_SETS."""
    n = sum(int(it["sets"]) for it in items if not it.get("rehab") and not is_primer(it["name"]))
    return [f"LONG: {n} working sets, over {P.MAX_SETS}; swap something out"] if n > P.MAX_SETS else []


def session_minutes(draft):
    """The whole session's estimated length, run and rehab included, to the nearest 5 minutes."""
    items = [it for sec in draft.get("sections") or [] for it in sec["items"]]
    t = sum(int(it["sets"]) * (P.PRIMER_MIN if is_primer(it["name"]) else P.SET_MIN) for it in items)
    if draft.get("run"):
        t += draft["run_min"] + (P.PRE_RUN_MIN if P.PRE_RUN else 0)
    return 5 * math.floor(t / 5 + 0.5)


def over_time(draft):
    """The TIME flag, or none. Only the athlete's words clear it, apart from the long run."""
    n = session_minutes(draft)
    long_run = draft.get("kind") == "run" and date.fromisoformat(draft["date"]).weekday() == P.LONG_DAY
    if n <= P.MAX_MIN or long_run or said_words(draft.get("time_ok")):
        return []
    return [f"TIME: about {n} min in all, over {P.MAX_MIN}; cut it down, or ask the athlete and quote them in time_ok"]


def is_primer(name):
    return bool(re.search(PRIMER, canon(name.strip().lower())))


def rehab_only(draft):
    """A session of rehab and nothing else, which the muscle rule doesn't apply to."""
    items = [it for sec in draft.get("sections") or [] for it in sec["items"]]
    return draft.get("kind") == "rehab" and all(it.get("rehab") for it in items)


def constraints_session(names):
    return [f"CONSTRAINT: {why}" for pats, why in P.NOT_TOGETHER
            if all(any(re.search(pat, n) for n in names) for pat in pats)]


def enough_history(hist, on):
    """The muscle rule compares four-week averages, so it waits until the log covers four weeks."""
    first = min((r[0]["date"] for r in hist.values()), default=None)
    return bool(first) and (on - date.fromisoformat(first)).days >= HISTORY_DAYS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("draft")
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    draft = json.loads(Path(a.draft).read_text())
    today = date.fromisoformat(draft["date"])
    broken = draft_checks(draft)
    if broken:
        print("\n".join(f"!! {f}" for f in broken) + "\nFix the draft. No block printed.")
        sys.exit(1)
    hist = load_history()
    blocking, names = 0, []
    for sec in draft.get("sections") or []:
        for it in sec["items"]:
            name, flags, lines = check_item(it, hist, today)
            names.append(name)
            load = it.get("load_kg")
            print(f"- {name}: {it['sets']} × {it['reps']} @ "
                  f"{load if load is not None else it.get('load_note', 'BW')}")
            for ln in lines:
                print(ln)
            for f in flags:
                ok = reason(f, it.get("ok"), len(flags))
                print(f"    {'(ok: ' + ok + ') ' if ok else '!! '}{f}")
                if not ok:
                    blocking += 1
    for f in constraints_session(names):
        print(f"!! {f}")
        blocking += 1
    items = [it for sec in draft.get("sections") or [] for it in sec["items"]]
    pflags, info = [], []
    no_muscle_rule = rehab_only(draft) or draft.get("kind") == "run"
    if not no_muscle_rule and enough_history(hist, today):
        pflags, info = priority_checks(items, today, hist, draft.get("muscle_ok"))
    elif not no_muscle_rule:
        print("The muscle rule starts once the log covers four weeks.")
    if info:
        print("Muscles overdue or under their floor (coverage.py, most weekly sets missing first):")
        for ln in info:
            print("  " + ln)
    for f in too_long(items):
        ok = draft.get("long_ok")
        print(f"{'(ok: ' + str(ok) + ')' if ok else '!!'} {f}")
        blocking += not ok
    words = said_words(draft.get("time_ok"))
    print(f"Estimated time: about {session_minutes(draft)} min in all" + (f' (they said: "{words}")' if words else ""))
    for f in over_time(draft):
        print(f"!! {f}")
        blocking += 1
    for m, words in waivers(draft.get("muscle_ok")).items():
        print(f'(they said: "{words}") {m} left out')
    for f in pflags:
        if draft.get("order_ok") and f.startswith("ORDER"):
            print(f"(ok: {draft['order_ok']}) {f}")
        else:
            print(f"!! {f}")
            blocking += 1
    print()
    missing = any(f.startswith("MISSING") for f in pflags)
    if blocking and (missing or not a.force):
        print(f"{blocking} unresolved flag(s): fix the draft or give an 'ok' reason. No block printed.")
        sys.exit(1)
    block = render(draft)
    if blocking:
        block += f"\n\nPrinted with {blocking} check(s) unresolved."
    print(block)


if __name__ == "__main__":
    main()
