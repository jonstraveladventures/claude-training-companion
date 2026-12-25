import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.fitness import setfmt  # noqa: E402
from src.fitness.strength import active_entries, bad_lines  # noqa: E402


class ActiveEntries(unittest.TestCase):
    def test_correction_replaces_original_and_bad_line_is_skipped(self):
        rows = [{"logged_at": "a", "session_date": "2026-01-10"},
                {"logged_at": "b", "session_date": "2026-01-10", "correction_of": "a"},
                {"logged_at": "c", "session_date": "2026-01-11"}]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.jsonl"
            p.write_text("\n".join(map(json.dumps, rows)) + "\n{broken\n")
            self.assertEqual([e["logged_at"] for e in active_entries(p)], ["b", "c"])
            self.assertEqual(bad_lines(p), [4])

    def ids(self, *rows):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "log.jsonl"
            p.write_text("\n".join(json.dumps({"session_date": "2026-01-10", **r}) for r in rows))
            return [e["logged_at"] for e in active_entries(p)]

    def test_repeats_and_rival_corrections(self):
        a, b, c = {"logged_at": "a"}, {"logged_at": "b", "correction_of": "a"}, {"logged_at": "c", "correction_of": "a"}
        self.assertEqual(self.ids(a, a), ["a"])                       # the same line twice
        self.assertEqual(self.ids(a, b, c), ["c"])                    # two corrections of one entry: the later
        self.assertEqual(self.ids(a, b, {**c, "correction_of": "b"}), ["c"])  # a correction corrected
        self.assertEqual(self.ids(a, {"logged_at": "d"}), ["a", "d"])  # an exercise added afterwards stays

    def test_a_missing_weight_says_what_it_means(self):
        for ex, want in [({"name": "leg press", "notes": "pin 16; the stack's weight in kg is unknown"}, "load unknown"),
                         ({"name": "band external rotation"}, "band"), ({"name": "tibialis raise"}, "BW"),
                         ({"name": "bulgarian split squat", "notes": "Bodyweight, per leg"}, "BW")]:
            self.assertEqual(setfmt.no_load(ex), want)


if __name__ == "__main__":
    unittest.main()
