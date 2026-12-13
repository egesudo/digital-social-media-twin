"""Update KEY=value lines in a .env file without disturbing anything else.

Used by the local setup screen to store API keys on the user's own machine. Comments, blank
lines, other settings and the file's line endings are kept; the file is replaced atomically
so a crash never leaves half a file. Values are never logged.
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def _format(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_\-.:/+=@]*", value):
        return value
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def update_env_file(path: Path, updates: dict[str, str | None]) -> None:
    """Set (str) or remove (None) each key. Missing keys are appended; a missing file is
    created. pydantic-settings reads keys case-insensitively, so other spellings of the same
    key (and duplicates) are replaced too. A byte-order mark (Notepad) is dropped: the
    settings loader would otherwise read it as part of the first key's name."""
    # bytes, not read_text(): universal-newline decoding would hide the file's \r\n endings
    text = path.read_bytes().decode("utf-8-sig") if path.exists() else ""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    wanted = {k.upper(): (k, v) for k, v in updates.items()}
    done: set[str] = set()
    out: list[str] = []
    for line in lines:
        m = _LINE.match(line)
        key = m.group(1).upper() if m else None
        if key in wanted:
            name, value = wanted[key]
            if value is not None and key not in done:
                out.append(f"{name}={_format(value)}")
            done.add(key)
            continue
        out.append(line)
    for key, (name, value) in wanted.items():
        if key not in done and value is not None:
            out.append(f"{name}={_format(value)}")
    body = newline.join(out) + (newline if out else "")

    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".env.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(body)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
