"""Write a data file so a crash or a bad rebuild can't damage the copy on disk.

Text goes to a temporary sibling first, then os.replace swaps it in, so the file is
always either the old version or the whole new one (the same pattern as envfile.py).
write_jsonl also refuses to replace a durable log with an empty one or one much shorter
than the file on disk: a missing input looks exactly like that, and the old file is the
only copy of some of what it holds.
"""
import json
import os
import tempfile
from pathlib import Path

MAX_DROP = 10   # the same limit concept2_sync puts on results leaving the cache


class RefusedWrite(RuntimeError):
    """The new content looks like a failed rebuild; the file on disk was left alone."""


def write_text(path, text: str) -> None:
    path = Path(path).resolve()
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def write_jsonl(path, records: list, max_drop: int = MAX_DROP) -> None:
    path = Path(path)
    old = sum(1 for l in path.read_text().splitlines() if l.strip()) if path.exists() else 0
    if (old and not records) or old - len(records) > max_drop:
        raise RefusedWrite(f"{path.name}: a rebuild gave {len(records)} records against "
                           f"{old} on disk, so the file was left alone. Check its inputs.")
    write_text(path, "".join(json.dumps(r) + "\n" for r in records))
