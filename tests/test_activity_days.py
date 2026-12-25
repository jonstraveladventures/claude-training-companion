"""The run and cross-training builders, run whole against a synthetic database in a temporary copy."""
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ActivityDays(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        for part in ("src", "scripts"):
            shutil.copytree(ROOT / part, self.dir / part, ignore=shutil.ignore_patterns("__pycache__"))
        (self.dir / "data").mkdir()
        self.run_script("init_db.py")
        # 22:30 UTC on the 20th is 08:30 on the 21st in Sydney
        self.add(1, "Run", 5000, {"start_date_local": "2026-01-21T08:30:00Z", "trainer": True})
        self.add(2, "Ride", 20000, {"start_date_local": "2026-01-21T08:30:00Z"}, start="2026-01-20T22:30:00+00:00")
        self.add(3, "Run", 3000, {"trainer": True}, start="2026-01-23T10:00:00+00:00")

    def add(self, i, sport, dist, raw, start="2026-01-20T22:30:00+00:00"):
        with sqlite3.connect(self.dir / "data" / "fitness.db") as con:
            con.execute("insert into activities (id, source, start_time, name, sport, distance_m, moving_time_s, avg_hr, "
                        "max_hr, raw_json) values (?,'strava',?,?,?,?,?,?,?,?)",
                        (i, start, "synthetic", sport, dist, 1800, 140, 150, json.dumps(raw)))
        con.close()

    def run_script(self, name):
        r = subprocess.run([sys.executable, str(self.dir / "scripts" / name)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def log(self, name, key="activity_id"):
        return {r[key]: r for r in map(json.loads, (self.dir / "data" / name).read_text().splitlines())}

    def test_an_activity_lands_on_the_local_day(self):
        self.run_script("build_run_log.py")
        self.run_script("build_cardio_log.py")
        self.assertEqual(self.log("run_log.jsonl")[1]["date"], "2026-01-21")
        self.assertEqual(self.log("cardio_log.jsonl")[2]["date"], "2026-01-21")

    def test_the_treadmill_log_gives_the_belt_distance_and_marks_walks(self):
        (self.dir / "data" / "treadmill_log.jsonl").write_text(
            '{"activity_id": 1, "machine_distance_km": 5.6}\n{"activity_id": 3, "activity": "walk"}\n')
        self.run_script("build_run_log.py")
        log = self.log("run_log.jsonl")
        self.assertEqual((log[1]["distance_km"], log[1]["distance_source"], log[1]["pace_reliable"]),
                         (5.6, "machine", False))
        self.assertTrue(log[1]["counts_as_run"])
        self.assertFalse(log[3]["counts_as_run"])


if __name__ == "__main__":
    unittest.main()
