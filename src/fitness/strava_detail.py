"""Pull detailed activity data + streams from Strava.

Strava rate limits: 200 requests / 15 min, 2000 / day. Each activity is 2 calls
(detail + streams), so budget ~1000 activities/day worst case. This script
pauses when it hits the short-window limit.
"""
import json
import os
import time
from datetime import datetime, timedelta, timezone

from stravalib import Client
from stravalib.exc import RateLimitExceeded, Fault

from .db import connect
from .strava_sync import client as _client   # one login path, so a rotated token is saved once

STREAM_TYPES = [
    "time", "heartrate", "watts", "cadence",
    "velocity_smooth", "altitude", "distance", "temp",
]


def _needs_detail(conn, activity_id: int) -> bool:
    row = conn.execute(
        "SELECT 1 FROM activity_details WHERE activity_id = ?", (activity_id,)
    ).fetchone()
    return row is None


def _needs_streams(conn, activity_id: int, retry_empty: bool = False) -> bool:
    row = conn.execute(
        "SELECT streams_json FROM activity_streams WHERE activity_id = ?", (activity_id,)
    ).fetchone()
    return row is None or (retry_empty and row[0] in ("{}", "", None))


def backfill(limit: int | None = 250, include_streams: bool = True,
             since_days: int | None = None, wait: bool = True) -> dict:
    """Fetch detail + streams for up to `limit` activities missing them, newest first.

    limit=None means all. Safely resumable — already-fetched activities are skipped.
    since_days keeps to recent activities, and retries any that came back with empty
    streams. wait=False stops at a rate limit instead of sleeping 15 minutes. "missing"
    in the result lists the activities still without what they need.
    """
    client = _client()
    query, args = "SELECT id FROM activities ORDER BY start_time DESC", ()
    if since_days is not None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=since_days)).isoformat()
        query, args = ("SELECT id FROM activities WHERE start_time >= ? "
                       "ORDER BY start_time DESC"), (cutoff,)
    with connect() as conn:
        ids = [r[0] for r in conn.execute(query, args).fetchall()]

    counts = {"detail": 0, "streams": 0, "skipped": 0, "errors": 0, "missing": []}
    processed = 0
    now_iso = datetime.now(timezone.utc).isoformat()

    for activity_id in ids:
        if limit is not None and processed >= limit:
            break

        with connect() as conn:
            need_d = _needs_detail(conn, activity_id)
            need_s = include_streams and _needs_streams(
                conn, activity_id, retry_empty=since_days is not None)

        if not need_d and not need_s:
            counts["skipped"] += 1
            continue
        # Count only activities that needed fetching. Counting the skipped ones too meant
        # the default limit never got past the 250 most recent activities, so after a DB
        # rebuild everything older stayed without streams unless --all was given.
        processed += 1

        for attempt in (1, 2):   # a rate limit retries this activity once, after the wait
            try:
                _fetch(client, activity_id, need_d, need_s, now_iso, counts)
                break
            except RateLimitExceeded:
                if not wait or attempt == 2:
                    counts["missing"].append(activity_id)
                    print(f"Rate limit hit at activity {activity_id}.")
                    if not wait:
                        return counts
                    break
                print(f"Rate limit hit at activity {activity_id}. Sleeping 15 min.")
                time.sleep(15 * 60 + 10)
            except Fault as e:
                print(f"  skip {activity_id}: {e}")
                counts["errors"] += 1
                counts["missing"].append(activity_id)
                break

        if processed % 25 == 0:
            print(f"  processed {processed}: {counts}")

    return counts


def _fetch(client, activity_id, need_d, need_s, now_iso, counts) -> None:
    if need_d:
        a = client.get_activity(activity_id)
        laps = [l.model_dump(mode="json") for l in (a.laps or [])]
        bests = [b.model_dump(mode="json") for b in (a.best_efforts or [])]
        with connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO activity_details "
                "(activity_id, fetched_at, description, gear_id, device_name, "
                " calories, laps_json, best_efforts_json, raw_json) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    activity_id, now_iso, a.description, a.gear_id,
                    a.device_name, a.calories,
                    json.dumps(laps), json.dumps(bests),
                    a.model_dump_json(),
                ),
            )
        counts["detail"] += 1

    if need_s:
        streams = client.get_activity_streams(
            activity_id, types=STREAM_TYPES, resolution="medium"
        ) or {}
        flat = {k: v.data for k, v in streams.items()}
        with connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO activity_streams "
                "(activity_id, fetched_at, resolution, streams_json) "
                "VALUES (?,?,?,?)",
                (activity_id, now_iso, "medium", json.dumps(flat)),
            )
        counts["streams"] += 1
