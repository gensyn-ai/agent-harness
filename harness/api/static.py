from pathlib import Path
from typing import Optional


def frontend_file(dist: Path, requested: str) -> Optional[Path]:
    """Return the requested file only if it is a regular file inside the resolved `dist`."""
    try:
        candidate = (dist / requested).resolve()
        if candidate.is_relative_to(dist) and candidate.is_file():
            return candidate
    except (OSError, RuntimeError, ValueError):
        # Invalid paths and symlink loops are not frontend files.
        pass
    return None
