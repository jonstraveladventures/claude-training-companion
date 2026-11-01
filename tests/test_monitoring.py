"""The minute-by-minute overnight readings. Everything is synthetic; no test touches data/
or the network.

Run: .venv/bin/python -m unittest discover -s tests
"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from fitness import garmin_monitoring as gm  # noqa: E402

T0 = dt.datetime(2026, 1, 1, 22, 0)


def minutes(values, step=60):
    return {T0 + dt.timedelta(seconds=i * step): v for i, v in enumerate(values)}


def series(hr, stress=(), resp=()):
    return {"hr": minutes(hr), "stress": minutes(stress), "resp": minutes(resp)}


class Timestamp16(unittest.TestCase):
    def test_low_bits_within_the_same_block(self):
        low = gm._seconds(T0) & 0xFFFF
        self.assertEqual(gm.from_timestamp_16(T0, (low + 60) & 0xFFFF),
                         T0 + dt.timedelta(seconds=60))

    def test_wraps_past_the_16_bit_boundary(self):
        last = gm.FIT_EPOCH + dt.timedelta(seconds=0x2FFFF - 30)
        self.assertEqual(gm.from_timestamp_16(last, 30),
                         gm.FIT_EPOCH + dt.timedelta(seconds=0x30000 + 30))


class Summary(unittest.TestCase):
    def end(self, n):
        return T0 + dt.timedelta(minutes=n)

    def test_one_odd_minute_sets_the_lowest_but_not_the_held_low(self):
        s = gm.summarise(series([50] * 60 + [37] + [50] * 60), T0, self.end(121), 2)
        self.assertEqual(s["hr_min"], 37)
        self.assertEqual(s["hr_min_at"], "01:00")
        self.assertGreaterEqual(s["hr_low_held"], 47)

    def test_readings_outside_the_window_are_ignored(self):
        s = gm.summarise(series([30] + [50] * 10), T0 + dt.timedelta(minutes=1), self.end(11), 0)
        self.assertEqual(s["hr_min"], 50)
        self.assertEqual(s["hr_n"], 10)

    def test_missing_minutes_are_not_filled_and_show_in_coverage(self):
        rows = {T0 + dt.timedelta(minutes=i): 50 for i in range(0, 100, 2)}
        s = gm.summarise({"hr": rows, "stress": {}, "resp": {}}, T0, self.end(100), 0)
        self.assertEqual(s["hr_n"], 50)
        self.assertEqual(s["hr_coverage"], 0.5)
        self.assertIsNone(s["resp_mean"])

    def test_a_held_low_needs_readings_close_together(self):
        rows = [(T0 + dt.timedelta(minutes=20 * i), 40) for i in range(6)]
        self.assertIsNone(gm.low_held(rows))

    def test_no_heart_rate_gives_nothing_rather_than_zeros(self):
        self.assertIsNone(gm.summarise(series([], [20], [12]), T0, self.end(10), 0))


class Files(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        (self.dir / "2026-01-01").mkdir()

    def test_a_damaged_file_is_reported_and_the_rest_are_kept(self):
        (self.dir / "2026-01-01" / "1_WELLNESS.fit").write_bytes(b"not a fit file")
        good = {"hr": {T0: 50}, "stress": {}, "resp": {}}
        (self.dir / "2026-01-01" / "2_WELLNESS.fit").write_bytes(b"x")
        real = gm.read_file
        with mock.patch.object(gm, "FIT_DIR", self.dir), \
             mock.patch.object(gm, "read_file",
                               lambda p: good if p.name.startswith("2_") else real(p)):
            out, skipped = gm.read_days(["2026-01-01"])
        self.assertEqual(out["hr"], {T0: 50})
        self.assertEqual(len(skipped), 1)
        self.assertIn("1_WELLNESS.fit", skipped[0])

    def test_no_saved_day_gives_empty_series(self):
        with mock.patch.object(gm, "FIT_DIR", self.dir):
            out, skipped = gm.read_days(["2020-01-01"])
        self.assertEqual(out["hr"], {})
        self.assertEqual(skipped, [])


if __name__ == "__main__":
    unittest.main()
