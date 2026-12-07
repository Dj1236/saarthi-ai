"""Content-addressed object store: ``<root>/objects/ab/<sha256>``.

Paths are built only from validated hex digests, never from user input (SECURITY T1).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

_SHA256 = re.compile(r"[0-9a-f]{64}")
_TEMP_NAME = re.compile(r"[0-9a-f]{32}\.part")
_RUN_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_PREVIEW = re.compile(r"page-[1-9][0-9]{0,5}\.png")
_SHARD = re.compile(r"[0-9a-f]{2}")


@dataclass
class OrphanReport:
    removed: int = 0
    recent: int = 0  # unreferenced but inside the grace period: kept
    skipped: int = 0  # not an object this app writes (wrong name, symlink, directory)
    failed: int = 0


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

    def remove_orphans(self, referenced: set[str], cutoff: float) -> OrphanReport:
        """Delete stored objects that no DB row references and that were last modified
        before ``cutoff`` (epoch seconds).

        The caller must hold the DB write lock (see services.maintenance): uploads move
        objects into place only while holding it, so no in-flight upload can be missed.
        Only ``objects/<2 hex>/<64 hex>`` regular files are candidates. Symlinks, other
        names and directories are skipped and never followed, so nothing outside the
        objects directory is ever touched.
        """
        report = OrphanReport()
        for shard in os.scandir(self.objects):
            if not (_SHARD.fullmatch(shard.name) and shard.is_dir(follow_symlinks=False)):
                report.skipped += 1
                continue
            for entry in os.scandir(shard.path):
                if not (
                    _SHA256.fullmatch(entry.name)
                    and entry.name[:2] == shard.name
                    and entry.is_file(follow_symlinks=False)
                ):
                    report.skipped += 1
                    continue
                if f"objects/{shard.name}/{entry.name}" in referenced:
                    continue
                try:
                    if entry.stat(follow_symlinks=False).st_mtime > cutoff:
                        report.recent += 1
                        continue
                    os.unlink(entry.path)
                    report.removed += 1
                except OSError:
                    report.failed += 1
        return report
