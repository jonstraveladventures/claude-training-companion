"""Deliberately bad inputs for the record-protection code. Everything is synthetic and stays
in temporary folders; no test touches data/ or the network.

Run: .venv/bin/python -m unittest discover -s tests
"""
import contextlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

from fitness import durable, safe_write, setfmt, strava_detail  # noqa: E402
from fitness import garmin_activities, garmin_sync  # noqa: E402
from stravalib.exc import RateLimitExceeded  # noqa: E402
import build_rowing_log as rowing  # noqa: E402


class SafeWrite(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)
        self.log = self.dir / "log.jsonl"
        self.log.write_text("".join(json.dumps({"id": i}) + "\n" for i in range(50)))

    def test_refuses_empty(self):
        before = self.log.read_bytes()
        with self.assertRaises(safe_write.RefusedWrite):
            safe_write.write_jsonl(self.log, [])
        self.assertEqual(self.log.read_bytes(), before)

    def test_a_first_run_with_nothing_to_write_is_allowed(self):
        new = self.dir / "new.jsonl"
        safe_write.write_jsonl(new, [])
        self.assertEqual(new.read_text(), "")

    def test_refuses_a_large_drop_but_allows_a_small_one(self):
        before = self.log.read_bytes()
        with self.assertRaises(safe_write.RefusedWrite):
            safe_write.write_jsonl(self.log, [{"id": i} for i in range(39)])
        self.assertEqual(self.log.read_bytes(), before)
        safe_write.write_jsonl(self.log, [{"id": i} for i in range(40)])
        self.assertEqual(len(self.log.read_text().splitlines()), 40)

    def test_a_failed_write_leaves_the_file_and_no_temporary(self):
        before = self.log.read_bytes()
        with mock.patch("fitness.safe_write.os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                safe_write.write_text(self.log, "half")
        self.assertEqual(self.log.read_bytes(), before)
        self.assertEqual([p.name for p in self.dir.iterdir()], ["log.jsonl"])

    def test_keeps_file_permissions(self):
        os.chmod(self.log, 0o600)
        safe_write.write_text(self.log, "x")
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)


class Merge(unittest.TestCase):
    def test_partial_nested_block_keeps_older_values(self):
        old = {"activity_id": 1, "garmin": {"avg_power": 400, "contact": 270}, "note": "keep me"}
        new = {"activity_id": 1, "garmin": {"avg_power": None, "contact": 271}, "zones": None}
        out, _ = durable.merge([new], {1: old}, {1})
        self.assertEqual(out[0]["garmin"], {"avg_power": 400, "contact": 271})
        self.assertEqual(out[0]["note"], "keep me")

    def test_a_new_value_wins_and_merged_ids_are_rebuilt(self):
        old = {"activity_id": 1, "avg_hr": 140, "merged_ids": [9]}
        out, _ = durable.merge([{"activity_id": 1, "avg_hr": 150, "merged_ids": []}], {1: old}, {1})
        self.assertEqual(out[0]["avg_hr"], 150)
        self.assertEqual(out[0]["merged_ids"], [])

    def test_raw_hrv_summary_without_readings_keeps_stored_readings(self):
        con = sqlite3.connect(":memory:")
        con.execute("create table garmin_daily(date text primary key, raw_json text)")
        stored = {"hrv": {"hrvSummary": {"lastNightAvg": 60}, "hrvReadings": [{"hrvValue": 60}]}}
        con.execute("insert into garmin_daily values ('2026-01-01', ?)", (json.dumps(stored),))
        rows = [{"date": "2026-01-01", "raw_json": json.dumps(
            {"hrv": {"hrvSummary": {"lastNightAvg": 61}, "hrvReadings": []}})}]
        garmin_sync._merge_raw(con, rows)
        hrv = json.loads(rows[0]["raw_json"])["hrv"]
        self.assertEqual(hrv["hrvReadings"], [{"hrvValue": 60}])
        self.assertEqual(hrv["hrvSummary"]["lastNightAvg"], 61)


class Rowing(unittest.TestCase):
    CSV = ("Log ID,Date,Description,Type,Work Time (Seconds),Work Distance\n"
           "101,2026-01-02 10:00:00,synthetic,RowErg,600,2000\n")

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        base = Path(d.name)
        (base / "csv").mkdir()
        self.patches = [mock.patch.object(rowing, "SRC", base / "csv"),
                        mock.patch.object(rowing, "API_CACHE", base / "cache.json"),
                        mock.patch.object(rowing, "OUT", base / "rowing_log.jsonl"),
                        mock.patch.object(rowing, "PM5_SESSIONS", [])]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.csv = base / "csv" / "old.csv"

    def run_main(self):
        with contextlib.redirect_stdout(io.StringIO()):
            rowing.main()

    def api_row(self, i, date):
        return {"id": i, "date": f"{date} 10:00:00", "type": "rower", "distance": 2000,
                "time": 6000, "stroke_rate": 20, "drag_factor": 120}

    def test_empty_sources_leave_the_log_alone(self):
        rowing.OUT.write_text(json.dumps({"log_id": 1, "date": "2026-01-01"}) + "\n")
        before = rowing.OUT.read_bytes()
        rowing.API_CACHE.write_text("[]")
        with self.assertRaises(safe_write.RefusedWrite):
            self.run_main()
        self.assertEqual(rowing.OUT.read_bytes(), before)

    def test_a_deleted_result_is_not_brought_back_by_an_old_csv(self):
        self.csv.write_text(self.CSV)
        rowing.API_CACHE.write_text(json.dumps([self.api_row(200, "2026-01-01")]))
        self.run_main()
        ids = [json.loads(l)["log_id"] for l in rowing.OUT.read_text().splitlines()]
        self.assertEqual(ids, [200])

    def test_a_csv_row_older_than_the_api_listing_stays(self):
        self.csv.write_text(self.CSV)
        rowing.API_CACHE.write_text(json.dumps([self.api_row(200, "2026-03-01")]))
        self.run_main()
        ids = [json.loads(l)["log_id"] for l in rowing.OUT.read_text().splitlines()]
        self.assertEqual(ids, [101, 200])

    def test_a_missing_source_is_not_a_deletion(self):
        self.csv.write_text(self.CSV)
        rowing.API_CACHE.write_text(json.dumps([self.api_row(200, "2026-03-01"), self.api_row(201, "2026-04-01")]))
        self.run_main()
        ids = lambda: [json.loads(l)["log_id"] for l in rowing.OUT.read_text().splitlines()]  # noqa: E731,E741
        rowing.API_CACHE.unlink()
        self.run_main()
        self.assertEqual(ids(), [101, 200, 201])
        rowing.API_CACHE.write_text(json.dumps([self.api_row(200, "2026-03-01")]))  # 201 deleted in the Logbook
        self.run_main()
        self.assertEqual(ids(), [101, 200])

    def test_a_value_only_the_old_log_holds_survives(self):
        rowing.API_CACHE.write_text(json.dumps([self.api_row(200, "2026-03-01")]))
        self.run_main()
        old = json.loads(rowing.OUT.read_text())
        old["splits"] = [[600, 2000, 20, 140]]
        rowing.OUT.write_text(json.dumps(old) + "\n")
        self.run_main()
        self.assertEqual(json.loads(rowing.OUT.read_text())["splits"], [[600, 2000, 20, 140]])


class PM5Splits(unittest.TestCase):
    STROKES = [{"elapsed_s": t, "distance_m": t * 4, "spm": 20, "hr": 140} for t in range(5, 181, 5)]

    def session(self, **summary):
        return {"summary": {"elapsed_s": 180, "distance_m": 720, **summary}, "strokes": self.STROKES}

    def test_a_piece_split_by_time(self):
        out = rowing._pm5_splits(self.session(split_type=0, split_size=60))
        self.assertEqual([s[:2] for s in out], [[60, 240], [60, 240], [60, 240]])

    def test_a_piece_split_by_distance_with_a_short_last_split(self):
        out = rowing._pm5_splits(self.session(split_type=1, split_size=500))
        self.assertEqual([s[:2] for s in out], [[125, 500], [55, 220]])

    def test_the_pm5s_own_records_win(self):
        sess = self.session(split_type=0, split_size=60)
        sess["splits"] = [{"split_time_s": 90, "split_distance_m": 360, "split_spm": 21, "split_hr": 150}]
        self.assertEqual(rowing._pm5_splits(sess), [[90, 360, 21, 150]])

    def test_a_session_without_split_details_gets_none(self):
        self.assertIsNone(rowing._pm5_splits(self.session()))


class SetSummaries(unittest.TestCase):
    def sets(self, *reps, w=22):
        return [{"reps": r, "weight_kg": w} for r in reps]

    def test_unequal_reps_are_shown_as_done(self):
        self.assertEqual(setfmt.compact(self.sets(12, 12, 7)), "22×12/12/7")

    def test_equal_reps_keep_the_short_form(self):
        self.assertEqual(setfmt.compact(self.sets(10, 10, 10), "kg"), "22kg×10×3")

    def test_a_heavier_warmup_is_not_the_top_set(self):
        sets = self.sets(10, 10) + [{"reps": 3, "weight_kg": 30, "warmup": True}]
        self.assertEqual(setfmt.compact(sets), "22×10×2")

    def test_holds(self):
        self.assertEqual(setfmt.compact([{"hold_s": 40, "weight_kg": 12}] * 4), "12×40s×4")

    def test_bodyweight_and_load_only(self):
        self.assertEqual(setfmt.compact([{"reps": 5, "weight_kg": None}] * 3), "BW×5×3")
        self.assertEqual(setfmt.compact([{"weight_kg": 22}] * 3), "22")


class Streams(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.db = Path(d.name) / "t.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
            create table activities(id integer primary key, start_time text);
            create table activity_details(activity_id integer primary key, fetched_at text,
              description text, gear_id text, device_name text, calories real, laps_json text,
              best_efforts_json text, raw_json text);
            create table activity_streams(activity_id integer primary key, fetched_at text,
              resolution text, streams_json text);
            insert into activities values (1, '2099-01-01T00:00:00+00:00');
            insert into activity_details(activity_id) values (1);
        """)
        con.commit()
        con.close()
        self.connect = lambda: sqlite3.connect(self.db)

    def run_backfill(self, client, **kw):
        with mock.patch.object(strava_detail, "connect", self.connect), \
             mock.patch.object(strava_detail, "_client", lambda: client), \
             mock.patch.object(strava_detail.time, "sleep", lambda s: None), \
             contextlib.redirect_stdout(io.StringIO()):
            return strava_detail.backfill(**kw)

    def test_a_rate_limit_retries_the_same_activity(self):
        client = mock.Mock()
        client.get_activity_streams.side_effect = [RateLimitExceeded("x"), {}]
        c = self.run_backfill(client)
        self.assertEqual(client.get_activity_streams.call_count, 2)
        self.assertEqual(c["missing"], [])

    def test_stopping_at_a_rate_limit_reports_the_activity_missing(self):
        client = mock.Mock()
        client.get_activity_streams.side_effect = RateLimitExceeded("x")
        c = self.run_backfill(client, wait=False)
        self.assertEqual(c["missing"], [1])

    def test_empty_streams_are_retried_when_recent(self):
        con = self.connect()
        con.execute("insert into activity_streams values (1, 'x', 'medium', '{}')")
        con.commit()
        con.close()
        client = mock.Mock()
        client.get_activity_streams.return_value = {}
        self.run_backfill(client, since_days=30)
        self.assertEqual(client.get_activity_streams.call_count, 1)
        client.reset_mock()
        self.run_backfill(client)
        self.assertEqual(client.get_activity_streams.call_count, 0)


class GarminRunDetails(unittest.TestCase):
    def test_failed_details_are_reported(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        db = Path(d.name) / "t.db"
        con = sqlite3.connect(db)
        con.execute("create table garmin_activities(garmin_id integer primary key)")
        con.commit()
        con.close()
        g = mock.Mock()
        g.get_activities.return_value = [{"activityId": 1, "activityType": {"typeKey": "running"}}]
        g.get_activity.side_effect = RuntimeError("down")
        out = io.StringIO()
        with mock.patch.object(garmin_activities, "_client", lambda: g), \
             mock.patch.object(garmin_activities, "connect", lambda: sqlite3.connect(db)), \
             contextlib.redirect_stdout(out):
            self.assertEqual(garmin_activities.sync(), 0)
        self.assertIn("1 of 1 run details failed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
