"""What `glyphh login --url` keeps for this machine, an API key and the address of the rrotor it is for:
~/.glyphh/credentials.json, mode 0600 from its first byte, written to a temporary name and renamed into place, so no
reader ever sees half a file. `Ada()` reads the key when none is given and GLYPHH_API_KEY is not set, and the address
when none is given and no environment variable names one."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

#: What every API key starts with; the rest is a credential the rrotor takes (a runtime key, a local token).
KEY_PREFIX = "glyphh_ak_"


def credentials_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ".glyphh" / "credentials.json"


def _kept(name: str, path: Optional[Path]) -> Optional[str]:
    try:
        v = json.loads((path or credentials_path()).read_text("utf-8"))
    except (OSError, ValueError):
        return None
    found = v.get(name) if isinstance(v, dict) else None
    return found if isinstance(found, str) and found else None


def read_key(path: Optional[Path] = None) -> Optional[str]:
    """The kept API key; None when there is none."""
    return _kept("api_key", path)


def read_url(path: Optional[Path] = None) -> Optional[str]:
    """The kept address of the rrotor the key is for; None when there is none."""
    return _kept("url", path)


def save_key(key: str, path: Optional[Path] = None, url: Optional[str] = None) -> Path:
    """Keeps the key, and with it the address of the rrotor it was checked against."""
    path = path or credentials_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(json.dumps({"api_key": key, **({"url": url} if url else {})}, indent=2) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    return path


def forget_key(path: Optional[Path] = None) -> bool:
    """Forgets the kept key and address here; False when there was none. The key stays good on the rrotor."""
    try:
        (path or credentials_path()).unlink()
    except FileNotFoundError:
        return False
    return True
