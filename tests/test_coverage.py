import json
import sqlite3
import sys
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import coverage as C  # noqa: E402
from src.fitness import muscles as M  # noqa: E402


def trace(blocks):
    """[(seconds, value), ...] -> (time, value) at 1 s."""
    v = [x for dur, x in blocks for _ in range(dur)]
    return list(range(len(v))), v


class Stretches(unittest.TestCase):
    def test_threshold_block_after_the_warm_up(self):
        t, w = trace([(13 * 60, 240), (10 * 60, 320), (5 * 60, 230)])
        st = C.stretches(t, w, 300, after=12 * 60)
        self.assertEqual(len(st), 1)
        self.assertAlmostEqual(st[0], 600, delta=60)

    def test_a_hard_warm_up_is_not_threshold_work(self):
        t, w = trace([(10 * 60, 310), (2 * 60, 200), (4 * 60, 390), (3 * 60, 150)])
        self.assertTrue(all(x < C.THR_MIN_S for x in C.stretches(t, w, 300, after=12 * 60)))

    def test_recoveries_split_reps_and_a_short_dip_does_not(self):
        t, w = trace([(12 * 60, 240)] + [(4 * 60, 390), (3 * 60, 130)] * 4)
        self.assertEqual(len([x for x in C.stretches(t, w, 360) if x >= 120]), 4)
        t, w = trace([(13 * 60, 240), (5 * 60, 320), (20, 200), (5 * 60, 320)])
        self.assertTrue(any(x >= 9 * 60 for x in C.stretches(t, w, 300, after=12 * 60)))


class Classify(unittest.TestCase):
    def kinds(self, name, raw=None, streams=None):
        return C.classify_run((1, name, "2026-01-10", json.dumps(raw or {}), json.dumps(streams) if streams else None))[1]

    def test_titles(self):
        self.assertEqual(self.kinds("VO2 5x4 (treadmill)"), {"vo2"})
        self.assertEqual(self.kinds("Intervals 6x3"), {"vo2"})
        self.assertEqual(self.kinds("Threshold intervals 3x10"), {"threshold"})
        self.assertEqual(self.kinds("5 km time trial"), {"trial"})
        self.assertEqual(self.kinds("Easy run, VO2 cancelled", {"average_heartrate": C.EASY_HR - 5}), {"easy"})

    def test_heart_rate_decides_an_untitled_run(self):
        t, hr = trace([(13 * 60, C.EASY_HR - 5), (12 * 60, C.THR_HR + 6)])
        self.assertEqual(self.kinds("Morning Run", streams={"time": t, "heartrate": hr}), {"threshold"})
        t, hr = trace([(40 * 60, C.EASY_HR - 5)])
        self.assertEqual(self.kinds("Morning Run", streams={"time": t, "heartrate": hr}), {"easy"})

    def test_a_run_with_nothing_recorded_is_unknown(self):
        self.assertEqual(self.kinds("Evening Run"), {"unknown"})
        self.assertEqual(self.kinds("Evening Run", {"average_heartrate": C.THR_HR}), {"unknown"})

    def test_rows_use_the_splits_heart_rate(self):
        e = C.EASY_HR
        row = {"type": "RowErg", "work_time_s": 1800, "avg_hr": e + 8, "splits": [[900, 3500, 20, e - 8], [900, 3500, 20, e - 2]]}
        self.assertTrue(C.easy_row(row))
        self.assertFalse(C.easy_row({**row, "splits": None}))
        self.assertIsNone(C.easy_row({**row, "splits": None, "avg_hr": None}))
        self.assertFalse(C.easy_row({**row, "work_time_s": 600}))

    def test_the_day_is_the_local_one(self):
        con = sqlite3.connect(":memory:")
        con.execute("create table activities (id, name, start_time, raw_json, sport)")
        con.execute("create table activity_streams (activity_id, streams_json)")
        con.execute("insert into activities values (1, 'x', '2026-01-18T22:30:00+00:00', ?, 'Run')",
                    (json.dumps({"start_date_local": "2026-01-19T01:30:00Z"}),))
        self.assertEqual([r[2] for r in C.runs(con, "2026-01-19", "2026-01-25")], ["2026-01-19"])
        self.assertEqual(C.runs(con, "2026-01-12", "2026-01-18"), [])


class Pauses(unittest.TestCase):
    def test_a_pause_ends_on_its_review_date(self):
        p = {"vo2": {"decided": "base block", "from": "2026-01-05", "review_by": "2026-03-01"}}
        self.assertTrue(C.status("vo2", "2026-01-01", 10, date(2026, 2, 1), p)[1].startswith("PAUSED"))
        self.assertTrue(C.status("vo2", "2026-01-01", 10, date(2026, 3, 2), p)[1].startswith("ALARM"))
        self.assertEqual(C.status("vo2", "2026-01-01", 10, date(2026, 1, 4), p)[1], "ok")


class Muscles(unittest.TestCase):
    def test_specific_patterns_sit_above_general_ones(self):
        for name, credit in [("seated calf raise", {"soleus": 1}), ("seated leg curl", {"hamstrings": 1}),
                             ("wrist curl", {"forearms": 1}), ("dumbbell curl", {"biceps": 1}),
                             ("adductor machine", {"adductors": 1}), ("knee rehab step-down", {}),
                             ("squat jump", {}), ("explosive push-ups", {})]:
            self.assertEqual(M.credits(name), credit, name)
        for name, muscle in [("1-arm cable rear-delt fly", "rear_delt"), ("side plank with hip dip", "obliques"),
                             ("lying leg raise with reverse curl", "abs"), ("pull down", "lats"),
                             ("seated cable rows", "mid_back"), ("triceps dip", "triceps"),
                             ("low-incline db bench", "upper_chest"), ("copenhagen plank", "adductors")]:
            self.assertTrue(M.trains(name, muscle), name)
        self.assertIsNone(M.credits("narrow stance thing"))
        for name in ("pallof press", "dead bugs", "hanging knee raises"):
            self.assertEqual(M.credits(name)["abs"], 0.5, name)

    def test_warm_ups_and_other_years_are_left_out(self):
        def day(d, *warm):
            return {"session_date": d, "exercises": [{"name": "Back squat", "sets": [
                {"reps": 5, "weight_kg": 60, "warmup": w} for w in warm]}]}
        sets = C.strength_sets(date(2026, 1, 20), [day("2026-01-10", True, True, False, None), day("2025-01-01", False)])
        self.assertEqual(sets, [("2026-01-10", "back squat")] * 2)

    def test_status(self):
        sets = [("2026-01-05", "face pulls")] * 3 + [("2026-01-05", "chest-supported row")] * 4 + [("2026-01-25", "back squat")]
        st = C.muscle_status(sets, date(2025, 12, 30), date(2026, 1, 26))
        self.assertAlmostEqual(st["rear_delt"]["wk"], (3 + 2) / 4)
        self.assertEqual((st["rear_delt"]["gap"], st["rear_delt"]["overdue"]), (21, True))
        self.assertEqual((st["quads"]["low"], st["quads"]["overdue"]), (True, False))
        self.assertEqual((st["abs"]["last"], st["abs"]["overdue"]), (None, True))

    def test_the_most_weekly_sets_missing_comes_first(self):
        # abs trained yesterday but well short still rank above triceps a fortnight ago and only just short
        sets = [("2026-01-25", "cable crunch")] * 4 + [("2026-01-12", "triceps pushdown")] * 18
        st = C.muscle_status(sets, date(2025, 12, 30), date(2026, 1, 26))
        self.assertEqual(C.neglect_order({m: st[m] for m in ("triceps", "abs")}), ["abs", "triceps"])
        tie = {m: {"wk": 0, "floor": 3, "gap": g, "limit": 14} for m, g in (("abs", 3), ("lats", 9))}
        self.assertEqual(C.neglect_order(tie), ["lats", "abs"])


if __name__ == "__main__":
    unittest.main()
