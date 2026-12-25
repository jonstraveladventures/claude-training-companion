import re
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import plan_check as PC  # noqa: E402
from src.fitness import muscles as M, plan_items as P  # noqa: E402

W1, W2, W3, W4 = date(2026, 1, 5), date(2026, 1, 12), date(2026, 1, 19), date(2026, 1, 26)
VO2 = P._i("vo2", "Intervals", "run:vo2")
HARD = P._i("hard", "Quality run", "run:hard", 2, down=1)
SQUAT = P._i("squat", "Squat", r"ex:squat")
GYM = P._i("gym", "Gym", "gym", 2, travel=1)
LATE = P._i("late", "Starts in week 3", "tick", start=W3.isoformat())
MOB = P._i("mobility", "Mobility", "tick")


def data(ex=(), ticks=(), runs=None):
    kinds = {k: set() for k in ("vo2", "threshold", "easy", "long", "strides", "trial")}
    kinds.update(runs or {})
    return {"ex": list(ex), "ticks": list(ticks), "runs": kinds, "aerobic": [], "weights": set(), "cross": set(),
            "run_log": [], "busy": set(), "unread": []}


class PlanFile(unittest.TestCase):
    """The settings in src/fitness/plan_items.py agree with each other. These run on your own plan."""

    def test_the_example_sessions_give_every_muscle_its_floor(self):
        for m, (label, floor, _) in M.MUSCLES.items():
            got = sum((M.credits(n) or {}).get(m, 0) * k for n, k in P.UPPER + P.LOWER)
            self.assertGreaterEqual(got, floor, label)

    def test_the_example_sessions_fit_the_set_limit(self):
        for s in (P.UPPER, P.LOWER):
            self.assertLessEqual(sum(k for _, k in s), P.MAX_SETS)

    def test_weeks_and_keys(self):
        keys = [i["key"] for i in P.ITEMS]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue(P.BUSY_DROPS <= set(keys))
        for day in [*P.WEEKS, *P.BY_WEEK, *([P.START] if P.START else [])]:
            self.assertEqual(date.fromisoformat(day).weekday(), 0, f"{day} is not a Monday")
        for day, counts in P.BY_WEEK.items():
            self.assertTrue(set(counts) <= set(keys), day)
        for i in P.ITEMS:
            if i["where"].startswith("ex:"):
                re.compile(i["where"][3:])


class Counting(unittest.TestCase):
    def setUp(self):
        for k, v in {"START": W1.isoformat(), "BY_WEEK": {W4.isoformat(): {"vo2": 0}}, "BUSY_DROPS": {"mobility"},
                     "WEEKS": {W1.isoformat(): (P.N, 3.0), W2.isoformat(): (P.OFF, None), W3.isoformat(): (P.D, 2.0)}}.items():
            p = mock.patch.object(P, k, v)
            p.start()
            self.addCleanup(p.stop)

    def test_misses_skip_the_weeks_that_expect_none(self):
        self.assertEqual(PC.misses(VO2, W4, data()), 2)   # not the week off, nor the week set to 0
        self.assertEqual(PC.misses(VO2, W4, data(runs={"vo2": {"2026-01-20"}})), 0)
        self.assertEqual(PC.misses(LATE, W2, data()), 0)

    def test_nothing_is_judged_without_a_start(self):
        with mock.patch.object(P, "START", None):
            self.assertEqual((P.wanted(VO2, W1), PC.misses(VO2, W4, data())), (0, 0))

    def test_an_unreadable_log_line_makes_strength_unknown_not_missed(self):
        d = {**data(), "unread": [93]}
        self.assertIsNone(PC.count(SQUAT, W3, d))
        self.assertEqual(PC.misses(SQUAT, W3, d), 0)
        self.assertEqual(PC.misses(VO2, W3, d), 2)

    def test_either_kind_of_quality_run_counts(self):
        d = data(runs={"vo2": {"2026-01-06"}, "threshold": {"2026-01-10"}})
        self.assertEqual(PC.count(HARD, W1, d), 2)

    def test_ticks_count_once_a_day(self):
        t = [{"date": "2026-01-06", "key": "mobility"}] * 2
        self.assertEqual(PC.count(MOB, W1, data(ticks=t)), 1)

    def test_a_few_sets_are_not_a_gym_session(self):
        ex = [("2026-01-06", "pallof press", [{"reps": 10}] * 5), ("2026-01-07", "back squat", [{"reps": 5}] * 10)]
        self.assertEqual(PC.count(GYM, W1, data(ex)), 1)

    def test_effort_is_the_last_set_of_most_exercises(self):
        full = [("2026-01-07", n, [{"reps": 5}, {"reps": 5, "rpe": 8}]) for n in "abcde"]
        self.assertEqual(PC.effort_done(full, W1), 1)
        self.assertEqual(PC.effort_done([(d, n, s[::-1]) for d, n, s in full], W1), 0)
        self.assertIsNone(PC.effort_done([], W1))

    def test_a_busy_week_drops_items_and_hours(self):
        busy = {W1.isoformat()}
        self.assertEqual((P.wanted(MOB, W1, busy), P.wanted(VO2, W1, busy), P.wanted(MOB, W1)), (0, 1, 1))
        self.assertEqual((P.hours(W1, busy), P.hours(W1), P.hours(W2)), (2.1, 3.0, None))

    def test_dated_jobs(self):
        jobs = [("Two easy tests", "2026-01-10", "tick:test*2"), ("First pull-up", "2026-02-01", r"ex:pull-?up")]
        with mock.patch.object(P, "DUE", jobs):
            self.assertEqual([s for *_, s in PC.due_status(date(2026, 1, 15), data())], ["OVERDUE by 5 d", "in 17 d"])
            t = [{"date": f"2026-01-1{i}", "key": "test"} for i in (1, 2)]
            ex = [("2026-01-14", "pull-up", [{"reps": 1}])]
            self.assertEqual(PC.due_status(date(2026, 1, 15), data(ex, t)), [])

    def test_surges(self):
        v = [2.4] * 600 + ([5.0] * 20 + [1.4] * 70) * 4
        self.assertEqual(PC.surges(list(range(len(v))), v), 4)
        self.assertEqual(PC.surges(list(range(600)), [2.4] * 600), 0)


class LongRunLimit(unittest.TestCase):
    def run_on(self, d, km, **k):
        return {"date": d, "distance_km": km, "counts_as_run": True, **k}

    def test_ten_per_cent_beyond_the_longest_in_30_days(self):
        runs = [self.run_on("2026-01-10", 7.43), self.run_on("2026-01-15", 6.55)]
        self.assertEqual(PC.cap_for(date(2026, 2, 9), runs)[0], 8.1)    # 8.173, rounded down: it is a limit
        self.assertEqual(PC.cap_for(date(2026, 2, 10), runs)[0], 7.2)   # the longer run has dropped out

    def test_walks_and_the_day_itself_do_not_count(self):
        runs = [self.run_on("2026-01-10", 5.0), self.run_on("2026-01-17", 12.0),
                self.run_on("2026-01-11", 9.0, counts_as_run=False)]
        self.assertEqual(PC.cap_for(date(2026, 1, 17), runs)[0], 5.5)


if __name__ == "__main__":
    unittest.main()
