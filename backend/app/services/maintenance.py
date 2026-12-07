"""Startup maintenance: reconcile stored objects with the database (SPEC NFR-6).

A hard kill between an upload's object move and its DB commit leaves an object that no
row references. These are removed here, at startup, under the DB write lock and only
after a grace period.
"""

from __future__ import annotations

import logging
import time

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db.models import DocumentVersion
from app.storage.objects import ObjectStore, OrphanReport

log = logging.getLogger("saarthi.maintenance")


def reconcile_orphans(
    sessions: sessionmaker[Session], settings: Settings, now: float | None = None
) -> OrphanReport | None:
    """Remove unreferenced objects older than ``orphan_grace_seconds``.

    Returns None if reconciliation failed. A failure is logged and never stops startup:
    an orphan only wastes disk space.
    """
    store = ObjectStore(settings.data_dir)
    cutoff = (time.time() if now is None else now) - settings.limits.orphan_grace_seconds
    try:
        with sessions() as session:
            # A no-op write takes SQLite's write lock for this transaction. Uploads hold the
            # same lock from their INSERT through the object move to commit, so every
            # object on disk is either committed or truly orphaned while we hold it.
            session.execute(text("UPDATE document_versions SET id = id WHERE 0"))
            referenced = set(session.scalars(select(DocumentVersion.storage_key)))
            report = store.remove_orphans(referenced, cutoff)
            session.rollback()
    except Exception:  # never block startup on housekeeping
        log.exception("orphan_reconcile_failed")
        return None
    log.info("orphans_reconciled", extra=vars(report))
    return report
