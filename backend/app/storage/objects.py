"""Content-addressed object store: ``<root>/objects/ab/<sha256>``.

Paths are built only from validated hex digests, never from user input (SECURITY T1).
"""

from __future__ import annotations

import os
import re
from pathlib import Path

_SHA256 = re.compile(r"[0-9a-f]{64}")
_TEMP_NAME = re.compile(r"[0-9a-f]{32}\.part")
_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_PREVIEW = re.compile(r"page-[1-9][0-9]{0,5}\.png")


class ObjectStore:
    def __init__(self, data_dir: Path) -> None:
        self.objects = data_dir / "storage" / "objects"
        self.tmp = data_dir / "tmp"
        self.derived = data_dir / "storage" / "derived"
        for d in (self.objects, self.tmp, self.derived):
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

    def put(self, temp_path: Path, sha256: str) -> bool:
        """Move a verified temp file into place atomically. Returns False if already stored.

        Callers must hold the DB write lock so a concurrent upload cannot race on ``target``.
        """
        target = self.path_for(self.key_for(sha256))
        target.parent.mkdir(mode=0o700, exist_ok=True)
        if target.exists():
            temp_path.unlink(missing_ok=True)
            return False
        os.replace(temp_path, target)
        target.chmod(0o600)
        return True

    def derived_dir(self, run_id: str) -> Path:
        """Per-run derived files (page previews, D5). Run IDs are UUIDs, validated here."""
        if not _RUN_ID.fullmatch(run_id):
            raise ValueError("invalid run id")
        return self.derived / run_id

    def preview_path(self, run_id: str, page_number: int) -> Path:
        return self.derived_dir(run_id) / f"page-{int(page_number)}.png"

    def sweep_tmp(self) -> int:
        """Remove upload leftovers (e.g. from a killed process). Returns files removed.

        Only names this app creates (``<32 hex>.part``) directly in ``tmp`` are touched;
        directories are skipped, and a symlink is removed itself, never its target.
        """
        removed = 0
        for entry in os.scandir(self.tmp):
            if _TEMP_NAME.fullmatch(entry.name) and not entry.is_dir(follow_symlinks=False):
                os.unlink(entry.path)
                removed += 1
        return removed
