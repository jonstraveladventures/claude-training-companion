"""Your plan in a form the checks can compare with the logs.  >>> SET YOUR OWN <<<

TRAINING_PLAN.md is the plan you read; this file is the same plan for scripts/coverage.py,
scripts/plan_check.py, scripts/check_prescription.py and scripts/weekly_review.py. Change both in the
same edit. The values below match the example plan.

START switches the plan check on: until it holds a date, nothing is judged as missed.
"""
from __future__ import annotations

from datetime import date, timedelta

START = None   # the Monday the plan begins, as "2026-01-05"

# ---------------------------------------------------------------- the weekly items (plan_check.py)
N, D, T, OFF = "normal", "down", "travel", "off"

# Weeks that aren't normal, and the target for aerobic hours. {Monday: (kind, hours or None)}
# An "off" week expects nothing. A week that isn't listed is a normal one with no target for hours.
WEEKS = {
    # "2026-01-05": (N, 3.0), "2026-01-26": (D, 2.0), "2026-02-02": (T, None),
}


def _i(key, label, where, normal=1, down=None, travel=0, start=None):
    """down defaults to the same as a normal week. start is for an item that begins after the plan does."""
    return {"key": key, "label": label, "where": where, "start": start,
            "per_week": {N: normal, D: normal if down is None else down, T: travel, OFF: 0}}


# How many days a week each thing should appear, and where it is found:
#   run:<kind>   vo2, threshold, hard (either of those), easy, long, strides or trial, from the run streams
#   ex:<regex>   an exercise in the strength log, by its canonical name, counted by day
#   gym          a day with 10 working sets or more
#   cross        an easy bike, row or other session that isn't a run
#   effort       "rpe" recorded on the last set of most exercises that week (1 or 0)
#   weigh_in     a line in the weight log
#   tick         something no device records: plan_check.py --tick KEY DATE
ITEMS = [
    _i("hard", "Quality run (intervals or threshold)", "run:hard", down=1),
    _i("long", "Long easy run", "run:long"),
    _i("easy", "Easy run", "run:easy"),
    _i("gym", "Gym sessions", "gym", 2, travel=1),
    _i("squat", "Squat", r"ex:squat"),
    _i("hinge", "Hinge", r"ex:romanian|deadlift|good morning"),
    _i("pull", "Row or pulldown", r"ex:\brows?\b|pull-?down|pull-?up"),
    _i("press", "Bench or shoulder press", r"ex:bench|press(?!down)"),
    _i("abs", "Abs", r"ex:ab wheel|rollout|crunch|leg raise|plank"),
    _i("effort", "Effort recorded for most exercises", "effort"),
    _i("weigh_in", "Weigh-in", "weigh_in"),
    _i("mobility", "Mobility", "tick"),
]

# Single weeks that differ from their kind: {Monday: {item key: how many}}. These win over the item's count.
BY_WEEK = {
    # "2026-02-09": {"hard": 0, "trial": 1},
}

# One-off jobs with a date, so that nothing waits on an event nobody is watching.
# (label, due date, where): "tick:<key>" or "tick:<key>*3" for three separate days, or "ex:<regex>"
DUE = [
    # ("Test the 5 km", "2026-02-01", "tick:test"),
]

# A week you mark as busy (plan_check.py --tick busy DATE) drops these items and asks for this share of the hours.
BUSY_DROPS = {"easy", "abs", "mobility"}
BUSY_SHARE = 0.7

LONG_MIN = 60        # minutes that make an easy run the long run
LONG_DAY = 6         # its day, Monday = 0: a run at the long-run limit on this day counts even if shorter
STRIDE_MS = 4.2      # metres a second that count as a stride (and at least 1.45 times the run's median)

# ---------------------------------------------------------------- coverage limits (coverage.py)
# Days a quality may go untrained before it alarms. Delete a line to stop tracking it.
RUN_LIMITS = {"threshold": 14, "vo2": 10, "easy": 7}
ROW_LIMIT = None     # e.g. 10, if easy rowing is part of the plan
STRENGTH_LIMITS = [  # (key, label, days, exercise pattern)
    ("squat", "Squat", 14, r"squat"),
    ("hinge", "Hinge (RDL, deadlift)", 14, r"romanian|deadlift|good morning"),
    ("power", "Power (jumps, throws)", 14, r"jump|med(icine)?[- ]ball|explosive|swing|plyo"),
]
# Running power that marks each quality, if your watch records it. None: judged by heart rate and the title.
THRESHOLD_W = None
VO2_W = None
TRIALS = set()       # dates of time trials, so that a hard run that day isn't taken for training

# ---------------------------------------------------------------- the workout checker (check_prescription.py)
UNIT = "kg"          # what the log's weights are in: "kg" or "lb"
MAX_SETS = 25        # working sets in one session, besides rehab and power primers
MAX_MIN = 90         # minutes in one session, run included; a run on its own on LONG_DAY is exempt
SET_MIN = 2.5        # minutes a working set takes with its rest and warm-ups: time a few of your own sessions
PRIMER_MIN = 1       # minutes a set of jumps or throws takes
# Exercises printed before every run, written as in a draft, and the minutes they take together.
PRE_RUN = [
    # {"name": "glute bridge", "sets": 2, "reps": "10"},
]
PRE_RUN_MIN = 10
HEAVY_KG = 60        # a squat or hinge of this much in all counts as heavy; trunk work goes after it
# Exercises that must not be prescribed, except as items marked "rehab": (pattern, exception or None, the reason shown).
BANNED = [
    # (r"upright row", None, "shoulder impingement"),
    # (r"\blunges?\b", r"reverse lunge", "left knee: no deep lunges"),
]
# Exercises that must not share a session: ([patterns], the reason shown).
NOT_TOGETHER = [
    # ([r"good[- ]morning", r"romanian|\brdls?\b"], "too much for one lower back"),
]
# If the gym's machines were replaced, the date: older machine and cable loads aren't compared.
NEW_KIT_FROM = None

# Example sessions for the two gym days, as in TRAINING_PLAN.md: (exercise, sets). Together they give every
# muscle its weekly floor (src/fitness/muscles.py); tests/test_plan_check.py checks that they still do.
UPPER = [("bench press", 3), ("barbell row", 3), ("incline dumbbell press", 3), ("lat pulldown", 2),
         ("dumbbell lateral raise", 4), ("face pulls", 2), ("cable external rotation", 2),
         ("overhead triceps extension", 2), ("dumbbell curl", 2)]
LOWER = [("back squat", 3), ("romanian deadlift", 3), ("ab wheel rollout", 4), ("bulgarian split squat", 3),
         ("seated leg curl", 2), ("standing calf raise", 4), ("tibialis raise", 2), ("hip abduction machine", 2),
         ("suitcase carry", 2)]

# ---------------------------------------------------------------- the weekly review (weekly_review.py)
MAIN_LIFT = "back squat"


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def week_of(d: date):
    """(kind, hours) for the week holding d."""
    return WEEKS.get(monday(d).isoformat(), (N, None))


def wanted(item, week: date, busy=frozenset()) -> int:
    """How many times the plan asks for an item in the week starting on that Monday."""
    day, key = week.isoformat(), item["key"]
    if not START or day < (item["start"] or START):
        return 0
    if day in busy and key in BUSY_DROPS:
        return 0
    return BY_WEEK.get(day, {}).get(key, item["per_week"][week_of(week)[0]])


def hours(week: date, busy=frozenset()):
    h = week_of(week)[1]
    return round(h * BUSY_SHARE, 1) if h and week.isoformat() in busy else h
