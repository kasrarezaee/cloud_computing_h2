"""Queue stored as one name per line.

The HTTP server must call these functions. Tests call them directly,
with a temporary directory, and do not start Docker.
"""

from __future__ import annotations

import contextlib
import fcntl
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

MAX_NAME_LENGTH = 40
LOCK_NAME = "queue.lock"


def validate_name(name: str) -> str:
    """Return the stripped name, or raise ValueError if it is not acceptable.

    Rejected: empty after stripping, longer than 40 characters, or a newline anywhere in
    the ORIGINAL string (so "ali\\n" is rejected even though strip() would remove it).
    """
    if not isinstance(name, str):
        raise ValueError("name must be a string")
    if "\n" in name:
        raise ValueError("name must not contain a newline")
    stripped = name.strip()
    if not stripped:
        raise ValueError("name must not be empty")
    if len(stripped) > MAX_NAME_LENGTH:
        raise ValueError(f"name must be at most {MAX_NAME_LENGTH} characters")
    return stripped


@contextlib.contextmanager
def _locked(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on <dir>/queue.lock for the duration of the block.

    The lock file is opened separately on every call (own file description), so threads of
    the same process exclude each other too. It is released in ``finally`` and the
    descriptor is closed even when the body raises.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path.parent / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_names(path: Path) -> tuple[list[str], bytes]:
    """Return (names, raw bytes). Reads bytes so no newline translation happens."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return [], b""
    return [line for line in raw.decode("utf-8").split("\n") if line != ""], raw


def join(path: str | Path, name: str) -> int:
    """Append one person and return the ticket number.

    The ticket number is how many names are in the file after this join.
    Strip spaces around the name before storing it.
    Raise ValueError, and do not create or change the file, when the
    stripped name is empty, longer than 40 characters, or the original
    name contains a newline.
    """
    path = Path(path)
    stripped = validate_name(name)  # validation first: a rejected name touches nothing
    with _locked(path):
        names, raw = _read_names(path)
        prefix = b"\n" if raw and not raw.endswith(b"\n") else b""
        with open(path, "ab") as handle:
            handle.write(prefix + stripped.encode("utf-8") + b"\n")
            handle.flush()
            os.fsync(handle.fileno())
        return len(names) + 1


def take(path: str | Path) -> str:
    """Remove and return the first name.

    Raise LookupError when the file is missing or has no names.
    """
    path = Path(path)
    if not path.parent.exists():
        raise LookupError("queue is empty")
    with _locked(path):
        names, _raw = _read_names(path)
        if not names:
            raise LookupError("queue is empty")
        first, rest = names[0], names[1:]
        data = "".join(f"{n}\n" for n in rest).encode("utf-8")
        # Unique temp file in the SAME directory (same filesystem), then atomic replace.
        fd, tmp_name = tempfile.mkstemp(prefix=".queue.", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_name, path)
        except BaseException:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(tmp_name)
            raise
        return first
