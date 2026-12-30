import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]
import check_prescription as cp  # noqa: E402
from src.fitness import plan_items as P  # noqa: E402

TODAY = date(2026, 1, 21)


def rec(d, *loads, notes="", light=False):
    return {"date": d, "sets": [{"reps": 12, "weight_kg": w} for w in loads], "notes": notes, "maintenance": light}


HIST = {"cable lateral raise": [rec("2026-01-02", 10, 10, notes="Load corrected 20 -> 10 kg"), rec("2026-01-12", 10, 10)]}


class Settings(unittest.TestCase):
    """The checks run on fixed settings, so that your own don't change what these tests mean."""

    def setUp(self):
        for k, v in {"BANNED": [(r"\blunges?\b", r"reverse lunge", "knee")], "MAX_SETS": 25, "HEAVY_KG": 60,
                     "NOT_TOGETHER": [([r"good[- ]morning", r"romanian|\brdls?\b"], "back")],
                     "NEW_KIT_FROM": None, "UNIT": "kg", "MAX_MIN": 75, "SET_MIN": 2.5, "PRIMER_MIN": 1,
                     "PRE_RUN": [{"name": "glute bridge", "sets": 2, "reps": "10"}], "PRE_RUN_MIN": 10,
                     "LONG_DAY": 6}.items():
            p = mock.patch.object(P, k, v)
            p.start()
            self.addCleanup(p.stop)

    def flags(self, hist=HIST, on=TODAY, **item):
        return [f.split(":")[0] for f in cp.check_item({"sets": 2, "reps": "12", **item}, hist, on)[1]]


class Items(Settings):
    def test_loads_come_from_the_log(self):
        lateral = {"name": "cable lateral raise", "per": "side"}
        self.assertEqual(self.flags(**lateral, load_kg=10), [])
        self.assertEqual(self.flags(**lateral, load_kg=12.5), ["ABOVE"])
        self.assertEqual(self.flags({"leg press": [rec("2026-01-12", None)]}, name="leg press", load_kg=80, per="total"), ["NO REF"])
        self.assertEqual(self.flags({"leg press": [rec("2025-11-01", 80)]}, name="leg press", load_kg=80, per="total"), ["STALE"])

    def test_a_new_variant_shows_its_relatives_and_corrections(self):
        _, flags, lines = cp.check_item({"name": "dumbbell lateral raise", "sets": 2, "reps": "12", "load_kg": 10,
                                         "per": "hand"}, HIST, TODAY)
        self.assertEqual([f.split(":")[0] for f in flags], ["NEW"])
        self.assertTrue(any("cable lateral raise" in ln for ln in lines))
        self.assertTrue(any("corrected" in ln for ln in lines))

    def test_units(self):
        hist = {"barbell bench press": [rec("2026-01-12", 60)],
                "machine shoulder press": [rec("2026-01-12", 60, notes="Plate total.")],
                "bulgarian split squat": [rec("2026-01-12", 14, notes="14 kg per hand")]}
        for name, load, per, bad in [("barbell bench press", 60, "hand", True), ("barbell bench press", 60, "total", False),
                                     ("machine shoulder press", 60, "side", True), ("bulgarian split squat", 14, "total", True),
                                     ("bulgarian split squat", 14, "hand", False), ("bulgarian split squat", 14, "", True)]:
            self.assertEqual("UNIT" in self.flags(hist, name=name, load_kg=load, per=per), bad, (name, per))
        self.assertNotIn("UNIT", self.flags(name="dumbbell goblet squat", load_kg=16, per="total"))
        self.assertIn("UNIT", self.flags(name="dumbbell goblet squat", load_kg=16, per="hand"))

    def test_later_sessions_and_replaced_machines_are_not_compared(self):
        hist = {"leg extension": [rec("2026-01-02", 50)], "barbell bench press": [rec("2026-01-25", 60)]}
        self.assertEqual(self.flags(hist, name="barbell bench press", load_kg=60, per="total"), ["NEW"])
        self.assertEqual(self.flags(hist, name="leg extension", load_kg=50, per="total"), [])
        with mock.patch.object(P, "NEW_KIT_FROM", "2026-01-10"):
            self.assertIn("OLD KIT", self.flags(hist, name="leg extension", load_kg=50, per="total"))

    def test_a_load_lifted_on_a_light_day_counts(self):
        hist = {"bulgarian split squat": [rec("2026-01-10", 12), rec("2026-01-20", 14, notes="per hand", light=True)]}
        self.assertEqual(self.flags(hist, name="bulgarian split squat", load_kg=14, per="hand"), [])
        self.assertEqual(self.flags(hist, name="bulgarian split squat", load_kg=16, per="hand"), ["ABOVE"])

    def test_a_bodyweight_exercise_needs_a_load_once_done_with_one(self):
        name = "back extension"
        self.assertEqual(self.flags({name: [rec("2026-01-12", None)]}, name=name), [])
        self.assertEqual(self.flags({name: [rec("2026-01-12", 10)]}, name=name), ["NO LOAD"])

    def test_constraints(self):
        lunge = {"name": "walking lunge", "load_kg": 10, "per": "hand"}
        self.assertIn("CONSTRAINT", self.flags(**lunge))
        self.assertNotIn("CONSTRAINT", self.flags(**lunge, rehab=True))
        self.assertNotIn("CONSTRAINT", self.flags(name="reverse lunge", load_kg=10, per="hand"))
        self.assertTrue(cp.constraints_session(["good morning", "romanian deadlift"]))
        self.assertFalse(cp.constraints_session(["good morning", "back squat"]))

    def test_unmapped(self):
        self.assertIn("UNMAPPED", self.flags(name="zercher hold march", load_kg=40, per="total"))

    def test_one_reason_clears_one_flag(self):
        self.assertEqual(cp.reason("ABOVE: x", "why", 1), "why")
        self.assertIsNone(cp.reason("ABOVE: x", "why", 2))
        self.assertEqual(cp.reason("STALE: x", {"ABOVE": "felt easy", "STALE": "back from a trip"}, 2), "back from a trip")
        for kind in ("CONSTRAINT", "UNIT", "UNMAPPED"):
            self.assertIsNone(cp.reason(f"{kind}: x", {kind: "why"}, 1))

    def test_a_warm_up_only_session_gives_no_working_load(self):
        e = [{"session_date": "2026-01-12", "exercises": [
            {"name": "Back squat", "sets": [{"reps": 5, "weight_kg": 60, "warmup": True}]}]}]
        with mock.patch.object(cp, "active_entries", lambda path: e):
            self.assertEqual(cp.load_history(), {})


class Session(Settings):
    def with_low(self, order, items, waived=None):
        """The muscle rule's flags with these muscles overdue, most neglected first."""
        low = {m: {"wk": 0, "floor": 3, "gap": 100 - i, "limit": 14, "last": None, "low": True, "why": "test"}
               for i, m in enumerate(order)}
        with mock.patch("coverage.low_muscles", lambda as_of: low):
            return [f.split(":")[0] for f in cp.priority_checks(items, TODAY, waived=waived)[0]]

    def test_neglected_muscles_go_near_the_top(self):
        order = ["abs", "rear_delt", "soleus", "upper_chest"]
        names = lambda *n: [{"name": x} for x in n]  # noqa: E731
        good = names("cable crunch", "face pulls", "goblet squat", "incline bench press", "seated calf raise")
        self.assertEqual(self.with_low(order, good), [])
        late = names("goblet squat", "incline bench press", "seated calf raise", "cable crunch", "face pulls")
        self.assertEqual(self.with_low(order, late), ["ORDER", "ORDER"])
        self.assertEqual(self.with_low(order, good[:-1]), ["MISSING"])
        # a row gives the rear delts half a set, which isn't direct work
        self.assertEqual(self.with_low(["rear_delt"], names("chest-supported row")), ["MISSING"])
        # rehab first doesn't push them down
        self.assertEqual(self.with_low(order, [{"name": "knee rehab", "rehab": True}] + good), [])

    def test_trunk_work_never_comes_before_a_heavy_lift(self):
        squat = {"name": "back squat", "load_kg": 90, "per": "total"}
        rdl = {"name": "romanian deadlift", "load_kg": [65, 70], "per": "total"}
        db = {"name": "dumbbell romanian deadlift", "per": "hand"}
        wheel, pulls = {"name": "ab wheel rollout"}, {"name": "face pulls"}
        low = ["abs", "rear_delt"]
        self.assertEqual(self.with_low(low, [squat, wheel, pulls]), [])
        self.assertEqual(self.with_low(low, [pulls, squat, rdl, wheel]), [])
        self.assertEqual(self.with_low([], [wheel, rdl]), ["ORDER"])
        self.assertEqual(self.with_low(low, [wheel, pulls, {**db, "load_kg": 20}]), [])
        self.assertTrue(self.with_low(low, [wheel, pulls, {**db, "load_kg": 32}]))

    def test_only_the_athletes_words_leave_a_muscle_out(self):
        items = [{"name": "bench press"}]
        for other in ("", "saved for Friday", {"reason": "sore"}, {"said": " "}):
            self.assertEqual(self.with_low(["abs"], items, {"abs": other}), ["WAIVER", "MISSING"], other)
        self.assertEqual(self.with_low(["abs"], items, {"abs": {"said": "skip abs today"}}), [])
        self.assertEqual(self.with_low([], items, {"abz": {"said": "x"}}), ["WAIVER"])

    def test_the_muscle_rule_waits_for_four_weeks_of_log(self):
        self.assertFalse(cp.enough_history({}, TODAY))
        self.assertFalse(cp.enough_history({"back squat": [rec("2026-01-02", 80)]}, TODAY))
        self.assertTrue(cp.enough_history({"back squat": [rec("2025-12-20", 80)]}, TODAY))

    def test_long_sessions(self):
        items = [{"name": "row", "sets": 25}, {"name": "knee rehab", "sets": 3, "rehab": True}, {"name": "squat jump", "sets": 3}]
        self.assertEqual(cp.too_long(items), [])
        self.assertEqual(len(cp.too_long(items + [{"name": "push-up", "sets": 1}])), 1)

    def draft(self, **item):
        return {"date": "2026-01-21", "title": "T", "sections": [{"items": [
            {"name": "back squat", "sets": 3, "reps": "5", "load_kg": 80, "per": "total", **item}]}]}

    def test_the_printed_line_is_what_was_checked(self):
        for ok in ({}, {"display": "Back squat (high bar)"}, {"reps": "30-40 m"}, {"load_kg": [70, 80]},
                   {"cue": "drop 5 kg if the back complains"}, {"load_kg": None, "load_note": "light band"}):
            self.assertEqual(cp.draft_checks(self.draft(**ok)), [], ok)
        for bad in ({"display": "Dumbbell biceps curl"}, {"display": "Back squat biceps curl"}, {"sets": 0},
                    {"sets": "3"}, {"reps": "0"}, {"reps": "12-8"}, {"reps": "5 @ 160 kg"}, {"load_kg": float("nan")},
                    {"load_kg": -5}, {"load_kg": [80, 70]}, {"cue": "or 160 kg"}, {"load_note": "heavy"},
                    {"load_kg": None, "load_note": "160 kg total"}):
            self.assertEqual(len(cp.draft_checks(self.draft(**bad))), 1, bad)
        self.assertTrue(cp.draft_checks({**self.draft(), "when": "Thu 22 Jan"}))
        self.assertEqual(cp.draft_checks({**self.draft(), "when": "Wed 21 Jan 2026"}), [])

    def test_the_block(self):
        items = [{"name": "lat pulldown", "sets": 2, "reps": "10", "load_kg": 55, "per": "total", "pair": "A"},
                 {"name": "cable lateral raise", "sets": 2, "reps": "12-15", "load_kg": 10, "per": "side", "pair": "A"}]
        d = {"title": "Upper", "date": "2026-01-21", "sections": [{"name": "Main", "items": items}]}
        b = cp.render(d)
        self.assertIn("2 sets × 12–15 reps @ 10 kg per side", b)
        self.assertEqual(b.count("Pair: alternate 1 and 2"), 1)
        self.assertIn("Cable lateral raise", b.splitlines()[-1])
        self.assertNotIn("abs", cp.render({**d, "muscle_ok": {"abs": {"said": "skip abs"}}}))
        with mock.patch.object(P, "UNIT", "lb"):
            self.assertIn("@ 55 lb total", cp.render(d))


class RunsAndTime(Settings):
    RUN = {"kind": "run", "date": "2026-01-21", "title": "Easy", "run": "5 min walk, 35 min easy, 5 min walk", "run_min": 45}

    def lift(self, sets, **more):
        return {"date": "2026-01-21", "title": "T", "sections": [{"name": "Main", "items": [
            {"name": "back squat", "sets": sets, "reps": "5", "load_kg": 80, "per": "total"}]}], **more}

    def test_a_run_gives_its_length(self):
        self.assertEqual(cp.draft_checks(self.RUN), [])
        self.assertEqual(cp.named_minutes("10 min easy, 2 x 10 min hard, 30-35 min easy"), 65)
        for bad in ({"run_min": None}, {"run_min": 40}, {"run": " "}, {"run": None}, {"sections": self.lift(3)["sections"]}):
            self.assertTrue(cp.draft_checks({**self.RUN, **bad}), bad)

    def test_a_run_must_be_given_as_one(self):
        self.assertTrue(cp.draft_checks(self.lift(3, title="Squats and a run")))
        self.assertEqual(cp.draft_checks(self.lift(3, title="Squats and a run", run="20 min easy", run_min=20)), [])

    def test_exercises_before_the_run_are_printed_once(self):
        b = cp.render(self.lift(3, run="20 min easy", run_min=20))
        self.assertLess(b.index("1. Glute bridge"), b.index("20 min easy"))
        self.assertLess(b.index("20 min easy"), b.index("2. Back squat"))
        last = cp.render(self.lift(3, run="20 min easy", run_min=20, run_last=True))
        self.assertLess(last.index("1. Back squat"), last.index("2. Glute bridge"))
        twice = self.lift(3, run="20 min easy", run_min=20)
        twice["sections"][0]["items"].append({"name": "Glute bridge", "sets": 2, "reps": "10"})
        self.assertEqual(len(cp.draft_checks(twice)), 1)
        with mock.patch.object(P, "PRE_RUN", []):
            self.assertNotIn("Before the run", cp.render(self.RUN))
            self.assertEqual(cp.session_minutes(self.RUN), 45)

    def test_the_whole_session_is_timed(self):
        self.assertEqual(cp.session_minutes(self.RUN), 55)
        self.assertEqual(cp.session_minutes(self.lift(10)), 25)
        jumps = self.lift(10)
        jumps["sections"][0]["items"].append({"name": "squat jump", "sets": 5, "reps": "3"})
        self.assertEqual(cp.session_minutes(jumps), 30)
        self.assertEqual(cp.over_time(self.lift(30)), [])
        self.assertEqual(len(cp.over_time(self.lift(20, run="35 min easy", run_min=35))), 1)

    def test_only_the_athletes_words_allow_a_longer_session(self):
        long = self.lift(20, run="35 min easy", run_min=35)
        self.assertEqual(len(cp.over_time({**long, "time_ok": "busy later in the week"})), 1)
        self.assertEqual(cp.over_time({**long, "time_ok": {"said": "I have two hours"}}), [])

    def test_the_long_run_is_exempt_on_its_day(self):
        run = {**self.RUN, "run": "100 min easy", "run_min": 100}
        self.assertEqual(len(cp.over_time(run)), 1)
        self.assertEqual(cp.over_time({**run, "date": "2026-01-25"}), [])
        self.assertEqual(len(cp.over_time(self.lift(20, date="2026-01-25", run="100 min easy", run_min=100))), 1)


if __name__ == "__main__":
    unittest.main()
