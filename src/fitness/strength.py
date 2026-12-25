import hashlib
import json
import sys
from pathlib import Path

from .db import connect

LOG_PATH = Path(__file__).resolve().parents[2] / "data" / "strength_log.jsonl"


def active_entries(path=None) -> list[dict]:
    """The log's entries with superseded ones dropped, read from the JSONL itself. The DB has
    no warm-up flag and is only as fresh as the last ingest, so anything that counts working
    sets reads this instead."""
    return [e for _, e in active_lines(path)]


def active_lines(path=None) -> list[tuple]:
    """[(line, entry)] for the entries that count. Every reader of the log goes through here.
    An entry appended twice counts once. If two corrections replace the same entry, the later one counts,
    with a warning. An exercise added to a session has its own logged_at, so it stays."""
    path = Path(path or LOG_PATH)
    if not path.exists():
        return []
    entries, seen, fixes = [], set(), {}
    for n, line in enumerate(path.read_text().splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            e = json.loads(line)
        except json.JSONDecodeError as err:
            print(f"WARN {path.name}:{n} skipped malformed line: {err}", file=sys.stderr)
            continue
        if not (isinstance(e, dict) and e.get("logged_at") and e.get("session_date")):
            print(f"WARN {path.name}:{n} skipped entry without logged_at/session_date", file=sys.stderr)
            continue
        same = json.dumps(e, sort_keys=True)
        if same in seen:
            print(f"WARN {path.name}:{n} is the same entry again; counted once", file=sys.stderr)
            continue
        seen.add(same)
        entries.append((line, e))
        if e.get("correction_of"):
            fixes.setdefault(e["correction_of"], []).append((n, e["logged_at"]))
    dropped = set(fixes)
    for old, by in fixes.items():
        live = [(n, t) for n, t in by if t not in fixes]  # a correction that was itself corrected is no rival
        if len({t for _, t in live}) > 1:
            print(f"WARN {path.name}: lines {', '.join(str(n) for n, _ in live)} all correct {old}; using the last",
                  file=sys.stderr)
            dropped |= {t for _, t in live[:-1]}
    return [(line, e) for line, e in entries if e["logged_at"] not in dropped]


def bad_lines(path=None) -> list:
    """Line numbers active_entries() has to skip. While there are any, a missing session may be one of them,
    so nothing should be called missed or overdue from the log."""
    path, out = Path(path or LOG_PATH), []
    for n, line in enumerate(path.read_text().splitlines() if path.exists() else [], 1):
        if line.strip():
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                e = None
            if not (isinstance(e, dict) and e.get("logged_at") and e.get("session_date")):
                out.append(n)
    return out


def ingest() -> int:
    if not LOG_PATH.exists():
        return 0
    # A malformed line is skipped with a warning rather than stopping the ingest, and superseded
    # originals must not live in the DB or they double-count.
    entries = active_lines(LOG_PATH)
    inserted = 0
    live_hashes = {hashlib.sha256(line.encode()).hexdigest() for line, _ in entries}
    with connect() as conn:
        # Purge ORPHANS: sessions whose source line no longer exists verbatim.
        # Dedup is by SHA of the raw line, so a line edited in place yields a
        # new hash: the edited line then inserts as a second session while the
        # pre-edit one lingers, silently double-counting that date in every
        # DB-based analysis. Anything whose hash is gone from the file is stale
        # by definition, so drop it before inserting.
        if live_hashes:
            ph = ",".join("?" * len(live_hashes))
            stale = [r[0] for r in conn.execute(
                f"SELECT id FROM strength_sessions WHERE source_line_hash NOT IN ({ph})",
                tuple(live_hashes)).fetchall()]
            for sid in stale:
                conn.execute("DELETE FROM strength_sets WHERE session_id=?", (sid,))
                conn.execute("DELETE FROM strength_sessions WHERE id=?", (sid,))
            if stale:
                print(f"  purged {len(stale)} stale session(s) whose log line changed, vanished or was corrected")
        for line, entry in entries:
            h = hashlib.sha256(line.encode()).hexdigest()
            cur = conn.execute(
                "INSERT OR IGNORE INTO strength_sessions "
                "(logged_at, session_date, session_label, notes, source_line_hash) "
                "VALUES (?,?,?,?,?)",
                (
                    entry["logged_at"],
                    entry["session_date"],
                    entry.get("session_label"),
                    entry.get("notes"),
                    h,
                ),
            )
            if cur.rowcount == 0:
                continue
            session_id = cur.lastrowid
            set_rows = []
            for ex in entry.get("exercises", []):
                name = ex.get("name") if isinstance(ex, dict) else None
                if not name:
                    print(f"WARN strength_log.jsonl: {entry['logged_at']} has an exercise "
                          f"without a name; that exercise was skipped", file=sys.stderr)
                    continue
                for i, s in enumerate(ex.get("sets", [])):
                    set_rows.append((
                        session_id,
                        name,
                        i,
                        s.get("reps"),
                        s.get("weight_kg"),
                        s.get("rpe"),
                        ex.get("notes"),
                    ))
            conn.executemany(
                "INSERT INTO strength_sets "
                "(session_id, exercise, set_index, reps, weight_kg, rpe, notes) "
                "VALUES (?,?,?,?,?,?,?)",
                set_rows,
            )
            inserted += 1
    return inserted
