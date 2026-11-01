"""Per-minute overnight readings from Garmin's wellness files.

The API's intraday stream gives one smoothed heart rate every 2 minutes and stress every
3. The FIT files behind it (GET /download-service/files/wellness/<date>, a zip) hold the
watch's own minute-by-minute record, so they are kept in data/garmin_fit/<date>/ as the
source and read here.

  monitoring            heart_rate, up to one a minute; timestamp_16 holds the low 16 bits
                        of the time, so it is rebuilt from the last full timestamp
  stress_level          stress_level_value, once a minute (negative means no reading)
  unknown_297           respiration in breaths/min x 100, once a minute. Not in the FIT
                        profile: identified from its values, which track Garmin's nightly
                        respiration figure, on a Forerunner 265. A watch that doesn't write
                        it leaves respiration empty

All times in the files are GMT. Minutes with no reading stay missing: nothing is filled in.
"""
import datetime as dt
import io
import statistics as st
import zipfile
from pathlib import Path

import fitparse

from .garmin_client import client

ROOT = Path(__file__).resolve().parents[2]
FIT_DIR = ROOT / "data" / "garmin_fit"
FIT_EPOCH = dt.datetime(1989, 12, 31)
WELLNESS = "*WELLNESS.fit"


def download(date: str, force: bool = False) -> Path | None:
    """Save one day's FIT files; returns the folder, or None if Garmin holds nothing."""
    folder = FIT_DIR / date
    if folder.exists() and any(folder.glob(WELLNESS)) and not force:
        return folder
    data = client().client.download(f"/download-service/files/wellness/{date}")
    names = zipfile.ZipFile(io.BytesIO(data))
    fits = [n for n in names.namelist() if n.lower().endswith(".fit")]
    if not fits:
        return None
    folder.mkdir(parents=True, exist_ok=True)
    for n in fits:
        (folder / Path(n).name).write_bytes(names.read(n))
    return folder


def _seconds(t: dt.datetime) -> int:
    return int((t - FIT_EPOCH).total_seconds())


def from_timestamp_16(last: dt.datetime, t16: int) -> dt.datetime:
    """Full time from the low 16 bits and the last full time before it (wraps every 18 h)."""
    s = _seconds(last)
    full = (s & ~0xFFFF) | t16
    if full < s:
        full += 0x10000
    return FIT_EPOCH + dt.timedelta(seconds=full)


def _when(v) -> dt.datetime | None:
    if isinstance(v, dt.datetime):
        return v
    if isinstance(v, int) and v > 1_000_000_000:
        return FIT_EPOCH + dt.timedelta(seconds=v)
    return None


def read_file(path) -> dict:
    """{'hr': {gmt: bpm}, 'stress': {gmt: value}, 'resp': {gmt: br/min}} for one file."""
    out = {"hr": {}, "stress": {}, "resp": {}}
    last = None
    for m in fitparse.FitFile(str(path)).get_messages():
        v = m.get_values()
        if m.name == "monitoring":
            t = _when(v.get("timestamp"))
            if t:
                last = t
            elif v.get("timestamp_16") is not None and last:
                t = last = from_timestamp_16(last, v["timestamp_16"])
            if t and v.get("heart_rate"):
                out["hr"][t] = v["heart_rate"]
        elif m.name == "stress_level":
            t, s = _when(v.get("stress_level_time")), v.get("stress_level_value")
            if t and s is not None and 0 <= s <= 100:
                out["stress"][t] = s
        elif m.name == "unknown_297":
            t, r = _when(v.get("unknown_253")), v.get("unknown_0")
            if t and r and 100 <= r <= 6000:
                out["resp"][t] = r / 100
    return out


def read_days(dates) -> tuple[dict, list]:
    """Merged series for the saved days, and the names of any file that wouldn't parse."""
    series = {"hr": {}, "stress": {}, "resp": {}}
    skipped = []
    for d in dates:
        for path in sorted((FIT_DIR / d).glob(WELLNESS)):
            try:
                part = read_file(path)
            except Exception as e:      # a damaged file must not sink the night
                skipped.append(f"{path.name}: {type(e).__name__}")
                continue
            for k in series:
                series[k].update(part[k])
    return series, skipped


def _window(values: dict, start: dt.datetime, end: dt.datetime) -> list:
    return sorted((t, v) for t, v in values.items() if start <= t < end)


def low_held(rows: list, n: int = 5, max_span_s: int = 600):
    """Lowest mean of n readings in a row (within 10 min), so one odd minute can't set it."""
    means = [st.mean(v for _, v in rows[i:i + n]) for i in range(len(rows) - n + 1)
             if (rows[i + n - 1][0] - rows[i][0]).total_seconds() <= max_span_s]
    return round(min(means), 1) if means else None


def summarise(series: dict, start: dt.datetime, end: dt.datetime, offset_h: int) -> dict | None:
    """One night's readings and summary, with times as minutes from the GMT `start`."""
    hr = _window(series["hr"], start, end)
    if not hr:
        return None
    stress = _window(series["stress"], start, end)
    resp = _window(series["resp"], start, end)
    vals = sorted(v for _, v in hr)
    minutes = (end - start).total_seconds() / 60
    t_min, v_min = min(hr, key=lambda r: (r[1], r[0]))
    tail = [v for t, v in hr[-len(hr) // 2:]]
    rmin = lambda rows: [[round((t - start).total_seconds() / 60), v] for t, v in rows]
    return {
        "hr_n": len(hr),
        "hr_coverage": round(len(hr) / minutes, 3),
        "hr_min": v_min,
        "hr_min_at": (t_min + dt.timedelta(hours=offset_h)).strftime("%H:%M"),
        "hr_floor_1min": round(st.mean(vals[:max(1, len(vals) // 50)]), 1),
        "hr_low_held": low_held(hr),
        "hr_median": st.median(vals),
        "hr_second_half": round(st.mean(tail), 1),
        "stress_mean": round(st.mean(v for _, v in stress), 1) if stress else None,
        "stress_rest_pct": (round(100 * sum(v < 26 for _, v in stress) / len(stress), 1)
                            if stress else None),
        "resp_mean": round(st.mean(v for _, v in resp), 2) if resp else None,
        "resp_max": max(v for _, v in resp) if resp else None,
        "hr": rmin(hr),
        "stress": rmin(stress),
        "resp": rmin(resp),
    }
