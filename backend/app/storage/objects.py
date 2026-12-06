"""Content-addressed object store: ``<root>/objects/ab/<sha256>``.

Paths are built only from validated hex digests, never from user input (SECURITY T1).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_SHA256 = re.compile(r"[0-9a-f]{64}")


class ObjectStore:
    def __init__(self, data_dir: Path) -> None:
        self.objects = data_dir / "storage" / "objects"
        self.tmp = data_dir / "tmp"
        for d in (self.objects, self.tmp):
            d.mkdir(mode=0o700, parents=True, exist_ok=True)

    @staticmethod
    def key_for(sha256: str) -> str:
        if not _SHA256.fullmatch(sha256):
            raise ValueError("invalid sha256")
        return f"objects/{sha256[:2]}/{sha256}"

    def path_for(self, key: str) -> Path:
        prefix, shard, digest = key.split("/")
        if prefix != "objects" or not _SHA256.fullmatch(digest) or shard != digest[:2]:
            raise ValueError("invalid storage key")
        return self.objects / shard / digest

    def put(self, temp_path: Path, sha256: str) -> str:
        """Move a verified temp file into place atomically; identical content is kept once."""
        key = self.key_for(sha256)
        target = self.path_for(key)
        target.parent.mkdir(mode=0o700, exist_ok=True)
        if target.exists():
            temp_path.unlink(missing_ok=True)
        else:
            os.replace(temp_path, target)
            target.chmod(0o600)
        return key

    def sweep_tmp(self) -> int:
        """Remove upload leftovers (e.g. from a killed process). Returns files removed."""
        removed = 0
        for leftover in self.tmp.glob("*.part"):
            leftover.unlink(missing_ok=True)
            removed += 1
        return removed
