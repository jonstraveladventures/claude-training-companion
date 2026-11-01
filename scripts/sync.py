"""Pull recent data from every service and say what is fresh and what is missing.

The default is a short window, fetched in about a minute: last week's activities and
Garmin days, plus detail for any activity in the last month that lacks it. --full re-pulls
the whole Strava history and a year of Garmin days, about 1,200 Garmin calls, for repairing
a rebuilt database only: Garmin rate-limits hard, and the morning check depends on it.

One service failing doesn't stop the others. The exit code is 1 if any stage failed.
"""
import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dotenv import load_dotenv

load_dotenv()

from fitness import strava_sync, strava_detail, garmin_sync, garmin_activities, strength, concept2_sync
from fitness.db import DB_PATH, init


def stage(name, fn, failures: list):
    try:
        print(f"{name}: {fn()}", flush=True)
    except Exception as e:   # one service down must not stop the rest
        failures.append(name)
        print(f"{name}: FAILED ({type(e).__name__}: {str(e).rstrip('.')})", flush=True)


def details(failures: list) -> str:
    c = strava_detail.backfill(limit=20, since_days=30, wait=False)
    if c["missing"]:
        failures.append("Strava detail")
    return (f"{c['detail']} details, {c['streams']} streams fetched"
            + (f"; still missing {c['missing']}" if c["missing"] else ""))


def freshness() -> None:
    """Read from the database itself, so a stage that quietly did nothing shows here."""
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    night = con.execute("SELECT MAX(date) FROM garmin_daily WHERE sleep_duration_s IS NOT NULL").fetchone()[0]
    hrv = con.execute("SELECT MAX(date) FROM garmin_daily WHERE hrv_overnight IS NOT NULL").fetchone()[0]
    act = con.execute("SELECT MAX(start_time) FROM activities").fetchone()[0]
    bare = con.execute(
        "SELECT substr(a.start_time,1,10), a.name FROM activities a "
        "LEFT JOIN activity_streams s ON s.activity_id = a.id "
        "WHERE a.start_time >= date('now','-30 days') "
        "AND (s.activity_id IS NULL OR s.streams_json IN ('{}','')) ORDER BY a.start_time").fetchall()
    print(f"Newest data: sleep {night}, HRV {hrv}, activity {(act or '')[:10]}")
    print("Last 30 days without streams: " + ("; ".join(f"{d} {n}" for d, n in bare) or "none"))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--days", type=int, default=7, help="how far back to pull (default 7)")
    ap.add_argument("--full", action="store_true",
                    help="whole Strava history and 365 Garmin days; for repairing a rebuilt database")
    a = ap.parse_args()

    init()
    failed = []
    stage("Strava activities", lambda: strava_sync.sync(days=None if a.full else a.days), failed)
    stage("Strava detail", lambda: details(failed), failed)
    stage("Garmin days fetched", lambda: garmin_sync.sync(days=365 if a.full else a.days), failed)
    stage("Garmin run metrics newly cached", garmin_activities.sync, failed)
    if concept2_sync.configured():   # optional: only for those who row and set up the Logbook link
        # The full listing (one request per 250 results) lets a Logbook deletion reach the cache.
        stage("Concept2 results", concept2_sync.sync, failed)
    stage("Strength sessions newly ingested", strength.ingest, failed)
    freshness()
    if failed:
        sys.exit(f"sync: failed: {', '.join(dict.fromkeys(failed))}")


if __name__ == "__main__":
    main()
