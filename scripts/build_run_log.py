"""Build the durable run log + sheet view from the Strava-synced DB.

Runs are pulled from Strava into the (gitignored) SQLite DB. That makes Strava
the upstream source, but leaves NO durable in-repo record. This script fixes
that: it regenerates a durable `data/run_log.jsonl` (one line per run, with
computed HR-zone distribution + cardiac drift) so every run is tracked over
time independently of Strava, plus a `data/run_log.csv` view for the Google
Sheet "Fitness — Run Log".

Idempotent and merging: rebuilt from the DB every run, then merged with the log already
on disk (fitness.durable), so a DB rebuild that only refetches recent streams cannot blank
older runs' zones, drift or power. Safe to run repeatedly.

Run: .venv/bin/python scripts/build_run_log.py
"""
import json, csv, io, sqlite3, sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "data" / "fitness.db"

# HR zones + drift come from fitness.zones — the single source of truth, shared
# with build_cardio_log.py so the two logs can never drift apart.
sys.path.insert(0, str(ROOT / "src"))
from fitness.zones import zone, zone_dist, drift_quarters  # noqa: E402
from fitness import durable, safe_write  # noqa: E402

# Optional data/treadmill_log.jsonl, one line per treadmill session you report:
#   {"activity_id": 123, "machine_distance_km": 5.2}   the belt's distance, used instead of the watch's
#   {"activity_id": 124, "activity": "walk"}           an incline walk the watch recorded as a run: it
#                                                      stays in the log but doesn't count as a run
TREADMILL = ROOT / "data" / "treadmill_log.jsonl"
_belt = [json.loads(l) for l in TREADMILL.read_text().splitlines() if l.strip()] if TREADMILL.exists() else []
WALK_IDS = {e.get("activity_id") for e in _belt if e.get("activity") == "walk"}
BELT_KM = {e.get("activity_id"): e["machine_distance_km"] for e in _belt if e.get("machine_distance_km")}

con = sqlite3.connect(DB)
stream_ids = {r[0] for r in con.execute("SELECT DISTINCT activity_id FROM activity_streams")}

# Garmin-only per-run metrics (running power + dynamics), joined to Strava runs
# by GMT start-minute. Sparse: only supported watches record power/dynamics; strap-less
# runs lack ground-contact/oscillation; older watches have cadence at most.
def _load_garmin_metrics():
    try:
        cols = [d[1] for d in con.execute("PRAGMA table_info(garmin_activities)")]
    except sqlite3.OperationalError:
        return {}
    out = {}
    for r in con.execute("SELECT * FROM garmin_activities"):
        rec = dict(zip(cols, r))
        st = rec.get("start_time_gmt")
        if st:
            out[st[:16]] = rec   # 'YYYY-MM-DDTHH:MM'
    return out

garmin_by_min = _load_garmin_metrics()

def _rnd(x, n=1):
    return round(x, n) if isinstance(x, (int, float)) else None

def _garmin_block(start):
    gm = garmin_by_min.get((start or "")[:16])
    if not gm:
        return None
    block = {
        "avg_power": _rnd(gm["avg_power"], 0),
        "norm_power": _rnd(gm["norm_power"], 0),
        "max_power": _rnd(gm["max_power"], 0),
        "avg_cadence_spm": _rnd(gm["avg_run_cadence"], 0),
        "max_cadence_spm": _rnd(gm["max_run_cadence"], 0),
        "ground_contact_ms": _rnd(gm["ground_contact_ms"], 0),
        "gct_balance_left": _rnd(gm["gct_balance_left"]),
        "stride_length_cm": _rnd(gm["stride_length_cm"]),
        "vertical_oscillation_cm": _rnd(gm["vertical_oscillation_cm"]),
        "vertical_ratio": _rnd(gm["vertical_ratio"]),
        "avg_respiration": _rnd(gm["avg_respiration"]),
        "aerobic_te": _rnd(gm["aerobic_te"]),
        "anaerobic_te": _rnd(gm["anaerobic_te"]),
        "te_label": gm["te_label"],
        "training_load": _rnd(gm["training_load"], 0),
    }
    # Drop entirely-empty blocks (old cadence-only rows still carry cadence).
    return block if any(v is not None for v in block.values()) else None

rows = con.execute(
    "SELECT id, start_time, name, distance_m, moving_time_s, elevation_gain_m, "
    "avg_hr, max_hr, raw_json FROM activities WHERE sport='Run' ORDER BY start_time"
).fetchall()


# Collapse duplicate recordings of one session. A treadmill run can upload TWICE
# to Strava — once from the Garmin watch, once from the machine's own app (e.g.
# Technogym). Group runs starting within 3 min; keep a Garmin recording as the
# base (consistent HR + the start-minute key that joins running power), and adopt
# a machine twin's belt distance as the RELIABLE treadmill distance (the machine
# measures it; the watch only guesses).
def _is_machine(raw, name):
    # Technogym uploads carry a .tcx external_id (prefixed "mwc_", its MyWellness cloud)
    # and/or a machine name; any .tcx twin of a watch recording is taken as the machine.
    ext = (raw.get("external_id") or "").lower()
    nm = (name or "").lower()
    return ext.endswith(".tcx") or "excite" in nm or "run 7000" in nm or "technogym" in nm
def _is_garmin(raw):
    return "garmin" in (raw.get("external_id") or "").lower()

_parsed = [(r, json.loads(r[8]) if r[8] else {}) for r in rows]
_groups = []
for r, raw in _parsed:
    st = datetime.fromisoformat(r[1])
    for g in _groups:
        if abs((st - datetime.fromisoformat(g[0][0][1])).total_seconds()) <= 180:
            g.append((r, raw)); break
    else:
        _groups.append([(r, raw)])

def _overlaps(a, b):
    """True if two recordings cover overlapping wall-clock time (the same run
    re-recorded by two devices), vs merely starting within 180 s. Sequential
    GPS-dropout fragments of one run start close together but do NOT overlap;
    collapsing those into a single twin silently discards the larger fragment,
    so only genuine time-overlap counts as a duplicate."""
    sa, sb = datetime.fromisoformat(a[1]), datetime.fromisoformat(b[1])
    ea = sa + timedelta(seconds=a[4] or 0)
    eb = sb + timedelta(seconds=b[4] or 0)
    return sa < eb and sb < ea

deduped = []   # (row, machine_dist_m or None, merged_ids)
for g in _groups:
    if len(g) == 1:
        deduped.append((g[0][0], None, [])); continue
    # Primary = the FULLEST recording (largest distance), preferring a watch
    # source among the group (consistent HR + the start-minute key that joins
    # running power). Picking by distance, not chronology, stops the bug where
    # the first watch entry won even when a larger twin existed.
    garmins = [x for x in g if _is_garmin(x[1])]
    prim = max(garmins or g, key=lambda x: x[0][3] or 0)
    prim_id = prim[0][0]
    # Only collapse members that genuinely OVERLAP prim in time (true duplicate
    # recordings of one run). A machine twin among them gives the reliable belt
    # distance. Members that merely start within 180 s but don't overlap are
    # sequential fragments (or a separate short run) — keep them as their own
    # rows rather than discarding the larger real distance.
    dups = [x for x in g if x[0][0] != prim_id and _overlaps(prim[0], x[0])]
    dup_ids = [x[0][0] for x in dups]
    tech = next((x for x in dups if _is_machine(x[1], x[0][2])), None)
    machine = tech[0][3] if tech else None
    deduped.append((prim[0], machine, dup_ids))
    for x in g:
        if x[0][0] != prim_id and x[0][0] not in dup_ids:
            deduped.append((x[0], None, []))

records = []
for row, machine_dist_m, dup_ids in deduped:
    aid, start, name, dist_m, mov_s, elev, avg_hr, max_hr, raw_json = row
    raw = json.loads(raw_json) if raw_json else {}
    treadmill = bool(raw.get("trainer")) or raw.get("start_latlng") is None
    date = (raw.get("start_date_local") or start)[:10]   # the local day, not UTC's
    # The belt distance read off the machine beats the watch's guess. The pace stays unreliable: the
    # belt's total can cover walking the watch didn't time.
    belt = BELT_KM.get(aid) if treadmill and not machine_dist_m else None
    # A machine (Technogym) twin gives the true belt distance -> reliable pace.
    if machine_dist_m and treadmill:
        dist_m = machine_dist_m
    pace_reliable = (not treadmill) or bool(machine_dist_m)
    dist_km = belt or (round(dist_m / 1000, 2) if dist_m else None)
    pace = None
    if dist_km and mov_s:
        p = (mov_s / 60) / dist_km
        m, s = divmod(int(round(p * 60)), 60)   # rounds 6:59.6 to 7:00, never "6:60"
        pace = f"{m}:{s:02d}"

    rec = {
        "activity_id": aid,
        "date": date,
        "start_time": start,
        "name": name,
        "treadmill": treadmill,
        "distance_km": dist_km,
        "distance_source": "machine" if belt or (machine_dist_m and treadmill) else "watch",
        # Sub-1km activities are warmup jogs / accidental recordings, not runs —
        # flagged (not dropped) so consumers can exclude them from counts/volume
        # while the row stays in the durable log.
        "counts_as_run": bool(dist_km and dist_km >= 1.0) and aid not in WALK_IDS,
        "walk": aid in WALK_IDS,
        "moving_time_s": mov_s,
        "pace_min_km": pace,
        "pace_reliable": pace_reliable,   # True on a machine-measured (Technogym) treadmill run
        "elevation_gain_m": round(elev, 1) if elev is not None else None,
        "avg_hr": round(avg_hr, 1) if avg_hr is not None else None,
        "max_hr": int(max_hr) if max_hr is not None else None,
        "zones_pct": None,
        "z1_z2_pct": None,
        "z4_z5_pct": None,
        "drift_quarters": None,
    }

    if aid in stream_ids:
        s = json.loads(con.execute(
            "SELECT streams_json FROM activity_streams WHERE activity_id=?", (aid,)
        ).fetchone()[0])
        hr, t = s.get("heartrate"), s.get("time")
        tz = zone_dist(hr, t)
        if tz:
            tot = sum(tz.values())
            rec["zones_pct"] = {z: round(100 * tz[z] / tot, 1) for z in tz}
            rec["z1_z2_pct"] = round(100 * (tz["Z1"] + tz["Z2"]) / tot, 1)
            rec["z4_z5_pct"] = round(100 * (tz["Z4"] + tz["Z5"]) / tot, 1)
        rec["drift_quarters"] = drift_quarters(hr, t)

    rec["garmin"] = _garmin_block(start)   # running power + dynamics (watch-dependent; sparse)
    rec["merged_ids"] = dup_ids or None    # audit trail: twin recordings collapsed in

    records.append(rec)

# --- Durable JSONL ---
jsonl = ROOT / "data" / "run_log.jsonl"
records, archived_only = durable.merge(
    records, durable.load(jsonl), {r[0] for r in con.execute("SELECT id FROM activities")})
if archived_only:
    print(f"  {archived_only} run(s) kept from the existing log: not in the DB")
safe_write.write_jsonl(jsonl, records)

# --- CSV view (sheet) ---
out = io.StringIO()
w = csv.writer(out)
w.writerow(["RUN LOG — auto-generated from the Strava-synced DB by build_run_log.py. "
            "Polarisation target: >=75% Z1+Z2, <=20% Z4+Z5. Treadmill pace is unreliable (flagged). "
            "Power + running dynamics need a supporting watch (Forerunner 255+/265 generation); dynamics also need a compatible strap/pod."])
w.writerow([])
w.writerow(["Date", "Name", "Treadmill", "Distance (km)", "Duration (min)",
            "Pace (min/km)", "Pace reliable", "Elev (m)", "Avg HR", "Max HR",
            "Z1%", "Z2%", "Z3%", "Z4%", "Z5%", "Z1+Z2%", "Z4+Z5%", "Drift Q1->Q4",
            "Avg Power (W)", "Norm Power (W)", "Cadence (spm)", "GCT (ms)",
            "Vert Osc (cm)", "Vert Ratio (%)", "Stride (cm)", "Aerobic TE", "Train Load"])
for r in records:
    zp = r["zones_pct"] or {}
    dq = r["drift_quarters"]
    g = r.get("garmin") or {}
    gv = lambda k: g.get(k) if g.get(k) is not None else ""
    w.writerow([
        r["date"], r["name"], "Y" if r["treadmill"] else "",
        r["distance_km"] or "",
        round(r["moving_time_s"] / 60, 1) if r["moving_time_s"] else "",
        r["pace_min_km"] or "", "" if r["pace_reliable"] else "NO",
        r["elevation_gain_m"] if r["elevation_gain_m"] is not None else "",
        r["avg_hr"] if r["avg_hr"] is not None else "",
        r["max_hr"] if r["max_hr"] is not None else "",
        zp.get("Z1", ""), zp.get("Z2", ""), zp.get("Z3", ""),
        zp.get("Z4", ""), zp.get("Z5", ""),
        r["z1_z2_pct"] if r["z1_z2_pct"] is not None else "",
        r["z4_z5_pct"] if r["z4_z5_pct"] is not None else "",
        " -> ".join(str(x) for x in dq) if dq else "",
        gv("avg_power"), gv("norm_power"), gv("avg_cadence_spm"), gv("ground_contact_ms"),
        gv("vertical_oscillation_cm"), gv("vertical_ratio"), gv("stride_length_cm"),
        gv("aerobic_te"), gv("training_load"),
    ])

safe_write.write_text(ROOT / "data" / "run_log.csv", out.getvalue())

with_zones = sum(1 for r in records if r["zones_pct"])
with_power = sum(1 for r in records if (r.get("garmin") or {}).get("avg_power") is not None)
counted = sum(1 for r in records if r["counts_as_run"])
print("Wrote data/run_log.jsonl + data/run_log.csv")
print(f"  Runs tracked: {len(records)} ({counted} count as runs, "
      f"{len(records) - counted} sub-1km blips or walks flagged out)")
print(f"  With HR-zone distribution: {with_zones}")
print(f"  With running power: {with_power}")
print(f"  Treadmill runs flagged: {sum(1 for r in records if r['treadmill'])}")
