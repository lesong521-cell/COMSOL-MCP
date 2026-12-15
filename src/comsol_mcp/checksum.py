import hashlib
from pathlib import Path


def file_sha256(path: Path) -> str:
    """Return lowercase SHA-256 hex digest of a regular file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()
